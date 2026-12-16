"""Tests for Phase 19: free/local voice, wake word, STT/TTS and setup.

No microphone, no speakers, no network, no real downloads. Fake STT/TTS
backends are injected with voice.set_stt_backend() / set_tts_backend().
"""

import contextlib
import io
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from wave import (  # noqa: E402
    cli, coder, config, gui_core, pc_control, risk, store, voice,
)


class FakeTTS:
    name = "fake-tts"

    def __init__(self, available=True):
        self.is_available = available
        self.spoken = []
        self.calls = []

    def available(self):
        if self.is_available:
            return True, "ready"
        return False, "fake TTS missing"

    def speak(self, text, language=None):
        self.calls.append((text, language))
        if not self.is_available:
            return False, "fake TTS missing"
        self.spoken.append(str(text))
        return True, "spoke"


class FakeSTT:
    name = "fake-stt"

    def __init__(self, transcript="", available=True, error="fake STT missing"):
        self.transcript = transcript
        self.is_available = available
        self.error = error
        self.listen_calls = []
        self.listening_seen = []

    def available(self):
        if self.is_available:
            return True, "ready"
        return False, self.error

    def listen(self, timeout=6.0, device=0, language="hi-IN"):
        self.listen_calls.append((timeout, device, language))
        self.listening_seen.append(voice.listening_state()["listening"])
        if isinstance(self.transcript, list):
            return self.transcript.pop(0) if self.transcript else ""
        return self.transcript


