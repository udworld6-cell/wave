"""Shadow git checkpoints for the coding agent (Phase 13, part B).

Before every file-changing step WAVE saves a snapshot of the workspace in a
hidden folder inside the workspace (`.wave-checkpoints`). That folder is its
own git repo: the user's real `.git` is never touched.

If git is missing or a snapshot fails, the edit still goes ahead and the
user only sees a warning.
"""

import json
import os
import shutil
import subprocess
import time
from pathlib import Path

from . import config, console

SHADOW_DIR_NAME = getattr(config, "CHECKPOINT_DIR_NAME", ".wave-checkpoints")

EXCLUDES = (
    ".wave-checkpoints/",
    ".wave/",
    ".git/",
    "__pycache__/",
    "*.pyc",
    ".pytest_cache/",
    "node_modules/",
    ".venv/",
    "venv/",
    "dist/",
    "build/",
    ".env",
    ".env.*",
    "vault.json",
    "wave_data.json",
    "memory.db",
    "id_rsa",
    "id_ed25519",
    "*.pem",
    "*.key",
    "*.p12",
    "*.pfx",
    "*.keystore",
    "*.jks",
    "secrets.json",
    "credentials.json",
    "data/cache/",
    "data/browser/",
    "data/trash/",
    "data/screenshots/",
    "data/memory_model/",
    "data/actions.log",
    "data/mcp.json",
    "reports/",
    "tools/",
)


class CheckpointError(Exception):
    """Clean checkpoint problem with one fix line."""

    def __init__(self, message, fix=None):
        super().__init__(message)
        self.fix = fix


def shadow_dir(workspace):
    return Path(workspace).resolve() / SHADOW_DIR_NAME


def _say(text=""):
    console.say(text)


def _short(text, limit=160):
    text = " ".join((text or "").split())
    return text[:limit]


def _git(ws, shadow, args, timeout=60):
    env = os.environ.copy()
    env.update({
        "GIT_DIR": str(shadow),
        "GIT_WORK_TREE": str(ws),
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_CONFIG_NOSYSTEM": "1",
    })
    command = [
        "git",
        "-c", "user.name=WAVE",
        "-c", "user.email=wave@local",
        "-c", "commit.gpgsign=false",
        "-c", "core.autocrlf=false",
        "-c", "core.safecrlf=false",
    ] + list(args)
    return subprocess.run(
        command, cwd=str(ws), env=env, capture_output=True, text=True,
        errors="replace", timeout=timeout)


def _meta_path(shadow):
    return Path(shadow) / "wave_checkpoints.json"


def _load_state(shadow):
    path = _meta_path(shadow)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, list):
            data = {"next": len(data) + 1, "records": data}
        if not isinstance(data, dict) or not isinstance(data.get("records"), list):
            raise ValueError("bad shape")
        data.setdefault("next", len(data["records"]) + 1)
        return data
    except (OSError, ValueError):
        return {"next": 1, "records": []}


def _save_state(shadow, state):
    path = _meta_path(shadow)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(temp, path)


def _ensure_repo(ws):
    """Make the shadow repo if needed. Return shadow path or None."""
    shadow = shadow_dir(ws)
    try:
        if (shadow / "HEAD").is_file():
            return shadow
        shadow.mkdir(parents=True, exist_ok=True)
        result = subprocess.run(
            ["git", "init", "--quiet", "--bare", str(shadow)],
            cwd=str(ws), capture_output=True, text=True, errors="replace",
            timeout=60)
        if result.returncode != 0:
            raise CheckpointError(
                "Shadow git repo nahi bana: {0}".format(_short(result.stderr)))
        # A bare repo plus an explicit work tree, so the user's real .git is
        # never read or touched.
        subprocess.run(
            ["git", "--git-dir", str(shadow), "config", "core.bare", "false"],
            cwd=str(ws), capture_output=True, text=True, timeout=60)
        subprocess.run(
            ["git", "--git-dir", str(shadow), "config", "core.worktree",
             str(ws)],
            cwd=str(ws), capture_output=True, text=True, timeout=60)
        info = shadow / "info"
        info.mkdir(parents=True, exist_ok=True)
        (info / "exclude").write_text(
            "\n".join(EXCLUDES) + "\n", encoding="utf-8")
        return shadow
    except CheckpointError:
        raise
    except Exception as exc:
        raise CheckpointError("Shadow git repo nahi bana: {0}".format(exc))


def snapshot(workspace, label="step", paths=None):
    """Save the workspace state before a change. Never raises.

    Returns the checkpoint record, or None with a printed warning.
    """
    ws = Path(workspace).resolve()
    try:
        if shutil.which("git") is None:
            raise CheckpointError("git nahi mila")
        shadow = _ensure_repo(ws)
        added = _git(ws, shadow, ["add", "-A"])
        if added.returncode != 0:
            raise CheckpointError("git add fail: {0}".format(
                _short(added.stderr)))
        message = (label or "step").strip()[:120] or "step"
        committed = _git(
            ws, shadow,
            ["commit", "--allow-empty", "--quiet", "--no-verify",
             "-m", "WAVE checkpoint: " + message])
        if committed.returncode != 0:
            raise CheckpointError("git commit fail: {0}".format(
                _short(committed.stderr)))
        head = _git(ws, shadow, ["rev-parse", "HEAD"])
        sha = head.stdout.strip()
        if head.returncode != 0 or not sha:
            raise CheckpointError("git commit ka id nahi mila")
        listing = _git(ws, shadow, ["ls-tree", "-r", "--name-only", "HEAD"])
        files = len([line for line in listing.stdout.splitlines() if line.strip()])
        state = _load_state(shadow)
        number = int(state.get("next") or len(state["records"]) + 1)
        state["next"] = number + 1
        record = {
            "id": "cp{0:03d}".format(number),
            "time": time.strftime("%Y-%m-%d %H:%M:%S"),
            "label": message,
            "files": files,
            "commit": sha,
            "paths": sorted(set(str(p).replace("\\", "/") for p in (paths or []))),
        }
        state["records"].append(record)
        _save_state(shadow, state)
        return record
    except Exception as exc:
        _say("Warning: checkpoint nahi bana ({0}). Kaam jaari rahega.".format(
            exc))
        return None


