"""Trash for deleted items.

Delete never erases. The item moves to data/trash/<id>/item and a small
manifest remembers where it came from.
"""

import json
import os
import shutil
import time
from pathlib import Path

from . import config


class TrashError(Exception):
    """Clean message about the trash."""


def _items():
    root = config.TRASH_DIR
    if not root.exists():
        return []
    return sorted([p for p in root.iterdir() if p.is_dir()])


def _new_id():
    return time.strftime("%Y%m%d-%H%M%S") + "-" + os.urandom(2).hex()


def move(path):
    """Move a file or folder into trash. Return (item_id, folder)."""
    path = Path(path)
    if not path.exists():
        raise TrashError("{0} mila nahi.".format(path))
    item_id = _new_id()
    folder = config.TRASH_DIR / item_id
    try:
        folder.mkdir(parents=True, exist_ok=False)
        manifest = {
            "original": str(path),
            "deleted": time.strftime("%Y-%m-%d %H:%M:%S"),
            "kind": "dir" if path.is_dir() else "file",
        }
        shutil.move(str(path), str(folder / "item"))
        with open(folder / "manifest.json", "w", encoding="utf-8") as handle:
            json.dump(manifest, handle, indent=2)
    except (OSError, shutil.Error) as exc:
        raise TrashError("Trash me move nahi hua: {0}".format(exc)) from exc
    return item_id, folder


def entries():
    """List of {id, original, deleted, kind}."""
    found = []
    for folder in _items():
        manifest_path = folder / "manifest.json"
        try:
            with open(manifest_path, "r", encoding="utf-8") as handle:
                manifest = json.load(handle)
        except (OSError, ValueError):
            continue
        found.append(
            {
                "id": folder.name,
                "original": manifest.get("original", "?"),
                "deleted": manifest.get("deleted", "?"),
                "kind": manifest.get("kind", "?"),
            }
        )
    return found


def restore(item_id):
    """Move an item back where it came from. Return the original path."""
    item_id = (item_id or "").strip()
    if not item_id:
        raise TrashError("Trash id do. `wave trash` se list dekho.")
    folder = config.TRASH_DIR / item_id
    if not folder.is_dir() or "/" in item_id or "\\" in item_id:
        raise TrashError("Ye trash id nahi mili: {0}".format(item_id))
    try:
        with open(folder / "manifest.json", "r", encoding="utf-8") as handle:
            manifest = json.load(handle)
    except (OSError, ValueError) as exc:
        raise TrashError("Trash entry kharab hai.") from exc

    original = Path(manifest.get("original", ""))
    if not str(original):
        raise TrashError("Trash entry me purana path nahi hai.")
    if original.exists():
        raise TrashError(
            "Wahan pehle se kuch hai, overwrite nahi karunga: {0}".format(original)
        )
    try:
        original.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(folder / "item"), str(original))
        shutil.rmtree(folder, ignore_errors=True)
    except (OSError, shutil.Error) as exc:
        raise TrashError("Wapas laane me problem hui: {0}".format(exc)) from exc
    return original
