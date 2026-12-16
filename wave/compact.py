"""Auto-compact for long chat history (Phase 13, part B).

When the token estimate of the history gets big, older turns are replaced by
a short summary. The recent turns stay as they are. A "Context compacted"
notice is shown, and the summary is saved as a local memory note.
"""

from . import config, console, memory


def estimate_tokens(text):
    return max(1, (len(str(text or "")) + 3) // 4)


def estimate_messages(messages):
    total = 0
    for message in messages or []:
        if not isinstance(message, dict):
            continue
        total += estimate_tokens(message.get("content") or "") + 4
    return total


def _clip(text, size=160):
    text = " ".join(str(text or "").split())
    if len(text) > size:
        text = text[:size] + " ..."
    return text


def summarise(older):
    """Small deterministic summary of older turns."""
    users = []
    said = []
    tools = []
    for message in older or []:
        if not isinstance(message, dict):
            continue
        role = message.get("role")
        content = str(message.get("content") or "").strip()
        if role == "user" and content:
            line = _clip(content)
            if line not in users:
                users.append(line)
        elif role == "assistant" and content:
            line = _clip(content)
            if line not in said:
                said.append(line)
        elif role == "tool":
            name = str(message.get("name") or "tool")
            if name not in tools:
                tools.append(name)
    lines = []
    if users:
        picked = []
        for item in users[:1] + users[-3:]:
            if item not in picked:
                picked.append(item)
        lines.append("User ne pucha: " + " | ".join(picked))
    if said:
        lines.append("WAVE ne kaha: " + " | ".join(said[-3:]))
    if tools:
        lines.append("Tools use hue: " + ", ".join(tools[:8]))
    if not lines:
        lines.append("Pehle ke turns compact ho gaye.")
    return " ".join(lines)[:700]


def compact_history(history, token_limit=None, keep_recent=None):
    """Return dict: history (compacted or same), compacted flag, summary."""
    limit = int(token_limit or getattr(config, "COMPACT_TOKEN_LIMIT", 3000))
    keep = int(keep_recent or getattr(config, "COMPACT_KEEP_MESSAGES", 6))
    messages = list(history or [])
    before = estimate_messages(messages)
    unchanged = {
        "history": messages, "compacted": False, "summary": "",
        "before": before, "after": before,
    }
    if before <= limit or len(messages) <= 2:
        return unchanged
    keep = max(2, keep)
    user_positions = [i for i, m in enumerate(messages)
                      if isinstance(m, dict) and m.get("role") == "user"]
    if len(user_positions) > 1:
        keep_user_turns = max(1, keep // 2)
        cut = user_positions[-keep_user_turns]
    else:
        cut = max(1, len(messages) - keep)
    if cut <= 0 or cut >= len(messages):
        return unchanged
    older = messages[:cut]
    recent = messages[cut:]
    summary = summarise(older)
    summary_message = {
        "role": "system",
        "content": "Compacted summary of earlier conversation:\n" + summary,
    }
    new_messages = [summary_message] + recent
    after = estimate_messages(new_messages)
    return {
        "history": new_messages,
        "compacted": True,
        "summary": summary,
        "before": before,
        "after": after,
    }


def maybe_compact(history):
    """Compact when needed. Print notice, save memory note. Return history."""
    result = compact_history(history)
    if not result["compacted"]:
        return list(history or [])
    notice = (
        "Context compacted: {0} tokens se {1} tokens. "
        "Purane turns ka summary bana diya.".format(
            result["before"], result["after"]))
    console.say(notice)
    try:
        memory.safe_add(
            "Context compacted: " + result["summary"][:600],
            kind="session", source="compact")
    except Exception:
        pass
    return result["history"]
