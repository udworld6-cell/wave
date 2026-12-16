"""Free local voice for WAVE (Phase 19).

No paid voice API. Text-to-speech uses Piper if installed/configured, Windows
SAPI, macOS say, or Linux espeak/espeak-ng. Speech-to-text and the "Hey WAVE"
wake word use local Vosk. Nothing heavy is installed by default; `voice setup`
reports what is missing and asks before any download.

Mic audio is never written to disk and never sent to any server. Only the
recognised text goes to the same engine as typed text. Tests inject fake
STT/TTS backends with set_stt_backend() / set_tts_backend().
"""

import contextlib
import datetime
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import zipfile
from pathlib import Path

from . import actionlog, config, console, risk

VOSK_MODEL_NAME = "vosk-model-small-en-in-0.4"
VOSK_MODEL_URL = ("https://alphacephei.com/vosk/models/"
                  "vosk-model-small-en-in-0.4.zip")
VOSK_MODEL_SIZE_MB = 42
VOSK_PACKAGE_SIZE_MB = 12
PIPER_SIZE_MB = 25
WAKE_WORDS = ("hey wave", "hey wave,", "ok wave", "wave")
MAX_SPEECH_CHARS = 200
MAX_REPLY_FOR_SPEECH = 180

_STATE_LOCK = threading.Lock()
_MIC_LOCK = threading.Lock()
_STT = None
_TTS = None
_WAKE_THREAD = None
_WAKE_STOP = threading.Event()
_LISTENING = [False]
_LAST_WAKE = [""]
_SETUP_RUNNER = None
_MIC_LISTER = None
_WAKE_HANDLER = [None]
_LAST_COMMAND = [""]


# --------------------------------------------------------------- settings
def _settings_path():
    raw = getattr(config, "VOICE_FILE", None)
    default = Path(getattr(config, "BASE_DIR", ".")) / "data" / "voice.json"
    if raw is not None and Path(raw) != default:
        return Path(raw)
    return Path(getattr(config, "DATA_DIR", default.parent)) / "voice.json"


def default_settings():
    return {
        "enabled": True,
        "greeting_enabled": True,
        "wake_enabled": False,
        "tts_enabled": False,
        "language": "hi-IN",
        "device": 0,
        "vosk_model_path": "",
        "piper_binary": "piper",
        "piper_model_path": "",
        "tts_voice": "",
    }


def load_settings():
    settings = default_settings()
    try:
        saved = json.loads(_settings_path().read_text(encoding="utf-8"))
        if isinstance(saved, dict):
            for key in settings:
                if key in saved:
                    settings[key] = saved[key]
            if "tts" in saved and "tts_enabled" not in saved:
                settings["tts_enabled"] = bool(saved["tts"])
    except Exception:
        pass
    for key in ("enabled", "greeting_enabled", "wake_enabled", "tts_enabled"):
        settings[key] = bool(settings.get(key, default_settings()[key]))
    settings["language"] = str(settings.get("language") or "hi-IN")
    try:
        settings["device"] = int(settings.get("device") or 0)
    except (TypeError, ValueError):
        settings["device"] = 0
    return settings


def save_settings(settings):
    path = _settings_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(settings, ensure_ascii=False, indent=2),
                        encoding="utf-8")
        return True
    except Exception:
        return False


def update_setting(key, value):
    settings = load_settings()
    settings[key] = value
    save_settings(settings)
    return settings


def settings_summary():
    s = load_settings()
    tts_ok, tts_msg = DefaultTTS().available()
    stt_ok, stt_msg = DefaultSTT().available()
    lines = [
        "Voice settings, UD sir:",
        "  Voice: {0} | Greeting: {1}".format(
            "ON" if s["enabled"] else "OFF",
            "ON" if s["greeting_enabled"] else "OFF"),
        "  Wake word 'Hey WAVE': {0}".format(
            "ON" if s["wake_enabled"] else "OFF (default)"),
        "  Reply speech (TTS): {0}".format(
            "ON" if s["tts_enabled"] else "OFF (default)"),
        "  Language: {0}".format(s["language"]),
        "  Mic device: {0}".format(s["device"]),
        "  Vosk model: {0}".format(s["vosk_model_path"] or "not set"),
        "  Piper model: {0}".format(s["piper_model_path"] or "not set"),
        "  TTS: {0} - {1}".format("ready" if tts_ok else "missing", tts_msg),
        "  STT: {0} - {1}".format("ready" if stt_ok else "missing", stt_msg),
        "  Listening now: {0}".format("yes" if _LISTENING[0] else "no"),
    ]
    return "\n".join(lines)


