"""Safe terminal output. Old Windows consoles must not crash on emoji."""

import sys

WAVE_MARK = "\U0001F30A"
PLAIN_MARK = "~"


def prepare_output():
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(errors="replace")
        except (ValueError, OSError):
            pass


def encodable(text):
    encoding = getattr(sys.stdout, "encoding", None) or "utf-8"
    try:
        text.encode(encoding)
    except (UnicodeEncodeError, LookupError):
        return False
    return True


def mark():
    return WAVE_MARK if encodable(WAVE_MARK) else PLAIN_MARK


def say(text=""):
    """Print one line, with a plain fallback for old consoles."""
    if not encodable(text):
        text = text.replace(WAVE_MARK, PLAIN_MARK)
        text = text.encode("ascii", "replace").decode("ascii")
    try:
        print(text)
    except UnicodeEncodeError:
        print(text.encode("ascii", "replace").decode("ascii"))
