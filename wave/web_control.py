"""Site sign-in cards, saved sessions and web control (Phase 18).

WAVE never asks for, types or saves a password or OTP. UD sir logs in himself
in the Chromium window. WAVE only checks whether login finished and saves
cookies + localStorage under data/sessions/<site>.json. Session values are
never written to logs or printed.

Web control uses the Chromium engine already in WAVE (browser.py). No new
heavy package is required. Tests inject a fake driver with set_driver().
"""

import datetime
import json
import re
import time
import urllib.parse
from pathlib import Path

from . import actionlog, browser, config, risk

DEFAULT_SITE_DEFS = (
    {
        "id": "gmail", "name": "Gmail", "aliases": ("mail", "google mail"),
        "login_url": "https://accounts.google.com/ServiceLogin?service=mail",
        "hosts": ("mail.google.com", "accounts.google.com", "google.com"),
        "cookies": ("SID", "HSID", "SSID", "SAPISID", "APISID"),
        "logged_in_url": ("mail.google.com",),
        "login_markers": ("accounts.google.com", "servicelogin", "signin"),
        "search_url": "https://mail.google.com/mail/u/0/#search/{query}",
        "requires_login_search": True,
    },
    {
        "id": "youtube", "name": "YouTube", "aliases": ("yt",),
        "login_url": "https://accounts.google.com/ServiceLogin?service=youtube",
        "hosts": ("youtube.com", "www.youtube.com", "accounts.google.com"),
        "cookies": ("SID", "HSID", "SSID", "SAPISID", "APISID", "LOGIN_INFO"),
        "logged_in_url": ("youtube.com",),
        "login_markers": ("accounts.google.com", "servicelogin", "signin"),
        "search_url": "https://www.youtube.com/results?search_query={query}",
        "requires_login_search": False,
    },
    {
        "id": "github", "name": "GitHub", "aliases": ("gh",),
        "login_url": "https://github.com/login",
        "hosts": ("github.com",),
        "cookies": ("logged_in", "user_session"),
        "logged_in_url": ("github.com",),
        "login_markers": ("github.com/login", "github.com/session"),
        "search_url": "https://github.com/search?q={query}&type=repositories",
        "requires_login_search": False,
    },
    {
        "id": "slack", "name": "Slack", "aliases": (),
        "login_url": "https://app.slack.com/signin",
        "hosts": ("app.slack.com", "slack.com"),
        "cookies": ("d", "d-s"),
        "logged_in_url": ("app.slack.com",),
        "login_markers": ("signin", "sign_in", "/login"),
        "search_url": "",
        "requires_login_search": True,
    },
    {
        "id": "notion", "name": "Notion", "aliases": (),
        "login_url": "https://www.notion.so/login",
        "hosts": ("notion.so", "www.notion.so", "notion.com"),
        "cookies": ("token_v2",),
        "logged_in_url": ("notion.so", "notion.com"),
        "login_markers": ("/login", "/signup"),
        "search_url": "",
        "requires_login_search": True,
    },
    {
        "id": "x", "name": "X (Twitter)", "aliases": ("twitter", "x.com"),
        "login_url": "https://x.com/login",
        "hosts": ("x.com", "twitter.com"),
        "cookies": ("auth_token", "ct0"),
        "logged_in_url": ("x.com", "twitter.com"),
        "login_markers": ("/login", "/i/flow/login", "/account/access"),
        "search_url": "https://x.com/search?q={query}",
        "requires_login_search": False,
    },
    {
        "id": "linkedin", "name": "LinkedIn", "aliases": ("ln",),
        "login_url": "https://www.linkedin.com/login",
        "hosts": ("linkedin.com", "www.linkedin.com"),
        "cookies": ("li_at",),
        "logged_in_url": ("linkedin.com",),
        "login_markers": ("/login", "/checkpoint"),
        "search_url": ("https://www.linkedin.com/search/results/all/"
                       "?keywords={query}"),
        "requires_login_search": False,
    },
)

SEND_WORDS = (
    "send", "post", "tweet", "comment", "reply", "submit", "publish",
    "share", "message", "bhejo", "bhej do", "chhapo", "daal do",
)
PAYMENT_WORDS = (
    "buy now", "pay now", "checkout", "purchase", "payment", "upi",
    "card number", "cvv", "debit card", "credit card", "wallet", "billing",
    "order now", "donate", "paisa", "paise",
)
MAX_PAGE_TEXT = 4000

_SIGNIN_STATE = {}
_DRIVER = None
_LAST_TYPED = [""]
_ALLOW_FAKE = True


class WebControlError(Exception):
    def __init__(self, message, fix=None):
        super().__init__(message)
        self.fix = fix


def _clean(text, limit=200):
    return " ".join(str(text or "").split())[:limit]


def _say(text=""):
    from . import console
    console.say(text)


def _slug(name):
    value = re.sub(r"[^a-z0-9]+", "-", str(name or "").lower()).strip("-")
    return value[:50] or "site"


