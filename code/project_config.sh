#!/usr/bin/env bash
# Source from an FSL-enabled shell. Python also enforces these limits on direct calls.
export DEN_PROJECT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
export RF1_SRA_UPSTREAM_ROOT="${RF1_SRA_UPSTREAM_ROOT:-/ZPOOL/data/projects/rf1-sra-linux2}"
export BIDS_ROOT="${BIDS_ROOT:-$RF1_SRA_UPSTREAM_ROOT/bids}"
export FMRIPREP_ROOT="${FMRIPREP_ROOT:-$RF1_SRA_UPSTREAM_ROOT/derivatives/fmriprep}"
export SOCDOORS_ROOT="${SOCDOORS_ROOT:-/ZPOOL/data/projects/rf1-sra-socdoors}"
export SHAREDREWARD_ROOT="${SHAREDREWARD_ROOT:-/ZPOOL/data/projects/rf1-sra-sharedreward}"
export TRUST_ROOT="${TRUST_ROOT:-/ZPOOL/data/projects/rf1-sra-trust}"
export SOURCE_EXCLUSIONS_ROOT="${SOURCE_EXCLUSIONS_ROOT:-/ZPOOL/data/sourcedata/sourcedata/rf1-sra-exclusions}"
export SCRATCH_ROOT="${SCRATCH_ROOT:-/ZPOOL/data/scratch}"
export TOOLS_ROOT="${TOOLS_ROOT:-/ZPOOL/data/tools}"
afni_bin="${AFNI_BIN:-$TOOLS_ROOT/anaconda/tug87422/envs/sharedreward-phase0/afni-bin}"
if [[ -d "$afni_bin" ]]; then export PATH="$afni_bin:$PATH"; fi
if [[ -z "${DEN_PYTHON:-}" ]]; then
    if [[ -f "$DEN_PROJECT/work/runtime/.ready.json" && -x "$DEN_PROJECT/work/runtime/bin/python" ]]; then
        DEN_PYTHON="$DEN_PROJECT/work/runtime/bin/python"
    elif [[ -x "$DEN_PROJECT/.venv/bin/python" ]]; then
        DEN_PYTHON="$DEN_PROJECT/.venv/bin/python"
    elif [[ -x "$TOOLS_ROOT/anaconda/tug87422/envs/tedana-26.0.3/bin/python" ]]; then
        DEN_PYTHON="$TOOLS_ROOT/anaconda/tug87422/envs/tedana-26.0.3/bin/python"
    elif [[ "$OSTYPE" == darwin* && -x "$HOME/anaconda3/bin/python" ]]; then
        DEN_PYTHON="$HOME/anaconda3/bin/python"
    else
        DEN_PYTHON=python3
    fi
fi
export DEN_PYTHON PYTHONUNBUFFERED=1 FSLOUTPUTTYPE=NIFTI_GZ
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 NUMEXPR_NUM_THREADS=1
export FSLSUB_PARALLEL=1 AFNI_OMP_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1
