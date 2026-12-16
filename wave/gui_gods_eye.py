"""God's Eye View GUI window (Phase 16).

Plain tkinter canvas map, no heavy map package and no API key. The offline
map is a small graticule plus rough continent outlines. Lat/lon go to pixels
with an equirectangular projection. Layer data comes from wave.gods_eye, the
same engine the CLI uses.
"""

import math
import queue
import threading
import webbrowser

from . import gods_eye
from .gui_core import GodsEyePanel

try:
    import tkinter as tk
except ImportError:  # Headless Python without tkinter.
    tk = None

BG = "#050a12"
PANEL = "#07101b"
CYAN = "#38e8ff"
PURPLE = "#a06bff"
TEXT = "#d7e3ea"
DIM = "#5b7a8a"
ERR = "#ff6b8a"
SMALL = ("Consolas", 9)
GRID = "#102334"
COAST = "#1d4b63"
LAYER_COLORS = {
    "quakes": "#ff7043",
    "weather": CYAN,
    "sats": "#ffe066",
    "webcams": PURPLE,
    "flights": "#69f0ae",
    "ships": DIM,
}

# Very small offline coastline outline data: rough shapes, not survey data.
COASTLINES = (
    # North America
    ((-168, 66), (-160, 71), (-140, 70), (-120, 70), (-95, 72), (-80, 73),
     (-62, 60), (-52, 47), (-66, 44), (-76, 35), (-81, 25), (-90, 29),
     (-97, 22), (-105, 20), (-115, 30), (-125, 40), (-125, 49), (-140, 60),
     (-168, 66)),
    # South America
    ((-81, 12), (-70, 12), (-60, 8), (-50, 0), (-35, -7), (-39, -20),
     (-48, -28), (-58, -38), (-66, -55), (-74, -50), (-73, -35), (-71, -18),
     (-80, -3), (-81, 12)),
    # Europe
    ((-10, 36), (-9, 43), (-2, 49), (5, 54), (10, 58), (20, 70), (32, 70),
     (40, 60), (40, 48), (30, 45), (26, 40), (20, 40), (14, 38), (3, 42),
     (-2, 36), (-10, 36)),
    # Africa
    ((-17, 15), (-10, 35), (10, 37), (25, 32), (35, 31), (43, 12), (51, 11),
     (41, -5), (38, -18), (32, -30), (20, -35), (16, -28), (12, -16),
     (8, 4), (-8, 5), (-17, 15)),
    # Asia
    ((30, 70), (60, 72), (95, 76), (140, 72), (175, 66), (160, 60),
     (142, 50), (130, 42), (122, 38), (121, 25), (108, 18), (100, 5),
     (103, 1), (98, 10), (90, 22), (80, 10), (73, 20), (67, 25), (60, 25),
     (50, 30), (40, 38), (32, 42), (40, 55), (30, 70)),
    # Australia
    ((113, -22), (121, -18), (131, -12), (142, -11), (146, -19), (153, -27),
     (150, -37), (142, -38), (135, -35), (129, -32), (115, -34), (113, -22)),
    # Greenland
    ((-45, 60), (-52, 70), (-45, 82), (-25, 82), (-18, 74), (-25, 65),
     (-45, 60)),
    # Antarctica strip
    ((-180, -72), (-120, -74), (-60, -70), (0, -72), (60, -70), (120, -74),
     (180, -72), (180, -88), (-180, -88), (-180, -72)),
)


def project(lat, lon, width, height, zoom=1.0, pan_x=0.0, pan_y=0.0,
            center_lon=0.0, center_lat=0.0):
    """Equirectangular lat/lon to canvas pixels (dateline aware)."""
    delta_lon = ((float(lon) - center_lon + 180.0) % 360.0) - 180.0
    x = width / 2.0 + delta_lon * (width / 360.0) * zoom + pan_x
    y = height / 2.0 - (float(lat) - center_lat) * (height / 180.0) * zoom + pan_y
    return (x, y)


def unproject(x, y, width, height, zoom=1.0, pan_x=0.0, pan_y=0.0,
              center_lon=0.0, center_lat=0.0):
    lon = center_lon + (x - width / 2.0 - pan_x) / max(
        width * zoom / 360.0, 1e-9)
    lat = center_lat - (y - height / 2.0 - pan_y) / max(
        height * zoom / 180.0, 1e-9)
    lon = (lon + 180.0) % 360.0 - 180.0
    lat = max(-90.0, min(90.0, lat))
    return (lat, lon)


