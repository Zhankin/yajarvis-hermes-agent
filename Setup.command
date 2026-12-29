#!/bin/sh
cd -P "$(dirname "$0")" || exit 1
/bin/sh ./setup.sh "$@"
rc=$?
printf '\nPress Return to close / Нажмите Enter для выхода '
read -r ignored
exit "$rc"
