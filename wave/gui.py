"""GUI entry point for WAVE.

The GUI itself comes in the next phase. To add it, create `wave/gui_app.py`
with one function:

    def launch(argv):

This module finds that module and uses it. Until then, `wave gui` prints one
clean line and starts the normal CLI.
"""

import importlib
import importlib.util

from . import console

GUI_MODULE = "wave.gui_app"
NEXT_UPDATE_MESSAGE = (
    "The WAVE holographic GUI comes in the next update. "
    "Starting CLI mode..."
)


def say(text=""):
    console.say(text)


def has_gui():
    """True when the GUI module for a later phase is installed."""
    try:
        return importlib.util.find_spec(GUI_MODULE) is not None
    except (ImportError, ValueError):
        return False


def run_gui(argv=None):
    """Start the GUI module. A broken GUI falls back to the CLI."""
    argv = list(argv or [])
    if not has_gui():
        say(NEXT_UPDATE_MESSAGE)
        return 1
    try:
        module = importlib.import_module(GUI_MODULE)
        launch = getattr(module, "launch", None)
        if launch is None:
            raise ImportError("launch() is missing")
        return launch(argv) or 0
    except Exception as exc:  # A broken GUI must not kill WAVE.
        say("The WAVE GUI could not start: {0}".format(exc))
        say("Starting CLI mode...")
        from . import cli
        return cli.main(argv)


def start(argv=None):
    """`wave gui`: open the GUI, or say it comes next and start the CLI."""
    argv = list(argv or [])
    if has_gui():
        return run_gui(argv)
    say(NEXT_UPDATE_MESSAGE)
    from . import cli  # Lazy import: cli.main() routes "gui" here.
    return cli.main(argv)
