"""GitHub: connect, read repos, and fix code with git safety.

Safety is in this file, not just in the prompt:
- always a new branch `wave/<slug>-<date>`
- never commit to main or master
- never force push, never delete a branch
- push only after the user types `yes`
- stage only the files that changed during this task
"""

import base64
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from . import actionlog, config, console, memory, paths, pc, session, store

API_ROOT = "https://api.github.com"
UA = "WAVE-agent"
TIME_LIMIT = 180
PROJECTS_DIR = Path.home() / "wave-projects"
MAX_FILE_READ = 20_000
MAX_TREE = 200
MAX_SEARCH_HITS = 20
PROTECTED_BRANCHES = ("main", "master")

GIT_INSTALL = (
    "Windows: winget install --id Git.Git -e",
    "macOS:   brew install git",
    "Linux:   sudo apt install git",
)


class GithubError(Exception):
    """Clean message plus one fix line. Never a traceback."""

    def __init__(self, message, fix=None):
        super().__init__(message)
        self.fix = fix


def _say(text=""):
    console.say(text)


# ------------------------------------------------------------ git basics
def git_available():
    return shutil.which("git") is not None


def require_git():
    if not git_available():
        raise GithubError(
            "Git install nahi hai, UD sir. Git ke bina ye kaam nahi hoga.",
            " | ".join(GIT_INSTALL),
        )


def git_install_help():
    _say("")
    _say("Git install nahi hai, UD sir. Ye line chalao:")
    for line in GIT_INSTALL:
        _say("  " + line)
    _say("")


def _git_env(token=None):
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_ASKPASS"] = ""
    if token:
        basic = base64.b64encode(
            ("x-access-token:" + token).encode("utf-8")
        ).decode("ascii")
        env["GIT_CONFIG_COUNT"] = "1"
        env["GIT_CONFIG_KEY_0"] = "http.https://github.com/.extraheader"
        env["GIT_CONFIG_VALUE_0"] = "AUTHORIZATION: basic " + basic
    else:
        env.pop("GIT_CONFIG_COUNT", None)
    return env


def git(args, cwd=None, token=None, timeout=TIME_LIMIT):
    """Run git. Never prints the token, never prompts for input."""
    require_git()
    try:
        return subprocess.run(
            ["git"] + list(args),
            cwd=str(cwd) if cwd else None,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=timeout,
            env=_git_env(token),
        )
    except FileNotFoundError:
        raise GithubError("Git nahi mila.", " | ".join(GIT_INSTALL)) from None
    except subprocess.TimeoutExpired:
        raise GithubError("Git time out ho gaya.") from None
    except OSError as exc:
        raise GithubError("Git chala nahi: {0}".format(exc)) from None


def _git_text(result):
    return ((result.stdout or "") + (result.stderr or "")).strip()


def repo_root(folder):
    """The git root for a folder, or None."""
    if not git_available():
        return None
    result = git(["rev-parse", "--show-toplevel"], cwd=folder)
    if result.returncode != 0:
        return None
    return Path(_git_text(result))


# ------------------------------------------------------------ GitHub API
def api_get(path, token=None, timeout=20):
    """GET api.github.com. Return (json, headers)."""
    url = API_ROOT + path
    request = urllib.request.Request(url, headers={
        "Accept": "application/vnd.github+json",
        "User-Agent": UA,
        "X-GitHub-Api-Version": "2022-11-28",
    })
    if token:
        request.add_header("Authorization", "Bearer " + token)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as reply:
            raw = reply.read(2_000_000).decode("utf-8", "replace")
            headers = dict(reply.headers)
            status = reply.status
    except urllib.error.HTTPError as exc:
        headers = dict(exc.headers or {})
        status = exc.code
        raw = ""
    except urllib.error.URLError:
        raise GithubError(
            "Internet nahi hai, UD sir. GitHub tak nahi pahuncha.",
            "Wi-Fi check karo",
        ) from None
    except (OSError, ValueError):
        raise GithubError("GitHub se baat nahi ho payi.") from None

    if status == 401:
        raise GithubError(
            "GitHub token galat ya expire ho gaya.",
            "python -m wave github login",
        )
    if status == 403:
        remaining = str(headers.get("X-RateLimit-Remaining", "")).strip()
        if remaining == "0":
            raise GithubError(
                "GitHub ka rate limit lag gaya (bina token 60 per hour).",
                "python -m wave github login",
            )
        raise GithubError(
            "GitHub ne mana kar diya (403). Token ke scopes check karo.",
            "python -m wave github login",
        )
    if status == 404:
        raise GithubError(
            "Repo ya user mila nahi (404). Private repo ke liye token chahiye.",
            "python -m wave github login",
        )
    if status >= 500:
        raise GithubError("GitHub down hai ({0}).".format(status), "thodi der baad try karo")
    if status >= 400:
        raise GithubError(
            "GitHub ne error diya ({0}).".format(status),
            "python -m wave github status",
        )
    try:
        return json.loads(raw), headers
    except ValueError:
        raise GithubError("GitHub ka jawab samajh nahi aaya.") from None


