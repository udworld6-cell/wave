"""Display-free logic for the WAVE GUI.

The tkinter window lives in `wave.gui_app`. Everything that can be tested
without a screen lives here:

- `route()` turns a typed line into a command, an agent question, or a
  GUI action.
- `Gate` checks the password with the same hash and lockout as the CLI.
- `GuiEngine` runs the same `cli.handle()` loop as the CLI, in a worker
  thread, and captures its printed output.
- `status_snapshot()` and `format_status()` build the status strip text.

No tkinter import in this file, so tests run on a headless machine.
"""

import builtins
import contextlib
import io
import queue
import threading
import time

from . import (
    agents, auth, checkpoints, clipboard, coder, cli, config, gods_eye,
    inspector, memory, mobile, notify, osint_addons, pc_control, providers,
    research, risk, store, usage, voice, web_control,
)
from .tools import get as get_tool

MAX_REPLY = 6000

# Phase 20 JARVIS theme: pure black + orange/gold glow.
JARVIS_THEME = {
    "bg": "#000000", "black": "#000000", "panel": "#080502",
    "orange": "#ff8c1a", "orange_bright": "#ffb04a",
    "gold": "#ffd27a", "dim_orange": "#8a4a12",
    "text": "#f5e9d8", "dim": "#a58a6a", "error": "#ff5a3c",
}
NAV_ITEMS = (
    ("home", "Home", "\u2302"),
    ("chat", "Chat", "\u2726"),
    ("dashboard", "Dashboard", "\u25a6"),
)
QUICK_TABS = (
    ("voice", "VOICE"), ("signin", "SIGN IN"), ("osint", "OSINT"),
    ("inspect", "INSPECT"), ("memory", "MEMORY"),
    ("checkpoints", "CHECKPOINTS"), ("research", "RESEARCH"),
    ("pc", "PC"), ("gods", "GOD'S EYE"), ("mobile", "MOBILE LINK"),
)

SLASH_COMMANDS = {
    "/help": "help",
    "/settings": "@settings",
    "/browser": "browser",
    "/memory": "memory",
    "/inspect": "inspect",
    "/act": "act",
    "/plan": "plan",
    "/auto": "auto",
    "/work": "work",
    "/rules": "rules",
    "/checkpoints": "checkpoints",
    "/checkpoint": "checkpoint",
    "/undo": "undo",
    "/model": "model",
    "/mcp": "mcp",
    "/research": "research",
    "/osint": "osint",
    "/godseye": "gods-eye",
    "/gods-eye": "gods-eye",
    "/god's-eye": "gods-eye",
    "/geoview": "gods-eye",
    "/pc": "pc",
    "/autostart": "autostart",
    "/stop": "pc stop",
    "/resume": "pc resume",
    "/signin": "web login",
    "/sites": "site",
    "/sessions": "session",
    "/web": "web",
    "/voice": "voice",
    "/clip": "clip",
    "/clipboard": "clip",
    "/notify": "notify",
    "/usage": "usage",
    "/agents": "agents",
    "/mobile": "mobile",
    "/mobilelink": "mobile",
    "/gui": "@gui",
    "/cli": "@cli",
    "/exit": "exit",
    "/quit": "exit",
}


class CheckpointPanel:
    """Logic behind the CHECKPOINTS panel in the GUI."""

    def items(self):
        try:
            return checkpoints.list_records(coder.workspace())
        except Exception:
            return []

    def format_item(self, record, width=26):
        label = str(record.get("label") or "")
        if len(label) > width:
            label = label[:width] + " ..."
        time_text = str(record.get("time") or "")
        if len(time_text) >= 19:
            time_text = time_text[11:19]
        return "{0}  {1}  {2} files  {3}".format(
            record.get("id"), time_text, record.get("files"), label)

    def restore(self, checkpoint_id):
        return checkpoints.restore(coder.workspace(), checkpoint_id)