def nearest_item(items, x, y, width, height, zoom=1.0, pan_x=0.0,
                 pan_y=0.0, radius=14.0):
    best, best_dist = None, radius
    for item in items or []:
        lat, lon = item.get("lat"), item.get("lon")
        if lat is None or lon is None:
            continue
        px, py = project(lat, lon, width, height, zoom=zoom,
                         pan_x=pan_x, pan_y=pan_y)
        distance = math.hypot(px - x, py - y)
        if distance <= best_dist:
            best, best_dist = item, distance
    return best


def detail_lines(item):
    if not item:
        return []
    lines = [
        "Name: {0}".format(item.get("name") or item.get("id") or "?"),
        "Layer: {0}".format(item.get("layer") or "-"),
    ]
    lat, lon = item.get("lat"), item.get("lon")
    if lat is not None and lon is not None:
        lines.append("Position: {0:.3f}, {1:.3f}".format(float(lat), float(lon)))
    when = item.get("time") or item.get("observed") or ""
    if when:
        lines.append("Time: {0}".format(when))
    if item.get("layer") == "quakes":
        lines.append("Magnitude: {0} | depth: {1} km".format(
            item.get("magnitude"), item.get("depth_km")))
    elif item.get("layer") == "weather":
        lines.append("Conditions: {0} | temp: {1} C | wind: {2} kph".format(
            item.get("conditions"), item.get("temperature_c"),
            item.get("wind_kph")))
    elif item.get("layer") == "sats":
        lines.append("Altitude: {0} km | epoch: {1}".format(
            item.get("altitude_km"), item.get("epoch") or "-"))
    elif item.get("layer") == "flights":
        lines.append("Altitude: {0} m | speed: {1} kts".format(
            item.get("altitude_m"), item.get("speed_kts")))
    elif item.get("layer") == "webcams":
        lines.append("Operator: {0}".format(item.get("operator") or "-"))
        if item.get("url"):
            lines.append("Public link: {0}".format(item["url"]))
    lines.append("Source: {0}".format(item.get("source") or "-"))
    return lines


