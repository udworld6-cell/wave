"""Local PC notifications (Phase 21).

Uses only free/built-in tools:
- Windows: PowerShell Windows Forms NotifyIcon balloon (built-in)
- Linux: notify-send (if installed)
- macOS: osascript display notification
Manual `notify <text>` always attempts a notification. Automatic "long task
done" notifications are OFF by default (data/notify.json enabled=false).
Secret-like text is refused. Tests inject a fake backend with set_backend().
"""

import datetime
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from . import actionlog, clipboard, config

DEFAULT_MIN_SECONDS = 30
_BACKEND = None
_LISTENERS = []
_LAST = [None]


def _settings_path():
    raw = getattr(config, "NOTIFY_FILE", None)
    default = Path(getattr(config, "BASE_DIR", ".")) / "data" / "notify.json"
    if raw is not None and Path(raw) != default:
        return Path(raw)
    return Path(getattr(config, "DATA_DIR", default.parent)) / "notify.json"


def default_settings():
    return {"enabled": False, "on_long_task": True, "min_seconds": 20}


def load_settings():
    settings = default_settings()
    try:
        saved = json.loads(_settings_path().read_text(encoding="utf-8"))
        if isinstance(saved, dict):
            for key in settings:
                if key in saved:
                    settings[key] = saved[key]
    except Exception:
        pass
    settings["enabled"] = bool(settings.get("enabled", False))
    settings["on_long_task"] = bool(settings.get("on_long_task", True))
    try:
        settings["min_seconds"] = max(1, int(settings.get("min_seconds") or 20))
    except (TypeError, ValueError):
        settings["min_seconds"] = DEFAULT_MIN_SECONDS
    return settings


def save_settings(settings):
    path = _settings_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(settings, ensure_ascii=False, indent=2),
                        encoding="utf-8")
        return True
    except Exception:
        return False


def update_setting(key, value):
    settings = load_settings()
    settings[key] = value
    save_settings(settings)
    return settings


def set_enabled(value):
    update_setting("enabled", bool(value))
    return bool(value)


def settings_summary():
    s = load_settings()
    return "\n".join([
        "Notification settings, UD sir:",
        "  Auto notification (lamba kaam): {0} (default OFF)".format(
            "ON" if s["enabled"] else "OFF"),
        "  Long task par hi: {0} (min {1}s)".format(
            "ON" if s["on_long_task"] else "OFF", s["min_seconds"]),
        "  Manual `notify <text>` hamesha try karta hai.",
        "  GUI me notification banner bhi dikhta hai.",
    ])


class SystemBackend:
    name = "system notification"

    def available(self):
        if os.name == "nt" or sys.platform.startswith("win"):
            if shutil.which("powershell") or shutil.which("pwsh"):
                return True, "Windows PowerShell notification"
            return False, "Windows notification ke liye PowerShell nahi mila."
        if sys.platform == "darwin":
            if shutil.which("osascript"):
                return True, "macOS osascript"
            return False, "macOS osascript nahi mila."
        if shutil.which("notify-send"):
            return True, "Linux notify-send"
        return False, (
            "Linux notification tool nahi mila. Install: "
            "sudo apt install libnotify-bin (notify-send).")

    def notify(self, title, text):
        title = str(title or "WAVE")
        text = str(text or "")
        if os.name == "nt" or sys.platform.startswith("win"):
            shell = shutil.which("powershell") or shutil.which("pwsh")
            if not shell:
                return False, "PowerShell nahi mila."
            safe_title = title.replace("'", "''")
            safe_text = text.replace("'", "''")
            script = (
                "Add-Type -AssemblyName System.Windows.Forms; "
                "Add-Type -AssemblyName System.Drawing; "
                "$n = New-Object System.Windows.Forms.NotifyIcon; "
                "$n.Icon = [System.Drawing.SystemIcons]::Information; "
                "$n.Visible = $true; "
                "$n.ShowBalloonTip(4000, '{0}', '{1}', "
                "[System.Windows.Forms.ToolTipIcon]::Info); "
                "Start-Sleep -Milliseconds 600; $n.Dispose();"
            ).format(safe_title, safe_text)
            try:
                done = subprocess.run(
                    [shell, "-NoProfile", "-Command", script],
                    capture_output=True, text=True, timeout=20)
            except (OSError, subprocess.SubprocessError) as exc:
                return False, "Notification fail: {0}".format(exc)
            if done.returncode != 0:
                return False, "Windows notification fail: {0}".format(
                    (done.stderr or done.stdout or "")[:120])
            return True, "Windows notification bheja"
        if sys.platform == "darwin":
            tool = shutil.which("osascript")
            if not tool:
                return False, "osascript nahi mila."
            script = "display notification \"{0}\" with title \"{1}\"".format(
                text.replace('"', '\\"'), title.replace('"', '\\"'))
            try:
                done = subprocess.run([tool, "-e", script],
                                      capture_output=True, text=True,
                                      timeout=15)
            except (OSError, subprocess.SubprocessError) as exc:
                return False, "Notification fail: {0}".format(exc)
            if done.returncode != 0:
                return False, "macOS notification fail."
            return True, "macOS notification bheja"
        tool = shutil.which("notify-send")
        if not tool:
            return False, (
                "notify-send nahi mila. Install: sudo apt install "
                "libnotify-bin.")
        try:
            done = subprocess.run([tool, title, text],
                                  capture_output=True, text=True, timeout=15)
        except (OSError, subprocess.SubprocessError) as exc:
            return False, "Notification fail: {0}".format(exc)
        if done.returncode != 0:
            return False, "notify-send fail: {0}".format(
                (done.stderr or "")[:120])
        return True, "Linux notification bheja"