def model_options(data):
    """Dropdown choices: every provider and its default models."""
    ai = (data or {}).get("ai") or {}
    provider = str(ai.get("provider") or "").strip().lower()
    options = []
    if provider and provider in providers.names():
        try:
            model = ai.get("model") or providers.defaults(provider)[0]
        except Exception:
            model = ai.get("model") or ""
        if model:
            options.append("{0} / {1}".format(provider, model))
    for name in providers.names():
        try:
            choices = providers.defaults(name)
        except Exception:
            continue
        for model in choices:
            label = "{0} / {1}".format(name, model)
            if label not in options:
                options.append(label)
    return options


def parse_model_option(label):
    """Turn 'provider / model' back into (provider, model) or None."""
    text = str(label or "").strip()
    if " / " not in text:
        return None
    provider, model = text.split(" / ", 1)
    provider = provider.strip().lower()
    model = model.strip()
    if not provider or not model or provider not in providers.names():
        return None
    return provider, model


class ResearchPanel:
    """Logic behind the RESEARCH panel in the GUI."""

    def latest(self):
        try:
            return research.latest_report()
        except Exception:
            return None

    def format(self, report):
        if not report:
            return "No research yet. Run: research <topic>"
        lines = [
            str(report.get("topic") or "?"),
            "Date: {0} | Sources: {1} | Mode: {2}".format(
                report.get("date") or "?",
                len(report.get("sources") or []),
                "deep" if report.get("deep") else "standard"),
            "",
        ]
        for question in (report.get("questions") or [])[:4]:
            lines.append("- " + str(question))
        conclusion = report.get("conclusion") or []
        if conclusion:
            lines.extend(["", "Conclusion:", str(conclusion[0])[:300]])
        if report.get("report_path"):
            lines.extend(["", "Report: " + str(report["report_path"])])
        return "\n".join(lines)[:1500]


class OsintPanel:
    """Logic behind the OSINT add-ons panel in the GUI."""

    def latest(self):
        try:
            return osint_addons.latest_result()
        except Exception:
            return None

    def format(self, result):
        if not result:
            return ("No OSINT result yet.\n"
                    "Run: osint subdomains <domain> or self check.")
        kind = result.get("kind") or ""
        if kind in ("self-username", "self-email"):
            key = "email" if kind == "self-email" else "username"
            lines = [
                "Self-check {0}: {1}".format(key, result.get(key)),
                "Checked: {0} site(s) | Found: {1} | Blocked: {2}".format(
                    result.get("checked", 0), result.get("found_count", 0),
                    result.get("blocked_count", 0)),
                "",
            ]
            for item in (result.get("results") or [])[:8]:
                lines.append("- {0}: {1} — {2}".format(
                    item.get("site"), item.get("status"),
                    item.get("link")))
            return "\n".join(lines)[:1500]
        lines = [
            "OSINT: {0}".format(result.get("domain") or "?"),
            "Hosts: {0} | IPs: {1} | Pages: {2}".format(
                result.get("host_count", len(result.get("hosts") or [])),
                result.get("ip_count", len(result.get("ips") or [])),
                len(result.get("pages") or [])),
            "",
        ]
        for item in (result.get("hosts") or [])[:8]:
            lines.append("- {0} — {1}".format(
                item.get("host"), item.get("link")))
        modules = result.get("modules") or {}
        if modules:
            lines.append("")
            lines.append("Free modules: " + ", ".join(
                "{0}={1}".format(name, item.get("status"))
                for name, item in sorted(modules.items())[:6]))
        return "\n".join(lines)[:1500]