# ----------------------------------------------------------------- token
def load_token():
    try:
        vault = session.vault().open()
    except Exception:
        return None
    if not vault.has("github"):
        return None
    return vault.key("github")


def save_token(token):
    session.vault().open().add("github", token, None)


def remove_token():
    vault = session.vault().open()
    if not vault.has("github"):
        raise GithubError(
            "GitHub connected nahi hai, UD sir.",
            "python -m wave github login",
        )
    vault.remove("github")


def connect(token):
    """Check a token with a real call, then save it."""
    token = (token or "").strip()
    if not token:
        raise GithubError(
            "Token khali hai, UD sir.",
            "python -m wave github login",
        )
    data, headers = api_get("/user", token)
    login = data.get("login") or "(unknown)"
    name = data.get("name") or ""
    scopes = (headers.get("X-OAuth-Scopes") or "").strip()
    expires = (headers.get("github-authentication-token-expiration") or "").strip()
    fine = not scopes
    save_token(token)
    return {
        "login": login,
        "name": name,
        "scopes": scopes,
        "fine_grained": fine,
        "expires": expires,
    }


def status():
    token = load_token()
    if not token:
        return {"connected": False}
    info = {"connected": True, "masked": _mask(token), "login": None, "scopes": ""}
    try:
        data, headers = api_get("/user", token)
        info["login"] = data.get("login")
        info["name"] = data.get("name") or ""
        info["scopes"] = (headers.get("X-OAuth-Scopes") or "").strip()
    except GithubError as exc:
        info["error"] = str(exc)
    return info


def _mask(token):
    try:
        from . import vault

        return vault.mask(token)
    except Exception:
        return "****"


def list_repos(limit=30):
    token = load_token()
    if not token:
        raise GithubError(
            "Repo list ke liye GitHub token chahiye, UD sir.",
            "python -m wave github login",
        )
    data, _headers = api_get(
        "/user/repos?sort=updated&per_page={0}".format(max(1, min(limit, 100))),
        token,
    )
    return [
        {
            "full_name": item.get("full_name") or "",
            "private": bool(item.get("private")),
            "updated": (item.get("updated_at") or "")[:10],
            "url": item.get("html_url") or "",
        }
        for item in data
        if isinstance(item, dict)
    ]


def public_repo(owner_repo):
    """Look up a public repo with no token at all."""
    spec = parse_repo(owner_repo)
    if not spec.get("owner"):
        raise GithubError(
            "Ye owner/repo format me nahi hai: {0}".format(owner_repo),
            "python -m wave github clone octocat/Hello-World",
        )
    data, _headers = api_get("/repos/{0}/{1}".format(spec["owner"], spec["name"]))
    return {
        "full_name": data.get("full_name"),
        "description": data.get("description") or "",
        "stars": data.get("stargazers_count", 0),
        "default_branch": data.get("default_branch") or "main",
        "private": bool(data.get("private")),
    }


