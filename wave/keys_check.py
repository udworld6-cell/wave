"""Self-check: is any API key lying around in plain text?

Scans the data folder for text that looks like a key. It never prints the
match. It prints only the file, the line and the key style.
"""

import re

from . import config

PATTERNS = (
    (re.compile(r"sk-ant-[A-Za-z0-9_\-]{16,}"), "Anthropic-style key"),
    (re.compile(r"sk-or-v1-[A-Za-z0-9]{16,}"), "OpenRouter-style key"),
    (re.compile(r"sk-[A-Za-z0-9_\-]{20,}"), "OpenAI-style key"),
    (re.compile(r"gsk_[A-Za-z0-9]{20,}"), "Groq-style key"),
    (re.compile(r"AIza[0-9A-Za-z_\-]{30,}"), "Google API key"),
)

# Read every text file, even a stray .bak. Skip clear binary formats.
BINARY_SUFFIXES = (
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".pdf", ".zip",
    ".gz", ".db", ".sqlite", ".woff", ".woff2", ".ttf", ".otf", ".mp4",
    ".mov", ".webm",
)
SKIP_DIRS = ("browser", "cache")  # Profiles are binary; cache is remote text.
MAX_BYTES = 5_000_000


def _iter_files():
    root = config.DATA_DIR
    if not root.exists():
        return
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        if any(part in SKIP_DIRS for part in path.relative_to(root).parts[:-1]):
            continue
        if path.suffix.lower() in BINARY_SUFFIXES:
            continue
        try:
            if path.stat().st_size > MAX_BYTES:
                continue
        except OSError:
            continue
        yield path


def scan():
    """Return a list of findings: (path, line_number, label)."""
    findings = []
    for path in _iter_files():
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as handle:
                for number, line in enumerate(handle, 1):
                    for pattern, label in PATTERNS:
                        if pattern.search(line):
                            findings.append((path, number, label))
        except OSError:
            continue
    return findings