class InspectorPanel:
    """Logic behind the small Inspector panel in the GUI."""

    def latest(self):
        try:
            return inspector.latest_report()
        except Exception:
            return None

    def format(self, report):
        if not report:
            return "No report yet. Run: inspect <path-or-url>"
        details = report.get("details") or {}
        lines = [
            str(report.get("app_name") or "?"),
            "Kind: {0}".format(report.get("kind") or "?"),
            "Format: {0}".format(report.get("format") or report.get("kind") or "?"),
            "",
            str(report.get("summary") or ""),
        ]
        permissions = details.get("permissions") or []
        if permissions:
            lines.append("")
            lines.append("Permissions: {0}".format(
                ", ".join(permissions[:8]) or "-"))
        components = details.get("components") or []
        exported = details.get("exported_components") or []
        if components:
            lines.append("Components: {0} ({1} exported)".format(
                len(components), len(exported)))
        findings = report.get("findings") or []
        if findings:
            lines.append("")
            lines.append("Findings:")
            for item in findings[:12]:
                lines.append("- [{0}] {1}".format(
                    str(item.get("risk") or "info").upper(),
                    item.get("title") or item.get("id")))
        limitations = report.get("limitations") or []
        if limitations:
            lines.append("")
            lines.append("Limitations:")
            for item in limitations[:8]:
                lines.append("- {0}".format(item))
        screens = report.get("screens") or []
        if screens:
            lines.append("")
            lines.append("Screens:")
            for item in screens[:4]:
                lines.append("- {0}".format(item))
        plan = report.get("plan") or {}
        if plan.get("goal"):
            lines.append("")
            lines.append("Plan: {0}".format(plan["goal"]))
        path = report.get("_report_path") or report.get("report_path")
        if path:
            lines.append("")
            lines.append("Report: {0}".format(path))
        return "\n".join(lines)[:4000]


class UsageCard:
    """Small kharch/token card for the GUI Dashboard (local only)."""

    def today(self):
        return usage.today()

    def today_text(self):
        return "USAGE AAJ: " + usage.format_bucket(
            usage.today(), label="").strip()

    def total_text(self):
        return "USAGE TOTAL: " + usage.format_bucket(
            usage.totals(), label="").strip()

    card_text = today_text

    def summary(self):
        return usage.format_summary(period="all")


class AgentsPanel:
    """Display-free model for multi-agent helper status in the GUI."""

    def status(self):
        return agents.last_status()

    def summary(self):
        return agents.status_summary()

    def helpers(self):
        return [dict(item) for item in
                (agents.last_status().get("helpers") or [])]


class MobilePanel:
    """Display-free model for the GUI MOBILE LINK panel (Phase 22)."""

    def state(self):
        info = mobile.status()
        return {
            "running": bool(info.get("running")),
            "link": info.get("link") or "",
            "port": info.get("port"),
            "status": info.get("status") or "OFF",
            "connected": bool(info.get("phone_connected")),
            "token": info.get("token") or "",
        }

    def status_text(self):
        st = self.state()
        if not st["running"]:
            return "OFF"
        return st["status"] if not st["connected"] else "Phone juda hai"

    def link(self):
        return self.state()["link"]

    def button_text(self):
        return "Mobile link: ON" if self.state()["running"] else \
            "Mobile link: OFF"

    def card_text(self):
        st = self.state()
        lines = ["MOBILE LINK: {0}".format(self.status_text())]
        if st["running"]:
            lines.append("Link: " + st["link"])
            lines.append("Port: {0} (data/mobile.json)".format(st["port"]))
        else:
            lines.append("Port: {0} (data/mobile.json)".format(st["port"]))
            lines.append("ON karne par sirf local LAN par server chalega.")
        return "\n".join(lines)

    def summary(self):
        return "MOBILE: {0}".format(self.status_text())


class JarvisPanel:
    """Display-free model for the Phase 20 JARVIS shell (nav + sphere text)."""

    def __init__(self):
        self.view = "home"

    def nav_items(self):
        return [{"id": key, "label": label, "icon": icon,
                 "active": key == self.view}
                for key, label, icon in NAV_ITEMS]

    def switch(self, name):
        name = str(name or "").strip().lower()
        if name in ("home", "chat", "dashboard"):
            self.view = name
        return self.view

    def quick_tabs(self):
        return [{"id": key, "label": label} for key, label in QUICK_TABS]

    def tile_target(self, tab_id):
        """Dashboard tile opens Chat and selects that feature tab."""
        ids = {key for key, _label in QUICK_TABS}
        if tab_id not in ids:
            return ("chat", "")
        return ("chat", tab_id)

    def voice_state_text(self, settings=None, listening=None, dots=0,
                         greeting="Hello UD sir"):
        """Text shown under the sphere: greeting / listening / wake state."""
        if settings is None:
            try:
                from . import voice
                settings = voice.load_settings()
            except Exception:
                settings = {}
        if listening is None:
            try:
                from . import voice
                listening = voice.listening_state().get("listening")
            except Exception:
                listening = False
        if not settings.get("enabled", True):
            return "Voice OFF"
        if listening:
            return "Listening" + "." * (int(dots) % 4)
        if settings.get("wake_enabled"):
            return "Hey WAVE sun raha hoon"
        return greeting

    voice_text = voice_state_text

    def summary(self):
        return "JARVIS shell: view={0} | nav={1}".format(
            self.view, " | ".join(label for _k, label, _i in NAV_ITEMS))


