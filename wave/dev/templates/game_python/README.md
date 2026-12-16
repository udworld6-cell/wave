# {{name}}

A small Python game made with WAVE. It uses tkinter, which comes with Python
on Windows and macOS.

## Run it

```
python -m wave run "{{folder}}"
```

Or:

```
cd "{{folder}}"
python main.py
```

Linux: if tkinter is missing, run `sudo apt install python3-tk`.

## Controls

- Arrow keys or WASD to move.
- `Restart` starts a new round and resets the score.
- Catch the coin. 20 seconds per round.

## Build it

A Python script does not need a build. If you want one file for Windows, use
`wave build` on the Windows app template, or run PyInstaller yourself:

```
python -m pip install pyinstaller
pyinstaller --onefile --windowed main.py
```
