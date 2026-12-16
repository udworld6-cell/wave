"""Dev mode: WAVE makes websites, games and apps.

Rule one: a project is created in the folder the user names in that request.
Never inside WAVE's own folder. If no folder is given, WAVE asks once.

Safety:
- an existing folder with files needs a typed `yes` before anything is written
- no download and no install without a typed `yes`
- preview serves only files from the project folder
- every dev action goes to data/actions.log
"""

import json
import os
import shutil
import subprocess
import sys
import threading
import time
import webbrowser
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .. import actionlog, config, console, memory, paths, pc

TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"
PROJECTS_DIR = Path.home() / "wave-projects"
MARKER = "wave-project.json"

KIND_OPTIONS = {
    "website": ("",),
    "game": ("browser", "python"),
    "app": ("windows", "android"),
}
DEFAULT_OPTION = {"website": "", "game": "browser", "app": "windows"}
TEMPLATE_NAMES = {
    ("website", ""): "website",
    ("game", "browser"): "game_browser",
    ("game", "python"): "game_python",
    ("app", "windows"): "app_windows",
    ("app", "android"): "app_android",
}
DEFAULT_NAMES = {"website": "my-site", "game": "my-game", "app": "my-app"}
TAGLINES = {
    "website": "WAVE se bana simple website",
    "game": "WAVE se bana chhota game",
    "app": "WAVE se banaya chhota app",
}

_SERVERS = []


class DevError(Exception):
    """Clean message plus one fix line. Never a traceback."""

    def __init__(self, message, fix=None):
        super().__init__(message)
        self.fix = fix


def _say(text=""):
    console.say(text)


# ------------------------------------------------------------ folder rules
def _inside(path, root):
    try:
        Path(path).resolve().relative_to(Path(root).resolve())
        return True
    except (ValueError, OSError):
        return False


def _guard_new(target):
    """WAVE never builds inside its own folder."""
    target = Path(target)
    if _inside(target, config.BASE_DIR):
        raise DevError(
            "WAVE apne folder me project nahi banata: {0}".format(target),
            fix="Desktop ya D: jaisa folder do, jaise: wave new website \"Desktop/my-site\"",
        )
    try:
        resolved = target.resolve()
    except (OSError, RuntimeError):
        resolved = target
    if resolved.parent == resolved:
        raise DevError(
            "Ye drive root hai, yahan project nahi banta: {0}".format(target),
            fix="Folder ka poora naam do, jaise: wave new game \"D:/Games/snake\"",
        )
    if resolved == Path.home().resolve():
        raise DevError(
            "Home folder seedha project nahi ban sakta: {0}".format(target),
            fix="Ek naam wala folder do, jaise: wave new website \"Desktop/my-site\"",
        )


def _folder(text):
    """Turn the text into a real folder. Clean error, no traceback."""
    try:
        return paths.normalise(text)
    except paths.PathError as exc:
        raise DevError(str(exc), fix="Poora folder path do, jaise: Desktop/my-site")


def _has_files(folder):
    try:
        return folder.is_dir() and any(folder.iterdir())
    except OSError:
        return False


def ask_folder(name_hint):
    """Ask once for the folder. Never fall back to WAVE's own folder."""
    default = PROJECTS_DIR / name_hint
    _say("Project folder kahan banao, UD sir?")
    try:
        answer = input("Folder (Enter = {0}): ".format(default))
    except (EOFError, KeyboardInterrupt):
        _say("")
        raise DevError(
            "Folder nahi mila, project nahi bana.",
            fix="wave new website \"Desktop/my-site\"",
        )
    text = answer.strip().strip("'\"")
    return text or str(default)


def _normalise(kind, option):
    kind = (kind or "").strip().lower()
    if kind not in KIND_OPTIONS:
        raise DevError(
            "Project type nahi pata: {0}".format(kind or "(khali)"),
            fix="website, game ya app likho: wave new website <folder>",
        )
    option = (option or "").strip().lower().lstrip("-")
    if option not in KIND_OPTIONS[kind]:
        raise DevError(
            "{0} ke liye option galat hai: {1}".format(kind, option or "(khali)"),
            fix="game: --browser ya --python | app: --windows ya --android",
        )
    return kind, option


# -------------------------------------------------------------- templates
def _render(text, values):
    for key, value in values.items():
        text = text.replace("{{" + key + "}}", str(value))
    return text