# ------------------------------------------------------------------ repo
def parse_repo(spec):
    """owner/repo, https URL, ssh URL, file:// or a local folder."""
    text = (spec or "").strip().strip("'\"")
    if not text:
        raise GithubError(
            "Repo ka naam do, UD sir. Example: octocat/Hello-World",
            "python -m wave github clone octocat/Hello-World",
        )

    is_url = "://" in text or text.startswith("git@")
    local = Path(os.path.expanduser(text))
    if not is_url and (text.startswith("/") or (os.name == "nt" and re.match(r"^[A-Za-z]:[\\/]", text))) and local.exists():
        is_url = True
        text = local.resolve().as_uri()
    elif not is_url and local.is_dir() and "/" not in text:
        text = local.resolve().as_uri()
        is_url = True

    if is_url:
        url = text if "://" in text or text.startswith("git@") else local.resolve().as_uri()
        name = url.rstrip("/").split("/")[-1].split(":")[-1]
        if name.endswith(".git"):
            name = name[:-4]
        return {"full": name, "name": name, "owner": None, "url": url}

    match = re.match(r"^([\w.-]+)/([\w.-]+?)(?:\.git)?/?$", text)
    if not match:
        raise GithubError(
            "Repo ka format galat hai: {0}".format(text),
            "python -m wave github clone octocat/Hello-World",
        )
    owner, name = match.group(1), match.group(2)
    return {
        "full": "{0}/{1}".format(owner, name),
        "owner": owner,
        "name": name,
        "url": "https://github.com/{0}/{1}.git".format(owner, name),
    }


def project_folder(spec, folder=None):
    if folder:
        return paths.normalise(folder)
    name = parse_repo(spec)["name"] if not isinstance(spec, dict) else spec["name"]
    return (PROJECTS_DIR / name).expanduser()


def clone(spec, folder=None):
    """Clone a repo. Public repos need no token."""
    require_git()
    info = parse_repo(spec) if not isinstance(spec, dict) else spec
    target = project_folder(info, folder)
    if (target / ".git").is_dir():
        _say("Repo pehle se hai: {0}".format(target))
        return target
    token = load_token()
    _say("clone kar raha hoon: {0}".format(info["full"]))
    _say("folder: {0}".format(target))
    target.parent.mkdir(parents=True, exist_ok=True)
    result = git(["clone", "--depth", "1", info["url"], str(target)], token=token)
    if result.returncode != 0:
        message = _git_text(result)[-300:]
        raise GithubError(
            "Clone nahi hua: {0}".format(message or "unknown error"),
            "repo public hai to URL check karo; private hai to: "
            "python -m wave github login",
        )
    actionlog.record("github_clone", info["full"], "ok -> {0}".format(target))
    return target


def pull(folder=None):
    location = paths.normalise(folder) if folder else Path.cwd()
    root = repo_root(location)
    if root is None:
        raise GithubError(
            "{0} git repo nahi hai.".format(location),
            "python -m wave github clone octocat/Hello-World",
        )
    token = load_token()
    _say("pull kar raha hoon: {0}".format(root))
    result = git(["pull", "--ff-only"], cwd=root, token=token)
    if result.returncode != 0:
        raise GithubError(
            "Pull nahi hua (local changes ya alag branch): {0}".format(
                _git_text(result)[-200:]
            ),
            "pehle `git status` dekho",
        )
    actionlog.record("github_pull", str(root), "ok")
    return _git_text(result)


def changed_files(folder):
    """Files that differ from HEAD, plus untracked ones."""
    result = git(["status", "--porcelain"], cwd=folder)
    if result.returncode != 0:
        return []
    files = []
    for line in (result.stdout or "").splitlines():
        if not line.strip():
            continue
        path = line[3:].strip()
        if " -> " in path:
            path = path.split(" -> ")[-1]
        if path and path not in files:
            files.append(path)
    return files


def diff(folder=None):
    location = paths.normalise(folder) if folder else Path.cwd()
    root = repo_root(location)
    if root is None:
        raise GithubError(
            "{0} git repo nahi hai.".format(location),
            "python -m wave github clone octocat/Hello-World",
        )
    files = changed_files(root)
    stat = _git_text(git(["diff", "--stat", "HEAD"], cwd=root))
    branch = _git_text(git(["rev-parse", "--abbrev-ref", "HEAD"], cwd=root))
    return {"folder": root, "branch": branch, "files": files, "stat": stat}


