#!/usr/bin/env bash
set -euo pipefail
umask 077
source "$(dirname "$0")/project_config.sh"
cd "$DEN_PROJECT"
exec "$DEN_PYTHON" code/workflow.py "$@"
