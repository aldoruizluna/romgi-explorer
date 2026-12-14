#!/usr/bin/env bash
# Serve a read-only, browsable view of one folder on http://127.0.0.1:8790 (local only).
#   ./run.sh /path/to/folder [--port 8790]
set -euo pipefail
if [ $# -lt 1 ] || [ "${1:-}" = "-h" ] || [ "${1:-}" = "--help" ]; then
  echo "usage: ./run.sh /path/to/folder [--port 8790]" >&2; exit 2
fi
HERE="$(cd "$(dirname "$0")" && pwd)"
exec python3 "$HERE/server.py" "$@"