def _now():
    return datetime.datetime.now(datetime.timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ")


def _safe_url(url):
    """URL for logs/display: drop query and fragment so tokens cannot leak."""
    try:
        parts = urllib.parse.urlsplit(str(url or ""))
        if not parts.scheme:
            return _clean(url, 120)
        return urllib.parse.urlunsplit(
            (parts.scheme, parts.netloc, parts.path, "", ""))[:200]
    except Exception:
        return _clean(url, 120)


def _sessions_dir():
    raw = getattr(config, "SESSIONS_DIR", None)
    default = Path(getattr(config, "BASE_DIR", ".")) / "data" / "sessions"
    if raw is None or Path(raw) == default:
        return Path(getattr(config, "DATA_DIR", default.parent)) / "sessions"
    return Path(raw)


def _sites_file():
    raw = getattr(config, "WEB_SITES_FILE", None)
    default = Path(getattr(config, "BASE_DIR", ".")) / "data" / "web_sites.json"
    if raw is None or Path(raw) == default:
        return Path(getattr(config, "DATA_DIR", default.parent)) / "web_sites.json"
    return Path(raw)


# ----------------------------------------------------------- site registry
def _custom_sites():
    try:
        data = json.loads(_sites_file().read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("sites"), list):
            return [item for item in data["sites"] if isinstance(item, dict)]
    except Exception:
        pass
    return []


def _save_custom_sites(items):
    path = _sites_file()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"sites": items}, ensure_ascii=False,
                                   indent=2), encoding="utf-8")
    except OSError as exc:
        raise WebControlError("Site list save nahi hui: {0}".format(exc))


def list_sites():
    sites = []
    for item in DEFAULT_SITE_DEFS:
        entry = dict(item)
        entry["custom"] = False
        sites.append(entry)
    for item in _custom_sites():
        try:
            url = browser.normalise_url(item.get("login_url") or "")
        except browser.BrowserError:
            continue
        host = urllib.parse.urlsplit(url).hostname or ""
        sites.append({
            "id": _slug(item.get("id") or item.get("name")),
            "name": _clean(item.get("name") or item.get("id"), 80),
            "aliases": tuple(item.get("aliases") or ()),
            "login_url": url,
            "hosts": (host,),
            "cookies": tuple(item.get("cookies") or ()),
            "logged_in_url": (host,),
            "login_markers": tuple(item.get("login_markers") or (
                "/login", "/signin", "/sign-in", "/auth")),
            "search_url": item.get("search_url") or "",
            "requires_login_search": bool(
                item.get("requires_login_search", False)),
            "custom": True,
        })
    return sites


def get_site(name_or_id):
    key = str(name_or_id or "").strip().lower()
    if not key:
        return None
    sites = list_sites()
    for site in sites:
        if key in (site["id"].lower(), site["name"].lower()):
            return site
    for site in sites:
        if key in [alias.lower() for alias in site.get("aliases") or ()]:
            return site
    return None


def _site_by_host(url):
    try:
        host = (urllib.parse.urlsplit(
            url if "://" in url else "https://" + url).hostname or "").lower()
    except Exception:
        host = ""
    if not host:
        return None
    if host.startswith("www."):
        host_check = host[4:]
    else:
        host_check = host
    for site in list_sites():
        for allowed in site.get("hosts") or ():
            allowed = str(allowed).lower()
            allowed_bare = allowed[4:] if allowed.startswith("www.") else allowed
            if host == allowed or host_check == allowed_bare:
                return site
    return None


def add_site(name, url):
    name = _clean(name, 60)
    if not name:
        raise WebControlError("Site ka naam do.", fix="site add MySite https://example.com")
    try:
        login_url = browser.normalise_url(url)
    except browser.BrowserError as exc:
        raise WebControlError(str(exc), fix="site add MySite https://example.com")
    if get_site(name) is not None:
        raise WebControlError(
            "Ye site pehle se hai: {0}".format(name),
            fix="site list")
    host = urllib.parse.urlsplit(login_url).hostname or ""
    if (not host or "." not in host
            or any(ch in host for ch in " !@#$%^&*()[]{}<>\"'")):
        raise WebControlError(
            "Site ka URL theek nahi hai: {0}".format(url),
            fix="site add MySite https://example.com/login")
    items = _custom_sites()
    items.append({
        "id": _slug(name), "name": name, "login_url": login_url,
        "hosts": [host],
    })
    _save_custom_sites(items)
    actionlog.record("web_site", _slug(name), "added " + _safe_url(login_url))
    return get_site(_slug(name))


def remove_site(name):
    site = get_site(name)
    if site is None or not site.get("custom"):
        raise WebControlError("Custom site nahi mili: {0}".format(name))
    items = [item for item in _custom_sites()
             if _slug(item.get("id") or item.get("name")) != site["id"]]
    _save_custom_sites(items)
    actionlog.record("web_site", site["id"], "removed")
    return site


# ----------------------------------------------------------- saved sessions
def session_path(site_id):
    key = _slug(site_id)
    if key.startswith(".") or "/" in key or "\\" in key or ".." in key:
        key = "site"
    return _sessions_dir() / "{0}.json".format(key)


