"""One line per action, in data/actions.log.

Never writes a password or an API key: callers pass only a path, a command or
a short result.
"""

import time

from . import config


def _clean(text):
    text = str(text or "").replace("\n", " ").replace("\r", " ").strip()
    return text[:300]


def record(action, target, result):
    """Append one action to the log. Never raises."""
    line = "{0} | {1} | {2} | {3}\n".format(
        time.strftime("%Y-%m-%d %H:%M:%S"),
        _clean(action),
        _clean(target),
        _clean(result),
    )
    try:
        config.DATA_DIR.mkdir(parents=True, exist_ok=True)
        with open(config.LOG_FILE, "a", encoding="utf-8") as handle:
            handle.write(line)
    except OSError:
        pass


def tail(count=20):
    """The last `count` log lines."""
    if not config.LOG_FILE.exists():
        return []
    try:
        with open(config.LOG_FILE, "r", encoding="utf-8", errors="replace") as handle:
            lines = [line.rstrip("\n") for line in handle if line.strip()]
    except OSError:
        return []
    return lines[-count:]
