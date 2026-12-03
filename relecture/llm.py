"""OpenAI-compatible chat client. Used for summaries and review later; for now a connection test."""

from __future__ import annotations

from openai import OpenAI


def client(settings: dict) -> OpenAI:
    llm = settings["llm"]
    if not llm.get("base_url") or not llm.get("api_key"):
        raise RuntimeError("没有填大模型的地址或 Key")
    return OpenAI(base_url=llm["base_url"], api_key=llm["api_key"], timeout=120)


def ping(settings: dict) -> str:
    r = client(settings).chat.completions.create(
        model=settings["llm"]["model"],
        messages=[{"role": "user", "content": "回复“好”"}],
        max_tokens=10,
    )
    return (r.choices[0].message.content or "").strip()
