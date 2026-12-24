#!/bin/bash
# THROWAWAY SPIKE launcher for the native Swift pill. Usage: ./run-swift.sh [status|floating|popup|saver]
set -euo pipefail
cd "$(dirname "$0")/swift"
LEVEL="${1:-status}"
BUILD_DIR="$(mktemp -d)"
OUT="$BUILD_DIR/pillspike-swift"
echo "Build folder (safe to delete afterwards): $BUILD_DIR"
echo "Compiling (needs Xcode command line tools)..."
swiftc -O PillSpike.swift -o "$OUT"
echo "Running with window level '$LEVEL'. Press Control-C here to quit. It also quits after 15 minutes."
exec "$OUT" "$LEVEL"
