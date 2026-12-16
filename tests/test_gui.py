"""Tests for Phase 10 GUI logic that needs no display.

The tkinter window itself is tested only when a display exists. Routing,
the password gate, the engine bridge, the formatter and the fallback are
tested everywhere.
"""

import builtins
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from wave import auth, cli, config, gui, gui_app, gui_core, store  # noqa: E402


def has_display():
    if sys.platform.startswith("win") or sys.platform == "darwin":
        return True
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


class TempDataMixin:
    def setUp(self):
        self.temp = Path(tempfile.mkdtemp(prefix="wave-gui-"))
        self._data_dir = config.DATA_DIR
        self._data_file = config.DATA_FILE
        config.DATA_DIR = self.temp
        config.DATA_FILE = self.temp / "wave_data.json"

    def tearDown(self):
        config.DATA_DIR = self._data_dir
        config.DATA_FILE = self._data_file


class RouteTests(unittest.TestCase):
    def test_slash_help(self):
        self.assertEqual(gui_core.route("/help"), ("command", "help"))

    def test_slash_settings(self):
        self.assertEqual(gui_core.route("/settings"), ("settings", ""))

    def test_slash_browser(self):
        self.assertEqual(gui_core.route("/browser"), ("command", "browser"))

    def test_slash_gui(self):
        self.assertEqual(gui_core.route("/gui"), ("gui", ""))

    def test_slash_cli(self):
        self.assertEqual(gui_core.route("/cli"), ("cli", ""))

    def test_slash_exit(self):
        self.assertEqual(gui_core.route("/exit"), ("exit", ""))
        self.assertEqual(gui_core.route("/quit"), ("exit", ""))

    def test_plain_command(self):
        self.assertEqual(gui_core.route("version"), ("command", "version"))
        self.assertEqual(gui_core.route("browser chromium"),
                         ("command", "browser chromium"))

    def test_plain_text_goes_to_agent(self):
        self.assertEqual(gui_core.route("what is python"),
                         ("ask", "what is python"))

    def test_unknown_slash(self):
        self.assertEqual(gui_core.route("/nope"), ("unknown", "/nope"))

    def test_empty(self):
        self.assertEqual(gui_core.route("   "), ("empty", ""))

    def test_gui_and_cli_words(self):
        self.assertEqual(gui_core.route("gui"), ("gui", "gui"))
        self.assertEqual(gui_core.route("cli"), ("cli", ""))


class FormatTests(unittest.TestCase):
    def test_reply_is_trimmed(self):
        self.assertEqual(gui_core.format_reply("  hello  "), "hello")

    def test_empty_reply_has_text(self):
        self.assertEqual(gui_core.format_reply(""), "(khaali jawab aaya)")

    def test_long_reply_is_cut(self):
        text = gui_core.format_reply("x" * 50, limit=10)
        self.assertTrue(text.startswith("x" * 10))
        self.assertIn("jawab kata", text)

    def test_status_snapshot(self):
        data = store.default_data()
        snapshot = gui_core.status_snapshot(data, chromium="ready")
        self.assertEqual(snapshot["mode"], "GUI")
        self.assertEqual(snapshot["model"], "not set")
        self.assertEqual(snapshot["chromium"], "ready")
        self.assertEqual(snapshot["memory"], 0)
        self.assertRegex(snapshot["time"], r"^\d\d:\d\d:\d\d$")

    def test_status_snapshot_model(self):
        data = store.default_data()
        data["ai"] = {"provider": "gemini", "model": None}
        snapshot = gui_core.status_snapshot(data)
        self.assertTrue(snapshot["model"].startswith("gemini /"))

    def test_format_status_line(self):
        data = store.default_data()
        line = gui_core.format_status(
            gui_core.status_snapshot(data, chromium="missing"))
        self.assertIn("MODE GUI", line)
        self.assertIn("MODEL not set", line)
        self.assertIn("CHROMIUM missing", line)
        self.assertIn("MEMORY 0", line)


class GateTests(TempDataMixin, unittest.TestCase):
    def test_needs_setup(self):
        gate = gui_core.Gate(store.default_data())
        self.assertTrue(gate.needs_setup())

    def test_setup_short(self):
        gate = gui_core.Gate(store.default_data())
        status, value = gate.setup("abc", "abc")
        self.assertEqual(status, "short")
        self.assertEqual(value, config.MIN_PASSWORD_LEN)

    def test_setup_mismatch(self):
        gate = gui_core.Gate(store.default_data())
        self.assertEqual(gate.setup("pass1234", "pass9999")[0], "mismatch")

    def test_setup_ok(self):
        data = store.default_data()
        gate = gui_core.Gate(data)
        status, value = gate.setup("pass1234", "pass1234")
        self.assertEqual((status, value), ("ok", "pass1234"))
        self.assertTrue(data["auth"])
        self.assertTrue(config.DATA_FILE.is_file())

    def test_correct_password(self):
        data = store.default_data()
        data["auth"] = auth.make_record("pass1234")
        gate = gui_core.Gate(data)
        self.assertEqual(gate.check("pass1234"), ("ok", "pass1234"))
        self.assertEqual(data["security"]["failed_attempts"], 0)

    def test_three_wrong_locks(self):
        data = store.default_data()
        data["auth"] = auth.make_record("pass1234")
        gate = gui_core.Gate(data)
        self.assertEqual(gate.check("bad")[0], "wrong")
        self.assertEqual(gate.check("bad")[0], "wrong")
        status, seconds = gate.check("bad")
        self.assertEqual(status, "locked")
        self.assertGreater(seconds, 0)
        self.assertGreater(gate.locked_for(), 0)
        # Even the right password waits while locked.
        self.assertEqual(gate.check("pass1234")[0], "locked")

    def test_correct_password_resets_failures(self):
        data = store.default_data()
        data["auth"] = auth.make_record("pass1234")
        gate = gui_core.Gate(data)
        gate.check("bad")
        gate.check("bad")
        self.assertEqual(gate.check("pass1234")[0], "ok")
        self.assertEqual(data["security"]["failed_attempts"], 0)


