#!/bin/bash
# THROWAWAY SPIKE launcher for the Electron pill. Usage: ./run-electron.sh [status|floating|popup|saver]
set -euo pipefail
cd "$(dirname "$0")/electron"
LEVEL="${1:-status}"
WANT="44.5.1"
have() { node_modules/.bin/electron --version 2>/dev/null || true; }
if [ "$(have)" != "v$WANT" ]; then
  echo "Installing Electron $WANT (same version as apps/chief-desktop) into this spike folder only. This is a download from the npm registry."
  npm install --no-audit --no-fund --no-save --no-package-lock "electron@$WANT"
fi
if [ "$(have)" != "v$WANT" ]; then
  echo "Expected Electron v$WANT but found '$(have)'. Stopping so the results are not attributed to the wrong build." >&2
  exit 1
fi
echo "Running with window level '$LEVEL'. Press Control-C here to quit. It also quits after 15 minutes."
exec node_modules/.bin/electron . "--level=$LEVEL"
