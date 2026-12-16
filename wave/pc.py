"""PC tools: files, folders, shell, apps and screen.

Every action goes through policy.decide first. Dangerous actions wait for the
user to type `yes`. Every action is written to data/actions.log.
"""

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from . import actionlog, browser, config, console, paths, policy, risk, trash

MAX_READ = 20_000
MAX_OUTPUT = 2_000


# ------------------------------------------------------------- tool specs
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
    _spec("list_folder", "List the items in a folder.",
          {"path": {"type": "string", "description": "Folder path."}}, ["path"]),
    _spec("read_file", "Read a text file and return its text.",
          {"path": {"type": "string", "description": "File path."},
           "max_chars": {"type": "integer", "description": "How much to read."}},
          ["path"]),
    _spec("write_file", "Write a text file. Asks first if the file exists.",
          {"path": {"type": "string", "description": "File path."},
           "content": {"type": "string", "description": "Text to write."}},
          ["path", "content"]),
    _spec("make_folder", "Create a folder, with parents.",
          {"path": {"type": "string", "description": "Folder path."}}, ["path"]),
    _spec("copy_path", "Copy a file or folder.",
          {"source": {"type": "string"}, "destination": {"type": "string"}},
          ["source", "destination"]),
    _spec("move_path", "Move a file or folder. Asks first.",
          {"source": {"type": "string"}, "destination": {"type": "string"}},
          ["source", "destination"]),
    _spec("delete_path", "Move a file or folder to trash. Asks first.",
          {"path": {"type": "string", "description": "What to delete."}}, ["path"]),
    _spec("run_command",
          "Run a shell command in a folder and return its output. Asks first.",
          {"command": {"type": "string", "description": "Command text."},
           "folder": {"type": "string", "description": "Where to run it."}},
          ["command"]),
    _spec("open_folder", "Open a folder in the file manager.",
          {"path": {"type": "string"}}, ["path"]),
    _spec("open_url", "Open a web page in the WAVE browser.",
          {"url": {"type": "string"}}, ["url"]),
    _spec("screenshot", "Save a picture of the screen.",
          {"path": {"type": "string", "description": "Where to save it."}}, []),
]


# --------------------------------------------------------------- helpers
def _say(text=""):
    console.say(text)


def confirm(preview, category="action", what=None, can_break=None,
            how_back=None, always_confirm=False, ask=None):
    """One Risk Warning format for CLI and GUI. Only yes continues."""
    _say("")
    _say("Ruk, UD sir. Ye action dangerous hai:")
    return risk.confirm_preview(
        preview, action=category, category=category, what=what,
        can_break=can_break, how_back=how_back,
        always_confirm=always_confirm, ask=ask)


def _trim(text):
    text = (text or "").replace("\r\n", "\n").strip()
    if len(text) > MAX_OUTPUT:
        text = text[:MAX_OUTPUT] + "\n... (output kata)"
    return text


def _need(level_decision, action, target, preview, request):
    """Apply a decision. Return (ok, result_text)."""
    if level_decision.level == policy.REFUSE:
        _say("Nahi, UD sir. " + level_decision.reason)
        actionlog.record(action, target, "refused: " + level_decision.reason)
        return False, "Refused: {0}".format(level_decision.reason)
    if level_decision.level == policy.ASK:
        category = action if action != "write" else "overwrite"
        if not confirm(
                preview or level_decision.preview, category=category,
                always_confirm=(action == "delete")):
            _say("Cancel, UD sir. Kuch nahi badla.")
            actionlog.record(action, target, "cancelled by user")
            return False, "Cancelled by user."
    return True, ""


def _bad(message, action, target):
    _say(message)
    actionlog.record(action, target, "error: " + message)
    return "Error: {0}".format(message)


# ------------------------------------------------------------ handlers
def list_folder(args, request):
    path = paths.normalise(args.get("path") or ".")
    _say("folder dekh raha hoon: {0}".format(path))
    if not path.is_dir():
        return _bad("{0} folder nahi hai.".format(path), "list", path)
    try:
        items = sorted(path.iterdir(), key=lambda p: p.name.lower())[:200]
    except OSError as exc:
        return _bad("Folder khula nahi: {0}".format(exc), "list", path)
    lines = []
    for item in items:
        try:
            tag = "dir " if item.is_dir() else "file"
            lines.append("  [{0}] {1}".format(tag, item.name))
        except OSError:
            continue
    actionlog.record("list", path, "ok ({0} items)".format(len(lines)))
    return "Folder: {0}\n{1}".format(path, "\n".join(lines) or "  (khali)")


def read_file(args, request):
    path = paths.normalise(args.get("path") or "")
    _say("file padh raha hoon: {0}".format(path))
    if not path.is_file():
        return _bad("{0} file nahi hai.".format(path), "read", path)
    limit = int(args.get("max_chars") or MAX_READ)
    limit = max(200, min(limit, MAX_READ))
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            text = handle.read(limit)
    except OSError as exc:
        return _bad("File khuli nahi: {0}".format(exc), "read", path)
    actionlog.record("read", path, "ok ({0} chars)".format(len(text)))
    return "File: {0}\n{1}".format(path, text)