class EngineTests(TempDataMixin, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.data = store.default_data()
        self.engine = gui_core.GuiEngine(self.data, "pass1234")

    def reply(self, line):
        events = self.engine.run_sync(line)
        replies = [event[1] for event in events if event[0] == "reply"]
        return "\n".join(replies)

    def test_version_command(self):
        events = self.engine.run_sync("version")
        self.assertEqual(events[0], ("user", "version"))
        self.assertIn(("thinking", True), events)
        self.assertIn(("thinking", False), events)
        self.assertIn(config.APP_VERSION, self.reply("version"))

    def test_help_slash_lists_commands(self):
        text = self.reply("/help")
        self.assertIn("Commands:", text)
        self.assertIn("gui", text)

    def test_settings_slash(self):
        text = self.reply("/settings")
        self.assertIn("MODE GUI", text)
        self.assertIn("MEMORY 0", text)
        self.assertIn(config.APP_VERSION, text)

    def test_gui_slash_says_already_here(self):
        self.assertIn("already in the GUI", self.reply("/gui"))

    def test_unknown_slash(self):
        self.assertIn("Yeh command nahi hai", self.reply("/nope"))

    def test_cli_slash_switches(self):
        self.assertEqual(self.engine.run_sync("/cli"), [("switch_cli", "")])

    def test_exit(self):
        self.assertEqual(self.engine.run_sync("/exit"), [("exit", "")])

    def test_empty_line_does_nothing(self):
        self.assertEqual(self.engine.run_sync("   "), [])

    def test_plain_text_uses_agent(self):
        text = self.reply("hello there")
        self.assertIn("Provider set nahi hai", text)

    def test_input_bridge_routes_and_restores(self):
        engine = gui_core.GuiEngine(
            self.data, "pass1234",
            ask=lambda _prompt, secret: "secret" if secret else "yes")
        original_input = builtins.input
        original_ask = auth._ask
        with engine._input_bridge():
            self.assertEqual(builtins.input("Type yes: "), "yes")
            self.assertEqual(auth._ask("Key: "), "secret")
        self.assertIs(builtins.input, original_input)
        self.assertIs(auth._ask, original_ask)

    def test_input_bridge_without_ask_raises_eof(self):
        engine = gui_core.GuiEngine(self.data, "pass1234", ask=None)
        with engine._input_bridge():
            with self.assertRaises(EOFError):
                builtins.input("Type yes: ")

    def test_worker_thread_runs_command(self):
        self.assertTrue(self.engine.submit("version"))
        self.assertTrue(self.engine.wait(10))
        events = self.engine.poll()
        replies = [event[1] for event in events if event[0] == "reply"]
        self.assertTrue(any(config.APP_VERSION in text for text in replies))


class FallbackTests(TempDataMixin, unittest.TestCase):
    def test_fallback_prints_and_starts_cli(self):
        said = []
        called = []

        def fake_main(argv=None):
            called.append(list(argv or []))
            return 0

        with mock.patch.object(gui_app.console, "say",
                               lambda text="": said.append(text)), \
                mock.patch.object(gui_app.cli, "main", fake_main):
            code = gui_app._fallback("The WAVE GUI needs tkinter.")
        self.assertEqual(code, 0)
        self.assertEqual(said[0], "The WAVE GUI needs tkinter.")
        self.assertEqual(said[1], "Starting CLI mode...")
        self.assertEqual(called, [[]])

    def test_launch_without_tkinter_uses_fallback(self):
        with mock.patch.object(gui_app, "tk", None), \
                mock.patch.object(gui_app, "_fallback",
                                  return_value=3) as fallback:
            code = gui_app.launch([])
        self.assertEqual(code, 3)
        self.assertIn("tkinter", fallback.call_args[0][0])

    def test_run_gui_import_error_falls_back(self):
        said = []
        called = []

        def fake_main(argv=None):
            called.append(list(argv or []))
            return 0

        with mock.patch.object(gui, "has_gui", return_value=True), \
                mock.patch.object(gui.importlib, "import_module",
                                  side_effect=ImportError("boom")), \
                mock.patch.object(gui, "say",
                                  lambda text="": said.append(text)), \
                mock.patch.object(cli, "main", fake_main):
            code = gui.run_gui([])
        self.assertEqual(code, 0)
        self.assertTrue(any("could not start" in line for line in said), said)
        self.assertIn("Starting CLI mode...", said)
        self.assertEqual(called, [[]])


@unittest.skipUnless(has_display() and gui_app.tk is not None,
                     "no display or no tkinter")
class DisplayTests(TempDataMixin, unittest.TestCase):
    def test_window_builds_and_closes(self):
        root = gui_app.tk.Tk()
        root.withdraw()
        app = gui_app.WaveApp(root, store.default_data())
        self.assertFalse(app._closed)
        app._close()
        self.assertTrue(app._closed)


if __name__ == "__main__":
    unittest.main()