# ------------------------------------------------------------ branch/flow
def slugify(text, fallback="fix"):
    lowered = (text or "").lower()
    lowered = re.sub(r"[^a-z0-9]+", "-", lowered).strip("-")
    return (lowered[:20].strip("-") or fallback)


def branch_name(task, repo_name="repo"):
    stamp = time.strftime("%Y%m%d")
    return "wave/{0}-{1}".format(slugify(task, slugify(repo_name)), stamp)


def assert_safe_branch(name):
    """Never work on main or master."""
    clean = (name or "").strip()
    if not clean:
        raise GithubError("Branch ka naam khali hai.")
    if clean.lower() in PROTECTED_BRANCHES:
        raise GithubError(
            "WAVE main ya master par commit nahi karta.",
            "python -m wave github fix \"owner/repo :: kya karna hai\"",
        )
    if not clean.startswith("wave/"):
        raise GithubError(
            "Sirf `wave/...` branch par kaam hota hai.",
            "python -m wave github fix \"owner/repo :: kya karna hai\"",
        )
    return clean


def make_branch(folder, task):
    info = repo_root(folder)
    if info is None:
        raise GithubError("{0} git repo nahi hai.".format(folder))
    name = assert_safe_branch(branch_name(task, Path(folder).name))
    existing = _git_text(git(["branch", "--list", name], cwd=folder))
    suffix = 2
    while existing.strip():
        name = "{0}-{1}".format(assert_safe_branch(branch_name(task, Path(folder).name)), suffix)
        existing = _git_text(git(["branch", "--list", name], cwd=folder))
        suffix += 1
    result = git(["checkout", "-b", name], cwd=folder)
    if result.returncode != 0:
        raise GithubError(
            "Branch nahi bani: {0}".format(_git_text(result)[-200:]),
            "git status se dekho",
        )
    return assert_safe_branch(name)


def remote_url(folder):
    return _git_text(git(["remote", "get-url", "origin"], cwd=folder)) or "(koi remote nahi)"


def _ensure_identity(folder, token=None):
    """Git needs a name and email. Use the GitHub account if missing."""
    email = _git_text(git(["config", "user.email"], cwd=folder))
    name = _git_text(git(["config", "user.name"], cwd=folder))
    if email and name:
        return
    login = None
    if token:
        try:
            login = api_get("/user", token)[0].get("login")
        except GithubError:
            login = None
    git(["config", "user.name", name or (login or "WAVE")], cwd=folder)
    git([
        "config", "user.email",
        email or ("{0}@users.noreply.github.com".format(login) if login
                  else "wave@localhost"),
    ], cwd=folder)


def commit_message(task):
    text = " ".join((task or "").split())
    text = text[:120].strip()
    if not text:
        text = "code change"
    return "WAVE: {0}".format(text)


