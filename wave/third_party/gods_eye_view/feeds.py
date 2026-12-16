"""Static parsers and a small orbit propagator for free public feeds."""

import datetime
import json
import math
import urllib.parse

MU_KM3_S2 = 398600.4418
EARTH_RADIUS_KM = 6378.137
J2 = 0.00108262998905
DEG = math.pi / 180.0


def _finite(value):
    if value is None or isinstance(value, bool) or value == "":
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _clean(value, limit=180):
    return " ".join(str(value or "").split())[:limit]


def _http_url(value):
    try:
        parts = urllib.parse.urlsplit(str(value or "").strip())
        if parts.scheme not in ("http", "https") or not parts.hostname:
            return ""
        if parts.username or parts.password:
            return ""
        return parts.geturl()
    except ValueError:
        return ""


def _epoch_ms_to_iso(value):
    if value is None:
        return ""
    try:
        if value > 10_000_000_000:
            value = value / 1000.0
        return datetime.datetime.fromtimestamp(
            value, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (OSError, ValueError, OverflowError):
        return ""


# ------------------------------------------------------------- earthquakes
def normalize_quakes(payload, min_mag=0.0):
    """Validate USGS GeoJSON and return normalized earthquake items.

    Raises ValueError for a malformed response so the caller can keep the
    last good cache and show a limitation instead of replacing it with junk.
    """
    if not isinstance(payload, dict) or not isinstance(
            payload.get("features"), list):
        raise ValueError("Malformed USGS response (features missing)")
    rows = []
    seen = set()
    for index, feature in enumerate(payload["features"]):
        if not isinstance(feature, dict):
            raise ValueError("Malformed USGS feature")
        geometry = feature.get("geometry") or {}
        props = feature.get("properties")
        coords = geometry.get("coordinates") if isinstance(
            geometry, dict) else None
        if not isinstance(coords, list) or len(coords) < 2 or not isinstance(
                props, dict):
            raise ValueError("Malformed USGS coordinates/properties")
        if geometry.get("type") not in (None, "Point"):
            raise ValueError("Malformed USGS geometry type")
        lon, lat = _finite(coords[0]), _finite(coords[1])
        depth = _finite(coords[2]) if len(coords) > 2 else None
        if lon is None or lat is None or abs(lon) > 180 or abs(lat) > 90:
            raise ValueError("Malformed USGS coordinate range")
        if coords[2] is not None and depth is None:
            raise ValueError("Malformed USGS depth")
        kind = props.get("type")
        if kind is not None and not isinstance(kind, str):
            raise ValueError("Malformed USGS event type")
        if kind is not None and kind != "earthquake":
            continue
        mag = _finite(props.get("mag"))
        if mag is None or mag > 10:
            raise ValueError("Malformed USGS magnitude")
        if mag < float(min_mag):
            continue
        event_id = str(feature.get("id") or "").strip()
        if not event_id:
            event_id = "event-{0}:{1}:{2}:{3}:{4}".format(
                props.get("time"), lon, lat, depth, mag)
        if event_id in seen:
            event_id = "{0}:{1}".format(event_id, index + 1)
        seen.add(event_id)
        raw_time = _finite(props.get("time"))
        rows.append({
            "id": event_id, "name": _clean(
                props.get("place") or "Unknown place", 180),
            "lat": lat, "lon": lon, "magnitude": mag,
            "depth_km": depth, "time_ms": raw_time,
            "time": _epoch_ms_to_iso(raw_time),
            "url": _http_url(props.get("url")),
            "source": "USGS",
            "layer": "quakes",
        })
    rows.sort(key=lambda item: item.get("time_ms") or 0, reverse=True)
    return rows


# ---------------------------------------------------------------- weather
WMO_LABELS = {
    0: "CLEAR", 1: "PARTLY CLOUDY", 2: "PARTLY CLOUDY", 3: "OVERCAST",
    45: "FOG", 48: "FOG", 51: "DRIZZLE", 53: "DRIZZLE", 55: "DRIZZLE",
    56: "DRIZZLE", 57: "DRIZZLE", 61: "RAIN", 63: "RAIN", 65: "RAIN",
    66: "RAIN", 67: "RAIN", 71: "SNOW", 73: "SNOW", 75: "SNOW",
    77: "SNOW", 80: "RAIN SHOWERS", 81: "RAIN SHOWERS",
    82: "RAIN SHOWERS", 85: "SNOW SHOWERS", 86: "SNOW SHOWERS",
    95: "THUNDERSTORM", 96: "THUNDERSTORM", 99: "THUNDERSTORM",
}


def weather_label(code):
    value = _finite(code)
    if value is None:
        return "CONDITIONS UNKNOWN"
    value = int(value)
    if value in WMO_LABELS:
        return WMO_LABELS[value]
    if 51 <= value <= 57:
        return "DRIZZLE"
    if 61 <= value <= 67:
        return "RAIN"
    if 71 <= value <= 77:
        return "SNOW"
    if 95 <= value <= 99:
        return "THUNDERSTORM"
    return "MIXED CONDITIONS"


def normalize_weather(payload):
    """Normalize Open-Meteo current conditions; None when malformed."""
    if not isinstance(payload, dict):
        return None
    current = payload.get("current")
    if not isinstance(current, dict):
        return None
    temp = _finite(current.get("temperature_2m"))
    if temp is None:
        return None
    offset = _finite(payload.get("utc_offset_seconds"))
    raw_time = current.get("time")
    observed = ""
    if isinstance(raw_time, str) and raw_time.strip():
        text = raw_time.strip()
        if not text.endswith(("Z", "z")) and "+" not in text[10:]:
            try:
                parsed = datetime.datetime.strptime(
                    text, "%Y-%m-%dT%H:%M").replace(
                        tzinfo=datetime.timezone.utc)
                if offset is not None:
                    parsed -= datetime.timedelta(seconds=offset)
                observed = parsed.strftime("%Y-%m-%dT%H:%M:%SZ")
            except ValueError:
                observed = text
        else:
            observed = text
    code = _finite(current.get("weather_code"))
    return {
        "temperature_c": temp,
        "apparent_c": _finite(current.get("apparent_temperature")),
        "humidity_pct": _finite(current.get("relative_humidity_2m")),
        "precipitation_mm": _finite(current.get("precipitation")),
        "cloud_cover_pct": _finite(current.get("cloud_cover")),
        "wind_kph": _finite(current.get("wind_speed_10m")),
        "wind_direction_deg": _finite(current.get("wind_direction_10m")),
        "visibility_m": _finite(current.get("visibility")),
        "weather_code": int(code) if code is not None else None,
        "conditions": weather_label(code),
        "time": observed,
        "timezone": _clean(payload.get("timezone"), 80),
        "utc_offset_seconds": offset,
        "units": payload.get("current_units")
        if isinstance(payload.get("current_units"), dict) else {},
        "source": "Open-Meteo (CC BY 4.0)",
    }


def normalize_geocode(payload):
    """First Open-Meteo geocoding result as {name, lat, lon, country}."""
    if not isinstance(payload, dict) or not isinstance(
            payload.get("results"), list) or not payload["results"]:
        return None
    first = payload["results"][0]
    if not isinstance(first, dict):
        return None
    lat, lon = _finite(first.get("latitude")), _finite(first.get("longitude"))
    name = _clean(first.get("name"), 120)
    if lat is None or lon is None or not name:
        return None
    if abs(lat) > 90 or abs(lon) > 180:
        return None
    parts = [name]
    for key in ("admin1", "country"):
        value = _clean(first.get(key), 80)
        if value and value not in parts:
            parts.append(value)
    return {
        "name": name, "label": ", ".join(parts), "lat": lat, "lon": lon,
        "country": _clean(first.get("country"), 80),
        "country_code": _clean(first.get("country_code"), 8),
        "timezone": _clean(first.get("timezone"), 80),
        "source": "Open-Meteo geocoding",
    }


# ------------------------------------------------------------- satellites
def _tle_epoch(line1):
    year_text = line1[18:20]
    day_text = line1[20:32]
    year = int(year_text)
    year += 2000 if year < 57 else 1900
    day = float(day_text)
    start = datetime.datetime(year, 1, 1, tzinfo=datetime.timezone.utc)
    return start + datetime.timedelta(days=day - 1.0)


def parse_tle(text, limit=200):
    """Parse CelesTrak 3-line TLE text into orbital element records."""
    lines = [line.rstrip() for line in str(text or "").splitlines()
             if line.strip()]
    items = []
    index = 0
    while index < len(lines):
        line = lines[index]
        name = ""
        if not line.startswith("1 "):
            name = line.strip()
            index += 1
            if index >= len(lines):
                break
            line = lines[index]
        if not line.startswith("1 ") or index + 1 >= len(lines):
            index += 1
            continue
        line1 = line
        line2 = lines[index + 1]
        index += 2
        if not line2.startswith("2 "):
            continue
        try:
            if len(line1) < 63 or len(line2) < 63:
                continue
            satnum = line1[2:7].strip()
            epoch = _tle_epoch(line1)
            inclination = float(line2[8:16])
            raan = float(line2[17:25])
            eccentricity = float("0." + line2[26:33].strip())
            arg_perigee = float(line2[34:42])
            mean_anomaly = float(line2[43:51])
            mean_motion = float(line2[52:63])
            if mean_motion <= 0 or eccentricity >= 0.95:
                continue
            items.append({
                "id": satnum or name or "sat-{0}".format(len(items) + 1),
                "name": name or satnum or "Unknown satellite",
                "norad_id": satnum,
                "epoch": epoch,
                "inclination_deg": inclination,
                "raan_deg": raan,
                "eccentricity": eccentricity,
                "arg_perigee_deg": arg_perigee,
                "mean_anomaly_deg": mean_anomaly,
                "mean_motion_rev_day": mean_motion,
                "source": "CelesTrak TLE",
            })
            if len(items) >= limit:
                break
        except (ValueError, IndexError):
            continue
    return items


def propagate_tle(elements, when=None):
    """Small Kepler + J2 mean-element propagator. Not full SGP4."""
    epoch = elements["epoch"]
    if when is None:
        when = datetime.datetime.now(datetime.timezone.utc)
    if isinstance(when, str):
        text = when.strip().replace("Z", "+00:00")
        when = datetime.datetime.fromisoformat(text)
    if when.tzinfo is None:
        when = when.replace(tzinfo=datetime.timezone.utc)
    dt = (when - epoch).total_seconds()
    n = elements["mean_motion_rev_day"] * 2.0 * math.pi / 86400.0
    a = (MU_KM3_S2 / (n * n)) ** (1.0 / 3.0)
    e = elements["eccentricity"]
    inc = elements["inclination_deg"] * DEG
    raan = elements["raan_deg"] * DEG
    argp = elements["arg_perigee_deg"] * DEG
    mean_anomaly = elements["mean_anomaly_deg"] * DEG + n * dt
    p = a * (1.0 - e * e)
    if p > 0 and a > EARTH_RADIUS_KM:
        factor = -1.5 * J2 * (EARTH_RADIUS_KM / p) ** 2 * n * math.cos(inc)
        raan += factor * dt
        argp += 0.75 * J2 * (EARTH_RADIUS_KM / p) ** 2 * n * (
            5.0 * math.cos(inc) ** 2 - 1.0) * dt
    # Solve Kepler's equation E - e sin E = M.
    eccentric_anomaly = mean_anomaly
    for _ in range(12):
        delta = (eccentric_anomaly - e * math.sin(eccentric_anomaly)
                 - mean_anomaly) / (1.0 - e * math.cos(eccentric_anomaly))
        eccentric_anomaly -= delta
        if abs(delta) < 1e-12:
            break
    true_anomaly = 2.0 * math.atan2(
        math.sqrt(1.0 + e) * math.sin(eccentric_anomaly / 2.0),
        math.sqrt(1.0 - e) * math.cos(eccentric_anomaly / 2.0))
    radius = a * (1.0 - e * math.cos(eccentric_anomaly))
    u = argp + true_anomaly
    x = radius * (math.cos(raan) * math.cos(u)
                  - math.sin(raan) * math.sin(u) * math.cos(inc))
    y = radius * (math.sin(raan) * math.cos(u)
                  + math.cos(raan) * math.sin(u) * math.cos(inc))
    z = radius * math.sin(u) * math.sin(inc)
    # Greenwich sidereal angle from the Julian date.
    if when.tzinfo is None:
        when = when.replace(tzinfo=datetime.timezone.utc)
    unix = when.timestamp()
    jd = unix / 86400.0 + 2440587.5
    gmst = (280.46061837 + 360.98564736629 * (jd - 2451545.0)) % 360.0
    lon = math.degrees(math.atan2(y, x)) - gmst
    lon = (lon + 180.0) % 360.0 - 180.0
    r_xy = math.hypot(x, y)
    lat = math.atan2(z, r_xy)
    e2 = 0.00669437999014
    altitude = 0.0
    for _ in range(4):
        n_radius = EARTH_RADIUS_KM / math.sqrt(
            1.0 - e2 * math.sin(lat) ** 2)
        altitude = r_xy / max(math.cos(lat), 1e-9) - n_radius
        lat = math.atan2(
            z, r_xy * (1.0 - e2 * n_radius / (n_radius + altitude)))
    return {
        "lat": math.degrees(lat), "lon": lon,
        "altitude_km": altitude,
        "radius_km": radius,
    }


# -------------------------------------------------------------- aircraft
def normalize_aircraft(payload):
    """adsb.lol v2 records (military or point) as simple flight items."""
    if not isinstance(payload, dict) or not isinstance(payload.get("ac"), list):
        raise ValueError("Malformed adsb.lol response (ac missing)")
    now = _finite(payload.get("now"))
    if now is not None and now > 10_000_000_000:
        now = now / 1000.0
    items = []
    seen = set()
    for row in payload["ac"]:
        if not isinstance(row, dict):
            continue
        hex_id = _clean(row.get("hex"), 16).lower()
        lat, lon = _finite(row.get("lat")), _finite(row.get("lon"))
        if not hex_id or lat is None or lon is None:
            continue
        if abs(lat) > 90 or abs(lon) > 180 or hex_id in seen:
            continue
        seen.add(hex_id)
        alt_baro = row.get("alt_baro")
        on_ground = alt_baro == "ground"
        alt_feet = _finite(row.get("alt_geom"))
        if alt_feet is None and not on_ground:
            alt_feet = _finite(alt_baro)
        callsign = _clean(row.get("flight") or row.get("r"), 20) or hex_id
        seen_pos = _finite(row.get("seen_pos"))
        if seen_pos is None:
            seen_pos = _finite(row.get("seen"))
        items.append({
            "id": hex_id, "name": callsign, "hex": hex_id,
            "lat": lat, "lon": lon,
            "altitude_m": None if alt_feet is None else alt_feet * 0.3048,
            "on_ground": on_ground,
            "speed_kts": _finite(row.get("gs")),
            "track_deg": _finite(row.get("track")) or _finite(
                row.get("true_heading")),
            "observed": (_epoch_ms_to_iso(now - seen_pos)
                         if now is not None and seen_pos is not None else ""),
            "type_code": _clean(row.get("t"), 12),
            "squawk": _clean(row.get("squawk"), 8),
            "source": "adsb.lol (ODbL)",
            "layer": "flights",
        })
    return items


# ---------------------------------------------------------------- webcams
def normalize_webcams(payload, limit=250):
    """Public camera list (Québec schema). Only public links are kept."""
    if not isinstance(payload, dict) or not isinstance(
            payload.get("cameras"), list):
        raise ValueError("Malformed camera list (cameras missing)")
    items = []
    seen = set()
    for row in payload["cameras"]:
        if not isinstance(row, dict):
            continue
        camera_id = _clean(row.get("id"), 64)
        lat, lon = _finite(row.get("lat")), _finite(row.get("lon"))
        if not camera_id or lat is None or lon is None:
            continue
        if abs(lat) > 90 or abs(lon) > 180 or camera_id in seen:
            continue
        viewer = _http_url(row.get("viewerUrl"))
        # Only public operator links; no private camera or embedded stream.
        if not viewer.startswith("https://"):
            continue
        seen.add(camera_id)
        name = _clean(row.get("nameEn") or row.get("name") or camera_id, 160)
        items.append({
            "id": camera_id, "name": name, "lat": lat, "lon": lon,
            "url": viewer, "kind": _clean(row.get("kind"), 32),
            "region": _clean(row.get("region"), 80),
            "operator": _clean(row.get("operator"), 140),
            "source": "Québec 511 / MTQ public camera list (CC BY 4.0)",
            "layer": "webcams",
        })
        if len(items) >= limit:
            break
    return items
