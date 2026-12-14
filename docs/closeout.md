# P2 spatial audit and RF1 closeout

The immediate question is why P2 minus P0 is so extensive. All three of the
largest P2 minus P0 clusters were negative in the [published cluster table](../reports/randomise/clusters.tsv).
The [searched volumes](../reports/randomise/comparisons.tsv) give the following denominators.

| Reward | People | Largest negative cluster | Search | Share | Peak t |
|---|---:|---:|---:|---:|---:|
| Combined Doors | 338 | 51,762 | 53,608 | 96.56% | −9.67 |
| Shared Reward | 346 | 37,259 | 64,561 | 57.71% | −6.30 |
| Trust | 342 | 47,555 | 64,969 | 73.20% | −6.77 |

Each cluster had p = .0009 after correction across nine comparisons.
Cluster extent is a spatial count. It cannot tell us the size of a COPE
change, whether a negative response got more negative, or the mechanism.
All new permutation testing is deferred. The launcher has no submission
stage for it.

## Trust coverage sensitivity analysis

Use this separate check from home in the FSL-enabled Linux2 shell. It runs
in the foreground. The original and four-way reports must have completed
their numerical analyses first.

```bash
(
  set -eo pipefail
  base=/ZPOOL/data/projects/rf1-sra-denoising
  rev=a2fa222857e4f3237641c6797d3d825feda87fbc
  git -C "$base" fetch -q origin main
  git -C "$base" show "$rev:docs/closeout.sh" | bash -s -- "$base" "$rev" --trust-coverage
)
```

