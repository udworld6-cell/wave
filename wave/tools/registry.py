"""Registry of WAVE tools.

A tool is a small object: a name, a one-line description, and a function that
takes the text typed after the name and returns a string.

Phase 1 registers no tools. The CLI reads this registry on every command, so
a later phase only has to call register() to add one.
"""

_TOOLS = {}


class Tool:
    """One command that the agent can run."""

    def __init__(self, name, description, handler, phase=2):
        if not name or not name.islower() or " " in name:
            raise ValueError("A tool name must be one lowercase word.")
        if not callable(handler):
            raise TypeError("A tool handler must be callable.")
        self.name = name
        self.description = description
        self.handler = handler
        self.phase = phase

    def run(self, argument=""):
        result = self.handler(argument)
        return "" if result is None else str(result)

    def __repr__(self):
        return "<Tool {0}>".format(self.name)


def register(tool):
    """Add a tool. Raises ValueError if the name is already used."""
    if not isinstance(tool, Tool):
        raise TypeError("register() needs a Tool.")
    if tool.name in _TOOLS:
        raise ValueError("Tool name already in use: {0}".format(tool.name))
    _TOOLS[tool.name] = tool
    return tool


def get(name):
    """Return the tool with this name, or None."""
    return _TOOLS.get(name)


def all_tools():
    """Every registered tool, sorted by name."""
    return [_TOOLS[key] for key in sorted(_TOOLS)]


def is_empty():
    return not _TOOLS


def clear():
    """Remove every tool. Meant for tests."""
    _TOOLS.clear()
