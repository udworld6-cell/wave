"""One Risk Warning format for the CLI and the GUI.

Every dangerous or control action asks first. The warning says:
- what it will do
- what can break
- how to get back

Only a real yes continues. UD sir can allow one type of work for this
session with "yes, aage bhi isi type ka kaam bina poochhe", but delete,
format and shutdown always ask again.
"""

import sys

from . import console

ALWAYS_CONFIRM = frozenset(("delete", "format", "shutdown"))
SESSION_PHRASE = "yes, aage bhi isi type ka kaam bina poochhe"
_SESSION = set()
_APPROVER = None
_STOP_CHECK = None


class RiskWarning(dict):
    """A dict with a stable shape, used by CLI text and GUI box."""

    @property
    def always_confirm(self):
        return bool(self.get("always_confirm"))


def set_approver(func):
    """GUI hook: func(warning) -> bool or answer string."""
    global _APPROVER
    _APPROVER = func


def set_stop_check(func):
    global _STOP_CHECK
    _STOP_CHECK = func


def stopped():
    if _STOP_CHECK is None:
        return False
    try:
        return bool(_STOP_CHECK())
    except Exception:
        return False


def reset_session():
    _SESSION.clear()


def session_categories():
    return sorted(_SESSION)


def is_session_approved(category):
    return bool(category) and category in _SESSION and category not in ALWAYS_CONFIRM


def make_warning(action, what, can_break, how_back, category=None,
                 always_confirm=False, details=None):
    category = (category or action or "action").strip().lower()
    always = bool(always_confirm) or category in ALWAYS_CONFIRM
    warning = RiskWarning({
        "kind": "risk_warning",
        "action": action or category,
        "category": category,
        "title": "RISK WARNING",
        "what": str(what or "").strip(),
        "can_break": str(can_break or "").strip(),
        "how_back": str(how_back or "").strip(),
        "always_confirm": always,
        "details": [str(item) for item in (details or [])],
    })
    return warning


def warning_from_preview(preview, action="action", category=None,
                         what=None, can_break=None, how_back=None,
                         always_confirm=False):
    lines = [str(item) for item in (preview or []) if str(item).strip()]
    first = lines[0] if lines else action
    joined = " | ".join(lines)
    if what is None:
        what = action + ": " + first if action and action != "action" else first
    if can_break is None:
        can_break = (
            "File, app ya system setting badal sakti hai; galti se kuch "
            "delete ya overwrite ho sakta hai.")
    if how_back is None:
        how_back = None
        for line in lines:
            low = line.lower()
            if any(word in low for word in (
                    "trash", "wapas", "backup", "restore", "checkpoint",
                    "undo", "trash id")):
                how_back = line
                break
        if how_back is None:
            how_back = (
                "Turant STOP (Ctrl+Alt+W). Backup, checkpoint ya trash se "
                "wapas karne ki koshish karo; agar backup nahi hai to wapas "
                "nahi aa sakta.")
    return make_warning(
        action, what, can_break, how_back, category=category,
        always_confirm=always_confirm, details=lines)


def format_warning(warning):
    """The one text format shown in the CLI and inside the GUI warning box."""
    lines = [
        "RISK WARNING, UD sir:",
        "  Kya karega: {0}".format(warning.get("what") or "-"),
        "  Kya bigad sakta hai: {0}".format(warning.get("can_break") or "-"),
        "  Kaise wapas ho sakta hai: {0}".format(warning.get("how_back") or "-"),
    ]
    details = warning.get("details") or []
    if details:
        lines.append("  Details:")
        for detail in details:
            lines.append("    - " + str(detail))
    lines.append("  Isi type ka kaam session bhar ke liye: " + SESSION_PHRASE)
    if warning.get("always_confirm"):
        lines.append(
            "  Note: delete, format aur shutdown har baar poochenge.")
    lines.append("  Aage badhna hai? Type yes (no = cancel).")
    return "\n".join(lines)


def _parse_answer(raw):
    if isinstance(raw, bool):
        return raw, False
    if raw is None:
        return False, False
    text = str(raw).strip().lower()
    session = (
        text.startswith("yes, aage") or text.startswith("yes aage")
        or "aage bhi" in text or text in ("session", "yes session"))
    approved = text in ("yes", "y") or session
    return approved, session


def _default_ask(warning):
    console.say("")
    console.say(format_warning(warning))
    console.say("  Answer: yes = continue, no = cancel (yes/no)")
    console.say("")
    try:
        return input("yes/no: ")
    except (EOFError, KeyboardInterrupt):
        console.say("")
        return "no"


def request(action, what, can_break, how_back, category=None,
            always_confirm=False, details=None, ask=None):
    """Ask before an action. Return True only for yes or session approval."""
    warning = make_warning(
        action, what, can_break, how_back, category=category,
        always_confirm=always_confirm, details=details)
    category = warning["category"]
    if is_session_approved(category):
        return True
    if stopped():
        console.say("STOP active hai, UD sir. Pehle `pc resume` chalao.")
        return False
    raw = None
    if ask is not None:
        raw = ask(warning)
    elif _APPROVER is not None:
        try:
            raw = _APPROVER(warning)
        except (EOFError, KeyboardInterrupt):
            raw = "no"
    else:
        raw = _default_ask(warning)
    if stopped():
        return False
    approved, session = _parse_answer(raw)
    if approved and session and not warning["always_confirm"]:
        _SESSION.add(category)
        console.say(
            "Session approval ON ({0}). Delete/format/shutdown phir bhi "
            "har baar poochenge.".format(category))
    if not approved:
        console.say("Cancel, UD sir. Kuch nahi badla.")
    return approved


def confirm_preview(preview, action="action", category=None, what=None,
                    can_break=None, how_back=None, always_confirm=False,
                    ask=None):
    warning = warning_from_preview(
        preview, action=action, category=category, what=what,
        can_break=can_break, how_back=how_back,
        always_confirm=always_confirm)
    category = warning["category"]
    if is_session_approved(category):
        return True
    if stopped():
        console.say("STOP active hai, UD sir. Pehle `pc resume` chalao.")
        return False
    raw = None
    if ask is not None:
        raw = ask(warning)
    elif _APPROVER is not None:
        try:
            raw = _APPROVER(warning)
        except (EOFError, KeyboardInterrupt):
            raw = "no"
    else:
        raw = _default_ask(warning)
    if stopped():
        return False
    approved, session = _parse_answer(raw)
    if approved and session and not warning["always_confirm"]:
        _SESSION.add(category)
    if not approved:
        console.say("Cancel, UD sir. Kuch nahi badla.")
    return approved