class SignInPanel:
    """Display-free model for the GUI SIGN IN cards."""

    def cards(self):
        return [web_control.card_info(site["id"])
                for site in web_control.list_sites()]

    def state(self, site_id):
        return web_control.card_state(site_id)

    def summary(self):
        lines = ["Sign-in cards, UD sir:"]
        for card in self.cards():
            lines.append("  {0}  [{1}]".format(
                card["title"], card["button"]))
        lines.append("WAVE password kabhi nahi dekhega ya save karega.")
        return "\n".join(lines)


class VoicePanel:
    """Display-free model for the GUI voice controls (no tkinter here)."""

    def state(self):
        settings = voice.load_settings()
        listening = voice.listening_state()
        return {
            "voice_enabled": bool(settings.get("enabled")),
            "greeting_enabled": bool(settings.get("greeting_enabled")),
            "wake_enabled": bool(settings.get("wake_enabled")),
            "tts_enabled": bool(settings.get("tts_enabled")),
            "listening": bool(listening.get("listening")),
            "wake_running": bool(listening.get("wake_running")),
            "label": listening.get("label") or "Mic OFF",
            "language": settings.get("language"),
            "device": settings.get("device"),
        }

    def mic_line(self):
        return "voice listen"

    def summary(self):
        s = self.state()
        return "\n".join([
            "VOICE (free/local only):",
            "  Voice: {0} | TTS reply: {1}".format(
                "ON" if s["voice_enabled"] else "OFF",
                "ON" if s["tts_enabled"] else "OFF"),
            "  Wake word 'Hey WAVE': {0}".format(
                "ON" if s["wake_enabled"] else "OFF"),
            "  State: {0}".format(s["label"]),
            "  Language: {0} | Mic: {1}".format(s["language"], s["device"]),
            "Mic audio save ya upload nahi hota.",
        ])


