#!/bin/sh
# Privacy gate for a public push: scans everything reachable from the commit (default HEAD).
# Usage: scripts/privacy-check.sh [commit]
exec python3 "$(dirname "$0")/privacy_check.py" scan --commit "${1:-HEAD}"