def _clean_cookies(cookies):
    cleaned = []
    for cookie in cookies or []:
        if not isinstance(cookie, dict):
            continue
        name = str(cookie.get("name") or "").strip()
        if not name:
            continue
        low = name.lower()
        if any(word in low for word in ("password", "passwd", "otp")):
            continue
        item = {}
        for key in ("name", "value", "domain", "path", "expires", "expiry",
                    "httpOnly", "secure", "sameSite"):
            if key in cookie and cookie[key] is not None:
                item[key] = cookie[key]
        cleaned.append(item)
    return cleaned


def _clean_storage(storage):
    cleaned = {}
    if not isinstance(storage, dict):
        return cleaned
    for key, value in list(storage.items())[:200]:
        key_text = str(key)
        low = key_text.lower()
        if any(word in low for word in ("password", "passwd", "otp")):
            continue
        if value is None:
            continue
        text = str(value)
        cleaned[key_text[:200]] = text[:20000]
    return cleaned


def save_session(site_id, cookies, local_storage, url=""):
    """Save only cookies + localStorage. Never passwords/OTP. No value logs."""
    site = get_site(site_id)
    key = site["id"] if site else _slug(site_id)
    path = session_path(key)
    payload = {
        "site": key,
        "name": site["name"] if site else key,
        "saved_at": _now(),
        "cookies": _clean_cookies(cookies),
        "local_storage": _clean_storage(local_storage),
        "url": _safe_url(url),
    }
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                        encoding="utf-8")
        try:
            path.chmod(0o600)
        except Exception:
            pass
    except OSError as exc:
        raise WebControlError("Session save nahi hua: {0}".format(exc))
    actionlog.record(
        "web_session", key, "saved ({0} cookie(s), {1} storage key(s))".format(
            len(payload["cookies"]), len(payload["local_storage"])))
    return payload


def load_session(site_id):
    path = session_path(site_id)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data["cookies"] = _clean_cookies(data.get("cookies"))
            data["local_storage"] = _clean_storage(data.get("local_storage"))
            return data
    except Exception:
        return None
    return None


def has_session(site_id):
    return session_path(site_id).is_file()


def list_sessions():
    folder = _sessions_dir()
    rows = []
    try:
        files = sorted(folder.glob("*.json"))
    except Exception:
        files = []
    for path in files:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(data, dict):
            continue
        rows.append({
            "site": data.get("site") or path.stem,
            "name": data.get("name") or path.stem,
            "saved_at": data.get("saved_at") or "",
            "cookie_count": len(data.get("cookies") or []),
            "storage_count": len(data.get("local_storage") or {}),
        })
    return rows


def forget_session(site_id):
    """Delete data/sessions/<site>.json and reset the sign-in card state."""
    site = get_site(site_id)
    key = site["id"] if site else _slug(site_id)
    path = session_path(key)
    existed = path.is_file()
    try:
        if existed:
            path.unlink()
    except OSError as exc:
        raise WebControlError("Session delete nahi hua: {0}".format(exc))
    _SIGNIN_STATE.pop(key, None)
    actionlog.record("web_session", key, "forgotten" if existed else "not found")
    return {"site": key, "removed": existed, "path": str(path)}


# ----------------------------------------------------------- sign-in card
def reset_state():
    _SIGNIN_STATE.clear()
    _LAST_TYPED[0] = ""
    _DRIVER = None


def set_state(site_id, state):
    key = _slug(site_id)
    _SIGNIN_STATE[key] = state
    return state


def card_state(site_id):
    """Display state for the GUI/CLI card: login_required/login_page/signed_in."""
    site = get_site(site_id)
    key = site["id"] if site else _slug(site_id)
    if has_session(key):
        return "signed_in"
    state = _SIGNIN_STATE.get(key) or "login_required"
    if state == "signed_in":
        return "signed_in"
    if state in ("login_page", "waiting"):
        return "login_page"
    return "login_required"


def card_info(site_id):
    site = get_site(site_id)
    key = site["id"] if site else _slug(site_id)
    name = site["name"] if site else key
    state = card_state(key)
    if state == "signed_in":
        title, button = "Signed in - {0}".format(name), "Signed in"
    elif state == "login_page":
        title, button = "Sign in to {0} (window open)".format(name), "Check"
    else:
        title, button = "Sign in to {0}".format(name), "Sign in"
    return {"site": key, "name": name, "state": state,
            "title": title, "button": button, "signed_in": state == "signed_in"}


# -------------------------------------------------------------- page driver
class Driver:
    name = "base"

    def open(self, url, visible=False):
        raise WebControlError("Browser driver nahi hai.")

    def reload(self):
        pass

    def title(self):
        return ""

    def url(self):
        return ""

    def text(self):
        return ""

    def click(self, target):
        raise WebControlError("Click driver nahi hai.")

    def type_text(self, field, text):
        raise WebControlError("Type driver nahi hai.")

    def press(self, key):
        raise WebControlError("Press driver nahi hai.")

    def screenshot(self, path):
        raise WebControlError("Screenshot driver nahi hai.")

    def cookies(self):
        return []

    def add_cookies(self, cookies):
        pass

    def local_storage(self):
        return {}

    def set_local_storage(self, storage):
        pass


