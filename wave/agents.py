"""Parallel helpers (multi-agent) for WAVE (Phase 21).

A small router:
- Small task -> one helper (same engine).
- Big / multi-part task -> 2 to 4 helpers run in parallel threads, each gets
  one part, and their answers are joined into one reply.

Every helper follows the same Risk Warning / approval rules as typed text.
A risky action without UD sir's `yes` never runs. One helper failing does not
lose the other helpers' answers. Usage is recorded locally by wave.usage.
"""

import datetime
import re
import threading
from concurrent.futures import ThreadPoolExecutor

from . import actionlog, risk

MAX_HELPERS = 4
MIN_HELPERS = 2
_LOCK = threading.RLock()
_RISK_LOCK = threading.Lock()
_LAST_RUN = [None]
_LISTENERS = []
_CONTEXT = threading.local()

TOOL_SPECS = [{
    "type": "function",
    "function": {
        "name": "agents_run",
        "description": (
            "Split a big multi-part task into 2-4 parallel helpers and join "
            "their answers. Use only for a big task with separate parts. "
            "Helpers follow the same Risk Warning and approval rules."),
        "parameters": {
            "type": "object",
            "properties": {
                "task": {"type": "string",
                         "description": "The full big task to split."},
            },
            "required": ["task"],
        },
    },
}]
HANDLERS = {"agents_run": "agents_run"}


# -------------------------------------------------------------- splitting
_MULTI_MARKER = re.compile(
    r"(?i)\b(multi[- ]?agent|parallel|helpers?|alag[- ]alag|kai hisse|"
    r"multiple tasks|bant?o)\b")
_BULLET = re.compile(r"^\s*(?:[-*\u2022]|\d+[.)])\s*")
_SPLITTER = re.compile(
    r"\s*(?:;|\||\n|\b(?:and then|and also|then|plus|aur phir|aur bhi)\b|"
    r"\band\b|\baur\b)\s*", re.IGNORECASE)


def split_task(text, max_helpers=MAX_HELPERS):
    """Split a task into 2-4 clean parts. Return [text] for a small task."""
    raw = str(text or "").strip()
    if not raw:
        return []
    lines = [_BULLET.sub("", line).strip() for line in raw.splitlines()]
    lines = [line for line in lines if line]
    parts = []
    if len(lines) >= 2:
        parts = lines
    else:
        pieces = _SPLITTER.split(raw)
        pieces = [piece.strip(" ,.;:") for piece in pieces if piece.strip()]
        parts = [piece for piece in pieces if len(piece) >= 5]
        # Merge tiny trailing pieces into the previous part.
        merged = []
        for piece in parts:
            if merged and len(piece) < 8:
                merged[-1] = merged[-1] + " " + piece
            else:
                merged.append(piece)
        parts = merged
    if len(parts) < 2 and len(raw) >= 180:
        sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", raw)
                     if s.strip()]
        if len(sentences) >= 2:
            parts = sentences
    parts = [re.sub(r"\s+", " ", part).strip() for part in parts]
    parts = [part for part in parts if part]
    if len(parts) <= 1:
        return parts or [raw]
    return _clamp_parts(parts, max_helpers)


def _clamp_parts(parts, max_helpers=MAX_HELPERS):
    limit = max(MIN_HELPERS, min(int(max_helpers or MAX_HELPERS), MAX_HELPERS))
    if len(parts) > limit:
        head = parts[:limit - 1]
        tail = "; ".join(parts[limit - 1:])
        return head + [tail]
    return parts


def is_big_task(text):
    """Router: True when the task has multiple parts worth parallel helpers."""
    raw = str(text or "").strip()
    if not raw:
        return False
    parts = split_task(raw)
    words = len(raw.split())
    if len(parts) >= 2 and (words >= 8 or len(raw) >= 55 or len(parts) >= 3):
        return True
    if _MULTI_MARKER.search(raw) and words >= 5:
        return True
    return False


def mode_for(text):
    return "multi" if is_big_task(text) else "single"


