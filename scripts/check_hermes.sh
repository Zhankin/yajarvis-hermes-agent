#!/bin/sh
# Optional offline integration check. Both arguments are absolute directories.
set -eu
umask 077
PATH=/usr/bin:/bin
export PATH
if [ "$#" -ne 2 ] || [ "${1#/}" = "$1" ] || [ "${2#/}" = "$2" ] ||
   [ ! -f "$1/gateway/platforms/api_server.py" ] || [ ! -f "$1/run_agent.py" ] ||
   [ ! -f "$2/pyvenv.cfg" ] || [ ! -x "$2/bin/python" ]; then
    echo 'Usage: sh scripts/check_hermes.sh /absolute/hermes-agent /absolute/hermes-venv' >&2
    exit 2
fi
scripts=$(CDPATH= cd -P "$(dirname "$0")" && pwd -P)
scratch=$(mktemp -d /tmp/yajarvis-hermes.XXXXXXXX)
trap 'rm -rf -- "${scratch:?}"' EXIT
trap 'exit 1' HUP INT TERM
cd "$scratch"
home=$(pwd -P)
# No inherited secrets, startup hooks, user site, .pth files or bytecode writes.
env -i PATH="$PATH" HOME="$home" HERMES_HOME="$home/.hermes" TMPDIR="$home" \
    HERMES_DISABLE_LAZY_INSTALLS=1 YAJARVIS_FIXTURE=1 \
    "$2/bin/python" -I -S -B "$scripts/check_hermes.py" "$1" "$2"
