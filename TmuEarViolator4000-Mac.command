#!/bin/sh
# Double-click to run (macOS). Join the scope's HNDEC-xxxx WiFi first.
cd "$(dirname "$0")" || exit 1
if ! command -v python3 >/dev/null 2>&1; then
  echo "Python 3 is not installed. Run: xcode-select --install   (or install Python from python.org)"
  printf "Press Enter to close..."; read -r _; exit 1
fi
python3 src/earscope/ne3web.py "$@" || { printf "Press Enter to close..."; read -r _; }
