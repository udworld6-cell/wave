"""JARVIS-style holographic GUI for WAVE (Phase 10).

Only tkinter and the Python standard library are used. The window is a thin
frontend: every command goes through `wave.gui_core.GuiEngine`, which runs the
same `cli.handle()` loop as the terminal.

If tkinter is missing, or no window can open, `launch()` prints one clean
line and starts the normal CLI.
"""

import math
import queue
import random
import threading
import time
import webbrowser
from pathlib import Path

from . import (
    agents, browser_setup, cli, coder, config, console, mcp, mobile, notify,
    pc_control, risk, session, store, voice, web_control,
)
from .gui_core import (
    AgentsPanel, CheckpointPanel, Gate, GodsEyePanel, GuiEngine,
    InspectorPanel, JarvisPanel, MemoryPanel, MobilePanel, OsintPanel,
    ResearchPanel, UsageCard, VoicePanel, model_options, parse_model_option,
    status_snapshot,
)

try:
    import tkinter as tk
    from tkinter import messagebox, simpledialog
    try:
        from tkinter import ttk
    except ImportError:
        ttk = None
except ImportError:  # Headless Python without tkinter.
    tk = None
    messagebox = None
    simpledialog = None
    ttk = None

# Phase 20 JARVIS theme: pure black + orange/gold glow.
BLACK = "#000000"
BG = BLACK
PANEL = "#080502"
CARD = "#0d0803"
ORANGE = "#ff8c1a"
ORANGE_BRIGHT = "#ffb04a"
GOLD = "#ffd27a"
ORANGE_DIM = "#8a4a12"
ORANGE_DARK = "#3a1d06"
CYAN = ORANGE
PURPLE = GOLD
TEXT = "#f5e9d8"
USER = "#fff7ea"
DIM = "#a58a6a"
ERR = "#ff5a3c"
GREEN = GOLD
THEME = {
    "bg": BG, "black": BLACK, "panel": PANEL, "card": CARD,
    "orange": ORANGE, "orange_bright": ORANGE_BRIGHT, "gold": GOLD,
    "dim_orange": ORANGE_DIM, "dark_orange": ORANGE_DARK,
    "text": TEXT, "user": USER, "dim": DIM, "error": ERR,
}
FONT = ("Consolas", 11)
SMALL = ("Consolas", 9)
TITLE_FONT = ("Segoe UI", 30, "bold")
HERO_FONT = ("Segoe UI", 16, "bold")


def _fallback(message):
    """One clean line, then the normal CLI."""
    console.say(message)
    console.say("Starting CLI mode...")
    return cli.main([])


def launch(argv=None):
    """Start the GUI. Return an exit code. Never a traceback."""
    argv = list(argv or [])
    if tk is None:
        return _fallback(
            "The WAVE GUI needs tkinter, and tkinter is not on this PC.")
    try:
        root = tk.Tk()
    except Exception as exc:
        return _fallback(
            "The WAVE GUI could not open a window: {0}".format(exc))
    try:
        data = store.load()
    except store.StoreError as exc:
        try:
            root.destroy()
        except Exception:
            pass
        return _fallback(str(exc))

    coder.reset()
    mcp.refresh()
    app = WaveApp(root, data)
    code = app.run()
    if app.switch_to_cli:
        return cli.main(argv)
    return code


