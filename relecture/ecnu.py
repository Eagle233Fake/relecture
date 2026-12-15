"""ECNU course platform (courses.ecnu.edu.cn) adapter.

The platform has no public API. These are the endpoints its own web UI calls;
see docs/ecnu-platform.md. Auth relies on HttpOnly session cookies set after SSO,
so login happens in a Relecture window and we keep its cookies.
"""

from __future__ import annotations

import json
import logging
import threading
import time

import httpx

from .config import SESSION_PATH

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
# alongside session cookies set on courses.ecnu.edu.cn and .ecnu.edu.cn. The user signs
# in inside a Relecture window (a system WebKit view whose cookies persist between
# launches); we then save the JWT plus the platform's cookies. When the JWT expires, a
# hidden window reopens the platform: if the SSO session is still alive, a new JWT comes
# back without a password. Only when that fails does the user see the login window again.

JWT_KEY = "jy-application-resourcemanage-ui_STORAGE_KEY_JWT_TOKEN"
UI = HOST + "/jy-application-resourcemanage-ui/"
# Start from the site root, not the UI. The root sits behind the identity gateway (sfwg), which
# sends a browser without its cookie through SSO and back; only then can the UI's own API calls
# get through. The UI itself is served without the gateway: opened directly without that cookie,
# its first API call fails and it runs its logout instead of a login.
ENTRY = HOST + "/"
log = logging.getLogger("relecture.ecnu")


class NeedInteractive(Exception):
    pass


def login(hidden: bool = False, timeout_s: int = 300) -> None:
    """Open the platform in a Relecture window and wait until the user is signed in."""
    import webview

    if not webview.windows:
        raise NotLoggedIn("请在 Relecture 应用里登录")
    if not hidden:
        _start_clean()
    closed = threading.Event()
    win = webview.create_window("登录 ECNU", ENTRY, width=1000, height=760, hidden=hidden)
    win.events.closed += lambda *_: closed.set()
    try:
        deadline = time.monotonic() + (25 if hidden else timeout_s)
        nudge_after, last_url, nudged, seen = 0.0, "", False, ""
        gateway_retries = 0
        while time.monotonic() < deadline:
            if closed.is_set():
                raise NotLoggedIn("登录窗口被关闭")
            try:
                url = win.get_current_url() or ""
            except Exception:
                url = ""  # still loading
            page = url.split("?")[0].split("#")[0]  # never log tickets or query strings
            if page != seen:
                seen = page
                log.info("login window%s at %s%s", " (hidden)" if hidden else "", page,
                         " (with service)" if "service=" in url else "")
            if url.startswith(UI):
                jwt = win.evaluate_js(f"sessionStorage.getItem('{JWT_KEY}')")
                if jwt:
                    _save_session(jwt, _cookies(win))
                    if _probe():
                        return
                    log.warning("got JWT but API probe failed")
            elif hidden and "sso.ecnu.edu.cn/login" in url:
                raise NeedInteractive()
            elif "sfwg.ecnu.edu.cn/login/error" in url or "sfwg.ecnu.edu.cn/siteNav" in url:
                # The gateway sometimes fails its own redirect back ("返回地址无效") although the
                # password went through and its session is alive. Open the platform again: first
                # through the gateway, then the UI itself, whose own CAS login rides on the live
                # SSO session.
                if gateway_retries < 2:
                    target = ENTRY if gateway_retries == 0 else UI
                    gateway_retries += 1
                    log.info("gateway could not send us back, opening %s", target)
                    win.load_url(target)
                    time.sleep(3)
                    continue
            elif "sso-self.ecnu.edu.cn" in url:
                # SSO sometimes lands on its self-service portal instead of following the
                # service redirect, and stays on /cas-success/?ticket=... Jumping away
                # during the ticket exchange logs the user out, so wait until the URL has
                # sat still for a few seconds, then open the platform again.
                # Only once per attempt: if leaving does cut the exchange short, retrying on a
                # timer would send the user back to the password page again and again.
                if url != last_url:
                    last_url, nudge_after = url, time.monotonic() + 10
                elif not nudged and time.monotonic() > nudge_after:
                    nudged = True
                    log.info("login window stuck on sso-self, reopening the platform")
                    win.load_url(ENTRY)
            time.sleep(1)
        raise NeedInteractive() if hidden else NotLoggedIn("登录超时")
    finally:
        if not closed.is_set():
            win.destroy()