def decompose(text, max_helpers=MAX_HELPERS):
    parts = _clamp_parts(split_task(text), max_helpers)
    return [{"index": index + 1, "task": part}
            for index, part in enumerate(parts)]


# ----------------------------------------------------------- status/events
def _now():
    return datetime.datetime.now().strftime("%H:%M:%S")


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


def _emit(event, on_event=None):
    payload = dict(event)
    payload.setdefault("time", _now())
    if on_event is not None:
        try:
            on_event(payload)
        except Exception:
            pass
    for callback in list(_LISTENERS):
        try:
            callback(payload)
        except Exception:
            pass


def last_status():
    with _LOCK:
        if _LAST_RUN[0] is None:
            return {}
        result = dict(_LAST_RUN[0])
        result["helpers"] = [dict(item) for item in result.get("helpers", [])]
        return result


def status_summary():
    status = last_status()
    if not status:
        return "AGENTS: abhi koi helper run nahi hua."
    helpers = status.get("helpers") or []
    ok = sum(1 for item in helpers if item.get("status") == "done")
    failed = sum(1 for item in helpers if item.get("status") == "failed")
    return ("AGENTS: last {mode} | helpers {ok}/{total} OK, {failed} fail | "
            "{task}").format(
                mode=status.get("mode", "single"), ok=ok,
                total=len(helpers), failed=failed,
                task=(status.get("task") or "")[:60])


def clear_status():
    with _LOCK:
        _LAST_RUN[0] = None


# ------------------------------------------------------- approval / risk
def request_risky(action, what=None, can_break=None, how_back=None,
                  category="agent_action", always_confirm=False, details=None,
                  ask=None):
    """Ask the same Risk Warning before a helper's risky action. Bool result."""
    action_text = str(action or "action")
    low = action_text.lower()
    forceful = bool(always_confirm) or any(
        word in low for word in ("delete", "shutdown", "format", "reset"))
    what_text = what or "Helper action: {0}".format(action_text)
    break_text = can_break or (
        "Helper kuch file, setting ya system badal sakta hai; galti se "
        "nuksan ho sakta hai.")
    back_text = how_back or (
        "Turant STOP (Ctrl+Alt+W). Backup, checkpoint ya trash se wapas "
        "karne ki koshish karo.")
    detail_lines = [str(item) for item in (details or [])]
    chosen_category = category
    if forceful:
        if "delete" in low:
            chosen_category = "delete"
        elif "shutdown" in low or "reset" in low:
            chosen_category = "shutdown"
        elif "format" in low:
            chosen_category = "format"
    with _RISK_LOCK:
        return bool(risk.request(
            action_text, what_text, break_text, back_text,
            category=chosen_category, always_confirm=forceful,
            details=detail_lines, ask=ask))


def guarded_action(action, run, what=None, can_break=None, how_back=None,
                   category="agent_action", always_confirm=False,
                   details=None, ask=None):
    """Run a risky helper action only after approval. Returns result dict."""
    approved = request_risky(
        action, what=what, can_break=can_break, how_back=how_back,
        category=category, always_confirm=always_confirm, details=details,
        ask=ask)
    if not approved:
        return {
            "approved": False,
            "result": "Refused: approval nahi mila, kuch nahi badla.",
        }
    if run is None:
        return {"approved": True, "result": ""}
    try:
        return {"approved": True, "result": run()}
    except Exception as exc:
        return {"approved": True, "result": "Error: {0}".format(exc)}


run_guarded = guarded_action
risky_action = guarded_action


# ----------------------------------------------------------- run helpers
def _clean_error(exc):
    text = str(exc).strip() or exc.__class__.__name__
    fix = getattr(exc, "fix", None)
    if fix:
        text += " | Fix: {0}".format(fix)
    return text[:400]


def _call_worker(worker, part, index):
    output = worker(part, index)
    if output is None:
        output = ""
    if isinstance(output, dict):
        output = output.get("answer") or output.get("output") or ""
    text = str(output).strip()
    return text or "(khaali jawab aaya)"