class GodsEyePanel:
    """Logic behind the GOD'S EYE VIEW tab/window (no tkinter here)."""

    LAYER_ORDER = ("quakes", "weather", "sats", "webcams", "flights",
                   "ships")

    def __init__(self):
        self.enabled = {
            "quakes": True, "weather": True, "sats": True,
            "webcams": True, "flights": True, "ships": False,
        }
        self.results = {}

    def layers(self):
        return gods_eye.list_layers()

    def toggle(self, layer_id, value=None):
        info = gods_eye.LAYER_MAP.get(layer_id)
        if not info:
            return False
        if not info.get("free"):
            self.enabled[layer_id] = False
            return False
        if value is None:
            value = not self.enabled.get(layer_id, False)
        self.enabled[layer_id] = bool(value)
        return self.enabled[layer_id]

    def visible_items(self):
        items = []
        for layer_id in self.LAYER_ORDER:
            if layer_id == "ships" or not self.enabled.get(layer_id):
                continue
            result = self.results.get(layer_id) or {}
            items.extend(result.get("items") or [])
        return items

    def refresh(self, fresh=False, fetcher=None, now=None, city=None,
                period="day", min_mag=0.0, sat_name=None, group="stations",
                limit=150):
        """Load every enabled layer; one failure never stops the rest."""
        layers = []
        for layer_id in self.LAYER_ORDER:
            info = gods_eye.LAYER_MAP.get(layer_id) or {}
            if not info.get("free"):
                result = gods_eye.ships_result()
                self.results[layer_id] = result
                layers.append(result)
                continue
            if not self.enabled.get(layer_id):
                continue
            try:
                if layer_id == "weather":
                    if not str(city or "").strip():
                        result = gods_eye._base_result(
                            "weather", source="Open-Meteo (CC BY 4.0)",
                            limitation="City do: weather <city> ya GUI me city likho")
                    else:
                        result = gods_eye.fetch_weather(
                            city, fresh=fresh, fetcher=fetcher, now=now)
                elif layer_id == "quakes":
                    result = gods_eye.fetch_quakes(
                        period=period, min_mag=min_mag, fresh=fresh,
                        fetcher=fetcher, now=now, limit=limit)
                elif layer_id == "sats":
                    result = gods_eye.fetch_satellites(
                        name=sat_name, group=group, fresh=fresh,
                        fetcher=fetcher, now=now, limit=limit)
                elif layer_id == "webcams":
                    result = gods_eye.fetch_webcams(
                        fresh=fresh, fetcher=fetcher, now=now, limit=limit)
                elif layer_id == "flights":
                    result = gods_eye.fetch_flights(
                        fresh=fresh, fetcher=fetcher, now=now, limit=limit)
                else:
                    continue
            except Exception as exc:
                result = gods_eye._base_result(
                    layer_id, error=str(exc),
                    limitation="Layer fail hua: {0}".format(str(exc)[:180]))
            self.results[layer_id] = result
            layers.append(result)
        return layers

    def summary(self):
        lines = ["GOD'S EYE VIEW (local, free feeds only)", ""]
        for info in self.layers():
            layer_id = info["id"]
            state = "ON" if self.enabled.get(layer_id) else "off"
            if not info.get("free"):
                state = "OFF (limitation)"
            result = self.results.get(layer_id) or {}
            count = result.get("count")
            extra = " | {0} item(s)".format(count) if count else ""
            lines.append("  {0:<9} {1:<16} {2}{3}".format(
                layer_id, info["name"], state, extra))
        lines.append("")
        lines.append("Open the God's Eye View window for the map.")
        disabled = [item for item in self.layers() if not item.get("free")]
        for item in disabled:
            lines.append("Limitation ({0}): {1}".format(
                item["id"], item["detail"]))
        return "\n".join(lines)[:2000]


class MemoryPanel:
    """Logic behind the small Memory panel in the GUI."""

    def __init__(self, data=None):
        self.data = data

    def count(self):
        try:
            return memory.count()
        except Exception:
            return 0

    def items(self, query="", limit=50):
        query = (query or "").strip()
        try:
            if query:
                return memory.search(query, limit=limit)
            return memory.list_memories(limit=limit)
        except Exception:
            return []

    def forget(self, memory_id):
        try:
            return memory.forget(memory_id)
        except Exception:
            return False

    def format_item(self, item, width=64):
        text = str(item.get("text") or "")
        if len(text) > width:
            text = text[:width] + " ..."
        return "#{0} [{1}] {2}".format(
            item.get("id"), item.get("kind", "note"), text)


# ------------------------------------------------------------------ routing
def route(line):
    """Return (kind, text).

    kind is one of: empty, command, ask, settings, gui, cli, exit, unknown.
    """
    text = (line or "").strip()
    if not text:
        return ("empty", "")

    if text.startswith("/"):
        parts = text.split(None, 1)
        name = parts[0].lower()
        rest = parts[1].strip() if len(parts) > 1 else ""
        target = SLASH_COMMANDS.get(name)
        if target is None:
            return ("unknown", text)
        if target == "exit":
            return ("exit", "")
        if target.startswith("@"):
            return (target[1:], rest)
        return ("command", (target + " " + rest).strip())

    first = text.split(None, 1)[0].lower()
    if first == "gui":
        return ("gui", text)
    if first == "cli":
        return ("cli", "")
    if first in cli.COMMANDS or get_tool(first) is not None:
        return ("command", text)
    return ("ask", text)


# ---------------------------------------------------------------- formatting
def format_reply(text, limit=MAX_REPLY):
    """Clean one reply for the chat area. Never empty."""
    text = (text or "").strip()
    if not text:
        return "(khaali jawab aaya)"
    if len(text) > limit:
        text = text[:limit] + "\n... (jawab kata)"
    return text


def memory_count():
    """Real local memory count. Never creates the file."""
    try:
        return memory.count()
    except Exception:
        return 0


