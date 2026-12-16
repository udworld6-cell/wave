"""God's Eye View engine for WAVE (Phase 16, v1.17.0).

A local, offline-friendly map layer engine. Only free, keyless public feeds:
- Earthquakes: USGS GeoJSON (hour / day / week, magnitude filter)
- Weather: Open-Meteo current weather + city geocoding
- Satellites: CelesTrak TLE + small Kepler/J2 propagation (no satellite.js)
- Public webcams: open public camera list (Québec 511 / MTQ locations)
- Flights: adsb.lol free public snapshot (OpenSky key disabled)
- Ships: disabled; AISStream needs a key and paid AIS is off

Every successful response is cached under data/cache/gods_eye/ with a
"last updated" stamp. A failed refresh keeps the old cache and adds a clear
limitation. Layer failures never stop the other layers. No server runs.
"""

import datetime
import hashlib
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from . import config
from .third_party.gods_eye_view import feeds

USER_AGENT = "WAVE-GodsEyeView/1.0 (public map layers; keyless feeds only)"
MAX_RESPONSE_BYTES = 5 * 1024 * 1024
QUAKE_FEEDS = {
    "hour": "https://earthquake.usgs.gov/earthquakes/feed/v1.0/"
            "summary/all_hour.geojson",
    "day": "https://earthquake.usgs.gov/earthquakes/feed/v1.0/"
           "summary/all_day.geojson",
    "week": "https://earthquake.usgs.gov/earthquakes/feed/v1.0/"
            "summary/all_week.geojson",
}
GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
WEATHER_URL = "https://api.open-meteo.com/v1/forecast"
WEATHER_CURRENT = (
    "temperature_2m,relative_humidity_2m,apparent_temperature,"
    "precipitation,weather_code,cloud_cover,wind_speed_10m,"
    "wind_direction_10m,visibility"
)
CELESTRAK_URL = "https://celestrak.org/NORAD/elements/gp.php"
WEBCAM_URL = ("https://raw.githubusercontent.com/bilawalsidhu/gods-eye-view/"
              "main/public/quebec-cameras.json")
FLIGHTS_MIL_URL = "https://api.adsb.lol/v2/mil"
FLIGHTS_POINT_URL = "https://api.adsb.lol/v2/point/{lat}/{lon}/{radius}"

LAYERS = (
    {
        "id": "quakes", "name": "Earthquakes", "free": True,
        "source": "USGS GeoJSON feed", "ttl": 300,
        "detail": "Past hour/day/week, magnitude filter",
    },
    {
        "id": "weather", "name": "Weather", "free": True,
        "source": "Open-Meteo (CC BY 4.0)", "ttl": 600,
        "detail": "Current weather + city search",
    },
    {
        "id": "sats", "name": "Satellites", "free": True,
        "source": "CelesTrak TLE", "ttl": 21600,
        "detail": "TLE + small Kepler/J2 propagation",
    },
    {
        "id": "webcams", "name": "Public webcams", "free": True,
        "source": "Québec 511 / MTQ public list (CC BY 4.0)", "ttl": 86400,
        "detail": "Public camera locations and links only",
    },
    {
        "id": "flights", "name": "Flights", "free": True,
        "source": "adsb.lol public snapshot (ODbL)", "ttl": 120,
        "detail": "Keyless adsb.lol; OpenSky key disabled",
    },
    {
        "id": "ships", "name": "Ships (AIS)", "free": False,
        "source": "No keyless public source", "ttl": 0,
        "detail": "Disabled: AISStream needs a key; paid AIS off",
    },
)
LAYER_MAP = {item["id"]: item for item in LAYERS}


class GeoError(Exception):
    """Clean God's Eye View problem with one fix line."""

    def __init__(self, message, fix=None):
        super().__init__(message)
        self.fix = fix


class RateLimitError(Exception):
    def __init__(self, message, retry_after=None):
        super().__init__(message)
        self.retry_after = retry_after


