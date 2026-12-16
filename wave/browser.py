"""Playwright browser engine for WAVE.

The engine is lazy. Nothing here imports Playwright until a page is opened,
so the Phase 1 CLI still starts when Playwright is not installed.

Rules for this module:
- WAVE never types a password and never stores one.
- One profile folder per site, under data/browser/<site>/, so sessions do
  not mix.
"""

import os
import re
import shutil
import sys
from pathlib import Path
from urllib.parse import urlsplit

from . import config, store


class BrowserError(Exception):
    """A browser problem that the user can fix. Never a traceback."""

    def __init__(self, message, fix=None):
        super().__init__(message)
        self.fix = fix


def has_display():
    """True when a visible window can open."""
    if sys.platform.startswith("win") or sys.platform == "darwin":
        return True
    return bool(
        os.environ.get("DISPLAY")
        or os.environ.get("WAYLAND_DISPLAY")
        or os.environ.get("MIR_SOCKET")
    )


def normalise_url(text):
    """Turn input into a full http(s) URL, or raise BrowserError."""
    text = (text or "").strip().strip("'\"")
    if not text:
        raise BrowserError(
            "URL do, UD sir. Example: open https://example.com",
            "python -m wave open https://example.com",
        )
    if "://" not in text:
        text = "https://" + text
    parts = urlsplit(text)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise BrowserError(
            "Ye URL theek nahi lagta: {0}".format(text),
            "python -m wave open https://example.com",
        )
    return text


def site_key(url):
    """A short, safe folder name for the site in this URL."""
    host = urlsplit(url if "://" in url else "https://" + url).hostname or ""
    host = host.lower()
    if host.startswith("www."):
        host = host[4:]
    key = re.sub(r"[^a-z0-9.-]+", "-", host)
    key = re.sub(r"\.+", "-", key)
    key = re.sub(r"-+", "-", key).strip("-")
    return key or "site"


def profile_dir(url):
    """One folder per site: data/browser/<site>/"""
    return config.BROWSER_DIR / site_key(url)