def status_snapshot(data, chromium="checking", now=None):
    """The five status strip values. Memory is the real local count."""
    ai = data.get("ai") or {}
    provider = ai.get("provider")
    model = ai.get("model")
    if provider and not model:
        try:
            model = providers.defaults(provider)[0]
        except Exception:
            model = ""
    return {
        "mode": "GUI",
        "coder": coder.mode().upper(),
        "auto": "ON" if coder.auto() else "OFF",
        "model": "{0} / {1}".format(provider, model) if provider else "not set",
        "chromium": chromium or "checking",
        "memory": memory_count(),
        "time": time.strftime("%H:%M:%S", now or time.localtime()),
    }


def format_status(snapshot):
    """One line for the status strip."""
    return ("MODE {0}   AGENT {1}   AUTO {2}   MODEL {3}   "
            "CHROMIUM {4}   MEMORY {5}   {6}").format(
        snapshot.get("mode", "GUI"),
        snapshot.get("coder", "PLAN"),
        snapshot.get("auto", "OFF"),
        snapshot.get("model", "not set"),
        snapshot.get("chromium", "checking"),
        snapshot.get("memory", 0),
        snapshot.get("time", ""),
    )


# -------------------------------------------------------------- password gate
class Gate:
    """Same hash check and 60 second lockout as the CLI gate."""

    def __init__(self, data):
        self.data = data

    def needs_setup(self):
        return not self.data.get("auth")

    def locked_for(self):
        return auth.remaining_lock(self.data)

    def check(self, password):
        """Return (status, value): ok/password, wrong/tries_left, locked/seconds."""
        wait = self.locked_for()
        if wait > 0:
            return ("locked", wait)
        if auth.verify(password, self.data.get("auth")):
            auth._reset_failures(self.data)
            store.save(self.data)
            return ("ok", password)
        if auth._record_failure(self.data):
            return ("locked", self.locked_for())
        attempts = int(
            (self.data.get("security") or {}).get("failed_attempts", 0) or 0)
        return ("wrong", max(0, config.MAX_ATTEMPTS - attempts))

    def setup(self, first, second):
        """First run: set a new password. Return (status, value)."""
        if len(first or "") < config.MIN_PASSWORD_LEN:
            return ("short", config.MIN_PASSWORD_LEN)
        if first != second:
            return ("mismatch", 0)
        self.data["auth"] = auth.make_record(first)
        auth._reset_failures(self.data)
        store.save(self.data)
        return ("ok", first)