def _now_iso(stamp=None):
    stamp = time.time() if stamp is None else stamp
    return datetime.datetime.fromtimestamp(
        stamp, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _slug(text):
    value = re.sub(r"[^0-9A-Za-z._-]+", "-", str(text or "")).strip("-")
    return value[:80] or "cache"


def cache_dir():
    return Path(getattr(config, "GODS_EYE_CACHE_DIR",
                        Path(config.DATA_DIR) / "cache" / "gods_eye"))


def _cache_path(key):
    digest = hashlib.sha1(str(key).encode("utf-8")).hexdigest()[:10]
    return cache_dir() / "{0}-{1}.json".format(_slug(key), digest)


def _cooldown_path(key):
    return _cache_path(key).with_suffix(".cooldown.json")


def cache_read(key):
    path = _cache_path(key)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and "data" in data:
            data["_path"] = str(path)
            return data
    except Exception:
        return None
    return None


def cache_write(key, data, source, **extra):
    path = _cache_path(key)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        stamp = time.time()
        payload = {
            "key": key, "source": source, "fetched_at": stamp,
            "updated_at": _now_iso(stamp), "data": data,
        }
        payload.update(extra)
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                        encoding="utf-8")
        return payload
    except Exception:
        return None


def _cooldown_until(key):
    try:
        data = json.loads(_cooldown_path(key).read_text(encoding="utf-8"))
        return float(data.get("until") or 0)
    except Exception:
        return 0.0


def _set_cooldown(key, seconds):
    try:
        path = _cooldown_path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(
            {"until": time.time() + max(1, seconds)}), encoding="utf-8")
    except Exception:
        pass


def list_layers():
    return [dict(item) for item in LAYERS]


def free_layers():
    return [item["id"] for item in LAYERS if item.get("free")]


def disabled_layers():
    return [item["id"] for item in LAYERS if not item.get("free")]


# ----------------------------------------------------------------- network
def _fetch_text(url, timeout=12, fetcher=None):
    if fetcher is not None:
        try:
            result = fetcher(url, timeout=timeout)
        except TypeError:
            result = fetcher(url)
        if isinstance(result, bytes):
            return result.decode("utf-8", "replace")
        if isinstance(result, str):
            return result
        return json.dumps(result)
    request = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT, "Accept": "*/*"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as reply:
            raw = reply.read(MAX_RESPONSE_BYTES + 1)
            if len(raw) > MAX_RESPONSE_BYTES:
                raise GeoError("Feed response 5 MiB se bada hai.")
            return raw.decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        retry_after = None
        try:
            value = exc.headers.get("Retry-After")
            if value:
                retry_after = float(value)
        except Exception:
            retry_after = None
        if exc.code == 429:
            raise RateLimitError(
                "HTTP 429 rate limit: {0}".format(url), retry_after)
        raise GeoError("HTTP {0}: {1}".format(exc.code, url))
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        raise GeoError("Network fail: {0}".format(exc))


def _fetch_json(url, timeout=12, fetcher=None):
    text = _fetch_text(url, timeout=timeout, fetcher=fetcher)
    if isinstance(text, (dict, list)):
        return text
    try:
        return json.loads(text)
    except (ValueError, TypeError) as exc:
        raise GeoError("Feed JSON theek nahi hai: {0}".format(exc))


def cached_fetch(key, ttl, loader, source, fresh=False, fetcher=None,
                 now=None):
    """Read fresh cache, else fetch once; keep stale data on failure."""
    now = time.time() if now is None else now
    cached = cache_read(key)
    if cached and not fresh and now - float(cached.get("fetched_at") or 0) < ttl:
        return {"data": cached["data"], "meta": cached, "cached": True,
                "stale": False, "error": None}
    cooldown = _cooldown_until(key)
    if cooldown > now:
        message = "Rate limit cooldown active ({0}s left)".format(
            int(cooldown - now))
        if cached:
            return {"data": cached["data"], "meta": cached, "cached": True,
                    "stale": True, "error": message}
        return {"data": None, "meta": {}, "cached": False, "stale": False,
                "error": message}
    try:
        data = loader()
        written = cache_write(
            key, data, source, fetcher="custom" if fetcher else "urllib",
            fetched_at=now, updated_at=_now_iso(now))
        meta = written or {"source": source, "fetched_at": now,
                           "updated_at": _now_iso(now)}
        return {"data": data, "meta": meta, "cached": False, "stale": False,
                "error": None}
    except RateLimitError as exc:
        retry = exc.retry_after if exc.retry_after else 30
        _set_cooldown(key, min(max(retry, 1), 3600))
        if cached:
            return {"data": cached["data"], "meta": cached, "cached": True,
                    "stale": True, "error": str(exc)}
        return {"data": None, "meta": {}, "cached": False, "stale": False,
                "error": str(exc)}
    except Exception as exc:
        if cached:
            return {"data": cached["data"], "meta": cached, "cached": True,
                    "stale": True, "error": str(exc)}
        return {"data": None, "meta": {}, "cached": False, "stale": False,
                "error": str(exc)}


