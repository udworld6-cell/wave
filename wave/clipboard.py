"""Clipboard read/write (Phase 21).

Uses built-in OS tools only:
- Windows: powershell Get-Clipboard / clip (fallback Set-Clipboard)
- Linux: xclip or xsel (if installed)
- macOS: pbpaste / pbcopy

Clipboard text is never written to actions.log (only its length). Secret-like
text is refused on write and read. Tests inject a fake backend with
set_backend().
"""

import os
import re
import shutil
import subprocess
import sys

from . import actionlog, keys_check

_BACKEND = None


class ClipboardError(Exception):
    def __init__(self, message, fix=None):
        super().__init__(message)
        self.fix = fix


SENSITIVE_WORD = re.compile(
    r"(?i)\b(password|passwd|pwd|otp|cvv|passcode|api[\s_-]?key|"
    r"secret[\s_-]?key|private[\s_-]?key|access[\s_-]?token|auth[\s_-]?token)\b")
EXTRA_PATTERNS = (
    re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._\-]{12,}"),
    re.compile(r"(?i)\bauthorization\s*:\s*\S+"),
    re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"xox[baprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"sk-[A-Za-z0-9_\-]{16,}"),
    re.compile(r"AIza[0-9A-Za-z_\-]{20,}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"(?i)\b\d{6}\b\s*(?:is\s+)?(?:otp|code)\b"),
)


def secret_reason(text):
    """Return a short reason when text looks like a secret, else ''."""
    raw = str(text or "")
    if not raw.strip():
        return ""
    if SENSITIVE_WORD.search(raw):
        return "password/OTP/API key jaisa word mila"
    for pattern in EXTRA_PATTERNS:
        if pattern.search(raw):
            return "secret key/token jaisa pattern mila"
    for pattern, _label in keys_check.PATTERNS:
        if pattern.search(raw):
            return "API key jaisa pattern mila"
    return ""


def looks_like_secret(text):
    return bool(secret_reason(text))


class SystemBackend:
    name = "system clipboard"

    def _tool(self, *names):
        for name in names:
            found = shutil.which(name)
            if found:
                return name, found
        return None, None

    def available(self):
        if os.name == "nt" or sys.platform.startswith("win"):
            if shutil.which("powershell") or shutil.which("pwsh"):
                return True, "Windows clipboard (PowerShell)"
            if shutil.which("clip"):
                return True, "Windows clipboard (clip)"
            return False, "Windows clipboard tool nahi mila."
        if sys.platform == "darwin":
            if shutil.which("pbcopy") and shutil.which("pbpaste"):
                return True, "macOS pbcopy/pbpaste"
            return False, "macOS pbcopy/pbpaste nahi mila."
        tool, _path = self._tool("xclip", "xsel")
        if tool:
            return True, "Linux {0}".format(tool)
        return False, (
            "Linux clipboard tool nahi mila. Install: sudo apt install xclip "
            "(ya xsel).")

    def get(self):
        if os.name == "nt" or sys.platform.startswith("win"):
            shell = shutil.which("powershell") or shutil.which("pwsh")
            if shell:
                done = subprocess.run(
                    [shell, "-NoProfile", "-Command", "Get-Clipboard -Raw"],
                    capture_output=True, text=True, timeout=15)
                if done.returncode == 0:
                    return done.stdout or ""
                raise ClipboardError("Clipboard read nahi hua.",
                                     "clip get dobara try karo")
            raise ClipboardError(
                "Windows PowerShell clipboard ke liye nahi mila.",
                "Windows me clip set chalta hai; get ke liye PowerShell chahiye")
        if sys.platform == "darwin":
            tool, path = self._tool("pbpaste")
            if not path:
                raise ClipboardError("pbpaste nahi mila.",
                                     "macOS par built-in pbpaste chahiye")
            done = subprocess.run([path], capture_output=True, text=True,
                                  timeout=15)
            if done.returncode != 0:
                raise ClipboardError("Clipboard read nahi hua.")
            return done.stdout or ""
        tool, path = self._tool("xclip", "xsel")
        if not path:
            raise ClipboardError(
                "Linux clipboard tool nahi mila.",
                "sudo apt install xclip (ya xsel)")
        command = ([path, "-selection", "clipboard", "-o"] if tool == "xclip"
                   else [path, "--clipboard", "--output"])
        try:
            done = subprocess.run(command, capture_output=True, text=True,
                                  timeout=15)
        except (OSError, subprocess.SubprocessError) as exc:
            raise ClipboardError("Clipboard read fail: {0}".format(exc)) from None
        if done.returncode != 0:
            raise ClipboardError(
                "Clipboard read nahi hua (display/xclip check karo).",
                "xclip -selection clipboard -o se test karo")
        return done.stdout or ""

    def set(self, text):
        data = str(text or "")
        if os.name == "nt" or sys.platform.startswith("win"):
            clip = shutil.which("clip")
            if clip:
                done = subprocess.run([clip], input=data, text=True,
                                      timeout=15)
                if done.returncode == 0:
                    return True
            shell = shutil.which("powershell") or shutil.which("pwsh")
            if shell:
                safe = data.replace("'", "''")
                done = subprocess.run(
                    [shell, "-NoProfile", "-Command",
                     "Set-Clipboard -Value '{0}'".format(safe)],
                    capture_output=True, text=True, timeout=15)
                if done.returncode == 0:
                    return True
            raise ClipboardError(
                "Clipboard write nahi hua.",
                "PowerShell ya clip check karo")
        if sys.platform == "darwin":
            tool, path = self._tool("pbcopy")
            if not path:
                raise ClipboardError("pbcopy nahi mila.",
                                     "macOS par built-in pbcopy chahiye")
            done = subprocess.run([path], input=data, text=True, timeout=15)
            if done.returncode != 0:
                raise ClipboardError("Clipboard write nahi hua.")
            return True
        tool, path = self._tool("xclip", "xsel")
        if not path:
            raise ClipboardError(
                "Linux clipboard tool nahi mila.",
                "sudo apt install xclip (ya xsel)")
        command = ([path, "-selection", "clipboard"] if tool == "xclip"
                   else [path, "--clipboard", "--input"])
        try:
            done = subprocess.run(command, input=data, text=True,
                                  capture_output=True, timeout=15)
        except (OSError, subprocess.SubprocessError) as exc:
            raise ClipboardError("Clipboard write fail: {0}".format(exc)) from None
        if done.returncode != 0:
            raise ClipboardError(
                "Clipboard write nahi hua (display/xclip check karo).",
                "xclip check karo")
        return True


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


