#!/usr/bin/env bash
# Internal worker. Only smooth a canonical source in spatial.py's private cwd.
set -euo pipefail
[[ $# == 4 && "$1" == --input && "$3" == --mask && -f "$2" && -f "$4" ]] || exit 2
name="$(basename "$2")"
[[ "$name" == *_space-MNI152NLin6Asym*_desc-preproc_bold.nii.gz &&
   "$name" != *_echo-* && "$name" != *smoothToFWHM* &&
   "$4" == "${2%_desc-preproc_bold.nii.gz}_desc-brain_mask.nii.gz" ]] || exit 2
[[ ! -e smoothToFWHM6.nii.gz && ! -L smoothToFWHM6.nii.gz ]] || exit 1
export OMP_NUM_THREADS="${AFNI_OMP_NUM_THREADS:-1}"
exec 3dBlurToFWHM -quiet -FWHM 6 -mask "$4" -input "$2" -prefix smoothToFWHM6.nii.gz
