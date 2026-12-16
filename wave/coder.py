"""Cline-style coding agent tools for WAVE (Phase 13, part A).

What lives here:
- Plan / Act mode. Default is PLAN: read code, ask questions, write a plan,
  no file changes. `act` turns ACT on; `plan` goes back.
- File tools: read_file (offset/limit), write_file, edit_file (exact text
  replace, all places), list_files, search_code.
- Every write/edit shows a diff first and waits for approval. Old lines are
  red, new lines are green. Reject means the file is not touched.
- Terminal tool: run_command inside the workspace, live output, timeout
  (default 120 s), approval before running, and a separate confirm for
  destructive commands. Auto-approve is OFF by default and shows a warning
  when turned on.
- Safety in code: no write outside the workspace, no reading or writing
  password/key/vault files.

Part B (checkpoints, rules file, mentions, compact, MCP, model choice) will
build on the state and dispatch functions below.
"""

import contextlib
import difflib
import os
import re
import signal
import subprocess
import sys
import threading
from pathlib import Path

from . import actionlog, checkpoints, config, console, paths, policy

MAX_DIFF_LINES = 400
MAX_READ_LINES = 400
MAX_READ_CHARS = 20000
MAX_SEARCH_HITS = 60
DEFAULT_TIMEOUT = 120
MAX_TIMEOUT = 600
MAX_OUTPUT = 12000
MAX_COMMAND_LINES = 2000
FIX_TRIES = getattr(config, "CODER_FIX_TRIES", 3)

SENSITIVE_NAMES = {
    "vault.json", "wave_data.json", "memory.db", ".env", ".env.local",
    "id_rsa", "id_ed25519", "credentials.json", "secrets.json",
    "known_hosts", ".netrc", ".npmrc", ".pypirc",
}
SENSITIVE_SUFFIXES = {".pem", ".key", ".p12", ".pfx", ".keystore", ".jks"}
SKIP_DIRS = {
    ".git", "__pycache__", ".pytest_cache", "node_modules", ".venv",
    "venv", "dist", "build", ".idea", ".wave-checkpoints", ".wave",
}
PC_PATH_TOOLS = ("make_folder", "copy_path", "move_path", "delete_path")
PLAN_BLOCKED = {
    "write_file", "edit_file", "make_folder", "copy_path", "move_path",
    "delete_path", "run_command", "dev_new_project", "dev_build", "dev_run",
    "dev_preview", "github_fix",
}
DESTRUCTIVE_RE = re.compile(
    r"(?:^|[;&|]\s*|\s)(rm|rmdir|del|erase|format|mkfs|diskpart|truncate|"
    r"shutdown|remove-item|drop\s+table|git\s+reset\s+--hard|"
    r"git\s+clean\s+-[a-z]*f[a-z]*|git\s+push\s+--force)\b",
    re.I,
)

_STATE = {
    "mode": "plan",
    "workspace": Path.cwd(),
    "auto": False,
    "approver": None,
    "stream": None,
}


class CoderError(Exception):
    """Clean message plus one fix line. Never a traceback."""

    def __init__(self, message, fix=None):
        super().__init__(message)
        self.fix = fix


def _say(text=""):
    console.say(text)


# ------------------------------------------------------------------ state
def reset(workspace=None):
    """New session: Plan mode, auto-approve OFF, given workspace (or cwd)."""
    base = workspace or os.getcwd()
    try:
        base = Path(base).expanduser().resolve()
    except OSError:
        base = Path(base)
    _STATE.update({
        "mode": "plan", "workspace": base, "auto": False,
        "approver": None, "stream": None,
    })
    return base


def mode():
    return _STATE["mode"]


def is_plan():
    return _STATE["mode"] == "plan"


def set_mode(value):
    value = (value or "").strip().lower()
    if value not in ("plan", "act"):
        raise CoderError(
            "Sirf plan ya act mode hai.",
            fix="act   |   plan")
    _STATE["mode"] = value
    return value


def workspace():
    return Path(_STATE["workspace"])


def set_workspace(folder):
    try:
        target = paths.normalise(str(folder))
    except paths.PathError as exc:
        raise CoderError(str(exc), fix="work <folder>")
    if not target.is_dir():
        raise CoderError(
            "Workspace folder nahi mila: {0}".format(target),
            fix="Pehle folder banao, phir: work \"{0}\"".format(folder))
    _STATE["workspace"] = target.resolve()
    return _STATE["workspace"]


def auto():
    return bool(_STATE["auto"])