def _has_repo(ws):
    return (shadow_dir(ws) / "HEAD").is_file()


def records(workspace):
    """All checkpoints, oldest first."""
    ws = Path(workspace).resolve()
    if not _has_repo(ws):
        return []
    return list(_load_state(shadow_dir(ws))["records"])


def list_records(workspace):
    """Newest first, for CLI/GUI lists."""
    return list(reversed(records(workspace)))


def describe(record):
    return "{0}  {1}  {2} files  {3}".format(
        record.get("id"), record.get("time"), record.get("files"),
        record.get("label") or "")


def _tree_files(ws, shadow, commit):
    listing = _git(ws, shadow, ["ls-tree", "-r", "--name-only", commit])
    return set(line.strip() for line in listing.stdout.splitlines()
               if line.strip())


def _safe_member(ws, relative):
    candidate = (Path(ws) / relative).resolve()
    try:
        candidate.relative_to(Path(ws).resolve())
        return candidate
    except ValueError:
        return None


def _restore_commit(ws, shadow, target, involved):
    tree = _tree_files(ws, shadow, target["commit"])
    result = _git(ws, shadow, ["reset", "--hard", "--quiet", target["commit"]])
    if result.returncode != 0:
        raise CheckpointError("Restore fail hua: {0}".format(
            _short(result.stderr)))
    for record in involved:
        for relative in record.get("paths") or []:
            if relative in tree:
                continue
            candidate = _safe_member(ws, relative)
            if candidate is None:
                continue
            try:
                if candidate.is_file() or candidate.is_symlink():
                    candidate.unlink()
            except OSError:
                pass
    return len(tree)


def restore(workspace, checkpoint_id):
    """Go back to one checkpoint by id. Later checkpoints stay listed."""
    ws = Path(workspace).resolve()
    checkpoint_id = (checkpoint_id or "").strip()
    all_records = records(ws)
    if not all_records:
        raise CheckpointError(
            "Koi checkpoint nahi hai, UD sir.",
            fix="Pehle Act mode me koi file edit karo.")
    if not checkpoint_id:
        raise CheckpointError(
            "Checkpoint id do.",
            fix="checkpoint restore cp001")
    index = None
    for position, record in enumerate(all_records):
        if record["id"] == checkpoint_id:
            index = position
            break
    if index is None:
        raise CheckpointError(
            "Checkpoint nahi mila: {0}".format(checkpoint_id),
            fix="checkpoints se list dekho.")
    target = all_records[index]
    shadow = shadow_dir(ws)
    try:
        count = _restore_commit(ws, shadow, target, all_records[index:])
    except CheckpointError:
        raise
    except Exception as exc:
        raise CheckpointError("Restore fail hua: {0}".format(exc))
    return {"checkpoint": target["id"], "files": count,
            "label": target.get("label") or ""}


def undo(workspace, steps=1):
    """Undo the last N file-changing steps."""
    ws = Path(workspace).resolve()
    all_records = records(ws)
    if not all_records:
        raise CheckpointError(
            "Undo ke liye koi checkpoint nahi hai, UD sir.",
            fix="Pehle Act mode me koi file edit karo.")
    try:
        steps = int(steps)
    except (TypeError, ValueError):
        raise CheckpointError(
            "Undo ke liye number do, jaise: undo 2",
            fix="undo 1")
    if steps < 1:
        raise CheckpointError(
            "Undo ke liye 1 ya zyada steps do.",
            fix="undo 1")
    if steps > len(all_records):
        raise CheckpointError(
            "Itne checkpoints nahi hain, UD sir: {0} (steps {1}).".format(
                len(all_records), steps),
            fix="undo {0}".format(len(all_records)))
    target_index = len(all_records) - steps
    target = all_records[target_index]
    shadow = shadow_dir(ws)
    try:
        count = _restore_commit(ws, shadow, target, all_records[target_index:])
        state = _load_state(shadow)
        state["records"] = all_records[:target_index]
        _save_state(shadow, state)
    except CheckpointError:
        raise
    except Exception as exc:
        raise CheckpointError("Undo fail hua: {0}".format(exc))
    return {"undone": steps, "checkpoint": target["id"], "files": count,
            "remaining": target_index}


def clear(workspace):
    """Remove every checkpoint and the shadow repo. Workspace files stay."""
    ws = Path(workspace).resolve()
    shadow = shadow_dir(ws)
    if not shadow.exists():
        return {"removed": 0}
    count = len(_load_state(shadow)["records"])
    try:
        shutil.rmtree(shadow)
    except OSError as exc:
        raise CheckpointError("Checkpoints clear nahi hue: {0}".format(exc))
    return {"removed": count}