def _start_clean() -> None:
    """Before an interactive login, wipe what the app's WebKit has kept for the school sites:
    cookies and storage for the platform, the identity gateway, SSO and the portal. Stale
    leftovers can make the platform run its logout on load. All Relecture windows share one
    data store, so clearing it through the main window (long since loaded) is enough."""
    import webview

    try:
        webview.windows[0].clear_cookies()  # pywebview: all website data types, not only cookies
        time.sleep(2)  # WebKit clears asynchronously
    except Exception as e:
        log.warning("could not clear the app's web data: %r", e)


# The SSO login itself is a session cookie on sso.ecnu.edu.cn (and the identity gateway's on
# sfwg). WebKit keeps session cookies in memory only, so they were gone after every quit and
# the silent refresh never worked across launches. They are saved with the JWT and put back
# into the app's WebKit before the first silent refresh of a launch.


def _web_cookies() -> list[dict]:
    """The school sites' session cookies in the app's WebKit (those without an expiry date;
    WebKit keeps the others on disk itself)."""
    from PyObjCTools import AppHelper
    from WebKit import WKWebsiteDataStore

    out, done = [], threading.Event()

    def got(cookies) -> None:
        for c in cookies or []:
            if c.domain().lstrip(".").endswith("ecnu.edu.cn") and c.isSessionOnly():
                out.append({"name": c.name(), "value": c.value(), "domain": c.domain(), "path": c.path(),
                            "secure": bool(c.isSecure()), "httponly": bool(c.isHTTPOnly())})
        done.set()

    AppHelper.callAfter(lambda: WKWebsiteDataStore.defaultDataStore().httpCookieStore().getAllCookies_(got))
    done.wait(5)
    return out


_web_restored = False


def _restore_web_cookies() -> None:
    """Put the saved session cookies back into the app's WebKit, once per launch."""
    global _web_restored
    if _web_restored:
        return
    _web_restored = True
    saved = _session().get("web") or []
    if not saved:
        return
    from Foundation import NSHTTPCookie
    from PyObjCTools import AppHelper
    from WebKit import WKWebsiteDataStore

    left = threading.Semaphore(0)

    def put() -> None:
        store = WKWebsiteDataStore.defaultDataStore().httpCookieStore()
        for c in saved:
            props = {"Name": c["name"], "Value": c["value"], "Domain": c["domain"], "Path": c["path"]}
            if c.get("secure"):
                props["Secure"] = "TRUE"
            if c.get("httponly"):
                props["HttpOnly"] = "TRUE"
            cookie = NSHTTPCookie.cookieWithProperties_(props)
            if cookie is None:
                left.release()
            else:
                store.setCookie_completionHandler_(cookie, lambda: left.release())

    AppHelper.callAfter(put)
    for _ in saved:
        left.acquire(timeout=5)
    log.info("restored %d saved login cookies", len(saved))


def _cookies(win) -> list[dict]:
    out = []
    for jar in win.get_cookies():
        for name, m in jar.items():
            out.append({"name": name, "value": m.value, "domain": m["domain"] or "courses.ecnu.edu.cn",
                        "path": m["path"] or "/"})
    return out


_refresh_lock = threading.Lock()
_refreshed_at = 0.0
_needs_password = False  # a silent refresh found the SSO session gone; only a real login helps