def set_auto(value):
    _STATE["auto"] = bool(value)
    return _STATE["auto"]


def set_approver(func):
    _STATE["approver"] = func


def set_stream(func):
    _STATE["stream"] = func


def mode_message():
    ws = workspace()
    if is_plan():
        return (
            "Current mode: PLAN (read-only). Workspace: {0}. Read the code, "
            "ask short questions, and write a short plan with steps. Do NOT "
            "edit files or run commands. UD sir types act to allow changes."
            .format(ws))
    return (
        "Current mode: ACT. Workspace: {0}. You may read, edit files and run "
        "commands. Every edit and command shows a diff/approval first unless "
        "auto-approve is ON. Stay inside the workspace. Never read or write "
        "passwords, API keys, .env or vault files.".format(ws))


def plan_refusal(tool):
    return (
        "Plan mode hai, UD sir. `{0}` file ya system badal sakta hai, "
        "isliye abhi band hai. Pehle plan likho, phir `act` se Act mode "
        "on karo.".format(tool))


@contextlib.contextmanager
def act_workspace(folder):
    """Temporary ACT mode inside a folder. GitHub fix uses this."""
    old = dict(_STATE)
    try:
        _STATE["mode"] = "act"
        _STATE["workspace"] = Path(folder).resolve()
        _STATE["auto"] = False
        yield
    finally:
        _STATE.update(old)


# ---------------------------------------------------------------- safety
def _resolve(path_text):
    text = str(path_text or ".").strip().strip("'\"")
    if not text:
        text = "."
    candidate = Path(text).expanduser()
    if not candidate.is_absolute():
        candidate = workspace() / candidate
    try:
        resolved = candidate.resolve()
    except OSError:
        resolved = candidate
    try:
        resolved.relative_to(workspace().resolve())
    except ValueError:
        raise CoderError(
            "Workspace ke bahar file nahi: {0}".format(resolved),
            fix="Workspace: {0}. `work <folder>` se apna project folder "
                "set karo.".format(workspace()))
    return resolved


def _in_wave_data(resolved):
    try:
        resolved.relative_to(Path(config.DATA_DIR).resolve())
        return True
    except (ValueError, OSError):
        return False


def _in_checkpoints(resolved):
    try:
        resolved.relative_to(
            (workspace() / checkpoints.SHADOW_DIR_NAME).resolve())
        return True
    except (ValueError, OSError):
        return False


def _sensitive(resolved):
    name = Path(resolved).name.lower()
    if name in SENSITIVE_NAMES:
        return True
    if Path(resolved).suffix.lower() in SENSITIVE_SUFFIXES:
        return True
    if _in_wave_data(resolved) or _in_checkpoints(resolved):
        return True
    return False


def _guard_sensitive(resolved):
    if _sensitive(resolved):
        raise CoderError(
            "Ye private file hai, WAVE nahi padhega aur nahi likhega: {0}"
            .format(resolved),
            fix="Password, API key, .env aur vault files band hain.")


def guard_pc_paths(name, arguments):
    """Guard pc path tools (make/copy/move/delete) with workspace rules."""
    if name not in PC_PATH_TOOLS:
        return
    arguments = arguments if isinstance(arguments, dict) else {}
    checks = []
    if name in ("make_folder", "delete_path"):
        checks.append(arguments.get("path") or ".")
    elif name == "copy_path":
        checks.append(arguments.get("destination") or "")
    elif name == "move_path":
        checks.append(arguments.get("source") or "")
        checks.append(arguments.get("destination") or "")
    for text in checks:
        resolved = _resolve(text)
        _guard_sensitive(resolved)


def _require_act(action):
    if is_plan():
        raise CoderError(
            "Plan mode hai, {0} nahi ho sakta.".format(action),
            fix="Pehle `act` likho (GUI me ACT button).")


def _relative(path):
    try:
        return path.resolve().relative_to(workspace().resolve()).as_posix()
    except (ValueError, OSError):
        return Path(path).name


def _snapshot(label, paths=None):
    """Save a shadow checkpoint before a change. Never blocks the change."""
    try:
        checkpoints.snapshot(workspace(), label, paths)
    except Exception as exc:
        _say("Warning: checkpoint nahi bana ({0}). Kaam jaari rahega.".format(
            exc))


