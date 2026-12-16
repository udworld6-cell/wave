"""Tiny MCP stdio client for WAVE (Phase 13, part B).

No heavy package: one small JSON-RPC 2.0 client over stdin/stdout.
Servers live in `data/mcp.json`:

    {"servers": {"name": {"command": ["python", "server.py"], "enabled": true}}}

Their tools appear to the agent as `mcp_<server>_<tool>` and stay inside
WAVE's safety rules (Plan mode, private files, workspace paths).
A failed server only gives a warning; WAVE keeps running.
"""

import json
import os
import queue
import re
import shlex
import subprocess
import threading
import time
from pathlib import Path

from . import coder, config, console, policy

SERVER_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,31}$")
SAFE_TOOL_RE = re.compile(r"[^A-Za-z0-9_]")
SENSITIVE_WORDS = (
    "vault.json", "wave_data.json", "memory.db", ".env", "id_rsa",
    "id_ed25519", "credentials.json", "secrets.json", ".pem", ".key",
    ".p12", ".pfx", ".keystore", ".jks",
)

_CLIENTS = {}
_ENTRIES = {}
_TOOLS = {}
_SPECS = []
_DISCOVERY_WARNINGS = []
_DISCOVERED = False


class McpError(Exception):
    """Clean MCP problem with one fix line."""

    def __init__(self, message, fix=None):
        super().__init__(message)
        self.fix = fix


def _say(text=""):
    console.say(text)


# ------------------------------------------------------------------ config
def config_path():
    return Path(config.DATA_DIR) / "mcp.json"


def _split_command(text):
    """Split a command line. Windows paths keep their backslashes."""
    if os.name == "nt":
        try:
            parts = shlex.split(text or "", posix=False)
        except ValueError:
            parts = (text or "").split()
        cleaned = []
        for part in parts:
            if len(part) >= 2 and part[0] == part[-1] and part[0] in "\"'":
                part = part[1:-1]
            cleaned.append(part)
        return cleaned
    return shlex.split(text or "")


def load_config():
    path = config_path()
    if not path.is_file():
        return {"servers": {}}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise McpError(
            "mcp.json galat JSON hai: {0}".format(exc),
            fix="File theek karo: {0}".format(path))
    except OSError as exc:
        raise McpError("mcp.json padha nahi gaya: {0}".format(exc))
    if not isinstance(raw, dict):
        raise McpError(
            "mcp.json ka shape galat hai.",
            fix='Aise likho: {"servers": {"name": {"command": ["python", "server.py"]}}}')
    servers = raw.get("servers")
    if not isinstance(servers, dict):
        servers = {}
    clean = {}
    for name, entry in servers.items():
        name = str(name)
        if not SERVER_NAME_RE.match(name) or not isinstance(entry, dict):
            continue
        command = entry.get("command")
        if isinstance(command, str):
            try:
                command = _split_command(command)
            except ValueError:
                command = [command]
        if not isinstance(command, list) or not command:
            continue
        item = {
            "command": [str(part) for part in command],
            "enabled": bool(entry.get("enabled", True)),
        }
        env = entry.get("env")
        if isinstance(env, dict):
            item["env"] = {str(k): str(v) for k, v in env.items()}
        clean[name] = item
    return {"servers": clean}


def save_config(data):
    path = config_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"servers": {}}
        for name, entry in (data.get("servers") or {}).items():
            item = {
                "command": list(entry.get("command") or []),
                "enabled": bool(entry.get("enabled", True)),
            }
            if entry.get("env"):
                item["env"] = dict(entry["env"])
            payload["servers"][name] = item
        temp = path.with_suffix(".tmp")
        temp.write_text(
            json.dumps(payload, ensure_ascii=False, indent=1),
            encoding="utf-8")
        os.replace(temp, path)
    except OSError as exc:
        raise McpError("mcp.json save nahi hua: {0}".format(exc))


