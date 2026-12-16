"""{{name}} - a small Windows app made with WAVE.

tkinter comes with Python on Windows. It is a simple notes app: type a note,
press Save, and it goes to notes.txt next to this file.

Run it:
    python app.py

Build one .exe:
    python -m pip install pyinstaller
    pyinstaller --noconfirm --onefile --windowed app.py
"""

from pathlib import Path
import tkinter as tk
from tkinter import messagebox

NOTES = Path(__file__).resolve().parent / "notes.txt"


class App:
    def __init__(self, root):
        self.root = root
        self.root.title("{{name}}")
        self.root.geometry("520x400")
        self.root.minsize(420, 320)

        header = tk.Label(root, text="{{name}}", font=("Segoe UI", 14, "bold"),
                          anchor="w", padx=14, pady=10)
        header.pack(fill="x")

        body = tk.Frame(root, padx=14, pady=4)
        body.pack(fill="both", expand=True)

        tk.Label(body, text="Note likho:", anchor="w").pack(fill="x")
        self.text = tk.Text(body, height=12, wrap="word", font=("Segoe UI", 11))
        self.text.pack(fill="both", expand=True, pady=6)

        buttons = tk.Frame(root, padx=14, pady=10)
        buttons.pack(fill="x")
        tk.Button(buttons, text="Save", command=self.save).pack(side="right")
        tk.Button(buttons, text="Clear", command=self.clear).pack(side="right", padx=8)

        self.status = tk.Label(root, text="", anchor="w", padx=14, pady=4)
        self.status.pack(fill="x")

        self.load()

    def load(self):
        if NOTES.is_file():
            try:
                self.text.insert("1.0", NOTES.read_text(encoding="utf-8"))
                self.status.config(text="Pichhla note khul gaya.")
            except OSError as exc:
                self.status.config(text="Note nahi khula: {0}".format(exc))

    def save(self):
        try:
            NOTES.write_text(self.text.get("1.0", "end-1c"), encoding="utf-8")
        except OSError as exc:
            messagebox.showerror("Save fail", str(exc))
            return
        self.status.config(text="Save ho gaya: {0}".format(NOTES.name))

    def clear(self):
        self.text.delete("1.0", "end")
        self.status.config(text="Text saaf ho gaya. Save dabao.")


def main():
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
