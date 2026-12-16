"""Tests for self-update: staging, tests, switch, backup, rollback, clean."""

import hashlib
import shutil
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from wave import config, github, pc, selfupdate  # noqa: E402

CODE = ("wave", "tests", "wave.cmd", "wave.sh", "run.bat", "run.sh",
        "README.md", "requirements.txt")


def copy_code(target):
    target.mkdir(parents=True, exist_ok=True)
    for name in CODE:
        source = ROOT / name
        if source.is_dir():
            shutil.copytree(
                str(source), str(target / name),
                ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache"),
            )
        elif source.is_file():
            shutil.copy2(str(source), str(target / name))
    return target


def make_new_version(target, version="9.9.9 (Test)"):
    copy_code(target)
    config_file = target / "wave" / "config.py"
    text = config_file.read_text(encoding="utf-8")
    text = text.replace('APP_VERSION = "{0}"'.format(config.APP_VERSION),
                        'APP_VERSION = "{0}"'.format(version))
    config_file.write_text(text, encoding="utf-8")
    (target / "NEW_VERSION_MARKER.txt").write_text("naya code", encoding="utf-8")
    return target


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class SelfUpdateTests(unittest.TestCase):
    def setUp(self):
        self.temp = Path(tempfile.mkdtemp(prefix="wave-up-"))
        self.base = copy_code(self.temp / "wave-home")
        self.new = make_new_version(self.temp / "wave-new")
        self.data = self.base / "data"
        self.data.mkdir()
        (self.data / "wave_data.json").write_text('{"user": {}}', encoding="utf-8")
        (self.data / "vault.json").write_text('{"keys": {}}', encoding="utf-8")
        (self.data / "actions.log").write_text("", encoding="utf-8")
        (self.data / "memory.db").write_bytes(b"sqlite-memory-data")
        (self.base / "reports").mkdir()
        (self.base / "reports" / "sample.md").write_text(
            "report-data", encoding="utf-8")
        (self.base / "tools").mkdir()
        (self.base / "tools" / "keep.txt").write_text(
            "tool-data", encoding="utf-8")
        profile = self.data / "browser" / "example.com"
        profile.mkdir(parents=True)
        (profile / "Cookies").write_text("cookie-data", encoding="utf-8")
        self._log = config.LOG_FILE
        config.LOG_FILE = self.data / "actions.log"
        quiet = mock.patch.object(selfupdate.console, "say", lambda *a, **k: None)
        quiet.start()
        self.addCleanup(quiet.stop)

    def tearDown(self):
        config.LOG_FILE = self._log

    def data_snapshot(self):
        return {
            str(item.relative_to(self.data)): digest(item)
            for item in self.data.rglob("*")
            if item.is_file() and "backup" not in item.parts
            and "update" not in item.parts
            and item.name != "actions.log"
        }

    # -- version and source ------------------------------------------
    def test_current_version(self):
        self.assertEqual(selfupdate.current_version(self.base),
                         config.APP_VERSION)

    def test_resolve_folder_and_zip(self):
        root, label = selfupdate.resolve_source(str(self.new), base=self.base)
        self.assertEqual(root, self.new)
        self.assertEqual(label, str(self.new))

        archive = self.temp / "wave-new.zip"
        with zipfile.ZipFile(str(archive), "w") as zipped:
            for item in self.new.rglob("*"):
                if item.is_file():
                    zipped.write(str(item), str(item.relative_to(self.new)))
        root, _label = selfupdate.resolve_source(str(archive), base=self.base)
        self.assertTrue((root / "wave" / "config.py").is_file())

    def test_resolve_missing_path_stops(self):
        with self.assertRaises(selfupdate.SelfUpdateError) as caught:
            selfupdate.resolve_source(str(self.temp / "nope"), base=self.base)
        self.assertIn("nahi mila", str(caught.exception))

    def test_resolve_folder_without_code_stops(self):
        empty = self.temp / "empty"
        empty.mkdir()
        with self.assertRaises(selfupdate.SelfUpdateError):
            selfupdate.resolve_source(str(empty), base=self.base)

    def test_github_without_token_stops(self):
        with mock.patch.object(github, "load_token", return_value=None):
            with self.assertRaises(selfupdate.SelfUpdateError) as caught:
                selfupdate.resolve_source(None, base=self.base)
        self.assertIn("token", str(caught.exception).lower())

    # -- staging -----------------------------------------------------
    def test_stage_has_new_code_and_no_data(self):
        staging = selfupdate.stage(self.new, self.base)
        self.assertTrue(selfupdate._inside(staging, self.data / "update"))
        self.assertTrue((staging / "wave" / "config.py").is_file())
        self.assertIn("9.9.9", selfupdate.current_version(staging))
        self.assertFalse((staging / "data").exists())

    # -- update flow -------------------------------------------------
    def test_update_cancelled_changes_nothing(self):
        before = self.data_snapshot()
        with mock.patch.object(pc, "confirm", return_value=False) as asked:
            result = selfupdate.update(
                from_path=str(self.new), checks=False, base=self.base)
        asked.assert_called_once()
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "cancelled")
        self.assertEqual(selfupdate.current_version(self.base), config.APP_VERSION)
        self.assertFalse((self.base / "NEW_VERSION_MARKER.txt").exists())
        self.assertEqual(before, self.data_snapshot())

    def test_update_switches_and_keeps_data(self):
        before = self.data_snapshot()
        with mock.patch.object(pc, "confirm", return_value=True):
            result = selfupdate.update(
                from_path=str(self.new), checks=False, base=self.base)
        self.assertTrue(result["ok"], result)
        self.assertIn("9.9.9", selfupdate.current_version(self.base))
        self.assertTrue((self.base / "NEW_VERSION_MARKER.txt").is_file())
        self.assertEqual(before, self.data_snapshot())
        self.assertTrue((self.data / "vault.json").is_file())
        self.assertTrue((self.data / "browser" / "example.com" / "Cookies").is_file())

        backup = Path(result["backup"])
        self.assertTrue(backup.is_dir())
        self.assertTrue(selfupdate._inside(backup, self.data / "backup"))
        old_config = (backup / "wave" / "config.py").read_text(encoding="utf-8")
        self.assertIn(config.APP_VERSION, old_config)
        self.assertFalse((backup / "data").exists())

    def test_update_refuses_folder_without_wave(self):
        plain = self.temp / "plain"
        plain.mkdir()
        with self.assertRaises(selfupdate.SelfUpdateError):
            selfupdate.update(from_path=str(self.new), checks=False, base=plain)

    def test_failed_checks_leave_real_wave_alone(self):
        staging = self.temp / "fake-staging"
        (staging / "wave").mkdir(parents=True)
        (staging / "wave" / "__init__.py").write_text("", encoding="utf-8")
        (staging / "wave" / "__main__.py").write_text(
            "print('You are UD sir.')\nprint('Commands:')\n", encoding="utf-8")
        (staging / "tests").mkdir()
        (staging / "tests" / "test_bad.py").write_text(
            "def test_bad():\n    assert False\n", encoding="utf-8")
        ok, _note, problems = selfupdate.run_checks(staging)
        self.assertFalse(ok)
        self.assertTrue(problems)

    def test_checks_pass_on_small_copy(self):
        staging = self.temp / "good-staging"
        (staging / "wave").mkdir(parents=True)
        (staging / "wave" / "__init__.py").write_text("", encoding="utf-8")
        (staging / "wave" / "__main__.py").write_text(
            "print('You are UD sir.')\nprint('Commands:')\n", encoding="utf-8")
        (staging / "tests").mkdir()
        (staging / "tests" / "test_ok.py").write_text(
            "def test_ok():\n    assert True\n", encoding="utf-8")
        ok, _note, problems = selfupdate.run_checks(staging)
        self.assertTrue(ok, problems)

    # -- rollback ----------------------------------------------------
    def test_rollback_returns_to_old_version(self):
        with mock.patch.object(pc, "confirm", return_value=True):
            selfupdate.update(from_path=str(self.new), checks=False, base=self.base)
        self.assertIn("9.9.9", selfupdate.current_version(self.base))
        with mock.patch.object(pc, "confirm", return_value=True):
            result = selfupdate.rollback(checks=False, base=self.base)
        self.assertTrue(result["ok"], result)
        self.assertEqual(selfupdate.current_version(self.base), config.APP_VERSION)
        self.assertFalse((self.base / "NEW_VERSION_MARKER.txt").exists())
        self.assertEqual((self.data / "memory.db").read_bytes(),
                         b"sqlite-memory-data")
        self.assertTrue((self.base / "reports" / "sample.md").is_file())
        self.assertTrue((self.base / "tools" / "keep.txt").is_file())
        # The 9.9.9 code was backed up before the rollback.
        names = [item.name for item in selfupdate.backups(self.base)]
        self.assertTrue(any("9.9.9" in name for name in names), names)

    def test_rollback_without_backup_stops(self):
        with self.assertRaises(selfupdate.SelfUpdateError):
            selfupdate.rollback(checks=False, base=self.base)

    # -- status and clean --------------------------------------------
    def test_status_lists_backup_and_size(self):
        with mock.patch.object(pc, "confirm", return_value=True):
            selfupdate.update(from_path=str(self.new), checks=False, base=self.base)
        lines = selfupdate.status_lines(base=self.base, write=False)
        text = "\n".join(lines)
        self.assertIn("WAVE version: 9.9.9", text)
        self.assertIn("Backups (1)", text)
        self.assertRegex(text, r"\d+(\.\d+)? (B|KB|MB|GB)")

    def test_clean_needs_yes(self):
        with mock.patch.object(pc, "confirm", return_value=True):
            selfupdate.update(from_path=str(self.new), checks=False, base=self.base)
        backups = selfupdate.backups(self.base)
        self.assertTrue(backups)
        with mock.patch.object(pc, "confirm", return_value=False) as asked:
            removed = selfupdate.clean(base=self.base)
        asked.assert_called_once()
        self.assertEqual(removed, 0)
        self.assertTrue(selfupdate.backups(self.base))
        self.assertTrue((self.data / "vault.json").is_file())

    def test_clean_after_yes(self):
        with mock.patch.object(pc, "confirm", return_value=True):
            selfupdate.update(from_path=str(self.new), checks=False, base=self.base)
        with mock.patch.object(pc, "confirm", return_value=True):
            removed = selfupdate.clean(base=self.base)
        self.assertGreaterEqual(removed, 1)
        self.assertEqual(selfupdate.backups(self.base), [])
        self.assertTrue((self.data / "vault.json").is_file())
        self.assertTrue((self.data / "wave_data.json").is_file())
        self.assertEqual((self.data / "memory.db").read_bytes(),
                         b"sqlite-memory-data")
        self.assertTrue((self.base / "reports" / "sample.md").is_file())
        self.assertTrue((self.base / "tools" / "keep.txt").is_file())

    # -- agent tool --------------------------------------------------
    def test_agent_tool_status(self):
        output = selfupdate.dispatch("self_update", {"action": "status"})
        self.assertIn("OK", output)
        self.assertIn("WAVE version", output)

    def test_agent_tool_unknown(self):
        self.assertIn("Error", selfupdate.dispatch("nope", {}))


if __name__ == "__main__":
    unittest.main()