def _base_result(layer_id, **extra):
    info = LAYER_MAP.get(layer_id, {})
    result = {
        "layer": layer_id, "title": info.get("name") or layer_id,
        "items": [], "count": 0, "source": info.get("source") or "",
        "last_updated": "", "cached": False, "stale": False,
        "error": None, "limitation": None,
        "disabled": not info.get("free", True),
    }
    result.update(extra)
    result["count"] = len(result.get("items") or [])
    return result


def _stale_text(meta, error):
    updated = meta.get("updated_at") or "?"
    return ("Fresh fetch fail hua ({0}); purana cached data dikh raha hai "
            "(last updated {1}).").format(str(error)[:160], updated)


# ------------------------------------------------------------- layer calls
def fetch_quakes(period="day", min_mag=0.0, fresh=False, fetcher=None,
                 limit=100, now=None):
    period = (period or "day").strip().lower()
    if period not in QUAKE_FEEDS:
        raise GeoError("Period hour, day ya week hona chahiye.",
                       fix="gods-eye quakes --period day")
    try:
        minimum = float(min_mag)
    except (TypeError, ValueError):
        raise GeoError("--min ke baad number do, jaise --min 4.5",
                       fix="gods-eye quakes --min 4.5")
    if minimum < -1 or minimum > 10:
        raise GeoError("Magnitude filter -1 se 10 ke beech do.")
    key = "quakes-{0}".format(period)
    url = QUAKE_FEEDS[period]
    fetched = cached_fetch(
        key, LAYER_MAP["quakes"]["ttl"],
        lambda: feeds.normalize_quakes(
            _fetch_json(url, fetcher=fetcher), min_mag=0.0),
        "USGS GeoJSON ({0})".format(url), fresh=fresh, fetcher=fetcher,
        now=now)
    items = [item for item in (fetched["data"] or [])
             if item.get("magnitude") is not None
             and item["magnitude"] >= minimum]
    items = items[:max(1, int(limit))]
    meta = fetched["meta"]
    limitation = None
    if fetched["error"]:
        if fetched["stale"]:
            limitation = _stale_text(meta, fetched["error"])
        else:
            limitation = "USGS feed nahi mila: {0}".format(
                str(fetched["error"])[:180])
    result = _base_result(
        "quakes", items=items,
        source="USGS earthquake feed (past {0})".format(period),
        last_updated=meta.get("updated_at") or "",
        cached=fetched["cached"], stale=fetched["stale"],
        error=fetched["error"], limitation=limitation,
        meta={"period": period, "min_mag": minimum})
    return result


def _geocode(city, fresh, fetcher, now=None):
    key = "geocode-{0}".format(_slug(city.lower()))
    query = urllib.parse.urlencode({
        "name": city, "count": 1, "language": "en", "format": "json"})
    url = "{0}?{1}".format(GEOCODE_URL, query)
    fetched = cached_fetch(
        key, 7 * 86400,
        lambda: feeds.normalize_geocode(_fetch_json(url, fetcher=fetcher)),
        "Open-Meteo geocoding", fresh=fresh, fetcher=fetcher, now=now)
    if fetched["data"] is None:
        raise GeoError(
            "City nahi mili: {0}. {1}".format(
                city, fetched["error"] or "Naam check karo."),
            fix="gods-eye weather London")
    if fetched["error"] and fetched["stale"]:
        return fetched["data"], _stale_text(fetched["meta"], fetched["error"])
    return fetched["data"], None


