# P2 contrasts and age in bilateral nucleus accumbens

This follow-up compares P2−P0 and P2−P1 on Combined Doors, Shared Reward
and Trust. It uses the same anatomical ROI, paired estimator and age
regression as the [P1−P0 analysis](p01-group.md) and its
[age follow-up](p01-followup.md). The [whole-brain results](../reports/randomise/README.md)
do not select participants, visits or voxels.

## Run and publish

Run this in an FSL-enabled Bash shell anywhere on Linux2. Keep the terminal
open until the verified GitHub link appears. It reads the completed original
handoff, without changing the frozen checkout, running FEAT or using P3.

```bash
(
  set -eo pipefail
  umask 077
  base=/ZPOOL/data/projects/rf1-sra-denoising
  source "$base/code/project_config.sh"
  git -C "$base" fetch -q origin main
  rev=7e56a8aabef3247a4e88b33b6899c4b57a63d5ec
  pkg=$(mktemp -d "$base/work/p2-code-XXXXXXXX")
  git -C "$base" archive "$rev" docs code/nacc_release.py | tar -x -C "$pkg"
  "$DEN_PYTHON" -B "$pkg/docs/p2_nacc.py" "$base" "$rev" --publish
)
```

The block runs in the foreground with up to eight readers. It prints
progress every 100 visits. The analysis reads all three fitted contrasts
and masks together. It checks the input receipts and both sides of each
read. A mismatch or missing P2 estimate stops the run.

## Paired changes

P0 has the common nuisance terms. P1 adds six aCompCor regressors. P2
adds the white matter and CSF means to P0. The estimated difference is
always **P2 minus the reference**, in each measure's native COPE units.
A negative difference means a lower signed estimate under P2. For a
positive reward contrast, this is the direction expected for attenuation.
The size of a signed difference cannot identify the better denoising model.

Use the exact same three-way participant, visit, runs and level as in the
matched P0/P1/P2 comparison. Use paired L2 estimates or the matched
single-run L1 estimates. Retain a visit with at least 80% coverage of each
Harvard–Oxford accumbens mask (25% maximum-probability atlas, nearest
neighbour on the RF1 grid). Both comparisons use the same voxels. Average
left and right hemisphere means equally. Average qualifying visits within
person, then give each participant equal weight. Each measure has its own
sample. These visit-level masks can retain more voxels than the intersection
used for whole-brain inference.

For each pair report both means, the mean paired change, its sample SD,
Cohen's d_z and a 95% percentile interval from 25,000 participant bootstrap
resamples. Two-sided participant sign flips use 99,999 Monte Carlo draws
with ties included and the plus-one correction. The same seeds (7041,
7042 and 7043 in measure order) apply to both comparisons. Left and right
changes, complete bilateral coverage and L2-only changes are descriptive
sensitivity checks.

## Age moderation

Use only qualifying visits with a frozen age. The baseline field can supply
a missing age for visit one only. An age disagreement across constituent runs
is an error. Compute each person's mean age and mean change on the same
age-bearing visits. Missing age does not exclude a visit from the paired
change analysis.

Regress change on centered age in decades with an intercept. Report
the slope, HC3 robust SE, normal-reference 95% interval and two-sided
p value. A negative slope indicates that the signed P2 difference becomes
more negative at older ages. The model is cross-sectional and unadjusted
for other covariates. It does not estimate within-person aging or a change
in absolute response magnitude. Report separate baseline-only and L2-only
sensitivity slopes.

Holm 3 adjusts across three measures within each pipeline pair, matching
the original analysis. Holm 6 additionally addresses comparison across
both P2 pairs. Mean changes and age slopes form separate families.
Intervals are nominal per test. The earlier P1−P0 tests are outside these
two new families.

## What goes to GitHub

With `--publish`, the program verifies the repository and writes only
`reports/p2-nacc/README.md`, `effects.tsv` and `age.tsv` on `origin/main`
under that directory. Both tables have six fixed rows. The publication
check requires finite numerical summaries, consistent sample counts and
at least 100 participants for each reported estimate, including sensitivities.
The Markdown must be exactly reproducible from those cells. The private
receipt, paths, participant identities, individual ages and imaging
files remain outside Git.

Publication uses a temporary Git index and a fast-forward push. It verifies
the remote files and accepts an identical existing report. It will not
replace a different report. In case of an interrupted push, repeat the same
block. The private `work/p2-nacc-*` cache allows retrying without extracting
the images again for an unchanged handoff, environment and analysis revision.
Omit `--publish` for a local analysis only.