def write_file(args, request):
    path = paths.normalise(args.get("path") or "")
    content = args.get("content")
    if content is None:
        return _bad("Content khali hai.", "write", path)
    exists = path.exists()
    decision = policy.decide("write", request=request, path=path, exists=exists)
    _say("file likh raha hoon: {0}".format(path))
    preview = decision.preview or (
        ["Overwrite: {0}".format(path)] if exists else []
    )
    ok, message = _need(decision, "write", path, preview, request)
    if not ok:
        return message
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(str(content))
    except OSError as exc:
        return _bad("File likhi nahi gayi: {0}".format(exc), "write", path)
    actionlog.record("write", path, "ok ({0} chars)".format(len(str(content))))
    return "OK: likh diya {0}".format(path)


def make_folder(args, request):
    path = paths.normalise(args.get("path") or "")
    if path.is_dir():
        actionlog.record("mkdir", path, "already exists")
        return "OK: folder pehle se hai: {0}".format(path)
    decision = policy.decide("mkdir", request=request, target=path)
    if decision.level == policy.REFUSE:
        _say("Nahi, UD sir. " + decision.reason)
        actionlog.record("mkdir", path, "refused")
        return "Refused: {0}".format(decision.reason)
    _say("folder bana raha hoon: {0}".format(path))
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return _bad("Folder bana nahi: {0}".format(exc), "mkdir", path)
    actionlog.record("mkdir", path, "ok")
    return "OK: folder ban gaya: {0}".format(path)


def _target_for(destination, source):
    """If destination is a folder, the item goes inside it."""
    if destination.is_dir():
        return destination / source.name
    return destination


def copy_path(args, request):
    source = paths.normalise(args.get("source") or "")
    destination = paths.normalise(args.get("destination") or "")
    if not source.exists():
        return _bad("Source mila nahi: {0}".format(source), "copy", source)
    target = _target_for(destination, source)
    decision = policy.decide("copy", request=request, target=target,
                             target_exists=target.exists())
    _say("copy kar raha hoon: {0} -> {1}".format(source, target))
    ok, message = _need(decision, "copy", target, decision.preview, request)
    if not ok:
        return message
    try:
        if source.is_dir():
            shutil.copytree(str(source), str(target), dirs_exist_ok=True)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(str(source), str(target))
    except (OSError, shutil.Error) as exc:
        return _bad("Copy nahi hua: {0}".format(exc), "copy", target)
    actionlog.record("copy", "{0} -> {1}".format(source, target), "ok")
    return "OK: copy ho gaya: {0}".format(target)


def move_path(args, request):
    source = paths.normalise(args.get("source") or "")
    destination = paths.normalise(args.get("destination") or "")
    if not source.exists():
        return _bad("Source mila nahi: {0}".format(source), "move", source)
    target = _target_for(destination, source)
    decision = policy.decide("move", request=request, path=source, target=target,
                             target_exists=target.exists())
    _say("move kar raha hoon: {0} -> {1}".format(source, target))
    ok, message = _need(decision, "move", source, decision.preview, request)
    if not ok:
        return message
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(source), str(target))
    except (OSError, shutil.Error) as exc:
        return _bad("Move nahi hua: {0}".format(exc), "move", source)
    actionlog.record("move", "{0} -> {1}".format(source, target), "ok")
    return "OK: move ho gaya: {0}".format(target)


def delete_path(args, request):
    path = paths.normalise(args.get("path") or "")
    if not path.exists():
        return _bad("{0} mila nahi.".format(path), "delete", path)
    decision = policy.decide("delete", request=request, path=path)
    _say("delete kar raha hoon: {0}".format(path))
    ok, message = _need(decision, "delete", path, decision.preview, request)
    if not ok:
        return message
    try:
        item_id, _folder = trash.move(path)
    except trash.TrashError as exc:
        return _bad(str(exc), "delete", path)
    actionlog.record("delete", path, "ok, trash id {0}".format(item_id))
    return (
        "OK: {0} trash me hai. Wapas laane ke liye: "
        "python -m wave trash restore {1}".format(path, item_id)
    )


def run_command(args, request):
    command = str(args.get("command") or "").strip()
    folder_text = args.get("folder") or "."
    decision = policy.decide_shell(command)
    if decision.level == policy.REFUSE:
        _say("Nahi, UD sir. " + decision.reason)
        actionlog.record("shell", command, "refused: " + decision.reason)
        return "Refused: {0}".format(decision.reason)

    folder = paths.normalise(folder_text)
    _say("command chala raha hoon: {0}  (folder: {1})".format(command, folder))
    ok, message = _need(decision, "shell", command, decision.preview, request)
    if not ok:
        return message

    try:
        finished = subprocess.run(
            command,
            shell=True,
            cwd=str(folder) if folder.is_dir() else None,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=120,
        )
    except subprocess.TimeoutExpired:
        actionlog.record("shell", command, "timeout")
        return "Error: command 120 second me khatam nahi hua."
    except OSError as exc:
        actionlog.record("shell", command, "error: {0}".format(exc))
        return "Error: command nahi chala: {0}".format(exc)

    output = _trim((finished.stdout or "") + (finished.stderr or ""))
    actionlog.record("shell", command, "exit {0}".format(finished.returncode))
    return "Exit: {0}\n{1}".format(finished.returncode, output or "(output nahi)")