_SYSTEM = SystemBackend()
_BACKEND = _SYSTEM


def set_backend(backend):
    global _BACKEND
    _BACKEND = backend
    return backend


def reset_backend():
    global _BACKEND
    _BACKEND = _SYSTEM


def get_backend():
    return _BACKEND


def add_listener(callback):
    if callback not in _LISTENERS:
        _LISTENERS.append(callback)
    return callback


def set_listener(callback):
    _LISTENERS.clear()
    if callback is not None:
        _LISTENERS.append(callback)
    return callback


def remove_listener(callback):
    try:
        _LISTENERS.remove(callback)
    except ValueError:
        pass


def last_notification():
    return dict(_LAST[0]) if _LAST[0] else None


def _notify_listeners(entry):
    for callback in list(_LISTENERS):
        try:
            callback(entry)
        except Exception:
            pass


def notify(text, title="WAVE", backend=None, quiet=False):
    """Send one local PC notification. Returns a result dict."""
    raw = str(text or "").strip()
    if not raw:
        return {"sent": False, "reason": "text khali hai", "refused": False}
    reason = clipboard.secret_reason(raw)
    if reason:
        actionlog.record("notify", "refused", "secret")
        return {
            "sent": False, "refused": True,
            "reason": "Refused: secret jaisa text notification me nahi bhejunga ({0}).".format(
                reason),
        }
    if len(raw) > 240:
        raw = raw[:237].rstrip() + "..."
    target = backend or _BACKEND
    if hasattr(target, "available"):
        try:
            result = target.available()
        except Exception as exc:
            result = (False, str(exc))
        if isinstance(result, tuple) and result:
            ok = bool(result[0])
            message = str(result[1]) if len(result) > 1 else ""
        elif isinstance(result, bool):
            ok, message = result, ""
        else:
            ok, message = bool(result), ""
        if not ok:
            return {"sent": False, "refused": False, "reason": message,
                    "title": title, "text": raw}
    try:
        if hasattr(target, "notify"):
            result = target.notify(title, raw)
            if isinstance(result, tuple) and result and result[0] is False:
                return {"sent": False, "refused": False,
                        "reason": str(result[1] if len(result) > 1 else
                                      "notification fail"),
                        "title": title, "text": raw}
        elif hasattr(target, "send"):
            result = target.send(title, raw)
            if isinstance(result, tuple) and result and result[0] is False:
                return {"sent": False, "refused": False,
                        "reason": str(result[1] if len(result) > 1 else
                                      "notification fail"),
                        "title": title, "text": raw}
        else:
            return {"sent": False, "refused": False,
                    "reason": "notification backend nahi hai",
                    "title": title, "text": raw}
    except Exception as exc:
        return {"sent": False, "refused": False,
                "reason": "Notification fail: {0}".format(exc),
                "title": title, "text": raw}
    entry = {
        "sent": True, "title": str(title), "text": raw,
        "time": datetime.datetime.now().strftime("%H:%M:%S"),
    }
    _LAST[0] = entry
    actionlog.record("notify", title, "sent chars={0}".format(len(raw)))
    _notify_listeners(entry)
    return entry


def notify_on_long_task(elapsed_seconds, task_name="Kaam"):
    """Small 'task done' notification only when setting is ON and task long."""
    settings = load_settings()
    if not settings.get("enabled") or not settings.get("on_long_task"):
        return {"sent": False, "reason": "auto notification OFF"}
    try:
        elapsed = float(elapsed_seconds or 0)
    except (TypeError, ValueError):
        elapsed = 0.0
    if elapsed < settings.get("min_seconds", DEFAULT_MIN_SECONDS):
        return {"sent": False, "reason": "task long nahi tha"}
    text = "{0} poora hua ({1:.0f}s).".format(task_name, elapsed)
    return notify(text, title="WAVE - kaam poora")


def maybe_task_done(elapsed_seconds, task_name="Kaam"):
    return notify_on_long_task(elapsed_seconds, task_name)


# Short aliases.
send = notify
notify_long = notify_on_long_task
