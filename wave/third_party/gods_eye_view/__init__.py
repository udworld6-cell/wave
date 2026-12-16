"""Feed parsers adapted from God's Eye View (MIT, Copyright (c) 2026 Bilawal Sidhu).

Source: https://github.com/bilawalsidhu/gods-eye-view
See LICENSE in this folder and the God's Eye View section in root NOTICE.

Adapted logic:
- src/layers/earthquakes/records.js (USGS GeoJSON validation/normalization)
- src/data/regionalModel.js (Open-Meteo current-weather normalization and
  WMO weather-code labels)
- src/data/adsbLolFallback.js (adsb.lol aircraft records)
- server/providers/cctv/quebec.js (public camera catalog validation)
- src/layers/satellites/orbits.js + src/sources/tle.js (TLE fields)

WAVE adds a small Kepler/J2 propagator with no satellite.js dependency.
Only free, keyless public feeds are used. Files are read-only, no server.
"""

from . import feeds

__all__ = ["feeds"]
