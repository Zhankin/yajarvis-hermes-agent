#!/bin/sh
set -eu
cd -P "$(dirname "$0")"
# Prefer a stable launcher. An isolated Python process discovers the separate
# Hermes runtime; no shell evaluation of .env or CLI output.
root="$HOME/.hermes${HERMES_DATA_DIR_SUFFIX:-}"
active="${HERMES_HOME:-$root}"
for py in python3 python "$active/hermes-agent/venv/bin/python" \
  "$active/hermes-agent/.venv/bin/python" \
  "$active"/installs/*/environments/*/venv/bin/python \
  "$root/hermes-agent/venv/bin/python" \
  "$root/hermes-agent/.venv/bin/python" \
  "$root"/installs/*/environments/*/venv/bin/python; do
    if command -v "$py" >/dev/null 2>&1 && \
       "$py" -IB -c 'import sys;sys.exit(sys.version_info<(3,9))' 2>/dev/null; then
        exec "$py" -IB launch.py "$@"
    fi
done
printf '%s\n' 'Python 3.9+ required. Use the Python installed with Hermes: python -IB launch.py'
exit 1