class Phase19Tests(unittest.TestCase):
    def setUp(self):
        self.temp = Path(tempfile.mkdtemp(prefix="wave19-"))
        self._saved = (
            config.DATA_DIR, config.VOICE_FILE, config.LOG_FILE,
            config.PC_CONTROL_FILE,
        )
        config.DATA_DIR = self.temp
        config.VOICE_FILE = self.temp / "voice.json"
        config.LOG_FILE = self.temp / "actions.log"
        config.PC_CONTROL_FILE = self.temp / "pc_control.json"
        voice.stop_wake_listener()
        voice.reset_backends()
        self.tts = FakeTTS()
        self.stt = FakeSTT()
        voice.set_tts_backend(self.tts)
        voice.set_stt_backend(self.stt)
        risk.set_approver(None)
        risk.reset_session()
        pc_control.reset_stop()
        coder.reset(self.temp)

    def tearDown(self):
        voice.stop_wake_listener()
        voice.reset_backends()
        voice.set_mic_lister(None)
        risk.set_approver(None)
        risk.reset_session()
        pc_control.reset_stop()
        (config.DATA_DIR, config.VOICE_FILE, config.LOG_FILE,
         config.PC_CONTROL_FILE) = self._saved

    def cli_run(self, line, data=None):
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = cli.handle(line, data if data is not None
                              else store.default_data())
        return buffer.getvalue(), code

    def test_version_banner_and_config(self):
        self.assertIn("1.23.0", config.APP_VERSION)
        self.assertIn("Phase 22", config.APP_VERSION)
        self.assertIn("phase 22", "\n".join(cli.BANNER_LINES))
        self.assertIn("phase 22", "\n".join(cli.PLAIN_BANNER_LINES))
        out, code = self.cli_run("version")
        self.assertIn(code, (0, ""))
        self.assertIn("1.23.0", out)
        defaults = voice.default_settings()
        self.assertTrue(defaults["enabled"])
        self.assertTrue(defaults["greeting_enabled"])
        self.assertFalse(defaults["wake_enabled"])
        self.assertFalse(defaults["tts_enabled"])
        self.assertEqual(defaults["language"], "hi-IN")
        self.assertEqual(defaults["device"], 0)
        self.assertIn("vosk_model_path", defaults)
        # data/voice.json stores settings only.
        self.cli_run("voice lang en-IN")
        self.cli_run("voice mic 2")
        saved = json.loads(config.VOICE_FILE.read_text(encoding="utf-8"))
        self.assertEqual(saved["language"], "en-IN")
        self.assertEqual(saved["device"], 2)
        self.assertFalse(saved["wake_enabled"])
        self.assertFalse(saved["tts_enabled"])
        self.assertNotIn("audio", json.dumps(saved).lower())

    def test_greeting_silent_or_hello(self):
        # Ready TTS: start says "Hello UD sir".
        res = voice.greet()
        self.assertTrue(res["spoken"])
        self.assertEqual(self.tts.spoken, ["Hello UD sir"])
        # Voice setting off: completely silent.
        self.tts.spoken.clear()
        voice.update_setting("enabled", False)
        res = voice.greet()
        self.assertFalse(res["spoken"])
        self.assertEqual(self.tts.spoken, [])
        # Missing TTS: silent, no crash.
        voice.update_setting("enabled", True)
        silent_tts = FakeTTS(available=False)
        voice.set_tts_backend(silent_tts)
        res = voice.greet()
        self.assertFalse(res["spoken"])
        self.assertIn("missing", res["reason"])
        self.assertEqual(silent_tts.spoken, [])

    def test_tts_default_off_and_short_summary(self):
        # Default TTS is OFF: no speech on replies.
        res = voice.speak("Hello UD sir, this is a reply")
        self.assertFalse(res["spoken"])
        self.assertIn("TTS OFF", res["reason"])
        self.assertEqual(self.tts.spoken, [])
        long_answer = ("WAVE ne kaam poora kar diya. " + "Bahut lamba jawab. "
                       * 80)
        self.assertFalse(voice.speak_reply(long_answer)["spoken"])
        self.assertEqual(self.tts.spoken, [])
        # TTS ON: speaks a short summary, not the full long answer.
        voice.update_setting("tts_enabled", True)
        res = voice.speak_reply(long_answer)
        self.assertTrue(res["spoken"])
        self.assertEqual(len(self.tts.spoken), 1)
        spoken = self.tts.spoken[0]
        self.assertLess(len(spoken), voice.MAX_REPLY_FOR_SPEECH + 10)
        self.assertLess(len(spoken), len(long_answer))
        self.assertNotEqual(spoken, long_answer)
        self.assertIn("WAVE", spoken)
        # A short reply is spoken as-is (still short).
        self.tts.spoken.clear()
        res = voice.speak("Chhota jawab.")
        self.assertEqual(self.tts.spoken, ["Chhota jawab."])
        # TTS setting off stops speech again.
        voice.update_setting("tts_enabled", False)
        self.assertFalse(voice.speak("Chup raho")["spoken"])
        self.assertEqual(self.tts.spoken, ["Chhota jawab."])

    def test_wake_off_touches_no_mic_and_wake_detected(self):
        self.assertFalse(voice.load_settings()["wake_enabled"])
        # Wake OFF: mic is not touched at all, even with a transcript.
        res = voice.wake_tick(None, backend=self.stt)
        self.assertFalse(res["listening"])
        self.assertIn("wake OFF", res["reason"])
        self.assertEqual(self.stt.listen_calls, [])
        res = voice.wake_tick("hey wave version", runner=lambda c: "x")
        self.assertFalse(res["wake"])
        self.assertEqual(self.stt.listen_calls, [])
        ok, msg = voice.start_wake_listener()
        self.assertFalse(ok)
        self.assertIn("wake OFF", msg)
        self.assertEqual(self.stt.listen_calls, [])
        # Wake ON: "Hey WAVE" detected, ack, then command goes to same engine.
        voice.update_setting("wake_enabled", True)
        self.stt.transcript = "Hey WAVE, play song"
        seen = []
        res = voice.wake_tick(
            None, backend=self.stt, runner=lambda c: seen.append(c) or
            ("PLAYED " + c), speak_answer=False)
        self.assertEqual(len(self.stt.listen_calls), 1)
        self.assertTrue(res["wake"])
        self.assertEqual(res["ack"], "Haan UD sir")
        self.assertEqual(res["command"], "play song")
        self.assertEqual(res["output"], "PLAYED play song")
        self.assertEqual(seen, ["play song"])
        # TTS off: ack is text only, no voice.
        self.assertEqual(self.tts.spoken, [])
        # TTS on: ack "Haan UD sir" is spoken too.
        voice.update_setting("tts_enabled", True)
        self.stt.transcript = "hey wave"
        res = voice.wake_tick(None, backend=self.stt, speak_answer=False)
        self.assertTrue(res["wake"])
        self.assertEqual(res["ack"], "Haan UD sir")
        self.assertEqual(res["command"], "")
        self.assertIn("Haan UD sir", self.tts.spoken)
        # Normal speech is not a wake word.
        self.stt.transcript = "aaj mausam accha hai"
        res = voice.wake_tick(None, backend=self.stt)
        self.assertFalse(res["wake"])
        self.assertEqual(res["transcript"], "aaj mausam accha hai")
        # Wake setting through CLI and listener start/stop.
        out, code = self.cli_run("voice wake on")
        self.assertEqual(code, 0)
        self.assertIn("Wake word ON", out)
        self.assertTrue(voice.load_settings()["wake_enabled"])
        deadline = time.time() + 1.0
        while not voice.wake_listener_status()["running"] and \
                time.time() < deadline:
            time.sleep(0.02)
        self.assertTrue(voice.wake_listener_status()["running"])
        out, code = self.cli_run("voice wake off")
        self.assertEqual(code, 0)
        self.assertIn("OFF", out)
        self.assertFalse(voice.load_settings()["wake_enabled"])
        self.assertFalse(voice.wake_listener_status()["running"])
        calls_after_off = len(self.stt.listen_calls)
        time.sleep(0.25)
        self.assertEqual(len(self.stt.listen_calls), calls_after_off)

    def test_voice_command_reaches_same_engine_and_risk(self):
        # Same CLI engine as typed text: "version" command.
        res = voice.handle_voice_command(
            "hey wave version", data=store.default_data(), speak_answer=False)
        self.assertEqual(res["command"], "version")
        self.assertIn("1.23.0", res["output"])
        # Wake only with no command asks for a command.
        res = voice.handle_voice_command(
            "hey wave", data=store.default_data(), speak_answer=False)
        self.assertEqual(res["output"], "Haan UD sir, boliye.")
        # Voice command gets the same Risk Warning and approval as typed text.
        warnings = []
        risk.set_approver(lambda w: warnings.append(w) or "no")
        out, code = self.cli_run("pc power shutdown")
        self.assertIn("Cancel", out)
        self.assertTrue(warnings)
        self.assertTrue(warnings[-1]["always_confirm"])
        typed_warning = warnings[-1]
        warnings.clear()
        res = voice.handle_voice_command(
            "hey wave pc power shutdown", data=store.default_data(),
            speak_answer=False)
        self.assertIn("Cancel", res["output"])
        self.assertTrue(warnings)
        self.assertTrue(warnings[-1]["always_confirm"])
        self.assertEqual(warnings[-1]["category"], typed_warning["category"])
        # TTS reply speech respects setting: default OFF.
        self.assertEqual(self.tts.spoken, [])
        voice.update_setting("tts_enabled", True)
        res = voice.handle_voice_command(
            "hey wave version", data=store.default_data(), speak_answer=True)
        self.assertTrue(res["spoken"])
        self.assertEqual(len(self.tts.spoken), 1)
        self.assertIn("1.23.0", self.tts.spoken[0])
        # Voice transcript text is not written to actions.log.
        res = voice.handle_voice_command(
            "hey wave my-secret-spoken-words",
            runner=lambda c: "ok", speak_answer=False)
        log_text = config.LOG_FILE.read_text(encoding="utf-8")
        self.assertNotIn("my-secret-spoken-words", log_text)

    def test_missing_models_clean_message_and_setup_no_silent_download(self):
        missing = FakeSTT(available=False,
                          error="Vosk model nahi mila: /x/model")
        voice.set_stt_backend(missing)
        text, err = voice.listen_once(timeout=1)
        self.assertEqual(text, "")
        self.assertIn("Vosk model nahi mila", err)
        out, code = self.cli_run("voice listen 1")
        self.assertEqual(code, 1)
        self.assertIn("Mic sun nahi paya", out)
        self.assertIn("Vosk model nahi mila", out)
        self.assertIn("voice setup", out)
        out, code = self.cli_run("voice wake on")
        self.assertEqual(code, 0)
        self.assertIn("Wake word ON", out)
        self.assertIn("voice setup", out)
        self.assertFalse(voice.wake_listener_status()["running"])
        # `voice setup` only reports; it never downloads without asking.
        with mock.patch("urllib.request.urlretrieve",
                        side_effect=AssertionError("download!")), \
                mock.patch("subprocess.run",
                           side_effect=AssertionError("install!")):
            out, code = self.cli_run("voice setup")
            self.assertEqual(code, 0)
            self.assertIn("Voice setup status", out)
            self.assertIn("MISSING", out)
            self.assertIn("size", out.lower())
            self.assertIn("voice setup --install", out)
            # --install with "no" answers does nothing.
            calls = {"runner": 0, "downloader": 0}
            result = voice.install_setup(
                ask=lambda item, question: "no",
                runner=lambda cmd: calls.__setitem__(
                    "runner", calls["runner"] + 1) or 0,
                downloader=lambda url, path: calls.__setitem__(
                    "downloader", calls["downloader"] + 1))
            self.assertIn("Skip", result)
            self.assertEqual(calls, {"runner": 0, "downloader": 0})
        # With explicit yes, size/question is asked and runner is called.
        asked = []
        ran = []
        downloaded = []

        def runner(cmd):
            ran.append(cmd)
            return 0

        def downloader(url, path):
            downloaded.append(url)

        result = voice.install_setup(
            ask=lambda item, question: asked.append(question) or "yes",
            runner=runner, downloader=downloader)
        self.assertTrue(asked)
        for question in asked:
            self.assertIn("MB", question)
        self.assertTrue(ran or downloaded)
        self.assertIn("OK", result)
        # Format helper shows commands and sizes.
        status = voice.setup_status()
        self.assertIn("tts", status)
        self.assertIn("stt", status)
        formatted = voice.format_setup(status)
        self.assertIn("MB", formatted)
        self.assertIn("voice setup --install", formatted)

    def test_cli_mics_lang_toggles_and_listen(self):
        rows = [{"index": 0, "name": "Fake Mic", "channels": 1},
                {"index": 1, "name": "USB Mic", "channels": 2}]
        voice.set_mic_lister(lambda: (rows, ""))
        out, code = self.cli_run("voice mics")
        self.assertEqual(code, 0)
        self.assertIn("Fake Mic", out)
        self.assertIn("USB Mic", out)
        out, code = self.cli_run("voice mic 1")
        self.assertEqual(code, 0)
        self.assertIn("Mic device set: 1", out)
        # CLI settings/toggles.
        out, code = self.cli_run("voice")
        self.assertEqual(code, 0)
        self.assertIn("Wake word 'Hey WAVE': OFF", out)
        self.assertIn("Reply speech (TTS): OFF", out)
        out, code = self.cli_run("voice off")
        self.assertIn("Voice OFF", out)
        self.assertFalse(voice.load_settings()["enabled"])
        out, code = self.cli_run("voice on")
        self.assertIn("Voice ON", out)
        self.assertTrue(voice.load_settings()["enabled"])
        out, code = self.cli_run("voice tts on")
        self.assertIn("Reply TTS", out)
        self.assertTrue(voice.load_settings()["tts_enabled"])
        # voice listen: fake mic text goes to engine, answer is spoken.
        self.tts.spoken.clear()
        self.stt.transcript = "version"
        out, code = self.cli_run("voice listen 2")
        self.assertEqual(code, 0)
        self.assertIn("Sun raha hoon", out)
        self.assertIn("Suna: version", out)
        self.assertIn("1.23.0", out)
        self.assertIn("WAVE version", "\n".join(self.tts.spoken))
        # listen_once marks GUI state listening while recording, then clears.
        self.assertTrue(self.stt.listening_seen)
        self.assertTrue(all(self.stt.listening_seen))
        self.assertFalse(voice.listening_state()["listening"])
        # Mic device set in settings is passed to STT.
        self.assertEqual(self.stt.listen_calls[-1][1], 1)
        self.assertEqual(self.stt.listen_calls[-1][2], "hi-IN")
        # Empty transcript: clean message, no command executed.
        self.stt.transcript = ""
        out, code = self.cli_run("voice listen 1")
        self.assertEqual(code, 0)
        self.assertIn("Kuch sunai nahi diya", out)
        # No audio/transcript file saved in data dir.
        saved_files = {p.name for p in self.temp.rglob("*") if p.is_file()}
        self.assertNotIn("recording.wav", saved_files)
        self.assertFalse(any(p.suffix in (".wav", ".mp3", ".ogg", ".pcm")
                             for p in self.temp.rglob("*")))
        # voice say respects TTS state; off => no speech.
        self.tts.spoken.clear()
        out, code = self.cli_run("voice say namaste")
        self.assertIn("namaste", self.tts.spoken)
        self.cli_run("voice tts off")
        self.tts.spoken.clear()
        out, code = self.cli_run("voice say namaste")
        self.assertIn("Awaaz nahi aayi", out)
        self.assertEqual(self.tts.spoken, [])
        # voice setup / status / help routes.
        out, code = self.cli_run("voice lang en-IN")
        self.assertIn("en-IN", out)
        out, code = self.cli_run("voice greeting off")
        self.assertIn("Startup greeting: OFF", out)
        self.assertFalse(voice.load_settings()["greeting_enabled"])

    def test_gui_routes_panel_and_engine(self):
        self.assertEqual(gui_core.route("/voice listen"),
                         ("command", "voice listen"))
        self.assertEqual(gui_core.route("/voice wake on"),
                         ("command", "voice wake on"))
        self.assertEqual(gui_core.route("voice status"),
                         ("command", "voice status"))
        panel = gui_core.VoicePanel()
        state = panel.state()
        self.assertTrue(state["voice_enabled"])
        self.assertFalse(state["wake_enabled"])
        self.assertFalse(state["tts_enabled"])
        self.assertEqual(state["label"], "Mic OFF")
        summary = panel.summary()
        self.assertIn("Voice: ON", summary)
        self.assertIn("TTS reply: OFF", summary)
        self.assertIn("Wake word 'Hey WAVE': OFF", summary)
        self.assertIn("save ya upload nahi", summary)
        self.assertEqual(panel.mic_line(), "voice listen")
        # Settings changes reflect in the panel model.
        voice.update_setting("wake_enabled", True)
        panel = gui_core.VoicePanel()
        self.assertEqual(panel.state()["label"], "Hey WAVE sun raha hoon")
        # GUI engine route: voice listen sends fake mic text to the engine.
        voice.update_setting("wake_enabled", False)
        self.stt.transcript = "version"
        engine = gui_core.GuiEngine(store.default_data(), "", ask=None)
        events = engine.run_sync("voice listen 1")
        replies = [item[1] for item in events if item[0] == "reply"]
        self.assertTrue(replies)
        self.assertIn("1.23.0", replies[-1])
        self.assertIn("Suna: version", replies[-1])
        # GUI engine route: toggles go through cli.handle.
        events = engine.run_sync("voice tts on")
        self.assertTrue(any("Reply TTS" in item[1] for item in events
                            if item[0] == "reply"))
        self.assertTrue(voice.load_settings()["tts_enabled"])
        events = engine.run_sync("/voice wake on")
        self.assertTrue(voice.load_settings()["wake_enabled"])
        voice.stop_wake_listener()
        events = engine.run_sync("voice wake off")
        self.assertFalse(voice.load_settings()["wake_enabled"])


if __name__ == "__main__":
    unittest.main()