class ChromiumDriver(Driver):
    """Uses WAVE's existing Chromium engine (browser.py), no new package."""

    name = "Chromium (WAVE browser engine)"

    def _browser(self):
        b = browser.session()
        b.engine = "chromium"
        return b

    def open(self, url, visible=False):
        # No automatic heavy install here. If Playwright/Chromium is missing,
        # browser.py returns a clean limitation with `python -m wave setup`.
        b = self._browser()
        if visible:
            if not browser.has_display():
                raise WebControlError(
                    "Display nahi mila, login window nahi khul sakti. "
                    "Desktop par chalao.",
                    fix="Desktop session me `web login <site>` chalao.")
            b.headless = False
        return b.open(url)

    def _page(self):
        b = self._browser()
        if b._page is None:
            raise WebControlError(
                "Koi page khula nahi hai. Pehle `web open <url>` chalao.",
                fix="web open https://example.com")
        return b._page

    def reload(self):
        try:
            self._page().reload(wait_until="domcontentloaded",
                                timeout=config.BROWSER_TIMEOUT_MS)
        except Exception:
            pass

    def title(self):
        try:
            return self._page().title() or ""
        except Exception:
            return ""

    def url(self):
        try:
            return str(self._page().url or "")
        except Exception:
            return ""

    def text(self):
        try:
            return self._page().inner_text("body") or ""
        except Exception:
            return ""

    def click(self, target):
        page = self._page()
        target = str(target or "").strip()
        if not target:
            raise WebControlError("Click ke liye text ya selector do.")
        errors = []
        # Selectors first when it looks like one, else visible text first.
        looks_selector = bool(re.match(r"^(css=|xpath=|#|\.|[a-z]+\s*\[)", target))
        attempts = []
        if looks_selector:
            attempts.append(lambda: page.click(target, timeout=5000))
            attempts.append(lambda: page.get_by_text(target, exact=False).first.click(timeout=5000))
        else:
            attempts.append(lambda: page.get_by_text(target, exact=False).first.click(timeout=5000))
            attempts.append(lambda: page.click(target, timeout=5000))
        for func in attempts:
            try:
                func()
                return True
            except Exception as exc:
                errors.append(str(exc))
        raise WebControlError(
            "Click nahi ho paya: {0} ({1})".format(
                target, (errors[-1] if errors else "")[:160]))

    def type_text(self, field, text):
        page = self._page()
        field = str(field or "").strip()
        if not field:
            raise WebControlError("Field ka selector ya label do.")
        attempts = []
        if re.match(r"^(css=|xpath=|#|\.|[a-z]+\s*\[|input|textarea)", field):
            attempts.append(lambda: page.fill(field, str(text), timeout=5000))
        attempts.append(lambda: page.get_by_label(field).first.fill(str(text), timeout=5000))
        attempts.append(lambda: page.get_by_placeholder(field).first.fill(str(text), timeout=5000))
        attempts.append(lambda: page.fill(field, str(text), timeout=5000))
        last = ""
        for func in attempts:
            try:
                func()
                return True
            except Exception as exc:
                last = str(exc)
        raise WebControlError(
            "Field me type nahi ho paya: {0} ({1})".format(field, last[:160]))

    def press(self, key):
        try:
            self._page().keyboard.press(str(key))
        except Exception as exc:
            raise WebControlError("Key press nahi hui: {0}".format(exc))
        return True

    def screenshot(self, path):
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            self._page().screenshot(path=str(target), full_page=False)
        except Exception as exc:
            raise WebControlError("Screenshot nahi bana: {0}".format(exc))
        return str(target)

    def cookies(self):
        b = self._browser()
        try:
            if b._context is not None:
                return b._context.cookies() or []
            if b._page is not None:
                return b._page.context.cookies() or []
        except Exception:
            pass
        return []

    def add_cookies(self, cookies):
        b = self._browser()
        if b._context is None:
            return 0
        added = 0
        for cookie in _clean_cookies(cookies):
            if not cookie.get("domain"):
                continue
            try:
                b._context.add_cookies([cookie])
                added += 1
            except Exception:
                continue
        return added

    def local_storage(self):
        try:
            data = self._page().evaluate(
                "() => Object.assign({}, window.localStorage)")
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def set_local_storage(self, storage):
        if not isinstance(storage, dict) or not storage:
            return 0
        try:
            self._page().evaluate(
                "(data) => { for (const [k, v] of Object.entries(data)) "
                "window.localStorage.setItem(k, String(v)); }", storage)
            return len(storage)
        except Exception:
            return 0


def get_driver():
    global _DRIVER
    if _DRIVER is None:
        _DRIVER = ChromiumDriver()
    return _DRIVER


def set_driver(driver):
    global _DRIVER
    _DRIVER = driver
    return driver


def reset_driver():
    global _DRIVER
    _DRIVER = None


