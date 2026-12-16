"""Tests for Phase 9: run launchers, mode chooser, GUI entry, browser default."""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from wave import browser, cli, config, gui, modes, store  # noqa: E402


class ModeChooserTests(unittest.TestCase):
    def test_prompt_text(self):
        self.assertEqual(
            modes.MODE_PROMPT,
            "How do you want to run WAVE?  1) CLI  2) GUI")

    def test_choice_one_is_cli(self):
        self.assertEqual(modes.choose_mode("1"), modes.CLI)
        self.assertEqual(modes.choose_mode(" 1 "), modes.CLI)
        self.assertEqual(modes.choose_mode("cli"), modes.CLI)

    def test_choice_two_is_gui(self):
        self.assertEqual(modes.choose_mode("2"), modes.GUI)
        self.assertEqual(modes.choose_mode("\t2\r\n"), modes.GUI)
        self.assertEqual(modes.choose_mode("GUI"), modes.GUI)

    def test_bad_choice_is_none(self):
        for bad in ("", "   ", "3", "0", "yes", "12", None):
            self.assertIsNone(modes.choose_mode(bad), bad)

    def test_ask_mode_reads_and_replies(self):
        written = []

        def read(prompt):
            written.append(prompt)
            return "2"

        answer = modes.ask_mode(
            read=read,
            write=lambda text="": written.append(text),
        )
        self.assertEqual(answer, modes.GUI)
        self.assertIn(modes.MODE_PROMPT, written)
        self.assertIn(modes.CHOICE_PROMPT, written)

    def test_ask_mode_eof_stops_cleanly(self):
        written = []

        def no_input(_prompt):
            raise EOFError

        answer = modes.ask_mode(read=no_input,
                                write=lambda text="": written.append(text))
        self.assertIsNone(answer)
        self.assertIn(modes.MODE_PROMPT, written)

    def test_ask_mode_bad_choice(self):
        answer = modes.ask_mode(read=lambda _prompt: "x",
                                write=lambda text="": None)
        self.assertIsNone(answer)


class GuiEntryTests(unittest.TestCase):
    def test_fallback_message_text(self):
        self.assertEqual(
            gui.NEXT_UPDATE_MESSAGE,
            "The WAVE holographic GUI comes in the next update. "
            "Starting CLI mode...")

    def test_gui_module_exists(self):
        self.assertTrue(gui.has_gui())

    def test_start_without_gui_prints_message_and_runs_cli(self):
        said = []
        called = []

        def fake_main(argv=None):
            called.append(list(argv or []))
            return 0

        with mock.patch.object(gui, "has_gui", return_value=False), \
                mock.patch.object(gui, "say", lambda text="": said.append(text)), \
                mock.patch.object(cli, "main", fake_main):
            code = gui.start(["help"])
        self.assertEqual(code, 0)
        self.assertEqual(said, [gui.NEXT_UPDATE_MESSAGE])
        self.assertEqual(called, [["help"]])

    def test_start_with_gui_calls_launch(self):
        launched = []

        class FakeApp:
            @staticmethod
            def launch(argv):
                launched.append(list(argv))
                return 7

        with mock.patch.object(gui, "has_gui", return_value=True), \
                mock.patch.object(gui.importlib, "import_module",
                                  return_value=FakeApp):
            code = gui.start(["a", "b"])
        self.assertEqual(code, 7)
        self.assertEqual(launched, [["a", "b"]])

    def test_run_gui_without_launch_function_falls_back(self):
        class Empty:
            pass

        said = []
        called = []

        def fake_main(argv=None):
            called.append(list(argv or []))
            return 0

        with mock.patch.object(gui, "has_gui", return_value=True), \
                mock.patch.object(gui.importlib, "import_module",
                                  return_value=Empty), \
                mock.patch.object(gui, "say", lambda text="": said.append(text)), \
                mock.patch.object(cli, "main", fake_main):
            code = gui.run_gui([])
        self.assertEqual(code, 0)
        self.assertTrue(any("could not start" in line for line in said), said)
        self.assertIn("Starting CLI mode...", said)
        self.assertEqual(called, [[]])

    def test_cli_main_routes_gui_before_password(self):
        seen = []

        def fake_start(argv):
            seen.append(list(argv))
            return 0

        with mock.patch.object(gui, "start", fake_start), \
                mock.patch.object(cli.auth, "unlock",
                                  side_effect=AssertionError("no password")):
            code = cli.main(["gui", "help"])
        self.assertEqual(code, 0)
        self.assertEqual(seen, [["help"]])

    def test_cmd_gui_inside_cli_prints_message(self):
        said = []
        with mock.patch.object(gui, "has_gui", return_value=False), \
                mock.patch.object(cli, "say", lambda text="": said.append(text)):
            code = cli.cmd_gui("", {})
        self.assertEqual(code, 0)
        self.assertIn(gui.NEXT_UPDATE_MESSAGE, said)


