"""Tests for Phase 20: JARVIS look (black + orange glow), Home/Chat/Dashboard.

Display-free model tests. Real window drawing needs a desktop display; one
optional GUI smoke test runs only when a display and tkinter exist.
"""

import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from wave import (  # noqa: E402
    cli, config, gui_app, gui_core, risk, store, voice,
)


def _has_display():
    return gui_app.tk is not None and bool(
        __import__("os").environ.get("DISPLAY") or
        __import__("os").environ.get("WAYLAND_DISPLAY") or
        sys.platform.startswith("win") or sys.platform == "darwin")


class Phase20Tests(unittest.TestCase):
    def setUp(self):
        self.temp = Path(tempfile.mkdtemp(prefix="wave20-"))
        self._saved = (config.DATA_DIR, config.VOICE_FILE, config.LOG_FILE,
                       config.PC_CONTROL_FILE)
        config.DATA_DIR = self.temp
        config.VOICE_FILE = self.temp / "voice.json"
        config.LOG_FILE = self.temp / "actions.log"
        config.PC_CONTROL_FILE = self.temp / "pc_control.json"
        risk.set_approver(None)
        risk.reset_session()

    def tearDown(self):
        risk.set_approver(None)
        risk.reset_session()
        (config.DATA_DIR, config.VOICE_FILE, config.LOG_FILE,
         config.PC_CONTROL_FILE) = self._saved

    def test_version_banner_and_theme_constants(self):
        self.assertIn("1.23.0", config.APP_VERSION)
        self.assertIn("Phase 22", config.APP_VERSION)
        self.assertIn("phase 22", "\n".join(cli.BANNER_LINES))
        self.assertIn("phase 22", "\n".join(cli.PLAIN_BANNER_LINES))
        # Pure black background + orange/gold glow theme constants.
        self.assertEqual(gui_app.BG, "#000000")
        self.assertEqual(gui_app.BLACK, "#000000")
        self.assertEqual(gui_app.PANEL, "#080502")
        self.assertEqual(gui_app.ORANGE, "#ff8c1a")
        self.assertEqual(gui_app.GOLD, "#ffd27a")
        self.assertEqual(gui_app.CYAN, gui_app.ORANGE)
        self.assertEqual(gui_app.PURPLE, gui_app.GOLD)
        self.assertEqual(gui_core.JARVIS_THEME["bg"], "#000000")
        self.assertEqual(gui_core.JARVIS_THEME["orange"], "#ff8c1a")
        self.assertEqual(gui_core.JARVIS_THEME["gold"], "#ffd27a")
        self.assertIn("orange", gui_app.THEME)
        self.assertIn("gold", gui_app.THEME)

    def test_home_chat_dashboard_nav_model(self):
        panel = gui_core.JarvisPanel()
        items = panel.nav_items()
        self.assertEqual([item["id"] for item in items],
                         ["home", "chat", "dashboard"])
        self.assertEqual([item["label"] for item in items],
                         ["Home", "Chat", "Dashboard"])
        for item in items:
            self.assertTrue(item["icon"])
        self.assertTrue(items[0]["active"])
        self.assertEqual(panel.switch("chat"), "chat")
        self.assertEqual(panel.view, "chat")
        self.assertFalse(panel.nav_items()[0]["active"])
        self.assertTrue(panel.nav_items()[1]["active"])
        self.assertEqual(panel.switch("dashboard"), "dashboard")
        self.assertEqual(panel.switch("home"), "home")
        self.assertEqual(panel.switch("not-a-page"), "home")
        self.assertIn("Home", panel.summary())
        # Dashboard has every old feature tab and opens it in Chat.
        tabs = {tab["id"]: tab["label"] for tab in panel.quick_tabs()}
        for needed in ("voice", "signin", "osint", "inspect", "memory",
                       "checkpoints", "research", "pc", "gods"):
            self.assertIn(needed, tabs)
        self.assertEqual(panel.tile_target("voice"), ("chat", "voice"))
        self.assertEqual(panel.tile_target("gods"), ("chat", "gods"))
        self.assertEqual(panel.tile_target("nope"), ("chat", ""))
        # App exposes nav and tab switching hooks.
        for method in ("_build_top_nav", "_build_dashboard", "_switch_view",
                       "_open_tab", "_build_hero_text", "_draw_sphere",
                       "_tick", "_voice_state_text"):
            self.assertTrue(callable(getattr(gui_app.WaveApp, method, None)),
                            method)

    def test_voice_state_text_under_sphere(self):
        panel = gui_core.JarvisPanel()
        self.assertEqual(
            panel.voice_state_text({"enabled": True, "wake_enabled": False},
                                   listening=False),
            "Hello UD sir")
        self.assertEqual(
            panel.voice_state_text({"enabled": True, "wake_enabled": False},
                                   listening=True, dots=2),
            "Listening..")
        self.assertEqual(
            panel.voice_state_text({"enabled": True, "wake_enabled": True},
                                   listening=False),
            "Hey WAVE sun raha hoon")
        self.assertEqual(
            panel.voice_state_text({"enabled": True, "wake_enabled": True},
                                   listening=True, dots=3),
            "Listening...")
        self.assertEqual(
            panel.voice_state_text({"enabled": False}, listening=False),
            "Voice OFF")
        # Uses live voice settings when no dict is passed.
        voice.update_setting("wake_enabled", True)
        self.assertEqual(panel.voice_text(), "Hey WAVE sun raha hoon")
        voice.update_setting("wake_enabled", False)
        self.assertEqual(panel.voice_text(), "Hello UD sir")

    def test_old_routes_and_panel_models_still_work(self):
        # Every old slash/plain route still reaches the same command.
        cases = {
            "/help": ("command", "help"),
            "/settings": ("settings", ""),
            "/voice listen": ("command", "voice listen"),
            "/voice wake on": ("command", "voice wake on"),
            "/pc stop": ("command", "pc stop"),
            "/signin gmail": ("command", "web login gmail"),
            "/sites": ("command", "site"),
            "/sessions": ("command", "session"),
            "/web open https://example.com":
                ("command", "web open https://example.com"),
            "/godseye": ("command", "gods-eye"),
            "/act": ("command", "act"),
            "/memory": ("command", "memory"),
        }
        for line, expected in cases.items():
            self.assertEqual(gui_core.route(line), expected, line)
        self.assertEqual(gui_core.route("inspect /tmp/x"),
                         ("command", "inspect /tmp/x"))
        # Old panel models are unchanged.
        self.assertTrue(gui_core.VoicePanel().summary())
        self.assertIn("Sign-in cards",
                      gui_core.SignInPanel().summary())
        self.assertIn("JARVIS",
                      gui_core.JarvisPanel().summary())
        # Same CLI engine handles commands through the GUI model.
        engine = gui_core.GuiEngine(store.default_data(), "", ask=None)
        events = engine.run_sync("voice")
        replies = [item[1] for item in events if item[0] == "reply"]
        self.assertTrue(replies)
        self.assertIn("Voice settings", replies[-1])
        events = engine.run_sync("/settings")
        self.assertTrue(events and events[0][0] == "reply")
        self.assertIn("Version", events[0][1])
        self.assertIn("/voice listen", events[0][1])

    @unittest.skipUnless(_has_display(), "no display or no tkinter")
    def test_window_builds_with_jarvis_home(self):
        root = gui_app.tk.Tk()
        root.withdraw()
        app = gui_app.WaveApp(root, store.default_data())
        with mock.patch.object(gui_app.voice, "greet",
                               lambda: {"spoken": False}), \
                mock.patch.object(gui_app.voice, "set_wake_handler",
                                  lambda h: h), \
                mock.patch.object(gui_app.pc_control,
                                  "start_hotkey_listener",
                                  lambda *a, **k: False), \
                mock.patch.object(gui_app.pc_control,
                                  "stop_hotkey_listener", lambda: False):
            app._open_main("test-password")
        try:
            app.root.update_idletasks()
            self.assertEqual(app.current_view, "home")
            self.assertIn("home", app.nav_buttons)
            self.assertIn("chat", app.nav_buttons)
            self.assertIn("dashboard", app.nav_buttons)
            self.assertTrue(app._switch_view("dashboard") == "dashboard")
            self.assertEqual(app.current_view, "dashboard")
            app._switch_view("chat")
            self.assertEqual(app.current_view, "chat")
            self.assertIn("voice", app._tab_frames)
            self.assertIn("signin", app._tab_frames)
            app._open_tab("voice")
            self.assertEqual(app.current_view, "chat")
            app._switch_view("home")
            app._draw_sphere()
            self.assertTrue(app._sphere_ready)
            self.assertTrue(app._sphere_rings)
            self.assertTrue(app._sphere_rays)
            self.assertTrue(app._sphere_dots)
            self.assertTrue(app._sphere_particles)
            self.assertIsNotNone(app._sphere_core)
            self.assertTrue(app.hero_voice_label.cget("text"))
            self.assertEqual(app.hero_greeting_label.cget("text"),
                             "Hello UD sir")
            self.assertEqual(app.nav_buttons["home"].cget("bg"),
                             gui_app.ORANGE)
        finally:
            app._close()


if __name__ == "__main__":
    unittest.main()
