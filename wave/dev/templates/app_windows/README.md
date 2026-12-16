# {{name}}

A small Windows desktop app made with WAVE. It uses tkinter, so it needs no
extra library on Windows.

## Run it

```
python -m wave run "{{folder}}"
```

Or:

```
cd "{{folder}}"
python app.py
```

## Build one .exe

`wave build` asks before it installs anything:

```
python -m wave build "{{folder}}"
```

It runs PyInstaller with `--onefile --windowed`. The exe lands in `dist/`.
PyInstaller is a separate download, so WAVE shows the install command and
waits for `yes` first.

## Files

- `app.py` - the window and the note logic
- `notes.txt` - created after the first Save
