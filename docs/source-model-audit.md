# Source models and validation

The scope is input preparation, activation L1, within-visit fixed effects and
technical validation. The designs retain non-primary task contrasts for
provenance. No partner, social-context or group analyses are launched.

## Pinned references

| Reference at development | Material used |
|---|---|
| [rf1-sra-linux2](https://github.com/DVS-Lab/rf1-sra-linux2/tree/53c2bf2f02b1e5dee693b44d4f40d594e47cb311) | Canonical BIDS event semantics from `code/convert_behavior.py` and `code/trust_analysis_handoff.py`. The workflow reads only existing event TSVs. See the [nuisance audit](confound-specification.md) and [smoothing specification](smoothing-specification.md) for upstream provenance. |
| [rf1-sra-socdoors](https://github.com/DVS-Lab/rf1-sra-socdoors/tree/5e4d837128cd4f57810ef705b4454ca12edde3eb) | Model-1 activation L1 templates for both tasks and the Social Doors L2 template. Adapted `code/gen3colfiles.sh`, `code/L1stats.sh` and `code/L2stats.sh` behavior, including the AFNI target-6 branch. `code/check_afni6_input.py` defines the upstream receipt precedent. |
| [rf1-sra-sharedreward](https://github.com/DVS-Lab/rf1-sra-sharedreward/tree/ea0344298fa3b6d269d896c72ba105c1254bfa87) | Model-1 activation L1 and L2 templates, `templates/CONTRAST_CROSSWALK.tsv`, `code/gen3colfiles.sh`, `code/L1stats.sh`, `code/L2stats.sh`, `code/phase_resolved_activation.py`, `docs/PHASE_RESOLVED_PRODUCTION.md` and `docs/SMOOTHING_HARMONIZATION.md`. |
| [rf1-sra-trust](https://github.com/DVS-Lab/rf1-sra-trust/tree/bc731ddd143eea8737f42c22e7e334f5a9dc5532) | Model-1 activation L1 and L2 templates, `templates/README.md`, `code/BIDSto3col.sh`, `code/gen3colfiles.sh`, `code/L1stats.sh`, `code/L2stats.sh`, `code/audit_outputs.py` and synthetic conversion tests. |

The task repositories use the same MIT notice, preserved in
[templates/LICENSE](../templates/LICENSE). Their three-column conversion
follows T. Nichols' BIDSto3col convention. The Python implementation reads
the BIDS fields directly. The task repositories' project configuration,
manifest builders, batch runners, logged wrappers and tests informed the
entry points. No historical subject list, batch selection, raw logs or
imaging files are distributed with this project. Linux2 preflight records
the actual checkout revisions separately.

## Task model contract

The [crosswalk](contrast-crosswalk.tsv) records EV labels in design order.
Every original-mode vector and name equals its real-mode counterpart. The
primary checks are independent of the crosswalk generator.

| Acquired task | EVs | L1 COPEs | Reward contrast | Ordered coefficients |
|---|---:|---:|---|---|
| Doors | 4 | 4 | 4 · win-loss | `1,-1,0,0` |
| Social Doors | 4 | 4 | 4 · win-loss | `1,-1,0,0` |
| Shared Reward | 14 | 34 | 10 · rew-pun | `-1,1,-1,1,-1,1,0,0,0,0,0,0,0,0` |
| Trust | 10 | 18 | 10 · rec-def | `0,0,0,-1,1,-1,1,-1,1,0` |

Both partner tasks preserve **sums of three differences** with no
division by three. Comparing unscaled magnitudes across paradigms would
confound task and contrast scaling.

- Doors models win, loss, decision and optional `decision-missed` in that
  order. Missing decision, win or loss marks the model unavailable.
- Shared Reward uses RF1 phase timings. Slots 1–6 alternate punishment and
  reward for computer, friend and stranger. Slots 7–9 are the three neutral
  outcomes. Slots 10 and 11 are missed decision and missed outcome. The
  last three decisions are friend, stranger and computer. Only slots 7–11
  can be empty.
- Trust uses three partner choices, three defect/reciprocate pairs and
  optional `missed_trial`. The nine substantive categories are required.
  Zero investment remains a choice. Only actual outcome rows supply
  feedback. Where the BIDS trial fields exist, feedback after a miss or a
  zero investment, absent positive-choice feedback and mismatched outcome
  labels fail validation. The scheduled outcome never supplies an EV.

Timings use the recorded onset and duration in seconds, unit amplitude,
no onset shift and no event synthesis. An absent optional EV has an empty
file and shape 10. A populated EV has shape 3. Required categories cannot
be replaced by empty regressors.

## Template adaptations and checks

The seven FSFs under `templates/` come from the corresponding
`L{1,2}_task-*_model-1_type-act.fsf` files. The original Social Doors L2
file is named `combineddoors` here. Rendering binds run-specific paths,
volume count and actual BOLD TR. Doors and Trust originally stored the
nominal 1.615 s TR as a literal. Shared Reward already bound it dynamically.
The inactive standard reference uses the current FSL installation.
Each FSF has zero additional spatial smoothing. Each L1 retains the
original double-gamma convolution, disabled temporal derivatives,
disabled high-pass, low-pass and per-EV temporal filters, disabled
motion correction and additional normalization, original brain
extraction, FILM prewhitening and simultaneous confound EVs. The inactive
high-pass period remains 100 s for Doors and Trust and 200 s for Shared Reward.

The workflow checks the actual fitted FSF and design files. It verifies
all fitted names, dimensions, coefficients including nuisance zeros,
task-column support, demeaned nuisance values, rank and estimability by
row-space projection. It records FILM's residual DOF separately from rank.
Shared Reward COPEs 7–9 and 20–22 retain their upstream neutral exceptions.
Only a pure neutral row whose explicitly empty EV also has a zero design
column may be zeroed in `design.con`. Mixed neutral weights must still
match. Neutral-weighted maps require presence and correct geometry but
are outside the substantive estimability and variance checks.

The other COPE, VARCOPE and Z maps must match the run grid and be finite
in the analysis mask. Each variance map must be nonnegative with positive
support. L1 also requires valid residual variance and preserves any FILM
`stats/res4d.nii.gz`. Those residuals reflect the fitted FEAT preprocessing
and GLM, including temporal whitening. They are unsuitable as interchangeable
raw time series. No separate residual-generation pass is run.

## Fixed effects and output mapping

All three L2 templates retain FEAT-directory input mode, `mixed_yn=3`,
one column of ones, one group and a unit mean contrast. The L1
registration links use FSL's identity transform on the existing MNI grid.
The first Social Doors input precedes Doors. Both tasks are required.
Partner tasks use run order and retain one-run estimates as explicitly
labeled L1 passthroughs. With more than two available parents, the renderer
extends the same all-ones design. Every fitted set uses a separate output
path. Membership and parent references are checked per visit and pipeline.

Only the primary source COPE is enabled in each L2. GFEAT therefore
retains `cope4.feat` or `cope10.feat`, respectively. The result inside
either child is `stats/cope1.nii.gz` with corresponding VARCOPE and Z.
The audit checks the actual child, fitted matrices, intersected masks,
ordered input COPEs, VARCOPEs and DOFs and the inverse-variance-weighted
result on common positive-variance voxels. The required
`stats/tdof_t1.nii.gz` supplies the contrast DOF map. The optional
scalar `stats/dof` describes the fixed-effect design. Neither is a count of
independent participants.

## Synthetic exercise

`make test` uses synthetic fixtures without requiring AFNI or FSL. With a
local FSL shell backend, `python tests/smoke_models_fsl.py` exercises
eight `feat_model` designs, six synthetic FEAT fits and three fixed-effect
GFEAT fits. The script creates a small random phantom in a new private
directory under `work/`. The phantom bypasses spatial preprocessing and
contains no participant data. This checks FSL behavior independently of the
required Linux2 pilot with actual canonical data.
