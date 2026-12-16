"""Read and write the portable JSON data file.

The file holds the two personal facts and the password hash.
It never holds the plaintext password.
"""

import json
import os
import time

from . import config


class StoreError(Exception):
    """The data file cannot be used."""


def default_data():
    """A fresh, empty data record."""
    return {
        "app": {
            "name": config.APP_NAME,
            "phase": 1,
            "format": 1,
            "created": time.strftime("%Y-%m-%d %H:%M:%S"),
        },
        "user": {
            "call_me": config.USER_TITLE,
            "name": config.USER_NAME,
            "dob": config.USER_DOB,
        },
        "auth": None,
        "security": {"failed_attempts": 0, "lock_until": 0},
        "browser": {
            "engine": config.DEFAULT_ENGINE,
            "settings_rev": config.BROWSER_SETTINGS_REV,
            "setup_ok_at": None,
        },
        "ai": {"provider": None, "model": None},
    }


def load():
    """Return the data record. Missing file gives a fresh record."""
    path = config.DATA_FILE
    if not path.exists():
        return default_data()

    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError) as exc:
        raise StoreError(
            "The data file cannot be read:\n  {0}\n"
            "Fix the file, or delete it to start again (this removes the "
            "password too).".format(path)
        ) from exc

    if not isinstance(data, dict):
        raise StoreError("The data file has the wrong shape: {0}".format(path))

    merged = default_data()
    for key, value in data.items():
        merged[key] = value
    if not isinstance(merged.get("security"), dict):
        merged["security"] = {"failed_attempts": 0, "lock_until": 0}
    if not isinstance(merged.get("browser"), dict):
        merged["browser"] = {
            "engine": config.DEFAULT_ENGINE,
            "settings_rev": config.BROWSER_SETTINGS_REV,
            "setup_ok_at": None,
        }
    if not isinstance(merged.get("ai"), dict):
        merged["ai"] = {"provider": None, "model": None}
    if _migrate_browser(merged):
        try:
            save(merged)
        except StoreError:
            pass  # Still return the migrated value in memory.
    return merged


def _migrate_browser(data):
    """Move an old `auto` default to chromium once. Return True if changed."""
    browser_data = data.get("browser")
    if not isinstance(browser_data, dict):
        browser_data = {"engine": config.DEFAULT_ENGINE, "setup_ok_at": None}
        data["browser"] = browser_data
    rev = browser_data.get("settings_rev")
    if not isinstance(rev, int):
        rev = 1
    if rev >= config.BROWSER_SETTINGS_REV:
        return False
    engine = browser_data.get("engine")
    if not engine or engine == "auto":
        browser_data["engine"] = config.DEFAULT_ENGINE
    browser_data["settings_rev"] = config.BROWSER_SETTINGS_REV
    return True


def save(data):
    """Write the data record safely. A crash cannot leave a half file."""
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    target = config.DATA_FILE
    temp = target.with_name(target.name + ".tmp")

    try:
        with open(temp, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, target)
    except OSError as exc:
        raise StoreError(
            "WAVE cannot write its data file:\n  {0}\n{1}".format(target, exc)
        ) from exc
    return data