def run_agents(task, worker, max_helpers=MAX_HELPERS, on_event=None,
               force=None, title=None):
    """Run a task with one helper (small) or 2-4 parallel helpers (big).

    worker(part, index) -> str. Exceptions are caught per helper; other
    helpers' answers stay in the final joined reply. Returns a result dict.
    """
    raw = str(task or "").strip()
    if not raw:
        return {"mode": "single", "helpers": [], "answer": "Task khali hai.",
                "ok": 0, "failed": 0, "helper_count": 0, "error": "empty"}
    if not callable(worker):
        return {"mode": "single", "helpers": [],
                "answer": "Error: worker callable nahi hai.",
                "ok": 0, "failed": 0, "helper_count": 0,
                "error": "no worker"}
    big = is_big_task(raw) if force is None else bool(force)
    parts = _clamp_parts(split_task(raw), max_helpers) if big else [raw]
    if len(parts) < 2:
        big = False
    mode = "multi" if big else "single"
    result = {
        "task": raw, "mode": mode, "helper_count": len(parts),
        "helpers": [], "ok": 0, "failed": 0, "answer": "",
    }
    with _LOCK:
        _LAST_RUN[0] = {
            "task": raw, "mode": mode, "helper_count": len(parts),
            "ok": 0, "failed": 0, "started": _now(),
            "helpers": [{"index": i + 1, "task": part, "status": "pending",
                         "output": "", "error": ""}
                        for i, part in enumerate(parts)],
        }
    _emit({"type": "start", "mode": mode, "helpers": len(parts),
           "task": raw[:120], "message": "Router: {0} mode, {1} helper(s)"
           .format(mode, len(parts))}, on_event)
    actionlog.record("agents", mode, "helpers={0}".format(len(parts)))

    if not big:
        try:
            output = _call_worker(worker, parts[0], 0)
            item = {"index": 1, "task": parts[0], "status": "done",
                    "output": output, "error": ""}
        except Exception as exc:
            error = _clean_error(exc)
            item = {"index": 1, "task": parts[0], "status": "failed",
                    "output": "", "error": error}
        result["helpers"] = [item]
        result["ok"] = 1 if item["status"] == "done" else 0
        result["failed"] = 1 if item["status"] == "failed" else 0
        if item["status"] == "done":
            result["answer"] = item["output"]
        else:
            result["answer"] = (
                "Helper fail hua, UD sir: {0}".format(item["error"]))
        with _LOCK:
            if _LAST_RUN[0]:
                _LAST_RUN[0].update({
                    "helpers": [dict(item)], "ok": result["ok"],
                    "failed": result["failed"], "finished": _now(),
                })
        _emit({"type": "done", "mode": mode, "ok": result["ok"],
               "failed": result["failed"],
               "message": "Helper {0}".format(item["status"])}, on_event)
        return result

    def work(index, part):
        _emit({"type": "helper_start", "index": index + 1,
               "total": len(parts), "task": part[:100],
               "message": "[helper {0}/{1}] start: {2}".format(
                   index + 1, len(parts), part[:70])}, on_event)
        try:
            output = _call_worker(worker, part, index)
            item = {"index": index + 1, "task": part, "status": "done",
                    "output": output, "error": ""}
        except Exception as exc:
            error = _clean_error(exc)
            item = {"index": index + 1, "task": part, "status": "failed",
                    "output": "", "error": error}
        with _LOCK:
            if _LAST_RUN[0] and index < len(_LAST_RUN[0]["helpers"]):
                _LAST_RUN[0]["helpers"][index] = dict(item)
                _LAST_RUN[0]["ok"] = sum(
                    1 for h in _LAST_RUN[0]["helpers"]
                    if h.get("status") == "done")
                _LAST_RUN[0]["failed"] = sum(
                    1 for h in _LAST_RUN[0]["helpers"]
                    if h.get("status") == "failed")
        if item["status"] == "done":
            _emit({"type": "helper_done", "index": index + 1,
                   "total": len(parts), "task": part[:100],
                   "message": "[helper {0}/{1}] done".format(
                       index + 1, len(parts))}, on_event)
        else:
            _emit({"type": "helper_fail", "index": index + 1,
                   "total": len(parts), "task": part[:100],
                   "error": item["error"],
                   "message": "[helper {0}/{1}] FAIL: {2}".format(
                       index + 1, len(parts), item["error"][:80])}, on_event)
        return item

    ordered = [None] * len(parts)
    with ThreadPoolExecutor(max_workers=len(parts),
                            thread_name_prefix="wave-helper") as pool:
        futures = [pool.submit(work, index, part)
                   for index, part in enumerate(parts)]
        for index, future in enumerate(futures):
            try:
                ordered[index] = future.result()
            except Exception as exc:  # Defensive: should not happen.
                ordered[index] = {
                    "index": index + 1, "task": parts[index],
                    "status": "failed", "output": "",
                    "error": _clean_error(exc)}
    result["helpers"] = ordered
    done_items = [item for item in ordered if item["status"] == "done"]
    failed_items = [item for item in ordered if item["status"] == "failed"]
    result["ok"] = len(done_items)
    result["failed"] = len(failed_items)
    sections = ["Multi-agent jawab ({0}/{1} helpers OK), UD sir:".format(
        len(done_items), len(ordered))]
    for item in ordered:
        sections.append("")
        sections.append("{0}) {1}".format(item["index"], item["task"]))
        if item["status"] == "done":
            sections.append(item["output"])
        else:
            sections.append("[FAIL] {0}".format(item["error"]))
    if failed_items and done_items:
        sections.append("")
        sections.append(
            "Note: {0} helper fail hua, baaki jawab upar hai.".format(
                len(failed_items)))
    result["answer"] = "\n".join(sections).strip()
    with _LOCK:
        if _LAST_RUN[0]:
            _LAST_RUN[0].update({
                "helpers": [dict(item) for item in ordered],
                "ok": result["ok"], "failed": result["failed"],
                "finished": _now(),
            })
    _emit({"type": "done", "mode": mode, "ok": result["ok"],
           "failed": result["failed"],
           "message": "Multi-agent: {0}/{1} OK, {2} fail".format(
               result["ok"], len(ordered), result["failed"])}, on_event)
    return result


