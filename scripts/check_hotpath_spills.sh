#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

echo "Checking hot-path register spills on aortix.App.dispatch_slow ..."

OUT="$(blood profile aortix_cli.main --static --fn dispatch_slow 2>&1)"
if ! echo "$OUT" | grep -q 'STATIC FUNCTIONS'; then
  echo "SKIP: static disassembler output unavailable on this host"
  exit 0
fi

LINE="$(echo "$OUT" | grep -E 'aortix\.App\.dispatch_slow' | grep 'spills=' | head -n 1 || true)"
if [ -z "$LINE" ]; then
  echo "FAIL: could not find aortix.App.dispatch_slow in blood profile --static output" >&2
  echo "$OUT" >&2
  exit 1
fi

SPILLS="$(echo "$LINE" | sed -nE 's/.*spills=([0-9]+).*/\1/p')"
if [ -z "$SPILLS" ]; then
  echo "FAIL: could not parse spills count from: $LINE" >&2
  exit 1
fi

echo "  $LINE"
if [ "$SPILLS" -ne 0 ]; then
  echo "FAIL: aortix.App.dispatch_slow has spills=$SPILLS (expected 0; hoist cold branches into @inline(never) helpers)" >&2
  exit 1
fi

echo "PASS: aortix.App.dispatch_slow has 0 register spills"
