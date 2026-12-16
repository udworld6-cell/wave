"""Tests for Phase 17: PC control, Risk Warning, Emergency STOP, autostart.

No real mouse/keyboard input is simulated. A fake backend is injected.
No network call and no real startup entry in the user's home is touched.
"""

import contextlib
import io
import json
import os
import plistlib
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from wave import (  # noqa: E402
    cli, coder, config, gui_core, pc_control, providers, risk, store,
)
from wave.providers.anthropic import Anthropic  # noqa: E402
from wave.providers.gemini import Gemini  # noqa: E402
from wave.providers.openai import OpenAI  # noqa: E402


class FakeBackend(pc_control.Backend):
    name = "fake test backend"

    def __init__(self):
        self.calls = []
        self.windows = [
            {"id": "1", "title": "Notepad - notes.txt", "process": "notepad"},
            {"id": "2", "title": "Browser", "process": "chrome"},
        ]

    def move(self, x, y):
        self.calls.append(("move", x, y))

    def click(self, button="left", double=False):
        self.calls.append(("click", button, bool(double)))

    def scroll(self, amount):
        self.calls.append(("scroll", amount))

    def type_text(self, text):
        self.calls.append(("type", text))

    def hotkey(self, keys):
        self.calls.append(("hotkey", keys))

    def press(self, key):
        self.calls.append(("press", key))

    def screenshot(self, path):
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"\x89PNG\r\n\x1a\nfake-screen")
        self.calls.append(("screenshot", str(target)))

    def list_windows(self):
        self.calls.append(("windows",))
        return list(self.windows)

    def focus_window(self, needle):
        self.calls.append(("focus", needle))
        return {"title": needle}


class FakeVision:
    def __init__(self):
        self.seen = []

    def chat_image(self, text, image_data_url, system=None):
        self.seen.append((text, image_data_url, system))
        return "Screen par Notepad khula hai, UD sir."