# Where Chrome and Edge normally live. `auto` means: use one of these.
CHANNEL_PATHS = {
    "chrome": {
        "win32": [
            r"%ProgramFiles%\Google\Chrome\Application\chrome.exe",
            r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe",
            r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe",
        ],
        "darwin": [
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "~/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        ],
        "linux": [
            "/usr/bin/google-chrome",
            "/usr/bin/google-chrome-stable",
            "/opt/google/chrome/chrome",
        ],
    },
    "msedge": {
        "win32": [
            r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe",
            r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe",
        ],
        "darwin": [
            "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
            "~/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
        ],
        "linux": [
            "/usr/bin/microsoft-edge",
            "/usr/bin/microsoft-edge-stable",
            "/opt/microsoft/msedge/msedge",
        ],
    },
}


def _platform_key():
    if sys.platform.startswith("win"):
        return "win32"
    if sys.platform == "darwin":
        return "darwin"
    return "linux"


def find_system_browser():
    """Return ('chrome'|'msedge', path) or (None, None)."""
    platform = _platform_key()
    for channel, by_platform in CHANNEL_PATHS.items():
        for raw in by_platform.get(platform, []):
            path = os.path.expandvars(os.path.expanduser(raw))
            if os.path.isfile(path):
                return channel, path

    if platform == "linux":
        for name, channel in (
            ("google-chrome", "chrome"),
            ("google-chrome-stable", "chrome"),
            ("microsoft-edge", "msedge"),
        ):
            found = shutil.which(name)
            if found:
                return channel, found
    return None, None


def find_system_channel():
    """The Playwright channel name for the browser on this PC, or None."""
    channel, _path = find_system_browser()
    return channel


def engine_setting():
    data = store.load()
    engine = (data.get("browser") or {}).get("engine") or config.DEFAULT_ENGINE
    return engine if engine in config.BROWSER_ENGINES else config.DEFAULT_ENGINE


def _plain(text):
    encoding = getattr(sys.stdout, "encoding", None) or "utf-8"
    try:
        text.encode(encoding)
        return text
    except (UnicodeEncodeError, LookupError):
        return text.encode("ascii", "replace").decode("ascii")


def say(text=""):
    print(_plain(text))


class Browser:
    """One controllable browser per WAVE process.

    open(url)            open a page, return its title
    title()              title of the page that is open
    wait_for_login(site) visible window, the user logs in, save profile
    screenshot(path)     save a PNG of the page
    close()              close the window and stop Playwright
    """

    def __init__(self, engine=None, headless=None):
        self.engine = engine or engine_setting()
        self.headless = headless
        self._pw = None
        self._context = None
        self._page = None
        self._site = None

    # -- internals ---------------------------------------------------
    def _launch(self, url, headless):
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            raise BrowserError(
                "Playwright install nahi hai, UD sir.",
                "python -m wave setup",
            )

        target = profile_dir(url)
        try:
            target.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise BrowserError(
                "Profile folder nahi ban paya: {0}\n{1}".format(target, exc),
                "wave folder ko aisa jagah rakho jahan likhne ki permission ho",
            )

        self._pw = sync_playwright().start()
        attempts = []
        if self.engine == "auto":
            channel = find_system_channel()
            if channel:
                attempts.append(channel)
            # Chrome/Edge missing: use Playwright's own Chromium.
        # "chromium" is still Playwright's own Chromium, not Chrome or Edge.
        # The full build is more reliable for logins than the headless shell.
        attempts.extend(["chromium", None])

        last_error = None
        for channel in attempts:
            options = {"user_data_dir": str(target), "headless": headless}
            if channel:
                options["channel"] = channel
            try:
                self._context = self._pw.chromium.launch_persistent_context(**options)
                self._site = site_key(url)
                # Use a fresh tab. Leave the starter tab alone: closing it
                # can take the whole context down on some systems.
                self._page = self._context.new_page()
                return self._page
            except Exception as exc:  # Playwright errors are noisy.
                last_error = exc

        self._stop_playwright()
        text = str(last_error or "")
        if "shared libraries" in text:
            raise BrowserError(
                "Chromium ke system libraries is PC par nahi hain, UD sir.",
                "python -m playwright install-deps chromium" if sys.platform
                .startswith("linux") else "python -m wave setup",
            ) from last_error
        if "Executable doesn't exist" in text or "executable doesn't exist" in text:
            raise BrowserError(
                "Chromium download nahi hai, UD sir.",
                "python -m wave setup",
            ) from last_error
        if self.engine == "auto" and not find_system_channel():
            raise BrowserError(
                "Chrome ya Edge is PC par nahi mila, aur Chromium bhi nahi hai.",
                "python -m wave setup",
            ) from last_error
        raise BrowserError(
            "Browser window nahi khuli, UD sir. Engine theek nahi hai.",
            "python -m wave setup",
        ) from last_error

    def _stop_playwright(self):
        if self._pw is not None:
            try:
                self._pw.stop()
            except Exception:
                pass
        self._pw = None

    def _page_for(self, url, headless):
        key = site_key(url)
        if self._page is not None and self._context is not None and self._site == key:
            try:
                alive = not self._page.is_closed()
            except Exception:
                alive = False
            same_mode = self.headless is None or self.headless == headless
            if alive and same_mode:
                return self._page
        self.close()
        self.headless = headless
        return self._launch(url, headless)

    def _go(self, url, headless):
        page = self._page_for(url, headless)
        try:
            page.goto(url, wait_until="domcontentloaded",
                      timeout=config.BROWSER_TIMEOUT_MS)
        except Exception as exc:
            text = str(exc)
            if "ERR_NAME_NOT_RESOLVED" in text or "ERR_INTERNET" in text \
                    or "ERR_CONNECTION" in text or "Timeout" in text:
                raise BrowserError(
                    "Site nahi khuli: {0}\nInternet ya Wi-Fi check karo, UD sir.".format(url),
                    "ping example.com",
                ) from exc
            raise BrowserError(
                "Page khulta waqt problem hui: {0}".format(url),
                "python -m wave open https://example.com",
            ) from exc
        return page

    # -- public API --------------------------------------------------
    def open(self, url):
        """Open the page and return its title."""
        url = normalise_url(url)
        headless = self.headless if self.headless is not None else not has_display()
        page = self._go(url, headless)
        try:
            title = page.title()
        except Exception:
            title = ""
        return title or "(no title)"

    def title(self):
        if self._page is None:
            raise BrowserError(
                "Pehle koi page kholo: open https://example.com",
                "python -m wave open https://example.com",
            )
        try:
            return self._page.title() or "(no title)"
        except Exception as exc:
            raise BrowserError("Title nahi mila, page band ho gaya.") from exc

    def wait_for_login(self, site):
        """Open a visible window. The user logs in. Then save the profile."""
        url = normalise_url(site)
        if not has_display():
            raise BrowserError(
                "Display nahi mila, UD sir. Login ke liye visible window chahiye.",
                "Desktop par chalao: python -m wave login {0}".format(url),
            )

        self.close()
        self.headless = False
        page = self._go(url, headless=False)

        say("")
        say("Window khul gayi hai, UD sir.")
        say("DU login karo, code tumhare phone par aayega.")
        say("WAVE khud password nahi likhega. WAVE code bhi nahi maangega.")
        say("Login ho jaye, phir is terminal me Enter dabao.")
        say("")
        try:
            input("Login complete? Enter dabao: ")
        except (EOFError, KeyboardInterrupt):
            say("")
            say("Login ruk gaya. Jo login ho gaya, wahi save hua.")

        folder = profile_dir(url)
        self.close()
        return "Profile saved: {0}".format(folder)

    def page_text(self):
        """Readable text of the open page. Used by the web fallback."""
        if self._page is None:
            raise BrowserError(
                "Pehle koi page kholo: open https://example.com",
                "python -m wave web read https://example.com",
            )
        try:
            return self._page.inner_text("body")
        except Exception as exc:
            raise BrowserError("Page ka text nahi mila.") from exc

    def screenshot(self, path):
        if self._page is None:
            raise BrowserError(
                "Pehle koi page kholo: open https://example.com",
                "python -m wave open https://example.com",
            )
        target = Path(path).expanduser()
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            self._page.screenshot(path=str(target), full_page=False)
        except Exception as exc:
            raise BrowserError(
                "Screenshot nahi ban paya: {0}".format(target)
            ) from exc
        return str(target)

    def close(self):
        if self._context is not None:
            try:
                self._context.close()
            except Exception:
                pass
        self._context = None
        self._page = None
        self._site = None
        self._stop_playwright()


# -- shared session and tool registration ----------------------------
_SESSION = None


def session():
    """The browser for this process. Started on first use."""
    global _SESSION
    if _SESSION is None:
        _SESSION = Browser()
    return _SESSION


def close_session():
    global _SESSION
    if _SESSION is not None:
        try:
            _SESSION.close()
        finally:
            _SESSION = None


def _open_tool(argument):
    from . import browser_setup
    browser_setup.ensure_ready()
    url = normalise_url(argument)
    title = session().open(url)
    profile = profile_dir(url)
    return "Title: {0}\nProfile: {1}".format(title, profile)


def _login_tool(argument):
    from . import browser_setup
    browser_setup.ensure_ready()
    url = normalise_url(argument)
    return session().wait_for_login(url)


def register_tools():
    """Add the browser tools to the registry. Safe to call twice."""
    from .tools import Tool, get, register

    if get("open") is None:
        register(Tool("open", "open a page and show its title", _open_tool))
    if get("login") is None:
        register(Tool("login", "open a site window so you can log in", _login_tool))
