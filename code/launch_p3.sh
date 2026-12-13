#!/usr/bin/env bash
# Queue the P3 follow-up from its own checkout, using the original Python runtime.
set -euo pipefail
umask 077
if (( $# < 1 )); then
    echo "Usage: bash code/launch_p3.sh /path/to/parent/work/PLAN [--jobs auto]" >&2
    exit 2
fi
runner=$(cd "$(dirname "$0")/.." && pwd -P)
parent_plan=$(cd "$1" && pwd -P)
shift
parent_work=$(dirname "$parent_plan")
parent_project=$(dirname "$parent_work")
if [[ "$runner" == "$parent_project" || ! -f "$parent_plan/seal.json" || ! -f "$parent_work/project.lock" ]]; then
    echo "Use a separate P3 checkout and the sealed original plan." >&2
    exit 2
fi
source "$parent_project/code/project_config.sh"
export DEN_OUTPUT_ROOT="$runner/derivatives"
cd "$runner"
mkdir -p work
exec 9>>work/p3-launch.lock
if ! flock -n 9; then
    echo "P3 is already queued or running in $runner. See its latest work/*.log."
    exit 0
fi
stamp=$(date -u +%Y%m%dT%H%M%SZ)
log="work/$stamp-p3-$$.log"
nohup setsid -w bash code/run_logged.sh p3 --base-plan "$parent_plan" "$@" </dev/null >"$log" 2>&1 &
printf 'Submitted P3 (PID %s). It will wait for the parent lock.\nPrivate log %s/%s\n' "$!" "$runner" "$log"
