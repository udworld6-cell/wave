"""Tests for Phase 16: God's Eye View (v1.23.0, banner phase 16).

Fake feed JSON/TLE only. No network, no server, no heavy map package.
"""

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from wave import cli, config, gods_eye, gui_core, gui_gods_eye, store  # noqa: E402
from wave.third_party.gods_eye_view import feeds  # noqa: E402

ISS_TLE = (
    "ISS (ZARYA)\n"
    "1 25544U 98067A   24001.50000000  .00016717  00000+0  10270-3 0  9004\n"
    "2 25544  51.6416 247.4627 0006703 130.5360 325.0288 15.72125391563537\n"
)

QUAKE_PAYLOAD = {
    "type": "FeatureCollection",
    "features": [
        {
            "id": "q1", "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [77.2, 28.6, 10.0]},
            "properties": {"mag": 5.2, "place": "Delhi test",
                           "time": 1700000000000, "type": "earthquake",
                           "url": "https://earthquake.usgs.gov/event/q1"},
        },
        {
            "id": "q2", "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [10.0, 20.0, 5.0]},
            "properties": {"mag": 3.1, "place": "Small test",
                           "time": 1699999999000, "type": "earthquake"},
        },
        {
            "id": "q3", "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [1.0, 2.0, 3.0]},
            "properties": {"mag": 6.0, "place": "Not a quake",
                           "time": 1699999990000, "type": "quarry blast"},
        },
    ],
}

GEOCODE_PAYLOAD = {
    "results": [{
        "name": "London", "latitude": 51.5072, "longitude": -0.1276,
        "country": "United Kingdom", "admin1": "England",
        "country_code": "GB", "timezone": "Europe/London",
    }]
}

WEATHER_PAYLOAD = {
    "timezone": "Europe/London", "utc_offset_seconds": 0,
    "current_units": {"temperature_2m": "°C"},
    "current": {
        "time": "2024-01-01T12:00", "temperature_2m": 12.5,
        "relative_humidity_2m": 70, "apparent_temperature": 11.0,
        "precipitation": 0.0, "weather_code": 3, "cloud_cover": 90,
        "wind_speed_10m": 15.0, "wind_direction_10m": 180,
        "visibility": 10000,
    },
}

FLIGHTS_PAYLOAD = {
    "now": 1700000000,
    "ac": [
        {"hex": "abc123", "flight": "TEST1 ", "lat": 28.6, "lon": 77.2,
         "alt_baro": 30000, "track": 90, "gs": 450, "seen_pos": 5},
        {"hex": "badco2", "flight": "BAD", "lat": 999, "lon": 77.2},
    ],
}

WEBCAM_PAYLOAD = {
    "count": 2,
    "cameras": [
        {"id": "cam1", "name": "Route 1", "nameEn": "Route 1 North",
         "lat": 45.5, "lon": -73.6, "kind": "highway",
         "region": "Montréal", "operator": "MTQ",
         "viewerUrl": "https://example511.example/cam/1"},
        {"id": "private", "name": "Private", "lat": 45.5, "lon": -73.6,
         "viewerUrl": "http://user:pass@private.example/cam"},
    ],
}


def fake_feed(url, timeout=10, fetcher=None):
    if "earthquake.usgs.gov" in url:
        return json.dumps(QUAKE_PAYLOAD)
    if "geocoding-api.open-meteo.com" in url:
        return json.dumps(GEOCODE_PAYLOAD)
    if "api.open-meteo.com" in url:
        return json.dumps(WEATHER_PAYLOAD)
    if "celestrak.org" in url:
        return ISS_TLE
    if "quebec-cameras.json" in url:
        return json.dumps(WEBCAM_PAYLOAD)
    if "api.adsb.lol" in url:
        return json.dumps(FLIGHTS_PAYLOAD)
    raise AssertionError("Unexpected URL: " + url)


