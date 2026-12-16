"""Self-update: stage a new WAVE, test it, switch only after a typed `yes`.

Rules, in code:

- the old version is never deleted. A switch moves the old code to
  data/backup/<version>-<time>/.
- `data/` never moves. Passwords, the vault, browser profiles, logs and trash
  stay exactly where they are.
- a new version is tested in a staging copy first. A failed test leaves the
  real WAVE untouched.
- nothing switches without a typed `yes`.
- every action goes to data/actions.log.
"""

import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

from . import actionlog, config, console, github, pc

BASE_DIR = config.BASE_DIR

# Code folders that must stay in place, and files never copied from a new
# version.
KEEP_IN_PLACE = {"data", ".git", "reports", "tools"}
SKIP_COPY = {
    "data", ".git", "reports", "tools", "__pycache__", ".pytest_cache",
    "venv", ".venv", "node_modules", "dist", "build", ".idea",
}
CODE_FILES = ("wave", "tests", "wave.cmd", "wave.sh", "run.bat", "run.sh",
              "README.md", "requirements.txt")

SMOKE_INPUT = "wave-smoke-pass\nwave-smoke-pass\nexit\n"
VERSION_RE = re.compile(r'APP_VERSION\s*=\s*"([^"]+)"')


class SelfUpdateError(Exception):
    """Clean message plus one fix line. Never a traceback."""

    def __init__(self, message, fix=None):
        super().__init__(message)
        self.fix = fix


def _say(text=""):
    console.say(text)


# ---------------------------------------------------------------- helpers
def _base(base=None):
    return Path(base or BASE_DIR)


def _data(base=None):
    return _base(base) / "data"


def _backup_dir(base=None):
    return _data(base) / "backup"


def _update_dir(base=None):
    return _data(base) / "update"


def _stamp():
    return time.strftime("%Y%m%d-%H%M%S")


def _slug(text):
    return re.sub(r"[^0-9A-Za-z._-]+", "-", str(text)).strip("-") or "version"


def _inside(path, root):
    try:
        Path(path).resolve().relative_to(Path(root).resolve())
        return True
    except (ValueError, OSError):
        return False


def _size(path):
    total = 0
    for item in Path(path).rglob("*"):
        try:
            if item.is_file() and not item.is_symlink():
                total += item.stat().st_size
        except OSError:
            continue
    return total


def _human(size):
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return "{0:.1f} {1}".format(size, unit) if unit != "B" else "{0} B".format(size)
        size /= 1024.0
    return "{0} B".format(size)


def current_version(base=None):
    """Read APP_VERSION from a WAVE folder, or None."""
    path = _base(base) / "wave" / "config.py"
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    found = VERSION_RE.search(text)
    return found.group(1) if found else None


def _entries(root):
    try:
        return sorted(Path(root).iterdir(), key=lambda p: p.name)
    except OSError:
        return []


def _unique_dir(parent, name):
    """A folder name that is free, even in the same second."""
    parent = Path(parent)
    candidate = parent / name
    counter = 2
    while candidate.exists():
        candidate = parent / "{0}-{1}".format(name, counter)
        counter += 1
    return candidate


def _remove(path):
    path = Path(path)
    if path.is_symlink() or path.is_file():
        path.unlink()
    elif path.is_dir():
        shutil.rmtree(path)


def _copy_item(source, target):
    if source.is_dir():
        shutil.copytree(str(source), str(target), dirs_exist_ok=True)
    else:
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(str(source), str(target))


# --------------------------------------------------------------- sources
def _code_root(path):
    """Find the WAVE folder inside a folder or an unpacked zip."""
    path = Path(path)
    if (path / "wave" / "config.py").is_file():
        return path
    for item in _entries(path):
        if item.is_dir() and (item / "wave" / "config.py").is_file():
            return item
    return None


def resolve_source(from_path=None, use_github=False, base=None):
    """Return (local code folder, label). Clean stop when it cannot."""
    if from_path:
        path = Path(str(from_path)).expanduser()
        if not path.exists():
            raise SelfUpdateError(
                "Naya version yahan nahi mila: {0}".format(path),
                fix="Sahi folder ya zip ka path do: wave update --from \"D:/wave-new\"",
            )
        label = str(path)
        if path.is_file():
            if path.suffix.lower() != ".zip":
                raise SelfUpdateError(
                    "Sirf folder ya .zip chalta hai: {0}".format(path),
                    fix="Zip banao, ya folder ka path do.",
                )
            target = _update_dir(base) / ("download-" + _stamp())
            target.mkdir(parents=True, exist_ok=True)
            try:
                with zipfile.ZipFile(str(path)) as archive:
                    archive.extractall(str(target))
            except (OSError, zipfile.BadZipFile) as exc:
                raise SelfUpdateError(
                    "Zip nahi khuli: {0}".format(exc),
                    fix="Zip file check karo, ya folder se update karo.",
                )
            root = _code_root(target)
        else:
            root = _code_root(path)
        if root is None:
            raise SelfUpdateError(
                "Is folder me WAVE ka code nahi mila: {0}".format(path),
                fix="Aisa folder do jisme wave/config.py ho.",
            )
        return root, label

    return _from_github(base)