This post hoc check uses the reviewed Trust acquisitions below 95% on the
upstream QC target. It pins the [QC release](https://github.com/DVS-Lab/rf1-sra-linux2/tree/53c2bf2f02b1e5dee693b44d4f40d594e47cb311/qc)
by digest and checks the frozen coverage values. An acquisition can only
be removed from a sample if it was actually used. The selected observations
must have identical constituent runs across pipelines. Mixed retained and
excluded runs in one estimate stop the check. No other tasks or QC flags
enter the exclusion rule.

For each affected sample, the script checks the original mean maps and
coverage against the selected masks and COPEs before saving revised
unthresholded maps. The display requires complete participant coverage.
The numerical analysis reuses the saved visits, retaining the bilateral
NAcc criteria and the original Holm families across tasks. The signed age
model and its covariate-adjusted sensitivity address direction. The separate
absolute age model addresses the size of the discrepancy regardless of sign.

Open the printed private `report/index.html` on Linux2. Each sample directory
includes a retained Trust membership table, maps and numerical summaries.
The two samples and the figures have separate restart checkpoints. Keep the
results private because differencing them against published results could
reveal an individual observation. No upstream exclusions, paper inputs,
completed fits, published reports or permutation outputs are changed.
Earlier corrected clusters apply only to their original sample and mask.

## Finish the reports from home on Linux2

The [P2 spatial report](../reports/p2-spatial/README.md) was published. The P3 handoff
passed with 1,559 eligible runs and 812 matched visit–measure sets. Rendering
the other two reports stopped when the renderer requested a mask used only by
the spatial report. The analysis checkpoints are separate from those figures.

Use the original FSL-enabled shell. This runs in the foreground without
changing HEAD in either checkout. Keep the terminal open until the two
reports are verified on GitHub.

```bash
(
  set -eo pipefail
  base=/ZPOOL/data/projects/rf1-sra-denoising
  rev=7a1b9cc518dce4efc301b8409efec4f1102653d0
  git -C "$base" fetch -q origin main
  git -C "$base" show "$rev:docs/closeout.sh" | bash -s -- "$base" "$rev" --reports-only
)
```

The report command locks the saved analysis from `c8e89db9b2ee`. It checks both
handoffs, group maps, atlas, statistic checkpoints, permutation receipts and
the published spatial report. Missing or inconsistent inputs stop publication.
It has no path to FEAT, participant extraction, statistical estimation or new
permutations. It publishes `reports/final/` first, then `reports/initial/`.
Repeating the block reuses completed reports and verifies the remote files.
Append `--status` after `--reports-only` for a read-only check.

## Original analysis workflow

The full analysis used the steps below. They are recorded for provenance.
Keep `--reports-only` for recovery of the completed run.

- `docs/closeout.sh` extracts code into ignored private work space and selects the original Python.
  The renderer checks that Python, FSL Python and the shell Python in order for existing
  Matplotlib, NumPy and Pillow. No software is installed.
- `docs/closeout.py` verifies the pinned files and the GitHub destination, locks the
  analysis and detaches. The terminal prints the log location. The adjacent
  `p3.log` records supplement details. Never post raw logs or the work tree.
- `docs/closeout_p3.py` checks the physical sibling checkout, immutable parent,
  anatomical selector and both locks. Existing jobs have priority. A complete handoff
  bypasses fitting. Otherwise the supervisor uses the existing plan and validates
  the original numerical code, tools, templates, inventory and inputs before resuming.
  The supervisor revision and frozen fit revision are logged separately.
  The patient queue preserves the host pressure limits and waits through congestion.
  It imports validated markers without a new FEAT process and verifies products at
  handoff. Only unmarked interrupted or failed P3 attempts receive automatic scoped
  recovery, with the old output archived. Review cases, broken seals, changed inputs
  and missing parent subsets cannot trigger a parent fit. ETA for P3 uses fresh
  completions and the visible queue, excluding future dependent jobs and verification.
- The original report is independent of P3. Per-measure extraction checkpoints contain
  the validated inputs, registered group arrays, numerical audit and private observations.
  Reuse requires matching plan, receipts, atlas and source fingerprints. Original and
  four-way group estimates never share a cohort label.
- The spatial audit publishes first in `reports/p2-spatial/`. If P3 is still pending or
  blocked, the original report also publishes in `reports/initial/`. The matched
  consolidated report goes to `reports/final/` after handoff. The name identifies the
  consolidated report. P3 whole-brain inference is explicitly deferred.
  A push failure preserves the validated local package. Restore GitHub authentication
  in the shell if necessary and repeat the launch block.
- The local `original-group.zip` and `matched-group.zip` have separate SHA-256 files
  and internal checksums. They contain only fixed-name three-dimensional group volumes.
  Verify the external digest with `sha256sum -c` before approved transfer. The archives,
  individual estimates, participant scatterplots and row-level ages stay on Linux2.

## Scientific checks

1. Reconstruct the original matched cohort and the signed participant differences for
   all nine tests. Require the exact saved volume order, constituent visits, RF1 geometry,
   identical analysis masks, independently verified P2 tissue columns, design contrast
   and byte-equivalent numerical 32-bit differences. Use double-precision means and
   sample SD to reproduce the observed t from both stacks and fitted COPEs. A mismatch
   blocks publication. The maximum-extent distributions, corrected maps, cluster peaks,
   search sizes and NAcc overlap must reproduce the prior results. No new permutations.
2. Fit offset-only, proportional and affine descriptions of group P2 against P0.
   Report the spatial mean, RMS residuals and fraction of the squared difference
   explained by an offset. Analyze positive and negative P0 voxels separately, then
   define sign in one half and evaluate change in the other. A common downward shift
   predicts more negative values even in negative P0 regions. Pure attenuation toward
   zero predicts the opposite sign there. Heterogeneous residuals may include noise.
   Spatial centering removes each person's own mean over the searched mask for display.
   It does not change the tested contrast, search region, cluster threshold or inference.
3. Compare the fixed-effects shift with a matched equal-run average at L1, restricting
   both summaries to the same multi-run observations and support. Check fitted task
   and nuisance columns before estimating conditional correlations. The reward direction
   controls all orthogonal task directions, intercept and common nuisance block.
   Individual WM and CSF partial correlations also control the other tissue.
   In `temporal.tsv`, task_joint_r2 is the joint shared fraction, task_r1 and task_r2
   are the separate first and second column correlations, and wm_ev or csf_ev entries
   use the corresponding one-based task column. PCA summaries distinguish raw and
   residualized signal variance. These are prewhitening design diagnostics.
4. Compare the original bilateral NAcc results with their historical tables. Preserve
   complete-coverage, L2-only, baseline and covariate-adjusted sensitivity models,
   including the count available for each analysis. Report rank stability and
   matched cross-task change correlations separately. The four-way membership check
   compares each selected estimate against exact eligible constituent lists and
   completion seals. Only independently defined anatomy enters the regional analyses.
5. The [upstream launcher](https://github.com/DVS-Lab/rf1-sra-linux2/blob/53c2bf2f02b1e5dee693b44d4f40d594e47cb311/code/fmriprep.sh)
   defines the participant scratch layout. The [mask construction](https://github.com/nipreps/fmriprep/blob/25.2.5/fmriprep/utils/confounds.py)
   and [BOLD confound workflow](https://github.com/nipreps/fmriprep/blob/25.2.5/fmriprep/workflows/bold/confounds.py)
   define tissue order and final native binarization. Without corroborating time
   series and unique native transformations, no anatomical conclusion is drawn.
   When possible the audit applies existing transforms to atlas labels and GM using
   ANTs, directly or via the existing image's executable. It never runs fMRIPrep.

## Release audit

The publisher receives closed aggregate cells and separately rendered group plates.
Only an explicit set of report filenames is allowed. The plotting process for public
figures receives group volumes, atlas, template and the approved tables. The individual
plots use a separate invocation and directory. The stage checks table dimensions,
categories, finite values, denominator bounds, consistency identities, PNG structure,
metadata absence and checksums. It regenerates the HTML, tables and Markdown byte for
byte. A temporary index starts at remote main. Only new expected blobs can be added,
without a force push. Existing differing release files cause a stop. The remote tree
is checked after the push. The ordinary privacy check still applies to all other paths.

Run `make test` and `make privacy` on the Mac. Synthetic tests cover known offset and
scale cases, wrong signs and participant order, matched weighting, partial regression,
age and session missingness, receipt reuse and held locks. Synthetic outputs never
belong in a scientific release.