class Phase16Tests(unittest.TestCase):
    def setUp(self):
        self.temp = Path(tempfile.mkdtemp(prefix="wave16-"))
        self._data_dir = config.DATA_DIR
        self._cache_dir = config.GODS_EYE_CACHE_DIR
        config.DATA_DIR = self.temp
        config.GODS_EYE_CACHE_DIR = self.temp / "cache" / "gods_eye"
        self.now = 1700000100.0

    def tearDown(self):
        config.DATA_DIR = self._data_dir
        config.GODS_EYE_CACHE_DIR = self._cache_dir

    def cli_run(self, line):
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = cli.handle(line, store.default_data())
        return buffer.getvalue(), code

    def test_version_and_license_credit(self):
        self.assertIn("1.23.0", config.APP_VERSION)
        self.assertIn("Phase 22", config.APP_VERSION)
        self.assertIn("phase 22", "\n".join(cli.BANNER_LINES))
        self.assertIn("phase 22", "\n".join(cli.PLAIN_BANNER_LINES))
        license_path = ROOT / "wave" / "third_party" / "gods_eye_view" / "LICENSE"
        text = license_path.read_text(encoding="utf-8")
        self.assertIn("MIT License", text)
        self.assertIn("Bilawal Sidhu", text)
        self.assertIn("gods-eye-view", (ROOT / "NOTICE").read_text(
            encoding="utf-8"))

    def test_layer_registry_free_and_disabled(self):
        ids = [item["id"] for item in gods_eye.list_layers()]
        self.assertEqual(ids, ["quakes", "weather", "sats", "webcams",
                               "flights", "ships"])
        self.assertEqual(gods_eye.free_layers(),
                         ["quakes", "weather", "sats", "webcams", "flights"])
        self.assertEqual(gods_eye.disabled_layers(), ["ships"])
        ships = gods_eye.ships_result()
        self.assertTrue(ships["disabled"])
        self.assertEqual(ships["items"], [])
        self.assertIn("AISStream", ships["limitation"])
        self.assertIn("keyless", ships["limitation"])

    def test_quake_parse_and_magnitude_filter(self):
        result = gods_eye.fetch_quakes(
            period="day", min_mag=4.5, fetcher=fake_feed, now=self.now)
        self.assertEqual(result["count"], 1)
        item = result["items"][0]
        self.assertEqual(item["name"], "Delhi test")
        self.assertEqual(item["lat"], 28.6)
        self.assertEqual(item["lon"], 77.2)
        self.assertEqual(item["source"], "USGS")
        self.assertEqual(item["time"], "2023-11-14T22:13:20Z")
        self.assertIn("USGS", result["source"])
        # Bad shape raises; the layer wrapper keeps it clean instead of junk.
        with self.assertRaises(ValueError):
            feeds.normalize_quakes({"features": [{"geometry": {}}]})

    def test_weather_parse_and_city_search(self):
        result = gods_eye.fetch_weather(
            "London", fetcher=fake_feed, now=self.now)
        self.assertEqual(result["count"], 1)
        item = result["items"][0]
        self.assertEqual(item["name"], "London, England, United Kingdom")
        self.assertEqual(item["lat"], 51.5072)
        self.assertEqual(item["lon"], -0.1276)
        self.assertEqual(item["temperature_c"], 12.5)
        self.assertEqual(item["conditions"], "OVERCAST")
        self.assertEqual(item["weather_code"], 3)
        self.assertEqual(item["time"], "2024-01-01T12:00:00Z")
        self.assertIn("Open-Meteo", item["source"])

    def test_tle_parse_and_propagation(self):
        rows = feeds.parse_tle(ISS_TLE)
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["name"], "ISS (ZARYA)")
        self.assertEqual(row["norad_id"], "25544")
        self.assertAlmostEqual(row["inclination_deg"], 51.6416, places=3)
        pos = feeds.propagate_tle(row, row["epoch"])
        self.assertTrue(-90 <= pos["lat"] <= 90)
        self.assertTrue(-180 <= pos["lon"] <= 180)
        self.assertGreater(pos["altitude_km"], 300)
        self.assertLess(pos["altitude_km"], 600)
        import datetime
        later = row["epoch"] + datetime.timedelta(minutes=45)
        pos2 = feeds.propagate_tle(row, later)
        self.assertNotAlmostEqual(pos["lat"], pos2["lat"], places=2)
        result = gods_eye.fetch_satellites(
            group="stations", fetcher=fake_feed, now=self.now,
            when=row["epoch"])
        self.assertEqual(result["count"], 1)
        self.assertIn("Kepler", result["limitation"])
        self.assertEqual(result["items"][0]["name"], "ISS (ZARYA)")
        filtered = gods_eye.fetch_satellites(
            name="ISS", group="stations", fetcher=fake_feed, now=self.now)
        self.assertEqual(filtered["count"], 1)
        none = gods_eye.fetch_satellites(
            name="NOPE", group="stations", fetcher=fake_feed, now=self.now)
        self.assertEqual(none["count"], 0)
        self.assertIn("NOPE", none["limitation"])

    def test_cache_write_and_read_no_second_fetch(self):
        calls = []

        def counting(url, timeout=10, fetcher=None):
            calls.append(url)
            return fake_feed(url)

        first = gods_eye.fetch_quakes(
            period="day", fetcher=counting, now=self.now)
        self.assertFalse(first["cached"])
        self.assertEqual(len(calls), 1)
        path = gods_eye._cache_path("quakes-day")
        self.assertTrue(path.is_file())
        saved = json.loads(path.read_text(encoding="utf-8"))
        self.assertIn("fetched_at", saved)
        self.assertIn("updated_at", saved)
        self.assertEqual(saved["source"].split()[0], "USGS")
        second = gods_eye.fetch_quakes(
            period="day", fetcher=counting, now=self.now + 10)
        self.assertTrue(second["cached"])
        self.assertFalse(second["stale"])
        self.assertEqual(len(calls), 1)
        self.assertEqual(second["count"], first["count"])
        self.assertEqual(second["last_updated"], saved["updated_at"])
        # Quake day/week URLs are different cache keys.
        gods_eye.fetch_quakes(period="week", fetcher=counting, now=self.now)
        self.assertEqual(len(calls), 2)

    def test_stale_cache_kept_when_network_fails(self):
        first = gods_eye.fetch_weather(
            "London", fetcher=fake_feed, now=self.now)
        self.assertEqual(first["count"], 1)

        def broken(url, timeout=10, fetcher=None):
            raise gods_eye.GeoError("offline test")

        second = gods_eye.fetch_weather(
            "London", fresh=True, fetcher=broken, now=self.now + 99999)
        self.assertTrue(second["cached"])
        self.assertTrue(second["stale"])
        self.assertEqual(second["count"], 1)
        self.assertEqual(second["items"][0]["temperature_c"], 12.5)
        self.assertEqual(second["last_updated"], first["last_updated"])
        self.assertIn("purana cached data", second["limitation"])
        self.assertIn("offline test", second["limitation"])
        # Cold cache + failure is graceful: empty items + clear limitation.
        cold = gods_eye.fetch_quakes(
            period="hour", fresh=True, fetcher=broken, now=self.now)
        self.assertEqual(cold["count"], 0)
        self.assertIsNotNone(cold["error"])
        self.assertIn("USGS feed nahi mila", cold["limitation"])

    def test_rate_limit_cooldown_197(self):
        first = gods_eye.fetch_quakes(
            period="day", fetcher=fake_feed, now=self.now)
        self.assertEqual(first["count"], 2)

        def limited(url, timeout=10, fetcher=None):
            raise gods_eye.RateLimitError("HTTP 429", retry_after=120)

        second = gods_eye.fetch_quakes(
            period="day", fresh=True, fetcher=limited, now=self.now + 10)
        self.assertTrue(second["stale"])
        self.assertEqual(second["count"], 2)
        self.assertIn("429", second["limitation"])
        # During cooldown no network call happens; cache is served.
        called = []

        def should_not_run(url, timeout=10, fetcher=None):
            called.append(url)
            return fake_feed(url)

        third = gods_eye.fetch_quakes(
            period="day", fresh=True, fetcher=should_not_run,
            now=self.now + 20)
        self.assertEqual(called, [])
        self.assertTrue(third["stale"])
        self.assertIn("cooldown", third["limitation"])

    def test_webcams_only_public_links(self):
        result = gods_eye.fetch_webcams(fetcher=fake_feed, now=self.now)
        self.assertEqual(result["count"], 1)
        item = result["items"][0]
        self.assertEqual(item["name"], "Route 1 North")
        self.assertTrue(item["url"].startswith("https://"))
        self.assertIn("public", result["limitation"].lower())
        self.assertNotIn("private", json.dumps(result["items"]))

    def test_flights_parse_and_limitation(self):
        result = gods_eye.fetch_flights(fetcher=fake_feed, now=self.now)
        self.assertEqual(result["count"], 1)
        item = result["items"][0]
        self.assertEqual(item["name"], "TEST1")
        self.assertEqual(item["hex"], "abc123")
        self.assertAlmostEqual(item["altitude_m"], 30000 * 0.3048, places=1)
        self.assertEqual(item["speed_kts"], 450)
        self.assertIn("adsb.lol", item["source"])
        self.assertIn("OpenSky", result["limitation"])
        point = gods_eye.fetch_flights(
            lat=28.6, lon=77.2, radius=100, fetcher=fake_feed, now=self.now)
        self.assertEqual(point["count"], 1)
        self.assertIn("point", point["source"])

    def test_show_all_one_layer_fails_others_continue(self):
        def partial(url, timeout=10, fetcher=None):
            if "earthquake.usgs.gov" in url:
                raise gods_eye.GeoError("USGS down")
            return fake_feed(url)

        results = gods_eye.show_all(fetcher=partial, now=self.now, limit=5)
        by_id = {item["layer"]: item for item in results}
        self.assertIn("USGS down", by_id["quakes"]["limitation"])
        self.assertEqual(by_id["quakes"]["count"], 0)
        self.assertEqual(by_id["sats"]["count"], 1)
        self.assertEqual(by_id["webcams"]["count"], 1)
        self.assertEqual(by_id["flights"]["count"], 1)
        self.assertTrue(by_id["ships"]["disabled"])
        text = gods_eye.format_show(results)
        self.assertIn("GOD'S EYE VIEW", text)
        self.assertIn("ISS (ZARYA)", text)
        self.assertIn("Limitation:", text)

    def test_cli_routes_and_json_shape(self):
        out, code = self.cli_run("gods-eye layers")
        self.assertEqual(code, 0)
        for word in ("quakes", "weather", "sats", "webcams", "flights",
                     "ships", "FREE", "OFF"):
            self.assertIn(word, out)
        with mock.patch.object(gods_eye, "_fetch_text", side_effect=fake_feed):
            out, code = self.cli_run(
                "gods-eye quakes --min 4.5 --period day --json")
            self.assertEqual(code, 0)
            data = json.loads(out)
            self.assertEqual(data["layer"], "quakes")
            self.assertEqual(data["count"], 1)
            for key in ("layer", "items", "count", "source",
                        "last_updated", "cached", "stale", "limitation"):
                self.assertIn(key, data)
            out, code = self.cli_run("geoview weather London")
            self.assertEqual(code, 0)
            self.assertIn("OVERCast".lower(), out.lower())
            self.assertIn("Open-Meteo", out)
            out, code = self.cli_run("gods-eye sats --name ISS")
            self.assertEqual(code, 0)
            self.assertIn("ISS (ZARYA)", out)
            out, code = self.cli_run("gods-eye ships")
            self.assertEqual(code, 0)
            self.assertIn("disabled", out.lower())
            self.assertIn("AISStream", out)
            out, code = self.cli_run("gods-eye show --limit 3")
            self.assertEqual(code, 0)
            self.assertIn("GOD'S EYE VIEW", out)
            out, code = self.cli_run("gods-eye weather")
            self.assertEqual(code, 2)
            self.assertIn("City do", out)
        out, code = self.cli_run("gods-eye bogus")
        self.assertEqual(code, 2)
        self.assertIn("Fix:", out)

    def test_gui_route_panel_and_projection(self):
        self.assertEqual(gui_core.route("/godseye quakes --min 4.5"),
                         ("command", "gods-eye quakes --min 4.5"))
        self.assertEqual(gui_core.route("/geoview"),
                         ("command", "gods-eye"))
        self.assertEqual(gui_core.route("gods-eye layers"),
                         ("command", "gods-eye layers"))
        panel = gui_core.GodsEyePanel()
        self.assertTrue(panel.enabled["quakes"])
        self.assertFalse(panel.toggle("ships", True))
        self.assertFalse(panel.enabled["ships"])
        results = panel.refresh(
            fetcher=fake_feed, now=self.now, city="London")
        by_id = {item["layer"]: item for item in results}
        self.assertEqual(by_id["quakes"]["count"], 2)
        self.assertEqual(by_id["weather"]["count"], 1)
        self.assertEqual(by_id["sats"]["count"], 1)
        self.assertEqual(by_id["webcams"]["count"], 1)
        self.assertEqual(by_id["flights"]["count"], 1)
        self.assertTrue(by_id["ships"]["disabled"])
        layers = {item.get("layer") for item in panel.visible_items()}
        self.assertNotIn("ships", layers)
        panel.toggle("quakes", False)
        layers = {item.get("layer") for item in panel.visible_items()}
        self.assertNotIn("quakes", layers)
        summary = panel.summary()
        self.assertIn("GOD'S EYE VIEW", summary)
        self.assertIn("Limitation (ships)", summary)
        # Projection and nearest-item math (also used by the tkinter canvas).
        self.assertEqual(gui_gods_eye.project(0, 0, 360, 180), (180.0, 90.0))
        x, y = gui_gods_eye.project(28.6, 77.2, 720, 360)
        lat, lon = gui_gods_eye.unproject(x, y, 720, 360)
        self.assertAlmostEqual(lat, 28.6, places=6)
        self.assertAlmostEqual(lon, 77.2, places=6)
        items = [{"lat": 28.6, "lon": 77.2, "name": "near", "layer": "quakes"},
                 {"lat": -10.0, "lon": -60.0, "name": "far", "layer": "sats"}]
        hit = gui_gods_eye.nearest_item(items, x + 2, y - 2, 720, 360)
        self.assertEqual(hit["name"], "near")
        self.assertIsNone(gui_gods_eye.nearest_item(items, 5, 5, 720, 360))
        lines = gui_gods_eye.detail_lines(
            {"name": "Delhi test", "layer": "quakes", "lat": 28.6,
             "lon": 77.2, "time": "2023-11-14T22:13:20Z",
             "source": "USGS", "magnitude": 5.2, "depth_km": 10})
        joined = "\n".join(lines)
        for word in ("Name:", "Position:", "Time:", "Source:"):
            self.assertIn(word, joined)

    def test_gui_window_build_headless_skip(self):
        try:
            import tkinter as tk
            root = tk.Tk()
        except Exception as exc:
            self.skipTest("tkinter/display not available: {0}".format(exc))
        try:
            root.withdraw()
            window = gui_gods_eye.GodsEyeWindow(
                root, panel_model=gui_core.GodsEyePanel(), fetch=False)
            root.update_idletasks()
            window.redraw()
            window.show_detail({
                "name": "Delhi test", "layer": "quakes", "lat": 28.6,
                "lon": 77.2, "time": "2023-11-14T22:13:20Z",
                "source": "USGS", "magnitude": 5.2, "depth_km": 10})
            detail = window.detail_text.get("1.0", "end")
            self.assertIn("Delhi test", detail)
            self.assertIn("USGS", detail)
            window.close()
        finally:
            try:
                root.destroy()
            except Exception:
                pass


if __name__ == "__main__":
    unittest.main()
