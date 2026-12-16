# {{name}}

A small website made with WAVE. Plain HTML, CSS and JavaScript. No build
tools, no libraries.

## Run it

```
python -m wave preview "{{folder}}"
```

Or open `index.html` in your browser.

## Build it

```
python -m wave build "{{folder}}"
```

This copies the site to `dist/`. Upload the `dist/` folder to any static host
(Netlify, GitHub Pages, a normal web server).

## Files

- `index.html` - the page and its text
- `style.css` - colours, spacing, phone layout
- `script.js` - the small button
