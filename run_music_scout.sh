#!/bin/bash
# iPlugGQ Automated Weekly Music Scout Runner
set -u
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR" || exit 1

PYTHON_BIN="$SCRIPT_DIR/.venv-1/bin/python"
[ -x "$PYTHON_BIN" ] || PYTHON_BIN="$SCRIPT_DIR/.venv/bin/python"
[ -x "$PYTHON_BIN" ] || PYTHON_BIN="$(command -v python3 || true)"
[ -z "$PYTHON_BIN" ] && { echo "Python 3 not found" >> "$SCRIPT_DIR/scout.log"; exit 1; }

echo "=== Running iPlugGQ Music Scout: $(date) ===" >> "$SCRIPT_DIR/scout.log"
"$PYTHON_BIN" "$SCRIPT_DIR/tools/music_scout.py" >> "$SCRIPT_DIR/scout.log" 2>&1
status=$?
echo "=== Music Scout finished (exit $status): $(date) ===" >> "$SCRIPT_DIR/scout.log"
exit "$status"
EOF