def commit_and_push(folder, branch, files, task):
    """Commit the changed files on the branch. Push only after a typed yes."""
    branch = assert_safe_branch(branch)
    if not files:
        return {"committed": False, "pushed": False, "reason": "no changes"}
    token = load_token()
    message = commit_message(task)

    _say("")
    _say("Diff:")
    stat = _git_text(git(["diff", "--stat", "HEAD"], cwd=folder))
    _say(stat or "  (diff nahi mila)")
    _say("")
    preview = [
        "Repo:   {0}".format(remote_url(folder)),
        "Branch: {0}".format(branch),
        "Files jo push honge:",
    ] + ["  - {0}".format(item) for item in files]
    preview.append("Commit message: {0}".format(message))
    if not pc.confirm(preview):
        _say("Cancel, UD sir. Changes disk par hain, push nahi hua.")
        _say("Dekhne ke liye:")
        _say("  cd {0}".format(folder))
        _say("  git status")
        _say("  git diff")
        actionlog.record("github_commit", "{0} @ {1}".format(folder, branch), "cancelled")
        return {"committed": False, "pushed": False, "reason": "cancelled"}

    add = git(["add", "--"] + files, cwd=folder)
    if add.returncode != 0:
        raise GithubError("Files stage nahi hui: {0}".format(_git_text(add)[-200:]))
    _ensure_identity(folder, token)
    commit = git(["commit", "-m", message], cwd=folder, token=token)
    if commit.returncode != 0:
        raise GithubError(
            "Commit nahi hua: {0}".format(_git_text(commit)[-200:]),
            "git config user.name aur user.email set karo",
        )

    pushed = False
    if not token:
        _say("Commit ho gaya, par push ke liye token chahiye.")
        _say("Fix: python -m wave github login")
        actionlog.record("github_commit", "{0} @ {1}".format(folder, branch), "committed, no token")
        return {"committed": True, "pushed": False, "reason": "no token"}

    _say("push kar raha hoon: {0}".format(branch))
    push = git(["push", "-u", "origin", branch], cwd=folder, token=token)
    if push.returncode != 0:
        raise GithubError(
            "Push nahi hua: {0}".format(_git_text(push)[-250:]),
            "token ke scopes check karo: python -m wave github login",
        )
    pushed = True
    actionlog.record("github_push", "{0} @ {1}".format(folder, branch), "ok")
    return {"committed": True, "pushed": True, "reason": "ok", "message": message}


# --------------------------------------------------------------- helpers
def _repo_or_error(folder):
    root = repo_root(paths.normalise(folder))
    if root is None:
        raise GithubError(
            "{0} git repo nahi hai.".format(folder),
            "python -m wave github clone octocat/Hello-World",
        )
    return root


def tree(folder, limit=MAX_TREE):
    root = _repo_or_error(folder)
    listing = []
    tracked = git(["ls-files"], cwd=root)
    if tracked.returncode == 0 and (tracked.stdout or "").strip():
        listing = [line for line in tracked.stdout.splitlines() if line.strip()]
    else:
        for path in root.rglob("*"):
            if ".git" in path.parts or not path.is_file():
                continue
            listing.append(str(path.relative_to(root)))
    return root, sorted(listing)[:limit]


def search(folder, text, limit=MAX_SEARCH_HITS):
    root = _repo_or_error(folder)
    needle = (text or "").strip()
    if not needle:
        raise GithubError("Search ke liye text do.")
    hits = []
    for path in root.rglob("*"):
        if len(hits) >= limit:
            break
        if ".git" in path.parts or not path.is_file():
            continue
        try:
            if path.stat().st_size > 1_000_000:
                continue
            with open(path, "r", encoding="utf-8", errors="replace") as handle:
                for number, line in enumerate(handle, 1):
                    if needle.lower() in line.lower():
                        hits.append({
                            "file": str(path.relative_to(root)),
                            "line": number,
                            "text": line.strip()[:160],
                        })
                        if len(hits) >= limit:
                            break
        except OSError:
            continue
    return root, hits


def read_file(folder, path):
    root = _repo_or_error(folder)
    target = (root / str(path)).resolve()
    try:
        target.relative_to(root)
    except ValueError:
        raise GithubError("Repo ke bahar ki file nahi padhta: {0}".format(path))
    if not target.is_file():
        raise GithubError("File mila nahi: {0}".format(path))
    with open(target, "r", encoding="utf-8", errors="replace") as handle:
        return handle.read(MAX_FILE_READ)


# ------------------------------------------------------------- fix flow
TASK_PROMPT = """Repo folder: {folder}
Kaam: {task}

Isi repo folder ke andar files padho aur badlo. Git command mat chalao.
Sirf zaroori files badlo. Kaam ke baad 2 chhoti line me batao kya badla."""


