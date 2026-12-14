#!/usr/bin/env bash
# Read the pinned package without changing either frozen checkout.
set -eo pipefail
umask 077
base=$(cd "$1" && pwd -P)
rev=$(git -C "$base" rev-parse --verify "$2^{commit}")
shift 2
source "$base/code/project_config.sh"
mkdir -p "$base/work"
pkg=$(mktemp -d "$base/work/closeout-code-XXXXXXXX")
git -C "$base" archive "$rev" code config templates docs reports/p01-group.html reports/p2-nacc reports/randomise |
    tar -x -C "$pkg"
export PYTHONPATH="$pkg/code:$pkg/docs"
export PYTHONUNBUFFERED=1
"$DEN_PYTHON" -B "$pkg/docs/closeout.py" "$base" "$rev" "$@"
