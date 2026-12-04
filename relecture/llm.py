"""OpenAI-compatible chat client: lesson key points and, where the platform has none, a summary."""

from __future__ import annotations

import json
import logging
import re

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
    """The transcript as timestamped lines, merged into ~20-second chunks to save tokens."""
    out, cur, start = [], [], None
    for s in segments:
        if start is None:
            start = s["start"]
        cur.append(s["text"])
        if s["end"] - start >= 20:
            out.append(f"[{_ts(start)}] {''.join(cur)}")
            cur, start = [], None
    if cur:
        out.append(f"[{_ts(start)}] {''.join(cur)}")
    return "\n".join(out)


HEAD = """下面是一节大学课程的录音转写稿，每行开头是录音里的时间（分:秒）。转写稿由语音识别生成，有错字和断句错误。

课程：{course}
"""

# The model always sorts into all five kinds; which ones the user wants is applied to the
# result. Leaving a kind out of the prompt makes the model force those items into another.
POINTS_TASK = """
请找出老师讲到的、关于这门课怎么上和学生要做什么的事情，按下面五类分类：
- 考勤：点名、签到、考勤规则，缺勤或迟到的后果。
- 互动：课上需要学生参与的环节，比如提问、讨论、随堂小测、小组展示或汇报，包括这些环节的安排、规则、时长和计分。
- 作业：课后要学生完成、准备或提交的事，比如作业、阅读、报告、论文、项目，包括要求、提交方式和截止时间。
- 考试：期中、期末等考试的时间、形式、范围、题型和重点，以及总成绩怎么构成。
- 通知：调课、停课、补课、换教室、课程安排变动、课件和资料怎么发放等事务。

分类规则：
- 课上进行的展示、汇报，它的安排和规则归“互动”；为它在课后要准备或提交的材料归“作业”。
- 总成绩的构成（平时分、考勤、展示、期末各占多少）归“考试”。某个活动加分、扣分，归到这个活动所在的类，比如上台讲解加分归“互动”，缺勤扣分归“考勤”。
- 老师说“这里考试会考”“这是重点”归“考试”。
- 讲课内容本身不算，即使里面出现“考试”“作业”“点名”这些词。比如讲操作系统的作业调度、讲某个国家的考试制度，都不写。
- 一件事只归一类，不要重复写。

不要写这些：
- 讲课时随口的提问、反问、“理解不理解”、自问自答，以及泛泛地鼓励大家提问、多参与。只有安排了具体的参与活动（点人回答、上台讲解、分组讨论、扫码作答等），或者说了参与的规则、计分，才写。
- 课间休息、宣布下课。改了下课时间或上课安排的才写。
- 下节课讲什么内容。要求学生提前准备的才写。
- 学生展示的内容，以及老师对某次展示内容的评价。只写老师对以后展示的要求和规则。
- 老师和助教、个别同学的私下谈话或打电话，常出现在录音开头和结尾。只写对全班说的话。
- 原文太乱、看不出老师具体要求了什么的。不要在内容里写“可能是”“原文模糊”这类猜测。
- 学生的姓名。

要求：
- 只写老师明确说了的内容，不要推测。听不清或不确定的细节不要补全。
- 老师只是建议、没有要求的（比如“有兴趣可以读一读”），写清楚是建议。
- 原话怎么说就怎么概括，不要自己解释原因、补出规则或后果。
- 不要用括号或“或”列出几种可能。拿不准的细节就不写这个细节。
- 每条写成一两句完整的话，保留原话里的具体信息（日期、次数、比例、页码等）。
- time 写这件事在录音里开始被讲到的时间，用转写稿里的时间格式。
- 同一件事讲了多次，合并成一条，time 用第一次讲到的时间。
- 没有的类别不用写。整节课都没有就返回空列表。
"""

SUMMARY_TASK = """
请为这节课写一份概要：
- overview：两三句话说明这节课讲了什么。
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


def _prompt(course: str, segments: list[dict], kinds: bool, want_summary: bool) -> str:
    parts, fmt = [HEAD.format(course=course)], []
    if kinds:
        parts.append(POINTS_TASK)
        fmt.append(POINTS_FORMAT)
    if want_summary:
        parts.append(SUMMARY_TASK)
        fmt.append(SUMMARY_FORMAT)
    parts.append(TAIL.format(format="{" + ", ".join(fmt) + "}", transcript=_lines(segments)))
    return "".join(parts)


def _json(text: str) -> dict:
    text = text.strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        raise RuntimeError("大模型没有返回 JSON")
    return json.loads(text[start : end + 1])


def digest(settings: dict, course: str, segments: list[dict], want_summary: bool) -> dict:
    """Key points of every kind, plus a summary if asked. Settings choose which kinds are
    shown, not which are extracted. Returns {"points": [...] | None, "summary": {...} | None,
    "usage": {...}}; points is None when no kind is wanted at all."""
    kinds = bool(settings["llm"].get("kinds"))
    if not kinds and not want_summary:
        raise RuntimeError("设置里没有选要提取的内容")
    prompt = _prompt(course, segments, kinds, want_summary)
    r = client(settings).chat.completions.create(
        model=settings["llm"]["model"],
        messages=[{"role": "user", "content": prompt}],
        temperature=0.2,
    )
    usage = r.usage.model_dump() if r.usage else {}
    log.info("digest %s: %s", course, usage)
    data = _json(r.choices[0].message.content or "")

    points = None
    if kinds:
        points = []
        for p in data.get("points") or []:
            t = _sec(p.get("time"))
            text = (p.get("text") or "").strip()
            if text and p.get("kind") in KINDS:
                points.append({"kind": p["kind"], "start": t if t is not None else 0, "text": text})
        points.sort(key=lambda p: p["start"])

    summary = None
    if want_summary and (data.get("overview") or data.get("sections")):
        sections = []
        for s in data.get("sections") or []:
            start, end = _sec(s.get("start")), _sec(s.get("end"))
            if s.get("title") and start is not None:
                sections.append({"title": s["title"], "content": s.get("content") or "", "start": start,
                                 "end": end if end is not None else start})
        summary = {"overview": data.get("overview") or "", "sections": sections}
    return {"points": points, "summary": summary, "usage": usage}
