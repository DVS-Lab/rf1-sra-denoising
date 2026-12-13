# Preliminary group comparisons of P0 and P1

This is a separate, optional analysis of the original reward fits. P0
includes the common nuisance terms. P1 adds the first six aCompCor columns.
The estimand is the mean within-participant change in the reward contrast,
**P1 minus P0**, for each of Combined Doors, Shared Reward and Trust.
A positive change indicates a larger signed contrast with aCompCor.
Its direction does not establish the validity of either pipeline.

The [completed aggregate report](../reports/p01-group.html) is archived
in Git. Open it locally in a browser. It includes nine group slices and
aggregate statistics. The image volumes and visit-level inputs remain
outside Git.

## Run once on Linux2

Use an FSL-enabled terminal anywhere on Linux2. The original frozen checkout
supplies the workflow definitions and Python environment. The block fetches
analysis source into a private, unique directory under `work/` and runs it
in the foreground. It needs no new packages or display. It never checks out
a revision, launches FEAT, updates either plan or waits for P3.

```bash
(
  set -eo pipefail
  umask 077
  base=/ZPOOL/data/projects/rf1-sra-denoising
  source "$base/code/project_config.sh"
  git -C "$base" fetch -q origin main
  pkg=$(mktemp -d "$base/work/p01-code-XXXXXXXX")
  git -C "$base" archive 05db40c627dc docs/pairs.py docs/p01_group.py docs/p01_report.py | tar -x -C "$pkg"
  "$DEN_PYTHON" -B "$pkg/docs/p01_group.py" "$base"
)
```

Six readers share a bounded queue. For less concurrent I/O append
`--readers 2` to the Python command. Progress prints every 50 visit pairs
and at the end of each measure. The analysis reads the two COPEs and
their fitted masks. It checks the original plan, each selected chain of
smoothing, L1 and applicable L2 receipts, shared inputs, contrast mapping
and before/after fingerprints for the files in use. It does not rescan
unrelated products or rerun the full input audit.

The original full queue must have drained with no failures or review
flags. During final reporting, the analysis can reconstruct provisional
membership from the sealed plan and completed jobs. It never uses the
pilot's reward table. It labels the result provisional unless a complete
full handoff is available and reconciled with `p01-reward.tsv`. A partial
handoff, newer failure or inconsistent pairing stops the analysis. If the
report is provisional, confirm the counts and rerun after the full handoff
before using results beyond this initial review.

## How to read the analysis

1. Match within participant, visit, reward measure, ordered constituent runs
   and analysis level. Combined Doors requires both Doors tasks and the
   original win-minus-loss contrast (source COPE 4). Shared Reward and
   Trust use source COPE 10, respectively reward minus punishment and
   reciprocation minus defection. Preserve each sum of partner contrasts.
   The two-run or paired-task fixed effect uses the actual within-child
   COPE 1. Matched single-run estimates use the L1 reward COPE. Keep
   magnitudes in native units and interpret within each task.
2. Sample the [FSL Harvard–Oxford subcortical atlas](https://fsl.fmrib.ox.ac.uk/fsl/docs/other/datasets.html)
   at RF1 voxel centers using the 1 mm maximum-probability atlas with 25%
   threshold. The [FSL index convention](https://fsl.fmrib.ox.ac.uk/fsl/docs/other/atlas_xml.html)
   adds one to each XML label index for this summary image. Resolve both
   accumbens labels by name. Use nearest-neighbor sampling for labels only.
   The [fMRIPrep MNI152NLin6Asym reference](https://fmriprep.org/en/stable/spaces.html)
   corresponds to FSL's MNI template. Require every original mask and
   contrast to match the RF1 grid and the paired masks to agree exactly.
3. For the bilateral nucleus accumbens, require at least 80% of each
   hemisphere's atlas voxels within the paired visit mask. Average all
   in-mask COPE values separately by hemisphere, including zeros. Weight
   the two hemisphere means equally. Average qualifying paired visits within
   person, then weight participants equally. Each measure uses all available
   pairs independently. A participant with several visits contributes one
   observation to each relevant test.
4. Report participant means, mean change, paired Cohen's d_z (mean change
   divided by its sample SD) and nominal 95% percentile intervals from
   25,000 paired participant bootstrap resamples. The two-sided test compares
   the absolute mean change to the distribution under participant sign flips.
   Enumerate all signs for up to 16 participants. Otherwise use 99,999
   independent sign draws with a plus-one correction. The null assumes
   [independent, symmetric differences](https://fsl.fmrib.ox.ac.uk/fsl/docs/statistics/palm/user_guide.html).
   Holm-adjust the three primary bilateral p-values as one family.
   Intervals are per comparison. Degenerate or undersized results may be
   unavailable. Summary metadata records the fixed random seeds.
5. Show descriptive left and right changes using the same sample. Separately
   repeat the bilateral mean change requiring complete bilateral coverage,
   and using L2 visits only. These are sensitivity checks. They do not
   introduce additional primary tests. There are no age, reliability or
   between-task tests.

## Private outputs

The analysis prints a directory under `work/p01-group-*`. Open
`report.html` there to view estimates, intervals, coverage, sensitivity
checks and a group slice through the anatomical masks. The report is
self-contained. Share only the aggregate text from `summary.txt` for review.
`summary.json` also records methods, analysis source hashes, original plan
and workflow revision, atlas fingerprints and contrast definitions.
No participant estimates or identifiers are written to these reports.

For each measure, the group NIfTI files contain P0 and P1 mean COPEs,
the paired mean change, unthresholded paired t, a participant-count image,
a support mask and a t support mask. `accumbens.nii.gz` codes left as 1
and right as 2 on the original grid. Group maps use all paired visits
before the ROI coverage rule. They average available paired visits
within participant at each voxel, then include voxels with paired data
from at least 90% of that measure's participants and at least two people.
The t support also requires positive between-person variance of the
differences. Zeros outside each support mask are placeholders.
There is **no voxelwise significance test or whole-brain correction**.
Map coverage can differ from the ROI sample. Do not infer the bilateral
estimate by averaging a displayed group image.

This command publishes nothing. The optional [follow-up](p01-followup.md)
can independently reproduce and publish the reviewed original HTML.
The original and P3 workflows run independently of these analyses.