def _fail(exc):
    if isinstance(exc, WebControlError):
        message = str(exc)
        fix = exc.fix
    elif isinstance(exc, browser.BrowserError):
        message = str(exc)
        fix = exc.fix
    else:
        message = str(exc)
        fix = None
    if fix:
        message += "\nFix: {0}".format(fix)
    return "Error: " + message


# ---------------------------------------------------------- login detection
def is_logged_in(site, driver):
    """True when page URL/cookies show UD sir's own login is complete."""
    site = site or {}
    try:
        cookies = driver.cookies() or []
    except Exception:
        cookies = []
    names = {str(item.get("name") or "") for item in cookies
             if isinstance(item, dict)}
    expected = set(site.get("cookies") or ())
    if expected and names.intersection(expected):
        return True
    try:
        url = str(driver.url() or "")
    except Exception:
        url = ""
    low_url = url.lower()
    if not low_url:
        return False
    markers = [str(m).lower() for m in (site.get("login_markers") or ())]
    if any(marker and marker in low_url for marker in markers):
        return False
    hosts = [str(h).lower() for h in (site.get("logged_in_url") or ())]
    if hosts and any(host in low_url for host in hosts):
        # Generic/custom site: on its own page outside login path.
        if not expected or any(name in names for name in expected):
            return True
        # Default site with known cookies: URL alone is not enough unless
        # the login marker is gone and cookie jar has some site cookie.
        if site.get("custom") and not expected:
            return True
        if expected and names:
            return True
        return False
    return False


def _restore_session_if_any(site, driver, url):
    if not site:
        return False
    session = load_session(site["id"])
    if not session:
        return False
    # Domain binding: only the site's own host can use its session.
    host = urllib.parse.urlsplit(url).hostname or ""
    allowed = [str(item).lower() for item in (site.get("hosts") or ())]
    if allowed and not any(host.lower() == item or
                           host.lower().endswith("." + item)
                           for item in allowed):
        return False
    try:
        driver.add_cookies(session.get("cookies") or [])
        driver.reload()
        driver.set_local_storage(session.get("local_storage") or {})
    except Exception:
        pass
    return True


def _guard_payment(*texts):
    joined = " ".join(str(item or "") for item in texts).lower()
    for word in PAYMENT_WORDS:
        if word in joined:
            return (
                "Refused: paise ka kaam WAVE nahi karta, UD sir. "
                "Payment/checkout/card wale action band hain.")
    return None


def _warn_control(action, what, details=None, ask=None, category="web_control"):
    _guard = _guard_payment(what)
    if _guard:
        return _guard
    if not risk.request(
            action, what,
            "Galat page ya galat field par action ho sakta hai; site par "
            "kuch galti se submit/delete ho sakta hai.",
            "Browser me page refresh/back try karo; bhej diya gaya message "
            "wapas nahi aa sakta. Turant STOP: Ctrl+Alt+W.",
            category=category, details=details or [], ask=ask):
        return "Cancelled by user."
    return None


# --------------------------------------------------------------- web actions
def open_url(url, driver=None, ask=None):
    """Open a URL in Chromium. Restore matching saved session if present."""
    driver = driver or get_driver()
    try:
        url = browser.normalise_url(url)
    except browser.BrowserError as exc:
        return _fail(exc)
    guard = _guard_payment(url)
    if guard:
        return guard
    site = _site_by_host(url)
    restored = False
    visible = False
    try:
        # Login pages open visible so UD sir can sign in.
        if site and any(marker.lower() in url.lower()
                        for marker in site.get("login_markers") or ()):
            visible = True
        title = driver.open(url, visible=visible)
        if site:
            restored = _restore_session_if_any(site, driver, url)
            try:
                title = driver.title() or title
            except Exception:
                pass
        text = ""
        try:
            text = driver.text() or ""
        except Exception:
            text = ""
    except Exception as exc:
        return _fail(exc)
    _LAST_TYPED[0] = ""
    actionlog.record("web_open", _safe_url(url), "ok")
    lines = [
        "URL: {0}".format(_safe_url(url)),
        "Title: {0}".format(_clean(title, 160) or "(no title)"),
    ]
    if site:
        lines.append("Site: {0} | Session restored: {1}".format(
            site["name"], "yes" if restored else "no"))
    lines.append("")
    lines.append((text or "").strip()[:MAX_PAGE_TEXT] or
                 "(page par text nahi mila)")
    return "\n".join(lines)


def read_page(driver=None):
    driver = driver or get_driver()
    try:
        title = driver.title() or ""
        url = driver.url() or ""
        text = driver.text() or ""
    except Exception as exc:
        return _fail(exc)
    if not url and not text:
        return "Error: koi page khula nahi hai. Pehle `web open <url>` chalao."
    return "URL: {0}\nTitle: {1}\n\n{2}".format(
        _safe_url(url), _clean(title, 160) or "(no title)",
        (text or "").strip()[:MAX_PAGE_TEXT] or "(page par text nahi mila)")


