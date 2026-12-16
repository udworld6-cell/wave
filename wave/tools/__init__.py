"""Tools that WAVE can run.

Phase 1 ships an empty registry. Later phases add browser, API and dev-mode
tools here. The CLI does not change when a tool is added.
"""

from .registry import Tool, all_tools, get, is_empty, register

__all__ = ["Tool", "all_tools", "get", "is_empty", "register"]
