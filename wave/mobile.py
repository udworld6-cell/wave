"""Mobile link: WAVE GUI live view + phone commands on local LAN (Phase 22).

Python standard library only. No new package, no outside server. The small
HTTP server binds to this PC's LAN address and needs a fresh random token on
every start. Without the token every request gets 401/403. Phone commands go
through the same GUI engine, so the same Risk Warning/approval rules apply.
Password/secret-like text is never placed on the phone page.
"""

import datetime
import ipaddress
import json
import secrets
import socket
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import actionlog, clipboard, config

DEFAULT_PORT = 8787
MAX_MESSAGE_CHARS = 2400
MAX_MESSAGES = 60
PHONE_SEEN_SECONDS = 8.0
_SERVER = None
_LOCK = threading.RLock()
_LAST_SUBMIT = None
_LAST_HOST = None
_REGISTERED_SUBMIT = None


class MobileError(Exception):
    def __init__(self, message, fix=None):
        super().__init__(message)
        self.fix = fix


def _settings_path():
    raw = getattr(config, "MOBILE_FILE", None)
    default = Path(getattr(config, "BASE_DIR", ".")) / "data" / "mobile.json"
    if raw is not None and Path(raw) != default:
        return Path(raw)
    return Path(getattr(config, "DATA_DIR", default.parent)) / "mobile.json"



def default_settings():
    return {"enabled": False, "port": DEFAULT_PORT}


def load_settings():
    settings = default_settings()
    try:
        saved = json.loads(_settings_path().read_text(encoding="utf-8"))
        if isinstance(saved, dict):
            if "port" in saved:
                try:
                    port = int(saved["port"])
                    if 1024 <= port <= 65535:
                        settings["port"] = port
                except (TypeError, ValueError):
                    pass
            if "enabled" in saved:
                settings["enabled"] = bool(saved["enabled"])
    except Exception:
        pass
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


def valid_port(port):
    try:
        value = int(port)
    except (TypeError, ValueError):
        return False
    return 1024 <= value <= 65535


def lan_ip():
    """Best local LAN IPv4 address. No internet connection is opened."""
    candidates = []
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.settimeout(0.2)
            sock.connect(("10.255.255.255", 1))
            candidates.append(sock.getsockname()[0])
        finally:
            sock.close()
    except Exception:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None,
                                       socket.AF_INET):
            candidates.append(info[4][0])
    except Exception:
        pass
    for ip in candidates:
        if not ip or ip.startswith("127.") or ip == "0.0.0.0":
            continue
        try:
            address = ipaddress.ip_address(ip)
        except ValueError:
            continue
        # Only local/LAN addresses: never bind a public internet address.
        if address.is_private or address.is_link_local:
            return ip
    return "127.0.0.1"


def _now():
    return datetime.datetime.now().strftime("%H:%M:%S")


def redact(text):
    """Never put secret-like text on the phone page."""
    raw = str(text or "")
    if clipboard.secret_reason(raw):
        return "[redacted: secret phone page par nahi jayega]"
    return raw