def fetch_weather(city_or_coord, fresh=False, fetcher=None, now=None):
    text = " ".join(str(city_or_coord or "").split()).strip().strip("\"'")
    if not text:
        raise GeoError("City ya lat,lon do, UD sir.",
                       fix="gods-eye weather London")
    coordinate = re.match(
        r"^\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*$", text)
    limitation = None
    if coordinate:
        lat, lon = float(coordinate.group(1)), float(coordinate.group(2))
        if abs(lat) > 90 or abs(lon) > 180:
            raise GeoError("Coordinates galat hain (lat -90..90, lon -180..180).")
        place = {"name": "{0:.2f}, {1:.2f}".format(lat, lon),
                 "label": "{0:.2f}, {1:.2f}".format(lat, lon),
                 "lat": lat, "lon": lon, "country": ""}
    else:
        if len(text) > 120:
            raise GeoError("City ka naam bahut lamba hai.")
        place, limitation = _geocode(text, fresh, fetcher, now=now)
    key = "weather-{0:.3f}-{1:.3f}".format(place["lat"], place["lon"])
    query = urllib.parse.urlencode({
        "latitude": "{0:.4f}".format(place["lat"]),
        "longitude": "{0:.4f}".format(place["lon"]),
        "current": WEATHER_CURRENT, "timezone": "auto",
    })
    url = "{0}?{1}".format(WEATHER_URL, query)

    def load():
        normalized = feeds.normalize_weather(_fetch_json(url, fetcher=fetcher))
        if normalized is None:
            raise GeoError("Open-Meteo response malformed hai.")
        return normalized

    fetched = cached_fetch(
        key, LAYER_MAP["weather"]["ttl"], load,
        "Open-Meteo current weather (CC BY 4.0)", fresh=fresh,
        fetcher=fetcher, now=now)
    meta = fetched["meta"]
    if fetched["error"]:
        text_limit = (_stale_text(meta, fetched["error"])
                      if fetched["stale"] else
                      "Weather feed nahi mila: {0}".format(
                          str(fetched["error"])[:180]))
        limitation = "; ".join(item for item in (limitation, text_limit) if item)
    items = []
    if fetched["data"]:
        item = dict(fetched["data"])
        item.update({
            "id": "weather-{0}-{1}".format(place["name"], place.get("country", "")),
            "name": place.get("label") or place["name"],
            "lat": place["lat"], "lon": place["lon"], "layer": "weather",
        })
        items.append(item)
    return _base_result(
        "weather", items=items,
        source="Open-Meteo current weather (CC BY 4.0)",
        last_updated=meta.get("updated_at") or "",
        cached=fetched["cached"], stale=fetched["stale"],
        error=fetched["error"], limitation=limitation,
        meta={"place": place})


def fetch_satellites(name=None, group="stations", fresh=False, fetcher=None,
                     when=None, limit=100, now=None):
    group = (group or "stations").strip().lower()
    if not re.match(r"^[a-z0-9-]+$", group):
        raise GeoError("Satellite group galat hai.",
                       fix="gods-eye sats --group stations")
    query = urllib.parse.urlencode({"GROUP": group, "FORMAT": "tle"})
    url = "{0}?{1}".format(CELESTRAK_URL, query)
    key = "sats-{0}".format(group)

    def load():
        text = _fetch_text(url, fetcher=fetcher)
        rows = feeds.parse_tle(text)
        if not rows:
            raise GeoError("CelesTrak TLE parse nahi hua.")
        return rows

    fetched = cached_fetch(
        key, LAYER_MAP["sats"]["ttl"], load,
        "CelesTrak TLE group {0}".format(group), fresh=fresh,
        fetcher=fetcher, now=now)
    meta = fetched["meta"]
    limitation = ("Positions simple Kepler/J2 propagation se hain, full SGP4 "
                  "nahi; kuch km ka error ho sakta hai.")
    if fetched["error"]:
        if fetched["stale"]:
            limitation += " " + _stale_text(meta, fetched["error"])
        else:
            return _base_result(
                "sats", source="CelesTrak TLE group {0}".format(group),
                last_updated=meta.get("updated_at") or "",
                cached=fetched["cached"], stale=fetched["stale"],
                error=fetched["error"],
                limitation=("CelesTrak feed nahi mila: {0}").format(
                    str(fetched["error"])[:180]))
    needle = str(name or "").strip().lower()
    selected = [row for row in (fetched["data"] or [])
                if not needle or needle in str(row.get("name", "")).lower()]
    if needle and not selected:
        limitation += " Naam filter '{0}' se koi satellite nahi mila.".format(
            name)
    when_dt = when
    if when_dt is None:
        when_dt = datetime.datetime.fromtimestamp(
            time.time() if now is None else now, datetime.timezone.utc)
    items = []
    skipped = 0
    for row in selected[:max(1, int(limit))]:
        try:
            pos = feeds.propagate_tle(row, when_dt)
        except Exception:
            skipped += 1
            continue
        items.append({
            "id": row.get("id"), "name": row.get("name"),
            "norad_id": row.get("norad_id"),
            "lat": pos["lat"], "lon": pos["lon"],
            "altitude_km": pos["altitude_km"],
            "epoch": row["epoch"].strftime("%Y-%m-%dT%H:%M:%SZ"),
            "time": when_dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "group": group,
            "source": "CelesTrak TLE / WAVE Kepler-J2",
            "layer": "sats",
        })
    if skipped:
        limitation += " {0} TLE propagate nahi hue.".format(skipped)
    return _base_result(
        "sats", items=items,
        source="CelesTrak TLE group {0}".format(group),
        last_updated=meta.get("updated_at") or "",
        cached=fetched["cached"], stale=fetched["stale"],
        error=fetched["error"], limitation=limitation,
        meta={"group": group, "name_filter": name or ""})


