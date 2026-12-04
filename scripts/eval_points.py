"""Check key-point extraction on real lessons.

    uv run python scripts/eval_points.py polish NAME   # polish every transcript (saved to the database)
    uv run python scripts/eval_points.py polished NAME # rejected lines and a sample of changes
    uv run python scripts/eval_points.py recheck NAME  # apply the current line check to saved rejections
    uv run python scripts/eval_points.py run NAME      # extract points for every transcribed lesson
    uv run python scripts/eval_points.py review NAME   # each point with the transcript around it
    uv run python scripts/eval_points.py misses NAME   # keyword hits with no point nearby
    uv run python scripts/eval_points.py compare A B   # how much two runs agree

Results are written to <data dir>/eval/, outside the repository: they quote lectures.
"""

from __future__ import annotations

import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor

from relecture import config, db, llm

OUT = config.DATA_DIR / "eval"

# Words around which something worth extracting is likely said. Used only to find places a
# reviewer should look at; many hits are lecture content and rightly produce nothing.
CUES = re.compile(
    "点名|签到|考勤|缺勤|迟到|作业|截止|交上来|提交|deadline|ddl|考试|期末|期中|闭卷|开卷|成绩|平时分|"
    "小组|分组|展示|汇报|presentation|随堂|小测|调课|停课|补课|放假|换教室|课件|发到群|发群里|加分|扣分",
    re.I,
)
NEAR = 120  # seconds: a point this close to a cue counts as covering it


def _lessons() -> list[dict]:
    ids = [r[0] for r in db.conn().execute(
        "SELECT id FROM lessons WHERE status='done' AND transcript IS NOT NULL ORDER BY begin_time")]
    return [db.lesson(i) for i in ids]


def _ts(sec: float) -> str:
    sec = int(sec)
    return f"{sec // 60:02d}:{sec % 60:02d}"


def _context(segments: list[dict], t: float, before: float = 15, after: float = 45) -> str:
    return "".join(s["text"] for s in segments if t - before <= s["start"] <= t + after)


def polish(name: str) -> None:
    settings = config.load()
    lessons = [l for l in _lessons() if not l["polished"]]

    def one(l: dict) -> tuple[int, dict]:
        t = time.time()
        try:
            keywords = [k for s in l.get("slides") or [] for k in s.get("keywords", [])]
            out, stats = llm.polish(settings, l["course_name"], l["transcript"], keywords)
            db.set_lesson(l["id"], polished=out)
            print(l["id"], {k: v for k, v in stats.items() if k != "rejected_lines"}, flush=True)
            return l["id"], {**stats, "seconds": round(time.time() - t)}
        except Exception as e:
            print(l["id"], "ERROR", e, flush=True)
            return l["id"], {"error": str(e)}

    with ThreadPoolExecutor(2) as pool:  # x2 requests each: stays under ChatECNU's limit of 5
        results = dict(pool.map(one, lessons))
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"{name}.json").write_text(json.dumps(results, ensure_ascii=False, indent=1))
    ok = [r for r in results.values() if "error" not in r]
    tin = sum(r["usage"]["prompt_tokens"] for r in ok)
    tout = sum(r["usage"]["completion_tokens"] for r in ok)
    print(f"{len(ok)}/{len(results)} lessons; lines {sum(r['lines'] for r in ok)}, "
          f"changed {sum(r['changed'] for r in ok)}, missing {sum(r['missing'] for r in ok)}, "
          f"rejected {sum(r['rejected'] for r in ok)}; {tin} in + {tout} out tokens")


def polished(name: str, sample: str = "40") -> None:
    import random

    results = _load(name)
    for lid, r in results.items():
        for x in r.get("rejected_lines") or []:
            print(f"REJECTED {lid}#{x['i']}\n  原：{x['old']}\n  改：{x['new']}")
    pairs = []
    for l in _lessons():
        for a, b in zip(l["transcript"], l["polished"] or []):
            if a["text"] != b["text"]:
                pairs.append((l["id"], a["text"], b["text"]))
    random.seed(1)
    for lid, a, b in random.sample(pairs, min(int(sample), len(pairs))):
        print(f"CHANGED {lid}\n  原：{a}\n  改：{b}")