# ------------------------------------------------------------------- page
PAGE_HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="theme-color" content="#000000">
<title>WAVE - Mobile Link</title>
<style>
  * { box-sizing: border-box; }
  body { margin: 0; background: #000000; color: #f5e9d8;
         font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto,
         Arial, sans-serif; }
  header { display: flex; align-items: center; justify-content: space-between;
           padding: 12px 16px; border-bottom: 1px solid #2a1404; }
  .brand { color: #ff8c1a; font-weight: 800; letter-spacing: 2px; }
  .status { color: #ffd27a; font-size: 12px; }
  .hero { text-align: center; padding: 18px 12px 12px; }
  .orb { width: 180px; height: 180px; margin: 0 auto 14px; border-radius: 50%;
         position: relative; background:
           radial-gradient(circle at 50% 50%, #fff7e0 0 4%, #ffd27a 5% 11%,
             #ff8c1a 12% 19%, rgba(255,140,26,0.32) 20% 38%,
             rgba(255,140,26,0.12) 39% 56%, transparent 57%);
         box-shadow: 0 0 40px rgba(255,140,26,0.55),
                     0 0 90px rgba(255,140,26,0.22); animation: pulse 3.2s
                     ease-in-out infinite; }
  .orb:before, .orb:after { content: ""; position: absolute; inset: -14px;
         border-radius: 50%; border: 3px solid rgba(255,140,26,0.65);
         border-left-color: transparent; border-bottom-color: transparent;
         animation: spin 7s linear infinite; }
  .orb:after { inset: -28px; border-color: rgba(255,210,122,0.38);
         border-right-color: transparent; animation-direction: reverse;
         animation-duration: 11s; }
  @keyframes spin { to { transform: rotate(360deg); } }
  @keyframes pulse { 50% { transform: scale(1.03); filter: brightness(1.12); } }
  .greeting { color: #ff8c1a; font-weight: 700; font-size: 18px; }
  .voice { color: #ffd27a; font-size: 12px; margin-top: 3px; }
  .command { color: #fff7ea; font-size: 19px; font-weight: 700;
             margin-top: 6px; word-break: break-word; }
  .pending { color: #ff5a3c; font-size: 12px; margin-top: 5px; min-height: 14px; }
  #chat { padding: 8px 14px 100px; display: flex; flex-direction: column;
          gap: 8px; }
  .msg { padding: 9px 11px; border-radius: 10px; white-space: pre-wrap;
         word-break: break-word; font-size: 14px; line-height: 1.4; }
  .msg.user { align-self: flex-end; background: #2a1606; color: #fff7ea;
              border: 1px solid #8a4a12; max-width: 88%; }
  .msg.assistant { align-self: flex-start; background: #080502;
                   border: 1px solid #3a1d06; color: #f5e9d8; max-width: 94%; }
  .msg.system { align-self: center; color: #a58a6a; font-size: 12px;
                border: 1px dashed #3a1d06; }
  form { position: fixed; left: 0; right: 0; bottom: 0; display: flex;
         gap: 8px; padding: 10px 12px; background: #050301;
         border-top: 1px solid #2a1404; }
  input[type=text] { flex: 1; min-width: 0; background: #0d0803;
                     color: #f5e9d8; border: 1px solid #8a4a12;
                     border-radius: 10px; padding: 11px 12px; font-size: 15px;
                     outline: none; }
  button { background: #ff8c1a; color: #000000; border: 0; border-radius: 10px;
           padding: 10px 14px; font-weight: 800; font-size: 14px; }
  button.mic { background: #3a1d06; color: #ffd27a; }
  button:disabled { opacity: 0.45; }
  .hint { color: #a58a6a; font-size: 11px; text-align: center; padding: 0 12px; }
</style>
</head>
<body>
<header>
  <div class="brand">W A V E</div>
  <div class="status" id="conn">Connecting...</div>
</header>
<section class="hero">
  <div class="orb"></div>
  <div class="greeting">Hello UD sir</div>
  <div class="voice" id="voice">Voice OFF</div>
  <div class="command" id="command">open Jio hotstar in</div>
  <div class="pending" id="pending"></div>
</section>
<section id="chat"></section>
<p class="hint">Sirf local WiFi/LAN. Token ke bina koi access nahi.
Commands PC ke WAVE GUI par same Risk Warning ke saath jaate hain.</p>
<form id="form">
  <input type="text" id="input" placeholder="Command likho..." autocomplete="off">
  <button type="button" class="mic" id="mic" title="Bolkar command">&#127908;</button>
  <button type="submit" id="send">Send</button>
</form>
<script>
(function () {
  var params = new URLSearchParams(location.search);
  var TOKEN = params.get("token") || "";
  var chat = document.getElementById("chat");
  var conn = document.getElementById("conn");
  var input = document.getElementById("input");
  var voiceEl = document.getElementById("voice");
  var cmdEl = document.getElementById("command");
  var pendEl = document.getElementById("pending");
  var lastCount = -1;
  function withToken(path) {
    return path + (path.indexOf("?") >= 0 ? "&" : "?") + "token=" +
      encodeURIComponent(TOKEN);
  }
  function render(state) {
    conn.textContent = state.phone_connected ? "Phone juda hai" : "Connected";
    voiceEl.textContent = state.voice_text || "Hello UD sir";
    cmdEl.textContent = state.command_text || "open Jio hotstar in";
    pendEl.textContent = state.pending || "";
    var key = (state.messages || []).length + ":" +
      ((state.messages || []).slice(-1)[0] || {}).time_badge;
    if (key === lastCount) { return; }
    lastCount = key;
    chat.textContent = "";
    (state.messages || []).forEach(function (m) {
      var div = document.createElement("div");
      div.className = "msg " + (m.role || "assistant");
      var who = m.role === "user" ? "UD sir" :
                (m.role === "assistant" ? "WAVE" : "System");
      div.textContent = who + ": " + (m.text || "");
      chat.appendChild(div);
    });
    window.scrollTo(0, document.body.scrollHeight);
  }
  async function refresh() {
    try {
      var res = await fetch(withToken("/api/state"), {cache: "no-store"});
      if (!res.ok) { throw new Error("HTTP " + res.status); }
      render(await res.json());
    } catch (e) {
      conn.textContent = "Connection band";
    }
  }
  async function sendCommand(text) {
    if (!text.trim()) { return; }
    try {
      var res = await fetch(withToken("/api/command"), {
        method: "POST", headers: {"Content-Type": "application/json"},
        body: JSON.stringify({text: text})
      });
      var data = await res.json();
      if (!res.ok) { pendEl.textContent = data.error || "Command nahi gaya"; }
    } catch (e) {
      conn.textContent = "Connection band";
    }
    refresh();
  }
  document.getElementById("form").addEventListener("submit", function (ev) {
    ev.preventDefault();
    var text = input.value.trim();
    input.value = "";
    sendCommand(text);
  });
  var mic = document.getElementById("mic");
  var SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!SR) {
    mic.disabled = true;
    mic.title = "Browser me speech-to-text nahi hai";
  } else {
    var rec = new SR();
    rec.lang = "en-IN";
    rec.interimResults = false;
    rec.maxAlternatives = 1;
    mic.addEventListener("click", function () {
      try { rec.start(); mic.textContent = "..."; } catch (e) {}
    });
    rec.onresult = function (ev) {
      mic.innerHTML = "&#127908;";
      var text = ev.results[0][0].transcript;
      input.value = text;
      sendCommand(text);
    };
    rec.onerror = function () { mic.innerHTML = "&#127908;"; };
    rec.onend = function () { mic.innerHTML = "&#127908;"; };
  }
  refresh();
  setInterval(refresh, 1200);
})();
</script>
</body>
</html>
"""


# --------------------------------------------------------------- server
class MobileHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, handler):
        super().__init__(address, handler)
        self.mobile = None

    def log_message(self, *_args):
        """Never log request URLs: they can contain the token."""
        return


class MobileHandler(BaseHTTPRequestHandler):
    server_version = "WAVEMobile/1.0"
    sys_version = ""

    def log_message(self, *_args):
        return

    def _mobile(self):
        return getattr(self.server, "mobile", None)

    def _token(self):
        parsed = urllib.parse.urlsplit(self.path)
        query = urllib.parse.parse_qs(parsed.query)
        token = (query.get("token") or [""])[0]
        if not token:
            token = self.headers.get("X-Wave-Token") or ""
        return parsed.path, token

    def _auth(self):
        mobile = self._mobile()
        if mobile is None or not mobile.token:
            return 503
        _path, token = self._token()
        if not token:
            return 401
        try:
            if not secrets.compare_digest(str(token), str(mobile.token)):
                return 403
        except Exception:
            return 403
        return 0

    def _send(self, code, body, content_type="text/plain; charset=utf-8"):
        if isinstance(body, str):
            body = body.encode("utf-8")
        try:
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            self.wfile.write(body)
        except Exception:
            pass

    def _denied(self, code):
        if code == 401:
            self._send(401, "Unauthorized: token chahiye.")
        else:
            self._send(403, "Forbidden: token galat hai.")

    def do_GET(self):
        mobile = self._mobile()
        if mobile is None:
            self._send(503, "Mobile link OFF hai.")
            return
        code = self._auth()
        if code:
            self._denied(code)
            return
        path, _token = self._token()
        mobile.mark_seen()
        if path in ("/", "/index.html"):
            self._send(200, PAGE_HTML, "text/html; charset=utf-8")
            return
        if path == "/api/state":
            self._send(200, json.dumps(mobile.state(), ensure_ascii=False),
                       "application/json; charset=utf-8")
            return
        self._send(404, "Not found")

    def do_POST(self):
        mobile = self._mobile()
        if mobile is None:
            self._send(503, "Mobile link OFF hai.")
            return
        code = self._auth()
        if code:
            self._denied(code)
            return
        path, _token = self._token()
        if path != "/api/command":
            self._send(404, "Not found")
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except (TypeError, ValueError):
            length = 0
        if length <= 0 or length > 8000:
            self._send(400, json.dumps({"ok": False, "error":
                       "Command body theek nahi hai."}),
                       "application/json; charset=utf-8")
            return
        try:
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            text = str((payload or {}).get("text") or "").strip()
        except Exception:
            self._send(400, json.dumps({"ok": False, "error":
                       "JSON theek nahi hai."}),
                       "application/json; charset=utf-8")
            return
        mobile.mark_seen()
        result = mobile.submit_command(text)
        status = 200 if result.get("ok") else 400
        self._send(status, json.dumps(result, ensure_ascii=False),
                   "application/json; charset=utf-8")


class MobileServer:
    """One local HTTP server instance with a fresh random token per start."""

    def __init__(self, host=None, port=None, submit=None):
        self.host = host
        self.requested_port = int(port) if port is not None else DEFAULT_PORT
        self.port = self.requested_port
        self.token = None
        self.httpd = None
        self.thread = None
        self.running = False
        self.submit = submit or self._default_submit
        self.messages = []
        self.voice_text = "Hello UD sir"
        self.voice_state = "Hello UD sir"
        self.command_text = "open Jio hotstar in"
        self.pending = ""
        self.last_seen = 0.0
        self.started_at = 0.0
        self._lock = threading.RLock()
        self._version = 0

    def _default_submit(self, text):
        """Fallback engine (CLI): run same cli.handle and publish reply."""
        try:
            from . import cli, store
            import contextlib
            import io
            data = getattr(self, "data", None) or store.default_data()
            buffer = io.StringIO()
            with contextlib.redirect_stdout(buffer):
                cli.handle(text, data)
            output = buffer.getvalue().strip()
            if output:
                self.publish_reply(output)
            return True
        except Exception as exc:
            self.publish_system("Phone command fail: {0}".format(exc))
            return False

    def start(self, port=None, token=None):
        with self._lock:
            if self.running:
                return self.info()
            selected = self.requested_port if port is None else int(port)
            host = self.host or lan_ip()
            new_token = token or secrets.token_urlsafe(24)
            try:
                httpd = MobileHTTPServer((host, selected), MobileHandler)
            except OSError as exc:
                raise MobileError(
                    "Mobile server port {0} par start nahi hua: {1}".format(
                        selected, exc),
                    "mobile port <other> (jaise 8788) try karo") from None
            httpd.mobile = self
            self.httpd = httpd
            self.host = host
            self.port = int(httpd.server_address[1])
            self.token = new_token
            self.running = True
            self.started_at = time.time()
            self.last_seen = 0.0
            self.thread = threading.Thread(
                target=httpd.serve_forever, kwargs={"poll_interval": 0.15},
                daemon=True, name="wave-mobile-http")
            self.thread.start()
            return self.info()

    def stop(self):
        with self._lock:
            if not self.running:
                self.token = None
                return True
            self.running = False
            httpd = self.httpd
            thread = self.thread
            self.httpd = None
            self.thread = None
            self.token = None
            self._version += 1
        try:
            if httpd is not None:
                httpd.shutdown()
                httpd.server_close()
        except Exception:
            pass
        try:
            if thread is not None and thread.is_alive():
                thread.join(timeout=1.0)
        except Exception:
            pass
        return True

    def link(self):
        if not self.running or not self.token:
            return ""
        host = self.host or lan_ip()
        if host in ("0.0.0.0", "::"):
            host = lan_ip()
        return "http://{0}:{1}/?token={2}".format(host, self.port, self.token)

    def info(self):
        with self._lock:
            return {
                "running": bool(self.running),
                "host": self.host or "",
                "port": self.port,
                "token": self.token or "",
                "link": self.link(),
                "phone_connected": self.phone_connected(),
                "status": self.status_text(),
            }

    def mark_seen(self):
        self.last_seen = time.time()
        self._version += 1

    def phone_connected(self):
        return bool(self.running and self.last_seen and
                    (time.time() - self.last_seen) <= PHONE_SEEN_SECONDS)

    def status_text(self):
        with self._lock:
            if not self.running:
                return "OFF"
            if self.phone_connected():
                return "Phone juda hai"
            return "ON - phone ka intezaar"

    def _bump(self):
        self._version += 1

    def _append(self, role, text, source=""):
        clean = redact(text)
        clean = str(clean or "").strip()
        if not clean:
            return None
        if len(clean) > MAX_MESSAGE_CHARS:
            clean = clean[:MAX_MESSAGE_CHARS - 3] + "..."
        message = {
            "role": role, "text": clean, "source": source,
            "time": _now(), "time_badge": "{0:.6f}".format(time.time()),
        }
        with self._lock:
            if role == "user" and self.messages:
                last = self.messages[-1]
                if (last.get("role") == "user" and last.get("text") == clean
                        and (time.time() - getattr(
                            self, "_last_user_ts", 0)) < 4.0):
                    last["source"] = source or last.get("source") or "gui"
                    self._bump()
                    return last
            self.messages.append(message)
            self._trim_locked()
            if role == "user":
                self._last_user_ts = time.time()
                self.command_text = clean
            self._bump()
        return message

    def _trim_locked(self):
        if len(self.messages) > MAX_MESSAGES:
            self.messages = self.messages[-MAX_MESSAGES:]

    def publish_user(self, text, source="gui"):
        return self._append("user", text, source=source)

    def publish_reply(self, text):
        with self._lock:
            self.pending = ""
        return self._append("assistant", text)

    def publish_system(self, text):
        return self._append("system", text)

    def publish_pending(self, text):
        with self._lock:
            self.pending = redact(text)
            self._bump()

    def clear_pending(self):
        with self._lock:
            self.pending = ""
            self._bump()

    def set_voice(self, text, state=None):
        with self._lock:
            self.voice_text = redact(text or "Hello UD sir")
            if state is not None:
                self.voice_state = redact(state)
            self._bump()

    def set_command(self, text):
        with self._lock:
            self.command_text = redact(text or "open Jio hotstar in")
            self._bump()

    def submit_command(self, text):
        raw = str(text or "").strip()
        if not raw:
            return {"ok": False, "error": "Command khali hai."}
        if len(raw) > 2000:
            return {"ok": False, "error": "Command bahut lamba hai (2000 max)."}
        if clipboard.secret_reason(raw):
            return {"ok": False, "error":
                    "Refused: password/secret phone command me nahi bhejunga."}
        self.publish_user(raw, source="phone")
        try:
            accepted = self.submit(raw)
        except Exception as exc:
            self.publish_system("Phone command fail: {0}".format(exc))
            return {"ok": False, "error": "Engine fail hua."}
        if accepted is False:
            self.publish_system("WAVE busy hai, UD sir. Thodi der baad try karo.")
            return {"ok": True, "accepted": False}
        return {"ok": True, "accepted": True}

    def state(self):
        with self._lock:
            if len(self.messages) > MAX_MESSAGES:
                self._trim_locked()
            return {
                "app": "WAVE", "greeting": "Hello UD sir",
                "voice_text": self.voice_text,
                "voice_state": self.voice_state,
                "command_text": self.command_text,
                "pending": self.pending,
                "messages": [dict(item) for item in self.messages],
                "running": bool(self.running),
                "phone_connected": self.phone_connected(),
                "version": self._version,
            }


# --------------------------------------------------------- module helpers
def _default_submit(text):
    return MobileServer()._default_submit(text)


def register_submit(callback):
    """GUI registers its engine submit here so `/mobile on` uses GUI."""
    global _REGISTERED_SUBMIT
    _REGISTERED_SUBMIT = callback
    return True


def unregister_submit(callback=None):
    global _REGISTERED_SUBMIT
    if callback is None or _REGISTERED_SUBMIT == callback:
        _REGISTERED_SUBMIT = None
    return True


def get_registered_submit():
    return _REGISTERED_SUBMIT


def start(port=None, host=None, submit=None, save=True, token=None):
    """Start the local LAN server with a fresh random token."""
    global _SERVER, _LAST_SUBMIT, _LAST_HOST
    with _LOCK:
        if _SERVER is not None and _SERVER.running:
            _SERVER.stop()
        settings = load_settings()
        if port is None:
            requested = settings.get("port") or DEFAULT_PORT
        else:
            requested = int(port)
            if requested != 0 and not valid_port(requested):
                raise MobileError(
                    "Port 1024 se 65535 ke beech hona chahiye.",
                    "mobile port 8787")
        if host is None:
            host = _LAST_HOST or lan_ip()
        callback = submit if submit is not None else (
            _LAST_SUBMIT or _REGISTERED_SUBMIT)
        server = MobileServer(host=host, port=requested, submit=callback)
        info = server.start(token=token)
        _SERVER = server
        _LAST_SUBMIT = callback
        _LAST_HOST = host
        if save:
            saved_port = info["port"] if info["port"] >= 1024 else settings[
                "port"]
            update_setting("enabled", True)
            update_setting("port", saved_port)
        actionlog.record("mobile", "start",
                         "port={0}".format(info["port"]))
        return info


def stop(save=True):
    global _SERVER, _LAST_SUBMIT, _LAST_HOST
    with _LOCK:
        server = _SERVER
        _SERVER = None
        _LAST_SUBMIT = None
        _LAST_HOST = None
        if server is not None:
            server.stop()
        if save:
            update_setting("enabled", False)
        actionlog.record("mobile", "stop", "stopped")
        return True


def get_server():
    return _SERVER


def server_running():
    server = _SERVER
    return bool(server is not None and server.running)


def status():
    server = _SERVER
    if server is not None and server.running:
        return server.info()
    settings = load_settings()
    return {
        "running": False, "host": "", "port": settings.get("port"),
        "token": "", "link": "", "phone_connected": False, "status": "OFF",
    }


def status_text():
    info = status()
    if not info.get("running"):
        return ("Mobile link: OFF\nPort: {0}\n"
                "On karne ke liye: mobile on ya GUI MOBILE LINK tab.").format(
                    info.get("port") or DEFAULT_PORT)
    lines = [
        "Mobile link: ON",
        "Link (phone browser me kholo): {0}".format(info["link"]),
        "Port: {0} | Token: {1}".format(info["port"], info["token"]),
        "Status: {0}".format(info["status"]),
        "Sirf local WiFi/LAN. Band karne ke liye: mobile off",
    ]
    return "\n".join(lines)


def set_port(port):
    """Save the port in data/mobile.json; restart if server is running."""
    if not valid_port(port):
        raise MobileError("Port 1024 se 65535 ke beech hona chahiye.",
                          "mobile port 8787")
    value = int(port)
    update_setting("port", value)
    restarted = False
    info = status()
    if server_running():
        host = _LAST_HOST
        submit = _LAST_SUBMIT
        stop(save=False)
        try:
            info = start(port=value, host=host, submit=submit, save=True)
        except MobileError:
            update_setting("enabled", False)
            raise
        restarted = True
        info = dict(info)
        info["restarted"] = True
    else:
        info = {"running": False, "port": value, "link": "",
                "token": "", "restarted": False,
                "phone_connected": False, "status": "OFF"}
    return info


def publish_user(text, source="gui"):
    server = _SERVER
    if server is not None and server.running:
        return server.publish_user(text, source=source)
    return None


def publish_reply(text):
    server = _SERVER
    if server is not None and server.running:
        return server.publish_reply(text)
    return None


def publish_system(text):
    server = _SERVER
    if server is not None and server.running:
        return server.publish_system(text)
    return None


def publish_pending(text):
    server = _SERVER
    if server is not None and server.running:
        return server.publish_pending(text)
    return None


def clear_pending():
    server = _SERVER
    if server is not None and server.running:
        return server.clear_pending()
    return None


def set_voice(text, state=None):
    server = _SERVER
    if server is not None and server.running:
        return server.set_voice(text, state=state)
    return None


def set_command(text):
    server = _SERVER
    if server is not None and server.running:
        return server.set_command(text)
    return None


def reset_state():
    """Tests only: stop server and clear module globals."""
    global _SERVER, _LAST_SUBMIT, _LAST_HOST, _REGISTERED_SUBMIT
    with _LOCK:
        if _SERVER is not None:
            _SERVER.stop()
        _SERVER = None
        _LAST_SUBMIT = None
        _LAST_HOST = None
        _REGISTERED_SUBMIT = None
    return True


# Friendly aliases.
start_server = start
stop_server = stop
mobile_status = status