def fetch_webcams(fresh=False, fetcher=None, limit=150, now=None):
    key = "webcams-quebec"

    def load():
        rows = feeds.normalize_webcams(
            _fetch_json(WEBCAM_URL, fetcher=fetcher), limit=300)
        if not rows:
            raise GeoError("Camera list me public cameras nahi mile.")
        return rows

    fetched = cached_fetch(
        key, LAYER_MAP["webcams"]["ttl"], load,
        "Québec 511 / MTQ public camera list (CC BY 4.0)", fresh=fresh,
        fetcher=fetcher, now=now)
    meta = fetched["meta"]
    limitation = ("Sirf public camera locations aur public links; koi private "
                  "camera ya private stream nahi.")
    if fetched["error"]:
        if fetched["stale"]:
            limitation += " " + _stale_text(meta, fetched["error"])
        else:
            return _base_result(
                "webcams", last_updated=meta.get("updated_at") or "",
                cached=fetched["cached"], stale=fetched["stale"],
                error=fetched["error"],
                limitation=("Camera list nahi mili: {0}").format(
                    str(fetched["error"])[:180]))
    items = list(fetched["data"] or [])[:max(1, int(limit))]
    return _base_result(
        "webcams", items=items,
        source="Québec 511 / MTQ public camera list (CC BY 4.0)",
        last_updated=meta.get("updated_at") or "",
        cached=fetched["cached"], stale=fetched["stale"],
        error=fetched["error"], limitation=limitation)


def fetch_flights(lat=None, lon=None, radius=250, fresh=False, fetcher=None,
                  limit=100, now=None):
    if (lat is None) != (lon is None):
        raise GeoError("Lat aur lon dono do, ya dono chhodo.",
                       fix="gods-eye flights --lat 28.6 --lon 77.2 --radius 100")
    if lat is not None:
        try:
            lat_f, lon_f = float(lat), float(lon)
            radius_i = max(1, min(1000, int(radius)))
        except (TypeError, ValueError):
            raise GeoError("--lat, --lon aur --radius numbers hone chahiye.")
        if abs(lat_f) > 90 or abs(lon_f) > 180:
            raise GeoError("Coordinates galat hain.")
        url = FLIGHTS_POINT_URL.format(
            lat="%.3f" % lat_f, lon="%.3f" % lon_f, radius=radius_i)
        key = "flights-point-{0:.2f}-{1:.2f}-{2}".format(
            lat_f, lon_f, radius_i)
        label = "adsb.lol point {0:.2f},{1:.2f} ({2} nm)".format(
            lat_f, lon_f, radius_i)
    else:
        url = FLIGHTS_MIL_URL
        key = "flights-mil"
        label = "adsb.lol /v2/mil public snapshot"

    def load():
        rows = feeds.normalize_aircraft(_fetch_json(url, fetcher=fetcher))
        if not rows:
            raise GeoError("adsb.lol response me positioned aircraft nahi hue.")
        return rows

    fetched = cached_fetch(
        key, LAYER_MAP["flights"]["ttl"], load,
        "adsb.lol public snapshot (ODbL)", fresh=fresh, fetcher=fetcher,
        now=now)
    meta = fetched["meta"]
    limitation = ("Free source sirf adsb.lol public snapshot hai (ODbL). "
                  "OpenSky API key aur paid flight feeds band hain. Default "
                  "layer military/selected aircraft dikhata hai; area ke liye "
                  "--lat --lon --radius do.")
    if fetched["error"]:
        if fetched["stale"]:
            limitation += " " + _stale_text(meta, fetched["error"])
        else:
            return _base_result(
                "flights", source="adsb.lol public snapshot (ODbL)",
                last_updated=meta.get("updated_at") or "",
                cached=fetched["cached"], stale=fetched["stale"],
                error=fetched["error"],
                limitation=("Flights feed nahi mila: {0}").format(
                    str(fetched["error"])[:180]))
    items = list(fetched["data"] or [])[:max(1, int(limit))]
    return _base_result(
        "flights", items=items, source=label,
        last_updated=meta.get("updated_at") or "",
        cached=fetched["cached"], stale=fetched["stale"],
        error=fetched["error"], limitation=limitation)


