#!/bin/bash
# Double-click this file in the Finder to start the Lean panel.
# It opens a Terminal window, which has to stay open while the panel is in use.
#
# The panel may lie inside the project (folder "panel") or anywhere else, for
# example in Dropbox.  Kept elsewhere, it looks for the project in this order:
#   1. the folder named in the file project-folder.txt beside this file (one line);
#   2. the folder _Lean/TestProject in your home folder.
here="$(cd "$(dirname "$0")" && pwd)"
project=""
if [ -n "$1" ] && [ -d "$1" ]; then
  project="$1"; shift
elif [ -e "$here/../lean-toolchain" ] || [ -e "$here/../.git" ]; then
  project="$(cd "$here/.." && pwd)"
elif [ -f "$here/project-folder.txt" ]; then
  project="$(head -n 1 "$here/project-folder.txt" | sed -e 's/[[:space:]]*$//')"
  project="${project/#\~/$HOME}"
elif [ -d "$HOME/_Lean/TestProject" ]; then
  project="$HOME/_Lean/TestProject"
fi
if [ -z "$project" ] || [ ! -d "$project" ]; then
  echo "The panel does not know which project to show."
  echo "Put the project's folder, as one line, into a file named project-folder.txt"
  echo "beside this launcher. For example:  ~/_Lean/TestProject"
  read -r -p "Press Return to close. " _
  exit 1
fi
if ! command -v python3 >/dev/null 2>&1; then
  echo "Python 3 was not found on this Mac, and the panel needs it."
  echo "It comes with Apple's developer tools, the package that also provides Git."
  read -r -p "Press Return to close. " _
  exit 1
fi
cd "$project" || exit 1
exec python3 -B "$here/panel.py" "$project" "$@"
