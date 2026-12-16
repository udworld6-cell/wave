"""@mentions for the coding agent (Phase 13, part B).

A message like "ise fix karo @wave/coder.py" adds that file's text to the
context. `@folder/` adds the folder's file list. Only paths inside the
workspace are allowed, and private files (keys, .env, vault) are skipped.
"""

import re
from pathlib import Path

from . import coder

TOKEN_RE = re.compile(r"(?<![\w@])@([A-Za-z0-9_./\\~:-]+)")
TRAILING = ".,;:!?"
MENTION_BUDGET = 12000


def extract(text):
    """Unique @tokens in order, without the @ and trailing punctuation."""
    found = []
    seen = set()
    for match in TOKEN_RE.finditer(text or ""):
        token = match.group(1).rstrip(TRAILING)
        if not token or token in seen:
            continue
        seen.add(token)
        found.append(token)
    return found


def prepare(text, budget=MENTION_BUDGET):
    """Resolve mentions into context text plus clean user notes."""
    tokens = extract(text)
    if not tokens:
        return {"context": "", "notes": [], "tokens": []}
    ws = coder.workspace()
    blocks = ["Referenced workspace items (@mentions):"]
    notes = []
    used = 0
    for token in tokens:
        raw = token.replace("\\", "/").strip()
        clean = raw.rstrip("/")
        if not clean:
            notes.append("Mention path khali hai: @{0}".format(token))
            blocks.append("Mention skipped: @{0}".format(token))
            continue
        candidate = Path(clean).expanduser()
        if not candidate.is_absolute():
            candidate = ws / candidate
        try:
            resolved = candidate.resolve()
        except OSError:
            resolved = candidate
        try:
            resolved.relative_to(ws.resolve())
        except ValueError:
            note = (
                "Mention workspace ke bahar hai: @{0}. "
                "Sirf workspace ke andar path do.".format(token))
            notes.append(note)
            blocks.append(
                "Mention skipped: @{0} (outside workspace)".format(token))
            continue
        if coder._sensitive(resolved) or coder._in_checkpoints(resolved):
            note = "Ye private file mention nahi kar sakte: @{0}".format(token)
            notes.append(note)
            blocks.append(
                "Mention skipped: @{0} (private file)".format(token))
            continue
        if not resolved.exists():
            note = (
                "Mention path nahi mila: @{0} "
                "(workspace: {1})".format(token, ws))
            notes.append(note)
            blocks.append("Mention not found: @{0}".format(token))
            continue
        try:
            if resolved.is_dir():
                body = coder.list_files({"path": str(resolved)})
                kind = "folder"
            else:
                body = coder.read_file({
                    "path": str(resolved), "limit": 400, "max_chars": 10000,
                })
                kind = "file"
        except Exception as exc:
            note = "Mention padha nahi gaya: @{0}: {1}".format(token, exc)
            notes.append(note)
            blocks.append("Mention error: @{0}".format(token))
            continue
        block = "\n@{0} ({1}):\n{2}".format(token, kind, body)
        if used + len(block) > budget:
            note = "Mention context bada tha, @{0} kata diya.".format(token)
            notes.append(note)
            blocks.append("Mention skipped (budget): @{0}".format(token))
            continue
        blocks.append(block)
        used += len(block)
    context = "\n".join(blocks) if (used or notes) else ""
    return {"context": context, "notes": notes, "tokens": tokens}
