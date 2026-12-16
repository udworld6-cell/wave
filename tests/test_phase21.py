"""Tests for Phase 21: clipboard, notifications, usage tracker, multi-agent.

All backends are fake/local; no real clipboard, no PC notification, no
network, no real model calls.
"""

import contextlib
import io
import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from wave import (  # noqa: E402
    agent, agents, cli, clipboard, coder, config, gui_core, notify,
    pc_control, providers, risk, store, usage,
)
from wave.providers.openai import OpenAI  # noqa: E402


class FakeClipboard:
    name = "fake clipboard"

    def __init__(self, available=True, value=""):
        self.is_available = available
        self.value = value
        self.calls = []

    def available(self):
        if self.is_available:
            return True, "ready"
        return False, "fake clipboard nahi hai"

    def get(self):
        self.calls.append(("get",))
        return self.value

    def set(self, text):
        self.calls.append(("set", text))
        self.value = text
        return True


class FakeNotify:
    name = "fake notify"

    def __init__(self, available=True):
        self.is_available = available
        self.sent = []

    def available(self):
        if self.is_available:
            return True, "ready"
        return False, "fake notify nahi hai"

    def notify(self, title, text):
        self.sent.append((title, text))
        return True, "sent"


class Phase21Tests(unittest.TestCase):
    def setUp(self):
        self.temp = Path(tempfile.mkdtemp(prefix="wave21-"))
        self._saved = (
            config.DATA_DIR, config.NOTIFY_FILE, config.USAGE_FILE,
            config.LOG_FILE, config.PC_CONTROL_FILE, config.VOICE_FILE,
        )
        config.DATA_DIR = self.temp
        config.NOTIFY_FILE = self.temp / "notify.json"
        config.USAGE_FILE = self.temp / "usage.json"
        config.LOG_FILE = self.temp / "actions.log"
        config.PC_CONTROL_FILE = self.temp / "pc_control.json"
        config.VOICE_FILE = self.temp / "voice.json"
        self.clip = FakeClipboard()
        clipboard.set_backend(self.clip)
        self.notifier = FakeNotify()
        notify.set_backend(self.notifier)
        notify.set_listener(None)
        agents.clear_status()
        agents.set_listener(None)
        usage.reset()
        risk.set_approver(None)
        risk.reset_session()
        pc_control.reset_stop()
        coder.reset(self.temp)

    def tearDown(self):
        clipboard.reset_backend()
        notify.reset_backend()
        notify.set_listener(None)
        agents.set_listener(None)
        agents.clear_status()
        agents.clear_context()
        risk.set_approver(None)
        risk.reset_session()
        pc_control.reset_stop()
        (config.DATA_DIR, config.NOTIFY_FILE, config.USAGE_FILE,
         config.LOG_FILE, config.PC_CONTROL_FILE,
         config.VOICE_FILE) = self._saved

    def cli_run(self, line, data=None):
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = cli.handle(line, data if data is not None
                              else store.default_data())
        return buffer.getvalue(), code

    def log_text(self):
        try:
            return config.LOG_FILE.read_text(encoding="utf-8")
        except OSError:
            return ""

    def test_version_banner(self):
        self.assertIn("1.23.0", config.APP_VERSION)
        self.assertIn("Phase 22", config.APP_VERSION)
        self.assertIn("phase 22", "\n".join(cli.BANNER_LINES))
        self.assertIn("phase 22", "\n".join(cli.PLAIN_BANNER_LINES))
        out, code = self.cli_run("help")
        for word in ("clip", "notify", "usage", "agents"):
            self.assertIn(word, out)

    def test_clipboard_get_set_and_logs_only_length(self):
        secret_text = "Hello UD sir, this is clipboard text"
        out, code = self.cli_run("clip set " + secret_text)
        self.assertEqual(code, 0)
        self.assertEqual(self.clip.value, secret_text)
        self.assertIn("character set", out)
        self.assertIn("log me nahi", out)
        self.assertNotIn(secret_text, out)
        self.assertNotIn(secret_text, self.log_text())
        self.assertIn("chars=", self.log_text())
        # get returns the text to UD sir, but logs only its length.
        out, code = self.cli_run("clip get")
        self.assertEqual(code, 0)
        self.assertIn(secret_text, out)
        self.assertIn("chars", out)
        self.assertNotIn(secret_text, self.log_text())
        # Empty clipboard is clean.
        self.clip.value = ""
        out, code = self.cli_run("clip get")
        self.assertEqual(code, 0)
        self.assertIn("khali", out)
        # Secret-like text is refused on set (fake value stays unchanged).
        self.clip.value = "old-safe"
        for secret in ("mera password: hunter2", "sk-abcdefghijklmnopqrstuvwxyz123456",
                       "OTP 123456", "api_key=mysecretvalue"):
            out, code = self.cli_run("clip set " + secret)
            self.assertEqual(code, 1, secret)
            self.assertIn("Refused", out)
            self.assertNotIn(secret, self.log_text())
            self.assertEqual(self.clip.value, "old-safe")
        # Secret-like clipboard is refused on get too (not printed/logged).
        self.clip.value = "Bearer abcdefghijklmnopqrstuvwxyz"
        out, code = self.cli_run("clip get")
        self.assertEqual(code, 1)
        self.assertIn("Refused", out)
        self.assertNotIn("abcdefghijklmnopqrstuvwxyz", out)
        self.assertNotIn("abcdefghijklmnopqrstuvwxyz", self.log_text())
        # Missing backend: clean message + fix, no crash.
        clipboard.set_backend(FakeClipboard(available=False))
        out, code = self.cli_run("clip set normal text")
        self.assertEqual(code, 1)
        self.assertIn("fake clipboard nahi hai", out)
        self.assertIn("Fix:", out)
        # Clipboard text is data, not a command: nothing runs automatically.
        clipboard.set_backend(self.clip)
        self.clip.value = "version"
        out, code = self.cli_run("clip get")
        self.assertIn("version", out)
        self.assertNotIn("WAVE version", out)
        # GUI route + slash command works through the same engine.
        self.assertEqual(gui_core.route("/clip get"), ("command", "clip get"))
        engine = gui_core.GuiEngine(store.default_data(), "", ask=None)
        events = engine.run_sync("clip set GUI copied text")
        replies = [item[1] for item in events if item[0] == "reply"]
        self.assertTrue(any("character set" in reply for reply in replies))
        self.assertEqual(self.clip.value, "GUI copied text")

    def test_notification_route_settings_and_gui_listener(self):
        # Manual notify works; text not in logs.
        text = "Kaam poora hua UD sir"
        out, code = self.cli_run("notify " + text)
        self.assertEqual(code, 0)
        self.assertIn("OK: notification", out)
        self.assertEqual(len(self.notifier.sent), 1)
        self.assertEqual(self.notifier.sent[0][1], text)
        self.assertNotIn(text, self.log_text())
        # Auto long-task notification default OFF.
        self.assertFalse(notify.load_settings()["enabled"])
        self.notifier.sent.clear()
        result = notify.notify_on_long_task(100, "agents")
        self.assertFalse(result["sent"])
        self.assertEqual(self.notifier.sent, [])
        out, code = self.cli_run("notify")
        self.assertIn("OFF", out)
        out, code = self.cli_run("notify on")
        self.assertTrue(notify.load_settings()["enabled"])
        saved = json.loads(config.NOTIFY_FILE.read_text(encoding="utf-8"))
        self.assertTrue(saved["enabled"])
        # ON + long enough -> small notification; short -> nothing.
        result = notify.notify_on_long_task(100, "agents")
        self.assertTrue(result["sent"])
        self.assertIn("poora hua", self.notifier.sent[-1][1])
        self.notifier.sent.clear()
        self.assertFalse(notify.notify_on_long_task(1, "quick")["sent"])
        self.assertEqual(self.notifier.sent, [])
        out, code = self.cli_run("notify off")
        self.assertFalse(notify.load_settings()["enabled"])
        # Secret is refused in notification.
        self.notifier.sent.clear()
        secret = "password: hunter2"
        out, code = self.cli_run("notify " + secret)
        self.assertEqual(code, 1)
        self.assertIn("Refused", out)
        self.assertEqual(self.notifier.sent, [])
        self.assertNotIn("hunter2", out)
        self.assertNotIn("hunter2", self.log_text())
        # Missing backend -> clean message.
        notify.set_backend(FakeNotify(available=False))
        out, code = self.cli_run("notify hello")
        self.assertEqual(code, 1)
        self.assertIn("fake notify nahi hai", out)
        # Listener (GUI banner bridge) receives the notification entry.
        notify.set_backend(self.notifier)
        seen = []
        notify.add_listener(lambda entry: seen.append(entry))
        notify.notify("GUI banner test", title="WAVE")
        self.assertTrue(seen)
        self.assertEqual(seen[-1]["text"], "GUI banner test")
        self.assertEqual(gui_core.route("/notify hi"),
                         ("command", "notify hi"))
        self.assertEqual(gui_core.route("/notify status"),
                         ("command", "notify status"))
        # GUI app has a notification banner method.
        for method in ("_show_notification", "_hide_notification",
                       "_notify_from_thread"):
            self.assertTrue(callable(getattr(
                __import__("wave.gui_app", fromlist=["WaveApp"]).WaveApp,
                method, None)), method)

    def test_usage_record_today_reset_and_known_unknown_cost(self):
        out, code = self.cli_run("usage reset")
        self.assertEqual(code, 0)
        out, code = self.cli_run("usage today")
        self.assertEqual(code, 0)
        self.assertIn("commands 0", out)
        self.assertIn("tokens 0", out)
        # Commands are recorded; `usage` commands themselves are not counted.
        self.cli_run("clip set usage test text")
        bucket = usage.today()
        self.assertEqual(bucket["commands"], 1)
        self.assertEqual(bucket["tokens"], 0)
        out, code = self.cli_run("usage today")
        self.assertIn("commands 1", out)
        self.assertEqual(usage.today()["commands"], 1)
        # Known model rate: tokens + cost estimates recorded locally.
        usage.record_llm("openai", "gpt-4o-mini", input_tokens=1000,
                         output_tokens=500)
        bucket = usage.today()
        self.assertEqual(bucket["calls"], 1)
        self.assertEqual(bucket["tokens"], 1500)
        self.assertEqual(bucket["input_tokens"], 1000)
        self.assertEqual(bucket["output_tokens"], 500)
        self.assertAlmostEqual(bucket["cost_usd"], 0.00045, places=6)
        self.assertEqual(bucket["priced_calls"], 1)
        self.assertEqual(bucket["unpriced_calls"], 0)
        # Unknown model rate: tokens + calls, no invented cost.
        usage.record_llm("unknown", "my-local-model", input_tokens=100,
                         output_tokens=50)
        bucket = usage.today()
        self.assertEqual(bucket["calls"], 2)
        self.assertEqual(bucket["tokens"], 1650)
        self.assertEqual(bucket["unpriced_calls"], 1)
        out, code = self.cli_run("usage")
        self.assertIn("tokens 1650", out)
        self.assertIn("kharch $", out)
        self.assertIn("rate unknown", out)
        self.assertIn("Model", out)
        # Provider response usage fields (OpenAI / Anthropic / Gemini style).
        before = usage.today()["tokens"]
        usage.record_provider_response(
            "openai", "gpt-4o-mini",
            {"usage": {"prompt_tokens": 10, "completion_tokens": 5,
                       "total_tokens": 15}})
        usage.record_provider_response(
            "anthropic", "claude-3-5-haiku",
            {"usage": {"input_tokens": 20, "output_tokens": 10}})
        usage.record_provider_response(
            "gemini", "gemini-2.0-flash",
            {"usageMetadata": {"promptTokenCount": 7,
                               "candidatesTokenCount": 3,
                               "totalTokenCount": 10}})
        self.assertEqual(usage.today()["tokens"], before + 55)
        self.assertEqual(usage.today()["calls"], 5)
        # Provider._post hook records tokens from a real response JSON.
        class FakeReply:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return json.dumps({
                    "choices": [{"message": {"content": "OK"}}],
                    "usage": {"prompt_tokens": 30, "completion_tokens": 10,
                              "total_tokens": 40},
                }).encode("utf-8")

        before_tokens = usage.today()["tokens"]
        with mock.patch("urllib.request.urlopen", return_value=FakeReply()):
            OpenAI("test-key", "gpt-4o-mini").chat(
                [{"role": "user", "content": "hi"}])
        self.assertEqual(usage.today()["tokens"], before_tokens + 40)
        # usage.json file is local in temp DATA_DIR; reset clears it.
        self.assertTrue(config.USAGE_FILE.is_file())
        saved = json.loads(config.USAGE_FILE.read_text(encoding="utf-8"))
        self.assertIn("days", saved)
        out, code = self.cli_run("usage reset")
        self.assertEqual(usage.today()["commands"], 0)
        self.assertEqual(usage.today()["tokens"], 0)
        self.assertEqual(usage.today()["calls"], 0)
        # GUI usage card + slash route.
        self.cli_run("clip set card text")
        usage.record_llm("openai", "gpt-4o-mini", 100, 50)
        card = gui_core.UsageCard()
        text = card.today_text()
        self.assertIn("USAGE", text)
        self.assertIn("tokens 150", text)
        self.assertIn("kharch $", text)
        self.assertIn("USAGE", card.total_text())
        self.assertEqual(gui_core.route("/usage today"),
                         ("command", "usage today"))
        engine = gui_core.GuiEngine(store.default_data(), "", ask=None)
        events = engine.run_sync("usage today")
        replies = [item[1] for item in events if item[0] == "reply"]
        self.assertTrue(any("Usage" in reply for reply in replies))
        self.assertTrue(callable(getattr(
            __import__("wave.gui_app", fromlist=["WaveApp"]).WaveApp,
            "_refresh_dashboard", None)))

    def test_multi_agent_split_parallel_failure_and_router(self):
        self.assertFalse(agents.is_big_task("delhi ka mausam kaisa hai"))
        big = ("1. HTML page banao\n2. CSS design karo\n"
               "3. JavaScript logic likho")
        self.assertTrue(agents.is_big_task(big))
        parts = agents.split_task(big)
        self.assertEqual(len(parts), 3)
        self.assertIn("HTML", parts[0])
        self.assertIn("JavaScript", parts[2])
        # At most 4 helpers, at least 2 for multi-part tasks.
        many = "\n".join("part {0} karo".format(i) for i in range(6))
        self.assertEqual(len(agents.split_task(many)), 4)
        self.assertEqual(len(agents.split_task("ek chhota kaam")), 1)
        # Small task -> single worker, called once, no helpers.
        seen_single = []

        def single_worker(part, index):
            seen_single.append((part, index))
            return "seedha jawab"

        result = agents.run_agents("chhota sawal", single_worker)
        self.assertEqual(result["mode"], "single")
        self.assertEqual(result["helper_count"], 1)
        self.assertEqual(result["answer"], "seedha jawab")
        self.assertEqual(len(seen_single), 1)
        # Parallel workers really run at the same time (barrier).
        barrier = threading.Barrier(2, timeout=3)

        def parallel_worker(part, index):
            barrier.wait()
            return "done: " + part

        result = agents.run_agents("pehla hissa banao\ndusra hissa banao",
                                   parallel_worker, force=True)
        self.assertEqual(result["mode"], "multi")
        self.assertEqual(result["helper_count"], 2)
        self.assertEqual(result["ok"], 2)
        self.assertEqual(result["failed"], 0)
        self.assertIn("done: pehla hissa banao", result["answer"])
        self.assertIn("done: dusra hissa banao", result["answer"])
        # One helper fails: other answers remain in the joined reply.
        def flaky_worker(part, index):
            if "CSS" in part or "2" in part:
                raise providers.ProviderError("rate limit 429")
            return "theek: " + part

        result = agents.run_agents(big, flaky_worker)
        self.assertEqual(result["mode"], "multi")
        self.assertEqual(result["ok"], 2)
        self.assertEqual(result["failed"], 1)
        self.assertIn("theek: HTML page banao", result["answer"])
        self.assertIn("theek: JavaScript logic likho", result["answer"])
        self.assertIn("[FAIL]", result["answer"])
        self.assertIn("rate limit 429", result["answer"])
        status = agents.last_status()
        self.assertEqual(status["failed"], 1)
        self.assertIn("2/3", agents.status_summary())
        # CLI `agents` with fake worker prints helper status + joined answer.
        events = []
        agents.set_listener(lambda event: events.append(event))
        old_worker = cli._agents_worker
        cli._agents_worker = lambda data: (lambda part, index:
                                           "helper done: " + part)
        try:
            out, code = self.cli_run("agents " + big)
            self.assertEqual(code, 0)
            self.assertIn("helper", out)
            self.assertIn("Multi-agent jawab", out)
            self.assertIn("helper done: HTML page banao", out)
            out2, code = self.cli_run("agents status")
            self.assertEqual(code, 0)
            self.assertIn("AGENTS:", out2)
            out3, code = self.cli_run("agents status")
            self.assertIn("AGENTS:", out3)
        finally:
            cli._agents_worker = old_worker
        self.assertTrue(events)
        # GUI agents status + route + Dashboard panel.
        self.assertEqual(gui_core.route("/agents status"),
                         ("command", "agents status"))
        panel = gui_core.AgentsPanel()
        self.assertIn("AGENTS:", panel.summary())
        self.assertTrue(panel.status())
        engine = gui_core.GuiEngine(store.default_data(), "", ask=None)
        replies_events = engine.run_sync("agents status")
        replies = [item[1] for item in replies_events if item[0] == "reply"]
        self.assertTrue(any("AGENTS:" in reply for reply in replies))

    def test_helper_risky_action_needs_approval(self):
        warnings = []
        ran = []

        def action():
            ran.append("did")
            return "ho gaya"

        # No approval -> risky action does not run.
        risk.set_approver(lambda warning: warnings.append(warning) or "no")
        result = agents.guarded_action(
            "delete file temp.txt", action,
            what="Helper temp.txt delete karega",
            details=["file: temp.txt"])
        self.assertFalse(result["approved"])
        self.assertIn("Refused", result["result"])
        self.assertEqual(ran, [])
        warning = warnings[-1]
        self.assertTrue(warning["always_confirm"])
        self.assertEqual(warning["category"], "delete")
        self.assertIn("Helper temp.txt delete karega", warning["what"])
        # Session phrase still asks again for delete (always confirm).
        warnings.clear()
        risk.set_approver(
            lambda warning: warnings.append(warning) or risk.SESSION_PHRASE)
        result = agents.guarded_action(
            "delete file temp.txt", action, what="delete again")
        self.assertTrue(result["approved"])
        self.assertEqual(ran, ["did"])
        self.assertEqual(len(warnings), 1)
        ran.clear()
        result = agents.guarded_action(
            "delete file temp.txt", action, what="delete third time")
        self.assertEqual(len(warnings), 2)  # asked again, not session-skipped
        self.assertTrue(result["approved"])
        # Normal helper action with yes runs; no leaves it untouched.
        ran.clear()
        risk.set_approver(lambda _w: "yes")
        result = agents.guarded_action(
            "run helper step", action, what="helper step")
        self.assertTrue(result["approved"])
        self.assertEqual(result["result"], "ho gaya")
        self.assertEqual(ran, ["did"])
        ran.clear()
        risk.set_approver(lambda _w: "no")
        result = agents.guarded_action(
            "run helper step", action, what="helper step")
        self.assertFalse(result["approved"])
        self.assertEqual(ran, [])
        # Tool loop has agents_run tool; without context it is a clean error.
        names = [spec["function"]["name"] for spec in agent.ALL_TOOL_SPECS]
        self.assertIn("agents_run", names)
        agents.clear_context()
        out = agents.dispatch("agents_run", {"task": "do something"})
        self.assertIn("Error:", out)
        self.assertIn("context", out)


if __name__ == "__main__":
    unittest.main()