# ------------------------------------------------------------------ diff
def make_diff(old_text, new_text, path="file"):
    old_lines = (old_text or "").splitlines()
    new_lines = (new_text or "").splitlines()
    diff = list(difflib.unified_diff(
        old_lines, new_lines, fromfile="a/" + str(path),
        tofile="b/" + str(path), lineterm="", n=3))
    if not diff:
        return ""
    if len(diff) > MAX_DIFF_LINES:
        diff = diff[:MAX_DIFF_LINES] + ["... (diff kata)"]
    return "\n".join(diff)


def diff_tag(line):
    """GUI tag for one diff line. Old = red, new = green."""
    if line.startswith("+++") or line.startswith("---"):
        return "diff_head"
    if line.startswith("+"):
        return "diff_add"
    if line.startswith("-"):
        return "diff_del"
    if line.startswith("@@"):
        return "diff_hunk"
    return "diff_ctx"


def color_diff(text, enabled=None):
    """ANSI red/green diff for a real terminal. Plain markers otherwise."""
    if enabled is None:
        try:
            enabled = bool(getattr(sys.stdout, "isatty", lambda: False)()) \
                and not os.environ.get("NO_COLOR")
        except Exception:
            enabled = False
    if not enabled:
        return text or ""
    colored = []
    for line in (text or "").splitlines():
        tag = diff_tag(line)
        if tag == "diff_head":
            colored.append("\033[1m" + line + "\033[0m")
        elif tag == "diff_del":
            colored.append("\033[31m" + line + "\033[0m")
        elif tag == "diff_add":
            colored.append("\033[32m" + line + "\033[0m")
        elif tag == "diff_hunk":
            colored.append("\033[36m" + line + "\033[0m")
        else:
            colored.append(line)
    return "\n".join(colored)


def default_approver(proposal):
    """CLI approval: show every diff, then ask Apply this change? (yes/no)."""
    _say("")
    _say(proposal.get("title") or "WAVE change")
    for entry in proposal.get("diffs") or []:
        _say("File: {0}".format(entry.get("path")))
        _say(color_diff(entry.get("diff") or ""))
        _say("")
    for line in proposal.get("preview") or []:
        _say("  " + line)
    prompt = proposal.get("prompt") or "Apply this change? (yes/no)"
    try:
        answer = input(prompt + " ")
    except (EOFError, KeyboardInterrupt):
        _say("")
        return False
    return answer.strip().lower() == "yes"


def request_approval(proposal):
    if auto() and not proposal.get("always_confirm"):
        return True
    approver = _STATE.get("approver") or default_approver
    try:
        return bool(approver(proposal))
    except (EOFError, KeyboardInterrupt):
        return False


# ------------------------------------------------------------- file tools
def read_file(args, _request=""):
    path = _resolve(args.get("path") or "")
    _guard_sensitive(path)
    if not path.exists() or not path.is_file():
        raise CoderError("File nahi mili: {0}".format(path))
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        raise CoderError("File khuli nahi: {0}".format(exc))
    lines = text.splitlines()
    total = len(lines)
    try:
        offset = int(args.get("offset") or 1)
    except (TypeError, ValueError):
        offset = 1
    try:
        limit = int(args.get("limit") or MAX_READ_LINES)
    except (TypeError, ValueError):
        limit = MAX_READ_LINES
    offset = max(1, offset)
    limit = max(1, min(limit, 800))
    selected = lines[offset - 1: offset - 1 + limit]
    last = offset + len(selected) - 1 if selected else 0
    numbered = "\n".join(
        "{0:>5}: {1}".format(offset + index, line)
        for index, line in enumerate(selected))
    max_chars = int(args.get("max_chars") or MAX_READ_CHARS)
    numbered = numbered[:max_chars]
    return "File: {0} (lines {1}-{2} of {3})\n{4}".format(
        path, offset, last, total, numbered or "(khali)")


def list_files(args, _request=""):
    base = _resolve(args.get("path") or ".")
    if not base.exists():
        raise CoderError("Folder nahi mila: {0}".format(base))
    if base.is_file():
        return "File: {0}".format(base)
    try:
        limit = int(args.get("limit") or 200)
    except (TypeError, ValueError):
        limit = 200
    limit = max(1, min(limit, 500))
    entries = []
    for item in sorted(base.rglob("*")):
        if any(part in SKIP_DIRS for part in item.parts):
            continue
        if _sensitive(item):
            continue
        try:
            relative = item.relative_to(base)
        except ValueError:
            relative = item
        tag = "dir " if item.is_dir() else "file"
        entries.append("[{0}] {1}{2}".format(
            tag, relative.as_posix(), "/" if item.is_dir() else ""))
        if len(entries) >= limit:
            break
    return "Folder: {0} ({1} items)\n{2}".format(
        base, len(entries), "\n".join(entries) or "(khali)")