def _copy_template(template_name, target, values):
    source = TEMPLATES_DIR / template_name
    if not source.is_dir():
        raise DevError(
            "Template nahi mila: {0}".format(template_name),
            fix="python -m wave (check karo wave/dev/templates maujood hai)",
        )
    for item in sorted(source.rglob("*")):
        if not item.is_file():
            continue
        relative = item.relative_to(source)
        destination = target / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        text = item.read_text(encoding="utf-8", errors="replace")
        destination.write_text(_render(text, values), encoding="utf-8")


def _write_marker(target, kind, option, name):
    data = {"wave_project": kind, "option": option, "name": name}
    try:
        (target / MARKER).write_text(
            json.dumps(data, indent=2) + "\n", encoding="utf-8"
        )
    except OSError as exc:
        raise DevError("Project file nahi likhi: {0}".format(exc))


def new(kind, folder=None, option=None, request=""):
    """Make a project. Return its path, or None when the user cancels."""
    kind, option = _normalise(kind, option)
    folder_text = folder or ask_folder(DEFAULT_NAMES[kind])
    target = _folder(folder_text)
    _guard_new(target)

    values = {
        "name": target.name or DEFAULT_NAMES[kind],
        "folder": str(target),
        "tagline": TAGLINES[kind],
        "date": time.strftime("%Y-%m-%d"),
    }
    template = TEMPLATE_NAMES[(kind, option)]

    _say("Project yahan banega: {0}".format(target))
    _say("Type: {0}{1}".format(
        kind, "" if not option else " ({0})".format(option)))

    if target.exists():
        if not target.is_dir():
            raise DevError(
                "Ye folder nahi, ek file hai: {0}".format(target),
                fix="Naya folder naam do.",
            )
        if _has_files(target):
            if not pc.confirm([
                "Folder pehle se hai aur khali nahi:",
                "  {0}".format(target),
                "Nayi project files isme likhi jayengi.",
            ]):
                _say("Cancel, UD sir. Kuch nahi likha.")
                actionlog.record("dev_new", target, "cancelled: folder not empty")
                return None
    try:
        target.mkdir(parents=True, exist_ok=True)
        _copy_template(template, target, values)
        _write_marker(target, kind, option, values["name"])
    except OSError as exc:
        actionlog.record("dev_new", target, "error: {0}".format(exc))
        raise DevError(
            "Project nahi bana: {0}".format(exc),
            fix="Folder ka permission ya naam check karo.",
        )

    actionlog.record("dev_new", target, "{0}/{1}".format(kind, option or "default"))
    memory.safe_add(
        "Made {0}{1} project at {2} ({3} template).".format(
            kind, " ({0})".format(option) if option else "", target, template),
        kind="project", source="dev_new")
    _say("Ban gaya, UD sir: {0}".format(target))
    _say("Chalane ke liye: python -m wave run \"{0}\"".format(target))
    _say("README me sab likha hai.")
    return target


# --------------------------------------------------------------- detection
def detect(folder):
    """Return (kind, option) for a project folder."""
    folder = Path(folder)
    marker = folder / MARKER
    if marker.is_file():
        try:
            data = json.loads(marker.read_text(encoding="utf-8", errors="replace"))
        except ValueError:
            data = {}
        kind = str(data.get("wave_project") or "").lower()
        option = str(data.get("option") or "").lower()
        if kind in KIND_OPTIONS and option in KIND_OPTIONS[kind]:
            return kind, option

    index = folder / "index.html"
    if index.is_file():
        text = index.read_text(encoding="utf-8", errors="replace")[:4000].lower()
        if "<canvas" in text:
            return "game", "browser"
        return "website", ""

    if (folder / "app" / "src" / "main" / "AndroidManifest.xml").is_file():
        return "app", "android"
    if (folder / "app.py").is_file():
        return "app", "windows"
    if (folder / "main.py").is_file():
        return "game", "python"

    raise DevError(
        "Ye folder kisi project jaisa nahi lagta: {0}".format(folder),
        fix="`wave new website <folder>` se naya project banao.",
    )


# ---------------------------------------------------------------- preview
class _PreviewHandler(SimpleHTTPRequestHandler):
    """Serve the project folder only. Nothing above it."""

    def translate_path(self, path):
        target = Path(super().translate_path(path))
        root = Path(self.server.project_root)
        try:
            target.resolve().relative_to(root)
        except (ValueError, OSError):
            return str(root / "__wave_blocked__")
        return str(target)

    def log_message(self, _format, *_args):
        pass


