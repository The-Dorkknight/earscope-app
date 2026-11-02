#!/bin/sh
# Double-click to run (Linux). Join the scope's HNDEC-xxxx WiFi first.
cd "$(dirname "$0")" || exit 1
if ! command -v python3 >/dev/null 2>&1; then
  echo "Python 3 is not installed. Install it with your package manager (e.g. sudo apt install python3)."
  printf "Press Enter to close..."; read -r _; exit 1
fi
python3 src/earscope/ne3web.py "$@" || { printf "Press Enter to close..."; read -r _; }
