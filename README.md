# RF1-SRA reward activation

For the completed Linux2 cohort, use the [P2 spatial audit and matched closeout](docs/closeout.md).
It resumes the existing P3 supplement and preserves the nine original permutation analyses.
Additional permutation testing is deferred.

Produce matched participant-session reward estimates under four nuisance
models. The production command discovers all four acquired tasks across
visits, checks source decisions, prepares events and confounds, verifies or
generates one AFNI target-6 image per run, then fits activation models in FSL.
A representative pilot gates the full queue. The workflow ends with technical
validation and private handoff tables.

| Reward measure | Source L1 contrasts | Within a visit and pipeline |
|---|---|---|
| Combined Doors | Doors and Social Doors COPE 4, win minus loss | Both tasks required for the fixed-effects mean |
| Shared Reward | COPE 10, reward minus punishment | Fixed effects across runs or labeled L1 passthrough |
| Trust | COPE 10, reciprocation minus defection | Fixed effects across runs or labeled L1 passthrough |

**P0 vs P1 is the primary comparison.** P0 has only the common nuisance
columns. P1 adds the literal first six aCompCor columns. P2 adds mean WM
and CSF. P3 uses five valid components from each anatomical decomposition.
Missing tissue columns affect only the variants that require them. No age,
visit, outlier, complete-case or previous paper filter selects this cohort.

## Start on Linux2

Use the lab's FSL-enabled shell. For a new checkout run the block below.
The launcher installs missing Python dependencies in a private environment
under `work/runtime`, checks the tools, detaches with `nohup` and runs preflight,
pilot, full processing and validation. It prints the private log location.

```bash
cd /ZPOOL/data/projects &&
git clone https://github.com/DVS-Lab/rf1-sra-denoising.git &&
cd rf1-sra-denoising &&
bash code/launch.sh --jobs auto
```

For an existing checkout, use [the Linux2 runbook](docs/linux2-runbook.md)
for fast-forward updates, environment settings, standalone preflight, limits,
recovery and aggregate publication. Never update an active checkout.

To add P3 to a frozen P0–P2 run, use the
[P3 follow-up block](docs/linux2-runbook.md#queue-p3-after-an-existing-p0p2-run).
With `--overlap` it can fit P3 in a sibling checkout while P0–P2 finishes
verification. It reuses the original fits for the matched four-pipeline
handoff. An [existing waiting launch](docs/linux2-runbook.md#switch-a-queued-p3-launch-to-overlap)
can switch before it starts work.

```bash
bash code/run_logged.sh status
```

## Outputs

`work/current.json` identifies the frozen plan. Open its
`latest-handoff.json` to locate the checked output directory and verify
completion. Use **`p01-reward.tsv`** for primary paired availability.
`reward.tsv` contains all unique fits and passthroughs, including different
subsets of one visit. Use the scope and membership fields to avoid counting
the same observations twice. Technical paths, individual records, logs and
derivatives are private. The Git publisher accepts only aggregate JSON.
The [coverage check](docs/linux2-runbook.md#check-matched-coverage)
summarizes the primary comparison independently of the P3 follow-up.
The optional [P0/P1 group analysis](docs/p01-group.md) compares each
reward measure in the bilateral nucleus accumbens and creates a private
report and descriptive group maps from existing paired fits.
Open the [reviewed group HTML](reports/p01-group.html) from a local
checkout in a browser to see the aggregate tables and nine group slices.
The report is self-contained. Its exact content is pinned in the privacy check.
The [age and P2 follow-up](docs/p01-followup.md) estimates age slopes
of the P1 minus P0 change and displays matched P0, P1 and P2 group maps.
The [P2 accumbens analysis](docs/p2-nacc.md) compares P2 with both P0
and P1, tests age moderation and publishes the checked group tables
and report when run with `--publish`.
The separate [whole-brain randomise analysis](docs/randomise.md) tests
each pair of these pipelines for each measure using two-sided cluster
extent at t = 3.1 and reports correction across all nine comparisons.
[Twelve clusters survived across eight comparisons](reports/randomise/README.md).
Six intersected the nucleus accumbens. The report includes search
coverage, peak coordinates and the two reviewed aggregate tables.
The [private map viewer](docs/linux2-runbook.md#inspect-matched-p0p1-maps-privately)
displays linked P0 and P1 slices for one matched visit and measure at a time.

## Methods and validation

- [Scientific motivation and boundaries](docs/scientific-motivation.md)
- [Discovery, governance, age and QC](docs/inventory.md)
- [AFNI lineage, measurement and exceptions](docs/smoothing-specification.md)
- [Historical confounds and current selection](docs/confound-specification.md)
- [Source revisions and model checks](docs/source-model-audit.md) and [60-contrast crosswalk](docs/contrast-crosswalk.tsv)
- [Queue and resource policy](docs/resources.md) and [entry points](code/README.md)
- [Local validation and remaining Linux2 checks](docs/validation.md)

Use Python 3.10+ and `requirements.txt`. Run `make test` for portable synthetic
tests and shell syntax checks, then `make privacy` to inspect the Git index.
Optional synthetic FSL checks are separate. The production workflow stops at
the matched handoff. The group analysis runs only on a separate invocation.
