"""Mode chooser for the WAVE launchers.

run.bat and run.sh ask the same question before WAVE starts:

    How do you want to run WAVE?  1) CLI  2) GUI

The scripts do the asking, so WAVE can start even when the Python program
folder is broken. This module holds the same choices in Python, so the logic
can be tested and reused.
"""

MODE_PROMPT = "How do you want to run WAVE?  1) CLI  2) GUI"
CHOICE_PROMPT = "Press 1 or 2: "
CLI = "cli"
GUI = "gui"
BAD_CHOICE = "Please press 1 or 2. WAVE did not start."
NO_CHOICE = "No choice received. WAVE did not start."


def choose_mode(answer):
    """Turn "1"/"2" (or "cli"/"gui") into "cli"/"gui". Bad input -> None."""
    text = (answer or "").strip().lower()
    if text in ("1", "cli"):
        return CLI
    if text in ("2", "gui"):
        return GUI
    return None


def ask_mode(read=input, write=print):
    """Ask once. Return "cli", "gui" or None on a bad answer or no input."""
    write(MODE_PROMPT)
    try:
        answer = read(CHOICE_PROMPT)
    except (EOFError, KeyboardInterrupt):
        write("")
        return None
    return choose_mode(answer)