class BrowserDefaultTests(unittest.TestCase):
    def setUp(self):
        self.temp = Path(tempfile.mkdtemp(prefix="wave-browser-"))
        self._data_dir = config.DATA_DIR
        self._data_file = config.DATA_FILE
        config.DATA_DIR = self.temp
        config.DATA_FILE = self.temp / "wave_data.json"

    def tearDown(self):
        config.DATA_DIR = self._data_dir
        config.DATA_FILE = self._data_file

    def test_default_engine_is_chromium(self):
        self.assertEqual(config.DEFAULT_ENGINE, "chromium")

    def test_fresh_data_uses_chromium(self):
        data = store.default_data()
        self.assertEqual(data["browser"]["engine"], "chromium")
        self.assertEqual(data["browser"]["settings_rev"],
                         config.BROWSER_SETTINGS_REV)

    def test_old_auto_setting_moves_to_chromium(self):
        old = store.default_data()
        old["browser"] = {"engine": "auto", "setup_ok_at": "2026-12-14 10:00:00"}
        config.DATA_FILE.write_text(json.dumps(old), encoding="utf-8")

        data = store.load()
        self.assertEqual(data["browser"]["engine"], "chromium")
        self.assertEqual(data["browser"]["settings_rev"],
                         config.BROWSER_SETTINGS_REV)
        # The migration is saved, so it happens once.
        saved = json.loads(config.DATA_FILE.read_text(encoding="utf-8"))
        self.assertEqual(saved["browser"]["engine"], "chromium")
        self.assertEqual(browser.engine_setting(), "chromium")

    def test_old_file_without_browser_section_uses_chromium(self):
        old = store.default_data()
        old.pop("browser", None)
        old["user"]["name"] = config.USER_NAME
        config.DATA_FILE.write_text(json.dumps(old), encoding="utf-8")

        data = store.load()
        self.assertEqual(data["browser"]["engine"], "chromium")
        self.assertEqual(data["user"]["name"], config.USER_NAME)

    def test_chosen_auto_after_migration_stays_auto(self):
        store.load()  # Save a fresh revision 2 file.
        data = store.load()
        data["browser"]["engine"] = "auto"
        store.save(data)

        self.assertEqual(store.load()["browser"]["engine"], "auto")
        self.assertEqual(browser.engine_setting(), "auto")


class LauncherScriptTests(unittest.TestCase):
    def test_run_scripts_exist_and_show_prompt(self):
        for name in ("run.bat", "run.sh"):
            text = (ROOT / name).read_text(encoding="utf-8")
            self.assertIn(modes.MODE_PROMPT, text, name)
            self.assertIn("-m wave gui", text, name)
            self.assertIn("-m wave", text, name)
            self.assertIn("Python 3.6 or newer", text, name)

    def test_run_scripts_route_choice_1_and_2(self):
        bat = (ROOT / "run.bat").read_text(encoding="utf-8")
        self.assertIn('if "%MODE%"=="1"', bat)
        self.assertIn('if "%MODE%"=="2"', bat)
        sh = (ROOT / "run.sh").read_text(encoding="utf-8")
        self.assertIn('1) exec "$PY" -m wave "$@"', sh)
        self.assertIn('2) exec "$PY" -m wave gui "$@"', sh)

    def test_old_launchers_unchanged(self):
        cmd = (ROOT / "wave.cmd").read_text(encoding="utf-8")
        sh = (ROOT / "wave.sh").read_text(encoding="utf-8")
        self.assertIn("%PY% -m wave %*", cmd)
        self.assertIn('-m wave "$@"', sh)
        self.assertNotIn("How do you want to run WAVE", cmd)
        self.assertNotIn("How do you want to run WAVE", sh)

    def test_help_lists_gui(self):
        said = []
        with mock.patch.object(cli, "say", lambda text="": said.append(text)):
            cli.cmd_help("", {})
        self.assertTrue(any("gui" in line for line in said))


if __name__ == "__main__":
    unittest.main()
