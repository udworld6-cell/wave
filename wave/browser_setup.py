"""Install and repair what the browser engine needs.

Nothing is downloaded until the user types `ok`, and the plan with the
download sizes is printed first.
"""

import importlib.util
import os
import subprocess
import sys
import time

from . import browser, config, store

PLAYWRIGHT_SIZE_MB = 5
CHROMIUM_SIZE_MB = 170


def say(text=""):
    browser.say(text)


def playwright_installed():
    try:
        return importlib.util.find_spec("playwright") is not None
    except (ImportError, ValueError):
        return False


def chromium_ready():
    """True when Playwright's own Chromium is on this PC."""
    if not playwright_installed():
        return False
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as play:
            path = play.chromium.executable_path
        return bool(path) and os.path.exists(path)
    except Exception:
        return False


def plan(engine=None):
    """List of steps: (name, size_in_MB, [command...])"""
    engine = engine or browser.engine_setting()
    steps = []

    if not playwright_installed():
        steps.append(
            (
                "Playwright package",
                PLAYWRIGHT_SIZE_MB,
                [sys.executable, "-m", "pip", "install", "playwright"],
            )
        )

    if engine == "auto" and browser.find_system_channel():
        return steps  # Chrome or Edge is already here. No download.

    if not chromium_ready():
        steps.append(
            (
                "Chromium browser",
                CHROMIUM_SIZE_MB,
                [sys.executable, "-m", "playwright", "install", "chromium"],
            )
        )
    return steps


def show_plan(steps):
    total = sum(size for _name, size, _cmd in steps)
    say("")
    say("Pehle ye download karna hai, UD sir:")
    for name, size, _cmd in steps:
        say("  - {0}: about {1} MB".format(name, size))
    say("  Total: about {0} MB. Ek baar hi. Internet chahiye.".format(total))
    say("  Download aapke PC ke user folder me jayega, pendrive me nahi.")
    say("")


def confirm():
    """Wait for the user to type ok. Anything else downloads nothing."""
    try:
        answer = input("Shuru karu? Type ok to continue: ")
    except (EOFError, KeyboardInterrupt):
        say("")
        return False
    return answer.strip().lower() == "ok"


def run_step(name, command):
    """Run one install command and stream short progress lines."""
    say("")
    say("Start: {0}".format(name))
    say("  {0}".format(" ".join(command)))
    try:
        process = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    except (OSError, ValueError) as exc:
        raise browser.BrowserError(
            "Command nahi chala: {0}".format(name),
            "python -m pip install playwright",
        ) from exc

    last = ""
    output = []
    for line in process.stdout:
        line = line.rstrip()
        if not line:
            continue
        last = line
        output.append(line)
        say("  " + line[-160:])
    code = process.wait()
    if code != 0:
        joined = "\n".join(output[-40:])
        if "externally-managed-environment" in joined or "PEP 668" in joined:
            raise browser.BrowserError(
                "Python ne install rok diya (system Python hai).\n"
                "Last line: {0}".format(last[-160:]),
                "python -m pip install --user playwright",
            )
        raise browser.BrowserError(
            "Download fail hua: {0}\nLast line: {1}".format(name, last[-160:]),
            "python -m wave setup",
        )
    say("Done: {0}".format(name))


def install(steps):
    for name, _size, command in steps:
        run_step(name, command)


def _save_ok(data):
    data.setdefault("browser", {})
    data["browser"]["setup_ok_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    store.save(data)


def run_setup(data, auto_ok=False):
    """`wave setup`: install or repair. Return True when the engine is ready."""
    engine = (data.get("browser") or {}).get("engine") or config.DEFAULT_ENGINE
    steps = plan(engine)

    if not steps:
        if engine == "auto":
            channel, path = browser.find_system_browser()
            say("Sab ready hai, UD sir. Browser: {0} ({1})".format(channel, path))
        else:
            say("Sab ready hai, UD sir. Playwright ka Chromium mil gaya.")
        _save_ok(data)
        return True

    if engine == "auto" and browser.find_system_channel():
        pass
    elif engine == "auto":
        say("")
        say("Chrome ya Edge is PC par nahi mila.")
        say("Isliye WAVE Playwright ka apna Chromium download karega.")

    show_plan(steps)
    if not auto_ok:
        if not confirm():
            say("Kuch download nahi hua. Jab ready ho, `python -m wave setup` chalao.")
            return False

    steps = plan(engine)  # Recheck, a step may be done already.
    install(steps)

    if not playwright_installed():
        raise browser.BrowserError(
            "Install ke baad bhi Playwright ready nahi hua.",
            "python -m wave setup",
        )
    needs_chromium = not (engine == "auto" and browser.find_system_channel())
    if needs_chromium and not chromium_ready():
        raise browser.BrowserError(
            "Install ke baad bhi Chromium ready nahi hua.",
            "python -m wave setup",
        )

    _save_ok(data)
    say("")
    say("Setup ho gaya, UD sir.")
    return True


def ensure_ready():
    """Used by open/login: check first, download only after `ok`."""
    data = store.load()
    engine = (data.get("browser") or {}).get("engine") or config.DEFAULT_ENGINE
    steps = plan(engine)
    if not steps:
        return True

    say("")
    say("Browser engine abhi ready nahi hai, UD sir.")
    if engine == "auto" and not browser.find_system_channel():
        say("Chrome ya Edge is PC par nahi mila.")
    show_plan(steps)
    if not confirm():
        say("Kuch download nahi hua.")
        raise browser.BrowserError(
            "Download ke bina browser nahi khulega.",
            "python -m wave setup",
        )

    install(plan(engine))
    if not playwright_installed():
        raise browser.BrowserError(
            "Playwright install nahi hua.",
            "python -m wave setup",
        )
    if not browser.find_system_channel() and not chromium_ready():
        raise browser.BrowserError(
            "Chromium download nahi hua.",
            "python -m wave setup",
        )

    _save_ok(data)
    say("")
    say("Engine ready hai, UD sir.")
    return True
