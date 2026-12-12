# Private RF1 run inventory

`code/inventory.py` builds the union of observed BIDS and fMRIPrep keys.
It scans `sub-*/ses-*/func` across visits for Doors, Social Doors, Shared Reward
and Trust, retaining incomplete and derivative-only keys. It never manufactures
an expected second run or requires a baseline scan. The unique key is the
five-digit RF1 identifier, numeric visit, exact acquired task and numeric run.
Run labels with leading zeros join by integer value. Conflicting input
candidates stay in the inventory with an ambiguity flag.

Only the canonical events TSV for that key is behavior input. Empty
HeuDiConv magnitude and phase templates can include a header. Other noncanonical
event files require review. The image selector requires one non-echo,
volumetric `MNI152NLin6Asym` preprocessed magnitude BOLD and its matching
`desc-brain_mask`. It pairs the original confounds TSV and JSON by stem.
It checks the echo-2 BIDS header when available, and checks available BIDS
repetition times against the fMRIPrep header. A missing raw image is recorded
separately. Only the processed BOLD can enter smoothing.

## Approval

The reference implementation follows the Linux2 roster and run contracts in
[`participants.py`](https://github.com/DVS-Lab/rf1-sra-linux2/blob/53c2bf2f02b1e5dee693b44d4f40d594e47cb311/code/participants.py),
`audit_task_availability.py`, `refresh_task_handoff.py`,
`trust_analysis_handoff.py` and `measure_cohort_smoothness.py`. The task
repositories' manifest builders establish filename conventions. This project
uses no historical task-ready list.

* Require the live source-exclusions directory and a unique nonempty
  `bids/participants.tsv`. The directory takes precedence over all other
  inputs. Honor matching `Smith-SRA-*` identifiers, including suffixed folders.
  Keep blocked keys out of EV generation, nuisance preparation and all fits.
* Honor `code/task_availability_holds.tsv`. Read `qc/run_disposition.tsv` and
  `qc/run_disposition_reviews.tsv` when present. An additional reviewed
  table can be supplied via `RF1_RUN_DISPOSITIONS`. Use the upstream TSV
  fields `subject session task run decision reason evidence`. Only `include`,
  `exclude`, `review` and `unavailable` are recognized. An include cannot
  cancel a block from any source. Reject duplicate keys and malformed tables.
* The audited Linux2 checkout has additional binding instructions in
  `docs/open-decisions.md`, `docs/sharedreward-source-validity.md` and
  `docs/behavior-source-repairs.md`. For Trust or Shared Reward, read the
  settled baseline clauses privately on Linux2. Their keys apply only to the
  specified task and run. If the reviewed format changes, reconcile the
  upstream contract before launching. Pending discussions and historical
  tracker allegations do not create new exclusions.
* Verify the Trust export digests in `qc/trust_analysis/provenance.json`
  against `run_eligibility.tsv` and `source_exclusions.tsv`. For exported
  runs require structural pass, source clearance and the certified SHA-256
  of the live events file. The export covers a historical baseline migration.
  Newly acquired keys outside that export get an explicit flag and the same
  live approval and event checks as other runs. Absent follow-up certification
  in the baseline export causes no automatic exclusion.

Preflight and launch independently rebuild the input snapshot. Check the
private `inventory.tsv` for approvals, missing inputs, QC, scanner era,
technical issues, variant-specific eligibility and smoothing candidates.
A hold requires upstream review. Changing the input or governance state
requires preflight again.

## Demographics and imaging QC

The only baseline age source is the BIDS participant table. Its age is in
years at the baseline MRI, with year/month units parsed according to the
Linux2 participant helper. Baseline age can populate visit age only for
`ses-01`. Read available visit-specific `age` values from the participant's
BIDS sessions TSV keyed by `session_id`. A verified private visit-age table
specified with `RF1_VISIT_AGES` takes precedence and must have unique
`participant_id`, `session_id` pairs and an `age` column. Missing values
stay empty. No age is inferred from dates. Keep the optional recorded sex
field private.

Join `qc/run_qc.tsv` by the exact run key for mean FD, tSNR, coverage
percentage and their individual outlier flags. Keep the source measurements
unchanged. Neither flags nor missing demographic or QC values exclude a run.
Derive scanner era from BIDS magnitude sidecar `SoftwareVersions` and
`qc/scanner_era/run_metrics.tsv`. Conflicting or unavailable eras are
`unknown`. Retain selected numeric acquisition parameters and phase-encoding
direction. Prefer a run-specific fMRIPrep `GeneratedBy` version, with a
labeled dataset-description fallback. A dataset version is weaker evidence
for a particular scan when multiple releases coexist.

All identifiers, run-level decisions, demographics, acquisition metadata,
QC, task designs, logs and handoff tables remain outside Git.
