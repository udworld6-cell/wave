# {{name}}

A small browser game made with WAVE. One file, plain canvas JavaScript. No
libraries, no internet needed.

## Play it

```
python -m wave run "{{folder}}"
```

Or open `index.html` in your browser.

## Controls

- Arrow keys or WASD to move.
- Buttons work on a phone.
- Catch the coin. One coin is 1 point. 20 seconds per round.
- `Restart` starts a new round and resets the score.

## Build it

```
python -m wave build "{{folder}}"
```

This copies the game to `dist/`. Upload `dist/` to any static host.

## How it works

`index.html` holds the canvas, the style and one small script. The loop is
`requestAnimationFrame`, the player is a square, and the coin is a circle.
