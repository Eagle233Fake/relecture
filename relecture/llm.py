"""OpenAI-compatible chat client: transcript polishing, course items and, where the platform
has none, a summary."""

from __future__ import annotations

import difflib
import json
import logging
import time
import re
from concurrent.futures import ThreadPoolExecutor

from openai import OpenAI

log = logging.getLogger("relecture.llm")

# What students most need from a lecture besides its content, and what platform
# summaries leave out: things the teacher says about the course itself.
KINDS = ["考勤", "互动", "作业", "考试", "通知"]


def client(settings: dict) -> OpenAI:
    llm = settings["llm"]
    if not llm.get("base_url") or not llm.get("api_key"):
        raise RuntimeError("没有填大模型的地址或 Key")
    # ChatECNU answers 429 above a few concurrent requests; the client backs off and retries.
    return OpenAI(base_url=llm["base_url"], api_key=llm["api_key"], timeout=600, max_retries=5)


def ping(settings: dict) -> str:
    r = client(settings).chat.completions.create(
        model=settings["llm"]["model"],
        messages=[{"role": "user", "content": "回复“好”"}],
        max_tokens=10,
    )
    return (r.choices[0].message.content or "").strip()


def _ts(sec: float) -> str:
    sec = int(sec)
    return f"{sec // 60:02d}:{sec % 60:02d}"


def _sec(ts) -> float | None:
    if isinstance(ts, (int, float)):
        return float(ts)
    m = re.fullmatch(r"\s*(?:(\d+):)?(\d+):(\d+)\s*", str(ts or ""))
    if not m:
        return None
    h, mi, s = (int(x) if x else 0 for x in m.groups())
    return h * 3600 + mi * 60 + s


def _lines(segments: list[dict]) -> str:
    """The transcript as timestamped lines, merged into ~20-second chunks to save tokens. When
    a class has several periods, a marker line shows where each one starts."""
    out, cur, start, part = [], [], None, None

    def flush():
        if cur:
            out.append(f"[{_ts(start)}] {''.join(cur)}")

    for s in segments:
        if s.get("part") != part:
            flush()
            cur, start, part = [], None, s.get("part")
            if part:  # not before the first period
                out.append(f"——第{part + 1}节——")
        if start is None:
            start = s["start"]
        cur.append(s["text"])
        if s["end"] - start >= 20:
            flush()
            cur, start = [], None
    flush()
    return "\n".join(out)


HEAD = """下面是{what}，每行开头是录音里的时间（分:秒）。转写稿由语音识别生成，可能有错字和断句错误。{parts}

课程：{course}
"""
PARTS = "这次课连着上了几节，中间有课间休息，“——第2节——”这样的行标出每节开始的位置。"