def ships_result():
    return _base_result(
        "ships", items=[], disabled=True,
        source="No keyless public source",
        limitation=("Ships/AIS layer disabled hai: AISStream ke liye key "
                    "chahiye (naye keys closed) aur paid AIS providers band "
                    "hain. Koi keyless public AIS source nahi mila."))


def collect_layer(layer_id, fresh=False, fetcher=None, now=None, **options):
    layer_id = (layer_id or "").strip().lower()
    if layer_id == "quakes":
        return fetch_quakes(
            period=options.get("period") or "day",
            min_mag=options.get("min_mag", 0.0), fresh=fresh,
            fetcher=fetcher, limit=options.get("limit") or 100, now=now)
    if layer_id == "weather":
        return fetch_weather(
            options.get("city") or "", fresh=fresh, fetcher=fetcher, now=now)
    if layer_id == "sats":
        return fetch_satellites(
            name=options.get("name"), group=options.get("group") or "stations",
            fresh=fresh, fetcher=fetcher, when=options.get("when"),
            limit=options.get("limit") or 100, now=now)
    if layer_id == "webcams":
        return fetch_webcams(
            fresh=fresh, fetcher=fetcher,
            limit=options.get("limit") or 150, now=now)
    if layer_id == "flights":
        return fetch_flights(
            lat=options.get("lat"), lon=options.get("lon"),
            radius=options.get("radius") or 250, fresh=fresh,
            fetcher=fetcher, limit=options.get("limit") or 100, now=now)
    if layer_id == "ships":
        return ships_result()
    raise GeoError(
        "Aisa layer nahi hai: {0}".format(layer_id),
        fix="gods-eye layers")


def show_all(fresh=False, fetcher=None, now=None, limit=20):
    """Collect every layer; a failed layer becomes a limitation, not a stop."""
    results = []
    calls = (
        ("quakes", {"period": "day", "min_mag": 0, "limit": limit}),
        ("sats", {"name": None, "group": "stations", "limit": limit}),
        ("webcams", {"limit": limit}),
        ("flights", {"limit": limit}),
        ("ships", {}),
    )
    for layer_id, options in calls:
        try:
            results.append(collect_layer(
                layer_id, fresh=fresh, fetcher=fetcher, now=now, **options))
        except Exception as exc:
            results.append(_base_result(
                layer_id, error=str(exc),
                limitation="Layer fail hua: {0}".format(str(exc)[:180])))
    weather = _base_result(
        "weather", source="Open-Meteo (CC BY 4.0)",
        limitation="City do: gods-eye weather <city>")
    results.insert(1, weather)
    return results


# ------------------------------------------------------------- formatting
def _fmt_num(value, digits=2):
    if value is None:
        return "-"
    try:
        return ("{0:." + str(digits) + "f}").format(float(value))
    except (TypeError, ValueError):
        return "-"


