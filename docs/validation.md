# Validation status

## Local synthetic results

The Mac exercise used generated images, invented keys, synthetic event
timings and generated confounds. It did not use RF1 imaging or behavioral
data. The [Linux2 runbook](linux2-runbook.md) is still required for the
real cohort.

| Check | Local result | Scope |
|---|---|---|
| `make test` | 145 passed, shell syntax passed | Synthetic tests of discovery, source decisions, EVs, variants, smoothing, provenance, resources, matching, recovery, P3, reporting, group comparisons and publication. The atlas test skips if the FSL atlas is absent |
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

## Optional P0/P1 group analysis

The group test uses a synthetic cohort with two participants, three visits
and known changes of +1, +3 and −4. Averaging visits first recovers a change
of −1 for each measure. The exercise covers fixed effects, single-run pairs,
coverage, unadjusted and adjusted tests, changed files, masking and both
provisional and completed reports. The workflow at `8589238` also supplied
real synthetic FEAT receipts for the Combined Doors extraction check.
The installed FSL 1 mm Harvard–Oxford 25% maximum-probability map yielded
35 left and 31 right accumbens voxels on the RF1 grid.

## Age and matched P2 follow-up

Independent Statsmodels HC3 fits reproduced the slope, standard error,
normal-reference p-value and interval for five synthetic age samples.
The follow-up exercised the actual RF1 grid with generated images and
the frozen workflow modules at `8589238`. It reproduced the HTML from
`05db40c` byte for byte, preserved P0/P1 membership when P2 was missing,
and recovered the specified P2 differences. A two-person synthetic
report was correctly blocked from publication. An isolated temporary
Git remote confirmed that a staged unrelated file stays local, a
second identical submission adds nothing and replacements are rejected.

## P3 follow-up

A synthetic Doors and Social Doors pair ran from the earlier P0–P2
coordinator at `8589238`. It produced two validated spatial inputs, six L1
fits and three fixed effects. The updated launcher waited for the parent
locks, recognized a duplicate submission, and loaded those eleven receipts
from the final full-run handoff. Each new P3 matrix used five WM and five
CSF components from the synthetic fMRIPrep sidecars.

Real FSL 6.0.7.19 produced two P3 L1 fits and one P3 fixed effect. The
combined handoff contained two four-way matched L1 runs and one four-way
matched reward estimate. Submitting the same plan again revalidated all 14
receipts and recorded zero new fits. File counts, sizes, inodes and
modification and change times matched across all 1,948 parent work and
derivative files. The same checks passed on all 596 P3 derivative files
across the relaunch. The validation used a single worker, an initial
1 GiB worker estimate for the synthetic fixture, simulated AFNI measurements
and POSIX equivalents for the Linux launcher utilities on macOS. The
aggregate Git record for `d490aa9` labels these checks as tests.

## Overlapping P3 and the original handoff

The Mac test held both original locks throughout the independent P3
fits. Real FSL on the same synthetic images produced two L1 receipts
and one fixed-effect receipt before release. The combined handoff
appeared after release and contained one matched four-pipeline reward
estimate. A second launch reused all 14 receipts. The original work
and derivative file inventory and the P3 derivative inventory passed
the same comparisons across the relaunch.

Portable tests also withheld the parent's full-run record during
fitting, rejected a changed smoothing seal, and exercised a new matched
P3 subset during the join. Linux lock records and PID signals were
simulated for the queued-launch switch, including a parent finishing
during the switch. Tests covered Python builds missing either or both
process descriptor functions, simulated kernel failures and P3 already
preparing inputs. The macOS tests used the existing simulated AFNI and
launcher utilities and a 1 GiB initial worker estimate.

## File verification and aggregate coverage

The Mac test at `123626d` reused the synthetic parent from `8589238`.
Real FSL created two P3 L1 fits and one fixed effect. Their three
receipts included 27 stable metadata versions. Resume reused all 14
receipts, created no new fits and preserved the original and follow-up
derivative inventories. The same simulated AFNI environment and 1 GiB
initial worker estimate were used. The read-only coverage report
found one matched Combined Doors estimate for each comparison.
The provisional P0/P1 count agreed with its completed handoff.

Tests exercised changes with the original size and modification time,
file replacement, removal, changes while hashing, older receipts, and
new upstream evidence on the next pass. A simulated Linux process
tree exercised read-ahead limits and file selection. Read-ahead
counts alone cannot establish a change in completion time on Linux2.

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