def _from_github(base=None):
    """Download the private repo `wave` from GitHub as a zip."""
    try:
        token = github.load_token()
    except Exception:
        token = None
    if not token:
        raise SelfUpdateError(
            "GitHub token nahi hai, isliye naya version nahi mil sakta.",
            fix="python -m wave github login, ya: wave update --from <path>",
        )
    try:
        user, _headers = github.api_get("/user", token)
        login = user.get("login") or "?"
        repo = "{0}/wave".format(login)
        info, _headers = github.api_get("/repos/{0}".format(repo), token)
    except github.GithubError as exc:
        raise SelfUpdateError(
            "GitHub se naya version nahi mila: {0}".format(exc),
            fix="Repo check karo: github.com/<aapka-login>/wave — "
                "ya: wave update --from <path>",
        )

    branch = info.get("default_branch") or "main"
    url = "https://api.github.com/repos/{0}/zipball/{1}".format(repo, branch)
    target = _update_dir(base) / ("download-" + _stamp())
    target.mkdir(parents=True, exist_ok=True)
    archive_path = target / "wave.zip"
    request = urllib.request.Request(
        url, headers={"Authorization": "Bearer " + token,
                      "User-Agent": github.UA,
                      "Accept": "application/vnd.github+json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            archive_path.write_bytes(response.read())
    except urllib.error.HTTPError as exc:
        raise SelfUpdateError(
            "GitHub ne download nahi diya (HTTP {0}).".format(exc.code),
            fix="python -m wave github status",
        )
    except (urllib.error.URLError, OSError) as exc:
        raise SelfUpdateError(
            "Internet nahi chal raha, naya version download nahi hua: {0}".format(exc),
            fix="Wi-Fi check karo, ya: wave update --from <path>",
        )
    try:
        with zipfile.ZipFile(str(archive_path)) as archive:
            archive.extractall(str(target))
    except (OSError, zipfile.BadZipFile) as exc:
        raise SelfUpdateError(
            "Download ki zip nahi khuli: {0}".format(exc),
            fix="Dobara try karo: wave update",
        )
    root = _code_root(target)
    if root is None:
        raise SelfUpdateError(
            "Download me WAVE ka code nahi mila.",
            fix="Repo me wave/config.py hona chahiye.",
        )
    return root, "GitHub: {0} ({1})".format(repo, branch)


# --------------------------------------------------------------- staging
def stage(source, base=None):
    """Copy the old code, then put the new code on the copy."""
    base = _base(base)
    staging = _unique_dir(_update_dir(base), "staging-" + _stamp())
    staging.mkdir(parents=True, exist_ok=False)

    for item in _entries(base):
        if item.name in SKIP_COPY:
            continue
        shutil.copytree(str(item), str(staging / item.name), dirs_exist_ok=True) \
            if item.is_dir() else shutil.copy2(str(item), str(staging / item.name))

    source_names = {item.name for item in _entries(source)}
    for item in _entries(source):
        if item.name in SKIP_COPY:
            continue
        target = staging / item.name
        if target.exists():
            _remove(target)
        _copy_item(item, target)

    # The staging copy must match the new version exactly: a file that the
    # new version dropped must not stay behind.
    for item in _entries(staging):
        if item.name in SKIP_COPY:
            continue
        if item.name not in source_names:
            _remove(item)

    actionlog.record("self_update", str(staging), "staged from {0}".format(source))
    return staging


def _python():
    return sys.executable or "python"


def _run_smoke(staging):
    """`wave whoami` and `wave help` in the staging copy."""
    problems = []
    env = os.environ.copy()
    env["PYTHONPATH"] = str(staging)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    for name, expected in (("whoami", "You are"), ("help", "Commands")):
        try:
            finished = subprocess.run(
                [_python(), "-m", "wave", name],
                cwd=str(staging), input=SMOKE_INPUT,
                capture_output=True, text=True, errors="replace",
                timeout=180, env=env,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            problems.append("{0} nahi chala: {1}".format(name, exc))
            continue
        output = (finished.stdout or "") + (finished.stderr or "")
        if finished.returncode != 0 or expected not in output:
            problems.append(
                "wave {0} fail (exit {1}): {2}".format(
                    name, finished.returncode, output.strip().splitlines()[-2:]
                )
            )
    return problems


def _run_tests(staging):
    """pytest -q in the staging copy, with unittest as the fallback."""
    tests = Path(staging) / "tests"
    if not tests.is_dir():
        return [], "tests folder nahi hai, sirf smoke check hua"
    try:
        finished = subprocess.run(
            [_python(), "-m", "pytest", "-q"], cwd=str(staging),
            capture_output=True, text=True, errors="replace", timeout=600,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return ["pytest nahi chala: {0}".format(exc)], ""
    output = (finished.stdout or "") + (finished.stderr or "")
    if "No module named pytest" in output:
        try:
            finished = subprocess.run(
                [_python(), "-m", "unittest", "discover", "-s", "tests", "-q"],
                cwd=str(staging), capture_output=True, text=True,
                errors="replace", timeout=600,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return ["unittest nahi chala: {0}".format(exc)], ""
        output = (finished.stdout or "") + (finished.stderr or "")
        note = "pytest nahi mila, unittest se test chala"
    else:
        note = "pytest -q"
    tail = "\n".join(output.strip().splitlines()[-3:])
    # pytest exit 5 means "no tests collected": staging simply has none.
    if finished.returncode not in (0, 5):
        return ["{0} fail (exit {1}): {2}".format(note, finished.returncode, tail)], note
    return [], note


def run_checks(staging, run_tests=True):
    """Return (ok, note, problems). Real tests and a smoke check."""
    problems = list(_run_smoke(staging))
    note = "smoke check"
    if run_tests:
        test_problems, test_note = _run_tests(staging)
        problems.extend(test_problems)
        note = test_note or note
    actionlog.record(
        "self_update", str(staging),
        "checks: " + ("ok" if not problems else "fail"),
    )
    return (not problems), note, problems


# --------------------------------------------------------------- switching
def switch(staging, old_version, base=None):
    """Move the old code to data/backup, then install the staging code.

    `data/` never moves. On any error the old code comes back.
    """
    base = _base(base)
    staging = Path(staging)
    if not _inside(staging, _data(base) / "update"):
        raise SelfUpdateError("Staging folder data/update ke andar nahi hai.")
    backup = _unique_dir(
        _backup_dir(base), "{0}-{1}".format(_slug(old_version), _stamp()))
    backup.mkdir(parents=True, exist_ok=False)

    moved = []
    try:
        for item in _entries(base):
            if item.name in KEEP_IN_PLACE:
                continue
            shutil.move(str(item), str(backup / item.name))
            moved.append(item.name)

        for item in _entries(staging):
            if item.name in SKIP_COPY:
                continue
            _copy_item(item, base / item.name)

        new_version = current_version(base)
        if not new_version:
            raise SelfUpdateError(
                "Naya code copy hua par wave/config.py nahi mila.",
                fix="Naya version ka folder check karo.",
            )
    except Exception as exc:
        # Put the old code back. data/ was never touched.
        for item in _entries(base):
            if item.name in KEEP_IN_PLACE:
                continue
            try:
                _remove(item)
            except OSError:
                pass
        for name in moved:
            try:
                shutil.move(str(backup / name), str(base / name))
            except OSError:
                pass
        if isinstance(exc, SelfUpdateError):
            raise
        raise SelfUpdateError(
            "Switch fail hua, purana version wapas aa gaya: {0}".format(exc),
            fix="Dobara try karo: wave update --from <path>",
        )

    actionlog.record(
        "self_update", str(base),
        "switched {0} -> {1}, backup {2}".format(old_version, new_version, backup),
    )
    return backup


# ------------------------------------------------------------------- flows
def _confirm_switch(old, new, staging, base):
    base = _base(base)
    backup = _backup_dir(base) / "{0}-<time>".format(_slug(old))
    _say("")
    _say("Naya version test pass ho gaya, UD sir.")
    _say("  Ab chal raha hai: {0}".format(old))
    _say("  Naya version:     {0}".format(new))
    _say("  Nayi copy:        {0}".format(staging))
    _say("  Purana yahan jayega: {0}".format(backup))
    _say("  data/ wahi rahega: password, vault, logs, trash.")
    _say("  Switch ke baad naya version agle start se chalega.")
    return pc.confirm([
        "WAVE switch hoga: {0} -> {1}".format(old, new),
        "Purana code backup me jayega: {0}".format(backup),
        "data/ nahi hilega.",
    ])


def update(from_path=None, use_github=False, run_tests=True, checks=True,
           base=None, request=""):
    """Full flow: source, stage, test, confirm, switch."""
    base = _base(base)
    old = current_version(base)
    if not old:
        raise SelfUpdateError(
            "Ye folder WAVE jaisa nahi lagta: {0}".format(base),
            fix="WAVE ke apne folder se chalao: python -m wave update",
        )

    source, label = resolve_source(from_path, use_github, base)
    new = current_version(source) or "(unknown)"
    _say("Naya version yahan se: {0}".format(label))
    _say("Purana version: {0} | Naya version: {1}".format(old, new))
    if new == old and not from_path:
        _say("Ye wahi version hai. Phir bhi staging test karunga.")

    staging = stage(source, base)
    _say("Staging copy bani: {0}".format(staging))
    _say("Ab staging par test chala raha hoon...")
    if checks:
        ok, note, problems = run_checks(staging, run_tests)
    else:
        ok, note, problems = True, "checks skipped", []

    if not ok:
        _say("")
        _say("Update fail hua, UD sir. Asli WAVE ko haath nahi laga.")
        for problem in problems:
            _say("  " + str(problem)[:400])
        _say("Staging rakhi hai: {0}".format(staging))
        _say("Delete karne ke liye: python -m wave update --clean")
        actionlog.record("self_update", str(staging), "checks failed")
        return {"ok": False, "reason": "checks", "staging": staging,
                "problems": problems}

    _say("Test pass: {0}".format(note))
    if not _confirm_switch(old, new, staging, base):
        _say("Cancel, UD sir. Purana version hi chal raha hai.")
        actionlog.record("self_update", str(staging), "switch cancelled")
        return {"ok": False, "reason": "cancelled", "staging": staging}

    backup = switch(staging, old, base)
    installed = current_version(base)
    _say("")
    _say("Switch ho gaya, UD sir: {0} -> {1}".format(old, installed))
    _say("Purana version safe hai: {0}".format(backup))
    _say("Naya version agle start se chalega. Abhi band karke dobara kholo.")
    return {"ok": True, "version": installed, "backup": backup,
            "staging": staging}


# ------------------------------------------------------------------ status
def backups(base=None):
    folder = _backup_dir(base)
    if not folder.is_dir():
        return []
    return sorted(folder.iterdir(), key=lambda p: p.name)


def stagings(base=None):
    folder = _update_dir(base)
    if not folder.is_dir():
        return []
    return sorted(folder.iterdir(), key=lambda p: p.name)


def status_lines(base=None, write=True):
    base = _base(base)
    lines = []
    version = current_version(base)
    lines.append("WAVE version: {0}".format(version or "(pata nahi)"))
    lines.append("Folder: {0}".format(base))
    items = backups(base)
    lines.append("")
    lines.append("Backups ({0}):".format(len(items)))
    total = 0
    for item in items:
        size = _size(item)
        total += size
        lines.append("  {0:<34} {1:>10}  {2}".format(item.name, _human(size), item))
    if not items:
        lines.append("  (koi backup nahi)")
    staged = stagings(base)
    if staged:
        lines.append("")
        lines.append("Staging ({0}):".format(len(staged)))
        for item in staged:
            size = _size(item)
            total += size
            lines.append("  {0:<34} {1:>10}  {2}".format(item.name, _human(size), item))
    data_size = _size(_data(base))
    lines.append("")
    lines.append("Backups + staging ka size: {0}".format(_human(total)))
    lines.append("data/ ka size: {0}".format(_human(data_size)))
    if write:
        for line in lines:
            _say(line)
    actionlog.record("self_update", str(base), "status")
    return lines


# ---------------------------------------------------------------- rollback
def rollback(run_tests=True, checks=True, base=None, request=""):
    """Go back to the newest backup. Backup the current code first."""
    base = _base(base)
    items = backups(base)
    if not items:
        raise SelfUpdateError(
            "Koi backup nahi hai, rollback nahi ho sakta.",
            fix="Backup update ke waqt banta hai: wave update --from <path>",
        )
    latest = items[-1]
    old = current_version(base)
    back_to = current_version(latest)
    _say("Rollback: {0} -> {1}".format(old, back_to or "(unknown)"))
    source = latest
    staging = stage(source, base)
    _say("Staging copy bani: {0}".format(staging))
    if checks:
        ok, note, problems = run_checks(staging, run_tests)
    else:
        ok, note, problems = True, "checks skipped", []
    if not ok:
        _say("Rollback test fail hua, UD sir. Kuch nahi badla.")
        for problem in problems:
            _say("  " + str(problem)[:400])
        actionlog.record("self_update", str(staging), "rollback checks failed")
        return {"ok": False, "reason": "checks", "staging": staging}

    _say("Test pass: {0}".format(note))
    if not pc.confirm([
        "WAVE rollback hoga: {0} -> {1}".format(old, back_to or latest.name),
        "Abhi ka code pehle backup me jayega, phir purana code aayega.",
        "data/ nahi hilega.",
    ]):
        _say("Cancel, UD sir. Kuch nahi badla.")
        actionlog.record("self_update", str(staging), "rollback cancelled")
        return {"ok": False, "reason": "cancelled", "staging": staging}

    backup = switch(staging, old, base)
    _say("Rollback ho gaya: ab {0} chal raha hai.".format(
        current_version(base)))
    _say("Abhi wala code backup me safe hai: {0}".format(backup))
    return {"ok": True, "version": current_version(base), "backup": backup}


# ------------------------------------------------------------------- clean
def clean(base=None, assume_yes=False, request=""):
    """Delete old backups and stale staging copies. Always asks first."""
    base = _base(base)
    targets = list(backups(base)) + list(stagings(base))
    if not targets:
        _say("Delete karne ke liye kuch nahi hai, UD sir.")
        return 0
    total = 0
    _say("")
    _say("Ye delete hoga:")
    for item in targets:
        size = _size(item)
        total += size
        _say("  {0:<40} {1:>10}".format(item.name, _human(size)))
    _say("  Total: {0}".format(_human(total)))
    _say("Purana code delete hone ke baad wapas nahi aayega.")
    if not assume_yes and not pc.confirm([
        "Backups aur staging delete honge.",
        "Total: {0}".format(_human(total)),
    ]):
        _say("Cancel, UD sir. Kuch delete nahi hua.")
        actionlog.record("self_update", str(base), "clean cancelled")
        return 0
    allowed_dirs = (_backup_dir(base), _update_dir(base))

    removed = 0
    for item in targets:
        if not any(_inside(item, folder) for folder in allowed_dirs):
            continue
        try:
            _remove(item)
            removed += 1
        except OSError as exc:
            _say("Nahi hata: {0} ({1})".format(item.name, exc))
    _say("Clean ho gaya: {0} folders hatae, {1} khaali hua.".format(
        removed, _human(total)))
    actionlog.record("self_update", str(base), "clean: {0} folders".format(removed))
    return removed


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
        "self_update",
        "Check, stage, install or clean a WAVE update. Always asks for a "
        "typed yes before switching.",
        {
            "action": {"type": "string",
                       "enum": ["status", "update", "rollback", "clean"]},
            "source": {"type": "string",
                       "description": "Folder or zip of the new version. Empty means GitHub."},
        },
        [],
    ),
]


def _tool_self_update(args, _request=""):
    action = str(args.get("action") or "status").strip().lower()
    source = str(args.get("source") or "").strip() or None
    try:
        if action == "status":
            lines = status_lines(write=False)
            for line in lines:
                _say(line)
            return "OK: " + " | ".join(lines[:2])
        if action == "clean":
            removed = clean()
            return "OK: {0} folders hataye".format(removed)
        if action == "rollback":
            result = rollback()
        elif action == "update":
            result = update(from_path=source)
        else:
            return "Error: action nahi pata: {0}".format(action)
    except SelfUpdateError as exc:
        _say(str(exc))
        if exc.fix:
            _say("Fix: {0}".format(exc.fix))
        return "Error: {0}".format(exc)
    if result.get("ok"):
        return "OK: WAVE {0} install ho gaya. Purana backup: {1}".format(
            result.get("version"), result.get("backup"))
    return "Update nahi hua: {0}".format(result.get("reason"))


HANDLERS = {"self_update": _tool_self_update}


def dispatch(name, arguments):
    """Run the self_update tool. Never a traceback."""
    handler = HANDLERS.get((name or "").strip())
    if handler is None:
        actionlog.record("self_update", name, "refused: unknown tool")
        return "Error: aisa update tool nahi hai: {0}".format(name)
    arguments = arguments if isinstance(arguments, dict) else {}
    try:
        return handler(arguments)
    except SelfUpdateError as exc:
        actionlog.record("self_update", "tool", "error: {0}".format(exc))
        _say(str(exc))
        if exc.fix:
            _say("Fix: {0}".format(exc.fix))
        return "Error: {0}".format(exc)
    except Exception as exc:  # never a traceback from a tool
        actionlog.record("self_update", "tool", "error: {0}".format(exc))
        _say("Update tool me problem hui: {0}".format(exc))
        return "Error: {0}".format(exc)
