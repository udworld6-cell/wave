"""One place that decides allow / ask / refuse for every PC action.

Later phases reuse this module. Rules:

- Dangerous actions always ask, every single time: delete, overwrite an
  existing file, move, and every shell command.
- Some actions are refused outright: catastrophic shell commands, and
  deleting a drive root, the home folder or the WAVE folder itself.
- Writes outside the user's own folders are refused unless the path is
  named in the same request.
"""

import os
import re
import tempfile
from pathlib import Path

from . import config

ALLOW = "allow"
ASK = "ask"
REFUSE = "refuse"


class Decision:
    def __init__(self, level, reason="", preview=None):
        self.level = level
        self.reason = reason
        self.preview = preview or []

    @property
    def allowed(self):
        return self.level == ALLOW

    def __repr__(self):
        return "<Decision {0}: {1}>".format(self.level, self.reason)


def _allow():
    return Decision(ALLOW)


def _ask(reason, preview=None):
    return Decision(ASK, reason, preview)


def _refuse(reason):
    return Decision(REFUSE, reason)


# Shell commands that WAVE never runs, even with a yes.
DANGEROUS_COMMANDS = (
    (
        re.compile(r"\brm\s+(-[a-zA-Z]*\s+)*-?[a-zA-Z]*r[a-zA-Z]*f?\s+/(\s|$|\*)"),
        "poora root delete karne wali command",
    ),
    (re.compile(r"\brm\s+-[a-zA-Z]*f[a-zA-Z]*\s+/(\s|$)"), "poora root delete"),
    (re.compile(r"\bmkfs(\.\w+)?\b"), "disk format karne wali command"),
    (re.compile(r"\bformat\s+[a-zA-Z]:"), "disk format karne wali command"),
    (re.compile(r"\bdiskpart\b"), "diskpart"),
    (re.compile(r"\bdel\s+/[a-zA-Z]*s[a-zA-Z]*\s+/[a-zA-Z]*q", re.I),
     "poore folder ko chupchap delete"),
    (re.compile(r"\b(rd|rmdir)\s+/s\s+/q\s+[a-zA-Z]:\\?\s*$", re.I),
     "drive root delete"),
    (re.compile(r"\bdd\s+if=.*\bof=/dev/(sd|nvme|disk)"), "disk me seedha likhna"),
    (re.compile(r":\s*\(\s*\)\s*\{.*\}\s*;?\s*:"), "fork bomb"),
    (re.compile(r"\b(shutdown|reboot|poweroff)\b", re.I), "PC band karne wali command"),
    (re.compile(r"vault\.json|wave_data\.json"), "WAVE ka data file delete"),
)


def _inside(path, root):
    try:
        Path(path).resolve().relative_to(Path(root).resolve())
        return True
    except (ValueError, OSError):
        return False


def roots():
    """Folders where WAVE may write without extra permission."""
    items = [Path.home(), config.BASE_DIR, Path.cwd(), Path(tempfile.gettempdir())]
    cleaned = []
    for item in items:
        try:
            cleaned.append(Path(item).resolve())
        except (OSError, RuntimeError):
            continue
    return cleaned


def mentioned(path, request):
    """True when the request text names this path."""
    request = (request or "").lower().replace("\\", "/")
    text = str(path).lower().replace("\\", "/")
    if not request:
        return False
    if text in request or str(Path(path).name).lower() in request:
        return True
    # Compare without separators too: "C:/Games/snake" vs "Games snake".
    flat_request = re.sub(r"[\s/]+", " ", request)
    flat_text = re.sub(r"[\\/]+", " ", text)
    return flat_text in flat_request


def protected(path):
    """True for paths WAVE must not delete or replace."""
    path = Path(path)
    try:
        resolved = path.resolve()
    except (OSError, RuntimeError):
        resolved = path
    if resolved.parent == resolved:
        return True  # Drive root or "/"
    for guard in (Path.home(), config.BASE_DIR, config.DATA_DIR):
        try:
            if resolved == Path(guard).resolve():
                return True
        except (OSError, RuntimeError):
            continue
    return False


def decide_write(path, request, exists):
    """Write, make folder, copy target."""
    if protected(path):
        return _refuse("{0} WAVE ke liye protected hai.".format(path))
    if not any(_inside(path, root) for root in roots()) and not mentioned(path, request):
        return _refuse(
            "{0} user folder ke bahar hai. Request me yahi path likho.".format(path)
        )
    if exists:
        return _ask(
            "Ye file pehle se hai, overwrite hoga: {0}".format(path),
            ["Overwrite: {0}".format(path)],
        )
    return _allow()


def decide_delete(path, request):
    if protected(path):
        return _refuse("{0} protected hai, delete nahi hoga.".format(path))
    if not any(_inside(path, root) for root in roots()) and not mentioned(path, request):
        return _refuse(
            "{0} user folder ke bahar hai. Request me yahi path likho.".format(path)
        )
    return _ask(
        "Delete: {0}".format(path),
        ["Delete: {0}".format(path), "Pehle trash me jayega, baad me wapas aa sakta hai."],
    )


def decide_move(source, target, request, target_exists):
    for path in (source, target):
        if not any(_inside(path, root) for root in roots()) and not mentioned(path, request):
            return _refuse(
                "{0} user folder ke bahar hai. Request me yahi path likho.".format(path)
            )
    if protected(source) or protected(target):
        return _refuse("Ye path protected hai, move nahi hoga.")
    if target_exists:
        return _ask(
            "Move karna hai, aur wahan pehle se kuch hai.",
            ["Move: {0}".format(source), "Yahan: {0} (pehle se hai)".format(target)],
        )
    return _ask(
        "Move: {0}".format(source),
        ["Move: {0}".format(source), "Yahan: {0}".format(target)],
    )


def decide_shell(command):
    text = (command or "").strip()
    if not text:
        return _refuse("Command khali hai.")
    for pattern, label in DANGEROUS_COMMANDS:
        if pattern.search(text):
            return _refuse("Ye command band hai: {0}.".format(label))
    return _ask(
        "Shell command chala hoga.",
        ["Command: {0}".format(text)],
    )


def decide(action, request="", path=None, target=None, command=None,
           exists=False, target_exists=False):
    """The one public decision function."""
    if action == "shell":
        return decide_shell(command)
    if action == "delete":
        return decide_delete(path, request)
    if action == "move":
        return decide_move(path, target, request, target_exists)
    if action in ("write", "mkdir", "copy"):
        return decide_write(target or path, request, exists or target_exists)
    if action in ("list", "read", "open_folder", "open_url", "screenshot",
                  "web_search", "fetch"):
        return _allow()
    if action == "restore":
        return _ask(
            "Trash se wapas laana hai.",
            ["Restore: {0}".format(target or path)],
        ) if exists else _allow()
    return _refuse("Ye action WAVE nahi jaanta: {0}".format(action))