def refresh() -> bool:
    """Try to get a fresh JWT from the saved SSO session, without showing a window.
    Several API threads may hit an expired JWT at once; only one of them refreshes."""
    global _refreshed_at, _needs_password
    with _refresh_lock:
        if _needs_password:
            return False
        if time.monotonic() - _refreshed_at < 60:
            return True
        try:
            try:
                _restore_web_cookies()
            except Exception:
                log.exception("restoring the login cookies failed")
            login(hidden=True)
            _refreshed_at = time.monotonic()
            return True
        except NeedInteractive:
            log.info("silent refresh failed: SSO wants a password")
            _needs_password = True
            return False
        except Exception as e:
            log.info("silent refresh failed: %r", e)
            return False


_login_listeners: list = []


def on_login(fn) -> None:
    """Call `fn()` whenever a login (interactive or silent) succeeds."""
    _login_listeners.append(fn)


def needs_login() -> bool:
    """No saved login, or a silent refresh already found that only the password helps."""
    return _needs_password or not has_session()


def _save_session(jwt: str, cookies: list[dict]) -> None:
    global _needs_password
    _needs_password = False
    cookies = [c for c in cookies if c["domain"].lstrip(".").endswith("ecnu.edu.cn")]
    try:
        web = _web_cookies()
    except Exception:
        log.exception("reading the login cookies failed")
        web = _session().get("web") or []
    SESSION_PATH.write_text(json.dumps({"jwt": jwt, "state": {"cookies": cookies}, "web": web}))
    SESSION_PATH.chmod(0o600)
    for fn in _login_listeners:
        try:
            fn()
        except Exception:
            log.exception("after-login hook failed")


def _session() -> dict:
    return json.loads(SESSION_PATH.read_text()) if SESSION_PATH.exists() else {}


def has_session() -> bool:
    return SESSION_PATH.exists()


def logout(forget_site: bool = False) -> None:
    """Drop the saved login. `forget_site` also wipes the school sites' cookies in the app's
    WebKit, so the next login asks for the password instead of signing in silently."""
    SESSION_PATH.unlink(missing_ok=True)
    if forget_site:
        _start_clean()


# ---------- API ----------


def _request(path: str, params: dict | None, body: dict | None = None) -> httpx.Response:
    sess = _session()
    jar = httpx.Cookies()
    for c in sess.get("state", {}).get("cookies", []):
        jar.set(c["name"], c["value"], domain=c["domain"], path=c["path"])
    headers = {"User-Agent": UA, "jwt-token": sess.get("jwt", ""), "Accept": "application/json"}
    with httpx.Client(cookies=jar, headers=headers, timeout=30) as client:
        if body is not None:
            return client.post(API + path, params=params, json=body, follow_redirects=False)
        return client.get(API + path, params=params, follow_redirects=False)


def _expired(r: httpx.Response) -> bool:
    if r.status_code in (301, 302, 303, 307, 401):
        return True
    return "sso.ecnu.edu.cn" in r.headers.get("location", "")


def _get(path: str, params: dict | None = None, _retry: bool = True, body: dict | None = None) -> dict | list:
    if not has_session():
        raise NotLoggedIn("还没有登录 ECNU")
    r = _request(path, params, body)
    if _expired(r):
        if _retry and refresh():
            return _get(path, params, False, body)
        raise NotLoggedIn("ECNU 登录已过期")
    if r.status_code != 200:
        raise PlatformError(f"{path} 返回 {r.status_code}")
    data = r.json()
    # Some endpoints answer an expired JWT with a normal 200 response instead of a redirect.
    if isinstance(data, dict) and (data.get("status") == 10014 or "token expired" in str(data.get("message"))):
        if _retry and refresh():
            return _get(path, params, False, body)
        raise NotLoggedIn("ECNU 登录已过期")
    if isinstance(data, dict) and "data" in data and "ok" in data:
        if not data.get("ok"):
            raise PlatformError(data.get("message") or f"{path} 调用失败")
        return data["data"]
    return data


def _probe() -> bool:
    try:
        _get("/v1/list/termYear", None, False)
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


