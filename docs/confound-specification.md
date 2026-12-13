# Nuisance design and historical audit

## What the source code establishes

Audited at [DVS-Lab/rf1-sra-linux2, 53c2bf2](https://github.com/DVS-Lab/rf1-sra-linux2/tree/53c2bf2f02b1e5dee693b44d4f40d594e47cb311).
The historical selectors below all put the available tissue columns first,
then rigid-body translation and rotation in x/y/z order, framewise displacement,
all `cosine*` columns in TSV order, then all `non_steady_state*` columns
in TSV order. They fill missing base values with zero. The headerless FSL
files contain the original units without an additional scaling step.

| Historical source | Literal aCompCor policy |
| --- | --- |
| `code/genTedanaConfounds.py`, base selection only | Request `a_comp_cor_00` through `a_comp_cor_05`. Keep requested columns present in the source. |
| `code/run_no_tedana_l1.py` | Require all six and all motion/FD columns. |
| `code/finish_no_tedana.py` | Require component 00 plus motion/FD. Keep the available subset of the six. |

The canonical activation templates turn on confound EVs and disable the
additional temporal high-pass and low-pass filters. The model fits nuisance
and task columns together. See [the model audit](source-model-audit.md)
for the task EVs and contrasts. No separate regression, movement expansion,
new censoring, global signal, DVARS or ICA regressors enter these models.

## Current selection

The sole fitting inputs for nuisance construction are the original fMRIPrep
TSV and JSON. [The four configurations](../config/pipelines.json) declare
the tissue portion. `code/MakeConfounds.py` uses the same common-column order
and zero-fill rule for every variant. Missing required motion or FD, entirely
unobserved common series, ragged rows, invalid numeric data in the common
block, nonfinite values after filling or a BOLD length mismatch stop the run.
Tissue signals must be finite, observed throughout and nonconstant. Explicit
metadata indicating a discarded component or a different method invalidates
that component. Tissue-specific problems affect only the corresponding
conditions.

| ID | Columns before the shared block |
| --- | --- |
| `P0-noacompcor` | None |
| `P1-acompcor6` | Exactly `a_comp_cor_00` through `a_comp_cor_05`, in numeric order. Never substitute other components. |
| `P2-wmcsf` | `white_matter`, `csf` |
| `P3-acompcor10` | First five valid WM-specific components then first five valid CSF-specific components, ordered by numeric aCompCor index within each mask. |

For P3, fMRIPrep 25.2.5 writes WM components under `w_comp_cor_*` and CSF
components under `c_comp_cor_*`. The selector checks the JSON mask for each
column. It also supports an earlier layout with anatomy-labeled
`a_comp_cor_*` columns. Each tissue contributes five valid components from
one naming scheme, with preference for its tissue-specific prefix.
[fMRIPrep component naming](https://github.com/nipreps/fmriprep/blob/25.2.5/fmriprep/interfaces/confounds.py#L272-L279)

An unreadable JSON structure or missing JSON prevents P3. Literal selection
still works from the TSV. Combined masks and unknown masks cannot fill a P3
slot. P3 implements the requested anatomical component-selection strategy
only. Its eligibility is independent of the literal-six rule.

Private files named by pipeline ID in each run's `inputs` directory contain
a headerless TSV and a JSON sidecar with exact columns, common zero-fill
counts, source and matrix hashes, available selected-component metadata and
per-mask explained variance where computable. The exporter reads each matrix
back and compares the common numeric block exactly. Binary64 common-column
digests permit direct comparison across variants. A separate fitted-design
check tests how FEAT used the submitted nuisance columns.

## Evidence to review on Linux2

The preflight `plan.json` includes each prepared row's `nuisance.audit`.
The audit records requested, present and valid literal components, their
ordering and source TSV positions, anatomical labels, retention, singular
values, explained variance and cumulative variance when supplied. Selected
variance fractions are summed separately within known mask decompositions
only. Missing or inconsistent values remain unresolved. Inspect the source
cumulative fractions for the original PCA order, especially if components
were skipped. A run with fewer than six literal columns is counted separately
from runs with present but unusable columns.

For approved runs the audit checks the documented fMRIPrep portion of old
nuisance matrices in the upstream FSL confounds tree and previous
`work/no-tedana-*/confounds` folders. It also reads task-local model-1
activation FEAT designs under `derivatives/fsl*`. It matches the common
motion/FD, cosine and steady-state sequence numerically, then uniquely
identifies the preceding literal components against current fMRIPrep values.
A matrix match alone does not establish fitted inclusion. A separate
`verified_design` requires a linked matrix and matching columns after the
task EVs in `design.mat`, allowing demeaning, positive rescaling and
text precision. Unresolved links, unavailable fits and numerical mismatches
are evidence gaps. No historical matrix supplies data for a new fit.

The private `confound-audit.json` summarizes audited runs, masks, historical
matrix and design evidence, and counts stratified by task, session, scanner
era and available fMRIPrep version. Historical designs can outnumber runs.
Inspect `inventory.tsv` for failures outside the audit denominator. Synthetic
tests establish the selection and matching behavior. Only the Linux2 audit
can establish real component availability, mask composition or frequencies.
