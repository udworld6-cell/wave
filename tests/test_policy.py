"""Tests for the safety rules, trash and the action log.

Run:  python3 -m unittest discover -s tests -v
"""

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from wave import actionlog, config, keys_check, policy, trash  # noqa: E402


class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.temp = Path(tempfile.mkdtemp(prefix="wave-policy-"))
        self.request = "mere desktop par folder banao"

    def test_delete_always_asks(self):
        target = Path.home() / "wave-test-file.txt"
        decision = policy.decide("delete", request=str(target), path=target)
        self.assertEqual(decision.level, policy.ASK)
        self.assertTrue(decision.preview)

    def test_delete_home_refused(self):
        decision = policy.decide("delete", request=str(Path.home()), path=Path.home())
        self.assertEqual(decision.level, policy.REFUSE)

    def test_delete_drive_root_refused(self):
        root = Path(Path.home().anchor)
        decision = policy.decide("delete", request=str(root), path=root)
        self.assertEqual(decision.level, policy.REFUSE)

    def test_delete_wave_folder_refused(self):
        decision = policy.decide("delete", request=str(config.BASE_DIR),
                                 path=config.BASE_DIR)
        self.assertEqual(decision.level, policy.REFUSE)

    def test_write_new_file_allowed(self):
        decision = policy.decide("write", request=self.request,
                                 path=Path.home() / "note.txt", exists=False)
        self.assertEqual(decision.level, policy.ALLOW)

    def test_overwrite_asks_with_path(self):
        target = Path.home() / "note.txt"
        decision = policy.decide("write", request=self.request, path=target,
                                 exists=True)
        self.assertEqual(decision.level, policy.ASK)
        self.assertIn(str(target), " ".join(decision.preview))

    def test_write_outside_home_refused_without_mention(self):
        decision = policy.decide("write", request="kuch file likho",
                                 path=Path("/etc/wave-test.conf"), exists=False)
        self.assertEqual(decision.level, policy.REFUSE)

    def test_write_outside_home_allowed_when_named(self):
        target = Path("/etc/wave-test.conf")
        decision = policy.decide("write", request="/etc/wave-test.conf likho",
                                 path=target, exists=False)
        self.assertEqual(decision.level, policy.ALLOW)

    def test_move_always_asks(self):
        source = Path.home() / "a.txt"
        target = Path.home() / "b.txt"
        decision = policy.decide("move", request=str(source), path=source,
                                 target=target, target_exists=False)
        self.assertEqual(decision.level, policy.ASK)

    def test_normal_shell_asks(self):
        decision = policy.decide("shell", command="dir")
        self.assertEqual(decision.level, policy.ASK)

    def test_shell_rm_rf_root_refused(self):
        for command in ("rm -rf /", "sudo rm -rf / --no-preserve-root",
                        "format C:", "mkfs.ext4 /dev/sda1", "diskpart",
                        "del /s /q C:\\", "shutdown /s", "dd if=/dev/zero of=/dev/sda"):
            decision = policy.decide("shell", command=command)
            self.assertEqual(decision.level, policy.REFUSE,
                             msg="should refuse: {0}".format(command))

    def test_shell_vault_touch_refused(self):
        decision = policy.decide("shell", command="type data\\vault.json")
        self.assertEqual(decision.level, policy.REFUSE)

    def test_list_and_read_allowed(self):
        self.assertEqual(policy.decide("list").level, policy.ALLOW)
        self.assertEqual(policy.decide("read").level, policy.ALLOW)


class TrashTests(unittest.TestCase):
    def setUp(self):
        self.temp = Path(tempfile.mkdtemp(prefix="wave-trash-"))
        self._data = config.DATA_DIR
        self._trash = config.TRASH_DIR
        self._log = config.LOG_FILE
        config.DATA_DIR = self.temp
        config.TRASH_DIR = self.temp / "trash"
        config.LOG_FILE = self.temp / "actions.log"

    def tearDown(self):
        config.DATA_DIR = self._data
        config.TRASH_DIR = self._trash
        config.LOG_FILE = self._log

    def test_delete_and_restore(self):
        item = self.temp / "note.txt"
        item.write_text("mera data", encoding="utf-8")
        item_id, folder = trash.move(item)
        self.assertFalse(item.exists())
        self.assertTrue((folder / "item").exists())
        entries = trash.entries()
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["original"], str(item))
        restored = trash.restore(item_id)
        self.assertEqual(Path(restored).read_text(encoding="utf-8"), "mera data")
        self.assertFalse(item_id in [e["id"] for e in trash.entries()])

    def test_restore_refuses_existing_target(self):
        item = self.temp / "note.txt"
        item.write_text("purana", encoding="utf-8")
        item_id, _folder = trash.move(item)
        item.write_text("naya", encoding="utf-8")
        with self.assertRaises(trash.TrashError):
            trash.restore(item_id)
        self.assertEqual(item.read_text(encoding="utf-8"), "naya")

    def test_log_records_actions(self):
        actionlog.record("delete", "C:/x.txt", "ok")
        actionlog.record("shell", "dir", "exit 0")
        lines = actionlog.tail(5)
        self.assertEqual(len(lines), 2)
        self.assertIn("delete", lines[0])
        self.assertIn("shell", lines[1])

    def test_keys_check_finds_leak_and_skips_cache(self):
        leaked = self.temp / "notes.txt"
        leaked.write_text("key: sk-1234567890abcdefghijklmn\n", encoding="utf-8")
        cache = self.temp / "cache" / "web"
        cache.mkdir(parents=True)
        (cache / "page.json").write_text(
            "sk-aaaaaaaaaaaaaaaaaaaaaaaa", encoding="utf-8")
        findings = keys_check.scan()
        self.assertEqual(len(findings), 1)
        self.assertIn("notes.txt", str(findings[0][0]))


if __name__ == "__main__":
    unittest.main()