# The model always sorts into all five kinds; which ones the user wants is applied to the
# result. Leaving a kind out of the prompt makes the model force those items into another.
POINTS_TASK = """
请找出老师讲到的、关于这门课怎么上和学生要做什么的事情，按下面五类分类：
- 考勤：点名、签到、考勤规则，缺勤或迟到的后果，以及老师对出勤情况的提醒（比如今天空座多，要大家按时来）。
- 互动：课上需要学生参与的环节，比如提问、讨论、随堂小测、小组展示或汇报，包括这些环节的安排、规则、时长和计分。
- 作业：课后要学生完成、准备或提交的事，比如作业、阅读、报告、论文、项目，包括要求、提交方式和截止时间。
- 考试：期中、期末等考试的时间、形式、范围、题型和重点，以及总成绩怎么构成。
- 通知：调课、停课、补课、换教室、课程安排变动、课件和资料怎么发放等事务。

分类规则：
- 课上进行的展示、汇报，它的安排和规则归“互动”；为它在课后要准备或提交的材料归“作业”。
- 总成绩的构成（平时分、考勤、展示、期末各占多少）归“考试”。某个活动加分、扣分，归到这个活动所在的类，比如上台讲解加分归“互动”，缺勤扣分归“考勤”。
- 老师说“这里考试会考”“这是重点”归“考试”。
- 老师讲总成绩、平时分怎么算时，每一部分和它的比例、分值、怎么加分扣分都要写全，比如“平时分占 40%，其中考勤 10%、作业 20%、课堂展示 10%”。原话只说了“平时分比较重”这种概括的，才照概括写。
- 老师说到自己一贯的做法和要求，比如每次都点名或者不点名、会随机叫人回答、迟到几次算缺勤、作业能不能晚交、上课能不能用手机、希望大家怎么回答问题，照原话写清楚，按内容归到对应的类。
- “点名”只指把全班的名字挨个念一遍：老师一个接一个念名字，学生答“到”。老师不一定会说“点名”两个字，转写稿里名字也常被识别成乱七八糟的词，一连串人名或“××到”出现时就要想到点名。归“考勤”，time 用开始念名字的时间。
- 老师只叫一两个学生起来回答问题，不算点名，这一条里不能出现“点名”两个字。比如原文是“张三来了吗？没来是吧？那就算缺席了。李四来了吗？”，要写“老师叫学生回答问题时，被叫到的学生不在，老师说算缺席”，不能写“老师点名时……”。叫到的人不在，老师说记缺席、扣分之类的，归“考勤”，写清楚是叫学生回答问题时，被叫到的人不在会怎样。没说后果的，按“互动”的规则处理。
- 名单、学籍、选课名单上缺人怎么处理，也归“考勤”。
- 讲课内容本身不算，即使里面出现“考试”“作业”“点名”这些词。比如讲操作系统的作业调度、讲某个国家的考试制度，都不写。
- 一件事只归一类，不要重复写。
- 同一个活动（一次随堂练习、一次分组讨论、一轮展示）的安排、题目、时长、提交方式和计分写成一条，不要拆成几条。中间夹着别的话、过几分钟才补充的细节，也并进这一条。
- 老师让全班课后去做一件具体的事，比如回去推导某个结论、看某一部分内容、做某道练习、检查某段代码，归“作业”，即使说得很随口。

不要写这些：
- 讲课时随口的提问、反问、“理解不理解”、自问自答，以及泛泛地鼓励大家提问、多参与。只有安排了具体的参与活动（点人回答、上台讲解、分组讨论、扫码作答等），或者说了参与的规则、计分，才写。
- 课间休息、宣布下课。改了下课时间或上课安排的才写。
- 下节课讲什么内容。要求学生提前准备的才写。
- 学生展示的内容，以及老师对某次展示内容的评价。只写老师对以后展示的要求和规则。
- 老师和助教、个别同学的私下谈话或打电话，常出现在录音开头和结尾。只写对全班说的话。
- 原文太乱、看不出老师具体要求了什么的。不要在内容里写“可能是”“原文模糊”这类猜测。
- 学生的姓名。
- 老师对学生的表扬和点评。
- 只说某个知识点重要、值得了解，或者“感兴趣可以去看看”，没说具体要看什么、做什么的。

要求：
- 只写老师明确说了的内容，不要推测。听不清或不确定的细节不要补全。
- 老师只是建议、没有要求的（比如推荐读某本书），写清楚是建议。
- 原话怎么说就怎么概括，不要自己解释原因、补出规则或后果。
- 不要用括号或“或”列出几种可能。拿不准的细节就不写这个细节。
- 每条写成一两句完整的话，写清楚这件事是在什么情况下、对谁说的，不要只写一个结论。保留原话里的具体信息（日期、次数、比例、页码等）。
- time 写这件事在录音里开始被讲到的时间，用转写稿里的时间格式。
- 同一件事讲了多次，合并成一条，time 用第一次讲到的时间。
- 没有的类别不用写。一件都没有就返回空列表。
"""

CLASS_TASK = """
请用三到五句话概括这次课：讲了哪些主题，按什么顺序展开，重点是什么。不要写课程事务（考勤、作业、考试安排），只写讲课内容。
"""
CLASS_FORMAT = '"overview": "……"'

SUMMARY_TASK = """
请为这节课写一份概要：
- overview：两三句话说明这次课讲了什么。
- sections：按讲课的先后分成几段（一般 3 到 8 段），每段有标题、两三句内容说明和起止时间。
"""

TAIL = """
只输出一个 JSON 对象，不要输出别的内容。格式：
{format}

转写稿：
{transcript}"""

POINTS_FORMAT = '"points": [{"kind": "考勤|互动|作业|考试|通知", "time": "12:34", "text": "……"}]'
SUMMARY_FORMAT = ('"overview": "……", '
                  '"sections": [{"title": "……", "content": "……", "start": "00:40", "end": "18:20"}]')


