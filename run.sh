#!/usr/bin/env sh
# WAVE launcher with a mode chooser.
# Double-click it, or run:  sh run.sh
cd "$(dirname "$0")" || exit 1

PY=""
for candidate in python3 python; do
  if command -v "$candidate" >/dev/null 2>&1; then
    if "$candidate" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 6) else 1)' >/dev/null 2>&1; then
      PY="$candidate"
      break
    fi
  fi
done

if [ -z "$PY" ]; then
  echo ""
  echo "WAVE needs Python 3.6 or newer, and Python 3 is not on this PC."
  echo ""
  echo "How to install Python 3:"
  echo "  macOS:  brew install python3"
  echo "          or open https://www.python.org/downloads/macos/"
  echo "  Linux:  sudo apt install python3     (Debian, Ubuntu)"
  echo "          sudo dnf install python3     (Fedora)"
  echo ""
  echo "WAVE did not install anything by itself."
  echo ""
  exit 1
fi

if ! "$PY" -c 'from wave import cli' >/dev/null 2>&1; then
  echo ""
  echo "WAVE could not start: the wave program folder is missing or broken."
  echo "Keep run.sh in the WAVE folder, next to the wave folder."
  echo ""
  exit 1
fi

echo ""
echo "How do you want to run WAVE?  1) CLI  2) GUI"
printf 'Press 1 or 2: '
if ! IFS= read -r choice; then
  echo ""
  echo "No choice received. WAVE did not start."
  exit 1
fi
choice=$(printf '%s' "$choice" | tr -d ' \r\t')

case "$choice" in
  1) exec "$PY" -m wave "$@" ;;
  2) exec "$PY" -m wave gui "$@" ;;
  *)
    echo "Please press 1 or 2. WAVE did not start."
    exit 1
    ;;
esac