def _available(backend):
    if hasattr(backend, "available"):
        try:
            result = backend.available()
            if isinstance(result, tuple):
                return bool(result[0]), str(result[1])
            return bool(result), "ready" if result else "unavailable"
        except Exception as exc:
            return False, str(exc)
    return True, "ready"


def get_text():
    """Read clipboard text. Refuses secret-like content and never logs it."""
    backend = _BACKEND
    ok, message = _available(backend)
    if not ok:
        raise ClipboardError(message, "xclip install karo ya Windows/macOS par chalao")
    try:
        raw = backend.get()
    except ClipboardError:
        raise
    except Exception as exc:
        raise ClipboardError("Clipboard read fail: {0}".format(exc)) from None
    text = "" if raw is None else str(raw)
    actionlog.record("clip", "get", "chars={0}".format(len(text)))
    reason = secret_reason(text)
    if reason:
        raise ClipboardError(
            "Refused: clipboard me secret jaisa text hai ({0}). "
            "WAVE use nahi karega.".format(reason),
            "Secret clipboard se hatao, phir try karo")
    return text


def set_text(text):
    """Write text to clipboard. Refuses secret-like text; logs only length."""
    raw = "" if text is None else str(text)
    reason = secret_reason(raw)
    if reason:
        actionlog.record("clip", "set", "refused secret")
        raise ClipboardError(
            "Refused: secret jaisa text clipboard me nahi bhejunga ({0}).".format(
                reason),
            "Password/API key/OTP clipboard me mat daalo")
    backend = _BACKEND
    ok, message = _available(backend)
    if not ok:
        raise ClipboardError(message, "xclip install karo ya Windows/macOS par chalao")
    try:
        backend.set(raw)
    except ClipboardError:
        raise
    except Exception as exc:
        raise ClipboardError("Clipboard write fail: {0}".format(exc)) from None
    actionlog.record("clip", "set", "chars={0}".format(len(raw)))
    return len(raw)


# Clear names for other modules / tests.
clipboard_get = get_text
clipboard_set = set_text