def start_preview(folder):
    """Start a small server on a free port. Return (server, url)."""
    root = _folder(str(folder))
    if not root.is_dir():
        raise DevError(
            "Folder nahi mila: {0}".format(root),
            fix="Pehle project banao: wave new website <folder>",
        )
    if not (root / "index.html").is_file():
        raise DevError(
            "Is folder me index.html nahi hai: {0}".format(root),
            fix="`wave new website <folder>` se project banao.",
        )
    try:
        server = ThreadingHTTPServer(
            ("127.0.0.1", 0), partial(_PreviewHandler, directory=str(root))
        )
    except OSError as exc:
        raise DevError(
            "Preview server nahi chala: {0}".format(exc),
            fix="Thodi der baad try karo, ya port band karo.",
        )
    server.project_root = str(root)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = "http://127.0.0.1:{0}/".format(server.server_address[1])
    _SERVERS.append(server)
    actionlog.record("dev_preview", root, url)
    return server, url


def stop_preview(server):
    try:
        server.shutdown()
        server.server_close()
    except OSError:
        pass
    if server in _SERVERS:
        _SERVERS.remove(server)


def stop_all():
    for server in list(_SERVERS):
        stop_preview(server)


def preview(folder):
    """Serve the folder until Ctrl+C. Return an exit code."""
    server, url = start_preview(folder)
    _say("Preview chal raha hai: {0}".format(url))
    _say("Band karne ke liye: Ctrl+C")
    try:
        while True:
            time.sleep(0.3)
    except KeyboardInterrupt:
        _say("")
    finally:
        stop_preview(server)
    _say("Preview band ho gaya, UD sir.")
    return 0


# -------------------------------------------------------------------- run
def _which_python():
    return sys.executable or "python"


def _python_entry(target):
    for name in ("main.py", "app.py"):
        candidate = target / name
        if candidate.is_file():
            return candidate
    raise DevError(
        "Python file nahi mili is folder me: {0}".format(target),
        fix="main.py ya app.py rakho, ya naya project banao.",
    )


def _run_python(target, entry):
    _say("Python chala raha hoon: {0}".format(entry.name))
    try:
        code = subprocess.call([_which_python(), str(entry)], cwd=str(target))
    except OSError as exc:
        raise DevError(
            "Python nahi chala: {0}".format(exc),
            fix="Python install karo: https://www.python.org/downloads/",
        )
    actionlog.record("dev_run", target, "exit {0}".format(code))
    if code != 0:
        _say("Program exit {0} par band hua.".format(code))
    return code


def run(folder=None):
    """Detect the project type and run it."""
    folder_text = folder or ask_folder("my-site")
    target = _folder(folder_text)
    kind, option = detect(target)

    if kind == "app" and option == "android":
        _say("Android app ko yahan seedha nahi chala sakta, UD sir.")
        _say("APK banao (wave build), phir phone ya emulator par kholo.")
        _say("Requirement: Android SDK + JDK, aur ek phone ya emulator.")
        actionlog.record("dev_run", target, "android: needs device")
        return 1

    if kind == "website" or (kind == "game" and option == "browser"):
        _say("Website/game browser me khol raha hoon.")
        server, url = start_preview(target)
        try:
            webbrowser.open(url)
        except Exception:  # no browser on this PC: the URL is enough
            pass
        _say("Preview chal raha hai: {0}".format(url))
        _say("Band karne ke liye: Ctrl+C")
        try:
            while True:
                time.sleep(0.3)
        except KeyboardInterrupt:
            _say("")
        finally:
            stop_preview(server)
        _say("Preview band ho gaya, UD sir.")
        return 0

    entry = _python_entry(target)
    return _run_python(target, entry)


# ------------------------------------------------------------------ build
def _build_web(target):
    dist = target / "dist"
    if dist.resolve() == target.resolve():
        raise DevError("Build folder project folder ke barabar hai. Build band.")
    if dist.exists():
        shutil.rmtree(dist)
    try:
        shutil.copytree(
            target, dist,
            ignore=shutil.ignore_patterns(
                "dist", ".git", "__pycache__", "node_modules", "*.pyc"
            ),
        )
    except OSError as exc:
        actionlog.record("dev_build", target, "error: {0}".format(exc))
        raise DevError(
            "Build fail hua: {0}".format(exc),
            fix="Folder permission check karo.",
        )
    count = sum(1 for item in dist.rglob("*") if item.is_file())
    _say("Build OK, UD sir. {0} files.".format(count))
    _say("Result: {0}".format(dist))
    actionlog.record("dev_build", target, "dist")
    return str(dist)


