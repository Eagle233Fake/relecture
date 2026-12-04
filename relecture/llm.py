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


PROMPT = """下面是一节大学课程的录音转写稿，每行开头是录音里的时间（分:秒）。转写稿由语音识别生成，有错字和断句错误。

课程：{course}

请找出老师讲到的下面几类事情：
- 考勤：点名、签到、考勤规则、缺勤的后果
- 互动：课上提问、讨论、小测、小组展示等需要学生参与的环节，以及参与的规则或计分
- 作业：布置的作业、阅读任务、报告或论文，包括要求、提交方式和截止时间
- 考试：考试时间、形式、范围、重点，成绩构成
- 通知：调课、停课、换教室、课程安排等事务通知

要求：
- 只写老师明确说了的内容，不要推测。听不清或不确定的细节不要补全。
- 每条写成一两句完整的话，保留原话里的具体信息（日期、次数、比例、页码等）。
- time 写这件事在录音里开始被讲到的时间，用转写稿里的时间格式。
- 同一件事讲了多次，合并成一条，time 用第一次讲到的时间。
- 没有的类别不用写。整节课都没有就返回空列表。
{summary_task}
只输出一个 JSON 对象，不要输出别的内容。格式：
{format}

转写稿：
{transcript}"""

SUMMARY_TASK = """
另外，请为这节课写一份概要：
- overview：两三句话说明这节课讲了什么。
- sections：按讲课的先后分成几段（一般 3 到 8 段），每段有标题、两三句内容说明和起止时间。
"""

FORMAT_POINTS = '{"points": [{"kind": "考勤|互动|作业|考试|通知", "time": "12:34", "text": "……"}]}'
FORMAT_BOTH = (
    '{"points": [{"kind": "考勤|互动|作业|考试|通知", "time": "12:34", "text": "……"}], '
    '"overview": "……", "sections": [{"title": "……", "content": "……", "start": "00:40", "end": "18:20"}]}'
)


def _json(text: str) -> dict:
    text = text.strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        raise RuntimeError("大模型没有返回 JSON")
    return json.loads(text[start : end + 1])


def digest(settings: dict, course: str, segments: list[dict], want_summary: bool) -> dict:
    """Key points about attendance, homework, exams and the like; plus a summary if asked.
    Returns {"points": [...], "summary": {...} | None, "usage": {...}}."""
    prompt = PROMPT.format(
        course=course,
        summary_task=SUMMARY_TASK if want_summary else "",
        format=FORMAT_BOTH if want_summary else FORMAT_POINTS,
        transcript=_lines(segments),
    )
    r = client(settings).chat.completions.create(
        model=settings["llm"]["model"],
        messages=[{"role": "user", "content": prompt}],
        temperature=0.2,
    )
    usage = r.usage.model_dump() if r.usage else {}
    log.info("digest %s: %s", course, usage)
    data = _json(r.choices[0].message.content or "")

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
