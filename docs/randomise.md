# Whole-brain P0, P1 and P2 comparisons

This separate group analysis starts from the completed original handoff.
It tests P1 minus P0, P2 minus P0 and P2 minus P1 for each of Combined
Doors, Shared Reward and Trust. It can run independently of P3.

See the [completed aggregate results](../reports/randomise/README.md)
for the nine comparisons, all 12 surviving clusters and their anatomical
overlap. The published cluster table also includes the 31 clusters that
passed only the within-comparison spatial correction.

## Launch on Linux2

Paste this block from any FSL-enabled Bash shell. It uses the original
checkout's environment and runtime. The fetch supplies pinned analysis
scripts under private `work/` without changing the checked-out files.

```bash
(
  set -eo pipefail
  umask 077
  base=/ZPOOL/data/projects/rf1-sra-denoising
  source "$base/code/project_config.sh"
  git -C "$base" fetch -q origin main
  rev=6d08cf8c00d006918c0b27fd6f4848523597c543
  pkg=$(mktemp -d "$base/work/randomise-code-XXXXXXXX")
  git -C "$base" archive "$rev" docs | tar -x -C "$pkg"
  "$DEN_PYTHON" -B "$pkg/docs/randomise_group.py" "$base" "$rev"
)
```

The coordinator detaches. The terminal shows its PID, private directory,
log and final table. Pasting the same block again displays progress for
an active run, resumes an interrupted run or prints the completed table.
A lock inherited by the FSL processes prevents duplicate launches with
the same settings. Keep the plan, analysis revision and FSL environment
fixed for resumption. A changed configuration gets a separate directory.

## Check and collect on Linux2

Use this separate command to check completion without submitting work.
It inspects runs for the original checkout's current plan. A saved count
of 54 batches can precede the final combination and validation.

```bash
(
  set -eo pipefail
  umask 077
  base=/ZPOOL/data/projects/rf1-sra-denoising
  source "$base/code/project_config.sh"
  git -C "$base" fetch -q origin main
  git -C "$base" show df19701e13dd:docs/collect_randomise.py | "$DEN_PYTHON" -B - "$base"
)
```

For an unfinished run it reports lock status, saved batch count and the
last queue sample. For a completed run it checks the launch settings,
final receipt, table checksums and map fingerprints. It independently
recomputes each cluster probability from the saved maximum extents,
then compares the cluster counts and minimum p values with the summary.

The terminal shows all nine tests and up to 60 clusters passing the
two-sided spatial correction. `NAcc_L/R` counts searched voxels per side.
`bestOverlapP_pair` is the smallest whole-brain pair-corrected p among
clusters touching either accumbens. `none` means no cluster touched the
searched accumbens voxels. A dash indicates unavailable atlas annotations.
These columns describe overlap and do not test the ROI independently.

The private `work/randomise-p012-*-group.zip` contains both aggregate
tables, filtered tables for each correction level, the 54 group images
and nine maximum-extent series. A repeat collection refreshes this ZIP.
Participant stacks, subject order, logs and intermediate jobs remain
outside the archive. The collector does not publish or upload anything.

## Design and mask

- Follow the [matched three-pipeline analysis](p01-followup.md). Require
  the final P0/P1 table, the same constituent runs and analysis level for
  P2, and matching masks and task designs. Read verified, unthresholded
  reward COPEs from fixed effects or a matched single L1 passthrough.
- Average available paired visits within each person at each voxel.
  Each participant contributes one image per contrast. No person receives
  extra weight for repeat visits. Measures use their own cohorts.
- Within a measure all three tests use the same mask. Require coverage
  from every participant and nonzero variance in each paired difference.
  Check the coverage and mask images for spatial exclusions. The earlier
  90% descriptive maps and the ROI and age filters play no role here.
- Test the mean signed change. A positive P1 minus P0 effect means the
  reward contrast is larger with the six aCompCor columns added. The
  interpretation assumes independent participants with sign-symmetric
  differences under the null. No age or motion covariates enter this test.

## Permutation inference

Use [FSL randomise](https://fsl.fmrib.ox.ac.uk/fsl/docs/statistics/randomise.html)
with `-1 -c 3.1` to sign-flip participant differences and score connected
clusters by voxel count at a **t threshold of 3.1**. Run both the original
and negated differences. The testing unit is a cluster. A significant
cluster does not establish significance at its peak or at each voxel.

Each direction runs three batches of 3,334 assignments. The program
checks the actual sign vectors (`-P`) for identical ordering across
directions. It checks observed extents (`-R`), maximum extents (`-N`)
and the directional FSL corrected maps against one another. Keep the
observed assignment once, yielding 10,000 assignments. Reject duplicate
assignments even up to an overall sign change.

For every assignment take the larger of the two whole-brain maximum
extents. The fraction of these maxima at least as large as an observed
cluster gives its **two-sided spatially corrected p value**. This
includes ties and the observed assignment. Multiply by nine and cap at
one for Bonferroni correction across the three pairs and three measures.
Use the nine-test results for conclusions spanning the full set.

## Private outputs

Every file stays under the original checkout's ignored `work/` directory.

- `results/summary.tsv` lists the sample size, search volume, largest
  extent, minimum corrected p values and significant cluster counts for
  each comparison, including those without any clusters.
- `results/clusters.tsv` lists all clusters passing the forming threshold,
  signed peak t, MNI coordinates in mm, voxel count and ordinary p values.
  `p_pair` covers space and both tails. `p_nine` also covers all nine tests.
  The optional Harvard–Oxford accumbens columns count overlap in voxels.
  The summary gives the number of left and right accumbens voxels searched.
  Overlap is descriptive and is independent of the correction procedure.
- Each comparison folder under `results/` has a signed t map, signed extent
  map, `corrp_pair` and `corrp_nine` images in FSL's **1 − p** convention,
  signed t maps retaining clusters at corrected p ≤ .05 (`t_pair05` and
  `t_nine05`), and the synchronized maximum-extent distribution.
- `method.json`, `progress.json` and `run.log` contain methods and progress.
  `inputs/` contains private participant order, coverage, search masks
  and 4D differences. `fragments/` contains individual FSL calls, logs,
  sign vectors and intermediate results. Use the combined tables for inference.

## Resource use and restart

The coordinator prepares one measure at a time using up to ten readers
and starts permutation jobs as soon as its first stacks are ready. It
ramps up by at most four single-threaded FSL processes per poll, up to
54 jobs. The existing [resource monitor](resources.md) accounts for
affinity, cgroups, CPU use, worker memory, swap and I/O pressure, with a
reserve of four logical CPUs and 16 GiB of RAM. High pressure pauses
admission until conditions improve. There is no fixed idle timeout.

Each complete set of inputs and each finished batch is committed by
directory rename after validation. On restart the coordinator verifies
the saved fingerprints and uses the finished work. Unfinished batches
are recomputed. The final directory appears only after all nine tests
have passed the combination checks. Neither the group job nor its
launcher publishes data or runs any L1 or L2 fit.
