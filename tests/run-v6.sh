#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
mode=${1:-self}
if (( $# )); then shift; fi
case "$mode" in
  self)
    exec node --test "$@" tests/pitch-regression.cjs tests/pitch-v4.cjs tests/pitch-v41.cjs tests/pitch-v5.cjs tests/v6-features.cjs
    ;;
  browser)
    exec python3 tests/browser-v6.py "$@"
    ;;
  device)
    exec python3 tests/v6-device-test.py "$@"
    ;;
  operations)
    exec python3 tests/v6-operations.py "$@"
    ;;
  *)
    printf '%s\n' 'Usage: bash tests/run-v6.sh [self|browser|device|operations] [options]' >&2
    exit 2
    ;;
esac