def _prompt(course: str, segments: list[dict], task: str, fmt: str, what: str) -> str:
    several = len({seg.get("part") for seg in segments}) > 1 or any(seg.get("part") for seg in segments)
    return (HEAD.format(what=what, parts=PARTS if several else "", course=course) + task
            + TAIL.format(format="{" + fmt + "}", transcript=_lines(segments)))


class BadReply(RuntimeError):
    """The model's reply wasn't the JSON asked for."""


def _repair(text: str) -> str:
    """Escape double quotes the model left bare inside a string, as in "老师说"不交作业"会扣分".
    A quote inside a string closes it only when what follows is , : } ] or the end."""
    out, in_str, i = [], False, 0
    while i < len(text):
        ch = text[i]
        if in_str and ch == "\\":
            out.append(text[i:i + 2])
            i += 2
            continue
        if ch == '"':
            if not in_str:
                in_str = True
            else:
                rest = text[i + 1:].lstrip()
                if not rest or rest[0] in ",:}]":
                    in_str = False
                else:
                    out.append('\\"')
                    i += 1
                    continue
        out.append(ch)
        i += 1
    return "".join(out)


def _json(text: str) -> dict:
    text = text.strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    starts = [i for i in (text.find("{"), text.find("[")) if i >= 0]
    if not starts:
        raise BadReply("no JSON")
    start = min(starts)
    # Read the first value and ignore anything the model wrote after it.
    for candidate in (text, _repair(text)):
        try:
            value = json.JSONDecoder().raw_decode(candidate, start)[0]
        except json.JSONDecodeError:
            continue
        # Asked for {"points": [...]}, the model sometimes answers with the bare list,
        # most often [] for a stretch with nothing to report.
        return {"points": value} if isinstance(value, list) else value
    raise BadReply("unreadable JSON")


# One class is often several 45-minute periods recorded separately. Their transcripts are laid
# end to end on one timeline, so items and the summary cover the class as a whole.
#
# Items are extracted from 15-minute windows rather than the whole class at once: in one long
# request the model misses things said in passing (a group password, a reading assignment),
# and which ones it misses changes from run to run. Windows overlap by a minute so an item
# said across a boundary is seen whole by one of them; the merge drops the copies.

WINDOW = 15 * 60
OVERLAP = 60


def _timeline(parts: list[list[dict]], starts: list[float] | None = None) -> tuple[list[float], list[dict]]:
    """Each period's offset on the joint timeline, and every segment moved onto it. `starts`
    are the periods' scheduled starts in seconds from the first; without them the periods
    are laid end to end."""
    offsets, joined, at = [], [], 0.0
    for i, segs in enumerate(parts):
        if starts is not None:
            at = max(at, starts[i])
        offsets.append(at)
        joined += [{**seg, "start": seg["start"] + at, "end": seg["end"] + at, "part": i} for seg in segs]
        if segs:
            at += max(seg["end"] for seg in segs) + 1
    return offsets, joined


def _windows(segments: list[dict]) -> list[list[dict]]:
    if not segments:
        return []
    end, a, out = segments[-1]["end"], segments[0]["start"], []
    while a < end:
        b = a + WINDOW
        if end - b < 5 * 60:  # don't leave a few minutes on their own
            b = end + 1
        window = [seg for seg in segments if a - OVERLAP <= seg["start"] < b]
        if window:  # a stretch with nothing said, such as a period that transcribed empty
            out.append(window)
        a = b
    return out


def _same(a: dict, b: dict) -> bool:
    if a["kind"] != b["kind"]:
        return False
    sim = difflib.SequenceMatcher(None, a["text"], b["text"]).ratio()
    return sim >= 0.6 or (abs(a["start"] - b["start"]) <= 2 * OVERLAP and sim >= 0.35)


def _merge(points: list[dict]) -> list[dict]:
    """One item per thing said: copies from overlapping windows, or the same item repeated
    later, keep the earliest time and the fuller wording."""
    out: list[dict] = []
    for p in sorted(points, key=lambda p: p["start"]):
        dup = next((q for q in out if _same(q, p)), None)
        if dup is None:
            out.append(dict(p))
        elif len(p["text"]) > len(dup["text"]):
            dup["text"] = p["text"]
    return out