def click_target(target, driver=None, ask=None):
    driver = driver or get_driver()
    target = str(target or "").strip()
    if not target:
        return "Error: click ke liye text ya selector do."
    low = target.lower()
    is_send = any(word in low for word in SEND_WORDS)
    guard = _guard_payment(target)
    if guard:
        return guard
    if is_send:
        try:
            url = _safe_url(driver.url())
            title = driver.title()
        except Exception:
            url, title = "", ""
        typed = _LAST_TYPED[0]
        what = "Click: {0} - ye send/post/comment ho sakta hai.".format(target)
        if typed:
            what += " Kya ja raha hai: {0}".format(typed[:200])
        details = ["Kahan: {0} ({1})".format(url or "current page", title or "-")]
        if not risk.request(
                "web_send_click", what,
                "Ye message/comment/tweet/email publicly chala jayega ya "
                "kisi ko chala jayega; bhejne ke baad wapas nahi aata.",
                "Bhejne se pehle STOP; bhej diya to site par delete/edit "
                "karna padega. Turant STOP: Ctrl+Alt+W.",
                category="web_send", always_confirm=True,
                details=details, ask=ask):
            return "Cancelled by user."
    else:
        cancelled = _warn_control(
            "web_click", "Page par click karega: {0}".format(target),
            details=["Target: " + target], ask=ask)
        if cancelled:
            return cancelled
    try:
        driver.click(target)
    except Exception as exc:
        return _fail(exc)
    actionlog.record("web_click", _clean(target, 80), "ok")
    return "OK: click ho gaya: {0}".format(target)


def type_field(field, text, driver=None, ask=None):
    driver = driver or get_driver()
    field = str(field or "").strip()
    text = str(text or "")
    if not field:
        return "Error: field ka selector ya label do."
    low_field = field.lower()
    if any(word in low_field for word in ("password", "passwd", "otp",
                                           "one-time", "cvv", "card number")):
        return (
            "Refused: password/OTP/card WAVE nahi likhega, UD sir. "
            "Aap khud login karo Chromium window me; WAVE sirf session use "
            "karega.")
    guard = _guard_payment(field, text)
    if guard:
        return guard
    cancelled = _warn_control(
        "web_type", "Field '{0}' me text type karega: {1}".format(
            field, text[:160]),
        details=["Field: " + field, "Text: " + text[:200]], ask=ask)
    if cancelled:
        return cancelled
    try:
        driver.type_text(field, text)
    except Exception as exc:
        return _fail(exc)
    _LAST_TYPED[0] = text
    actionlog.record("web_type", _clean(field, 60),
                     "ok ({0} chars)".format(len(text)))
    return "OK: {0} character type ho gaye ({1}).".format(len(text), field)


def press_key(key, driver=None, ask=None):
    driver = driver or get_driver()
    key = str(key or "").strip()
    if not key:
        return "Error: key do, jaise Enter."
    if key.lower() in ("enter", "return") and _LAST_TYPED[0]:
        # Enter in a text box can send a message/comment.
        guard = _guard_payment(_LAST_TYPED[0])
        if guard:
            return guard
        try:
            url = _safe_url(driver.url())
        except Exception:
            url = ""
        if not risk.request(
                "web_send_key",
                "Enter dabayega; typed text bhej/post ho sakta hai: {0}".format(
                    _LAST_TYPED[0][:200]),
                "Typed message/comment send ho sakta hai; bhejne ke baad "
                "wapas nahi aata.",
                "Bhejne se pehle STOP; baad me site par delete/edit karo. "
                "Turant STOP: Ctrl+Alt+W.",
                category="web_send", always_confirm=True,
                details=["Kahan: " + (url or "current page")], ask=ask):
            return "Cancelled by user."
    else:
        cancelled = _warn_control(
            "web_press", "Key dabayega: {0}".format(key),
            details=["Key: " + key], ask=ask)
        if cancelled:
            return cancelled
    try:
        driver.press(key)
    except Exception as exc:
        return _fail(exc)
    actionlog.record("web_press", _clean(key, 40), "ok")
    return "OK: key {0} dab gayi.".format(key)


def send_action(target="Send", driver=None, ask=None):
    """Explicit send/post/tweet/comment. Always shows what and where."""
    driver = driver or get_driver()
    target = str(target or "Send").strip() or "Send"
    typed = _LAST_TYPED[0]
    guard = _guard_payment(target, typed)
    if guard:
        return guard
    try:
        url = _safe_url(driver.url())
        title = driver.title()
    except Exception:
        url, title = "", ""
    what = "Send/Post karega. Target button: {0}".format(target)
    if typed:
        what += " | Kya ja raha hai: {0}".format(typed[:300])
    if not risk.request(
            "web_send", what,
            "Message/comment/tweet/email bhej diya jayega; bhejne ke baad "
            "wapas nahi aata aur doosre log dekh sakte hain.",
            "Bhejne se pehle STOP; bhej diya to site par delete/edit karo. "
            "Turant STOP: Ctrl+Alt+W.",
            category="web_send", always_confirm=True,
            details=["Kahan: {0} ({1})".format(
                url or "current page", title or "-")],
            ask=ask):
        return "Cancelled by user."
    try:
        driver.click(target)
    except Exception as exc:
        return _fail(exc)
    _LAST_TYPED[0] = ""
    actionlog.record("web_send", _clean(target, 60), "ok")
    return "OK: send/post ho gaya: {0}".format(target)