def search_code(args, _request=""):
    query = str(args.get("query") or "").strip()
    if not query:
        raise CoderError("Search text do.", fix="search_code query=\"...\"")
    base = _resolve(args.get("path") or ".")
    try:
        limit = int(args.get("limit") or MAX_SEARCH_HITS)
    except (TypeError, ValueError):
        limit = MAX_SEARCH_HITS
    limit = max(1, min(limit, 100))
    needle = query.lower()
    hits = []
    for item in sorted(base.rglob("*")):
        if not item.is_file():
            continue
        if any(part in SKIP_DIRS for part in item.parts):
            continue
        if _sensitive(item):
            continue
        try:
            if item.stat().st_size > 1_000_000:
                continue
            lines = item.read_text(
                encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for number, line in enumerate(lines, 1):
            if needle in line.lower():
                try:
                    shown = item.relative_to(workspace()).as_posix()
                except ValueError:
                    shown = item.name
                hits.append("{0}:{1}: {2}".format(
                    shown, number, line.strip()[:200]))
                if len(hits) >= limit:
                    break
        if len(hits) >= limit:
            break
    if not hits:
        return "0 match: {0}".format(query)
    return "Matches ({0}):\n{1}".format(len(hits), "\n".join(hits))


def _proposal(path, old_text, new_text, kind, title):
    return {
        "kind": kind,
        "title": title,
        "diffs": [{
            "path": str(path),
            "diff": make_diff(old_text, new_text, path.name),
        }],
        "prompt": "Apply this change? (yes/no)",
    }


def write_file(args, _request=""):
    _require_act("file write")
    if "content" not in args or args.get("content") is None:
        raise CoderError("Content do.", fix="write_file path=... content=...")
    path = _resolve(args.get("path") or "")
    _guard_sensitive(path)
    content = str(args["content"])
    old_text = ""
    exists = path.exists()
    if exists:
        if not path.is_file():
            raise CoderError("Ye folder hai, file nahi: {0}".format(path))
        try:
            old_text = path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            raise CoderError("File khuli nahi: {0}".format(exc))
        if old_text == content:
            return "OK: file pehle se wahi hai: {0}".format(path)
    title = "{0}: {1}".format(
        "Edit file" if exists else "New file", path)
    proposal = _proposal(path, old_text, content, "write", title)
    if not request_approval(proposal):
        return "Cancelled: file nahi badli: {0}".format(path)
    _snapshot("write {0}".format(path.name), [_relative(path)])
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    except OSError as exc:
        raise CoderError("File likhi nahi gayi: {0}".format(exc))
    actionlog.record("coder_write", path, "ok ({0} lines)".format(
        len(content.splitlines())))
    return "OK: likh diya {0} ({1} lines).".format(
        path, len(content.splitlines()))


def _stage_edit(edit, current, originals, order):
    path = _resolve(edit.get("path") or "")
    _guard_sensitive(path)
    if not path.is_file():
        raise CoderError("File nahi mili: {0}".format(path))
    old = edit.get("old")
    new = edit.get("new")
    if old is None or new is None:
        raise CoderError("old aur new text dono do.")
    old = str(old)
    new = str(new)
    if not old:
        raise CoderError("old text khali nahi ho sakta.")
    if old == new:
        raise CoderError("Kuch badla nahi (old aur new same hai).")
    if path not in current:
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            raise CoderError("File khuli nahi: {0}".format(exc))
        current[path] = text
        originals[path] = text
        order.append(path)
    text = current[path]
    count = text.count(old)
    if count == 0:
        raise CoderError(
            "Text file me nahi mila: {0}".format(path),
            fix="read_file se exact text dekho.")
    replace_all = edit.get("replace_all", True)
    if replace_all:
        updated = text.replace(old, new)
    else:
        updated = text.replace(old, new, 1)
        count = 1
    current[path] = updated
    return count


def edit_file(args, _request=""):
    _require_act("file edit")
    current = {}
    originals = {}
    order = []
    count = _stage_edit(args, current, originals, order)
    path = order[0]
    if originals[path] == current[path]:
        raise CoderError("Kuch badla nahi.")
    proposal = _proposal(
        path, originals[path], current[path], "edit",
        "Edit file ({0} jagah): {1}".format(count, path))
    if not request_approval(proposal):
        return "Cancelled: file nahi badli: {0}".format(path)
    _snapshot("edit {0}".format(path.name), [_relative(path)])
    try:
        path.write_text(current[path], encoding="utf-8")
    except OSError as exc:
        raise CoderError("File likhi nahi gayi: {0}".format(exc))
    actionlog.record("coder_edit", path, "ok ({0} places)".format(count))
    return "OK: edit ho gaya {0} ({1} jagah).".format(path, count)


def edit_files(edits, _request=""):
    """Apply one plan with several edits, shown together, one approval."""
    _require_act("file edit")
    if not isinstance(edits, list) or not edits:
        raise CoderError("Edits list khali hai.")
    current = {}
    originals = {}
    order = []
    for edit in edits:
        if not isinstance(edit, dict):
            raise CoderError("Har edit dict hona chahiye.")
        _stage_edit(edit, current, originals, order)
    diffs = []
    for path in order:
        if originals[path] == current[path]:
            continue
        diffs.append({
            "path": str(path),
            "diff": make_diff(originals[path], current[path], path.name),
        })
    if not diffs:
        raise CoderError("Kuch badla nahi.")
    proposal = {
        "kind": "edit",
        "title": "Edit {0} file(s) (ek plan)".format(len(diffs)),
        "diffs": diffs,
        "prompt": "Apply this change? (yes/no)",
    }
    if not request_approval(proposal):
        return "Cancelled: koi file nahi badli."
    _snapshot("edit {0} file(s)".format(len(diffs)),
              [_relative(path) for path in order
               if originals[path] != current[path]])
    changed = []
    for path in order:
        if originals[path] == current[path]:
            continue
        try:
            path.write_text(current[path], encoding="utf-8")
        except OSError as exc:
            raise CoderError("File likhi nahi gayi: {0}".format(exc))
        changed.append(path)
        actionlog.record("coder_edit", path, "ok (plan)")
    return "OK: {0} file(s) edit ho gayi.".format(len(changed))


# ------------------------------------------------------------- terminal
def is_destructive(command):
    return bool(DESTRUCTIVE_RE.search(command or ""))


def _kill_tree(process):
    """Kill the command and its children, so a timeout returns at once."""
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(process.pid)],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                timeout=10)
        else:
            os.killpg(os.getpgid(process.pid), signal.SIGKILL)
    except Exception:
        try:
            process.kill()
        except Exception:
            pass