def explain(e: Exception) -> str:
    """What went wrong talking to the model, said plainly, for the 整理失败 line."""
    import openai

    if isinstance(e, BadReply) and "“整理”" in str(e):
        return str(e)
    if isinstance(e, openai.AuthenticationError):
        return "大模型的 Key 不对或已失效。"
    if isinstance(e, openai.RateLimitError):
        return "大模型这会儿请求太多或额度用完了，过一会儿再点“整理”。"
    if isinstance(e, (openai.APIConnectionError, openai.APITimeoutError)):
        return "连不上大模型服务，检查网络后再点“整理”。"
    if isinstance(e, openai.APIStatusError):
        return f"大模型服务出错（{e.status_code}），过一会儿再点“整理”。"
    return str(e)


ASK_TRIES = 3
BUSY_WAITS = (10, 30, 60)  # seconds to wait when the service says too many requests


def _ask(settings: dict, prompt: str) -> tuple[dict, dict]:
    """Ask for a JSON answer. A reply that can't be read is asked for again: the next one is
    usually fine."""
    import openai

    for attempt in range(ASK_TRIES):
        for wait in BUSY_WAITS + (None,):
            try:
                r = client(settings).chat.completions.create(
                    model=settings["llm"]["model"],
                    messages=[{"role": "user", "content": prompt}],
                    temperature=0.2,
                )
                break
            except openai.RateLimitError:
                # ChatECNU allows a few requests at a time; the app's other work may hold them.
                if wait is None:
                    raise
                log.info("LLM busy, waiting %ss", wait)
                time.sleep(wait)
        usage = r.usage.model_dump() if r.usage else {}
        reply = r.choices[0].message.content or ""
        try:
            return _json(reply), usage
        except BadReply:
            log.warning("unreadable LLM reply (try %d): %r", attempt + 1, reply[:2000])
    raise BadReply("大模型返回的内容格式不对，连试 3 次都这样。过一会儿再点“整理”。")


def _window_points(settings: dict, course: str, segs: list[dict]) -> tuple[list[dict], dict]:
    what = f"大学课程录音转写稿中的一段（{_ts(segs[0]['start'])} 到 {_ts(segs[-1]['end'])}）"
    data, usage = _ask(settings, _prompt(course, segs, POINTS_TASK, POINTS_FORMAT, what))
    points = []
    for p in data.get("points") or []:
        t = _sec(p.get("time"))
        text = (p.get("text") or "").strip()
        if text and p.get("kind") in KINDS:
            points.append({"kind": p["kind"], "start": t if t is not None else segs[0]["start"], "text": text})
    return points, usage


def _summary(settings: dict, course: str, segs: list[dict]) -> tuple[dict | None, dict]:
    data, usage = _ask(settings, _prompt(course, segs, SUMMARY_TASK, SUMMARY_FORMAT, "一次大学课程的录音转写稿"))
    if not (data.get("overview") or data.get("sections")):
        return None, usage
    sections = []
    for sec in data.get("sections") or []:
        start, end = _sec(sec.get("start")), _sec(sec.get("end"))
        if sec.get("title") and start is not None:
            sections.append({"title": sec["title"], "content": sec.get("content") or "", "start": start,
                             "end": end if end is not None else start})
    return {"overview": data.get("overview") or "", "sections": sections}, usage


def _part_of(offsets: list[float], t: float) -> int:
    return max((i for i, o in enumerate(offsets) if o <= t), default=0)


def summarize(settings: dict, course: str, segments: list[dict]) -> dict | None:
    """One period's summary: an overview and timed sections, times in its own recording."""
    out, usage = _summary(settings, course, segments)
    log.info("summary %s: %s", course, usage)
    return out


def _overview(settings: dict, course: str, segs: list[dict]) -> tuple[str, dict]:
    data, usage = _ask(settings, _prompt(course, segs, CLASS_TASK, CLASS_FORMAT, "一次大学课程的录音转写稿"))
    return (data.get("overview") or "").strip(), usage