def page_screenshot(driver=None, ask=None):
    driver = driver or get_driver()
    folder = Path(getattr(config, "SCREENSHOT_DIR",
                          Path(config.DATA_DIR) / "screenshots"))
    target = folder / time.strftime("web-%Y%m%d-%H%M%S.png")
    if target.exists():
        target = target.with_name(target.stem + "-{0}.png".format(
            int(time.time() * 1000)))
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        driver.screenshot(str(target))
    except Exception as exc:
        return _fail(exc)
    if not target.exists():
        return "Error: screenshot file nahi bani: {0}".format(target)
    actionlog.record("web_screenshot", _safe_url(_safe_safe_url(driver)), "ok")
    return "OK: screenshot save hua: {0}".format(target)


def _safe_safe_url(driver):
    try:
        return driver.url() or ""
    except Exception:
        return ""


def search_site(site_name, query, driver=None, ask=None):
    site = get_site(site_name)
    if site is None:
        return (
            "Error: site registry me nahi hai: {0}. Pehle `site add {0} "
            "<login-url>` chalao.".format(site_name))
    query = str(query or "").strip()
    if not query:
        return "Error: search query do, jaise `web search gmail invoice`."
    template = site.get("search_url") or ""
    if not template:
        return (
            "Limitation: {0} ka direct search URL nahi hai. `web open` se "
            "site kholo, phir click/type use karo.".format(site["name"]))
    url = template.format(query=urllib.parse.quote_plus(query))
    if site.get("requires_login_search") and not has_session(site["id"]):
        set_state(site["id"], "login_required")
        return (
            "Login chahiye: Sign in to {0}. GUI card par Sign in dabao ya "
            "`web login {0}` chalao, phir `web check {0}`. Password WAVE "
            "nahi maangta.".format(site["name"]))
    driver = driver or get_driver()
    restored = False
    try:
        title = driver.open(url, visible=False)
        restored = _restore_session_if_any(site, driver, url)
        if restored:
            try:
                title = driver.title() or title
                driver.reload()
            except Exception:
                pass
        text = ""
        try:
            text = driver.text() or ""
        except Exception:
            text = ""
    except Exception as exc:
        return _fail(exc)
    if site.get("requires_login_search") and not restored:
        set_state(site["id"], "login_required")
        return (
            "Login chahiye: Sign in to {0}. Saved session nahi mila. "
            "`web login {0}` chalao.".format(site["name"]))
    actionlog.record("web_search_site", site["id"], "ok")
    return "Site: {0}\nURL: {1}\nTitle: {2}\n\n{3}".format(
        site["name"], _safe_url(url), _clean(title, 160) or "(no title)",
        (text or "").strip()[:MAX_PAGE_TEXT] or "(koi result text nahi mila)")


# --------------------------------------------------------- sign-in workflow
def login_open(site_id, driver=None):
    """Open the site login page in a visible Chromium window. No password."""
    site = get_site(site_id)
    if site is None:
        return "Error: site nahi mili: {0}. `site list` dekho.".format(site_id)
    driver = driver or get_driver()
    try:
        driver.open(site["login_url"], visible=True)
    except Exception as exc:
        return _fail(exc)
    set_state(site["id"], "login_page")
    actionlog.record("web_login", site["id"], "login page opened")
    return (
        "Sign in to {0} - Chromium window khul gayi hai, UD sir.\n"
        "Aap khud login karo (password/OTP/captcha sab wahi). WAVE password "
        "nahi dekhega aur nahi save karega.\n"
        "Login ke baad: `web check {0}` chalao (ya GUI card par Check)."
        .format(site["name"], site["id"]))


def check_login(site_id, driver=None, wait=False):
    """Check page + cookies. On success save cookies/localStorage only."""
    site = get_site(site_id)
    if site is None:
        return "Error: site nahi mili: {0}. `site list` dekho.".format(site_id)
    driver = driver or get_driver()
    if wait:
        try:
            input("Login complete? Enter dabao: ")
        except (EOFError, KeyboardInterrupt):
            _say("")
    try:
        logged = is_logged_in(site, driver)
    except Exception as exc:
        return _fail(exc)
    if not logged:
        set_state(site["id"], "login_page" if _SIGNIN_STATE.get(site["id"]) else
                  "login_required")
        return (
            "Login abhi complete nahi hua: Sign in to {0}. Chromium window "
            "me login karo, phir `web check {0}` dobara chalao.".format(
                site["name"], site["id"]))
    try:
        cookies = driver.cookies() or []
        storage = driver.local_storage() or {}
        url = driver.url() or site["login_url"]
    except Exception as exc:
        return _fail(exc)
    try:
        saved = save_session(site["id"], cookies, storage, url=url)
    except WebControlError as exc:
        return _fail(exc)
    set_state(site["id"], "signed_in")
    return (
        "Signed in to {0}, UD sir. Session saved: {1} ({2} cookie(s), {3} "
        "storage key(s)). Koi password/OTP save nahi hua.".format(
            site["name"], session_path(site["id"]), len(saved["cookies"]),
            len(saved["local_storage"])))


