#!/usr/bin/env bash
# Deterministic Homeroom newsletter tests. No network, no Canvas writes.
set -euo pipefail
cd "$(dirname "$0")/.."
python3 tests/homeroom-newsletter-premium-test.py
