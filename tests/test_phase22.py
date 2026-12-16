"""Tests for Phase 22: mobile link live view (local LAN server + GUI panel).

All HTTP tests bind 127.0.0.1 with port 0. No real phone and no real LAN.
Phone commands use a fake/GUI engine callback; risky approval uses the same
risk.request path as the GUI.
"""

import contextlib
import io
import json
import socket
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from wave import (  # noqa: E402
    cli, config, gui_app, gui_core, mobile, risk, store,
)


def _free_port():
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


class Phase22Tests(unittest.TestCase):
    def setUp(self):
        self.temp = Path(tempfile.mkdtemp(prefix="wave22-"))
        self._saved = (
            config.DATA_DIR, config.MOBILE_FILE, config.LOG_FILE,
            config.USAGE_FILE, config.NOTIFY_FILE, config.PC_CONTROL_FILE,
            config.VOICE_FILE,
        )
        config.DATA_DIR = self.temp
        config.MOBILE_FILE = self.temp / "mobile.json"
        config.LOG_FILE = self.temp / "actions.log"
        config.USAGE_FILE = self.temp / "usage.json"
        config.NOTIFY_FILE = self.temp / "notify.json"
        config.PC_CONTROL_FILE = self.temp / "pc_control.json"
        config.VOICE_FILE = self.temp / "voice.json"
        mobile.reset_state()
        risk.set_approver(None)
        risk.reset_session()
        self.servers = []

    def tearDown(self):
        for server in self.servers:
            try:
                server.stop()
            except Exception:
                pass
        mobile.reset_state()
        risk.set_approver(None)
        risk.reset_session()
        (config.DATA_DIR, config.MOBILE_FILE, config.LOG_FILE,
         config.USAGE_FILE, config.NOTIFY_FILE, config.PC_CONTROL_FILE,
         config.VOICE_FILE) = self._saved

    # ----------------------------------------------------------- helpers
    def server(self, submit=None, port=0):
        server = mobile.MobileServer(
            host="127.0.0.1", port=port, submit=submit)
        self.servers.append(server)
        server.start()
        return server

    def http_get(self, port, path, token=None, raw_link=None):
        url = raw_link or "http://127.0.0.1:{0}{1}".format(port, path)
        if token is not None:
            url += ("&" if "?" in url else "?") + "token=" + token
        try:
            with urllib.request.urlopen(url, timeout=4) as response:
                return response.status, response.read().decode("utf-8"), \
                    dict(response.headers)
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read().decode("utf-8"), dict(exc.headers)

    def http_post(self, port, path, payload, token=None):
        url = "http://127.0.0.1:{0}{1}".format(port, path)
        if token is not None:
            url += "?token=" + token
        data = json.dumps(payload).encode("utf-8")
        request = urllib.request.Request(
            url, data=data, headers={"Content-Type": "application/json"},
            method="POST")
        try:
            with urllib.request.urlopen(request, timeout=4) as response:
                return response.status, response.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read().decode("utf-8")

    def state(self, server):
        code, body, _headers = self.http_get(
            server.port, "/api/state", server.token)
        self.assertEqual(code, 200)
        return json.loads(body)

    def cli_run(self, line):
        data = store.default_data()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = cli.handle(line, data)
        return out.getvalue(), code

    # ------------------------------------------------------------- tests
    def test_version_banner_routes_and_gui_hooks(self):
        self.assertIn("1.23.0", config.APP_VERSION)
        self.assertIn("Phase 22", config.APP_VERSION)
        self.assertIn("phase 22", "\n".join(cli.BANNER_LINES))
        self.assertIn("phase 22", "\n".join(cli.PLAIN_BANNER_LINES))
        self.assertIn("mobile", cli.COMMANDS)
        help_out = io.StringIO()
        with contextlib.redirect_stdout(help_out):
            cli.cmd_help("", store.default_data())
        self.assertIn("mobile", help_out.getvalue())
        # GUI slash route and tabs.
        self.assertEqual(gui_core.route("/mobile status"),
                         ("command", "mobile status"))
        self.assertEqual(gui_core.route("/mobile on"),
                         ("command", "mobile on"))
        tabs = [item["id"] for item in gui_core.JarvisPanel().quick_tabs()]
        self.assertIn("mobile", tabs)
        self.assertEqual(gui_core.JarvisPanel().tile_target("mobile"),
                         ("chat", "mobile"))
        panel = gui_core.MobilePanel()
        self.assertFalse(panel.state()["running"])
        self.assertEqual(panel.status_text(), "OFF")
        self.assertIn("MOBILE", panel.summary())
        self.assertIn("Port", panel.card_text())
        self.assertIn("/mobile on|off|status|port", gui_core.GuiEngine(
            store.default_data(), "").settings_text())
        for method in ("_build_mobile_panel", "_refresh_mobile_panel",
                       "_mobile_toggle", "_mobile_stop", "_mobile_copy_link",
                       "_mobile_set_port", "_mobile_poll_tick",
                       "_mobile_submit_from_phone"):
            self.assertTrue(hasattr(gui_app.WaveApp, method), method)

    def test_server_start_stop_auth_page_and_token_rotation(self):
        seen = []
        server = self.server(submit=lambda text: (seen.append(text), True)[1])
        self.assertTrue(server.running)
        self.assertTrue(server.token and len(server.token) >= 20)
        self.assertIn("?token=" + server.token, server.link())
        self.assertIn(":8080" if server.port == 8080 else
                      ":{0}".format(server.port), server.link())
        # No token / wrong token: no access to page or APIs.
        code, _body, _headers = self.http_get(server.port, "/")
        self.assertIn(code, (401, 403))
        code, _body, _headers = self.http_get(
            server.port, "/", "wrong-token")
        self.assertIn(code, (401, 403))
        code, _body, _headers = self.http_get(server.port, "/api/state")
        self.assertIn(code, (401, 403))
        code, _body, _headers = self.http_get(
            server.port, "/api/state", "wrong-token")
        self.assertIn(code, (401, 403))
        code, body = self.http_post(
            server.port, "/api/command", {"text": "version"}, "wrong-token")
        self.assertIn(code, (401, 403))
        self.assertEqual(seen, [])
        # Correct token gives the live JARVIS page and state.
        code, html, headers = self.http_get(
            server.port, "/", server.token)
        self.assertEqual(code, 200)
        for part in ("Hello UD sir", "#ff8c1a", "#000000", "<input",
                     "/api/command", "SpeechRecognition", "WAVE"):
            self.assertIn(part, html)
        self.assertIn("no-store", headers.get("Cache-Control", ""))
        code, body, _headers = self.http_get(
            server.port, "/api/state", server.token)
        self.assertEqual(code, 200)
        state = json.loads(body)
        self.assertEqual(state["greeting"], "Hello UD sir")
        self.assertTrue(state["phone_connected"])
        self.assertEqual(server.status_text(), "Phone juda hai")
        # Stop: server is really down and token is cleared.
        first_token = server.token
        server.stop()
        self.assertFalse(server.running)
        self.assertIsNone(server.token)
        with self.assertRaises(Exception):
            self.http_get(server.port, "/", raw_link=server.link() or
                          "http://127.0.0.1:{0}/?token={1}".format(
                              server.port, first_token))
        # New start gets a new random token; old token is rejected.
        server.start()
        self.assertNotEqual(server.token, first_token)
        code, _body, _headers = self.http_get(
            server.port, "/", first_token)
        self.assertEqual(code, 403)
        code, _body, _headers = self.http_get(
            server.port, "/", server.token)
        self.assertEqual(code, 200)

    def test_phone_command_reaches_engine_reply_returns_and_secrets_hidden(self):
        data = store.default_data()
        engine = gui_core.GuiEngine(data, "", ask=lambda _p, _s: "")
        holder = {}

        def submit(text):
            def work():
                try:
                    for event in engine.run_sync(text):
                        if event[0] == "user":
                            holder["srv"].publish_user(
                                event[1], source="gui")
                        elif event[0] == "reply":
                            holder["srv"].publish_reply(event[1])
                except Exception as exc:
                    holder["srv"].publish_system("engine fail: {0}".format(exc))

            threading.Thread(target=work, daemon=True).start()
            return True

        server = self.server(submit=submit)
        holder["srv"] = server
        # Phone sends a command; the same GUI engine runs it and reply returns.
        code, body = self.http_post(
            server.port, "/api/command", {"text": "version"}, server.token)
        self.assertEqual(code, 200)
        self.assertTrue(json.loads(body)["ok"])
        state = None
        deadline = time.time() + 4
        while time.time() < deadline:
            state = self.state(server)
            if any(m["role"] == "assistant" and "1.23.0" in m["text"]
                   for m in state["messages"]):
                break
            time.sleep(0.03)
        self.assertIsNotNone(state)
        self.assertTrue(any(
            m["role"] == "assistant" and "WAVE version" in m["text"]
            and "1.23.0" in m["text"] for m in state["messages"]))
        users = [m for m in state["messages"] if m["role"] == "user"]
        self.assertEqual(len(users), 1)
        self.assertEqual(users[0]["text"], "version")
        self.assertEqual(state["command_text"], "version")
        self.assertTrue(state["phone_connected"])
        # Empty command is refused cleanly.
        code, body = self.http_post(
            server.port, "/api/command", {"text": "   "}, server.token)
        self.assertEqual(code, 400)
        self.assertFalse(json.loads(body)["ok"])
        # Secret-like phone command is refused and never stored/sent.
        code, body = self.http_post(
            server.port, "/api/command",
            {"text": "clip set password hunter2"}, server.token)
        self.assertEqual(code, 400)
        self.assertIn("Refused", json.loads(body)["error"])
        raw_state = json.dumps(self.state(server))
        self.assertNotIn("hunter2", raw_state)
        self.assertNotIn("clip set password", raw_state)
        # Secret-like reply or GUI text is redacted before the phone page.
        server.publish_reply("api_key: hunter2-secret")
        server.publish_user("my password is hunter2", source="gui")
        raw_state = json.dumps(self.state(server))
        self.assertNotIn("hunter2", raw_state)
        self.assertIn("redacted", raw_state)
        # Token and command text are not in actions.log.
        log_text = config.LOG_FILE.read_text(encoding="utf-8") \
            if config.LOG_FILE.exists() else ""
        self.assertNotIn(server.token, log_text)
        self.assertNotIn("hunter2", log_text)
        self.assertNotIn("clip set password", log_text)

    def test_risky_phone_command_approval_shows_on_pc_gui(self):
        data = store.default_data()
        engine = gui_core.GuiEngine(
            data, "", ask=lambda _p, _s: "", interactive=True)
        try:
            server = self.server(submit=lambda text: engine.submit(text))
            seen_risks = []
            done = threading.Event()

            def pump():
                deadline = time.time() + 6
                while time.time() < deadline and not done.is_set():
                    for event in engine.poll():
                        kind = event[0]
                        if kind == "user":
                            server.publish_user(event[1], source="gui")
                        elif kind == "reply":
                            server.publish_reply(event[1])
                            done.set()
                        elif kind == "risk":
                            warning, box = event[1], event[2]
                            seen_risks.append(warning)
                            server.publish_pending(
                                "PC par approval wait kar raha hai")
                            box.put("no")  # PC GUI has not approved.
                            server.clear_pending()
                            server.publish_system(
                                "PC par approval: Cancelled. Kuch nahi badla.")
                    time.sleep(0.02)

            pump_thread = threading.Thread(target=pump, daemon=True)
            pump_thread.start()
            code, body = self.http_post(
                server.port, "/api/command",
                {"text": "pc power shutdown"}, server.token)
            self.assertEqual(code, 200)
            self.assertTrue(done.wait(6))
            pump_thread.join(timeout=1)
            self.assertEqual(len(seen_risks), 1)
            warning = seen_risks[0]
            self.assertEqual(warning.get("category"), "shutdown")
            self.assertTrue(warning.get("always_confirm"))
            self.assertIn("risk", str(warning.get("title") or
                                       warning.get("action") or "").lower())
            state = self.state(server)
            all_text = "\n".join(m["text"] for m in state["messages"])
            self.assertNotIn("shutdown /s", all_text)
            self.assertRegex(all_text, "Cancel|nahi")
            self.assertIn("PC par approval: Cancelled", all_text)
        finally:
            engine.stop()
            risk.set_approver(None)
            risk.reset_session()

    def test_cli_on_off_port_status_and_usage_logs(self):
        port = _free_port()
        with mock.patch.object(mobile, "lan_ip", return_value="127.0.0.1"):
            out, code = self.cli_run("mobile port {0}".format(port))
            self.assertEqual(code, 0)
            self.assertIn(str(port), out)
            saved = json.loads(config.MOBILE_FILE.read_text(encoding="utf-8"))
            self.assertEqual(saved["port"], port)
            self.assertEqual(mobile.load_settings()["port"], port)
            out, code = self.cli_run("mobile on")
            self.assertEqual(code, 0)
            self.assertIn("Mobile link ON", out)
            self.assertIn("127.0.0.1", out)
            first = mobile.status()
            self.assertTrue(first["running"])
            self.assertEqual(first["port"], port)
            self.assertTrue(first["token"])
            self.assertIn("?token=" + first["token"], first["link"])
            # Server is reachable with the token, not without it.
            code, html, _headers = self.http_get(port, "/", first["token"])
            self.assertEqual(code, 200)
            self.assertIn("Hello UD sir", html)
            code, _body, _headers = self.http_get(port, "/")
            self.assertIn(code, (401, 403))
            # Phone command through CLI server runs cli.handle and replies.
            code, body = self.http_post(
                port, "/api/command", {"text": "version"}, first["token"])
            self.assertEqual(code, 200)
            deadline = time.time() + 4
            state = None
            while time.time() < deadline:
                state = self.state(mobile.get_server())
                if any(m["role"] == "assistant" for m in state["messages"]):
                    break
                time.sleep(0.03)
            self.assertTrue(any(
                m["role"] == "assistant" and "WAVE version" in m["text"]
                for m in state["messages"]))
            # On again => new random token.
            out, code = self.cli_run("mobile on")
            second = mobile.status()
            self.assertEqual(code, 0)
            self.assertNotEqual(second["token"], first["token"])
            out, code = self.cli_run("mobile status")
            self.assertEqual(code, 0)
            self.assertIn("Mobile link: ON", out)
            self.assertIn(second["link"], out)
            # Off stops the server.
            out, code = self.cli_run("mobile off")
            self.assertEqual(code, 0)
            self.assertIn("OFF", out)
            self.assertFalse(mobile.server_running())
            self.assertFalse(mobile.status()["running"])
            with self.assertRaises(Exception):
                self.http_get(port, "/", raw_link=second["link"])
            log_text = config.LOG_FILE.read_text(encoding="utf-8") \
                if config.LOG_FILE.exists() else ""
            self.assertNotIn(first["token"], log_text)
            self.assertNotIn(second["token"], log_text)
            # Invalid port is refused and not saved.
            out, code = self.cli_run("mobile port 80")
            self.assertEqual(code, 1)
            self.assertEqual(mobile.load_settings()["port"], port)
            # CLI argv route also exists.
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = cli.run_argv(store.default_data(), ["mobile", "off"])
            self.assertEqual(code, 0)

    def test_gui_state_sync_panel_port_and_submit_hook(self):
        with mock.patch.object(mobile, "lan_ip", return_value="127.0.0.1"):
            received = []

            def submit(text):
                received.append(text)
                mobile.publish_reply("GUI jawab: " + text)
                return True

            panel = gui_core.MobilePanel()
            self.assertFalse(panel.state()["running"])
            info = mobile.start(port=0, host="127.0.0.1", submit=submit,
                                save=False)
            state = panel.state()
            self.assertTrue(state["running"])
            self.assertEqual(state["port"], info["port"])
            self.assertEqual(state["link"], info["link"])
            self.assertIn("ON", panel.status_text())
            self.assertIn(info["link"], panel.card_text())
            # Phone opens the page/polls => GUI panel shows phone connected.
            code, _html, _headers = self.http_get(
                info["port"], "/", info["token"])
            self.assertEqual(code, 200)
            self.state(mobile.get_server())
            self.assertEqual(panel.status_text(), "Phone juda hai")
            self.assertTrue(panel.state()["connected"])
            self.assertIn("Phone juda hai", panel.summary())
            # GUI user/reply events sync to phone state via publish helpers.
            mobile.publish_user("hello from GUI", source="gui")
            mobile.publish_reply("Hello UD sir, GUI reply")
            live = self.state(mobile.get_server())
            self.assertIn(("user", "hello from GUI"), [
                (m["role"], m["text"]) for m in live["messages"]])
            self.assertIn(("assistant", "Hello UD sir, GUI reply"), [
                (m["role"], m["text"]) for m in live["messages"]])
            mobile.set_voice("Listening..")
            self.assertEqual(self.state(mobile.get_server())["voice_text"],
                             "Listening..")
            # Phone command uses the same submit callback; reply comes back.
            code, _body = self.http_post(
                info["port"], "/api/command", {"text": "test command"},
                info["token"])
            self.assertEqual(code, 200)
            self.assertEqual(received, ["test command"])
            live = self.state(mobile.get_server())
            self.assertIn(("assistant", "GUI jawab: test command"), [
                (m["role"], m["text"]) for m in live["messages"]])
            # Port change while stopped is saved in data/mobile.json.
            mobile.stop(save=False)
            self.assertEqual(panel.status_text(), "OFF")
            new_port = _free_port()
            result = mobile.set_port(new_port)
            self.assertFalse(result["restarted"])
            saved = json.loads(config.MOBILE_FILE.read_text(encoding="utf-8"))
            self.assertEqual(saved["port"], new_port)
            self.assertEqual(mobile.load_settings()["port"], new_port)
            # Registered GUI submit hook is used when no submit is passed.
            registered = lambda text: (received.append("hook:" + text), True)[1]
            mobile.register_submit(registered)
            info2 = mobile.start(port=new_port, host="127.0.0.1",
                                 save=False)
            self.assertEqual(info2["port"], new_port)
            code, _body = self.http_post(
                info2["port"], "/api/command", {"text": "from phone"},
                info2["token"])
            self.assertEqual(code, 200)
            self.assertEqual(received[-1], "hook:from phone")
            mobile.unregister_submit(registered)
            mobile.stop()
            self.assertFalse(mobile.server_running())
            # GUI helper method passes phone commands to engine, rejects closed.
            class FakeEngine:
                def __init__(self):
                    self.sent = []

                def submit(self, text):
                    self.sent.append(text)
                    return True

            class FakeApp:
                _closed = False
                engine = FakeEngine()

            app = FakeApp()
            self.assertTrue(gui_app.WaveApp._mobile_submit_from_phone(
                app, "pc look"))
            self.assertEqual(app.engine.sent, ["pc look"])
            app._closed = True
            self.assertFalse(gui_app.WaveApp._mobile_submit_from_phone(
                app, "pc look"))
            app._closed = False
            app.engine = None
            self.assertFalse(gui_app.WaveApp._mobile_submit_from_phone(
                app, "pc look"))


if __name__ == "__main__":
    unittest.main()