def require_login(site_id):
    """Check before a site action: signed in or show sign-in card message."""
    site = get_site(site_id)
    if site is None:
        return "Error: site nahi mili: {0}".format(site_id)
    info = card_info(site["id"])
    if info["signed_in"]:
        return None
    return (
        "Login chahiye: {0}. `web login {1}` chalao ya GUI ke SIGN IN card "
        "par Sign in dabao.".format(info["title"], site["id"]))


def format_sites():
    lines = ["Sites, UD sir:", ""]
    for site in list_sites():
        login = site.get("login_url") or ""
        mark = "custom" if site.get("custom") else "built-in"
        lines.append("  {0:<10} {1:<14} {2:<8} {3}".format(
            site["id"], site["name"], mark, _safe_url(login)))
    lines.append("")
    lines.append("Add: site add <name> <login-url>   |   Remove: site remove <name>")
    lines.append("Sign in: web login <site> | web check <site> | session forget <site>")
    return "\n".join(lines)


def format_sessions():
    rows = list_sessions()
    if not rows:
        return "Koi saved session nahi hai, UD sir. `web login <site>` se sign in karo."
    lines = ["Saved sessions (cookies + localStorage only, no password):", ""]
    for row in rows:
        lines.append("  {0:<10} {1:<16} {2} ({3} cookies, {4} storage)".format(
            row["site"], row["name"], row["saved_at"],
            row["cookie_count"], row["storage_count"]))
    lines.append("")
    lines.append("Delete: session forget <site>")
    return "\n".join(lines)


# --------------------------------------------------------------- tool specs
def _spec(name, description, properties, required):
    return {
        "type": "function",
        "function": {
            "name": name, "description": description,
            "parameters": {"type": "object", "properties": properties,
                           "required": required},
        },
    }


TOOL_SPECS = [
    _spec("web_open", "Open a URL in WAVE Chromium. Restores the site's saved "
          "session if present. Returns title and page text.",
          {"url": {"type": "string"}}, ["url"]),
    _spec("web_read_page", "Read text of the currently open Chromium page.",
          {}, []),
    _spec("web_click", "Click an element by visible text or selector. Needs "
          "approval; send/post actions need separate confirm.",
          {"target": {"type": "string"}}, ["target"]),
    _spec("web_type", "Type text into a field by label or selector. Needs "
          "approval. Never types passwords/OTP/card data.",
          {"field": {"type": "string"}, "text": {"type": "string"}},
          ["field", "text"]),
    _spec("web_press", "Press a keyboard key in the page. Needs approval; "
          "Enter after typing asks send confirm.",
          {"key": {"type": "string"}}, ["key"]),
    _spec("web_screenshot", "Save a screenshot of the current page under "
          "data/screenshots/.", {}, []),
    _spec("web_site_search", "Search inside a registered site (Gmail, "
          "YouTube, GitHub, X, LinkedIn) with a query.",
          {"site": {"type": "string"}, "query": {"type": "string"}},
          ["site", "query"]),
    _spec("web_signin", "Open the visible Chromium login page for a site. "
          "UD sir logs in himself; WAVE never sees the password.",
          {"site": {"type": "string"}}, ["site"]),
    _spec("web_check_signin", "Check if login finished; if yes save cookies "
          "and localStorage session.", {"site": {"type": "string"}},
          ["site"]),
    _spec("web_send", "Send/post/comment by clicking a target after a confirm "
          "that shows what is going and where.", {"target": {"type": "string"}},
          []),
]


def _h_open(args):
    return open_url(args.get("url"))


def _h_read(_args):
    return read_page()


def _h_click(args):
    return click_target(args.get("target"))


def _h_type(args):
    return type_field(args.get("field"), args.get("text"))


def _h_press(args):
    return press_key(args.get("key"))


def _h_screenshot(_args):
    return page_screenshot()


def _h_search(args):
    return search_site(args.get("site"), args.get("query"))


def _h_signin(args):
    return login_open(args.get("site"))


def _h_check(args):
    return check_login(args.get("site"))


def _h_send(args):
    return send_action(args.get("target") or "Send")


HANDLERS = {
    "web_open": _h_open,
    "web_read_page": _h_read,
    "web_click": _h_click,
    "web_type": _h_type,
    "web_press": _h_press,
    "web_screenshot": _h_screenshot,
    "web_site_search": _h_search,
    "web_signin": _h_signin,
    "web_check_signin": _h_check,
    "web_send": _h_send,
    # Short aliases.
    "web_read": _h_read,
    "web_search_site": _h_search,
    "signin_open": _h_signin,
    "signin_check": _h_check,
}


def dispatch(name, arguments, request=""):
    """Run one web control tool. Always returns text, never raises."""
    handler = HANDLERS.get((name or "").strip())
    if handler is None:
        return "Error: aisa web control tool nahi hai: {0}".format(name)
    arguments = arguments if isinstance(arguments, dict) else {}
    try:
        return handler(arguments)
    except Exception as exc:
        return _fail(exc)
