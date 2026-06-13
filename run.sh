#!/usr/bin/env bash
# Launch Toasty from the project venv.
set -euo pipefail
cd "$(dirname "$0")"
exec .venv/bin/python -m toasty "$@"
