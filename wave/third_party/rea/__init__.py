"""REA static-analysis logic ported to Python for WAVE App Inspector.

Source: https://github.com/morluto/rea (MIT, Copyright (c) 2026 morluto).
See LICENSE in this folder and the REA section in the root NOTICE file.

Only execution-free, read-only parsing logic is adapted.  REA's UI,
extension, MCP server and heavy external tool orchestration are not copied.
"""

from . import android, evidence, formats, javascript, native, web

__all__ = ["android", "evidence", "formats", "javascript", "native", "web"]
