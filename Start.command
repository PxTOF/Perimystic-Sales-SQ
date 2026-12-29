#!/bin/bash
# Double-click this file to start Perimystic Sales SQ.
cd "$(dirname "$0")" || exit 1
if /bin/bash ./sales-sq start; then
  echo "You can close this text window. The app stays open in its own window."
  exit 0
fi
echo
echo "Press Return to close."
read -r _
exit 1