def last_voice_command():
    return _LAST_COMMAND[0]


def clear_last_voice_command():
    _LAST_COMMAND[0] = ""
    return ""


def _now_iso():
    return datetime.datetime.now(datetime.timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ")


# ----------------------------------------------------------- TTS backends
class TTSBackend:
    name = "base"

    def available(self):
        return False, "koi local TTS nahi mila"

    def speak(self, text, language=None):
        return False, "TTS backend nahi hai"


class WindowsSapiTTS(TTSBackend):
    name = "Windows SAPI (local)"

    def available(self):
        if os.name != "nt" and not sys.platform.startswith("win"):
            return False, "Windows SAPI sirf Windows par chalta hai"
        if not shutil.which("powershell") and not shutil.which("pwsh"):
            return False, "PowerShell nahi mila; Windows SAPI available nahi"
        return True, "ready"

    def speak(self, text, language=None):
        ok, message = self.available()
        if not ok:
            return False, message
        shell = shutil.which("powershell") or shutil.which("pwsh")
        safe = str(text).replace("'", "''")
        lang = (language or "hi-IN").lower()
        script = (
            "Add-Type -AssemblyName System.Speech; "
            "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
            "$s.Rate = 0; "
            "$v = $s.GetInstalledVoices() | Where-Object {{ $_.VoiceInfo.Culture"
            ".Name -like '{0}*' -or $_.VoiceInfo.Culture.Name -like '{1}*' }} "
            "| Select-Object -First 1; "
            "if ($v) {{ $s.SelectVoice($v.VoiceInfo.Name) }}; "
            "$s.Speak('{2}');"
        ).format(lang.split("-")[0], "en", safe)
        try:
            done = subprocess.run(
                [shell, "-NoProfile", "-Command", script],
                capture_output=True, text=True, timeout=30)
        except (OSError, subprocess.SubprocessError) as exc:
            return False, "SAPI fail: {0}".format(exc)
        if done.returncode != 0:
            return False, "SAPI fail: {0}".format(
                (done.stderr or done.stdout or "")[:160])
        return True, "spoke via Windows SAPI"


class PiperTTS(TTSBackend):
    name = "Piper (local, offline)"

    def _binary(self, settings):
        name = settings.get("piper_binary") or "piper"
        return shutil.which(name)

    def available(self):
        settings = load_settings()
        binary = self._binary(settings)
        if not binary:
            return False, (
                "Piper binary nahi mila. Install: pip install piper-tts "
                "(ya piper release download karo). Model: voice setup")
        model = str(settings.get("piper_model_path") or "").strip()
        if not model or not Path(model).expanduser().is_file():
            return False, (
                "Piper model file sett nahi hai. voice.json me "
                "piper_model_path do (free .onnx voice model).")
        return True, "ready"

    def _player(self):
        for name in ("aplay", "paplay", "ffplay", "afplay"):
            found = shutil.which(name)
            if found:
                return name, found
        return None, None

    def speak(self, text, language=None):
        ok, message = self.available()
        if not ok:
            return False, message
        settings = load_settings()
        binary = self._binary(settings)
        model = str(settings.get("piper_model_path")).expanduser()
        player_name, player = self._player()
        if not player:
            return False, (
                "Audio player nahi mila (aplay/paplay/ffplay). Piper audio "
                "play nahi kar sakta.")
        temp = None
        try:
            handle = tempfile.NamedTemporaryFile(
                prefix="wave-tts-", suffix=".wav", delete=False)
            temp = handle.name
            handle.close()
            command = [binary, "--model", str(model), "--output_file", temp]
            done = subprocess.run(
                command, input=str(text).encode("utf-8"),
                capture_output=True, timeout=60)
            if done.returncode != 0 or not Path(temp).is_file():
                return False, "Piper fail: {0}".format(
                    (done.stderr or done.stdout or b"")[:160])
            if player_name == "ffplay":
                play = [player, "-nodisp", "-autoexit", "-loglevel", "quiet",
                        temp]
            elif player_name == "afplay":
                play = [player, temp]
            else:
                play = [player, temp]
            played = subprocess.run(play, capture_output=True, timeout=60)
            if played.returncode != 0:
                return False, "Audio play fail hua."
            return True, "spoke via Piper"
        except (OSError, subprocess.SubprocessError) as exc:
            return False, "Piper fail: {0}".format(exc)
        finally:
            if temp:
                try:
                    Path(temp).unlink()
                except Exception:
                    pass


class SystemTTS(TTSBackend):
    """macOS say or Linux espeak/espeak-ng. Free and local."""

    name = "system local TTS"

    def _tool(self):
        if sys.platform == "darwin" and shutil.which("say"):
            return "say", shutil.which("say")
        for name in ("espeak-ng", "espeak"):
            found = shutil.which(name)
            if found:
                return name, found
        return None, None

    def available(self):
        tool, path = self._tool()
        if not tool:
            return False, (
                "Local TTS nahi mila. Windows: SAPI apne aap; Linux: "
                "sudo apt install espeak-ng; ya Piper install karo.")
        return True, "ready ({0})".format(tool)

    def speak(self, text, language=None):
        ok, message = self.available()
        if not ok:
            return False, message
        tool, path = self._tool()
        lang = (language or "hi-IN").lower()
        command = ([path, "-v", "hi" if lang.startswith("hi") else "en",
                    str(text)] if tool == "say" else
                   [path, "-v", "hi" if lang.startswith("hi") else "en",
                    "-s", "150", str(text)])
        try:
            done = subprocess.run(command, capture_output=True, timeout=30)
        except (OSError, subprocess.SubprocessError) as exc:
            return False, "TTS fail: {0}".format(exc)
        if done.returncode != 0:
            return False, "TTS fail: {0}".format(
                (done.stderr or b"")[:160])
        return True, "spoke via {0}".format(tool)


class DefaultTTS(TTSBackend):
    name = "auto local TTS"

    def _backend(self):
        settings = load_settings()
        piper = PiperTTS()
        if (settings.get("piper_model_path") or settings.get("piper_binary")):
            ok, _msg = piper.available()
            if ok:
                return piper
        if os.name == "nt" or sys.platform.startswith("win"):
            return WindowsSapiTTS()
        if sys.platform == "darwin":
            return SystemTTS()
        # Linux: Piper if it happens to be ready, else espeak fallback.
        ok, _msg = piper.available()
        if ok:
            return piper
        return SystemTTS()

    def available(self):
        return self._backend().available()

    def speak(self, text, language=None):
        return self._backend().speak(text, language)


# ----------------------------------------------------------- STT backends
class STTBackend:
    name = "base"

    def available(self):
        return False, "koi local STT nahi mila"

    def listen(self, timeout=6.0, device=0, language="hi-IN"):
        return ""


class VoskSTT(STTBackend):
    name = "Vosk (local, offline)"

    def _model_path(self):
        settings = load_settings()
        raw = str(settings.get("vosk_model_path") or "").strip()
        if raw:
            return Path(raw).expanduser()
        return Path(config.DATA_DIR) / "voice" / VOSK_MODEL_NAME

    def available(self):
        try:
            import importlib.util
            found = importlib.util.find_spec("vosk") is not None
        except Exception:
            found = False
        if not found:
            return False, (
                "Vosk Python package nahi hai. `voice setup` dekho; install: "
                "pip install vosk (about 12 MB).")
        model = self._model_path()
        if not model.is_dir():
            return False, (
                "Vosk model nahi mila: {0}. `voice setup` dekho; free model "
                "{1} (about 42 MB).".format(model, VOSK_MODEL_NAME))
        try:
            import importlib.util
            audio = importlib.util.find_spec("sounddevice") is not None
        except Exception:
            audio = False
        if not audio:
            return False, (
                "Microphone input library nahi hai (sounddevice). "
                "Install: pip install sounddevice")
        return True, "ready"

    def listen(self, timeout=6.0, device=0, language="hi-IN"):
        ok, message = self.available()
        if not ok:
            return ""
        try:
            import json as _json
            import vosk
        except Exception:
            return ""
        try:
            model = vosk.Model(str(self._model_path()))
            recognizer = vosk.KaldiRecognizer(model, 16000)
        except Exception:
            return ""
        deadline = time.time() + max(1.0, float(timeout))
        result_text = ""
        try:
            import sounddevice as sd
            with sd.RawInputStream(
                    samplerate=16000, blocksize=4000, dtype="int16",
                    channels=1, device=int(device)) as stream:
                while time.time() < deadline:
                    data, _overflow = stream.read(4000)
                    if recognizer.AcceptWaveform(bytes(data)):
                        try:
                            result_text = _json.loads(
                                recognizer.Result()).get("text", "")
                        except Exception:
                            result_text = ""
                    if result_text:
                        break
                if not result_text:
                    try:
                        result_text = _json.loads(
                            recognizer.FinalResult()).get("text", "")
                    except Exception:
                        result_text = ""
        except Exception:
            return ""
        return " ".join(str(result_text or "").split())


class DefaultSTT(STTBackend):
    name = "Vosk (local)"

    def available(self):
        return VoskSTT().available()

    def listen(self, timeout=6.0, device=0, language="hi-IN"):
        return VoskSTT().listen(timeout, device, language)


_STT = DefaultSTT()
_TTS = DefaultTTS()


def set_stt_backend(backend):
    global _STT
    _STT = backend
    return backend


def set_tts_backend(backend):
    global _TTS
    _TTS = backend
    return backend


def reset_backends():
    global _STT, _TTS
    _STT = DefaultSTT()
    _TTS = DefaultTTS()


def get_stt_backend():
    return _STT


def get_tts_backend():
    return _TTS


def _safe_call_backend(backend, method, *args, **kwargs):
    """Support fake backends with simple methods; never raise."""
    try:
        func = getattr(backend, method, None)
        if func is None:
            return None
        return func(*args, **kwargs)
    except Exception as exc:
        return exc


def _available(backend):
    try:
        result = _safe_call_backend(backend, "available")
    except Exception:
        result = None
    if isinstance(result, tuple) and len(result) >= 2:
        return bool(result[0]), str(result[1])
    if result is None:
        # Fake backend without available(): check speak/listen presence.
        if hasattr(backend, "speak") or hasattr(backend, "listen"):
            return True, "ready"
        return False, "backend available nahi hai"
    return bool(result), "ready" if result else "unavailable"


# --------------------------------------------------------------- speech
def short_summary(text, limit=MAX_REPLY_FOR_SPEECH):
    """Make a short spoken summary. Never read a long reply in full."""
    clean = re.sub(r"\x1b\[[0-9;]*m", "", str(text or ""))
    clean = re.sub(r"\s+", " ", clean).strip()
    if not clean:
        return ""
    if len(clean) <= limit:
        return clean
    # Prefer the first sentence or line.
    sentence = re.split(r"(?<=[.!?])\s+", clean, maxsplit=1)[0].strip()
    if not sentence:
        sentence = clean
    if len(sentence) > limit:
        sentence = sentence[:limit].rsplit(" ", 1)[0].rstrip(" ,.;:")
    if not sentence:
        sentence = clean[:limit]
    return sentence + " ..."


def wake_ack():
    return "Haan UD sir"


def greet():
    """Startup greeting: say 'Hello UD sir' only when voice is on and ready."""
    settings = load_settings()
    if not settings.get("enabled") or not settings.get("greeting_enabled"):
        return {"spoken": False, "reason": "voice greeting OFF"}
    ok, message = _available(_TTS)
    if not ok:
        return {"spoken": False, "reason": message}
    result = _safe_call_backend(
        _TTS, "speak", "Hello UD sir", settings.get("language") or "hi-IN")
    if isinstance(result, Exception):
        return {"spoken": False, "reason": str(result)}
    if isinstance(result, tuple) and result and result[0] is False:
        return {"spoken": False, "reason": str(result[1] if len(result) > 1
                                                else "TTS fail")}
    actionlog.record("voice", "greeting", "spoken")
    return {"spoken": True, "text": "Hello UD sir", "via": getattr(
        _TTS, "name", "tts")}


def say_hello():
    return greet()


def speak(text, force=False, summary=False):
    """Speak a reply only when TTS is ON (or forced). Never crash."""
    settings = load_settings()
    plain = str(text or "").strip()
    if not plain:
        return {"spoken": False, "reason": "text khali hai"}
    if not settings.get("enabled"):
        return {"spoken": False, "reason": "voice OFF"}
    if not settings.get("tts_enabled") and not force:
        return {"spoken": False, "reason": "TTS OFF"}
    if summary or len(plain) > MAX_REPLY_FOR_SPEECH:
        plain = short_summary(plain, limit=MAX_REPLY_FOR_SPEECH)
    ok, message = _available(_TTS)
    if not ok:
        return {"spoken": False, "reason": message}
    result = _safe_call_backend(
        _TTS, "speak", plain, settings.get("language") or "hi-IN")
    if isinstance(result, Exception):
        return {"spoken": False, "reason": str(result)}
    if isinstance(result, tuple) and result and result[0] is False:
        return {"spoken": False, "reason": str(result[1] if len(result) > 1
                                                else "TTS fail")}
    actionlog.record("voice", "speak", "spoken ({0} chars)".format(len(plain)))
    return {"spoken": True, "text": plain, "via": getattr(_TTS, "name", "tts")}


def speak_reply(answer):
    """Speak a short summary of WAVE's answer. Default TTS is OFF."""
    return speak(answer, summary=True)


# ------------------------------------------------------------ wake/listen
def detect_wake(text):
    cleaned = " ".join(str(text or "").lower().replace("-", " ").split())
    cleaned = re.sub(r"[^a-z0-9 ]+", " ", cleaned)
    cleaned = " ".join(cleaned.split())
    if not cleaned:
        return False
    return bool(re.search(r"\b(hey|ok|okay)\s+wave\b", cleaned)) or bool(
        re.search(r"\bwave\b", cleaned) and any(
            word in cleaned for word in ("hey", "ok", "okay")))


def strip_wake(text):
    raw = str(text or "").strip()
    cleaned = re.sub(
        r"^(hey|ok|okay)[,\s]+wave[\s,.:;!-]*", "", raw, flags=re.I)
    return cleaned.strip()


def listen_once(timeout=6.0, backend=None):
    """Listen one microphone utterance. Wake OFF means no mic access here."""
    settings = load_settings()
    if not settings.get("enabled"):
        return "", "voice OFF"
    backend = backend or _STT
    ok, message = _available(backend)
    if not ok:
        return "", message
    if not _MIC_LOCK.acquire(blocking=False):
        return "", "mic already busy"
    _LISTENING[0] = True
    try:
        result = _safe_call_backend(
            backend, "listen", timeout=float(timeout),
            device=int(settings.get("device") or 0),
            language=settings.get("language") or "hi-IN")
        if isinstance(result, Exception):
            return "", str(result)
        text = " ".join(str(result or "").split())
        return text, ""
    finally:
        _LISTENING[0] = False
        _MIC_LOCK.release()


def handle_voice_command(transcript, data=None, runner=None, speak_answer=True):
    """Send recognised text through the same engine as typed text."""
    from . import cli, store
    command = strip_wake(transcript)
    if not command:
        return {"command": "", "output": "Haan UD sir, boliye.",
                "spoken": False}
    _LAST_COMMAND[0] = command
    if data is None:
        data = store.default_data()
    output = ""
    if runner is not None:
        try:
            output = str(runner(command) or "")
        except Exception as exc:
            output = "Error: {0}".format(exc)
    else:
        buffer = io.StringIO()
        try:
            with contextlib.redirect_stdout(buffer):
                cli.handle(command, data)
        except (EOFError, KeyboardInterrupt):
            output = "Cancel, UD sir."
        except Exception as exc:
            output = "Error: {0}".format(exc)
        output = buffer.getvalue().strip()
    actionlog.record("voice", "command", "chars={0}".format(len(command)))
    spoken = None
    if speak_answer:
        spoken = speak_reply(output)
    return {
        "command": command, "output": output,
        "spoken": bool(spoken.get("spoken")) if spoken else False,
        "speech": (spoken or {}).get("text", ""),
        "speech_reason": (spoken or {}).get("reason", ""),
    }


def wake_tick(transcript=None, data=None, backend=None, runner=None,
              timeout=4.0, speak_answer=True, handle_commands=True):
    """One wake-word check. Wake OFF => mic is not touched.

    If transcript is None, listen from the mic/backend. If transcript is
    given (tests), use it directly.
    """
    settings = load_settings()
    if not settings.get("wake_enabled"):
        return {"listening": False, "wake": False, "reason": "wake OFF"}
    if not settings.get("enabled"):
        return {"listening": False, "wake": False, "reason": "voice OFF"}
    if transcript is None:
        backend = backend or _STT
        ok, message = _available(backend)
        if not ok:
            return {"listening": False, "wake": False, "reason": message}
        text, error = listen_once(timeout=timeout, backend=backend)
        if error:
            return {"listening": False, "wake": False, "reason": error}
    else:
        text = " ".join(str(transcript or "").split())
    if not text:
        return {"listening": True, "wake": False, "transcript": ""}
    if not detect_wake(text):
        return {"listening": True, "wake": False, "transcript": text}
    ack = wake_ack()
    spoken_ack = speak(ack)
    _LAST_WAKE[0] = _now_iso()
    rest = strip_wake(text)
    result = {
        "listening": True, "wake": True, "transcript": text,
        "ack": ack, "ack_spoken": bool(spoken_ack.get("spoken")),
        "command": rest, "output": "", "spoken": False,
    }
    actionlog.record("voice", "wake", "detected")
    if rest and handle_commands:
        handled = handle_voice_command(
            rest, data=data, runner=runner, speak_answer=speak_answer)
        result.update({
            "command": handled["command"], "output": handled["output"],
            "spoken": handled["spoken"], "speech": handled.get("speech", ""),
        })
    elif rest:
        result["command"] = rest
    return result


def process_wake_transcript(transcript, data=None, runner=None):
    return wake_tick(transcript=transcript, data=data, runner=runner)


def wake_step(transcript=None, data=None, backend=None, runner=None,
              timeout=4.0):
    return wake_tick(transcript=transcript, data=data, backend=backend,
                     runner=runner, timeout=timeout)


def set_wake_handler(handler):
    """GUI sets this so wake commands go through the GUI engine."""
    _WAKE_HANDLER[0] = handler
    return handler


def set_wake(value, data=None):
    value = bool(value)
    settings = update_setting("wake_enabled", value)
    if not value:
        stop_wake_listener()
        return True, "Wake word OFF. Mic ab nahi sunega."
    ok, message = _available(_STT)
    if not ok:
        stop_wake_listener()
        return True, (
            "Wake word ON, lekin abhi mic sun nahi sakta: {0} "
            "`voice setup` chalao.".format(message))
    state, message = start_wake_listener(data)
    return True, "Wake word ON. 'Hey WAVE' sun raha hoon. " + message


def wake_listener_status():
    thread = _WAKE_THREAD
    return {
        "enabled": bool(load_settings().get("wake_enabled")),
        "running": bool(thread is not None and thread.is_alive()),
        "listening": _LISTENING[0],
        "last_wake": _LAST_WAKE[0],
    }


def start_wake_listener(data=None, callback=None, interval=0.2,
                        handle_commands=True):
    """Background wake listener. Does nothing when wake is OFF."""
    global _WAKE_THREAD
    settings = load_settings()
    if not settings.get("wake_enabled") or not settings.get("enabled"):
        return False, "wake OFF"
    ok, message = _available(_STT)
    if not ok:
        return False, message
    if callback is None and _WAKE_HANDLER[0] is not None:
        callback = _WAKE_HANDLER[0]
        handle_commands = False
    if _WAKE_THREAD is not None and _WAKE_THREAD.is_alive():
        return True, "already listening"
    _WAKE_STOP.clear()

    def work():
        while not _WAKE_STOP.is_set():
            if not load_settings().get("wake_enabled"):
                break
            try:
                result = wake_tick(None, data=data, timeout=2.0,
                                   handle_commands=handle_commands)
                if result.get("wake") and callback is not None:
                    callback(result)
                elif result.get("wake") and handle_commands:
                    if result.get("output"):
                        console.say(result["output"])
            except Exception:
                pass
            _WAKE_STOP.wait(interval)

    _WAKE_THREAD = threading.Thread(target=work, daemon=True)
    _WAKE_THREAD.start()
    return True, "listening for 'Hey WAVE'"


def stop_wake_listener():
    global _WAKE_THREAD
    _WAKE_STOP.set()
    thread = _WAKE_THREAD
    _WAKE_THREAD = None
    if thread is not None and thread.is_alive():
        try:
            thread.join(timeout=0.3)
        except Exception:
            pass
    return True


def listening_state():
    return {
        "listening": _LISTENING[0],
        "wake_running": bool(_WAKE_THREAD is not None and
                             _WAKE_THREAD.is_alive()),
        "label": ("Listening..." if _LISTENING[0] else
                  ("Hey WAVE sun raha hoon" if load_settings().get(
                      "wake_enabled") else "Mic OFF")),
    }


# ------------------------------------------------------------ setup / mics
def _default_vosk_model_path():
    return Path(config.DATA_DIR) / "voice" / VOSK_MODEL_NAME


def setup_status():
    """What is ready and what is missing. No downloads, no network."""
    settings = load_settings()
    tts_ok, tts_msg = _available(DefaultTTS())
    stt_ok, stt_msg = _available(DefaultSTT())
    try:
        import importlib.util
        vosk_pkg = importlib.util.find_spec("vosk") is not None
    except Exception:
        vosk_pkg = False
    model_path = Path(settings.get("vosk_model_path") or
                      _default_vosk_model_path()).expanduser()
    audio_ok = False
    try:
        import importlib.util
        audio_ok = importlib.util.find_spec("sounddevice") is not None
    except Exception:
        audio_ok = False
    piper_ok, piper_msg = _available(PiperTTS())
    items = []
    if not vosk_pkg:
        items.append({
            "name": "Vosk Python package", "kind": "pip",
            "installed": False, "size_mb": VOSK_PACKAGE_SIZE_MB,
            "command": "{0} -m pip install vosk".format(sys.executable),
            "action": [sys.executable, "-m", "pip", "install", "vosk"],
        })
    else:
        items.append({"name": "Vosk Python package", "kind": "pip",
                      "installed": True, "size_mb": 0, "command": "installed"})
    if not model_path.is_dir():
        items.append({
            "name": "Vosk model {0}".format(VOSK_MODEL_NAME),
            "kind": "model", "installed": False,
            "size_mb": VOSK_MODEL_SIZE_MB,
            "path": str(model_path),
            "command": "download free model: {0}".format(VOSK_MODEL_URL),
            "url": VOSK_MODEL_URL,
        })
    else:
        items.append({"name": "Vosk model", "kind": "model",
                      "installed": True, "size_mb": 0,
                      "path": str(model_path), "command": "installed"})
    if not audio_ok:
        items.append({
            "name": "Microphone library (sounddevice)",
            "kind": "pip", "installed": False, "size_mb": 8,
            "command": "{0} -m pip install sounddevice".format(sys.executable),
            "action": [sys.executable, "-m", "pip", "install",
                       "sounddevice"],
        })
    else:
        items.append({"name": "Microphone library", "kind": "pip",
                      "installed": True, "size_mb": 0,
                      "command": "installed"})
    if not piper_ok:
        items.append({
            "name": "Piper TTS (optional)", "kind": "optional",
            "installed": False, "size_mb": PIPER_SIZE_MB,
            "command": "pip install piper-tts; free .onnx voice model file "
                       "set karo voice.json me piper_model_path",
            "note": piper_msg,
        })
    else:
        items.append({"name": "Piper TTS", "kind": "optional",
                      "installed": True, "size_mb": 0,
                      "command": "installed"})
    return {
        "tts": {"ready": tts_ok, "message": tts_msg,
                "name": getattr(DefaultTTS(), "name", "TTS")},
        "stt": {"ready": stt_ok, "message": stt_msg,
                "name": getattr(DefaultSTT(), "name", "STT")},
        "items": items,
        "model_path": str(model_path),
        "vosk_package": vosk_pkg,
        "audio_library": audio_ok,
        "piper_ready": piper_ok,
    }


def format_setup(status=None):
    status = status or setup_status()
    lines = ["Voice setup status, UD sir:", ""]
    lines.append("  TTS: {0} - {1}".format(
        "READY" if status["tts"]["ready"] else "MISSING",
        status["tts"]["message"]))
    lines.append("  STT: {0} - {1}".format(
        "READY" if status["stt"]["ready"] else "MISSING",
        status["stt"]["message"]))
    lines.append("")
    lines.append("Items:")
    for item in status["items"]:
        mark = "OK" if item.get("installed") else "MISSING"
        size = (" ({0} MB)".format(item["size_mb"])
                if item.get("size_mb") else "")
        lines.append("  [{0}] {1}{2}".format(mark, item["name"], size))
        if not item.get("installed"):
            lines.append("        {0}".format(item.get("command") or ""))
            if item.get("note"):
                lines.append("        Note: {0}".format(item["note"]))
    lines.append("")
    lines.append("Kuch bhi bina poochhe download nahi hota.")
    lines.append("Install ke liye: voice setup --install  (size batakar yes maangega)")
    lines.append("Voice listen: voice listen | Wake: voice wake on | "
                 "TTS: voice tts on")
    return "\n".join(lines)


def install_setup(ask=None, runner=None, downloader=None):
    """On-demand install/download. Asks for each item with its size."""
    status = setup_status()
    missing = [item for item in status["items"]
               if not item.get("installed") and item.get("kind") != "optional"]
    if not missing:
        return "Sab voice items ready hain, UD sir."
    lines = []
    for item in missing:
        size = item.get("size_mb") or 0
        question = (
            "Voice setup: {0} missing hai (about {1} MB). Install/download "
            "karega: {2}. Aage badhna hai? (yes/no): ".format(
                item["name"], size, item.get("command") or ""))
        raw = None
        if ask is not None:
            try:
                raw = ask(item, question)
            except Exception:
                raw = None
        if raw is None:
            console.say(question)
            try:
                raw = input("yes/no: ")
            except (EOFError, KeyboardInterrupt):
                console.say("")
                raw = "no"
        if str(raw).strip().lower() != "yes":
            lines.append("Skip: {0} (koi download nahi hua).".format(
                item["name"]))
            continue
        try:
            if item.get("kind") == "pip":
                command = item.get("action") or []
                if runner is not None:
                    done = runner(command)
                    rc = getattr(done, "returncode", done)
                else:
                    done = subprocess.run(command, capture_output=True,
                                          text=True, timeout=300)
                    rc = done.returncode
                if rc not in (0, None):
                    lines.append("Fail: {0} install nahi hua.".format(
                        item["name"]))
                else:
                    lines.append("OK: {0} install ho gaya.".format(
                        item["name"]))
            elif item.get("kind") == "model":
                target = Path(item["path"])
                if downloader is not None:
                    downloader(item["url"], target)
                    lines.append("OK: model download ho gaya: {0}".format(
                        target))
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    zip_path = target.with_suffix(".zip")
                    urllib.request.urlretrieve(item["url"], str(zip_path))
                    with zipfile.ZipFile(str(zip_path)) as zipped:
                        zipped.extractall(str(target.parent))
                    zip_path.unlink(missing_ok=True)
                    if not target.is_dir():
                        extracted = target.parent / VOSK_MODEL_NAME
                        if extracted.is_dir() and extracted != target:
                            extracted.rename(target)
                    lines.append("OK: model download ho gaya: {0}".format(
                        target))
        except Exception as exc:
            lines.append("Fail: {0} - {1}".format(item["name"], exc))
    return "\n".join(lines) or "Kuch install nahi hua."


def set_setup_runner(runner):
    global _SETUP_RUNNER
    _SETUP_RUNNER = runner


def list_mics(lister=None):
    """List microphone indexes. Never records or stores audio."""
    probe = lister or _MIC_LISTER
    if probe is not None:
        try:
            result = probe()
        except Exception as exc:
            return [], str(exc)
        if isinstance(result, tuple) and len(result) == 2:
            return list(result[0]), str(result[1])
        return list(result or []), ""
    try:
        import sounddevice as sd
        rows = []
        for index, device in enumerate(sd.query_devices()):
            try:
                channels = int(device.get("max_input_channels") or 0)
            except Exception:
                channels = 0
            if channels > 0:
                rows.append({
                    "index": index,
                    "name": str(device.get("name") or "mic"),
                    "channels": channels,
                })
        return rows, ""
    except Exception:
        pass
    lines = []
    command = None
    if shutil.which("arecord"):
        try:
            done = subprocess.run(["arecord", "-l"], capture_output=True,
                                  text=True, timeout=10)
            command = done.stdout or ""
        except Exception:
            command = ""
    if command:
        for line in command.splitlines():
            match = re.match(r"card\s+(\d+):.*device\s+(\d+):\s*(.*)", line)
            if match:
                lines.append({
                    "index": "{0},{1}".format(match.group(1), match.group(2)),
                    "name": match.group(3).strip(), "channels": 1})
        if lines:
            return lines, ""
    return [], (
        "Mic list ke liye sounddevice chahiye: pip install sounddevice "
        "(voice setup dekho). Default device index 0 use hoga.")


def format_mics(rows=None, message=""):
    if rows is None:
        rows, message = list_mics()
    lines = ["Microphones, UD sir:", ""]
    if not rows:
        lines.append("  (koi mic list nahi mili)")
        if message:
            lines.append("  " + message)
    for row in rows:
        lines.append("  [{0}] {1} ({2} input channel)".format(
            row.get("index"), row.get("name"),
            row.get("channels", 1)))
    lines.append("")
    lines.append("Mic badalne ke liye: voice mic <index>")
    return "\n".join(lines)


def set_mic_lister(lister):
    global _MIC_LISTER
    _MIC_LISTER = lister


# ------------------------------------------------------------- CLI helper
def parse_wake_and_command(text):
    return detect_wake(text), strip_wake(text)


def voice_status():
    return settings_summary()