COURSE_TASK = """
下面是一门大学课程各次课的课程事项，由大模型从每次课的录音转写稿里提取，按上课时间排列，每条有编号。没有事项的课也列出来了。请据此整理这门课的要求，给上这门课的学生看：
- grading 成绩构成：总成绩由哪些部分组成，各占多少。
- regular 平时分：平时分由哪些部分组成、各占多少，怎么加分、扣分。
- exam 考试：期中、期末等考试的时间、形式、范围、题型、重点。
- attendance 考勤：老师点没点过名，在哪几次课点的；有没有别的查人方式，比如叫学生回答问题时人不在就算缺席；缺勤、迟到的后果。“点名”只指把全班的名字念一遍，叫个别学生回答问题不叫点名。
- interaction 课堂互动：分组、展示、上台讲解、提问等活动怎么安排、怎么计分。
- homework 作业：作业、阅读、报告、项目的要求、提交方式和截止时间。
- habits 老师的要求和习惯：上面几项没写到的、老师一贯的做法和偏好。

要求：
- 只根据这些课程事项写，不要推测，不要补出没说过的规则、比例或日期。
- 比例、分值、次数、日期、截止时间要写全。
- 同一件事前后说法不一样，以后面的课为准，并写明是哪次课改的。
- 事项里写的“点名”，要是看得出只是叫个别学生回答问题，就不算点名。
- 考勤要看全部 {n} 次课：没有一次课有点名的事项，就写“录到的 {n} 次课都没有点名”；点过的，写在哪几次课点的。
- 每条写成一两句完整的话，refs 写依据的事项编号。
- 某一项从来没有提到，就给空列表，不要写“没有提到”。
"""
COURSE_FORMAT = ('"grading": [{"text": "……", "refs": ["P3", "P12"]}], "regular": [], "exam": [], '
                 '"attendance": [], "interaction": [], "homework": [], "habits": []')
COURSE_KEYS = ("grading", "regular", "exam", "attendance", "interaction", "homework", "habits")


def course_overview(settings: dict, course: str, classes: list[list[dict]]) -> dict:
    """The course's requirements, written from every class's course items. `classes` are lists
    of lessons with `id`, `begin_time` and `points`. Each line of the result names the items
    it rests on as [{"lesson", "start"}] so the page can link to them."""
    lines, refs = [], {}
    for i, lessons in enumerate(classes, 1):
        day = (lessons[0]["begin_time"] or "")[:10]
        lines.append(f"第{i}次课 {day}" + (f"（{len(lessons)}节连上）" if len(lessons) > 1 else ""))
        items = [(j, l, p) for j, l in enumerate(lessons) for p in l["points"]]
        if not items:
            lines.append("  （没有课程事项）")
        for j, l, p in items:
            key = f"P{len(refs) + 1}"
            refs[key] = {"lesson": l["id"], "start": p["start"]}
            where = f"第{j + 1}节 " if len(lessons) > 1 else ""
            lines.append(f"  [{key}] {where}{_ts(p['start'])} {p['kind']}：{p['text']}")
    prompt = (f"课程：{course}\n" + COURSE_TASK.format(n=len(classes))
              + TAIL.replace("转写稿：", "课程事项：").format(format="{" + COURSE_FORMAT + "}", transcript="\n".join(lines)))
    data, usage = _ask(settings, prompt)
    log.info("course overview %s: %s", course, usage)
    out = {}
    for k in COURSE_KEYS:
        out[k] = [{"text": str(it.get("text", "")).strip(),
                   "refs": [refs[r] for r in it.get("refs") or [] if r in refs]}
                  for it in data.get(k) or [] if isinstance(it, dict) and str(it.get("text", "")).strip()]
    out["classes"] = len(classes)
    return out