def _build_windows(target):
    entry = target / "app.py"
    if not entry.is_file():
        raise DevError(
            "Windows app ke liye app.py chahiye: {0}".format(target),
            fix="`wave new app <folder> --windows` se project banao.",
        )
    pyinstaller = shutil.which("pyinstaller")
    if pyinstaller is None:
        _say("PyInstaller nahi hai. Install command:")
        _say("  python -m pip install pyinstaller")
        _say("PyInstaller ek download hai (internet chahiye).")
        if not pc.confirm([
            "PyInstaller install hoga.",
            "Command: python -m pip install pyinstaller",
            "Ye internet se download karega.",
        ]):
            _say("Cancel, UD sir. Kuch install nahi hua.")
            actionlog.record("dev_build", target, "cancelled: no pyinstaller")
            return ""
        _say("PyInstaller install kar raha hoon...")
        install = subprocess.run(
            [_which_python(), "-m", "pip", "install", "pyinstaller"],
            capture_output=True, text=True, errors="replace", timeout=240,
        )
        if install.returncode != 0:
            tail = (install.stderr or install.stdout or "")[-600:]
            actionlog.record("dev_build", target, "pip install failed")
            raise DevError(
                "PyInstaller install fail hua: {0}".format(tail.strip()[-300:]),
                fix="python -m pip install pyinstaller",
            )
        pyinstaller = shutil.which("pyinstaller") or str(
            Path(_which_python()).parent / "pyinstaller"
        )
        if not Path(pyinstaller).is_file():
            pyinstaller = "pyinstaller"

    name = target.name or "app"
    _say("Exe bana raha hoon: {0}".format(name))
    try:
        finished = subprocess.run(
            [pyinstaller, "--noconfirm", "--onefile", "--windowed",
             "--name", name, str(entry)],
            cwd=str(target), capture_output=True, text=True, errors="replace",
            timeout=240,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        actionlog.record("dev_build", target, "error: {0}".format(exc))
        raise DevError(
            "Build nahi chala: {0}".format(exc),
            fix="python -m pip install pyinstaller",
        )
    if finished.returncode != 0:
        tail = (finished.stderr or finished.stdout or "").strip().splitlines()[-6:]
        actionlog.record("dev_build", target, "pyinstaller failed")
        _say("Build fail hua, UD sir.")
        for line in tail:
            _say("  " + line[:160])
        raise DevError(
            "PyInstaller fail hua.",
            fix="python -m pip install --upgrade pyinstaller",
        )
    candidates = sorted((target / "dist").glob(name + "*"))
    result = next((item for item in candidates if item.is_file()), None)
    if result is None:
        raise DevError(
            "Build chala par exe nahi mila.",
            fix="dist folder kholo aur output dekho.",
        )
    _say("Build OK, UD sir: {0}".format(result))
    actionlog.record("dev_build", target, str(result))
    return str(result)


def _build_android(target):
    _say("Android build ke liye Android SDK aur JDK chahiye, UD sir.")
    _say("Ye bade downloads hain (kai GB). WAVE chupchap kuch download nahi karta.")
    sdk = os.environ.get("ANDROID_SDK_ROOT") or os.environ.get("ANDROID_HOME")
    java = shutil.which("java")
    wrapper = target / "gradlew"
    missing = []
    if not sdk:
        missing.append("Android SDK (ANDROID_HOME)")
    if not java:
        missing.append("JDK (java)")
    if not wrapper.is_file():
        missing.append("gradlew")

    if missing:
        _say("Abhi ye nahi mile: {0}".format(", ".join(missing)))
        _say("Project folder Gradle structure ke saath ready hai.")
        _say("Baad me build karne ke liye Android Studio install karo:")
        _say("  https://developer.android.com/studio")
        _say("Phir: wave build \"{0}\"".format(target))
        actionlog.record("dev_build", target, "android: needs " + ", ".join(missing))
        return ""

    if not pc.confirm([
        "Gradle build chalega.",
        "Pehli baar Gradle aur dependencies download hongi (internet, kai MB).",
        "Folder: {0}".format(target),
    ]):
        _say("Cancel, UD sir. Kuch download nahi hua.")
        actionlog.record("dev_build", target, "cancelled: android build")
        return ""

    _say("Gradle build chal raha hoon...")
    try:
        finished = subprocess.run(
            [str(wrapper), "assembleDebug"], cwd=str(target),
            capture_output=True, text=True, errors="replace", timeout=240,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        actionlog.record("dev_build", target, "error: {0}".format(exc))
        raise DevError(
            "Android build nahi chala: {0}".format(exc),
            fix="Android Studio kholo aur project import karo.",
        )
    if finished.returncode != 0:
        tail = (finished.stderr or finished.stdout or "").strip().splitlines()[-6:]
        actionlog.record("dev_build", target, "gradle failed")
        _say("Build fail hua, UD sir.")
        for line in tail:
            _say("  " + line[:160])
        return ""

    apk = sorted((target / "app" / "build" / "outputs").rglob("*.apk"))
    if not apk:
        raise DevError(
            "Build chala par APK nahi mila.",
            fix="android/app/build/outputs dekho.",
        )
    _say("Build OK, UD sir: {0}".format(apk[0]))
    actionlog.record("dev_build", target, str(apk[0]))
    return str(apk[0])


def build(folder=None):
    """Build one project. Return the result path, or '' for a clean stop."""
    folder_text = folder or ask_folder("my-site")
    target = _folder(folder_text)
    if not target.is_dir():
        raise DevError(
            "Folder nahi mila: {0}".format(target),
            fix="wave new website \"Desktop/my-site\"",
        )
    kind, option = detect(target)

    result = ""
    if kind == "website" or (kind == "game" and option == "browser"):
        result = _build_web(target)
    elif kind == "app" and option == "windows":
        result = _build_windows(target)
    elif kind == "app" and option == "android":
        result = _build_android(target)
    else:
        _say("Is project ko build ki zarurat nahi, UD sir.")
        _say("Chalane ke liye: python -m wave run \"{0}\"".format(target))
        actionlog.record("dev_build", target, "not needed")
        return ""
    if result:
        memory.safe_add(
            "Built {0} project at {1} -> {2}.".format(kind, target, result),
            kind="project", source="dev_build")
    return result


# ------------------------------------------------------------ agent tools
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
        "dev_new_project",
        "Make a new website, game or app in a folder UD sir names.",
        {
            "kind": {"type": "string", "enum": ["website", "game", "app"]},
            "folder": {"type": "string",
                       "description": "Full project folder. Use the folder from the request."},
            "option": {"type": "string",
                       "description": "game: browser or python. app: windows or android."},
        },
        ["kind", "folder"],
    ),
    _spec(
        "dev_preview",
        "Start a local preview server for a web project and return the URL.",
        {"folder": {"type": "string"}}, ["folder"],
    ),
    _spec(
        "dev_run",
        "Run a project: open the browser, run Python, or start the server.",
        {"folder": {"type": "string"}}, ["folder"],
    ),
    _spec(
        "dev_build",
        "Build a project: dist for web, exe for Windows, APK for Android.",
        {"folder": {"type": "string"}}, ["folder"],
    ),
]