# ------------------------------------------------------------------- engine
class GuiEngine:
    """Run the CLI engine for the GUI, off the window thread.

    `ask` is a callable(prompt, secret) -> str. The GUI uses it for typed
    `yes` questions and hidden key input. Tests can pass a simple lambda.
    """

    def __init__(self, data, password, ask=None, interactive=False):
        self.data = data
        self.password = password
        self.ask = ask
        self.interactive = interactive
        self.events = queue.Queue()
        self._thread = None
        self._lock = threading.Lock()
        self._stopped = threading.Event()
        if interactive:
            coder.set_approver(self._approve)
            coder.set_stream(self._stream_line)
            research.set_stream(self._stream_line)
            osint_addons.set_stream(self._stream_line)
            inspector.set_stream(self._stream_line)
            risk.set_approver(self._approve_risk)

    # -- coding agent bridge -----------------------------------------
    def _approve(self, proposal):
        """Worker thread: ask the GUI diff panel, wait for Approve/Reject."""
        box = queue.Queue()
        self.events.put(("approval", proposal, box))
        while not self._stopped.is_set():
            try:
                return bool(box.get(timeout=0.2))
            except queue.Empty:
                continue
        return False

    def _stream_line(self, line):
        """Worker thread: one live command output line to the chat area."""
        self.events.put(("stream", line))

    def _approve_risk(self, warning):
        """Worker thread: ask the GUI Risk Warning box, wait for answer."""
        box = queue.Queue()
        self.events.put(("risk", warning, box))
        while not self._stopped.is_set():
            if pc_control.is_stopped():
                return "no"
            try:
                return box.get(timeout=0.2)
            except queue.Empty:
                continue
        return "no"

    # -- status ------------------------------------------------------
    def settings_text(self):
        snapshot = status_snapshot(self.data)
        return "\n".join([
            "WAVE settings, UD sir:",
            "  Version: {0}".format(config.APP_VERSION),
            "  " + format_status(snapshot),
            "  Memory: {0} local memories (data/memory.db)".format(
                snapshot["memory"]),
            "  Mode: GUI. Type /cli for terminal mode.",
            "  Commands: /help  /settings  /browser  /memory  /inspect  /act  /plan",
            "            /auto on|off  /work <folder>  /rules  /checkpoints  /undo",
            "            /model  /mcp  /research  /osint  /godseye  /pc  /gui  /cli",
            "            /pc click  /pc look  /stop  /resume  /autostart on|off",
            "            /web open|read|click|type|press|screenshot  /signin  /sites  /sessions",
            "            /voice listen  /voice wake on|off  /voice tts on|off  /voice setup",
            "            /clip get|set  /notify <text>  /usage [today|reset]  /agents <task>",
            "            /mobile on|off|status|port <n>",
        ])

    # -- one line, no thread -----------------------------------------
    def run_sync(self, line):
        """Process one line and return a list of events. Used by tests."""
        events = []
        kind, text = route(line)
        if kind == "empty":
            return events
        if kind == "exit":
            return [("exit", "")]
        if kind == "cli":
            return [("switch_cli", "")]
        if kind == "gui":
            return [("reply", "You are already in the GUI, UD sir.")]
        if kind == "settings":
            return [("reply", self.settings_text())]
        if kind == "unknown":
            return [("reply",
                     "Yeh command nahi hai, UD sir. Type /help for the list.")]

        events.append(("user", line))
        events.append(("thinking", True))
        command = text if kind == "command" else "ask " + text
        output, result = self._execute(command)
        events.append(("thinking", False))
        if result == "exit":
            events.append(("exit", ""))
        if output:
            events.append(("reply", format_reply(output)))
        elif result != "exit":
            events.append(("reply", "(khaali jawab aaya)"))
        return events

    def _execute(self, command):
        """Run cli.handle and capture everything it prints."""
        buffer = io.StringIO()
        try:
            with contextlib.redirect_stdout(buffer), self._input_bridge():
                result = cli.handle(command, self.data)
        except Exception as exc:  # A GUI must never show a traceback.
            return "GUI engine problem: {0}".format(exc), ""
        return buffer.getvalue().strip(), result

    @contextlib.contextmanager
    def _input_bridge(self):
        """Send input() and hidden prompts to the GUI, then restore them."""
        original_input = builtins.input
        original_ask = auth._ask

        def gui_input(prompt=""):
            if self.ask is None:
                raise EOFError
            return self.ask(prompt, False)

        def gui_secret(prompt=""):
            if self.ask is None:
                raise EOFError
            return self.ask(prompt, True)

        builtins.input = gui_input
        auth._ask = gui_secret
        try:
            yield
        finally:
            builtins.input = original_input
            auth._ask = original_ask

    # -- worker thread ------------------------------------------------
    def submit(self, line):
        """Start one line in the worker thread. False when it is busy."""
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return False
            self._thread = threading.Thread(
                target=self._work, args=(line,), daemon=True)
            self._thread.start()
            return True

    def _work(self, line):
        try:
            for event in self.run_sync(line):
                self.events.put(event)
        except Exception as exc:
            self.events.put(("thinking", False))
            self.events.put(("reply", "GUI engine problem: {0}".format(exc)))

    def poll(self):
        """Every event since the last call."""
        items = []
        while True:
            try:
                items.append(self.events.get_nowait())
            except queue.Empty:
                return items

    def busy(self):
        return self._thread is not None and self._thread.is_alive()

    def wait(self, timeout=10):
        """Wait for the worker to finish. True when it is idle."""
        thread = self._thread
        if thread is not None:
            thread.join(timeout)
        return not self.busy()

    def stop(self):
        """Ask the worker to stop. The thread is a daemon, so close is clean."""
        self._stopped.set()
        if self.interactive:
            coder.set_approver(None)
            coder.set_stream(None)
            research.set_stream(None)
            osint_addons.set_stream(None)
            inspector.set_stream(None)
            risk.set_approver(None)