def digest(settings: dict, course: str, parts: list[list[dict]], want_overview: bool,
           starts: list[float] | None = None, workers: int = 2) -> dict:
    """Course items of every kind for one class, given the texts of its periods (each cut to
    its own part of the recording) and, if known, when each period starts in seconds from the
    first; plus, if asked, an overview of the whole class. Settings choose which kinds are
    shown, not which are extracted. Returns {"points": [[...] per period], "overview": str |
    None, "usage": {...}}; item times are within each period's own recording."""
    offsets, joined = _timeline(parts, starts)
    usage: dict = {}

    def add(u: dict) -> None:
        for k in ("prompt_tokens", "completion_tokens"):
            usage[k] = usage.get(k, 0) + (u.get(k) or 0)

    with ThreadPoolExecutor(workers) as pool:
        overview_job = pool.submit(_overview, settings, course, joined) if want_overview else None
        found = list(pool.map(lambda w: _window_points(settings, course, w), _windows(joined)))
        overview, u = overview_job.result() if overview_job else (None, {})
    add(u)
    for _, u in found:
        add(u)
    log.info("digest %s: %d periods, %s", course, len(parts), usage)

    points: list[list[dict]] = [[] for _ in parts]
    for p in _merge([p for ps, _ in found for p in ps]):
        i = _part_of(offsets, p["start"])
        points[i].append({**p, "start": max(0.0, p["start"] - offsets[i])})
    return {"points": points, "overview": overview or None, "usage": usage}


# ---------- transcript polishing ----------
#
# Speech recognition gets homophones, technical terms and punctuation wrong. The model fixes
# the text line by line; each line keeps its own timestamps, so the reader, slides and key
# points stay aligned. Lines go out in numbered chunks and come back by number; a line that is
# missing or changed beyond recognition keeps its original text.

POLISH_PROMPT = """下面是一节大学课程录音的语音识别结果，每行开头是编号。识别结果有错别字、同音字、专有名词错误和标点错误。

课程：{course}
{glossary}
请逐行改正：
- 改正错别字、同音字和识别错的专有名词，补全和改正标点。
- 去掉没有意义的口头禅和重复的字词，比如“呃”“啊”“就是就是”，但保留老师说话的语气和意思。
- 不要改写句子，不要总结，不要增加原文没有的内容，不要删掉有意义的内容。
- 实在看不出原意的地方保持原样。
- 每行单独改，不要把一行的内容挪到别的行，也不要合并或拆分行。

按原来的编号逐行输出，格式是“编号|改好的文本”，每行一条，不要输出别的内容。

{lines}"""

CHUNK_LINES = 120  # ~3000 Chinese characters: short enough that the model doesn't drop lines


def _glossary(keywords: list[str]) -> str:
    words = list(dict.fromkeys(k.strip() for k in keywords if k and 1 < len(k.strip()) <= 20))[:80]
    return f"这节课幻灯片上出现的词（可以用来改正专有名词）：{'、'.join(words)}\n" if words else ""


def _syllables(text: str) -> list[str]:
    from pypinyin import lazy_pinyin

    return lazy_pinyin(text, errors="ignore")  # Chinese characters only, tone dropped


def _sim(old: str, new: str, old_syl: list[str], new_syl: list[str]) -> float:
    """How alike two lines sound. Recognition errors keep the sound and change the
    characters ("法院未由至答辩局" for 百年未有之大变局), so lines are compared by pinyin;
    lines without Chinese fall back to their characters."""
    from difflib import SequenceMatcher

    if len(new) > len(old) * 1.6 + 10:
        return 0.0
    if old_syl and new_syl:
        return SequenceMatcher(None, old_syl, new_syl, autojunk=False).ratio()
    return SequenceMatcher(None, old, new, autojunk=False).ratio()


MIN_SIM = 0.5  # below this a corrected line is a different sentence, not a fix


def _align(src: list[str], out: list[str]) -> list[str | None]:
    """Match the model's output lines to the source lines in order, by sound.

    The model sometimes drops or merges a line and then numbers everything after it one
    off, so its line numbers can't be trusted: "这个人呢最早是学什么的呢？" came back as the
    next line, "他是学动物学的". Aligning like a diff puts each output line back on the
    line it corrects; output that sounds like no source line is dropped. Returns, for each
    source line, its correction or None."""
    n, m = len(src), len(out)
    ss, os_ = [_syllables(t) for t in src], [_syllables(t) for t in out]
    gain = [[_sim(src[i], out[j], ss[i], os_[j]) - MIN_SIM for j in range(m)] for i in range(n)]
    best = [[0.0] * (m + 1) for _ in range(n + 1)]
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            best[i][j] = max(best[i - 1][j], best[i][j - 1], best[i - 1][j - 1] + max(gain[i - 1][j - 1], -1))
    result: list[str | None] = [None] * n
    i, j = n, m
    while i and j:
        g = gain[i - 1][j - 1]
        if g >= 0 and best[i][j] == best[i - 1][j - 1] + g:
            result[i - 1] = out[j - 1]
            i, j = i - 1, j - 1
        elif best[i][j] == best[i - 1][j]:
            i -= 1
        else:
            j -= 1
    return result