def _tool_new(args, _request=""):
    try:
        path = new(args.get("kind"), args.get("folder") or None,
                   args.get("option") or None)
    except DevError as exc:
        _say(str(exc))
        if exc.fix:
            _say("Fix: {0}".format(exc.fix))
        return "Error: {0}".format(exc)
    if path is None:
        return "Cancelled: folder me pehle se files thi, kuch nahi likha."
    return "OK: project bana: {0}".format(path)


def _tool_preview(args, _request=""):
    try:
        _server, url = start_preview(args.get("folder"))
    except DevError as exc:
        _say(str(exc))
        if exc.fix:
            _say("Fix: {0}".format(exc.fix))
        return "Error: {0}".format(exc)
    _say("Preview chal raha hai: {0}".format(url))
    return "OK: preview URL: {0} (Ctrl+C se band)".format(url)


def _tool_run(args, _request=""):
    try:
        return "run exit {0}".format(run(args.get("folder")))
    except DevError as exc:
        _say(str(exc))
        return "Error: {0}".format(exc)


def _tool_build(args, _request=""):
    try:
        result = build(args.get("folder"))
    except DevError as exc:
        _say(str(exc))
        if exc.fix:
            _say("Fix: {0}".format(exc.fix))
        return "Error: {0}".format(exc)
    return "OK: build result: {0}".format(result or "koi build nahi hua")


HANDLERS = {
    "dev_new_project": _tool_new,
    "dev_preview": _tool_preview,
    "dev_run": _tool_run,
    "dev_build": _tool_build,
}


def dispatch(name, arguments):
    """Run one dev tool call from the model. Never a traceback."""
    name = (name or "").strip()
    arguments = arguments if isinstance(arguments, dict) else {}
    handler = HANDLERS.get(name)
    if handler is None:
        actionlog.record("dev", name, "refused: unknown tool")
        return "Error: aisa dev tool nahi hai: {0}".format(name)
    try:
        return handler(arguments)
    except DevError as exc:
        actionlog.record("dev", name, "error: {0}".format(exc))
        _say(str(exc))
        if exc.fix:
            _say("Fix: {0}".format(exc.fix))
        return "Error: {0}".format(exc)
    except Exception as exc:  # never a traceback from a tool
        actionlog.record("dev", name, "error: {0}".format(exc))
        _say("Dev tool me problem hui: {0}".format(exc))
        return "Error: {0}".format(exc)
