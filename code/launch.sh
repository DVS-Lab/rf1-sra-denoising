#!/usr/bin/env bash
# An ordinary launch runs dependency checks before detaching, then preflight,
# pilot and production under one lock. Pass "run" to resume the frozen plan.
set -euo pipefail
umask 077
source "$(dirname "$0")/project_config.sh"
cd "$DEN_PROJECT"
command=launch
if [[ "${1:-}" == run ]]; then
    command=run
    shift
fi
# Keep FSL's PATH intact. The foreground and detached commands must agree.
DEN_PYTHON="$("$DEN_PYTHON" code/prepare_runtime.py)"
export DEN_PYTHON
printf 'RF1 Python %s\n' "$DEN_PYTHON"
bash code/run_logged.sh doctor "$@"
stamp="$(date -u +%Y%m%dT%H%M%SZ)-$$"
log="work/$stamp.log"
nohup setsid -w bash code/run_logged.sh "$command" "$@" </dev/null > "$log" 2>&1 &
printf 'Started %s (PID %s)\nPrivate log %s/%s\n' "$command" "$!" "$PWD" "$log"