def _sub_agent():
    """A small agent with file tools only, for editing the repo."""
    from . import agent, providers

    data = store.load()
    ai = data.get("ai") or {}
    provider = ai.get("provider")
    if not provider:
        raise GithubError(
            "Code fix ke liye AI provider chahiye, UD sir.",
            "python -m wave api add",
        )
    model = ai.get("model") or providers.defaults(provider)[0]
    if provider == "ollama":
        key = "ollama"
    else:
        vault = session.vault().open()
        if not vault.has(provider):
            raise GithubError(
                "{0} ki key nahi hai.".format(provider),
                "python -m wave api add",
            )
        key = vault.key(provider)
    return agent.Agent(provider, model, key, tools="pc")


def detect_check(folder):
    """The project's own test or build command, if there is one."""
    folder = Path(folder)
    package = folder / "package.json"
    if package.is_file():
        try:
            data = json.loads(package.read_text(encoding="utf-8", errors="replace"))
        except ValueError:
            data = {}
        scripts = data.get("scripts") if isinstance(data, dict) else None
        if isinstance(scripts, dict) and scripts.get("test"):
            return "npm test"
    if (folder / "Cargo.toml").is_file():
        return "cargo test"
    if (folder / "go.mod").is_file():
        return "go test ./..."
    makefile = folder / "Makefile"
    if makefile.is_file():
        text = makefile.read_text(encoding="utf-8", errors="replace")
        if re.search(r"^test:", text, re.M):
            return "make test"
    pyproject = folder / "pyproject.toml"
    if pyproject.is_file():
        text = pyproject.read_text(encoding="utf-8", errors="replace")
        if "pytest" in text:
            return "python -m pytest -q"
    if any(folder.glob("test_*.py")) or (folder / "tests").is_dir():
        return "python -m pytest -q"
    return None


def run_check(folder, command):
    """Run the detected check and show a short output."""
    _say("check chala raha hoon: {0}".format(command))
    try:
        finished = subprocess.run(
            command, shell=True, cwd=str(folder),
            capture_output=True, text=True, errors="replace", timeout=300,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        _say("Check chala nahi: {0}".format(exc))
        actionlog.record("check", command, "error")
        return False
    output = "\n".join(
        ((finished.stdout or "") + (finished.stderr or "")).strip().splitlines()[-12:]
    )
    _say("Check output:")
    for line in (output or "(output nahi)").splitlines():
        _say("  " + line[:160])
    actionlog.record("check", command, "exit {0}".format(finished.returncode))
    if finished.returncode != 0:
        _say("Check fail hua, UD sir. Diff dekh kar decide karo.")
    return finished.returncode == 0


def fix_flow(spec, task, folder=None, bot=None):
    """Clone, branch, let the agent edit, show diff, ask yes, commit/push."""
    require_git()
    task = (task or "").strip()
    if not task:
        raise GithubError(
            'Kaam likho: wave github fix "<owner/repo> :: kya karna hai"',
        )
    info = parse_repo(spec)
    target = project_folder(info, folder)

    if (target / ".git").is_dir():
        _say("Repo pehle se hai: {0}".format(target))
        pull(str(target))
    else:
        clone(info, str(target))

    branch = make_branch(target, task)
    _say("Branch: {0}".format(branch))
    _say("Files padh raha hoon, phir change karunga...")

    editor = bot or _sub_agent()
    prompt = TASK_PROMPT.format(folder=target, task=task)
    context = memory.context_for(task)
    if context:
        prompt += "\n\n" + context
    from . import coder
    with coder.act_workspace(target):
        editor.run(prompt)

    files = changed_files(target)
    if not files:
        _say("Koi file nahi badli, UD sir.")
        _say("Branch {0} par kuch nahi hai.".format(branch))
        return 0

    check = detect_check(target)
    if check and pc.confirm([
        "Project ka check mila:",
        "  {0}".format(check),
        "Folder: {0}".format(target),
    ]):
        run_check(target, check)

    result = commit_and_push(target, branch, files, task)
    if result.get("pushed"):
        _say("Push ho gaya: {0}".format(branch))
        _say("GitHub par pull request kholo, UD sir.")
    elif result.get("committed"):
        _say("Commit local hai: {0}".format(branch))
    if result.get("committed"):
        memory.safe_add(
            "Fixed {0} on branch {1}: {2} (files: {3}).".format(
                info["full"], branch, task, ", ".join(files[:3])),
            kind="bug", source="github_fix")
    return 0


# ---------------------------------------------------------------- tools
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
    _spec("github_list", "List the GitHub repos of the connected account.",
          {}, []),
    _spec("github_clone", "Clone a GitHub repo into a folder.",
          {"repo": {"type": "string", "description": "owner/repo or URL."},
           "folder": {"type": "string", "description": "Where to clone."}},
          ["repo"]),
    _spec("github_tree", "List the files in a cloned repo folder.",
          {"repo_folder": {"type": "string"}}, ["repo_folder"]),
    _spec("github_search", "Search text inside a cloned repo.",
          {"repo_folder": {"type": "string"},
           "text": {"type": "string", "description": "Text to find."}},
          ["repo_folder", "text"]),
    _spec("github_read", "Read one file from a cloned repo.",
          {"repo_folder": {"type": "string"}, "path": {"type": "string"}},
          ["repo_folder", "path"]),
    _spec("github_diff", "Show changed files and line counts in a repo.",
          {"repo_folder": {"type": "string"}}, ["repo_folder"]),
    _spec("github_fix",
          "Clone a repo, make a code change from an instruction, run checks, "
          "show the diff, and push only after the user types yes.",
          {"repo": {"type": "string", "description": "owner/repo or URL."},
           "task": {"type": "string", "description": "What to change."},
           "folder": {"type": "string", "description": "Optional folder."}},
          ["repo", "task"]),
]