# ------------------------------------------------------------------ client
def format_result(result):
    if not isinstance(result, dict):
        return str(result)[:4000]
    parts = []
    for item in result.get("content") or []:
        if not isinstance(item, dict):
            continue
        if item.get("type") == "text":
            parts.append(str(item.get("text") or ""))
        elif item.get("type") == "resource":
            resource = item.get("resource") or {}
            parts.append(str(resource.get("text") or resource.get("uri") or ""))
        else:
            parts.append(json.dumps(item, ensure_ascii=False)[:500])
    text = "\n".join(part for part in parts if part).strip()
    if not text:
        text = json.dumps(result, ensure_ascii=False)
    if len(text) > 6000:
        text = text[:6000] + " ..."
    if result.get("isError"):
        text = "Error: " + text
    return text


class McpClient:
    """One server process. JSON-RPC over newline-delimited stdio."""

    def __init__(self, command, env=None, timeout=None, cwd=None):
        self.command = [str(part) for part in (command or [])]
        self.env = dict(env or {})
        self.timeout = float(timeout or getattr(config, "MCP_TIMEOUT", 10))
        self.cwd = str(cwd or coder.workspace())
        self.proc = None
        self._queue = queue.Queue()
        self._id = 0
        self._stderr = []

    def start(self):
        if not self.command:
            raise McpError("MCP server ki command khali hai.")
        env = os.environ.copy()
        env.update(self.env)
        env.setdefault("PYTHONUNBUFFERED", "1")
        try:
            self.proc = subprocess.Popen(
                self.command, cwd=self.cwd, env=env,
                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, text=True, encoding="utf-8",
                errors="replace", bufsize=1)
        except OSError as exc:
            raise McpError(
                "MCP server start nahi hua: {0}".format(exc),
                fix="mcp test <name> se check karo")
        threading.Thread(target=self._read_stdout, daemon=True).start()
        threading.Thread(target=self._read_stderr, daemon=True).start()
        try:
            self._request("initialize", {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "WAVE", "version": config.APP_VERSION},
            })
            self._notify("notifications/initialized", {})
        except McpError:
            self.close()
            raise
        return self

    def _read_stdout(self):
        stream = self.proc.stdout if self.proc is not None else None
        if stream is None:
            return
        try:
            for line in stream:
                line = line.strip()
                if not line:
                    continue
                try:
                    message = json.loads(line)
                except ValueError:
                    continue
                if isinstance(message, dict):
                    self._queue.put(message)
        except Exception:
            pass

    def _read_stderr(self):
        stream = self.proc.stderr if self.proc is not None else None
        if stream is None:
            return
        try:
            for line in stream:
                self._stderr.append(line.rstrip()[:200])
                if len(self._stderr) > 20:
                    self._stderr.pop(0)
        except Exception:
            pass

    def _write(self, payload):
        if self.proc is None or self.proc.poll() is not None:
            detail = " | " + self._stderr[-1] if self._stderr else ""
            raise McpError("MCP server band ho gaya" + detail)
        try:
            self.proc.stdin.write(
                json.dumps(payload, ensure_ascii=False) + "\n")
            self.proc.stdin.flush()
        except OSError as exc:
            raise McpError("MCP server ko likha nahi gaya: {0}".format(exc))

    def _notify(self, method, params=None):
        payload = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            payload["params"] = params
        self._write(payload)

    def _request(self, method, params=None):
        self._id += 1
        request_id = self._id
        payload = {"jsonrpc": "2.0", "id": request_id, "method": method}
        if params is not None:
            payload["params"] = params
        self._write(payload)
        deadline = time.time() + self.timeout
        while True:
            remain = deadline - time.time()
            if remain <= 0:
                raise McpError(
                    "MCP server ne time out kiya ({0}s): {1}".format(
                        int(self.timeout), method))
            try:
                message = self._queue.get(timeout=min(remain, 0.5))
            except queue.Empty:
                if self.proc is not None and self.proc.poll() is not None:
                    raise McpError("MCP server band ho gaya")
                continue
            if not isinstance(message, dict):
                continue
            if message.get("id") != request_id:
                continue
            if "error" in message:
                error = message.get("error")
                text = error.get("message") if isinstance(error, dict) \
                    else str(error)
                raise McpError("MCP error: {0}".format(text))
            result = message.get("result")
            return result if result is not None else {}

    def list_tools(self):
        result = self._request("tools/list", {})
        tools = result.get("tools") if isinstance(result, dict) else []
        return [tool for tool in tools
                if isinstance(tool, dict) and tool.get("name")]

    def call_tool(self, name, arguments=None):
        result = self._request("tools/call", {
            "name": name,
            "arguments": arguments if isinstance(arguments, dict) else {},
        })
        return format_result(result)

    def close(self):
        proc = self.proc
        self.proc = None
        if proc is None:
            return
        try:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=1.5)
                except Exception:
                    proc.kill()
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
        for stream in (proc.stdin, proc.stdout, proc.stderr):
            try:
                if stream is not None:
                    stream.close()
            except Exception:
                pass


