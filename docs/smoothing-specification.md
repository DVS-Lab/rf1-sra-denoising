# One spatial input per acquired run

The target is **6 mm total classic combined FWHM**. The same absolute BOLD path,
mask policy and receipt apply to all four L1 variants. Every L1 FSF sets
`fmri(smooth)` to zero. The two shell scripts are internal AFNI workers.
Use the workflow launcher so checks, run locks and receipts are enforced.

## Input and geometry

Require the non-echo, non-phase fMRIPrep `desc-preproc_bold` and corresponding
`desc-brain_mask` for the exact acquisition. The audited Shared Reward
`resources/rf1_MNI152NLin6Asym_reference_grid.json` supplies geometry only.
The RAS grid is 57 × 70 × 54 with spacing 2.7 × 2.7 × 2.97 mm and translation
(−74.8, −109.8, −72) mm. Compare the selected affine at absolute tolerance
0.0001 mm and BOLD against mask at 0.00001 mm. Check TR, volume count, finite
nonnegative mask and positive support. Never resample to fix a mismatch.

## Reuse order

1. Read the completed Linux2 `derivatives/smoothness-evaluation-6mm-v1`
   validation, frozen plan, wrapper scripts and paired table. Check the reviewed
   Shared Reward wrapper SHA-256 values, default blurmaster, target, tool
   identities and per-run receipt. Verify both source hashes, output hash,
   original attempt path, mask, achieved TSV hash and paired metric agreement.
   The upstream technical checks include finite image values. The aggregate
   `qc/smoothness_evaluation_6mm/validation.json` and historical counts cannot
   authorize any individual image.
2. For Shared Reward, also inspect the matching
   `derivatives/harmonized/sub-*/ses-*/func/` image. Use it as a fallback only
   if its bytes verify against that same evaluation lineage. The historical
   stand-alone QC TSV records achieved values but lacks source hashes and
   proof of blurmaster choice. Never infer lineage from a filename.
3. Record absent or rejected evidence in the private plan and generate once
   from the canonical input. A stale, previously sealed result stops reuse.
   Preserve the old plan and inspect the input change before proceeding.

Successful SHA-256 comparisons are memoized under private `work/verified` by
resolved path, device, inode, byte count, nanosecond mtime and ctime, and
expected digest. This avoids rehashing unchanged compressed images on resume.
Live checks compare these metadata fingerprints and the SHA-256 of supporting
files with the sealed receipt. A metadata fingerprint is weaker than a fresh
content hash. New outputs also get a full SHA-256 and finite voxel check.

## Generation and review

Each AFNI call uses an isolated directory with one OpenMP thread. Record
the AFNI version and executable identities. Measure with
`3dFWHMx -ShowMeClassicFWHM -detrend -mask MASK -acf NULL -input IMAGE`.
Keep classic x/y/z/combined, ACF a/b/c and ACF effective FWHM. The latter
has no acceptance band.

| Baseline classic combined | Action |
|---|---|
| Below 6 mm | Run `3dBlurToFWHM -quiet -FWHM 6 -mask MASK -input BOLD -prefix OUTPUT` and measure again |
| 6 through 6.6 mm | Label as target-compatible passthrough, reuse the baseline observation without a second measurement |
| Above 6.6 mm | Preserve `before.tsv` and stop this run for review |

Keep technically valid achieved values outside **5.4–6.6 mm** with
`outside_band=true`. No extra kernels, blurmaster exceptions or automatic
retries. These flags describe spatial QC and do not establish validity.

## Method sources

* [Linux2](https://github.com/DVS-Lab/rf1-sra-linux2/tree/53c2bf2f02b1e5dee693b44d4f40d594e47cb311/code)
  `measure_cohort_smoothness.py` and `evaluate_smoothness_6mm.py` define the receipt formats.
* [Social Doors](https://github.com/DVS-Lab/rf1-sra-socdoors/blob/5e4d837128cd4f57810ef705b4454ca12edde3eb/code/check_afni6_input.py)
  defines the source and achieved-measurement checks.
* [Shared Reward](https://github.com/DVS-Lab/rf1-sra-sharedreward/tree/ea0344298fa3b6d269d896c72ba105c1254bfa87/code)
  `measure_smoothness.sh` and `smooth_to_target.sh` supply the AFNI invocations.
  The workers adapt these commands with fixed target, private working
  directories and Python receipt handling. Copyright © 2023 Temple University
  Neuroeconomics Lab. See the [MIT notice](../templates/LICENSE).
