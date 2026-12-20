#!/bin/bash
# Double-click this file in the Finder to start the Lean panel for this project.
# It opens a Terminal window, which has to stay open while the panel is in use.
cd "$(dirname "$0")/.." || exit 1
if command -v python3 >/dev/null 2>&1; then
  exec python3 -B panel/panel.py "$@"
fi
echo "Python 3 was not found on this Mac, and the panel needs it."
echo "It comes with Apple's developer tools, the package that also provides Git."
read -r -p "Press Return to close. " _