_SEASON = {1: "秋季", 2: "春季", 3: "夏季"}


def term_name(code: str) -> str:
    """"2025-2026-1" -> "2025 秋季学期". Term 1 starts in the autumn of the first year,
    terms 2 (spring) and 3 (summer) in the second."""
    try:
        first, second, n = code.split("-")
        n = int(n)
        return f"{first if n == 1 else second} {_SEASON[n]}学期"
    except (ValueError, KeyError):
        return code


def terms() -> list[dict]:
    """The school's terms, newest first: code (2025-2026-1), the platform's id, its dates."""
    return [
        {"code": f"{t['acyeCode']}-{t['acteTerm']}", "id": t["id"], "begin": t["acteBeginDate"],
         "end": t["acteEndDate"], "current": bool(t.get("currentTerm"))}
        for t in _get("/v1/list/termYear")
    ]


def term_courses(term: dict) -> list[dict]:
    """Teaching classes the user had in a term, read from their timetable for it. The course
    list behind my_courses() only covers the current term."""
    from datetime import datetime, timedelta, timezone

    china = timezone(timedelta(hours=8))
    day = lambda ms: datetime.fromtimestamp(ms / 1000, china).strftime("%Y-%m-%d")
    out: dict[int, dict] = {}
    for page in range(1, 20):  # one record per lesson; 1000 is the most a page holds
        data = _get("/v1/myself/curriculum", {
            "acteId": term["id"], "courBeginTime": f"{day(term['begin'])} 00:00:00",
            "courEndTime": f"{day(term['end'])} 23:59:59", "page.pageIndex": page, "page.pageSize": 1000,
        })
        records = data.get("records") or []
        for r in records:
            out.setdefault(r["teclId"], {"id": r["teclId"], "name": r["subjName"],
                                         "teachers": r.get("teclTeacNames") or r.get("teacNames") or []})
        if len(records) < 1000:
            break
    return list(out.values())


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
            "platform_text": 0,
        })
    # Which lessons the platform has already transcribed: one call per lesson, run in parallel.
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(8) as pool:
        for lesson, flags in zip(out, pool.map(lambda l: ai_flags(l["id"]), out)):
            lesson["platform_text"] = 1 if flags.get("transferShow") else 0
    return out


def ai_flags(lesson_id: int) -> dict:
    """Which platform AI outputs exist for a lesson: pptShow, transferShow, courseSummaryShow."""
    try:
        return _get("/v1/course/ai/getAiFunctionShow", body={"courseId": lesson_id}) or {}
    except PlatformError:
        return {}


def platform_transcript(lesson_id: int) -> list[dict]:
    """The platform's own speech-to-text, as [{start, end, text}] in seconds."""
    data = _get("/v1/course_vod_subtitle_with_keyword", {"courseId": lesson_id}) or {}
    items = data.get("courseTransferEsDtoList") or []
    return [
        {"start": i["bg"] / 1000, "end": i["ed"] / 1000, "text": i.get("res") or ""}
        for i in sorted(items, key=lambda i: i.get("bg", 0))
        if i.get("res")
    ]


def platform_summary(lesson_id: int) -> tuple[dict | None, list | None]:
    """The platform's lesson summary and mind map, when it has generated them."""
    try:
        data = _get(f"/v1/course/ai/textSummary/{lesson_id}")
    except PlatformError:
        return None, None
    if not data:
        return None, None
    raw = data.get("summary") or {}
    sections = []
    for s in raw.get("documentSkims") or []:
        tr = (s.get("timeRanges") or [{}])[0]
        sections.append({"title": s.get("overview") or "", "content": s.get("content") or "",
                         "start": tr.get("start", 0), "end": tr.get("end", 0)})
    summary = {"overview": raw.get("fullOverview") or "", "sections": sections} if (sections or raw.get("fullOverview")) else None
    mindmap = (data.get("mindmap") or {}).get("nodes")
    return summary, mindmap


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