def _emit_stream(line):
    callback = _STATE.get("stream")
    if callback is not None:
        try:
            callback(line)
            return
        except Exception:
            pass
    _say(line)


def run_command(args, _request=""):
    _require_act("command run")
    command = str(args.get("command") or "").strip()
    if not command:
        raise CoderError("Command khali hai.")
    decision = policy.decide_shell(command)
    if decision.level == policy.REFUSE:
        return "Refused: {0}".format(decision.reason)
    folder = _resolve(args.get("folder") or ".")
    if not folder.is_dir():
        raise CoderError("Folder nahi mila: {0}".format(folder))
    try:
        timeout = int(args.get("timeout") or DEFAULT_TIMEOUT)
    except (TypeError, ValueError):
        timeout = DEFAULT_TIMEOUT
    timeout = max(1, min(timeout, MAX_TIMEOUT))
    destructive = is_destructive(command)

    if not auto():
        proposal = {
            "kind": "command",
            "title": "Run command in {0}".format(folder),
            "preview": [
                "Command: {0}".format(command),
                "Folder: {0}".format(folder),
                "Timeout: {0}s".format(timeout),
            ],
            "prompt": "Run this command? (yes/no)",
            "destructive": destructive,
        }
        if not request_approval(proposal):
            return "Cancelled: command nahi chala."
    if destructive:
        proposal = {
            "kind": "command",
            "title": "DESTRUCTIVE command",
            "preview": [
                "Command: {0}".format(command),
                "Folder: {0}".format(folder),
                "Ye command files delete ya system badal sakti hai.",
            ],
            "prompt": "Destructive command. Type yes to run it anyway:",
            "always_confirm": True,
            "destructive": True,
        }
        if not request_approval(proposal):
            return "Cancelled: destructive command nahi chali."

    _snapshot("command: {0}".format(command[:60]), [])
    actionlog.record("coder_shell", command, "start in {0}".format(folder))
    extra = {}
    if os.name == "nt":
        extra["creationflags"] = getattr(
            subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    else:
        extra["start_new_session"] = True
    try:
        process = subprocess.Popen(
            command, shell=True, cwd=str(folder),
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, text=True, errors="replace",
            bufsize=1, **extra)
    except OSError as exc:
        actionlog.record("coder_shell", command, "error: {0}".format(exc))
        return "Error: command nahi chala: {0}".format(exc)

    lines = []
    timed_out = [False]

    def kill():
        timed_out[0] = True
        _kill_tree(process)

    timer = threading.Timer(timeout, kill)
    timer.daemon = True
    timer.start()
    try:
        if process.stdout is not None:
            for raw in process.stdout:
                line = raw.rstrip("\r\n")
                lines.append(line)
                if len(lines) <= MAX_COMMAND_LINES:
                    _emit_stream(line)
                elif len(lines) == MAX_COMMAND_LINES + 1:
                    _emit_stream("... (output bahut lamba, aage kaat diya)")
        code = process.wait()
    except Exception as exc:
        _kill_tree(process)
        code = -1
        lines.append("Error: {0}".format(exc))
    finally:
        timer.cancel()

    output = "\n".join(lines)
    if len(output) > MAX_OUTPUT:
        output = output[-MAX_OUTPUT:]
    if timed_out[0]:
        actionlog.record("coder_shell", command, "timeout")
        return (
            "Error: command {0} second me khatam nahi hua (timeout).\n{1}"
            .format(timeout, output[-2000:]))
    actionlog.record("coder_shell", command, "exit {0}".format(code))
    return "Exit: {0}\n{1}".format(code, output or "(output nahi)")


# ------------------------------------------------------------- agent tools
def _spec(name, description, properties, required):
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": properties,
                "required": required,
            },
        },
    }