def _tool_list(args):
    repos = list_repos(50)
    if not repos:
        return "0 repos mile."
    lines = ["Repos ({0}):".format(len(repos))]
    for item in repos:
        mark = "private" if item["private"] else "public"
        lines.append("  {0}  [{1}]  {2}".format(item["full_name"], mark, item["updated"]))
    return "\n".join(lines)


def _tool_clone(args):
    target = clone(args.get("repo"), args.get("folder"))
    return "Clone ho gaya: {0}".format(target)


def _tool_tree(args):
    root, listing = tree(args.get("repo_folder"))
    return "Repo: {0}\n{1}".format(root, "\n".join("  " + item for item in listing))


def _tool_search(args):
    root, hits = search(args.get("repo_folder"), args.get("text"))
    if not hits:
        return "0 match mile: {0}".format(args.get("text"))
    lines = ["Repo: {0}".format(root)]
    for hit in hits:
        lines.append("  {0}:{1}  {2}".format(hit["file"], hit["line"], hit["text"]))
    return "\n".join(lines)


def _tool_read(args):
    text = read_file(args.get("repo_folder"), args.get("path"))
    return "File: {0}\n{1}".format(args.get("path"), text)


def _tool_diff(args):
    data = diff(args.get("repo_folder"))
    lines = [
        "Repo: {0}".format(data["folder"]),
        "Branch: {0}".format(data["branch"]),
        "Files: {0}".format(", ".join(data["files"]) or "(koi nahi)"),
        data["stat"] or "(diff nahi)",
    ]
    return "\n".join(lines)


def _tool_fix(args):
    return "GitHub fix chalu hua. Natija terminal par dikhega.\n" + str(
        fix_flow(args.get("repo"), args.get("task"), args.get("folder"))
    )


HANDLERS = {
    "github_list": _tool_list,
    "github_clone": _tool_clone,
    "github_tree": _tool_tree,
    "github_search": _tool_search,
    "github_read": _tool_read,
    "github_diff": _tool_diff,
    "github_fix": _tool_fix,
}


def dispatch(name, arguments):
    """Run a GitHub tool. Always returns text, never raises."""
    handler = HANDLERS.get(name)
    if handler is None:
        return "Error: aisa GitHub tool nahi hai: {0}".format(name)
    try:
        return handler(arguments if isinstance(arguments, dict) else {})
    except GithubError as exc:
        message = str(exc)
        if exc.fix:
            message += "\nFix: {0}".format(exc.fix)
        return "Error: {0}".format(message)
    except Exception as exc:
        return "Error: GitHub tool me problem hui: {0}".format(exc)
