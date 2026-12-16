"""Turn any path the user or the model writes into a real path.

Accepts POSIX and Windows styles, `~`, and the word `Desktop`.
"""

import os
import re
from pathlib import Path


class PathError(Exception):
    """A path WAVE cannot use. Clean message, no traceback."""


DRIVE_RE = re.compile(r"^[A-Za-z]:[\\/]")


def normalise(text):
    raw = (text or "").strip().strip("'\"")
    if not raw:
        raise PathError("Path khali hai, UD sir.")

    low = raw.lower()
    if low == "desktop" or low.startswith(("desktop/", "desktop\\")):
        rest = raw[7:].lstrip("/\\")
        base = Path.home() / "Desktop"
        raw = str(base / rest) if rest else str(base)

    raw = os.path.expandvars(os.path.expanduser(raw))

    if os.name == "nt":
        raw = raw.replace("/", "\\")
    else:
        if DRIVE_RE.match(raw):
            raise PathError(
                "Ye Windows path is PC par nahi khulta: {0}".format(raw)
            )
        raw = raw.replace("\\", "/")

    path = Path(raw)
    if not path.is_absolute():
        path = Path.cwd() / path
    try:
        return path.resolve(strict=False)
    except (OSError, RuntimeError):
        return path
