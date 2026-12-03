"""ECNU course platform (courses.ecnu.edu.cn) adapter.

The platform has no public API. These are the endpoints its own web UI calls;
see docs/ecnu-platform.md. Auth relies on HttpOnly session cookies set after SSO,
so login happens in a real browser window and we keep its cookies.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time

import httpx

from .config import BROWSER_DIR, SESSION_PATH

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
#
# The platform UI keeps a JWT in sessionStorage and sends it as a `jwt-token` header,
# alongside session cookies set on courses.ecnu.edu.cn and .ecnu.edu.cn. After the user
# signs in once in a visible window, we save the JWT plus the browser's full storage
# state (cookies of every ecnu.edu.cn host, session cookies included). When the JWT
# expires, a headless browser loaded with that state reopens the platform; if the SSO
# session is still alive on the server, a new JWT comes back without a password.

JWT_KEY = "jy-application-resourcemanage-ui_STORAGE_KEY_JWT_TOKEN"
log = logging.getLogger("relecture.ecnu")


class NeedInteractive(Exception):
    pass


async def login(headless: bool = False, timeout_s: int = 300) -> None:
    from playwright.async_api import async_playwright

    async with async_playwright() as p:
        if headless:
            if not SESSION_PATH.exists():
                raise NeedInteractive()
            browser = await p.chromium.launch(headless=True)
            ctx = await browser.new_context(storage_state=_session().get("state"), user_agent=UA)
        else:
            browser = None
            ctx = await p.chromium.launch_persistent_context(
                str(BROWSER_DIR), headless=False, user_agent=UA, viewport={"width": 1100, "height": 800}
            )
        try:
            page = ctx.pages[0] if ctx.pages else await ctx.new_page()
            await page.goto(HOME)
            deadline = time.monotonic() + (25 if headless else timeout_s)
            nudge_after, last_url = 0.0, ""
            while time.monotonic() < deadline:
                try:
                    url = page.url
                    if url.startswith(HOST + "/jy-application-resourcemanage-ui/"):
                        jwt = await page.evaluate(f"sessionStorage.getItem('{JWT_KEY}')")
                        if jwt:
                            _save_session(jwt, await ctx.storage_state())
                            if await _probe():
                                return
                            log.warning("got JWT but API probe failed")
                    elif headless and "sso.ecnu.edu.cn/login" in url:
                        raise NeedInteractive()
                    elif "sso-self.ecnu.edu.cn" in url:
                        # SSO sometimes lands on its self-service portal instead of
                        # following the service redirect, and stays on
                        # /cas-success/?ticket=... Jumping away during the ticket exchange
                        # logs the user out, so wait until the URL has sat still for a few
                        # seconds, then open the platform again; SSO is signed in by then.
                        if url != last_url:
                            last_url, nudge_after = url, time.monotonic() + 4
                        elif time.monotonic() > nudge_after:
                            nudge_after = time.monotonic() + 30
                            await page.goto(HOME)
                except NeedInteractive:
                    raise
                except Exception:
                    pass  # page navigating
                if not ctx.pages:
                    raise NotLoggedIn("登录窗口被关闭")
                await asyncio.sleep(1)
            raise NeedInteractive() if headless else NotLoggedIn("登录超时")
        finally:
            await ctx.close()
            if browser:
                await browser.close()


def refresh() -> bool:
    """Try to get a fresh JWT from the saved SSO session, without showing a window."""
    try:
        asyncio.run(login(headless=True))
        return True
    except Exception as e:
        log.info("silent refresh failed: %r", e)
        return False


def _save_session(jwt: str, state: dict) -> None:
    state = {
        "cookies": [c for c in state.get("cookies", []) if c["domain"].lstrip(".").endswith("ecnu.edu.cn")],
        "origins": [],
    }
    SESSION_PATH.write_text(json.dumps({"jwt": jwt, "state": state}))
    SESSION_PATH.chmod(0o600)


def _session() -> dict:
    return json.loads(SESSION_PATH.read_text()) if SESSION_PATH.exists() else {}


def has_session() -> bool:
    return SESSION_PATH.exists()


def logout() -> None:
    SESSION_PATH.unlink(missing_ok=True)


# ---------- API ----------


def _request(path: str, params: dict | None) -> httpx.Response:
    sess = _session()
    jar = httpx.Cookies()
    for c in sess.get("state", {}).get("cookies", []):
        jar.set(c["name"], c["value"], domain=c["domain"], path=c["path"])
    headers = {"User-Agent": UA, "jwt-token": sess.get("jwt", ""), "Accept": "application/json"}
    with httpx.Client(cookies=jar, headers=headers, timeout=30) as client:
        return client.get(API + path, params=params, follow_redirects=False)


def _expired(r: httpx.Response) -> bool:
    if r.status_code in (301, 302, 303, 307, 401):
        return True
    return "sso.ecnu.edu.cn" in r.headers.get("location", "")


def _get(path: str, params: dict | None = None, _retry: bool = True) -> dict | list:
    if not has_session():
        raise NotLoggedIn("还没有登录 ECNU")
    r = _request(path, params)
    if _expired(r):
        if _retry and refresh():
            return _get(path, params, _retry=False)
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
        await asyncio.to_thread(_get, "/v1/list/termYear", None, False)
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
