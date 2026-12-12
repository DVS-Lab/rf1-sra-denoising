#!/usr/bin/env bash
# Internal worker. spatial.py gives each measurement a fresh working directory,
# validates the two numeric lines and records executable provenance.
set -euo pipefail
[[ $# == 4 && "$1" == --input && "$3" == --mask && -f "$2" && -f "$4" ]] || exit 2
export OMP_NUM_THREADS="${AFNI_OMP_NUM_THREADS:-1}"
exec 3dFWHMx -ShowMeClassicFWHM -detrend -mask "$4" -acf NULL -input "$2"
