#!/usr/bin/env sh
# Discover new company boards, then scrape. No browser, no installs.
# Usage: ./run.sh            (full run)
#        ./run.sh --skip-discover
set -e
cd "$(dirname "$0")"
PY=$(command -v python3 || command -v python)
[ "$1" = "--skip-discover" ] || "$PY" -m scraper discover
"$PY" -m scraper run
