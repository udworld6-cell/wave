"""Tests for dev mode: templates, folder rule, preview server and build."""

import http.client
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from wave import config, dev, pc  # noqa: E402
from wave.dev import engine  # noqa: E402


class DevTests(unittest.TestCase):
    def setUp(self):
        self.temp = Path(tempfile.mkdtemp(prefix="wave-dev-"))
        self._base = config.BASE_DIR
        self._data = config.DATA_DIR
        self._log = config.LOG_FILE
        config.BASE_DIR = self.temp / "wave-home"
        config.BASE_DIR.mkdir()
        config.DATA_DIR = self.temp / "data"
        config.LOG_FILE = config.DATA_DIR / "actions.log"
        quiet = mock.patch.object(engine.console, "say", lambda *a, **k: None)
        quiet.start()
        self.addCleanup(quiet.stop)
        self.addCleanup(dev.stop_all)

    def tearDown(self):
        config.BASE_DIR = self._base
        config.DATA_DIR = self._data
        config.LOG_FILE = self._log

    def make(self, kind, option=None, name="my-site"):
        folder = self.temp / "user" / name
        return folder, dev.new(kind, str(folder), option)

    # -- creation ----------------------------------------------------
    def test_website_files_in_named_folder(self):
        folder, path = self.make("website")
        self.assertEqual(path, folder)
        for name in ("index.html", "style.css", "script.js", "README.md",
                     "wave-project.json"):
            self.assertTrue((folder / name).is_file(), name)
        html = (folder / "index.html").read_text(encoding="utf-8")
        self.assertIn("my-site", html)
        self.assertIn("viewport", html)
        readme = (folder / "README.md").read_text(encoding="utf-8")
        self.assertIn(str(folder), readme)
        self.assertIn("wave preview", readme)

    def test_nothing_written_inside_wave_folder(self):
        before = sorted(p.name for p in config.BASE_DIR.iterdir())
        with self.assertRaises(dev.DevError):
            dev.new("website", str(config.BASE_DIR / "proj"))
        after = sorted(p.name for p in config.BASE_DIR.iterdir())
        self.assertEqual(before, after)

    def test_drive_root_and_home_refused(self):
        with self.assertRaises(dev.DevError):
            dev.new("website", os.path.abspath(os.sep))
        with self.assertRaises(dev.DevError):
            dev.new("website", str(Path.home()))

    def test_browser_game_is_playable_file(self):
        folder, _path = self.make("game", "browser", name="snake")
        html = (folder / "index.html").read_text(encoding="utf-8")
        self.assertIn("<canvas", html)
        self.assertIn("requestAnimationFrame", html)
        self.assertIn("restart", html.lower())
        self.assertNotIn("http://", html)
        self.assertNotIn("https://", html)

    def test_python_game_compiles(self):
        folder, _path = self.make("game", "python", name="pygame-demo")
        main = folder / "main.py"
        self.assertTrue(main.is_file())
        finished = subprocess.run(
            [sys.executable, "-m", "py_compile", str(main)],
            capture_output=True, text=True,
        )
        self.assertEqual(finished.returncode, 0, finished.stderr)

    def test_windows_app_compiles(self):
        folder, _path = self.make("app", "windows", name="notes")
        app = folder / "app.py"
        finished = subprocess.run(
            [sys.executable, "-m", "py_compile", str(app)],
            capture_output=True, text=True,
        )
        self.assertEqual(finished.returncode, 0, finished.stderr)
        readme = (folder / "README.md").read_text(encoding="utf-8")
        self.assertIn("PyInstaller", readme)

    def test_android_structure_and_honest_readme(self):
        folder, _path = self.make("app", "android", name="counter")
        for name in ("settings.gradle", "build.gradle", "gradle.properties",
                     "app/build.gradle", "app/src/main/AndroidManifest.xml",
                     "app/src/main/java/com/example/waveapp/MainActivity.java"):
            self.assertTrue((folder / name).is_file(), name)
        readme = (folder / "README.md").read_text(encoding="utf-8")
        self.assertIn("Android SDK", readme)
        self.assertIn("GB", readme)

    def test_bad_kind_and_option(self):
        with self.assertRaises(dev.DevError):
            dev.new("robot", str(self.temp / "x"))
        with self.assertRaises(dev.DevError):
            dev.new("game", str(self.temp / "x"), "android")

    # -- folder already has files ------------------------------------
    def test_non_empty_folder_needs_yes(self):
        folder = self.temp / "user" / "taken"
        folder.mkdir(parents=True)
        keep = folder / "important.txt"
        keep.write_text("mat chhedo", encoding="utf-8")
        with mock.patch.object(pc, "confirm", return_value=False) as asked:
            path = dev.new("website", str(folder))
        asked.assert_called_once()
        self.assertIsNone(path)
        self.assertEqual(sorted(p.name for p in folder.iterdir()),
                         ["important.txt"])
        self.assertEqual(keep.read_text(encoding="utf-8"), "mat chhedo")

    def test_non_empty_folder_writes_after_yes(self):
        folder = self.temp / "user" / "taken"
        folder.mkdir(parents=True)
        (folder / "keep.txt").write_text("rakho", encoding="utf-8")
        with mock.patch.object(pc, "confirm", return_value=True):
            path = dev.new("website", str(folder))
        self.assertEqual(path, folder)
        self.assertTrue((folder / "index.html").is_file())
        self.assertTrue((folder / "keep.txt").is_file())

    def test_empty_folder_needs_no_yes(self):
        folder = self.temp / "user" / "empty"
        folder.mkdir(parents=True)
        with mock.patch.object(pc, "confirm") as asked:
            dev.new("website", str(folder))
        asked.assert_not_called()

    # -- detect and dispatch -----------------------------------------
    def test_detect_types(self):
        site, _ = self.make("website", name="site")
        self.assertEqual(dev.detect(site), ("website", ""))
        game, _ = self.make("game", "browser", name="game")
        self.assertEqual(dev.detect(game), ("game", "browser"))
        py_game, _ = self.make("game", "python", name="pygame")
        self.assertEqual(dev.detect(py_game), ("game", "python"))
        android, _ = self.make("app", "android", name="android")
        self.assertEqual(dev.detect(android), ("app", "android"))
        with self.assertRaises(dev.DevError):
            dev.detect(self.temp)

    def test_agent_tool_makes_project(self):
        folder = self.temp / "user" / "talk"
        output = dev.dispatch(
            "dev_new_project", {"kind": "website", "folder": str(folder)}
        )
        self.assertIn("OK", output)
        self.assertTrue((folder / "index.html").is_file())

    # -- preview -----------------------------------------------------
    def _get(self, port, path):
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        connection.request("GET", path)
        response = connection.getresponse()
        body = response.read().decode("utf-8", "replace")
        connection.close()
        return response.status, body

    def test_preview_serves_project(self):
        folder, _ = self.make("website", name="preview-me")
        server, url = dev.start_preview(str(folder))
        port = server.server_address[1]
        self.assertTrue(url.startswith("http://127.0.0.1:"))
        status, body = self._get(port, "/")
        self.assertEqual(status, 200)
        self.assertIn("preview-me", body)
        status, body = self._get(port, "/style.css")
        self.assertEqual(status, 200)
        self.assertIn("--accent", body)

    def test_preview_blocks_parent_and_symlink(self):
        folder, _ = self.make("website", name="closed")
        secret = self.temp / "secret.txt"
        secret.write_text("TOP SECRET", encoding="utf-8")
        server, _url = dev.start_preview(str(folder))
        port = server.server_address[1]

        status, body = self._get(port, "/../secret.txt")
        self.assertNotEqual(status, 200)
        self.assertNotIn("TOP SECRET", body)

        link = folder / "leak.txt"
        try:
            os.symlink(str(secret), str(link))
        except (OSError, NotImplementedError):
            self.skipTest("symlink not supported here")
        status, body = self._get(port, "/leak.txt")
        self.assertNotEqual(status, 200)
        self.assertNotIn("TOP SECRET", body)

    def test_preview_needs_index(self):
        folder = self.temp / "user" / "noindex"
        folder.mkdir(parents=True)
        with self.assertRaises(dev.DevError):
            dev.start_preview(str(folder))

    # -- build -------------------------------------------------------
    def test_build_web_makes_dist(self):
        folder, _ = self.make("website", name="build-me")
        (folder / "dist").mkdir()
        (folder / "dist" / "old.txt").write_text("purana", encoding="utf-8")
        result = dev.build(str(folder))
        dist = folder / "dist"
        self.assertEqual(Path(result), dist)
        self.assertTrue((dist / "index.html").is_file())
        self.assertFalse((dist / "old.txt").exists())
        self.assertFalse((dist / "dist").exists())

    def test_build_windows_no_silent_install(self):
        folder, _ = self.make("app", "windows", name="win")
        with mock.patch.object(engine.shutil, "which", return_value=None), \
                mock.patch.object(pc, "confirm", return_value=False) as asked, \
                mock.patch.object(engine.subprocess, "run") as runner:
            result = dev.build(str(folder))
        asked.assert_called_once()
        runner.assert_not_called()
        self.assertEqual(result, "")

    def test_build_android_without_sdk_is_clean(self):
        folder, _ = self.make("app", "android", name="droid")
        env = {"ANDROID_HOME": "", "ANDROID_SDK_ROOT": ""}
        with mock.patch.dict(os.environ, env), \
                mock.patch.object(engine.shutil, "which", return_value=None), \
                mock.patch.object(pc, "confirm") as asked:
            result = dev.build(str(folder))
        asked.assert_not_called()
        self.assertEqual(result, "")

    def test_run_android_says_it_needs_device(self):
        folder, _ = self.make("app", "android", name="droid2")
        self.assertEqual(dev.run(str(folder)), 1)

    # -- log ---------------------------------------------------------
    def test_dev_actions_are_logged(self):
        folder, _ = self.make("website", name="logged")
        dev.build(str(folder))
        log = config.LOG_FILE.read_text(encoding="utf-8")
        self.assertIn("dev_new", log)
        self.assertIn("logged", log)
        self.assertIn("dev_build", log)


if __name__ == "__main__":
    unittest.main()
