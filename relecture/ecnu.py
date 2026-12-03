"""ECNU course platform (courses.ecnu.edu.cn) adapter.

The platform has no public API. These are the endpoints its own web UI calls;
see docs/ecnu-platform.md. Auth relies on HttpOnly session cookies set after SSO,
so login happens in a real browser window and we keep its cookies.
"""

from __future__ import annotations

import asyncio
import json
import time

import httpx

from .config import BROWSER_DIR, COOKIES_PATH

HOST = "https://courses.ecnu.edu.cn"
API = HOST + "/jy-application-resourcemanage"
HOME = HOST + "/jy-application-resourcemanage-ui/#/home"
UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)


class NotLoggedIn(Exception):
    pass


class PlatformError(Exception):
    pass


# ---------- login ----------

_login_lock = asyncio.Lock()


async def login(timeout_s: int = 300) -> None:
    """Open a visible browser, let the user sign in, keep the cookies."""
    from playwright.async_api import async_playwright

    async with _login_lock:
        async with async_playwright() as p:
            ctx = await p.chromium.launch_persistent_context(
                str(BROWSER_DIR), headless=False, viewport={"width": 1100, "height": 800}
            )
            try:
                page = ctx.pages[0] if ctx.pages else await ctx.new_page()
                await page.goto(HOME)
                deadline = time.monotonic() + timeout_s
                while time.monotonic() < deadline:
                    if page.url.startswith(HOST + "/jy-application-resourcemanage-ui/"):
                        # Logged in: the platform UI loaded on its own host.
                        cookies = await ctx.cookies()
                        _save_cookies(cookies)
                        if await _probe():
                            return
                    await asyncio.sleep(1)
                raise NotLoggedIn("登录超时")
            finally:
                await ctx.close()


def _save_cookies(cookies: list[dict]) -> None:
    keep = [
        {k: c[k] for k in ("name", "value", "domain", "path")}
        for c in cookies
        if c["domain"].lstrip(".").endswith("ecnu.edu.cn")
    ]
    COOKIES_PATH.write_text(json.dumps(keep))
    COOKIES_PATH.chmod(0o600)


def _jar() -> httpx.Cookies:
    jar = httpx.Cookies()
    if COOKIES_PATH.exists():
        for c in json.loads(COOKIES_PATH.read_text()):
            jar.set(c["name"], c["value"], domain=c["domain"], path=c["path"])
    return jar


def has_session() -> bool:
    return COOKIES_PATH.exists()


def logout() -> None:
    COOKIES_PATH.unlink(missing_ok=True)


# ---------- API ----------


def _get(path: str, params: dict | None = None) -> dict | list:
    with httpx.Client(cookies=_jar(), headers={"User-Agent": UA}, timeout=30) as client:
        r = client.get(API + path, params=params, follow_redirects=False)
    if r.status_code in (301, 302, 303, 307, 401) or "sso.ecnu.edu.cn" in r.headers.get("location", ""):
        raise NotLoggedIn("ECNU 登录已过期")
    if r.status_code != 200:
        raise PlatformError(f"{path} 返回 {r.status_code}")
    body = r.json()
    if isinstance(body, dict) and "data" in body and "ok" in body:
        if not body.get("ok"):
            raise PlatformError(body.get("message") or f"{path} 调用失败")
        return body["data"]
    return body


async def _probe() -> bool:
    try:
        await asyncio.to_thread(_get, "/v1/list/termYear")
        return True
    except (NotLoggedIn, PlatformError, httpx.HTTPError):
        return False


def check() -> bool:
    if not has_session():
        return False
    try:
        _get("/v1/list/termYear")
        return True
    except NotLoggedIn:
        return False


def current_term() -> str:
    terms = _get("/v1/list/termYear")
    for t in terms:
        if t.get("currentTerm"):
            return f"{t['acyeCode']}-{t['acteTerm']}"
    return ""


def my_courses() -> list[dict]:
    """Teaching classes the user is enrolled in this term."""
    data = _get(
        "/v1/group_subject_vod_list/t-1",
        {"page.pageIndex": 1, "page.pageSize": 100,
         "page.orders[0].asc": "false", "page.orders[0].field": "courBeginTime"},
    )
    return [
        {"id": r["teclId"], "name": r["subjName"], "teachers": r.get("teacNames") or []}
        for r in data.get("records", [])
    ]


def lessons(tecl_id: int) -> list[dict]:
    data = _get(
        "/v1/subject_vod_list_new",
        {"page.pageIndex": 1, "page.pageSize": 1000, "teclIds": tecl_id,
         "page.orders[0].asc": "true", "page.orders[0].field": "courBeginTime",
         "schoolOpenStatusFlag": "false"},
    )
    out = []
    for r in data.get("records", []):
        out.append({
            "id": r["id"],
            "course_id": tecl_id,
            "week": r.get("weekNumber"),
            "begin_time": r.get("courBeginTime"),
            "end_time": r.get("courEndTime"),
            "has_video": 1 if r.get("courVodOpen") == 1 and r.get("vodEnable", 1) != 0 else 0,
        })
    return out


def video_urls(lesson_id: int) -> list[dict]:
    """Signed MP4 URLs, one per camera view. Fetch fresh each time: they are signed."""
    data = _get("/v1/course_vod_urls_new", {"courseId": lesson_id})
    views = data.get("courseVodViewList") or []
    return sorted(
        ({"view": v.get("viewNum"), "url": v["url"], "seconds": v.get("vodTime")} for v in views if v.get("url")),
        key=lambda v: v["view"] or 0,
    )


def slides(lesson_id: int) -> list[dict]:
    """Slide snapshots with OCR text, when the platform has sliced the lecture."""
    try:
        data = _get("/v1/course/ai/ppt", {"courseId": lesson_id})
    except PlatformError:
        return []
    docs = (data or {}).get("docList") or []
    return [
        {"t": d.get("imageSeekTime") or 0, "image": d.get("imageUrl"), "text": d.get("ocrText") or "",
         "keywords": d.get("textKeywordList") or []}
        for d in docs
        if d.get("showFlag", True)
    ]