# ----------------------------------------------------------------- manager
def _tool_safe(text):
    cleaned = SAFE_TOOL_RE.sub("_", str(text or ""))[:48]
    return cleaned or "tool"


def _is_readonly(tool):
    annotations = tool.get("annotations")
    return isinstance(annotations, dict) and annotations.get(
        "readOnlyHint") is True


def _server_key(name, entry):
    env = tuple(sorted((entry.get("env") or {}).items()))
    return (name, tuple(entry.get("command") or []), env)


def close_all():
    global _DISCOVERED
    for client in list(_CLIENTS.values()):
        try:
            client.close()
        except Exception:
            pass
    _CLIENTS.clear()
    _ENTRIES.clear()
    _TOOLS.clear()
    _SPECS[:] = []
    _DISCOVERY_WARNINGS[:] = []
    _DISCOVERED = False


def refresh():
    close_all()


def _client_for(name, entry, timeout=None):
    key = _server_key(name, entry)
    _ENTRIES[key] = (name, entry)
    if key in _CLIENTS:
        client = _CLIENTS[key]
        if client.proc is not None and client.proc.poll() is None:
            return client
        _CLIENTS.pop(key, None)
    client = McpClient(entry["command"], entry.get("env"),
                       timeout=timeout, cwd=coder.workspace())
    client.start()
    _CLIENTS[key] = client
    return client


def discover(force=False, timeout=None):
    """Start enabled servers, list tools. Return (specs, mapping, warnings)."""
    global _DISCOVERED, _SPECS, _DISCOVERY_WARNINGS
    if _DISCOVERED and not force:
        return list(_SPECS), dict(_TOOLS), list(_DISCOVERY_WARNINGS)
    if force:
        close_all()
    warnings = []
    try:
        data = load_config()
    except McpError as exc:
        warning = (
            "Warning: MCP config padha nahi gaya: {0}. "
            "WAVE aage chal raha hai.".format(exc))
        _say(warning)
        _SPECS = []
        _DISCOVERY_WARNINGS[:] = [warning]
        _DISCOVERED = True
        return [], {}, [warning]
    specs = []
    used = set()
    for name, entry in data.get("servers", {}).items():
        if not entry.get("enabled", True):
            continue
        try:
            client = _client_for(name, entry, timeout=timeout)
            tools = client.list_tools()
        except Exception as exc:
            warning = (
                "Warning: MCP server '{0}' fail hua: {1}. "
                "WAVE aage chal raha hai.".format(name, exc))
            _say(warning)
            warnings.append(warning)
            continue
        for tool in tools:
            original = str(tool.get("name"))
            exposed = "mcp_{0}_{1}".format(_tool_safe(name),
                                            _tool_safe(original))
            if exposed in used:
                continue
            used.add(exposed)
            schema = tool.get("inputSchema")
            if not isinstance(schema, dict):
                schema = {"type": "object", "properties": {}}
            else:
                schema = dict(schema)
                schema.setdefault("type", "object")
            spec = {
                "type": "function",
                "function": {
                    "name": exposed,
                    "description": str(tool.get("description") or
                                       "MCP tool {0} from {1}".format(
                                           original, name))[:300],
                    "parameters": schema,
                },
            }
            specs.append(spec)
            _TOOLS[exposed] = {
                "name": exposed,
                "server": name,
                "tool": original,
                "readonly": _is_readonly(tool),
                "key": _server_key(name, entry),
                "spec": spec,
            }
    _SPECS = specs
    _DISCOVERY_WARNINGS[:] = warnings
    _DISCOVERED = True
    return list(specs), dict(_TOOLS), list(warnings)


def tool_specs():
    """Specs for the agent tool list. Empty list if none or all failed."""
    specs, _mapping, _warnings = discover()
    return specs


def is_mcp_tool(name):
    return str(name or "").startswith("mcp_")


