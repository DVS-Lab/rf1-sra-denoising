# Validation status

## Local synthetic results

The Mac exercise used generated images, invented keys, synthetic event
timings and generated confounds. It did not use RF1 imaging or behavioral
data. The [Linux2 runbook](linux2-runbook.md) is still required for the
real cohort.

| Check | Local result | Scope |
|---|---|---|
| `make test` | 87 passed, shell syntax passed | Portable synthetic tests of discovery, source decisions, EVs, variants, smoothing contracts, provenance, resource limits, matching, recovery and publication |
| FSL 6.0.7.19 `feat_model` | 8 designs passed | Four tasks with optional EVs present and absent |
| FSL 6.0.7.19 FEAT | 6 L1 fits passed | Doors, Social Doors and two runs of each partner task |
| FSL 6.0.7.19 GFEAT | 3 fixed-effects fits passed | All three measures, including selected child geometry, input stacks and weighted estimates |
| Coordinator smoke test | 4 L1 and 2 L2 fits passed | Two synthetic canonical-grid Doors tasks under P0 and P1 with simulated AFNI version and target-compatible measurements, real FSL and one worker |
| Resume | 8 receipts rechecked | Two spatial inputs and six fitted outputs. The matched handoff had the same two rows. No repeat fits |
| Git publisher | Passed with a temporary local remote | Repeated submission did not add a second record or change the source checkout or staging area |

The coordinator exercise used development revision `41e3204`; the later
map validators also passed against those outputs. The separate model
exercise used synthetic phantoms without spatial processing. Its reusable
driver is `tests/smoke_models_fsl.py`. To repeat it on a machine with
a local FSL installation, run

```bash
source code/project_config.sh
"$DEN_PYTHON" tests/smoke_models_fsl.py
```

AFNI binaries were unavailable on the development Mac. Synthetic AFNI
executables exercise the command interface, output parsing and lineage
checks. They cannot establish smoothing performance. No Mac result
establishes real cohort size, source clearance, smoothing reuse counts,
aCompCor availability, machine capacity or successful Linux2 processing.

## Runtime dependency recovery

The Mac check reproduced a missing `psutil` import in a Python 3.12
environment with the other dependencies installed. The launcher helper
installed only `psutil` from a local wheel, then the doctor passed using
the project interpreter with real FSL and simulated AFNI commands. A
second invocation reused that interpreter. The base Python still lacked
`psutil`. Linux2 will need a reachable package source on the first launch
if its runtime is incomplete.

## Linux2 acceptance

1. Review preflight diagnostics for blocked or missing inputs, especially
   any task with no eligible runs. Inspect source approvals, historical
   confound evidence, per-mask ordering, version strata and literal-six
   availability privately. No fixed count is assumed.
2. Verify the representative pilot against the frozen plan. Check actual
   baseline and achieved AFNI measurements, common spatial inputs, empty
   EV handling, fitted design rank, masks, intensities, residual DOF,
   positive variance support and fixed-effects membership. The automated
   gates run before expansion. Inspect the recorded peak worker RSS and
   thread counts alongside the projected disk use.
3. Reconcile every acquisition's `run-status.tsv` with `inventory.tsv`.
   Review hold and error counts separately from unavailable variants and
   incomplete task pairs. Check the exact run keys in the P0/P1 and four-way
   tables, retaining isolated runs and subset-specific fits.
4. Require completed validation for all eligible jobs, resolve exceptions
   on Linux2 and publish only the schema-checked aggregate records.
   An optional independent check reloads the sealed inputs and actual
   FEAT/GFEAT products. It cannot replace visual review or establish
   scientific validity.
