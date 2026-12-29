#!/bin/bash
# Double-click this file to install Perimystic Sales SQ.
cd "$(dirname "$0")" || exit 1
if /bin/bash ./install.sh; then
  echo
  echo "Press Return to start the app now. Or close this window and start it later."
  read -r _ || exit 0
  exec /bin/bash ./Start.command
fi
echo
echo "Press Return to close."
read -r _
exit 1