def _iter_strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            for found in _iter_strings(item):
                yield found
    elif isinstance(value, (list, tuple)):
        for item in value:
            for found in _iter_strings(item):
                yield found


def _escapes_workspace(value):
    text = str(value or "").strip()
    if not text:
        return False
    path_like = (
        text.startswith(("~", "/", "\\"))
        or "../" in text.replace("\\", "/")
        or bool(re.match(r"^[A-Za-z]:[\\/]", text)))
    if not path_like:
        return False
    candidate = Path(text).expanduser()
    if not candidate.is_absolute():
        candidate = coder.workspace() / candidate
    try:
        resolved = candidate.resolve()
        resolved.relative_to(coder.workspace().resolve())
        return False
    except (ValueError, OSError):
        return True


def dispatch(name, arguments, request=""):
    """Run one MCP tool through WAVE's safety checks. Never raises."""
    arguments = arguments if isinstance(arguments, dict) else {}
    try:
        _specs, mapping, _warnings = discover()
        item = mapping.get(name)
        if item is None:
            return ("Error: MCP tool nahi mila ya server fail hua: {0}. "
                    "`mcp list` aur `mcp test <name>` dekho.".format(name))
        if coder.is_plan() and not item.get("readonly"):
            return (
                "Plan mode hai, UD sir. MCP tool `{0}` file ya system badal "
                "sakta hai, isliye abhi band hai. Pehle `act` likho."
                .format(name))
        text = json.dumps(arguments, ensure_ascii=False, default=str)
        lowered = text.lower()
        for word in SENSITIVE_WORDS:
            if word in lowered:
                return (
                    "Refused: MCP tool private file ya key ({0}) touch nahi "
                    "kar sakta.".format(word))
        decision = policy.decide_shell(text)
        if decision.level == policy.REFUSE:
            return "Refused: {0}".format(decision.reason)
        for value in _iter_strings(arguments):
            if _escapes_workspace(value):
                return (
                    "Refused: MCP tool workspace ke bahar path use nahi kar "
                    "sakta: {0}".format(value[:120]))
        client = _CLIENTS.get(item.get("key"))
        if client is None:
            entry = _ENTRIES.get(item.get("key"))
            if not entry:
                return "Error: MCP server '{0}' ka config nahi mila.".format(
                    item.get("server"))
            client = _client_for(entry[0], entry[1])
        return client.call_tool(item["tool"], arguments)
    except McpError as exc:
        message = str(exc)
        if exc.fix:
            message += "\nFix: {0}".format(exc.fix)
        return "Error: MCP tool {0} fail hua: {1}".format(name, message)
    except Exception as exc:
        return "Error: MCP tool {0} me problem hui: {1}".format(name, exc)


# ------------------------------------------------------------- CLI helpers
def add_server(name, command_text):
    name = (name or "").strip()
    if not SERVER_NAME_RE.match(name):
        raise McpError(
            "Server ka naam galat hai: {0}".format(name or "(khali)"),
            fix="Chhota naam do: a-z, 0-9, _ ya - (max 32).")
    try:
        command = _split_command(command_text or "")
    except ValueError as exc:
        raise McpError("Command parse nahi hua: {0}".format(exc))
    if not command:
        raise McpError(
            "Server ki command do.",
            fix="mcp add demo python server.py")
    data = load_config()
    data["servers"][name] = {"command": command, "enabled": True}
    save_config(data)
    refresh()
    return name, command


def remove_server(name):
    name = (name or "").strip()
    data = load_config()
    if name not in data["servers"]:
        raise McpError(
            "MCP server nahi mila: {0}".format(name or "(khali)"),
            fix="mcp list")
    del data["servers"][name]
    save_config(data)
    refresh()
    return name


def test_server(name, timeout=None):
    name = (name or "").strip()
    data = load_config()
    entry = data["servers"].get(name)
    if not entry:
        raise McpError(
            "MCP server nahi mila: {0}".format(name or "(khali)"),
            fix="mcp list")
    client = McpClient(entry["command"], entry.get("env"), timeout=timeout,
                       cwd=coder.workspace())
    try:
        client.start()
        return client.list_tools()
    except McpError:
        raise
    except Exception as exc:
        raise McpError("MCP server '{0}' fail hua: {1}".format(name, exc))
    finally:
        client.close()