def format_layers():
    lines = ["", "God's Eye View layers, UD sir (free/keyless only):"]
    for item in LAYERS:
        status = "FREE" if item["free"] else "OFF"
        lines.append("  {0:<9} [{1}] {2} - {3}".format(
            item["id"], status, item["detail"], item["source"]))
    lines.append("")
    lines.append("Commands:")
    lines.append("  gods-eye quakes --min 4.5 [--period hour|day|week]")
    lines.append("  gods-eye weather <city>")
    lines.append("  gods-eye sats --name ISS")
    lines.append("  gods-eye webcams | gods-eye flights [--lat L --lon L --radius N]")
    lines.append("  gods-eye show [--fresh] [--json]")
    lines.append("  gods-eye ships          (limitation dikhata hai)")
    lines.append("")
    lines.append("Cache: {0} (offline purana data last updated ke saath)".format(
        cache_dir()))
    lines.append("Safety: sirf public open data; koi personal tracking nahi,")
    lines.append("koi private camera/private ship nahi. Paid keys band.")
    lines.append("")
    return "\n".join(lines)


def _detail_line(item):
    layer = item.get("layer") or ""
    if layer == "quakes":
        return "{0:<34} mag {1:<4} {2:>8},{3:>9} depth {4}".format(
            str(item.get("name"))[:34], _fmt_num(item.get("magnitude"), 1),
            _fmt_num(item.get("lat"), 2), _fmt_num(item.get("lon"), 2),
            _fmt_num(item.get("depth_km"), 1))
    if layer == "weather":
        return "{0:<30} {1}C {2} wind {3}kph {4}".format(
            str(item.get("name"))[:30], _fmt_num(item.get("temperature_c"), 1),
            item.get("conditions") or "-",
            _fmt_num(item.get("wind_kph"), 1), item.get("time") or "")
    if layer == "sats":
        return "{0:<24} {1:>8},{2:>9} alt {3} km".format(
            str(item.get("name"))[:24], _fmt_num(item.get("lat"), 2),
            _fmt_num(item.get("lon"), 2), _fmt_num(item.get("altitude_km"), 1))
    if layer == "webcams":
        return "{0:<38} {1:>8},{2:>9} {3}".format(
            str(item.get("name"))[:38], _fmt_num(item.get("lat"), 2),
            _fmt_num(item.get("lon"), 2), item.get("url") or "")
    if layer == "flights":
        return "{0:<12} {1:>8},{2:>9} alt {3:>7} m".format(
            str(item.get("name"))[:12], _fmt_num(item.get("lat"), 2),
            _fmt_num(item.get("lon"), 2), _fmt_num(item.get("altitude_m"), 0))
    return "{0:<24} {1:>8},{2:>9}".format(
        str(item.get("name"))[:24], _fmt_num(item.get("lat"), 2),
        _fmt_num(item.get("lon"), 2))


def format_result(result, max_items=20):
    lines = []
    title = result.get("title") or result.get("layer") or "layer"
    lines.append("")
    lines.append("== {0} ({1} item(s)) ==".format(title, result.get("count", 0)))
    lines.append("Source: {0}".format(result.get("source") or "-"))
    if result.get("last_updated"):
        state = " [cache]" if result.get("cached") else ""
        if result.get("stale"):
            state += " [STALE]"
        lines.append("Last updated: {0}{1}".format(
            result["last_updated"], state))
    items = result.get("items") or []
    if items:
        for item in items[:max_items]:
            lines.append("  " + _detail_line(item))
            if item.get("layer") == "sats" or item.get("layer") == "quakes":
                when = item.get("time") or item.get("observed") or ""
                if when:
                    lines.append("    time: {0} | source: {1}".format(
                        when, item.get("source") or "-"))
        if len(items) > max_items:
            lines.append("  ... {0} more item(s)".format(len(items) - max_items))
    if result.get("limitation"):
        lines.append("Limitation: {0}".format(result["limitation"]))
    if result.get("error") and not result.get("limitation"):
        lines.append("Error: {0}".format(result["error"]))
    lines.append("")
    return "\n".join(lines)


def format_show(results):
    lines = ["", "GOD'S EYE VIEW (text table, local cache, no server)"]
    for result in results:
        lines.append(format_result(result, max_items=12).rstrip())
    lines.append("")
    return "\n".join(lines)


def to_json(payload):
    return json.dumps(payload, ensure_ascii=False, indent=2)