def polish(settings: dict, course: str, segments: list[dict], keywords: list[str],
           workers: int = 2) -> tuple[list[dict], dict]:
    """A copy of `segments` with corrected text, and stats: lines changed, kept (no usable
    correction), output lines dropped, usage."""
    from concurrent.futures import ThreadPoolExecutor

    glossary = _glossary(keywords)
    chunks = [list(range(i, min(i + CHUNK_LINES, len(segments)))) for i in range(0, len(segments), CHUNK_LINES)]
    c = client(settings)

    def one(ids: list[int]) -> tuple[dict[int, str], list[str], dict]:
        lines = "\n".join(f"{i}|{segments[i]['text']}" for i in ids)
        r = c.chat.completions.create(
            model=settings["llm"]["model"],
            messages=[{"role": "user", "content": POLISH_PROMPT.format(course=course, glossary=glossary, lines=lines)}],
            temperature=0.1,
        )
        out = []
        for line in (r.choices[0].message.content or "").splitlines():
            m = re.match(r"\s*\d+\s*[|｜]\s*(.*)$", line)
            if m and m.group(1).strip():
                out.append(m.group(1).strip())
        src = [segments[i]["text"] for i in ids]
        matched = _align(src, out)
        used = set(t for t in matched if t is not None)
        dropped = [t for t in out if t not in used]
        return {i: t for i, t in zip(ids, matched) if t is not None}, dropped, (r.usage.model_dump() if r.usage else {})

    fixed: dict[int, str] = {}
    dropped: list[str] = []
    usage = {"prompt_tokens": 0, "completion_tokens": 0}
    with ThreadPoolExecutor(workers) as pool:
        for out, d, u in pool.map(one, chunks):
            fixed.update(out)
            dropped += d
            for k in usage:
                usage[k] += u.get(k) or 0

    result, stats = [], {"lines": len(segments), "changed": 0, "kept": 0, "dropped": len(dropped), "usage": usage}
    for i, s in enumerate(segments):
        new = fixed.get(i)
        if new is None:
            stats["kept"] += 1
            new = s["text"]
        elif new != s["text"]:
            stats["changed"] += 1
        result.append({**s, "text": new})
    log.info("polish %s: %s", course, stats)
    return result, {**stats, "dropped_lines": dropped}


# ---------- ChatECNU's chat models ----------
#
# The platform's /models lists names only. Which model each name runs on is in the "底层模型"
# row of the model table on its developer docs, which need no login; the status page does.

ECNU_DOCS = "https://developer.ecnu.edu.cn/vitepress/llm/model.html"
# Compared on real classes (2026-12-11): it finds more course items and costs about a quarter.
ECNU_RECOMMENDED = "ecnu-plus"
_ecnu_cache: tuple[float, list[dict]] = (0.0, [])


def ecnu_models() -> list[dict]:
    """[{"id": "ecnu-max", "base": "DeepSeek-…"}, …] read from the docs, kept for an hour."""
    import html

    import httpx

    global _ecnu_cache
    if _ecnu_cache[1] and time.time() - _ecnu_cache[0] < 3600:
        return _ecnu_cache[1]
    page = httpx.get(ECNU_DOCS, timeout=10, follow_redirects=True).raise_for_status().text
    i = page.find("底层模型</td>")
    if i < 0:
        return []
    table = page[page.rfind("<table", 0, i):page.find("</table>", i)]
    rows = [[html.unescape(re.sub(r"<[^>]+>", "", c)).strip() for c in re.findall(r"<t[hd][^>]*>(.*?)</t[hd]>", r, re.S)]
            for r in re.findall(r"<tr>(.*?)</tr>", table, re.S)]
    names = next((r[1:] for r in rows if r and r[0] == "模型"), [])
    bases = next((r[1:] for r in rows if r and r[0] == "底层模型"), [])
    out = [{"id": n, "base": b, "recommended": n == ECNU_RECOMMENDED} for n, b in zip(names, bases) if n]
    _ecnu_cache = (time.time(), out)
    return out