def recheck(name: str) -> None:
    """Re-judge lines a polish run rejected with the current check, without calling the model."""
    results = _load(name)
    accepted = still = 0
    for lid, r in results.items():
        keep = []
        l = db.lesson(lid)
        polished = l["polished"]
        for x in r.get("rejected_lines") or []:
            if polished and llm._plausible(x["old"], x["new"]):
                polished[x["i"]] = {**polished[x["i"]], "text": x["new"]}
                accepted += 1
                print(f"OK  {lid}#{x['i']}  {x['old']}  ->  {x['new']}")
            else:
                keep.append(x)
                still += 1
                print(f"NO  {lid}#{x['i']}  {x['old']}  ->  {x['new']}")
        if polished and len(keep) != len(r.get("rejected_lines") or []):
            db.set_lesson(lid, polished=polished)
        r["rejected_lines"], r["rejected"] = keep, len(keep)
    (OUT / f"{name}.json").write_text(json.dumps(results, ensure_ascii=False, indent=1))
    print(f"\naccepted {accepted}, still rejected {still}")


def run(name: str) -> None:
    settings = config.load()
    settings["llm"]["kinds"] = list(llm.KINDS)
    lessons = _lessons()

    def one(l: dict) -> tuple[int, dict]:
        t = time.time()
        try:
            out = llm.digest(settings, l["course_name"], l["polished"] or l["transcript"], want_summary=False)
            return l["id"], {"points": out["points"], "usage": out["usage"], "seconds": round(time.time() - t)}
        except Exception as e:
            return l["id"], {"error": str(e)}

    with ThreadPoolExecutor(3) as pool:
        results = dict(pool.map(one, lessons))
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"{name}.json").write_text(json.dumps(results, ensure_ascii=False, indent=1))
    usage = [r["usage"] for r in results.values() if "usage" in r]
    tin = sum(u.get("prompt_tokens", 0) for u in usage)
    tout = sum(u.get("completion_tokens", 0) for u in usage)
    errors = [k for k, r in results.items() if "error" in r]
    print(f"{len(results)} lessons, {sum(len(r.get('points') or []) for r in results.values())} points, "
          f"{tin} in + {tout} out tokens (~{tin / 1e6 * 100 + tout / 1e6 * 400:.1f} credits off-peak), "
          f"errors: {errors}")


def _load(name: str) -> dict[int, dict]:
    return {int(k): v for k, v in json.loads((OUT / f"{name}.json").read_text()).items()}


def review(name: str) -> None:
    results = _load(name)
    for l in _lessons():
        r = results.get(l["id"], {})
        pts = r.get("points") or []
        if not pts and "error" not in r:
            continue
        print(f"\n### {l['id']} {l['course_name']} {l['begin_time']}")
        if "error" in r:
            print("  ERROR", r["error"])
        for p in pts:
            print(f"  [{p['kind']}] {_ts(p['start'])} {p['text']}")
            print(f"      原文：{_context(l['polished'] or l['transcript'], p['start'])[:240]}")


def misses(name: str) -> None:
    results = _load(name)
    total = covered = 0
    for l in _lessons():
        pts = (results.get(l["id"]) or {}).get("points") or []
        hits, last = [], -1e9
        text = l["polished"] or l["transcript"]
        for s in text:
            if CUES.search(s["text"]) and s["start"] - last > 30:  # one cue per half minute
                hits.append(s)
                last = s["start"]
        for h in hits:
            total += 1
            if any(abs(p["start"] - h["start"]) <= NEAR for p in pts):
                covered += 1
                continue
            print(f"{l['id']} {l['course_name'][:8]} {_ts(h['start'])}  {_context(text, h['start'], 10, 30)[:200]}")
    print(f"\n{covered}/{total} cue spots have a point within {NEAR}s")


def compare(a: str, b: str) -> None:
    ra, rb = _load(a), _load(b)
    same = only_a = only_b = kind_diff = 0
    for lid in ra.keys() & rb.keys():
        pa, pb = list(ra[lid].get("points") or []), list(rb[lid].get("points") or [])
        for p in pa:
            match = next((q for q in pb if abs(q["start"] - p["start"]) <= 90), None)
            if match:
                pb.remove(match)
                same += 1
                kind_diff += match["kind"] != p["kind"]
            else:
                only_a += 1
                print(f"only {a}: {lid} [{p['kind']}] {_ts(p['start'])} {p['text'][:80]}")
        for q in pb:
            only_b += 1
            print(f"only {b}: {lid} [{q['kind']}] {_ts(q['start'])} {q['text'][:80]}")
    print(f"\nmatched {same} (kind differs in {kind_diff}), only in {a}: {only_a}, only in {b}: {only_b}")


if __name__ == "__main__":
    cmd, *args = sys.argv[1:]
    {"polish": polish, "polished": polished, "recheck": recheck, "run": run, "review": review, "misses": misses,
     "compare": compare}[cmd](*args)
