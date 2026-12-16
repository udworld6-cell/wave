#!/usr/bin/env sh
# WAVE launcher for macOS and Linux.
# Run it:  sh wave.sh     (or ./wave.sh after: chmod +x wave.sh)
cd "$(dirname "$0")" || exit 1

for candidate in python3 python; do
  if command -v "$candidate" >/dev/null 2>&1; then
    if "$candidate" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 6) else 1)' >/dev/null 2>&1; then
      exec "$candidate" -m wave "$@"
    fi
  fi
done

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