class WaveApp:
    """The window: gate first, then rings, chat, status and command bar."""

    def __init__(self, root, data):
        self.root = root
        self.data = data
        self.gate = Gate(data)
        self.engine = None
        self.switch_to_cli = False
        self._closed = False
        self._typing = []
        self._typing_job = None
        self._thinking = False
        self._think_dots = 0
        self._chromium = "checking"
        self._lock_until = 0.0
        self._placeholder = "Type your command..."
        self.status_labels = {}
        self._pending_diff = None
        self._pending_risk = None
        self._gods_window = None
        self._voice_model = VoicePanel()
        self._voice_listen_pending = False
        self._voice_dots = 0
        self._voice_wake_resume = False
        self.jarvis = JarvisPanel()
        self.current_view = "home"
        self._tab_frames = {}
        self._sphere_ready = False
        self._sphere_tick = 0
        self._sphere_resize_job = None
        self._toast_job = None
        self.usage_model = UsageCard()
        self.agents_model = AgentsPanel()
        self._mobile_model = MobilePanel()
        self._sphere_rings = []
        self._sphere_rays = []
        self._sphere_dots = []
        self._sphere_particles = []
        self._sphere_core = None

        self.root.title("WAVE - JARVIS Interface")
        self.root.geometry("1100x720")
        self.root.minsize(900, 600)
        self.root.configure(bg=BG)
        self.root.protocol("WM_DELETE_WINDOW", self._close)
        self._build_gate()
        self._clock_tick()

    # ------------------------------------------------------------- gate
    def _build_gate(self):
        self.gate_frame = tk.Frame(self.root, bg=BG)
        self.gate_frame.pack(fill="both", expand=True)

        tk.Label(self.gate_frame, text="W A V E", fg=CYAN, bg=BG,
                 font=("Segoe UI", 36, "bold")).pack(pady=(110, 4))
        tk.Label(self.gate_frame, text="HOLOGRAPHIC INTERFACE", fg=PURPLE,
                 bg=BG, font=("Consolas", 10)).pack()

        self.gate_hint = tk.Label(
            self.gate_frame, text="", fg=TEXT, bg=BG, font=FONT)
        self.gate_hint.pack(pady=(34, 10))

        self.gate_entry = tk.Entry(
            self.gate_frame, show="*", width=28, bg=PANEL, fg=TEXT,
            insertbackground=CYAN, relief="flat", font=("Consolas", 13),
            justify="center")
        self.gate_entry.pack(ipady=6)
        self.gate_entry.bind("<Return>", lambda _event: self._gate_submit())

        self.gate_entry2 = None
        if self.gate.needs_setup():
            self.gate_hint.config(
                text="First run. Set a password for WAVE, UD sir.")
            self.gate_entry2 = tk.Entry(
                self.gate_frame, show="*", width=28, bg=PANEL, fg=TEXT,
                insertbackground=CYAN, relief="flat", font=("Consolas", 13),
                justify="center")
            self.gate_entry2.pack(ipady=6, pady=(8, 0))
            self.gate_entry2.bind(
                "<Return>", lambda _event: self._gate_submit())
        else:
            self.gate_hint.config(text="Enter your password, UD sir.")

        self.gate_error = tk.Label(
            self.gate_frame, text="", fg=ERR, bg=BG, font=SMALL)
        self.gate_error.pack(pady=(10, 6))

        self.gate_button = tk.Button(
            self.gate_frame, text="UNLOCK", command=self._gate_submit,
            bg=PANEL, fg=CYAN, activebackground=CYAN, activeforeground=BG,
            relief="flat", font=("Consolas", 11, "bold"), padx=24, pady=6,
            cursor="hand2")
        self.gate_button.pack()

        self.gate_entry.focus_set()
        wait = self.gate.locked_for()
        if wait > 0:
            self._show_lock(wait)

    def _gate_submit(self):
        if self.gate.locked_for() > 0:
            self._show_lock(self.gate.locked_for())
            return
        password = self.gate_entry.get()
        if self.gate.needs_setup():
            again = self.gate_entry2.get() if self.gate_entry2 else ""
            status, value = self.gate.setup(password, again)
            if status == "short":
                self.gate_error.config(
                    text="Too short. Use at least {0} characters.".format(value))
                return
            if status == "mismatch":
                self.gate_error.config(
                    text="The two passwords are not the same. Try again.")
                self.gate_entry.delete(0, "end")
                self.gate_entry2.delete(0, "end")
                return
            self._open_main(value)
            return

        status, value = self.gate.check(password)
        if status == "locked":
            self._show_lock(value)
            return
        if status == "wrong":
            self.gate_error.config(
                text="Wrong password, UD sir. {0} {1} left.".format(
                    value, "try" if value == 1 else "tries"))
            self.gate_entry.delete(0, "end")
            return
        self._open_main(value)

    def _show_lock(self, seconds):
        self._lock_until = time.time() + max(1, seconds)
        for widget in (self.gate_entry, self.gate_entry2, self.gate_button):
            if widget is not None:
                try:
                    widget.config(state="disabled")
                except Exception:
                    pass
        self._lock_tick()

    def _lock_tick(self):
        if self._closed:
            return
        left = int(round(self._lock_until - time.time()))
        if left <= 0:
            for widget in (self.gate_entry, self.gate_entry2, self.gate_button):
                if widget is not None:
                    try:
                        widget.config(state="normal")
                    except Exception:
                        pass
            self.gate_error.config(text="")
            self.gate_entry.focus_set()
            return
        self.gate_error.config(
            text="Too many wrong passwords. Locked for {0} seconds.".format(left))
        self.root.after(1000, self._lock_tick)

    # ------------------------------------------------------------- main
    def _open_main(self, password):
        session.set_password(password)
        self.gate_frame.destroy()
        self._build_main()
        self.engine = GuiEngine(
            self.data, password, ask=self._ask_from_engine, interactive=True)
        self._start_chromium_check()
        self._add("system",
                  "WAVE online, UD sir. Type /help to see every command.\n\n")
        self._refresh_memory("")
        self._refresh_inspector()
        self._refresh_checkpoints()
        self._refresh_research()
        self._refresh_osint()
        self._refresh_pc_panel()
        self._refresh_signin_panel()
        self._signin_poll_tick()
        self._refresh_voice_panel()
        self._voice_poll_tick()
        risk.reset_session()
        try:
            notify.add_listener(self._notify_from_thread)
        except Exception:
            pass
        try:
            agents.add_listener(self._agents_from_thread)
        except Exception:
            pass
        try:
            voice.set_wake_handler(self._voice_wake_callback)
        except Exception:
            pass
        try:
            threading.Thread(target=voice.greet, daemon=True).start()
        except Exception:
            pass
        try:
            if voice.load_settings().get("wake_enabled"):
                voice.start_wake_listener(data=self.data)
        except Exception:
            pass
        try:
            pc_control.start_hotkey_listener(self._hotkey_stop_from_thread)
        except Exception:
            pass
        try:
            mobile.register_submit(self._mobile_submit_from_phone)
        except Exception:
            pass
        self._refresh_mobile_panel()
        self._mobile_poll_tick()
        self._poll()

    def _build_main(self):
        self._build_top_nav(self.root)
        self._build_command_bar(self.root)
        body = tk.Frame(self.root, bg=BG)
        body.pack(fill="both", expand=True)
        self.page_holder = tk.Frame(body, bg=BG)
        self.page_holder.pack(fill="both", expand=True)
        self.home_page = tk.Frame(self.page_holder, bg=BG)
        self.chat_page = tk.Frame(self.page_holder, bg=BG)
        self.dashboard_page = tk.Frame(self.page_holder, bg=BG)
        for page in (self.home_page, self.chat_page, self.dashboard_page):
            page.place(relx=0, rely=0, relwidth=1, relheight=1)
        # Orange notification banner, shown on the JARVIS screen when a
        # notification fires (manual `notify` or long task done).
        self.toast_frame = tk.Frame(
            self.root, bg=ORANGE_DARK, highlightbackground=ORANGE,
            highlightthickness=1)
        self.toast_label = tk.Label(
            self.toast_frame, text="", fg=GOLD, bg=ORANGE_DARK,
            font=("Segoe UI", 10, "bold"), padx=12, pady=6)
        self.toast_label.pack()

        # HOME: big orange/gold sphere + voice text under it.
        self._build_hero_text(self.home_page)
        self._build_canvas(self.home_page)

        # CHAT: all old side tabs + chat, mode bar, status, diff/risk panels.
        left = tk.Frame(self.chat_page, bg=BG, width=360)
        left.pack(side="left", fill="y")
        left.pack_propagate(False)
        self._build_side_panels(left)
        right = tk.Frame(self.chat_page, bg=BG)
        right.pack(side="left", fill="both", expand=True)
        self._build_status(right)
        self._build_mode_bar(right)
        self._build_diff_panel(right)
        self._build_risk_panel(right)
        chat_frame = tk.Frame(right, bg=BG)
        chat_frame.pack(fill="both", expand=True)
        self.chat = tk.Text(
            chat_frame, bg=BG, fg=TEXT, insertbackground=ORANGE,
            relief="flat", wrap="word", font=FONT, padx=16, pady=12,
            state="disabled", cursor="arrow", spacing1=2, spacing3=4)
        scroll = tk.Scrollbar(chat_frame, command=self.chat.yview,
                              bg=PANEL, troughcolor=BG, width=10)
        self.chat.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.chat.pack(side="left", fill="both", expand=True)
        self.chat.tag_configure("wave", foreground=ORANGE)
        self.chat.tag_configure("user", foreground=USER)
        self.chat.tag_configure("system", foreground=GOLD)
        self.chat.tag_configure("error", foreground=ERR)
        self.chat.tag_configure("dim", foreground=DIM)

        # DASHBOARD: every feature tab in one place.
        self._build_dashboard(self.dashboard_page)
        self._switch_view("home")

    # ------------------------------------------------- notification banner
    def _notify_from_thread(self, entry):
        try:
            self.root.after(
                0, lambda e=dict(entry): self._show_notification(
                    e.get("title") or "WAVE", e.get("text") or ""))
        except Exception:
            pass

    def _show_notification(self, title, text):
        if self._closed or not hasattr(self, "toast_frame"):
            return
        try:
            self.toast_label.config(text="{0}: {1}".format(title, text))
            if not self.toast_frame.winfo_ismapped():
                self.toast_frame.place(relx=0.5, y=56, anchor="n")
            self.toast_frame.lift()
            if self._toast_job is not None:
                try:
                    self.root.after_cancel(self._toast_job)
                except Exception:
                    pass
            self._toast_job = self.root.after(5000, self._hide_notification)
        except Exception:
            pass

    def _hide_notification(self):
        if self._closed:
            return
        self._toast_job = None
        try:
            self.toast_frame.place_forget()
        except Exception:
            pass

    # -------------------------------------------------- agents live status
    def _agents_from_thread(self, event):
        try:
            self.root.after(0, lambda e=dict(event): self._agents_on_ui(e))
        except Exception:
            pass

    def _agents_on_ui(self, event):
        if self._closed:
            return
        message = event.get("message") or ""
        if message and event.get("type") in (
                "helper_start", "helper_done", "helper_fail", "done"):
            self._add("system", "AGENTS: " + str(message) + "\n")
        self._refresh_dashboard()

    def _build_top_nav(self, parent):
        self.nav_bar = tk.Frame(parent, bg=BG, height=48)
        self.nav_bar.pack(fill="x", side="top")
        self.nav_bar.pack_propagate(False)
        brand = tk.Frame(self.nav_bar, bg=BG)
        brand.pack(side="left", padx=(18, 10))
        tk.Label(brand, text="WAVE", fg=ORANGE, bg=BG,
                 font=("Segoe UI", 14, "bold")).pack(side="left")
        tk.Label(brand, text="  JARVIS", fg=DIM, bg=BG,
                 font=("Consolas", 8)).pack(side="left", pady=(5, 0))
        self.nav_buttons = {}
        for item in self.jarvis.nav_items():
            key = item["id"]
            button = tk.Button(
                self.nav_bar, text="{0}  {1}".format(item["icon"],
                                                      item["label"]),
                command=lambda k=key: self._switch_view(k),
                bg=BG, fg=ORANGE, activebackground=ORANGE,
                activeforeground=BG, relief="flat",
                font=("Segoe UI", 10, "bold"), padx=14, pady=6,
                cursor="hand2", bd=0, highlightthickness=0)
            button.pack(side="left", padx=3, pady=6)
            self.nav_buttons[key] = button
        tk.Label(self.nav_bar, text="● ONLINE", fg=GOLD, bg=BG,
                 font=("Consolas", 9)).pack(side="right", padx=18)

    def _switch_view(self, name):
        name = self.jarvis.switch(name)
        self.current_view = name
        pages = {"home": getattr(self, "home_page", None),
                 "chat": getattr(self, "chat_page", None),
                 "dashboard": getattr(self, "dashboard_page", None)}
        page = pages.get(name)
        if page is not None:
            try:
                page.tkraise()
            except Exception:
                pass
        self._refresh_nav()
        self._refresh_hero_labels()
        if name == "dashboard":
            self._refresh_dashboard()
        return name

    def _refresh_nav(self):
        if self._closed or not hasattr(self, "nav_buttons"):
            return
        for key, button in self.nav_buttons.items():
            active = key == self.current_view
            try:
                button.config(
                    bg=(ORANGE if active else BG),
                    fg=(BG if active else ORANGE),
                    activebackground=ORANGE_BRIGHT,
                    activeforeground=BG)
            except Exception:
                pass

    def _open_tab(self, tab_id):
        self._switch_view("chat")
        frame = self._tab_frames.get(tab_id)
        if frame is not None and hasattr(self, "side_tabs"):
            try:
                self.side_tabs.select(frame)
            except Exception:
                pass

    def _build_dashboard(self, parent):
        header = tk.Frame(parent, bg=BG)
        header.pack(fill="x", padx=24, pady=(18, 4))
        tk.Label(header, text="DASHBOARD", fg=ORANGE, bg=BG,
                 font=("Segoe UI", 18, "bold")).pack(side="left")
        tk.Label(header, text="  Sab tools ek jagah, UD sir.", fg=DIM, bg=BG,
                 font=SMALL).pack(side="left", pady=(7, 0))
        self.dashboard_status_label = tk.Label(
            parent, text="", fg=GOLD, bg=BG, font=SMALL, anchor="w")
        self.dashboard_status_label.pack(fill="x", padx=24, pady=(0, 8))
        self.usage_card_label = tk.Label(
            parent, text="USAGE AAJ: ...", fg=GOLD, bg=CARD, font=SMALL,
            anchor="w", justify="left", padx=12, pady=6,
            highlightbackground=ORANGE_DIM, highlightthickness=1)
        self.usage_card_label.pack(fill="x", padx=24, pady=(0, 4))
        self.agents_status_label = tk.Label(
            parent, text="AGENTS: ...", fg=ORANGE_BRIGHT, bg=CARD,
            font=SMALL, anchor="w", justify="left", padx=12, pady=5,
            highlightbackground=ORANGE_DIM, highlightthickness=1)
        self.agents_status_label.pack(fill="x", padx=24, pady=(0, 4))
        self.mobile_status_label = tk.Label(
            parent, text="MOBILE: OFF", fg=GOLD, bg=CARD,
            font=SMALL, anchor="w", justify="left", padx=12, pady=5,
            highlightbackground=ORANGE_DIM, highlightthickness=1)
        self.mobile_status_label.pack(fill="x", padx=24, pady=(0, 10))
        grid = tk.Frame(parent, bg=BG)
        grid.pack(fill="both", expand=True, padx=20, pady=(0, 12))
        tiles = [("chat", "CHAT")] + [
            (item["id"], item["label"])
            for item in self.jarvis.quick_tabs()]
        for index, (tab_id, label) in enumerate(tiles):
            button = tk.Button(
                grid, text=label,
                command=(lambda t=tab_id: self._switch_view("chat")
                         if t == "chat" else self._open_tab(t)),
                bg=CARD, fg=GOLD, activebackground=ORANGE,
                activeforeground=BG, relief="flat",
                font=("Segoe UI", 10, "bold"), padx=14, pady=12,
                cursor="hand2", highlightbackground=ORANGE_DIM,
                highlightthickness=1, bd=0)
            button.grid(row=index // 3, column=index % 3, sticky="nsew",
                        padx=6, pady=6)
        for col in range(3):
            grid.grid_columnconfigure(col, weight=1)
        tk.Label(parent, text="Har tile Chat screen kholta hai aur us tab ko "
                              "select karta hai.", fg=DIM, bg=BG,
                 font=SMALL).pack(pady=(0, 12))
        self._refresh_dashboard()

    def _refresh_dashboard(self):
        if self._closed or not hasattr(self, "dashboard_status_label"):
            return
        try:
            snapshot = status_snapshot(self.data, chromium=self._chromium)
            voice_text = self.jarvis.voice_state_text(dots=self._voice_dots)
            self.dashboard_status_label.config(
                text="MODE {0}  |  AGENT {1}  |  MODEL {2}  |  CHROMIUM {3}"
                     "  |  MEMORY {4}  |  VOICE {5}".format(
                         snapshot["mode"], snapshot["coder"],
                         snapshot["model"], snapshot["chromium"],
                         snapshot["memory"], voice_text))
            if hasattr(self, "usage_card_label"):
                self.usage_card_label.config(
                    text="{0}\n{1}".format(
                        self.usage_model.today_text(),
                        self.usage_model.total_text()))
            if hasattr(self, "agents_status_label"):
                self.agents_status_label.config(
                    text=self.agents_model.summary())
            if hasattr(self, "mobile_status_label"):
                self.mobile_status_label.config(
                    text=self._mobile_model.summary())
        except Exception:
            pass

    def _build_hero_text(self, parent):
        self.hero_frame = tk.Frame(parent, bg=BG)
        self.hero_frame.pack(side="bottom", fill="x", pady=(0, 8))
        center = tk.Frame(self.hero_frame, bg=BG)
        center.pack()
        self.orb_canvas = tk.Canvas(center, width=46, height=46, bg=BG,
                                    highlightthickness=0)
        self.orb_canvas.pack(side="left", padx=(0, 10))
        self.orb_canvas.create_oval(4, 4, 42, 42, outline=ORANGE_DARK,
                                    width=2)
        self.orb_canvas.create_oval(9, 9, 37, 37, outline=ORANGE, width=2)
        self.orb_canvas.create_oval(14, 14, 32, 32, fill=ORANGE,
                                    outline=GOLD, width=1)
        self.orb_canvas.create_oval(19, 19, 27, 27, fill=GOLD, outline="")
        self.orb_canvas.create_arc(6, 6, 40, 40, start=30, extent=110,
                                   style="arc", outline=GOLD, width=2)
        labels = tk.Frame(center, bg=BG)
        labels.pack(side="left")
        self.hero_command_label = tk.Label(
            labels, text="open Jio hotstar in", fg=USER, bg=BG,
            font=HERO_FONT, anchor="w")
        self.hero_command_label.pack(anchor="w")
        self.hero_greeting_label = tk.Label(
            labels, text="Hello UD sir", fg=ORANGE, bg=BG,
            font=("Segoe UI", 11, "bold"), anchor="w")
        self.hero_greeting_label.pack(anchor="w")
        self.hero_voice_label = tk.Label(
            labels, text="Hello UD sir", fg=GOLD, bg=BG,
            font=("Consolas", 9), anchor="w")
        self.hero_voice_label.pack(anchor="w")
        self._refresh_hero_labels()

    def _refresh_hero_labels(self):
        if self._closed or not hasattr(self, "hero_voice_label"):
            return
        try:
            text = self.jarvis.voice_state_text(dots=self._voice_dots)
            self.hero_voice_label.config(text=text)
            self.hero_greeting_label.config(text="Hello UD sir")
            mobile.set_voice(text)
        except Exception:
            pass

    def _build_side_panels(self, parent):
        if ttk is None:
            self._build_memory_panel(parent)
            return
        try:
            style = ttk.Style()
            style.configure("Wave.TNotebook", background=BG, borderwidth=0)
            style.configure("Wave.TNotebook.Tab", background=PANEL,
                            foreground=ORANGE, padding=(8, 3))
            style.map("Wave.TNotebook.Tab",
                      background=[("selected", ORANGE_DARK)],
                      foreground=[("selected", GOLD)])
            self.side_tabs = ttk.Notebook(parent, style="Wave.TNotebook")
        except Exception:
            self._build_memory_panel(parent)
            return
        self.side_tabs.pack(fill="both", expand=True, side="top")
        mem_tab = tk.Frame(self.side_tabs, bg=PANEL)
        insp_tab = tk.Frame(self.side_tabs, bg=PANEL)
        cp_tab = tk.Frame(self.side_tabs, bg=PANEL)
        research_tab = tk.Frame(self.side_tabs, bg=PANEL)
        osint_tab = tk.Frame(self.side_tabs, bg=PANEL)
        gods_tab = tk.Frame(self.side_tabs, bg=PANEL)
        pc_tab = tk.Frame(self.side_tabs, bg=PANEL)
        voice_tab = tk.Frame(self.side_tabs, bg=PANEL)
        signin_tab = tk.Frame(self.side_tabs, bg=PANEL)
        mobile_tab = tk.Frame(self.side_tabs, bg=PANEL)
        self._tab_frames = {
            "memory": mem_tab, "inspect": insp_tab, "checkpoints": cp_tab,
            "research": research_tab, "osint": osint_tab, "gods": gods_tab,
            "pc": pc_tab, "voice": voice_tab, "signin": signin_tab,
            "mobile": mobile_tab,
        }
        self.side_tabs.add(mem_tab, text="MEMORY")
        self.side_tabs.add(insp_tab, text="INSPECT")
        self.side_tabs.add(cp_tab, text="CHECKPOINTS")
        self.side_tabs.add(research_tab, text="RESEARCH")
        self.side_tabs.add(osint_tab, text="OSINT")
        self.side_tabs.add(gods_tab, text="GOD'S EYE")
        self.side_tabs.add(pc_tab, text="PC")
        self.side_tabs.add(voice_tab, text="VOICE")
        self.side_tabs.add(signin_tab, text="SIGN IN")
        self.side_tabs.add(mobile_tab, text="MOBILE LINK")
        self._build_memory_panel(mem_tab, dock=False)
        self._build_inspector_panel(insp_tab)
        self._build_checkpoint_panel(cp_tab)
        self._build_research_panel(research_tab)
        self._build_osint_panel(osint_tab)
        self._build_gods_eye_panel(gods_tab)
        self._build_pc_panel(pc_tab)
        self._build_voice_panel(voice_tab)
        self._build_signin_panel(signin_tab)
        self._build_mobile_panel(mobile_tab)

    def _build_voice_panel(self, parent):
        header = tk.Frame(parent, bg=PANEL)
        header.pack(fill="x", padx=10, pady=(8, 4))
        tk.Label(header, text="VOICE (free / local)", fg=CYAN, bg=PANEL,
                 font=SMALL).pack(side="left")
        tk.Label(parent, text="Mic audio save ya upload nahi hota.",
                 fg=DIM, bg=PANEL, font=SMALL).pack(anchor="w", padx=10)
        self.voice_state_label = tk.Label(
            parent, text="Mic OFF", fg=CYAN, bg=BG, font=("Consolas", 10, "bold"),
            pady=4)
        self.voice_state_label.pack(fill="x", padx=10, pady=(5, 3))
        row = tk.Frame(parent, bg=PANEL)
        row.pack(fill="x", padx=10, pady=(0, 4))
        self.voice_mic_btn = tk.Button(
            row, text="MIC ON (bolo)", command=self._voice_mic,
            bg=BG, fg=CYAN, activebackground=CYAN, activeforeground=BG,
            relief="flat", font=SMALL, padx=8, cursor="hand2")
        self.voice_mic_btn.pack(side="left")
        row2 = tk.Frame(parent, bg=PANEL)
        row2.pack(fill="x", padx=10, pady=(0, 4))
        self.voice_toggle_btn = tk.Button(
            row2, text="Voice: ON", command=self._voice_toggle_voice,
            bg=BG, fg=CYAN, activebackground=CYAN, activeforeground=BG,
            relief="flat", font=SMALL, padx=6, cursor="hand2")
        self.voice_toggle_btn.pack(side="left")
        self.voice_wake_btn = tk.Button(
            row2, text="Wake: OFF", command=self._voice_toggle_wake,
            bg=BG, fg=CYAN, activebackground=CYAN, activeforeground=BG,
            relief="flat", font=SMALL, padx=6, cursor="hand2")
        self.voice_wake_btn.pack(side="left", padx=(4, 0))
        self.voice_tts_btn = tk.Button(
            row2, text="TTS: OFF", command=self._voice_toggle_tts,
            bg=BG, fg=CYAN, activebackground=CYAN, activeforeground=BG,
            relief="flat", font=SMALL, padx=6, cursor="hand2")
        self.voice_tts_btn.pack(side="left", padx=(4, 0))
        self.voice_text = tk.Text(
            parent, height=6, bg=BG, fg=TEXT, relief="flat", font=SMALL,
            wrap="word", padx=8, pady=4, state="disabled")
        self.voice_text.pack(fill="x", padx=10, pady=(0, 6))
        self._refresh_voice_panel()

    def _set_hero_command(self, text):
        if self._closed or not hasattr(self, "hero_command_label"):
            return
        try:
            value = str(text or "").strip()
            self.hero_command_label.config(text=value)
            mobile.set_command(value)
        except Exception:
            pass

    # ------------------------------------------------------- mobile link
    def _build_mobile_panel(self, parent):
        header = tk.Frame(parent, bg=PANEL)
        header.pack(fill="x", padx=10, pady=(8, 4))
        tk.Label(header, text="MOBILE LINK", fg=ORANGE, bg=PANEL,
                 font=SMALL).pack(side="left")
        tk.Label(parent, text="Sirf local WiFi/LAN par. Koi outside server "
                              "nahi. Token har baar naya.", fg=DIM, bg=PANEL,
                 font=SMALL, justify="left", wraplength=320).pack(
                     anchor="w", padx=10)
        row = tk.Frame(parent, bg=PANEL)
        row.pack(fill="x", padx=10, pady=(6, 4))
        self.mobile_toggle_btn = tk.Button(
            row, text="Mobile link: OFF", command=self._mobile_toggle,
            bg=BG, fg=ORANGE, activebackground=ORANGE, activeforeground=BG,
            relief="flat", font=SMALL, padx=8, cursor="hand2")
        self.mobile_toggle_btn.pack(side="left")
        self.mobile_stop_btn = tk.Button(
            row, text="Band karo", command=self._mobile_stop,
            bg=BG, fg=ERR, activebackground=ERR, activeforeground=BG,
            relief="flat", font=SMALL, padx=8, cursor="hand2",
            state="disabled")
        self.mobile_stop_btn.pack(side="left", padx=(6, 0))
        self.mobile_panel_status_label = tk.Label(
            parent, text="Status: OFF", fg=GOLD, bg=BG,
            font=("Consolas", 10, "bold"), anchor="w")
        self.mobile_panel_status_label.pack(fill="x", padx=10, pady=(4, 2))
        tk.Label(parent, text="Link (phone browser me kholo):", fg=DIM,
                 bg=PANEL, font=SMALL, anchor="w").pack(fill="x", padx=10,
                                                          pady=(3, 0))
        self.mobile_link_label = tk.Label(
            parent, text="-", fg=GOLD, bg=BG, font=("Consolas", 9),
            justify="left", anchor="w", wraplength=320, padx=6, pady=4)
        self.mobile_link_label.pack(fill="x", padx=10, pady=(0, 3))
        row2 = tk.Frame(parent, bg=PANEL)
        row2.pack(fill="x", padx=10, pady=(0, 4))
        self.mobile_copy_btn = tk.Button(
            row2, text="Link copy karo", command=self._mobile_copy_link,
            bg=BG, fg=ORANGE, activebackground=ORANGE, activeforeground=BG,
            relief="flat", font=SMALL, padx=8, cursor="hand2")
        self.mobile_copy_btn.pack(side="left")
        row3 = tk.Frame(parent, bg=PANEL)
        row3.pack(fill="x", padx=10, pady=(0, 4))
        tk.Label(row3, text="Port:", fg=DIM, bg=PANEL, font=SMALL).pack(
            side="left")
        self.mobile_port_var = tk.StringVar(
            value=str(mobile.load_settings().get("port") or 8787))
        self.mobile_port_entry = tk.Entry(
            row3, textvariable=self.mobile_port_var, width=8, bg=BG,
            fg=TEXT, insertbackground=ORANGE, relief="flat",
            font=("Consolas", 9))
        self.mobile_port_entry.pack(side="left", padx=(4, 6))
        tk.Button(
            row3, text="Port set karo", command=self._mobile_set_port,
            bg=BG, fg=ORANGE, activebackground=ORANGE, activeforeground=BG,
            relief="flat", font=SMALL, padx=8, cursor="hand2").pack(
                side="left")
        tk.Label(parent, text="Phone page par password/secret kabhi nahi "
                              "jata. Phone command PC ke same Risk Warning "
                              "se guzarta hai.", fg=DIM, bg=PANEL,
                 font=SMALL, justify="left", wraplength=320).pack(
                     anchor="w", padx=10, pady=(4, 4))
        self._refresh_mobile_panel()

    def _refresh_mobile_panel(self):
        if self._closed or not hasattr(self, "mobile_status_label"):
            return
        try:
            state = self._mobile_model.state()
            running = state["running"]
            self.mobile_panel_status_label.config(
                text="Status: {0}".format(state["status"]),
                fg=GOLD if state["connected"] else (
                    ORANGE if running else DIM))
            self.mobile_toggle_btn.config(
                text="Mobile link: ON" if running else "Mobile link: OFF",
                bg=ORANGE if running else BG,
                fg=BG if running else ORANGE)
            self.mobile_stop_btn.config(
                state="normal" if running else "disabled")
            self.mobile_link_label.config(text=state["link"] or "-")
            try:
                focused = self.root.focus_get()
            except Exception:
                focused = None
            if focused is not self.mobile_port_entry:
                self.mobile_port_var.set(str(state["port"] or 8787))
        except Exception:
            pass

    def _mobile_submit_from_phone(self, text):
        """HTTP thread: send phone command to the same GUI engine."""
        if self._closed or self.engine is None:
            return False
        return self.engine.submit(text)

    def _mobile_toggle(self):
        if self._closed:
            return
        if mobile.server_running():
            self._mobile_stop()
            return
        try:
            info = mobile.start(submit=self._mobile_submit_from_phone)
        except mobile.MobileError as exc:
            self._add("error", "Mobile link start nahi hua: {0}\n".format(exc))
            if exc.fix:
                self._add("dim", "Fix: {0}\n".format(exc.fix))
            self._refresh_mobile_panel()
            return
        self._add("system", "Mobile link ON. Link phone browser me kholo: "
                            "{0}\n".format(info.get("link")))
        self._refresh_mobile_panel()

    def _mobile_stop(self):
        if self._closed:
            return
        mobile.stop()
        self._add("system", "Mobile link OFF. Server band ho gaya.\n")
        self._refresh_mobile_panel()

    def _mobile_copy_link(self):
        if self._closed:
            return
        link = self._mobile_model.link()
        if not link:
            self._add("dim", "Mobile link ON nahi hai, UD sir.\n")
            return
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(link)
            self.root.update()
            self._add("system", "Link copy ho gaya. Phone browser me "
                                "kholo.\n")
        except Exception:
            self._add("dim", "Link copy nahi hua. Link label se padh lo.\n")

    def _mobile_set_port(self):
        if self._closed:
            return
        try:
            port = int(str(self.mobile_port_var.get()).strip())
        except (TypeError, ValueError):
            self._add("error", "Port number likho (1024-65535), UD sir.\n")
            return
        try:
            info = mobile.set_port(port)
        except mobile.MobileError as exc:
            self._add("error", "Port set nahi hua: {0}\n".format(exc))
            if exc.fix:
                self._add("dim", "Fix: {0}\n".format(exc.fix))
            return
        self._add("system", "Port saved: {0} (data/mobile.json).\n".format(
            info.get("port")))
        if info.get("restarted"):
            self._add("system", "Server naye port par restart hua; naya "
                                "link: {0}\n".format(info.get("link")))
        self._refresh_mobile_panel()

    def _mobile_poll_tick(self):
        if self._closed:
            return
        try:
            self._refresh_mobile_panel()
            mobile.set_voice(self._voice_state_text())
            if self.current_view == "dashboard":
                self._refresh_dashboard()
        except Exception:
            pass
        try:
            self.root.after(800, self._mobile_poll_tick)
        except Exception:
            pass

    def _voice_state_text(self):
        try:
            return self.jarvis.voice_state_text(dots=self._voice_dots)
        except Exception:
            return "Voice OFF"

    def _refresh_voice_label(self):
        if self._closed or not hasattr(self, "voice_state_label"):
            return
        try:
            text = self._voice_state_text()
            listening = voice.listening_state().get("listening")
            color = GOLD if listening else CYAN
            if not voice.load_settings().get("enabled"):
                color = DIM
            self.voice_state_label.config(text=text, fg=color)
            self._refresh_hero_labels()
        except Exception:
            pass

    def _refresh_voice_panel(self):
        if self._closed or not hasattr(self, "voice_text"):
            return
        try:
            settings = voice.load_settings()
            self.voice_toggle_btn.config(
                text="Voice: {0}".format("ON" if settings.get("enabled")
                                         else "OFF"))
            self.voice_wake_btn.config(
                text="Wake: {0}".format("ON" if settings.get("wake_enabled")
                                        else "OFF"))
            self.voice_tts_btn.config(
                text="TTS: {0}".format("ON" if settings.get("tts_enabled")
                                       else "OFF"))
            content = self._voice_model.summary()
            self.voice_text.configure(state="normal")
            self.voice_text.delete("1.0", "end")
            self.voice_text.insert("end", content)
            self.voice_text.configure(state="disabled")
            self._refresh_voice_label()
        except Exception:
            pass

    def _voice_submit(self, line):
        if self._closed or self.engine is None:
            return False
        if not self.engine.submit(line):
            self._add("dim", "WAVE is still thinking. Wait one moment, UD sir.\n")
            return False
        self._add("system", "> " + line + "\n")
        return True

    def _voice_mic(self):
        if self._closed or self.engine is None:
            return
        if not voice.load_settings().get("enabled"):
            self._add("dim", "Voice OFF hai. Pehle Voice ON karo, UD sir.\n")
            return
        self._set_hero_command("Listening...")
        # One microphone: pause the wake listener while the mic button runs.
        self._voice_wake_resume = bool(
            voice.wake_listener_status().get("running"))
        if self._voice_wake_resume:
            voice.stop_wake_listener()
        self._voice_listen_pending = True
        if not self._voice_submit("voice listen"):
            self._voice_listen_pending = False
            self._resume_wake_if_needed()
            return
        self._add("dim", "Listening... bolo, UD sir.\n")
        self._refresh_voice_panel()

    def _resume_wake_if_needed(self):
        if not self._voice_wake_resume:
            return
        self._voice_wake_resume = False
        if (voice.load_settings().get("wake_enabled") and
                voice.load_settings().get("enabled")):
            try:
                voice.start_wake_listener(data=self.data)
            except Exception:
                pass

    def _voice_toggle_voice(self):
        settings = voice.load_settings()
        line = "voice off" if settings.get("enabled") else "voice on"
        if self._voice_submit(line):
            self._refresh_voice_panel()

    def _voice_toggle_wake(self):
        settings = voice.load_settings()
        if settings.get("wake_enabled"):
            line = "voice wake off"
        else:
            line = "voice wake on"
        if self._voice_submit(line):
            self._refresh_voice_panel()

    def _voice_toggle_tts(self):
        settings = voice.load_settings()
        line = "voice tts off" if settings.get("tts_enabled") else "voice tts on"
        if self._voice_submit(line):
            self._refresh_voice_panel()

    def _voice_wake_callback(self, result):
        """Called from the wake listener thread; send command to GUI engine."""
        try:
            self.root.after(0, lambda r=result: self._voice_wake_on_ui(r))
        except Exception:
            pass

    def _voice_wake_on_ui(self, result):
        if self._closed:
            return
        self._add("system", "Hey WAVE! {0}\n".format(
            result.get("ack") or "Haan UD sir"))
        command = result.get("command") or ""
        if command:
            self._set_hero_command(command)
        if command and self.engine is not None:
            if self.engine.submit(command):
                self._add("system", "> " + command + "\n")
            else:
                self._add("dim", "WAVE is still thinking. Wait one moment, "
                                "UD sir.\n")
        self._refresh_voice_panel()

    def _voice_poll_tick(self):
        if self._closed:
            return
        self._voice_dots = (self._voice_dots + 1) % 4
        try:
            self._refresh_voice_label()
            self._refresh_hero_labels()
            if self.current_view == "dashboard":
                self._refresh_dashboard()
        except Exception:
            pass
        try:
            self.root.after(350, self._voice_poll_tick)
        except Exception:
            pass

    def _build_signin_panel(self, parent):
        header = tk.Frame(parent, bg=PANEL)
        header.pack(fill="x", padx=10, pady=(8, 4))
        tk.Label(header, text="SIGN IN CARDS", fg=CYAN, bg=PANEL,
                 font=SMALL).pack(side="left")
        tk.Label(parent, text="WAVE password nahi dekhega/save karega.\n"
                              "Aap Chromium window me khud login karo.",
                 fg=DIM, bg=PANEL, font=SMALL, justify="left").pack(
                     anchor="w", padx=10)
        self.signin_cards_frame = tk.Frame(parent, bg=PANEL)
        self.signin_cards_frame.pack(fill="x", padx=10, pady=(4, 6))
        self._refresh_signin_panel()

    def _refresh_signin_panel(self):
        if self._closed or not hasattr(self, "signin_cards_frame"):
            return
        try:
            for child in list(self.signin_cards_frame.winfo_children()):
                child.destroy()
            for card in web_control.list_sites():
                info = web_control.card_info(card["id"])
                row = tk.Frame(self.signin_cards_frame, bg=BG)
                row.pack(fill="x", pady=2)
                color = GOLD if info["signed_in"] else CYAN
                tk.Label(row, text=info["title"], fg=color, bg=BG,
                         font=SMALL, anchor="w").pack(
                             side="left", fill="x", expand=True, padx=4,
                             pady=3)
                button = tk.Button(
                    row, text=info["button"],
                    command=lambda sid=info["site"]: self._signin_action(sid),
                    bg=PANEL, fg=color, relief="flat", font=SMALL,
                    activebackground=color, activeforeground=BG,
                    cursor="hand2", state=("disabled" if info["signed_in"]
                                           else "normal"))
                button.pack(side="right", padx=4)
        except Exception:
            pass

    def _signin_action(self, site_id):
        if self._closed or self.engine is None:
            return
        state = web_control.card_state(site_id)
        if state == "signed_in":
            return
        line = ("web login " + site_id if state == "login_required"
                else "web check " + site_id)
        if not self.engine.submit(line):
            self._add("dim", "WAVE is still thinking. Wait one moment, UD sir.\n")
        else:
            self._add("system", "> " + line + "\n")

    def _signin_poll_tick(self):
        if self._closed:
            return
        try:
            if self.engine is not None and not self.engine.busy():
                for site in web_control.list_sites():
                    if web_control.card_state(site["id"]) == "login_page":
                        self.engine.submit("web check " + site["id"])
                        break
        except Exception:
            pass
        try:
            self.root.after(2500, self._signin_poll_tick)
        except Exception:
            pass

    def _build_pc_panel(self, parent):
        header = tk.Frame(parent, bg=PANEL)
        header.pack(fill="x", padx=10, pady=(8, 4))
        tk.Label(header, text="PC CONTROL", fg=CYAN, bg=PANEL,
                 font=SMALL).pack(side="left")
        row = tk.Frame(parent, bg=PANEL)
        row.pack(fill="x", padx=10, pady=(0, 4))
        for label, line in (("Screenshot", "pc screenshot"),
                            ("Look screen", "pc look"),
                            ("Windows", "pc windows")):
            tk.Button(row, text=label, command=lambda cmd=line: self._pc_run(cmd),
                      bg=BG, fg=CYAN, relief="flat", font=SMALL,
                      activebackground=CYAN, activeforeground=BG,
                      cursor="hand2").pack(side="left", padx=(0, 4))
        row = tk.Frame(parent, bg=PANEL)
        row.pack(fill="x", padx=10, pady=(0, 4))
        self.pc_autostart_btn = tk.Button(
            row, text="Autostart: OFF", command=self._pc_toggle_autostart,
            bg=BG, fg=PURPLE, relief="flat", font=SMALL,
            activebackground=PURPLE, activeforeground=BG, cursor="hand2")
        self.pc_autostart_btn.pack(side="left")
        tk.Button(row, text="Hotkey on/off", command=self._pc_toggle_hotkey,
                  bg=BG, fg=CYAN, relief="flat", font=SMALL,
                  activebackground=CYAN, activeforeground=BG,
                  cursor="hand2").pack(side="left", padx=(6, 0))
        self.pc_text = tk.Text(
            parent, height=11, bg=BG, fg=TEXT, relief="flat", font=SMALL,
            wrap="word", padx=8, pady=5, state="disabled")
        self.pc_text.pack(fill="x", padx=10, pady=(0, 8))
        self._refresh_pc_panel()

    def _pc_run(self, line):
        if self.engine is None:
            return
        if not self.engine.submit(line):
            self._add("dim", "WAVE is still thinking. Wait one moment, UD sir.\n")
        else:
            self._add("system", "> " + line + "\n")

    def _pc_toggle_autostart(self):
        status = pc_control.autostart_status()
        self._pc_run("autostart off" if status.get("enabled") else
                     "autostart on")

    def _pc_toggle_hotkey(self):
        settings = pc_control.load_settings()
        self._pc_run("pc stop-hotkey off" if settings.get("hotkey_enabled")
                     else "pc stop-hotkey on")

    def _refresh_pc_panel(self):
        if self._closed or not hasattr(self, "pc_text"):
            return
        try:
            content = pc_control.settings_summary()
            self.pc_text.configure(state="normal")
            self.pc_text.delete("1.0", "end")
            self.pc_text.insert("end", content + "\n\n"
                                "Bada STOP button neeche command bar me hai.\n")
            self.pc_text.configure(state="disabled")
            status = pc_control.autostart_status()
            self.pc_autostart_btn.config(
                text="Autostart: {0}".format(
                    "ON" if status.get("enabled") else "OFF"))
        except Exception:
            pass

    def _emergency_stop(self, reason="GUI STOP button"):
        pc_control.trigger_stop(reason)
        for box in (self._pending_diff, self._pending_risk):
            if box is not None:
                try:
                    box.put(False if box is self._pending_diff else "no")
                except Exception:
                    pass
        self._pending_diff = None
        self._pending_risk = None
        try:
            self.diff_panel.pack_forget()
            self.risk_panel.pack_forget()
        except Exception:
            pass
        self._add("error", "EMERGENCY STOP ON. Sab control actions ruk gaye.\n")
        self._add("dim", "Clear karne ke liye: pc resume\n")
        self._refresh_pc_panel()

    def _hotkey_stop_from_thread(self):
        try:
            self.root.after(0, lambda: self._emergency_stop("Hotkey"))
        except Exception:
            pass

    def _build_gods_eye_panel(self, parent):
        self.gods_eye_model = GodsEyePanel()
        header = tk.Frame(parent, bg=PANEL)
        header.pack(fill="x", padx=10, pady=(8, 4))
        tk.Label(header, text="GOD'S EYE VIEW", fg=CYAN, bg=PANEL,
                 font=SMALL).pack(side="left")
        row = tk.Frame(parent, bg=PANEL)
        row.pack(fill="x", padx=10, pady=(0, 4))
        tk.Button(row, text="Open map window", command=self._open_gods_eye,
                  bg=BG, fg=CYAN, relief="flat", font=SMALL,
                  activebackground=CYAN, activeforeground=BG,
                  cursor="hand2").pack(side="left")
        tk.Button(row, text="Refresh", command=self._refresh_gods_eye_text,
                  bg=BG, fg=PURPLE, relief="flat", font=SMALL,
                  activebackground=PURPLE, activeforeground=BG,
                  cursor="hand2").pack(side="left", padx=(6, 0))
        self.gods_text = tk.Text(
            parent, height=9, bg=BG, fg=TEXT, relief="flat", font=SMALL,
            wrap="word", padx=8, pady=5, state="disabled")
        self.gods_text.pack(fill="x", padx=10, pady=(0, 8))
        self._refresh_gods_eye_text()

    def _refresh_gods_eye_text(self):
        if self._closed or not hasattr(self, "gods_text"):
            return
        try:
            content = self.gods_eye_model.summary()
            self.gods_text.configure(state="normal")
            self.gods_text.delete("1.0", "end")
            self.gods_text.insert("end", content)
            self.gods_text.configure(state="disabled")
        except Exception:
            pass

    def _open_gods_eye(self):
        if self._closed:
            return
        try:
            if self._gods_window is not None and self._gods_window.win.winfo_exists():
                self._gods_window.win.lift()
                self._gods_window.win.focus_set()
                return
        except Exception:
            self._gods_window = None
        try:
            from .gui_gods_eye import GodsEyeWindow

            def closed():
                self._gods_window = None
                self._refresh_gods_eye_text()

            self._gods_window = GodsEyeWindow(
                self.root, data=self.data, panel_model=self.gods_eye_model,
                on_close=closed)
        except Exception as exc:
            self._add("dim", "God's Eye View window nahi khuli: {0}\n".format(exc))

    def _build_research_panel(self, parent):
        self.research_model = ResearchPanel()
        header = tk.Frame(parent, bg=PANEL)
        header.pack(fill="x", padx=10, pady=(8, 4))
        tk.Label(header, text="DEEP RESEARCH", fg=CYAN, bg=PANEL,
                 font=SMALL).pack(side="left")
        self.research_entry = tk.Entry(
            parent, bg=BG, fg=TEXT, insertbackground=CYAN, relief="flat",
            font=SMALL)
        self.research_entry.pack(fill="x", padx=10, ipady=4)
        self._research_placeholder = "Topic or domain"
        self.research_entry.insert(0, self._research_placeholder)
        self.research_entry.config(fg=DIM)
        self.research_entry.bind("<FocusIn>", self._research_focus_in)
        self.research_entry.bind("<FocusOut>", self._research_focus_out)
        self.research_entry.bind(
            "<Return>", lambda _event: self._submit_research())
        row = tk.Frame(parent, bg=PANEL)
        row.pack(fill="x", padx=10, pady=6)
        self.research_deep_var = tk.IntVar(value=0)
        tk.Checkbutton(
            row, text="Deep", variable=self.research_deep_var, bg=PANEL,
            fg=TEXT, selectcolor=BG, activebackground=PANEL,
            activeforeground=CYAN, font=SMALL).pack(side="left")
        tk.Label(row, text="Sources", fg=DIM, bg=PANEL,
                 font=SMALL).pack(side="left", padx=(8, 2))
        self.research_sources_var = tk.StringVar(value="5")
        tk.Spinbox(
            row, from_=1, to=15, width=3, textvariable=self.research_sources_var,
            bg=BG, fg=TEXT, insertbackground=CYAN, relief="flat",
            font=SMALL, buttonbackground=PANEL).pack(side="left")
        tk.Button(row, text="Research", command=self._submit_research,
                  bg=BG, fg=CYAN, relief="flat", font=SMALL,
                  activebackground=CYAN, activeforeground=BG,
                  cursor="hand2").pack(side="left", padx=(8, 0))
        tk.Button(row, text="Refresh", command=self._refresh_research,
                  bg=BG, fg=PURPLE, relief="flat", font=SMALL,
                  activebackground=PURPLE, activeforeground=BG,
                  cursor="hand2").pack(side="left", padx=(6, 0))
        self.research_text = tk.Text(
            parent, height=8, bg=BG, fg=TEXT, relief="flat",
            font=SMALL, wrap="word", padx=8, pady=6, state="disabled")
        self.research_text.pack(fill="x", padx=10, pady=(0, 8))
        self._refresh_research()

    def _research_focus_in(self, _event=None):
        if self.research_entry.get() == self._research_placeholder:
            self.research_entry.delete(0, "end")
            self.research_entry.config(fg=TEXT)

    def _research_focus_out(self, _event=None):
        if not self.research_entry.get():
            self.research_entry.insert(0, self._research_placeholder)
            self.research_entry.config(fg=DIM)

    def _submit_research(self):
        topic = self.research_entry.get().strip()
        if not topic or topic == self._research_placeholder:
            return
        if self.engine is None:
            return
        try:
            sources = int(self.research_sources_var.get())
        except (TypeError, ValueError):
            sources = 5
        sources = max(1, min(sources, 15))
        line = "research {0} --sources {1}".format(topic, sources)
        if self.research_deep_var.get():
            line += " --deep"
        if not self.engine.submit(line):
            self._add("dim", "WAVE is still thinking. Wait one moment, UD sir.\n")
        else:
            self._add("system", "> " + line + "\n")

    def _refresh_research(self):
        if self._closed or not hasattr(self, "research_text"):
            return
        report = self.research_model.latest()
        content = self.research_model.format(report)
        self.research_text.configure(state="normal")
        self.research_text.delete("1.0", "end")
        self.research_text.insert("end", content)
        self.research_text.configure(state="disabled")

    def _build_osint_panel(self, parent):
        self.osint_model = OsintPanel()
        header = tk.Frame(parent, bg=PANEL)
        header.pack(fill="x", padx=10, pady=(8, 4))
        tk.Label(header, text="OSINT ADD-ONS", fg=CYAN, bg=PANEL,
                 font=SMALL).pack(side="left")

        # Subdomains / harvest.
        tk.Label(parent, text="Subdomains (free sources)", fg=DIM, bg=PANEL,
                 font=SMALL).pack(anchor="w", padx=10)
        self.osint_domain_entry = tk.Entry(
            parent, bg=BG, fg=TEXT, insertbackground=CYAN, relief="flat",
            font=SMALL)
        self.osint_domain_entry.pack(fill="x", padx=10, ipady=3)
        self.osint_domain_entry.bind(
            "<Return>", lambda _event: self._submit_osint_domain())
        row = tk.Frame(parent, bg=PANEL)
        row.pack(fill="x", padx=10, pady=(3, 6))
        self.osint_harvest_var = tk.IntVar(value=0)
        tk.Checkbutton(
            row, text="Harvest", variable=self.osint_harvest_var, bg=PANEL,
            fg=TEXT, selectcolor=BG, activebackground=PANEL,
            activeforeground=CYAN, font=SMALL).pack(side="left")
        tk.Button(row, text="Run", command=self._submit_osint_domain,
                  bg=BG, fg=CYAN, relief="flat", font=SMALL,
                  activebackground=CYAN, activeforeground=BG,
                  cursor="hand2").pack(side="left", padx=(8, 0))

        # Self-check username.
        tk.Label(parent, text="Self-check username (apna hi)", fg=DIM,
                 bg=PANEL, font=SMALL).pack(anchor="w", padx=10)
        self.osint_user_entry = tk.Entry(
            parent, bg=BG, fg=TEXT, insertbackground=CYAN, relief="flat",
            font=SMALL)
        self.osint_user_entry.pack(fill="x", padx=10, ipady=3)
        row = tk.Frame(parent, bg=PANEL)
        row.pack(fill="x", padx=10, pady=(3, 6))
        self.osint_user_confirm_var = tk.IntVar(value=0)
        tk.Checkbutton(
            row, text="Ye mera apna username hai",
            variable=self.osint_user_confirm_var, bg=PANEL, fg=TEXT,
            selectcolor=BG, activebackground=PANEL, activeforeground=CYAN,
            font=SMALL).pack(side="left")
        tk.Button(row, text="Check", command=self._submit_osint_username,
                  bg=BG, fg=CYAN, relief="flat", font=SMALL,
                  activebackground=CYAN, activeforeground=BG,
                  cursor="hand2").pack(side="left", padx=(6, 0))

        # Self-check email.
        tk.Label(parent, text="Self-check email (apna hi)", fg=DIM,
                 bg=PANEL, font=SMALL).pack(anchor="w", padx=10)
        self.osint_email_entry = tk.Entry(
            parent, bg=BG, fg=TEXT, insertbackground=CYAN, relief="flat",
            font=SMALL)
        self.osint_email_entry.pack(fill="x", padx=10, ipady=3)
        row = tk.Frame(parent, bg=PANEL)
        row.pack(fill="x", padx=10, pady=(3, 6))
        self.osint_email_confirm_var = tk.IntVar(value=0)
        tk.Checkbutton(
            row, text="Ye mera apna email hai",
            variable=self.osint_email_confirm_var, bg=PANEL, fg=TEXT,
            selectcolor=BG, activebackground=PANEL, activeforeground=CYAN,
            font=SMALL).pack(side="left")
        tk.Button(row, text="Check", command=self._submit_osint_email,
                  bg=BG, fg=CYAN, relief="flat", font=SMALL,
                  activebackground=CYAN, activeforeground=BG,
                  cursor="hand2").pack(side="left", padx=(6, 0))

        self.osint_text = tk.Text(
            parent, height=7, bg=BG, fg=TEXT, relief="flat",
            font=SMALL, wrap="word", padx=8, pady=5, state="disabled")
        self.osint_text.pack(fill="x", padx=10, pady=(0, 8))
        self._refresh_osint()

    def _submit_osint_domain(self):
        domain = self.osint_domain_entry.get().strip()
        if not domain or self.engine is None:
            return
        mode = "harvest" if self.osint_harvest_var.get() else "subdomains"
        line = "osint {0} {1} --limit 20".format(mode, domain)
        if not self.engine.submit(line):
            self._add("dim", "WAVE is still thinking. Wait one moment, UD sir.\n")
        else:
            self._add("system", "> " + line + "\n")

    def _submit_osint_username(self):
        username = self.osint_user_entry.get().strip()
        if not username or self.engine is None:
            return
        if not self.osint_user_confirm_var.get():
            self._add("dim", "Pehle confirm karo: ye tumhara apna username hai.\n")
            return
        line = "osint self check-username {0} --confirm".format(username)
        if not self.engine.submit(line):
            self._add("dim", "WAVE is still thinking. Wait one moment, UD sir.\n")
        else:
            self._add("system", "> " + line + "\n")

    def _submit_osint_email(self):
        email = self.osint_email_entry.get().strip()
        if not email or self.engine is None:
            return
        if not self.osint_email_confirm_var.get():
            self._add("dim", "Pehle confirm karo: ye tumhara apna email hai.\n")
            return
        line = "osint self check-email {0} --confirm".format(email)
        if not self.engine.submit(line):
            self._add("dim", "WAVE is still thinking. Wait one moment, UD sir.\n")
        else:
            self._add("system", "> " + line + "\n")

    def _refresh_osint(self):
        if self._closed or not hasattr(self, "osint_text"):
            return
        result = self.osint_model.latest()
        content = self.osint_model.format(result)
        self.osint_text.configure(state="normal")
        self.osint_text.delete("1.0", "end")
        self.osint_text.insert("end", content)
        self.osint_text.configure(state="disabled")

    def _build_checkpoint_panel(self, parent):
        self.checkpoint_model = CheckpointPanel()
        header = tk.Frame(parent, bg=PANEL)
        header.pack(fill="x", padx=10, pady=(8, 4))
        tk.Label(header, text="CHECKPOINTS", fg=CYAN, bg=PANEL,
                 font=SMALL).pack(side="left")
        self.cp_count_label = tk.Label(header, text="0", fg=PURPLE,
                                       bg=PANEL, font=SMALL)
        self.cp_count_label.pack(side="right")
        self.cp_list = tk.Listbox(
            parent, height=7, bg=BG, fg=TEXT, relief="flat", font=SMALL,
            selectbackground=PURPLE, selectforeground=BG,
            highlightthickness=0, activestyle="none")
        self.cp_list.pack(fill="x", padx=10, pady=(0, 6))
        row = tk.Frame(parent, bg=PANEL)
        row.pack(fill="x", padx=10, pady=(0, 8))
        tk.Button(row, text="Restore", command=self._restore_checkpoint,
                  bg=BG, fg=CYAN, relief="flat", font=SMALL,
                  activebackground=CYAN, activeforeground=BG,
                  cursor="hand2").pack(side="left")
        tk.Button(row, text="Refresh", command=self._refresh_checkpoints,
                  bg=BG, fg=PURPLE, relief="flat", font=SMALL,
                  activebackground=PURPLE, activeforeground=BG,
                  cursor="hand2").pack(side="left", padx=(6, 0))
        self._cp_items = []
        self._refresh_checkpoints()

    def _refresh_checkpoints(self):
        if self._closed or not hasattr(self, "cp_list"):
            return
        self._cp_items = self.checkpoint_model.items()
        self.cp_list.delete(0, "end")
        for record in self._cp_items:
            self.cp_list.insert("end", self.checkpoint_model.format_item(record))
        self.cp_count_label.config(text=str(len(self._cp_items)))

    def _restore_checkpoint(self):
        selection = self.cp_list.curselection()
        if not selection:
            self._add("dim", "Pehle ek checkpoint select karo, UD sir.\n")
            return
        index = int(selection[0])
        if index >= len(self._cp_items):
            return
        checkpoint_id = self._cp_items[index].get("id")
        if not checkpoint_id or self.engine is None:
            return
        line = "checkpoint restore " + checkpoint_id
        if not self.engine.submit(line):
            self._add("dim", "WAVE is still thinking. Wait one moment, UD sir.\n")
        else:
            self._add("system", "> " + line + "\n")

    def _build_inspector_panel(self, parent):
        self.inspector_model = InspectorPanel()
        header = tk.Frame(parent, bg=PANEL)
        header.pack(fill="x", padx=10, pady=(8, 4))
        tk.Label(header, text="APP INSPECTOR", fg=CYAN, bg=PANEL,
                 font=SMALL).pack(side="left")
        self.insp_entry = tk.Entry(
            parent, bg=BG, fg=TEXT, insertbackground=CYAN, relief="flat",
            font=SMALL)
        self.insp_entry.pack(fill="x", padx=10, ipady=4)
        self._insp_placeholder = "APK / EXE / IPA / URL"
        self.insp_entry.insert(0, self._insp_placeholder)
        self.insp_entry.config(fg=DIM)
        self.insp_entry.bind("<FocusIn>", self._insp_focus_in)
        self.insp_entry.bind("<FocusOut>", self._insp_focus_out)
        self.insp_entry.bind("<Return>", lambda _event: self._submit_inspect())
        row = tk.Frame(parent, bg=PANEL)
        row.pack(fill="x", padx=10, pady=6)
        tk.Button(row, text="Inspect", command=self._submit_inspect,
                  bg=BG, fg=CYAN, relief="flat", font=SMALL,
                  activebackground=CYAN, activeforeground=BG,
                  cursor="hand2").pack(side="left")
        tk.Button(row, text="Refresh", command=self._refresh_inspector,
                  bg=BG, fg=PURPLE, relief="flat", font=SMALL,
                  activebackground=PURPLE, activeforeground=BG,
                  cursor="hand2").pack(side="left", padx=(6, 0))
        self.insp_open_button = tk.Button(
            row, text="Open report", command=self._open_inspector_report,
            bg=BG, fg=CYAN, relief="flat", font=SMALL,
            activebackground=CYAN, activeforeground=BG, cursor="hand2",
            state="disabled")
        self.insp_open_button.pack(side="left", padx=(6, 0))
        self._last_insp_report = ""
        self.insp_text = tk.Text(
            parent, height=12, bg=BG, fg=TEXT, relief="flat",
            font=SMALL, wrap="word", padx=8, pady=6, state="disabled")
        self.insp_text.pack(fill="both", expand=True, padx=10, pady=(0, 8))
        self._refresh_inspector()

    def _insp_focus_in(self, _event=None):
        if self.insp_entry.get() == self._insp_placeholder:
            self.insp_entry.delete(0, "end")
            self.insp_entry.config(fg=TEXT)

    def _insp_focus_out(self, _event=None):
        if not self.insp_entry.get():
            self.insp_entry.insert(0, self._insp_placeholder)
            self.insp_entry.config(fg=DIM)

    def _submit_inspect(self):
        target = self.insp_entry.get().strip()
        if not target or target == self._insp_placeholder:
            return
        if self.engine is None:
            return
        if not self.engine.submit("inspect " + target):
            self._add("dim", "WAVE is still thinking. Wait one moment, UD sir.\n")
        else:
            self._add("system", "> inspect {0}\n".format(target))

    def _refresh_inspector(self):
        if self._closed or not hasattr(self, "insp_text"):
            return
        report = self.inspector_model.latest()
        content = self.inspector_model.format(report)
        self.insp_text.configure(state="normal")
        self.insp_text.delete("1.0", "end")
        self.insp_text.insert("end", content)
        self.insp_text.configure(state="disabled")
        path = ""
        if isinstance(report, dict):
            path = report.get("_report_path") or report.get("report_path") or ""
        self._last_insp_report = path if path and Path(path).is_file() else ""
        if hasattr(self, "insp_open_button"):
            self.insp_open_button.configure(
                state="normal" if self._last_insp_report else "disabled")

    def _open_inspector_report(self):
        path = getattr(self, "_last_insp_report", "")
        if not path or not Path(path).is_file():
            return
        try:
            webbrowser.open(Path(path).resolve().as_uri())
        except Exception:
            pass

    def _build_memory_panel(self, parent, dock=True):
        self.memory_model = MemoryPanel(self.data)
        self.mem_panel = tk.Frame(parent, bg=PANEL)
        if dock:
            self.mem_panel.pack(fill="x", side="bottom")
        else:
            self.mem_panel.pack(fill="both", expand=True)
        header = tk.Frame(self.mem_panel, bg=PANEL)
        header.pack(fill="x", padx=10, pady=(8, 4))
        tk.Label(header, text="MEMORY", fg=CYAN, bg=PANEL,
                 font=SMALL).pack(side="left")
        self.mem_count_label = tk.Label(header, text="0", fg=PURPLE,
                                        bg=PANEL, font=SMALL)
        self.mem_count_label.pack(side="right")

        self.mem_search = tk.Entry(
            self.mem_panel, bg=BG, fg=TEXT, insertbackground=CYAN,
            relief="flat", font=SMALL)
        self.mem_search.pack(fill="x", padx=10, ipady=4)
        self.mem_search.bind("<Return>", lambda _event: self._refresh_memory())

        row = tk.Frame(self.mem_panel, bg=PANEL)
        row.pack(fill="x", padx=10, pady=6)
        tk.Button(row, text="Search", command=self._refresh_memory,
                  bg=BG, fg=CYAN, relief="flat", font=SMALL,
                  activebackground=CYAN, activeforeground=BG,
                  cursor="hand2").pack(side="left")
        tk.Button(row, text="Delete", command=self._delete_memory,
                  bg=BG, fg=ERR, relief="flat", font=SMALL,
                  activebackground=ERR, activeforeground=BG,
                  cursor="hand2").pack(side="left", padx=(6, 0))

        self.mem_list = tk.Listbox(
            self.mem_panel, height=7, bg=BG, fg=TEXT, relief="flat",
            font=SMALL, selectbackground=PURPLE, selectforeground=BG,
            highlightthickness=0, activestyle="none")
        self.mem_list.pack(fill="x", padx=10, pady=(0, 8))
        self._mem_items = []
        self._refresh_memory("")

    def _refresh_memory(self, query=None):
        if self._closed:
            return
        if query is None:
            query = self.mem_search.get().strip()
        self._mem_items = self.memory_model.items(query)
        self.mem_list.delete(0, "end")
        for item in self._mem_items:
            self.mem_list.insert("end", self.memory_model.format_item(item))
        total = self.memory_model.count()
        self.mem_count_label.config(text=str(total))
        try:
            self.memory_count = total
        except Exception:
            pass

    def _delete_memory(self):
        selection = self.mem_list.curselection()
        if not selection:
            return
        index = int(selection[0])
        if index >= len(self._mem_items):
            return
        memory_id = self._mem_items[index].get("id")
        if memory_id is not None and self.memory_model.forget(memory_id):
            self._refresh_memory()
            self._update_status()

    def _build_canvas(self, parent):
        self.canvas = tk.Canvas(parent, bg=BG, highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.cx, self.cy = 550, 250
        self._sphere_R = 150
        self._sphere_ready = False
        self.canvas.bind("<Configure>", self._on_canvas_resize)
        self._tick()

    def _on_canvas_resize(self, _event=None):
        if self._closed:
            return
        if self._sphere_resize_job is not None:
            try:
                self.root.after_cancel(self._sphere_resize_job)
            except Exception:
                pass
        try:
            self._sphere_resize_job = self.root.after(80, self._draw_sphere)
        except Exception:
            self._draw_sphere()

    def _draw_sphere(self):
        """Draw the orange/gold holographic sphere (core, wireframe, rings,
        dots, rays). Lightweight Canvas items only."""
        if self._closed or not hasattr(self, "canvas"):
            return
        self._sphere_resize_job = None
        try:
            self.canvas.delete("sphere")
            width = self.canvas.winfo_width()
            height = self.canvas.winfo_height()
        except Exception:
            return
        if width <= 10:
            width = 1100
        if height <= 10:
            height = 500
        self.cx = width / 2.0
        self.cy = height * 0.47
        R = max(85.0, min(190.0, min(width * 0.30, height * 0.36)))
        self._sphere_R = R
        cx, cy = self.cx, self.cy
        self._sphere_rings = []
        self._sphere_rays = []
        self._sphere_dots = []
        self._sphere_particles = []
        random.seed(20)

        # Soft outer halo rings.
        for factor, color, line_width in (
                (1.42, "#2a1404", 1), (1.28, ORANGE_DARK, 2),
                (1.16, "#5a2c08", 1)):
            self.canvas.create_oval(
                cx - R * factor, cy - R * factor,
                cx + R * factor, cy + R * factor,
                outline=color, width=line_width, tags="sphere")

        # Outer dotted ring (rotates slowly).
        for index in range(40):
            angle = (index / 40.0) * math.tau + random.uniform(-0.04, 0.04)
            radius = R * random.uniform(1.08, 1.24)
            size = random.choice((1, 1, 2, 2, 2))
            color = random.choice((GOLD, ORANGE, ORANGE_BRIGHT, "#c96a12"))
            x = cx + math.cos(angle) * radius
            y = cy + math.sin(angle) * radius
            item = self.canvas.create_oval(
                x - size, y - size, x + size, y + size,
                fill=color, outline="", tags="sphere")
            self._sphere_dots.append({
                "item": item, "angle": angle, "radius": radius,
                "size": size})

        # Floating particles around the sphere.
        for _index in range(22):
            angle = random.uniform(0, math.tau)
            radius = R * random.uniform(1.0, 1.48)
            size = random.choice((1, 1, 2))
            x = cx + math.cos(angle) * radius
            y = cy + math.sin(angle) * radius
            color = random.choice((GOLD, ORANGE, "#d98a2b"))
            item = self.canvas.create_oval(
                x - size, y - size, x + size, y + size,
                fill=color, outline="", tags="sphere")
            self._sphere_particles.append({
                "item": item, "angle": angle, "radius": radius,
                "size": size, "speed": random.uniform(0.15, 0.5)})

        # Wireframe globe in the middle.
        wg = R * 0.46
        self.canvas.create_oval(
            cx - wg, cy - wg, cx + wg, cy + wg,
            outline=ORANGE_DIM, width=1, tags="sphere")
        for frac in (-0.72, -0.45, -0.18, 0.18, 0.45, 0.72):
            y = cy + frac * wg
            half = wg * math.sqrt(max(0.0, 1.0 - frac * frac))
            self.canvas.create_line(
                cx - half, y, cx + half, y, fill="#7a3f0e", width=1,
                tags="sphere")
        for factor in (0.35, 0.68, 1.0):
            self.canvas.create_oval(
                cx - wg * factor, cy - wg, cx + wg * factor, cy + wg,
                outline="#8a4a12", width=1, tags="sphere")
        for angle in range(0, 180, 30):
            rad = math.radians(angle)
            dx, dy = math.cos(rad) * wg, math.sin(rad) * wg
            self.canvas.create_line(
                cx - dx, cy - dy, cx + dx, cy + dy, fill="#4a2608",
                width=1, tags="sphere")

        # Rotating thick orange/gold rings (with dim glow underlays).
        specs = (
            (0.98, 8, ORANGE, 1.6, 105, 20),
            (0.98, 3, GOLD, 1.6, 70, 150),
            (0.78, 5, ORANGE_BRIGHT, -1.2, 85, 200),
            (0.62, 3, GOLD, 1.0, 60, 40),
            (1.10, 2, ORANGE_DIM, 0.7, 140, 280),
        )
        for factor, line_width, color, speed, extent, start in specs:
            radius = R * factor
            glow = self.canvas.create_arc(
                cx - radius, cy - radius, cx + radius, cy + radius,
                start=start, extent=extent, style="arc",
                outline=ORANGE_DARK, width=line_width + 4, tags="sphere")
            item = self.canvas.create_arc(
                cx - radius, cy - radius, cx + radius, cy + radius,
                start=start, extent=extent, style="arc",
                outline=color, width=line_width, tags="sphere")
            self._sphere_rings.append({
                "item": item, "glow": glow, "speed": speed,
                "start": start, "extent": extent})

        # Bright rays from the core outward.
        for index in range(10):
            angle = (index / 10.0) * math.tau + 0.2
            length = R * random.uniform(0.75, 1.35)
            color = GOLD if index % 3 == 0 else ORANGE
            line_width = 2 if index % 2 == 0 else 1
            item = self.canvas.create_line(
                cx, cy, cx + math.cos(angle) * length,
                cy + math.sin(angle) * length, fill=color,
                width=line_width, tags="sphere")
            self._sphere_rays.append({
                "item": item, "angle": angle, "length": length,
                "speed": random.uniform(0.25, 0.7) *
                (1 if index % 2 else -1),
                "color": color, "width": line_width})

        # Bright core with glow.
        self._sphere_core = {}
        for key, radius, fill, outline, line_width in (
                ("glow", 42, "", "#5a2a06", 2),
                ("mid", 28, "", ORANGE, 2),
                ("core", 17, GOLD, "#fff0c8", 1),
                ("inner", 9, "#fff7e0", "", 0)):
            item = self.canvas.create_oval(
                cx - radius, cy - radius, cx + radius, cy + radius,
                fill=fill, outline=outline, width=line_width, tags="sphere")
            self._sphere_core[key] = {"item": item, "radius": radius}

        self.rings = self._sphere_rings
        self.particles = self._sphere_particles
        self._sphere_ready = True

    def _build_status(self, parent):
        self.status = tk.Frame(parent, bg=PANEL, height=30)
        self.status.pack(fill="x", side="bottom")
        for key in ("mode", "coder", "auto", "model", "chromium", "memory",
                    "time"):
            label = tk.Label(self.status, text="", fg=DIM, bg=PANEL,
                             font=SMALL)
            label.pack(side="left", padx=9)
            self.status_labels[key] = label
        self.think_label = tk.Label(self.status, text="", fg=CYAN, bg=PANEL,
                                    font=SMALL)
        self.think_label.pack(side="right", padx=10)
        self._update_status()

    # ------------------------------------------------------ coding agent
    def _build_mode_bar(self, parent):
        self.mode_bar = tk.Frame(parent, bg=PANEL, height=34)
        self.mode_bar.pack(fill="x", side="top")
        tk.Label(self.mode_bar, text="AGENT", fg=DIM, bg=PANEL,
                 font=SMALL).pack(side="left", padx=(10, 6))
        self.mode_buttons = {}
        for value, label in (("plan", "PLAN"), ("act", "ACT")):
            button = tk.Button(
                self.mode_bar, text=label,
                command=lambda v=value: self._set_mode(v),
                bg=PANEL, fg=DIM, activebackground=CYAN,
                activeforeground=BG, relief="flat",
                font=("Consolas", 9, "bold"), padx=12, cursor="hand2")
            button.pack(side="left", padx=2, pady=4)
            self.mode_buttons[value] = button
        self.auto_btn = tk.Button(
            self.mode_bar, text="AUTO: OFF", command=self._toggle_auto,
            bg=PANEL, fg=DIM, activebackground=ERR,
            activeforeground=BG, relief="flat",
            font=("Consolas", 9, "bold"), padx=10, cursor="hand2")
        self.auto_btn.pack(side="left", padx=(12, 4))
        self.model_var = tk.StringVar()
        options = model_options(self.data)
        if options:
            self.model_var.set(options[0])
        tk.Label(self.mode_bar, text="MODEL", fg=DIM, bg=PANEL,
                 font=SMALL).pack(side="right", padx=(8, 2))
        self.model_menu = tk.OptionMenu(
            self.mode_bar, self.model_var, *(options or ["not set"]),
            command=self._choose_model)
        self.model_menu.config(
            bg=PANEL, fg=CYAN, activebackground=CYAN, activeforeground=BG,
            relief="flat", highlightthickness=0, font=SMALL)
        self.model_menu["menu"].config(
            bg=PANEL, fg=TEXT, activebackground=CYAN, activeforeground=BG,
            font=SMALL)
        self.model_menu.pack(side="right", padx=(0, 8))
        self._refresh_mode_bar()

    def _choose_model(self, label):
        parsed = parse_model_option(label)
        if parsed is None:
            return
        provider, model = parsed
        self.model_var.set(label)
        if self.engine is None:
            return
        line = "model {0} {1}".format(provider, model)
        if not self.engine.submit(line):
            self._add("dim", "WAVE is still thinking. Wait one moment, UD sir.\n")
        else:
            self._add("system", "> " + line + "\n")

    def _refresh_mode_bar(self):
        if self._closed or not hasattr(self, "mode_buttons"):
            return
        current = coder.mode()
        for value, button in self.mode_buttons.items():
            if value == current:
                button.config(bg=CYAN, fg=BG)
            else:
                button.config(bg=PANEL, fg=DIM)
        if coder.auto():
            self.auto_btn.config(text="AUTO: ON", fg=ERR)
        else:
            self.auto_btn.config(text="AUTO: OFF", fg=DIM)

    def _set_mode(self, value):
        try:
            coder.set_mode(value)
        except coder.CoderError as exc:
            self._add("error", str(exc) + "\n")
            return
        if value == "act":
            self._add(
                "system",
                "ACT mode ON. Har edit se pehle diff aur Approve/Reject "
                "aayega.\n")
        else:
            self._add(
                "system",
                "PLAN mode ON. WAVE sirf padhega aur plan likhega.\n")
        self._refresh_mode_bar()
        self._update_status()

    def _toggle_auto(self):
        new_value = not coder.auto()
        if new_value:
            warning = (
                "WARNING, UD sir: Auto-approve ON karne par WAVE har edit aur "
                "command bina poochhe chalayega.\n\n"
                "Destructive commands (delete, format, reset --hard) par phir "
                "bhi alag confirm aayega.\n\nAuto-approve ON karna hai?")
            if messagebox is not None:
                try:
                    if not messagebox.askyesno(
                            "WAVE Auto-approve", warning, parent=self.root):
                        return
                except Exception:
                    return
            self._add("system", "Auto-approve ON. WAVE bina poochhe "
                                "chalayega.\n")
        else:
            self._add("system", "Auto-approve OFF. Har edit/command se "
                                "pehle poochhunga.\n")
        coder.set_auto(new_value)
        self._refresh_mode_bar()
        self._update_status()

    def _build_risk_panel(self, parent):
        self.risk_panel = tk.Frame(parent, bg="#140b05")
        self.risk_title = tk.Label(
            self.risk_panel, text="RISK WARNING", fg=ERR, bg="#140b05",
            font=("Consolas", 10, "bold"), anchor="w")
        self.risk_title.pack(fill="x", padx=10, pady=(6, 2))
        self.risk_text = tk.Text(
            self.risk_panel, height=10, bg="#0a0502", fg=TEXT,
            relief="flat", font=SMALL, wrap="word", padx=8, pady=4,
            state="disabled", cursor="arrow")
        self.risk_text.pack(fill="x", padx=10)
        row = tk.Frame(self.risk_panel, bg="#140b05")
        row.pack(fill="x", padx=10, pady=(4, 6))
        tk.Button(
            row, text="Yes", command=lambda: self._answer_risk("yes"),
            bg=CARD, fg=GOLD, activebackground=ORANGE,
            activeforeground=BG, relief="flat", font=("Consolas", 9, "bold"),
            padx=16, cursor="hand2").pack(side="left")
        tk.Button(
            row, text="No", command=lambda: self._answer_risk("no"),
            bg="#2a1014", fg=ERR, activebackground=ERR,
            activeforeground=BG, relief="flat", font=("Consolas", 9, "bold"),
            padx=16, cursor="hand2").pack(side="left", padx=(8, 0))
        tk.Button(
            row, text="Yes (session)",
            command=lambda: self._answer_risk(risk.SESSION_PHRASE),
            bg=BG, fg=PURPLE, activebackground=PURPLE,
            activeforeground=BG, relief="flat", font=SMALL,
            padx=12, cursor="hand2").pack(side="left", padx=(8, 0))

    def _show_risk(self, warning, box):
        if self._pending_risk is not None:
            try:
                self._pending_risk.put("no")
            except Exception:
                pass
        self._pending_risk = box
        try:
            self.risk_title.config(
                text="RISK WARNING - {0} (always asks)".format(
                    warning.get("category") or "action")
                if warning.get("always_confirm") else
                "RISK WARNING - {0}".format(warning.get("category") or "action"))
            self.risk_text.configure(state="normal")
            self.risk_text.delete("1.0", "end")
            self.risk_text.insert("end", risk.format_warning(warning))
            self.risk_text.configure(state="disabled")
            self.risk_text.see("1.0")
            if not self.risk_panel.winfo_ismapped():
                self.risk_panel.pack(side="bottom", fill="x",
                                     before=self.status)
        except Exception:
            pass

    def _answer_risk(self, answer):
        box = self._pending_risk
        self._pending_risk = None
        try:
            self.risk_panel.pack_forget()
        except Exception:
            pass
        if box is not None:
            try:
                box.put(answer)
            except Exception:
                pass
        mobile.clear_pending()
        if answer == "no":
            mobile.publish_system("PC par approval: Cancelled. Kuch nahi badla.")
            self._add("system", "Cancelled. Kuch nahi badla.\n")
        elif "aage" in str(answer).lower():
            self._add("system",
                      "Yes (session). Isi type ka kaam session bhar allowed; "
                      "delete/format/shutdown phir bhi poochenge.\n")
        else:
            mobile.publish_system("PC par approval: Yes. Action chalu.")
            self._add("system", "Yes. Action chalu.\n")

    def _build_diff_panel(self, parent):
        self.diff_panel = tk.Frame(parent, bg=PANEL)
        self.diff_title = tk.Label(
            self.diff_panel, text="", fg=CYAN, bg=PANEL, font=SMALL,
            anchor="w")
        self.diff_title.pack(fill="x", padx=10, pady=(6, 2))
        self.diff_text = tk.Text(
            self.diff_panel, height=10, bg="#0a0502", fg=TEXT,
            relief="flat", font=("Consolas", 9), wrap="none", padx=8,
            pady=4, state="disabled", cursor="arrow")
        self.diff_text.pack(fill="x", padx=10)
        self.diff_text.tag_configure("diff_head", foreground=CYAN,
                                     font=("Consolas", 9, "bold"))
        self.diff_text.tag_configure("diff_hunk", foreground=PURPLE)
        self.diff_text.tag_configure("diff_ctx", foreground=TEXT)
        self.diff_text.tag_configure("diff_del", foreground=ERR,
                                     background="#200b07")
        self.diff_text.tag_configure("diff_add", foreground=GOLD,
                                     background=ORANGE_DARK)
        row = tk.Frame(self.diff_panel, bg=PANEL)
        row.pack(fill="x", padx=10, pady=(4, 6))
        tk.Button(
            row, text="Approve", command=lambda: self._answer_diff(True),
            bg=CARD, fg=GOLD, activebackground=ORANGE,
            activeforeground=BG, relief="flat", font=("Consolas", 9, "bold"),
            padx=16, cursor="hand2").pack(side="left")
        tk.Button(
            row, text="Reject", command=lambda: self._answer_diff(False),
            bg="#2a1014", fg=ERR, activebackground=ERR,
            activeforeground=BG, relief="flat", font=("Consolas", 9, "bold"),
            padx=16, cursor="hand2").pack(side="left", padx=(8, 0))

    def _show_diff(self, proposal, box):
        if self._pending_diff is not None:
            try:
                self._pending_diff.put(False)
            except Exception:
                pass
        self._pending_diff = box
        title = proposal.get("title") or "WAVE change"
        self.diff_title.config(
            text=title, fg=ERR if proposal.get("destructive") else CYAN)
        self.diff_text.configure(state="normal")
        self.diff_text.delete("1.0", "end")
        for entry in proposal.get("diffs") or []:
            self.diff_text.insert(
                "end", "File: {0}\n".format(entry.get("path")), "diff_head")
            for line in (entry.get("diff") or "").splitlines():
                self.diff_text.insert("end", line + "\n", coder.diff_tag(line))
        for line in proposal.get("preview") or []:
            self.diff_text.insert("end", line + "\n", "diff_hunk")
        self.diff_text.configure(state="disabled")
        self.diff_text.see("1.0")
        if not self.diff_panel.winfo_ismapped():
            self.diff_panel.pack(side="bottom", fill="x", before=self.status)

    def _answer_diff(self, approved):
        box = self._pending_diff
        self._pending_diff = None
        try:
            self.diff_panel.pack_forget()
        except Exception:
            pass
        if box is not None:
            box.put(bool(approved))
        self._add("system", "Approved.\n" if approved else
                  "Rejected. File bilkul nahi badli.\n")

    def _build_command_bar(self, parent):
        bar = tk.Frame(parent, bg=PANEL, height=54)
        bar.pack(fill="x", side="bottom")
        tk.Label(bar, text=">", fg=CYAN, bg=PANEL,
                 font=("Consolas", 18, "bold")).pack(side="left",
                                                     padx=(14, 6))
        self.stop_button = tk.Button(
            bar, text="STOP", command=self._emergency_stop,
            bg="#b00020", fg="#ffffff", activebackground="#ff2a4a",
            activeforeground="#ffffff", relief="flat",
            font=("Consolas", 13, "bold"), padx=18, pady=8,
            cursor="hand2")
        self.stop_button.pack(side="right", padx=(8, 10), pady=6)
        self.entry = tk.Entry(
            bar, bg=PANEL, fg=TEXT, insertbackground=CYAN, relief="flat",
            font=("Consolas", 12))
        self.entry.pack(side="left", fill="x", expand=True, pady=12)
        self.entry.bind("<Return>", self._submit)
        self.entry.bind("<FocusIn>", self._clear_placeholder)
        self.entry.bind("<FocusOut>", self._set_placeholder)
        self._set_placeholder()

    # ---------------------------------------------------------- chat text
    def _add(self, tag, text):
        self.chat.configure(state="normal")
        self.chat.insert("end", text, tag)
        self.chat.see("end")
        self.chat.configure(state="disabled")

    def _type(self, tag, text):
        self._typing.append([tag, text])
        if self._typing_job is None:
            self._type_tick()

    def _type_tick(self):
        if self._closed:
            return
        if not self._typing:
            self._typing_job = None
            return
        chunk = self._typing[0][1][:3]
        self._typing[0][1] = self._typing[0][1][3:]
        self._add(self._typing[0][0], chunk)
        if not self._typing[0][1]:
            self._typing.pop(0)
        self._typing_job = self.root.after(12, self._type_tick)

    # -------------------------------------------------------- command bar
    def _set_placeholder(self, _event=None):
        if not self.entry.get():
            self.entry.insert(0, self._placeholder)
            self.entry.config(fg=DIM)

    def _clear_placeholder(self, _event=None):
        if self.entry.get() == self._placeholder:
            self.entry.delete(0, "end")
            self.entry.config(fg=TEXT)

    def _submit(self, _event=None):
        text = self.entry.get().strip()
        if not text or text == self._placeholder:
            return
        self.entry.delete(0, "end")
        self.entry.config(fg=TEXT)
        if self.engine is None:
            return
        if not self.engine.submit(text):
            self._add("dim", "WAVE is still thinking. Wait one moment, UD sir.\n")

    # ------------------------------------------------------------ events
    def _poll(self):
        if self._closed:
            return
        if self.engine is not None:
            for event in self.engine.poll():
                self._handle_event(event)
        self.root.after(50, self._poll)

    def _handle_event(self, event):
        kind = event[0]
        if kind == "user":
            self._add("user", "UD sir > " + event[1] + "\n")
            mobile.publish_user(event[1], source="gui")
            if event[1].strip().lower() != "voice listen":
                self._set_hero_command(event[1])
            if self.current_view == "home":
                self._refresh_hero_labels()
        elif kind == "reply":
            mobile.publish_reply(event[1])
            self._type("wave", event[1] + "\n\n")
            self._refresh_memory()
            self._refresh_inspector()
            self._refresh_checkpoints()
            self._refresh_research()
            self._refresh_osint()
            self._refresh_pc_panel()
            self._refresh_signin_panel()
            self._refresh_voice_panel()
            was_voice_listen = self._voice_listen_pending
            if was_voice_listen:
                self._voice_listen_pending = False
                self._resume_wake_if_needed()
                spoken = voice.last_voice_command()
                if spoken:
                    self._set_hero_command(spoken)
                    voice.clear_last_voice_command()
                self._refresh_hero_labels()
            if (voice.load_settings().get("tts_enabled") and
                    not was_voice_listen):
                try:
                    threading.Thread(
                        target=voice.speak, args=(event[1],),
                        kwargs={"summary": True}, daemon=True).start()
                except Exception:
                    pass
        elif kind == "thinking":
            self._set_thinking(bool(event[1]))
        elif kind == "ask":
            self._answer_ask(event)
        elif kind == "stream":
            self._add("wave", str(event[1]) + "\n")
        elif kind == "approval":
            self._show_diff(event[1], event[2])
        elif kind == "risk":
            mobile.publish_pending(
                "PC par approval wait kar raha hai: {0}".format(
                    event[1].get("category") or "risk"))
            self._show_risk(event[1], event[2])
        elif kind == "exit":
            self._close()
        elif kind == "switch_cli":
            self.switch_to_cli = True
            self._close()

    def _answer_ask(self, event):
        prompt, secret, box = event[1], event[2], event[3]
        try:
            answer = simpledialog.askstring(
                "WAVE", prompt or "WAVE needs an answer",
                show="*" if secret else None, parent=self.root)
        except Exception:
            answer = None
        box.put("" if answer is None else answer)

    def _ask_from_engine(self, prompt, secret):
        box = queue.Queue()
        self.engine.events.put(("ask", prompt, secret, box))
        try:
            return box.get(timeout=600)
        except queue.Empty:
            raise EOFError

    # ----------------------------------------------------------- status
    def _set_thinking(self, on):
        self._thinking = on
        if on:
            self._think_dots = 0
            self._think_tick()
        else:
            self.think_label.config(text="")

    def _think_tick(self):
        if not self._thinking or self._closed:
            return
        self._think_dots = (self._think_dots + 1) % 4
        self.think_label.config(text="thinking" + "." * self._think_dots)
        self.root.after(300, self._think_tick)

    def _update_status(self):
        if not self.status_labels:
            return
        snapshot = status_snapshot(self.data, chromium=self._chromium)
        self.status_labels["mode"].config(text="MODE " + snapshot["mode"])
        self.status_labels["coder"].config(
            text="AGENT " + snapshot["coder"])
        self.status_labels["auto"].config(
            text="AUTO " + snapshot["auto"])
        self.status_labels["model"].config(text="MODEL " + snapshot["model"])
        self.status_labels["chromium"].config(
            text="CHROMIUM " + snapshot["chromium"])
        self.status_labels["memory"].config(
            text="MEMORY " + str(snapshot["memory"]))
        if hasattr(self, "mem_count_label"):
            self.mem_count_label.config(text=str(snapshot["memory"]))
        self.status_labels["time"].config(text=snapshot["time"])
        self._refresh_mode_bar()
        self._refresh_dashboard()

    def _clock_tick(self):
        if self._closed:
            return
        self._update_status()
        self.root.after(1000, self._clock_tick)

    def _start_chromium_check(self):
        def work():
            try:
                ready = browser_setup.chromium_ready()
            except Exception:
                ready = False
            self._chromium = "ready" if ready else "missing"

        threading.Thread(target=work, daemon=True).start()

    # ------------------------------------------------------------ rings
    def _tick(self):
        if self._closed:
            return
        try:
            if self._sphere_ready and self.current_view == "home":
                self._sphere_tick += 1
                cx, cy = self.cx, self.cy
                for ring in self._sphere_rings:
                    ring["start"] = (ring["start"] + ring["speed"]) % 360
                    self.canvas.itemconfig(ring["item"], start=ring["start"])
                    self.canvas.itemconfig(ring["glow"], start=ring["start"])
                pulse = 1.0 + 0.08 * math.sin(time.time() * 2.2)
                for ray in self._sphere_rays:
                    ray["angle"] = (ray["angle"] +
                                    ray["speed"] * 0.012) % math.tau
                    length = ray["length"] * (
                        0.92 + 0.08 * math.sin(
                            time.time() * 1.7 + ray["angle"] * 3))
                    x2 = cx + math.cos(ray["angle"]) * length
                    y2 = cy + math.sin(ray["angle"]) * length
                    self.canvas.coords(ray["item"], cx, cy, x2, y2)
                if self._sphere_core:
                    for key, entry in self._sphere_core.items():
                        r = entry["radius"] * (
                            pulse if key in ("glow", "mid") else 1.0)
                        self.canvas.coords(
                            entry["item"], cx - r, cy - r, cx + r, cy + r)
                # Dots/particles update on every second tick (lighter on CPU).
                if self._sphere_tick % 2 == 0:
                    for dot in self._sphere_dots:
                        dot["angle"] = (dot["angle"] + 0.006) % math.tau
                        x = cx + math.cos(dot["angle"]) * dot["radius"]
                        y = cy + math.sin(dot["angle"]) * dot["radius"]
                        size = dot["size"]
                        self.canvas.coords(
                            dot["item"], x - size, y - size,
                            x + size, y + size)
                    for particle in self._sphere_particles:
                        particle["angle"] = (
                            particle["angle"] + particle["speed"] * 0.01
                        ) % math.tau
                        x = cx + math.cos(particle["angle"]) * \
                            particle["radius"]
                        y = cy + math.sin(particle["angle"]) * \
                            particle["radius"]
                        size = particle["size"]
                        self.canvas.coords(
                            particle["item"], x - size, y - size,
                            x + size, y + size)
        except Exception:
            pass
        try:
            self.root.after(60, self._tick)
        except Exception:
            pass

    # ------------------------------------------------------------ close
    def _close(self):
        if self._closed:
            return
        self._closed = True
        if self._pending_diff is not None:
            try:
                self._pending_diff.put(False)
            except Exception:
                pass
            self._pending_diff = None
        if self._pending_risk is not None:
            try:
                self._pending_risk.put("no")
            except Exception:
                pass
            self._pending_risk = None
        try:
            pc_control.stop_hotkey_listener()
        except Exception:
            pass
        try:
            voice.set_wake_handler(None)
            voice.stop_wake_listener()
        except Exception:
            pass
        try:
            notify.remove_listener(self._notify_from_thread)
        except Exception:
            pass
        try:
            agents.remove_listener(self._agents_from_thread)
        except Exception:
            pass
        try:
            mobile.unregister_submit(self._mobile_submit_from_phone)
            mobile.stop()
        except Exception:
            pass
        if self._toast_job is not None:
            try:
                self.root.after_cancel(self._toast_job)
            except Exception:
                pass
            self._toast_job = None
        if self.engine is not None:
            self.engine.stop()
        mcp.close_all()
        try:
            store.save(self.data)
        except Exception:
            pass
        session.clear()
        try:
            self.root.destroy()
        except Exception:
            pass

    def run(self):
        self.root.mainloop()
        return 0
