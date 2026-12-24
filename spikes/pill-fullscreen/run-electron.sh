#!/bin/bash
# THROWAWAY SPIKE launcher for the Electron pill. Usage: ./run-electron.sh [status|floating|popup|saver]
set -euo pipefail
cd "$(dirname "$0")/electron"
LEVEL="${1:-status}"
if [ ! -x node_modules/.bin/electron ]; then
  echo "Installing Electron 44.5.1 (same version as apps/chief-desktop) into this spike folder only..."
  npm install --no-audit --no-fund --no-save --no-package-lock electron@44.5.1
fi
echo "Running with window level '$LEVEL'. Press Control-C here to quit. It also quits after 15 minutes."
exec node_modules/.bin/electron . "--level=$LEVEL"