class GodsEyeWindow:
    """Separate tkinter Toplevel with the map, layers and click detail."""

    def __init__(self, parent, data=None, panel_model=None, fetch=True,
                 fetcher=None, on_close=None):
        if tk is None:
            raise RuntimeError("tkinter is not available")
        self.data = data
        self.panel_model = panel_model or GodsEyePanel()
        self.fetcher = fetcher
        self.on_close = on_close
        self._queue = queue.Queue()
        self._closed = False
        self._poll_job = None
        self._drag_start = None
        self._selected = None
        self.zoom = 1.0
        self.pan_x = 0.0
        self.pan_y = 0.0
        self._layer_vars = {}
        self._last_results = []
        self.win = tk.Toplevel(parent)
        self.win.title("God's Eye View - WAVE")
        self.win.geometry("1080x700")
        self.win.minsize(820, 540)
        self.win.configure(bg=BG)
        self.win.protocol("WM_DELETE_WINDOW", self.close)
        self._build()
        self.redraw()
        self._update_layers_text()
        if fetch:
            self.start_refresh(False)
        self._poll()

    # ------------------------------------------------------------- layout
    def _build(self):
        top = tk.Frame(self.win, bg=PANEL)
        top.pack(fill="x")
        tk.Label(top, text="GOD'S EYE VIEW", fg=CYAN, bg=PANEL,
                 font=("Consolas", 11, "bold")).pack(side="left", padx=10,
                                                     pady=6)
        self.status_label = tk.Label(
            top, text="Local only. Free public feeds. Cache data/cache/gods_eye",
            fg=DIM, bg=PANEL, font=SMALL)
        self.status_label.pack(side="left", padx=8)
        tk.Button(top, text="Fresh", command=lambda: self.start_refresh(True),
                  bg=BG, fg=PURPLE, relief="flat", font=SMALL,
                  activebackground=PURPLE, activeforeground=BG,
                  cursor="hand2").pack(side="right", padx=8)
        tk.Button(top, text="Refresh", command=lambda: self.start_refresh(False),
                  bg=BG, fg=CYAN, relief="flat", font=SMALL,
                  activebackground=CYAN, activeforeground=BG,
                  cursor="hand2").pack(side="right", padx=2)

        body = tk.Frame(self.win, bg=BG)
        body.pack(fill="both", expand=True)
        map_frame = tk.Frame(body, bg=BG)
        map_frame.pack(side="left", fill="both", expand=True)
        self.canvas = tk.Canvas(
            map_frame, bg=BG, highlightthickness=0, cursor="fleur")
        self.canvas.pack(fill="both", expand=True, padx=8, pady=8)
        self.canvas.bind("<Configure>", lambda _e: self.redraw())
        self.canvas.bind("<ButtonPress-1>", self._on_press)
        self.canvas.bind("<B1-Motion>", self._on_drag)
        self.canvas.bind("<ButtonRelease-1>", self._on_release)
        self.canvas.bind("<MouseWheel>", self._on_wheel)
        self.canvas.bind("<Button-4>", lambda e: self._zoom(1.15))
        self.canvas.bind("<Button-5>", lambda e: self._zoom(1 / 1.15))

        side = tk.Frame(body, bg=PANEL, width=270)
        side.pack(side="right", fill="y")
        side.pack_propagate(False)
        tk.Label(side, text="LAYERS", fg=CYAN, bg=PANEL,
                 font=SMALL).pack(anchor="w", padx=10, pady=(8, 2))
        for info in self.panel_model.layers():
            layer_id = info["id"]
            var = tk.IntVar(
                value=1 if self.panel_model.enabled.get(layer_id) else 0)
            self._layer_vars[layer_id] = var
            row = tk.Frame(side, bg=PANEL)
            row.pack(fill="x", padx=10)
            check = tk.Checkbutton(
                row, text="{0}  [{1}]".format(
                    info["name"], "FREE" if info["free"] else "OFF"),
                variable=var, command=lambda lid=layer_id: self._toggle(lid),
                bg=PANEL, fg=LAYER_COLORS.get(layer_id, TEXT),
                selectcolor=BG, activebackground=PANEL,
                activeforeground=CYAN, font=SMALL, anchor="w",
                state="normal" if info["free"] else "disabled")
            check.pack(side="left")
            tk.Label(row, text=str(info["ttl"]) + "s" if info["ttl"] else "-",
                     fg=DIM, bg=PANEL, font=SMALL).pack(side="right")

        row = tk.Frame(side, bg=PANEL)
        row.pack(fill="x", padx=10, pady=(8, 2))
        tk.Label(row, text="Weather city", fg=DIM, bg=PANEL,
                 font=SMALL).pack(side="left")
        self.city_entry = tk.Entry(row, bg=BG, fg=TEXT,
                                   insertbackground=CYAN, relief="flat",
                                   font=SMALL, width=12)
        self.city_entry.pack(side="left", padx=(6, 0))
        self.city_entry.bind("<Return>", lambda _e: self.start_refresh(False))

        row = tk.Frame(side, bg=PANEL)
        row.pack(fill="x", padx=10, pady=(4, 2))
        tk.Label(row, text="Quake min mag", fg=DIM, bg=PANEL,
                 font=SMALL).pack(side="left")
        self.min_mag_entry = tk.Entry(row, bg=BG, fg=TEXT,
                                      insertbackground=CYAN, relief="flat",
                                      font=SMALL, width=6)
        self.min_mag_entry.insert(0, "0")
        self.min_mag_entry.pack(side="left", padx=(6, 0))

        row = tk.Frame(side, bg=PANEL)
        row.pack(fill="x", padx=10, pady=(6, 4))
        tk.Button(row, text="Reset view", command=self.reset_view,
                  bg=BG, fg=CYAN, relief="flat", font=SMALL,
                  activebackground=CYAN, activeforeground=BG,
                  cursor="hand2").pack(side="left")
        tk.Label(row, text="wheel zoom", fg=DIM, bg=PANEL,
                 font=SMALL).pack(side="right")

        self.layers_text = tk.Text(
            side, height=8, bg=BG, fg=TEXT, relief="flat", font=SMALL,
            wrap="word", padx=6, pady=5, state="disabled")
        self.layers_text.pack(fill="x", padx=10, pady=(4, 4))

        tk.Label(side, text="DETAIL (click a dot)", fg=CYAN, bg=PANEL,
                 font=SMALL).pack(anchor="w", padx=10, pady=(4, 2))
        self.detail_text = tk.Text(
            side, height=11, bg=BG, fg=TEXT, relief="flat", font=SMALL,
            wrap="word", padx=6, pady=5, state="disabled")
        self.detail_text.pack(fill="both", expand=True, padx=10, pady=(0, 8))
        self.detail_text.configure(state="normal")
        self.detail_text.insert("end", "Koi dot click karo, UD sir.")
        self.detail_text.configure(state="disabled")
        self.open_link_button = tk.Button(
            side, text="Open public link", command=self._open_link,
            bg=BG, fg=CYAN, relief="flat", font=SMALL,
            activebackground=CYAN, activeforeground=BG, cursor="hand2",
            state="disabled")
        self.open_link_button.pack(fill="x", padx=10, pady=(0, 8))

    # ------------------------------------------------------------- layers
    def _toggle(self, layer_id):
        var = self._layer_vars.get(layer_id)
        if var is None:
            return
        allowed = self.panel_model.toggle(layer_id, bool(var.get()))
        if not allowed:
            var.set(0)
        self.redraw()

    def _city(self):
        try:
            return self.city_entry.get().strip()
        except Exception:
            return ""

    def _min_mag(self):
        try:
            return float(self.min_mag_entry.get().strip() or 0)
        except (TypeError, ValueError):
            return 0.0

    def start_refresh(self, fresh=False):
        if self._closed:
            return
        city = self._city()
        minimum = self._min_mag()
        self.status_label.config(text="Loading layers...")

        def work():
            try:
                results = self.panel_model.refresh(
                    fresh=fresh, fetcher=self.fetcher, city=city or None,
                    min_mag=minimum)
            except Exception as exc:
                results = [gods_eye._base_result(
                    "quakes", error=str(exc),
                    limitation="Layer refresh fail: {0}".format(exc))]
            self._queue.put(results)

        threading.Thread(target=work, daemon=True).start()

    def _poll(self):
        if self._closed:
            return
        try:
            while True:
                results = self._queue.get_nowait()
                self._apply_results(results)
        except queue.Empty:
            pass
        except Exception:
            pass
        try:
            self._poll_job = self.win.after(150, self._poll)
        except Exception:
            self._poll_job = None

    def _apply_results(self, results):
        self._last_results = list(results or [])
        self._update_layers_text()
        self.rerender_all()
        stamp = ""
        for result in self._last_results:
            if result.get("last_updated"):
                stamp = result["last_updated"]
                break
        if stamp:
            self.status_label.config(
                text="Last updated: {0} | cached/offline OK".format(stamp))
        else:
            self.status_label.config(
                text="No fresh data; limitations right side me dekho")

    def _update_layers_text(self):
        if self._closed or not hasattr(self, "layers_text"):
            return
        results = {item.get("layer"): item for item in self._last_results}
        lines = []
        for result in self._last_results:
            lines.append("{0}: {1} item(s)".format(
                result.get("title") or result.get("layer"),
                result.get("count", 0)))
            if result.get("last_updated"):
                flag = " [cache]" if result.get("cached") else ""
                if result.get("stale"):
                    flag += " [STALE]"
                lines.append("  updated {0}{1}".format(
                    result["last_updated"], flag))
            if result.get("limitation"):
                lines.append("  ! " + str(result["limitation"])[:220])
            lines.append("")
        if not lines:
            lines.append(self.panel_model.summary())
        self.layers_text.configure(state="normal")
        self.layers_text.delete("1.0", "end")
        self.layers_text.insert("end", "\n".join(lines)[:2200])
        self.layers_text.configure(state="disabled")

    # ---------------------------------------------------------------- map
    def _size(self):
        width = max(int(self.canvas.winfo_width()), 1)
        height = max(int(self.canvas.winfo_height()), 1)
        if width <= 1 or height <= 1:
            return (600, 380)
        return (width, height)

    def reset_view(self):
        self.zoom = 1.0
        self.pan_x = 0.0
        self.pan_y = 0.0
        self.redraw()

    def _on_press(self, event):
        self._drag_start = (event.x, event.y, self.pan_x, self.pan_y)

    def _on_drag(self, event):
        if not self._drag_start:
            return
        x0, y0, px, py = self._drag_start
        self.pan_x = px + (event.x - x0)
        self.pan_y = py + (event.y - y0)
        self.redraw()

    def _on_release(self, event):
        if self._drag_start:
            x0, y0, px, py = self._drag_start
            moved = abs(event.x - x0) + abs(event.y - y0)
        else:
            moved = 0
        self._drag_start = None
        if moved > 4:
            return
        width, height = self._size()
        item = nearest_item(
            self.panel_model.visible_items(), event.x, event.y, width, height,
            zoom=self.zoom, pan_x=self.pan_x, pan_y=self.pan_y)
        if item:
            self.show_detail(item)
        else:
            self.show_detail(None)

    def _on_wheel(self, event):
        factor = 1.15 if getattr(event, "delta", 0) > 0 else 1 / 1.15
        self._zoom(factor)

    def _zoom(self, factor):
        if factor > 1:
            self.zoom = min(24.0, self.zoom * factor)
        else:
            self.zoom = max(1.0, self.zoom * factor)
        if self.zoom <= 1.0:
            self.pan_x = 0.0
            self.pan_y = 0.0
        self.redraw()

    def _draw_outline(self, points):
        width, height = self._size()
        pixels = [project(lat, lon, width, height, self.zoom, self.pan_x,
                          self.pan_y) for lat, lon in points]
        if len(pixels) > 2:
            self.canvas.create_polygon(
                [coord for point in pixels for coord in point],
                outline=COAST, fill="#081a26", width=1)

    def redraw(self):
        if self._closed or tk is None:
            return
        width, height = self._size()
        try:
            self.canvas.delete("all")
            self.canvas.create_rectangle(
                0, 0, width, height, fill=BG, outline="")
            # Graticule every 30 degrees.
            for lon in range(-180, 181, 30):
                x1, y1 = project(90, lon, width, height, self.zoom,
                                 self.pan_x, self.pan_y)
                x2, y2 = project(-90, lon, width, height, self.zoom,
                                 self.pan_x, self.pan_y)
                if 0 <= x1 <= width:
                    self.canvas.create_line(x1, y1, x2, y2, fill=GRID)
            for lat in range(-60, 61, 30):
                x1, y1 = project(lat, -180, width, height, self.zoom,
                                 self.pan_x, self.pan_y)
                x2, y2 = project(lat, 180, width, height, self.zoom,
                                 self.pan_x, self.pan_y)
                if 0 <= y1 <= height:
                    self.canvas.create_line(x1, y1, x2, y2, fill=GRID)
            for outline in COASTLINES:
                self._draw_outline(outline)
            for item in self.panel_model.visible_items():
                lat, lon = item.get("lat"), item.get("lon")
                if lat is None or lon is None:
                    continue
                x, y = project(lat, lon, width, height, self.zoom,
                               self.pan_x, self.pan_y)
                if x < -20 or x > width + 20 or y < -20 or y > height + 20:
                    continue
                color = LAYER_COLORS.get(item.get("layer"), TEXT)
                radius = 6 if item.get("layer") == "weather" else (
                    4 if item.get("layer") != "webcams" else 3)
                self.canvas.create_oval(
                    x - radius, y - radius, x + radius, y + radius,
                    fill=color, outline=BG, width=1)
            if self._selected:
                sx, sy = project(
                    self._selected.get("lat"), self._selected.get("lon"),
                    width, height, self.zoom, self.pan_x, self.pan_y)
                self.canvas.create_oval(
                    sx - 9, sy - 9, sx + 9, sy + 9, outline=CYAN, width=2)
            self.canvas.create_text(
                10, height - 10, anchor="sw",
                text="zoom {0:.1f}x | {1} dot(s) | drag pan, wheel zoom, "
                     "click detail".format(self.zoom,
                                           len(self.panel_model.visible_items())),
                fill=DIM, font=SMALL)
        except Exception:
            pass

    def rerender_all(self):
        if self._selected:
            for item in self.panel_model.visible_items():
                if item.get("id") == self._selected.get("id") and item.get(
                        "layer") == self._selected.get("layer"):
                    self._selected = item
                    break
        self.redraw()

    def show_detail(self, item):
        self._selected = item
        lines = detail_lines(item) if item else [
            "Koi dot nahi mila. Map par dot click karo, UD sir."]
        try:
            self.detail_text.configure(state="normal")
            self.detail_text.delete("1.0", "end")
            self.detail_text.insert("end", "\n".join(lines))
            self.detail_text.configure(state="disabled")
            if item and item.get("url"):
                self.open_link_button.configure(state="normal")
            else:
                self.open_link_button.configure(state="disabled")
        except Exception:
            pass
        self.redraw()

    def _open_link(self):
        url = (self._selected or {}).get("url") or ""
        if url.startswith("https://") or url.startswith("http://"):
            try:
                webbrowser.open(url)
            except Exception:
                pass

    def update_detail(self, item):
        self.show_detail(item)

    def close(self):
        self._closed = True
        try:
            if self._poll_job is not None:
                self.win.after_cancel(self._poll_job)
        except Exception:
            pass
        try:
            self.win.destroy()
        except Exception:
            pass
        if self.on_close:
            try:
                self.on_close()
            except Exception:
                pass


def open_window(parent, data=None, panel_model=None, fetch=True, fetcher=None):
    return GodsEyeWindow(parent, data=data, panel_model=panel_model,
                         fetch=fetch, fetcher=fetcher)