class Phase17Tests(unittest.TestCase):
    def setUp(self):
        self.temp = Path(tempfile.mkdtemp(prefix="wave17-"))
        self._saved = (
            config.DATA_DIR, config.PC_CONTROL_FILE, config.SCREENSHOT_DIR,
            config.LOG_FILE,
        )
        config.DATA_DIR = self.temp
        config.PC_CONTROL_FILE = self.temp / "pc_control.json"
        config.SCREENSHOT_DIR = self.temp / "screenshots"
        config.LOG_FILE = self.temp / "actions.log"
        pc_control.reset_backend()
        self.backend = FakeBackend()
        pc_control.set_backend(self.backend)
        pc_control.reset_stop()
        pc_control.stop_hotkey_listener()
        pc_control.set_key_probe(None)
        pc_control.set_install_runner(None)
        pc_control.set_power_runner(None)
        risk.set_approver(None)
        risk.reset_session()
        coder.reset(self.temp)

    def tearDown(self):
        pc_control.reset_stop()
        pc_control.stop_hotkey_listener()
        pc_control.set_key_probe(None)
        risk.set_approver(None)
        risk.reset_session()
        pc_control.reset_backend()
        (config.DATA_DIR, config.PC_CONTROL_FILE, config.SCREENSHOT_DIR,
         config.LOG_FILE) = self._saved

    def cli_run(self, line):
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = cli.handle(line, store.default_data())
        return buffer.getvalue(), code

    def test_version_banner_and_settings_defaults(self):
        self.assertIn("1.23.0", config.APP_VERSION)
        self.assertIn("Phase 22", config.APP_VERSION)
        self.assertIn("phase 22", "\n".join(cli.BANNER_LINES))
        self.assertIn("phase 22", "\n".join(cli.PLAIN_BANNER_LINES))
        settings = pc_control.load_settings()
        self.assertTrue(settings["enabled"])
        self.assertTrue(settings["approval_each_action"])
        self.assertEqual(settings["stop_hotkey"], "Ctrl+Alt+W")
        self.assertTrue(settings["hotkey_enabled"])
        self.assertFalse(settings["autostart"])
        # Default is OFF and no startup entry exists without an explicit call.
        home = self.temp / "home-default"
        status = pc_control.autostart_status(platform="linux", home=home)
        self.assertFalse(status["enabled"])
        self.assertFalse(status["entry_exists"])
        self.assertFalse(Path(status["path"]).exists())
        summary = pc_control.settings_summary()
        for word in ("Enabled: ON", "Stop hotkey: Ctrl+Alt+W",
                     "Autostart: OFF", "Screenshots folder"):
            self.assertIn(word, summary)

    def test_mouse_tools_fake_backend_and_warning_fields(self):
        warnings = []
        risk.set_approver(lambda warning: warnings.append(warning) or "yes")
        self.assertIn("OK", pc_control.mouse_move(100, 200))
        self.assertIn("OK", pc_control.mouse_click("right"))
        self.assertIn("OK", pc_control.mouse_click("left", True))
        self.assertIn("OK", pc_control.mouse_scroll(-3))
        self.assertEqual(self.backend.calls, [
            ("move", 100, 200), ("click", "right", False),
            ("click", "left", True), ("scroll", -3)])
        self.assertEqual(len(warnings), 4)
        for warning in warnings:
            self.assertEqual(warning["kind"], "risk_warning")
            for key in ("what", "can_break", "how_back"):
                self.assertTrue(warning[key])
            text = risk.format_warning(warning)
            for label in ("RISK WARNING", "Kya karega:",
                          "Kya bigad sakta hai:", "Kaise wapas ho sakta hai:"):
                self.assertIn(label, text)
        # No means no action.
        self.backend.calls.clear()
        risk.set_approver(lambda _warning: "no")
        result = pc_control.mouse_move(1, 2)
        self.assertIn("Cancelled", result)
        self.assertEqual(self.backend.calls, [])

    def test_keyboard_window_and_screenshot_fake_backend(self):
        warnings = []
        risk.set_approver(lambda warning: warnings.append(warning) or "yes")
        self.assertIn("OK", pc_control.type_text("hello", window="Notepad"))
        self.assertIn("OK", pc_control.hotkey("ctrl+c"))
        self.assertIn("OK", pc_control.press("enter"))
        self.assertIn("Notepad", pc_control.list_windows())
        focus = pc_control.focus_window("Browser")
        self.assertIn("Browser", focus)
        self.assertEqual(self.backend.calls, [
            ("focus", "Notepad"), ("type", "hello"), ("hotkey", "ctrl+c"),
            ("press", "enter"), ("windows",), ("focus", "Browser")])
        self.assertEqual(len(warnings), 4)
        # Safe actions (screenshot, window list) need no risk approval.
        warnings.clear()
        text = pc_control.screenshot()
        self.assertIn("OK: screenshot save hua:", text)
        path = Path(text.split(": ", 2)[-1].strip())
        self.assertTrue(path.is_file())
        self.assertEqual(path.parent, self.temp / "screenshots")
        self.assertEqual(warnings, [])
        # Missing backend becomes a clean limitation, not a crash.
        class Missing(pc_control.Backend):
            name = "missing"

        pc_control.set_backend(Missing())
        result = pc_control.screenshot()
        self.assertIn("Error:", result)
        self.assertIn("Fix:", result)

    def test_risk_session_approval_but_delete_always_asks(self):
        answers = []
        categories = []

        def approver(warning):
            categories.append(warning["category"])
            return answers.pop(0)

        risk.set_approver(approver)
        answers[:] = [risk.SESSION_PHRASE]
        self.assertIn("OK", pc_control.mouse_move(5, 5))
        self.assertEqual(len(categories), 1)
        # Same type (mouse) is now allowed without asking again.
        self.assertIn("OK", pc_control.mouse_click("left"))
        self.assertEqual(len(categories), 1)
        self.assertIn("pc_mouse", risk.session_categories())
        # Delete always asks again even after a session phrase.
        answers[:] = [risk.SESSION_PHRASE, risk.SESSION_PHRASE]
        self.assertTrue(risk.confirm_preview(
            ["Delete: test.txt", "Trash me jayega"], category="delete",
            always_confirm=True))
        self.assertTrue(risk.confirm_preview(
            ["Delete: test.txt", "Trash me jayega"], category="delete",
            always_confirm=True))
        self.assertEqual(len(categories), 3)
        self.assertNotIn("delete", risk.session_categories())
        # No on delete does not run.
        risk.set_approver(lambda _warning: "no")
        self.backend.calls.clear()
        self.assertFalse(risk.confirm_preview(
            ["Delete: test.txt"], category="delete", always_confirm=True))
        self.assertEqual(self.backend.calls, [])

    def test_all_dangerous_categories_use_one_warning_format(self):
        cases = (
            ("delete", True), ("format", True), ("shutdown", True),
            ("registry", False), ("system_write", False),
            ("install", False), ("move", False), ("disk", False),
            ("network", False), ("admin", False), ("overwrite", False),
        )
        for category, always in cases:
            warning = risk.make_warning(
                category, "Kaam: " + category, "Kuch bigad sakta hai.",
                "Backup se wapas.", category=category)
            self.assertEqual(warning["always_confirm"], always)
            self.assertEqual(warning["category"], category)
            text = risk.format_warning(warning)
            self.assertIn("RISK WARNING, UD sir:", text)
            self.assertIn("Kya karega:", text)
            self.assertIn("Kya bigad sakta hai:", text)
            self.assertIn("Kaise wapas ho sakta hai:", text)
        # CLI text format + typed yes/no using builtins.input.
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer), \
                mock.patch("builtins.input", return_value="no"):
            self.assertFalse(risk.request(
                "delete", "File delete karega.", "File chali jayegi.",
                "Trash se wapas.", category="delete", always_confirm=True))
        out = buffer.getvalue()
        self.assertIn("RISK WARNING", out)
        self.assertIn("Cancel, UD sir", out)
        self.assertIn("yes/no", out)

    def test_power_and_install_always_warn(self):
        runs = []
        pc_control.set_power_runner(
            lambda command: runs.append(command) or mock.Mock(returncode=0))
        result = pc_control.power_action("shutdown", ask=lambda _w: "no")
        self.assertIn("Cancelled", result)
        self.assertEqual(runs, [])
        # Session phrase cannot skip shutdown; a later call asks again.
        calls = []
        risk.set_approver(
            lambda warning: calls.append(warning["category"]) or
            risk.SESSION_PHRASE)
        self.assertIn("OK", pc_control.power_action("shutdown"))
        self.assertIn("OK", pc_control.power_action("restart"))
        self.assertEqual(calls, ["shutdown", "shutdown"])
        self.assertEqual(len(runs), 2)
        self.assertNotIn("shutdown", risk.session_categories())
        # Install asks first too.
        installs = []
        pc_control.set_install_runner(
            lambda command: installs.append(command) or mock.Mock(returncode=0))
        self.assertIn("Cancelled", pc_control.install_helper(
            "pyautogui", ask=lambda _w: "no"))
        self.assertEqual(installs, [])
        self.assertIn("OK", pc_control.install_helper(
            "pyautogui", ask=lambda _w: "yes"))
        self.assertEqual(len(installs), 1)

    def test_emergency_stop_hotkey_and_resume(self):
        risk.set_approver(lambda _warning: "yes")
        pc_control.trigger_stop("test")
        self.assertTrue(pc_control.is_stopped())
        self.backend.calls.clear()
        result = pc_control.mouse_move(10, 20)
        self.assertIn("STOPPED", result)
        self.assertEqual(self.backend.calls, [])
        self.assertFalse(risk.request(
            "mouse", "x", "y", "z", category="pc_mouse", ask=lambda _w: "yes"))
        # Hotkey probe triggers the default Ctrl+Alt+W.
        pc_control.reset_stop()
        pc_control.set_key_probe(lambda: {"ctrl", "alt", "w"})
        self.assertTrue(pc_control.check_hotkey_once())
        self.assertTrue(pc_control.is_stopped())
        self.assertIn("Hotkey", pc_control.stop_reason())
        # Held key does not retrigger until released.
        pc_control.reset_stop()
        self.assertFalse(pc_control.check_hotkey_once())
        pc_control.set_key_probe(lambda: set())
        self.assertFalse(pc_control.check_hotkey_once())
        # Hotkey setting off means no stop.
        pc_control.reset_stop()
        pc_control.set_hotkey_enabled(False)
        pc_control.set_key_probe(lambda: {"ctrl", "alt", "w"})
        self.assertFalse(pc_control.check_hotkey_once())
        self.assertFalse(pc_control.is_stopped())
        pc_control.set_hotkey_enabled(True)
        ok, _message = pc_control.set_stop_hotkey("Ctrl+Shift+Q")
        self.assertTrue(ok)
        pc_control.set_key_probe(lambda: {"ctrl", "shift", "q"})
        self.assertTrue(pc_control.check_hotkey_once())
        pc_control.reset_stop()
        with self.assertRaises(ValueError):
            pc_control.parse_hotkey("ctrl+badkey")
        ok, _message = pc_control.set_stop_hotkey("ctrl+badkey")
        self.assertFalse(ok)

    def test_autostart_on_off_temp_home_all_platforms(self):
        home = self.temp / "home-linux"
        pc_control.update_setting("autostart", False)
        status = pc_control.set_autostart(
            True, platform="linux", home=home, app_dir=self.temp)
        self.assertTrue(status["enabled"])
        path = Path(status["path"])
        self.assertEqual(path, home / ".config" / "autostart" / "wave.desktop")
        self.assertTrue(path.is_file())
        text = path.read_text(encoding="utf-8")
        self.assertIn("[Desktop Entry]", text)
        self.assertIn("Exec=", text)
        self.assertIn("-m wave", text)
        self.assertTrue(pc_control.load_settings()["autostart"])
        off = pc_control.set_autostart(False, platform="linux", home=home)
        self.assertFalse(off["enabled"])
        self.assertFalse(path.exists())
        self.assertFalse(pc_control.load_settings()["autostart"])
        # macOS LaunchAgent.
        mac_home = self.temp / "home-mac"
        mac = pc_control.set_autostart(
            True, platform="macos", home=mac_home, app_dir=self.temp)
        mac_path = Path(mac["path"])
        self.assertTrue(mac_path.is_file())
        payload = plistlib.loads(mac_path.read_bytes())
        self.assertEqual(payload["Label"], "com.wave.agent")
        self.assertTrue(payload["RunAtLoad"])
        self.assertIn("-m", payload["ProgramArguments"])
        pc_control.set_autostart(False, platform="macos", home=mac_home)
        self.assertFalse(mac_path.exists())
        # Windows Startup folder entry.
        win_home = self.temp / "home-win"
        win = pc_control.set_autostart(
            True, platform="windows", home=win_home, app_dir=self.temp)
        win_path = Path(win["path"])
        self.assertTrue(win_path.is_file())
        self.assertIn("Startup", str(win_path))
        self.assertIn("WAVE.cmd", win_path.name)
        self.assertIn("-m wave", win_path.read_text(encoding="utf-8"))
        pc_control.set_autostart(False, platform="windows", home=win_home)
        self.assertFalse(win_path.exists())

    def test_vision_without_model_or_key_is_clean(self):
        result = pc_control.read_screen({})
        self.assertIn("AI provider aur model chahiye", result)
        self.assertIn("guess nahi", result)
        self.assertFalse(pc_control.supports_vision("openai", "gpt-3.5-turbo"))
        self.assertTrue(pc_control.supports_vision("openai", "gpt-4o-mini"))
        self.assertTrue(pc_control.supports_vision("gemini", "gemini-2.0-flash"))
        self.assertTrue(pc_control.supports_vision(
            "anthropic", "claude-3-5-sonnet-latest"))
        self.assertTrue(pc_control.supports_vision("ollama", "llava"))
        # Non-vision model: says so and makes no API call.
        result = pc_control.read_screen(
            {"ai": {"provider": "openai", "model": "gpt-3.5-turbo"}},
            image_path=self._png())
        self.assertIn("vision support nahi", result)
        # Vision provider receives a PNG data URL and its answer is returned.
        fake = FakeVision()
        image = self._png()
        answer = pc_control.read_screen(
            {"ai": {"provider": "openai", "model": "gpt-4o-mini"}},
            image_path=image, provider_obj=fake)
        self.assertIn("Screen par", answer)
        self.assertIn("Notepad", answer)
        self.assertEqual(len(fake.seen), 1)
        self.assertTrue(fake.seen[0][1].startswith("data:image/png;base64,"))
        self.assertIn("data", fake.seen[0][2].lower())

    def _png(self):
        path = self.temp / "shot.png"
        path.write_bytes(b"\x89PNG\r\n\x1a\nfake-png-bytes")
        return path

    def test_provider_wire_sends_images(self):
        image = "data:image/png;base64,AAAA"
        oai = OpenAI("key", "gpt-4o-mini")._wire(
            [{"role": "user", "content": "what is this?", "images": [image]}])
        self.assertEqual(oai[0]["content"][0]["type"], "text")
        self.assertEqual(oai[0]["content"][1]["type"], "image_url")
        self.assertEqual(oai[0]["content"][1]["image_url"]["url"], image)
        _system, contents = Gemini("key", "gemini-2.0-flash")._wire(
            [{"role": "user", "content": "what is this?", "images": [image]}])
        parts = contents[0]["parts"]
        self.assertEqual(parts[0]["inline_data"]["mime_type"], "image/png")
        self.assertEqual(parts[0]["inline_data"]["data"], "AAAA")
        _system, turns = Anthropic("key", "claude-3-5-sonnet-latest")._wire(
            [{"role": "user", "content": "what is this?", "images": [image]}])
        blocks = turns[0]["content"]
        self.assertEqual(blocks[0]["type"], "image")
        self.assertEqual(blocks[0]["source"]["media_type"], "image/png")
        self.assertEqual(blocks[0]["source"]["data"], "AAAA")

    def test_cli_routes_pc_and_autostart(self):
        out, code = self.cli_run("pc")
        self.assertEqual(code, 0)
        for word in ("PC control settings", "Stop hotkey", "Autostart: OFF",
                     "pc move X Y", "pc look"):
            self.assertIn(word, out)
        # Click with no -> no backend action.
        self.backend.calls.clear()
        with mock.patch("builtins.input", return_value="no"):
            out, code = self.cli_run("pc click left")
        self.assertEqual(code, 0)
        self.assertIn("Cancel", out)
        self.assertEqual(self.backend.calls, [])
        # Move with yes -> backend action.
        with mock.patch("builtins.input", return_value="yes"):
            out, code = self.cli_run("pc move 11 22")
        self.assertIn("OK", out)
        self.assertEqual(self.backend.calls, [("move", 11, 22)])
        # Session approval: next same type does not ask.
        risk.set_approver(lambda _warning: risk.SESSION_PHRASE)
        out, code = self.cli_run("pc click right")
        self.assertIn("OK", out)
        self.assertEqual(self.backend.calls[-1], ("click", "right", False))
        out, code = self.cli_run("pc session")
        self.assertEqual(code, 0)
        self.assertIn("pc_mouse", out)
        out, code = self.cli_run("pc session reset")
        self.assertIn("clear", out.lower())
        # Screenshot and window list are safe (no warning).
        risk.set_approver(lambda _w: "no")
        out, code = self.cli_run("pc screenshot")
        self.assertEqual(code, 0)
        self.assertIn("OK: screenshot save hua:", out)
        out, code = self.cli_run("pc windows")
        self.assertEqual(code, 0)
        self.assertIn("Notepad", out)
        # Vision no model guidance.
        out, code = self.cli_run("pc look")
        self.assertEqual(code, 0)
        self.assertIn("AI provider aur model chahiye", out)
        # Emergency stop and resume.
        out, code = self.cli_run("pc stop")
        self.assertIn("EMERGENCY STOP ON", out)
        self.assertTrue(pc_control.is_stopped())
        with mock.patch("builtins.input", return_value="yes"):
            out, code = self.cli_run("pc move 1 2")
        self.assertIn("STOPPED", out)
        out, code = self.cli_run("pc resume")
        self.assertIn("clear", out.lower())
        self.assertFalse(pc_control.is_stopped())
        # Hotkey setting.
        out, code = self.cli_run("pc stop-hotkey Ctrl+Shift+X")
        self.assertIn("Ctrl+Shift+X", out)
        out, code = self.cli_run("pc stop-hotkey status")
        self.assertIn("Ctrl+Shift+X", out)
        # Autostart command writes/removes entry in a temp HOME only.
        home = self.temp / "cli-home"
        with mock.patch.dict(os.environ, {"HOME": str(home)}):
            out, code = self.cli_run("autostart status")
            self.assertEqual(code, 0)
            self.assertIn("Auto-start: OFF", out)
            out, code = self.cli_run("autostart on")
            self.assertEqual(code, 0)
            entry = home / ".config" / "autostart" / "wave.desktop"
            self.assertTrue(entry.is_file())
            self.assertIn("startup entry", out.lower())
            out, code = self.cli_run("autostart off")
            self.assertEqual(code, 0)
            self.assertFalse(entry.exists())
            self.assertIn("entry hati", out.lower())

    def test_tool_dispatch_and_gui_routes(self):
        # Tool loop dispatch (same engine as CLI).
        coder.set_mode("act")
        risk.set_approver(lambda _warning: "yes")
        self.backend.calls.clear()
        result = pc_control.dispatch(
            "pc_mouse_move", {"x": 7, "y": 8}, "move mouse")
        self.assertIn("OK", result)
        self.assertEqual(self.backend.calls, [("move", 7, 8)])
        names = {spec["function"]["name"] for spec in pc_control.TOOL_SPECS}
        for needed in ("pc_mouse_move", "pc_mouse_click", "pc_mouse_scroll",
                       "pc_type_text", "pc_hotkey", "pc_key_press",
                       "pc_screenshot", "pc_list_windows", "pc_focus_window",
                       "pc_read_screen"):
            self.assertIn(needed, names)
        # GUI routes.
        self.assertEqual(gui_core.route("/pc click"),
                         ("command", "pc click"))
        self.assertEqual(gui_core.route("/autostart on"),
                         ("command", "autostart on"))
        self.assertEqual(gui_core.route("/stop"), ("command", "pc stop"))
        self.assertEqual(gui_core.route("/resume"),
                         ("command", "pc resume"))
        self.assertEqual(gui_core.route("pc look"),
                         ("command", "pc look"))
        self.assertEqual(gui_core.route("autostart status"),
                         ("command", "autostart status"))
        # Interactive GUI engine emits a risk event and uses the answer.
        pc_control.reset_stop()
        risk.set_approver(None)
        risk.reset_session()
        engine = gui_core.GuiEngine(
            store.default_data(), "pass1234", ask=lambda _p, _s: "yes",
            interactive=True)
        try:
            self.backend.calls.clear()
            self.assertTrue(engine.submit("pc move 9 10"))
            risk_event = None
            for _ in range(80):
                for event in engine.poll():
                    if event[0] == "risk":
                        risk_event = event
                    if event[0] == "reply":
                        self._saw_reply = event[1]
                if risk_event is not None:
                    break
                engine.wait(0.05)
                import time
                time.sleep(0.02)
            self.assertIsNotNone(risk_event)
            warning, box = risk_event[1], risk_event[2]
            self.assertEqual(warning["category"], "pc_mouse")
            self.assertIn("Kya karega:", risk.format_warning(warning))
            box.put("yes")
            engine.wait(5)
            replies = [event[1] for event in engine.poll()
                       if event[0] == "reply"]
            self.assertTrue(any("OK: mouse" in reply for reply in replies),
                            replies)
            self.assertEqual(self.backend.calls, [("move", 9, 10)])
        finally:
            engine.stop()


if __name__ == "__main__":
    unittest.main()