def open_folder(args, request):
    path = paths.normalise(args.get("path") or ".")
    if not path.is_dir():
        return _bad("{0} folder nahi hai.".format(path), "open_folder", path)
    if not browser.has_display():
        return _bad(
            "Display nahi mila, folder window nahi khul sakti.",
            "open_folder",
            path,
        )
    _say("folder khol raha hoon: {0}".format(path))
    try:
        if os.name == "nt" and hasattr(os, "startfile"):
            os.startfile(str(path))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(path)])
        else:
            subprocess.Popen(["xdg-open", str(path)])
    except OSError as exc:
        return _bad("Folder khula nahi: {0}".format(exc), "open_folder", path)
    actionlog.record("open_folder", path, "ok")
    return "OK: folder khula: {0}".format(path)


def open_url(args, request):
    url = str(args.get("url") or "").strip()
    _say("URL khol raha hoon: {0}".format(url))
    try:
        title = browser.session().open(url)
    except browser.BrowserError as exc:
        actionlog.record("open_url", url, "error")
        _say(str(exc))
        if getattr(exc, "fix", None):
            _say("Fix: {0}".format(exc.fix))
        return "Error: {0}".format(exc)
    actionlog.record("open_url", url, "ok")
    return "OK: page khula. Title: {0}".format(title)


def screenshot(args, request):
    if not browser.has_display():
        return _bad(
            "Screen nahi hai, screenshot nahi ban sakta. "
            "Headless Linux par screen nahi hoti.",
            "screenshot",
            "-",
        )
    target_text = args.get("path")
    if target_text:
        target = paths.normalise(str(target_text))
    else:
        config.SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)
        target = config.SCREENSHOT_DIR / time.strftime("screen-%Y%m%d-%H%M%S.png")
    _say("screen ka photo le raha hoon: {0}".format(target))
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        if os.name == "nt":
            script = (
                "Add-Type -AssemblyName System.Windows.Forms,System.Drawing; "
                "$b=[System.Windows.Forms.SystemInformation]::VirtualScreen; "
                "$bmp=New-Object System.Drawing.Bitmap $b.Width,$b.Height; "
                "$g=[System.Drawing.Graphics]::FromImage($bmp); "
                "$g.CopyFromScreen($b.Location,[System.Drawing.Point]::Empty,$b.Size); "
                "$bmp.Save('{0}');"
            ).format(str(target).replace("'", "''"))
            subprocess.run(
                ["powershell", "-NoProfile", "-Command", script],
                capture_output=True, timeout=60,
            )
        elif sys.platform == "darwin":
            subprocess.run(["screencapture", "-x", str(target)],
                           capture_output=True, timeout=60)
        else:
            captured = False
            for command in (
                ["gnome-screenshot", "-f", str(target)],
                ["scrot", str(target)],
                ["import", "-window", "root", str(target)],
            ):
                if shutil.which(command[0]):
                    subprocess.run(command, capture_output=True, timeout=60)
                    captured = True
                    break
            if not captured:
                return _bad(
                    "Screenshot tool nahi mila (scrot ya gnome-screenshot chahiye).",
                    "screenshot",
                    target,
                )
    except (OSError, subprocess.SubprocessError) as exc:
        return _bad("Screenshot nahi bana: {0}".format(exc), "screenshot", target)

    if not target.exists():
        return _bad("Screenshot file nahi bani.", "screenshot", target)
    actionlog.record("screenshot", target, "ok")
    return "OK: screenshot save hua: {0}".format(target)


HANDLERS = {
    "list_folder": list_folder,
    "read_file": read_file,
    "write_file": write_file,
    "make_folder": make_folder,
    "copy_path": copy_path,
    "move_path": move_path,
    "delete_path": delete_path,
    "run_command": run_command,
    "open_folder": open_folder,
    "open_url": open_url,
    "screenshot": screenshot,
}


def dispatch(name, arguments, request):
    """Run one tool call from the model. Always returns a short text."""
    name = (name or "").strip()
    arguments = arguments if isinstance(arguments, dict) else {}
    handler = HANDLERS.get(name)
    if handler is None:
        actionlog.record("unknown", name, "refused")
        return "Error: aisa tool nahi hai: {0}".format(name)
    try:
        return handler(arguments, request)
    except paths.PathError as exc:
        actionlog.record(name, "path", "error: {0}".format(exc))
        _say("Path me problem hai: {0}".format(exc))
        return "Error: {0}".format(exc)
    except trash.TrashError as exc:
        actionlog.record(name, "trash", "error: {0}".format(exc))
        _say(str(exc))
        return "Error: {0}".format(exc)
    except Exception as exc:  # Never a traceback from a tool.
        actionlog.record(name, "tool", "error: {0}".format(exc))
        _say("Tool me problem hui: {0}".format(exc))
        return "Error: {0}".format(exc)
