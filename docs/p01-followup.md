# Age and three-pipeline follow-up

This optional follow-up reads the original completed P0–P2 plan. It works
independently of P3 and does not refit the existing L1 or L2 models.

## Two separate questions

**Does the signed effect of adding six aCompCor regressors depend on age?**
For each measure, start with the bilateral accumbens P1 minus P0
[paired change](p01-group.md). Use the frozen visit age in years and the
same mask, coverage, membership and equal-hemisphere rules. The baseline
age field can supply age for the baseline visit only. Disagreements among
constituent ages stop extraction. Age is never calculated from dates.

Exclude visits missing age from this question only. Average each person's
ages and changes over the same qualifying visits. Regress their mean
change on centered mean age in decades with an intercept. The slope
estimates the linear pipeline-by-age interaction on the COPE scale. A
negative slope means P1 minus P0 becomes more negative at higher ages.
The model evaluates a signed shift, so it does not test the absolute
size of individual changes, a nonlinear age relationship or longitudinal
change within a person.

Use [HC3 robust standard errors](https://www.statsmodels.org/stable/generated/statsmodels.regression.linear_model.OLSResults.HC3_se.html),
normal-reference two-sided tests, per-measure 95% intervals and Holm
adjustment for the three primary slopes. The descriptive baseline-only
and L2-only sensitivities each repeat the age regression with one
restriction. The model is unadjusted for motion, scanner era and other
covariates. Association with age alone cannot establish a mechanism.

**How do the spatial patterns compare under P0, P1 and P2?**
P0 includes the common nuisance terms. P1 adds the first six aCompCor
regressors to P0. P2 adds the two mean tissue signals (WM and CSF) to P0.
Start with the P0/P1 pairs. Require the exact same constituent runs,
visit and analysis level for P2. An unavailable P2 subset affects only
the three-pipeline display. A changed receipt, unequal mask or wrong
contrast is an error. Check the identity of each input chain and verify
the COPE and mask fingerprints around the image reads.

For each measure, calculate group mean maps, paired differences and
unthresholded paired t maps on the matched sample. Repeat visits first
contribute a single participant mean at each voxel. At least 90% of
participants and at least two people must contribute at a displayed voxel.
The t maps additionally require a nonzero SD of paired differences.
Overall map availability is independent of age availability and the
accumbens coverage cutoff.

The original P0/P1 HTML contains mean and difference slices. The full
t volumes stay on Linux2. Neither analysis runs
[FSL randomise](https://fsl.fmrib.ox.ac.uk/fsl/docs/statistics/randomise.html)
or tests voxelwise significance. Only the original ROI comparison used
participant sign flips. The separate [whole-brain analysis](randomise.md)
builds participant differences from the original fits and tests all nine
comparisons with two-sided cluster-extent correction.

## Reproduce privately

Use the original FSL-enabled Linux2 environment. Set `original` to the
absolute directory containing the [first analysis](p01-group.md) report.
This is a separate foreground command from any directory. It fetches the
analysis code without updating the working tree.

```bash
(
  set -eo pipefail
  umask 077
  base=/ZPOOL/data/projects/rf1-sra-denoising
  source "$base/code/project_config.sh"
  git -C "$base" fetch -q origin main
  pkg=$(mktemp -d "$base/work/followup-code-XXXXXXXX")
  git -C "$base" archive ee0dc41d2595 docs/pairs.py docs/p01_group.py docs/p01_report.py docs/p01_followup.py docs/p012_view.py | tar -x -C "$pkg"
  "$DEN_PYTHON" -B "$pkg/docs/p01_followup.py" "$base" "$original"
)
```

The command prints group statistics and a private `work/age-p012-*`
directory. Open `compare.html` locally to switch measures and axial slices.
The upper row shares a scale across the three group means. The lower row
shares a second scale across P1 minus P0, P2 minus P0 and P2 minus P1.
White outlines indicate the anatomical accumbens masks. Use the count and
support images when reading the saved NIfTI volumes. The directory also
contains `age.txt` and `age.json` with aggregate regression results.

## Publishing the original report

By default this analysis publishes nothing. The explicit
`--publish-original` option is for a reviewed release of the original P0/P1
HTML only. It recomputes the aggregate statistics, group means and nine
slice panels from the verified full cohort. It requires three large
samples and an exact byte match to the previous HTML. Only the independently
rendered bytes can enter the fixed report path. An isolated Git index
must contain precisely that one addition. Matching previous publication
is idempotent, and conflicting content stops publication. The publisher
neither stages files from the working tree nor replaces an existing report.
The new age summaries, three-pipeline display, maps, participant-level
data and local paths are outside the publication route.