# Alias names.
run_parallel = run_agents
run = run_agents


# --------------------------------------------------- context (tool loop/CLI)
def set_context(provider, model, api_key):
    _CONTEXT.provider = provider
    _CONTEXT.model = model
    _CONTEXT.api_key = api_key
    return True


def get_context():
    return {
        "provider": getattr(_CONTEXT, "provider", None),
        "model": getattr(_CONTEXT, "model", None),
        "api_key": getattr(_CONTEXT, "api_key", None),
    }


def clear_context():
    for name in ("provider", "model", "api_key"):
        if hasattr(_CONTEXT, name):
            delattr(_CONTEXT, name)


def run_from_context(task, max_helpers=MAX_HELPERS, on_event=None):
    """Use the current model credentials to run parallel helper Agents."""
    ctx = get_context()
    provider, model, api_key = (ctx["provider"], ctx["model"],
                                ctx["api_key"])
    if not provider or api_key is None or api_key == "":
        return {
            "mode": "single", "helpers": [], "helper_count": 0, "ok": 0,
            "failed": 0,
            "answer": "Error: agent context nahi hai; `agents <task>` se "
                      "chalao ya provider key add karo.",
        }

    def worker(part, index):
        from . import agent
        helper = agent.Agent(provider, model, api_key)
        answer, _history = helper.run(part, allow_agents=False)
        return answer

    return run_agents(task, worker, max_helpers=max_helpers,
                      on_event=on_event)


def dispatch(name, arguments, request=None):
    arguments = arguments if isinstance(arguments, dict) else {}
    if name != "agents_run":
        return "Error: aisa agents tool nahi hai: {0}".format(name)
    task = str(arguments.get("task") or "").strip()
    if not task:
        return "Error: agents_run ko task do."
    result = run_from_context(task)
    return result.get("answer") or "Error: agents jawab khali."