TOOL_SPECS = [
    _spec(
        "read_file",
        "Read a text file inside the workspace. Use offset and limit (lines) "
        "for big files.",
        {
            "path": {"type": "string", "description": "File path in workspace."},
            "offset": {"type": "integer",
                       "description": "First line number (1-based)."},
            "limit": {"type": "integer",
                      "description": "How many lines to read (max 800)."},
        },
        ["path"],
    ),
    _spec(
        "write_file",
        "Create or overwrite a text file in the workspace. Shows a diff and "
        "waits for approval first.",
        {
            "path": {"type": "string"},
            "content": {"type": "string"},
        },
        ["path", "content"],
    ),
    _spec(
        "edit_file",
        "Replace exact text in a file inside the workspace (all places by "
        "default). Shows a diff and waits for approval first.",
        {
            "path": {"type": "string"},
            "old": {"type": "string", "description": "Exact old text."},
            "new": {"type": "string", "description": "New text."},
            "replace_all": {"type": "boolean",
                            "description": "Replace every place (default true)."},
        },
        ["path", "old", "new"],
    ),
    _spec(
        "list_files",
        "List files and folders inside the workspace.",
        {
            "path": {"type": "string", "description": "Folder path."},
            "limit": {"type": "integer"},
        },
        [],
    ),
    _spec(
        "search_code",
        "Search text in workspace files. Skips .git, caches and private files.",
        {
            "query": {"type": "string"},
            "path": {"type": "string", "description": "Folder path."},
            "limit": {"type": "integer"},
        },
        ["query"],
    ),
    _spec(
        "run_command",
        "Run a shell command inside the workspace with live output and a "
        "timeout. Asks first; destructive commands need a second confirm.",
        {
            "command": {"type": "string"},
            "folder": {"type": "string",
                       "description": "Folder inside the workspace."},
            "timeout": {"type": "integer",
                        "description": "Seconds (default 120, max 600)."},
        },
        ["command"],
    ),
]


HANDLERS = {
    "read_file": read_file,
    "write_file": write_file,
    "edit_file": edit_file,
    "list_files": list_files,
    "search_code": search_code,
    "run_command": run_command,
}


def dispatch(name, arguments, _request=""):
    """Run one coder tool. Always returns text, never raises."""
    handler = HANDLERS.get((name or "").strip())
    if handler is None:
        return "Error: aisa coder tool nahi hai: {0}".format(name)
    arguments = arguments if isinstance(arguments, dict) else {}
    try:
        return handler(arguments, _request)
    except CoderError as exc:
        message = str(exc)
        if exc.fix:
            message += "\nFix: {0}".format(exc.fix)
        return "Error: {0}".format(message)
    except Exception as exc:
        return "Error: coder tool me problem hui: {0}".format(exc)
