# RF1 reward comparisons

The three contrasts are win minus loss for Combined Doors, reward minus punishment for Shared Reward,
and reciprocation minus defection for Trust. The latter two sum the three original partner differences.
Magnitudes are in fitted COPE units. Compare pipelines within a measure.

P0 includes the common motion, FD, cosine and nonsteady-state regressors.
P1 adds six combined-mask aCompCor columns. P2 adds mean white matter and CSF.
P3 adds five WM-specific and five CSF-specific components. The event definitions, inputs and
AFNI target-6 smoothing remain fixed. The observed differences cannot establish which estimate is more valid.

## Spatial audit

The original family uses the previously verified FSL randomise outputs, including both signs,
10,000 distinct sign assignments, maximum cluster extent at |t| ≥ 3.1 and Bonferroni across
nine tests. A cluster-level result does not localize the effect to every voxel.
The numerator for extent percentage is the cluster size. Its denominator is the actual
searched mask, with complete participant support and varying differences for all three tests.
No new permutation tests were run. P3 permutation inference remains deferred.

At each voxel, average valid visits per participant, then participants equally. Compare
each reconstructed positive stack with the saved 32-bit signed participant differences in
original order, including zero outside the search. Independently compute mean divided by
sample SD over square root of N using double precision, from the stack and from the COPEs.
Check mask, contrast, design, numerical t agreement, null maxima, cluster direction, extent,
coordinates and NAcc overlap. Exact agreement on these checks cannot rule out upstream or
shared model problems.

Fit P2 = P0 + a, P2 = b P0 and P2 = a + b P0 over equally weighted searched voxels.
Compare residual RMS in COPE units. The shift share is squared mean change divided by mean
squared change. A residual after the affine fit can reflect noise as well as heterogeneity.
The change-on-midpoint slope helps expose coupling to the baseline. The same-sample sign split
can exaggerate regression toward zero. In the held-out rows, define sign on the opposite
random half of participants with fixed seed 7041. Spatial summaries are descriptive.
There are no independent-voxel significance tests.

Subtract each participant's own mean difference over this same mask before the centered
mean and t displays. These are diagnostics only. The original statistics and correction stand.
Mean-shift intervals use 10,000 participant bootstrap draws. For multi-run visits compare
the actual fixed-effects change with an equal-weight mean of matched L1 changes on common
support. Report L2 minus equal L1 on that subset, using voxels represented for every retained
participant. This sensitivity captures departures from simple averaging, including weighting.
It cannot attribute the whole departure uniquely to weights.

## Temporal diagnostics

Check fitted task columns, the primary contrast and the exported demeaned nuisance columns.
Rotate the task design to the normalized reward vector and its orthogonal complement.
Residualize the reward direction and each tissue block against the complement, intercept
and common nuisance terms. The joint R² reports their shared variation. WM and CSF
conditional correlations additionally remove the other tissue. Numbered EV correlations
control the other original task EVs and other tissue. The design diagnostics precede FILM
prewhitening. Summaries are run medians, interquartile ranges and median absolute correlations.
PCA R² uses the whole selected block to predict a centered mean signal. Partial PCA R² first
projects out the same controls. Component signs are arbitrary. These diagnostics describe
overlap in regressors and cannot identify physiology or neural signal loss.

## NAcc, precision and age

Harvard–Oxford subcortical maximum probability at 25%, 1 mm, sampled at RF1 voxel centers.
Equal hemisphere means, at least 80% coverage in each hemisphere. Average matched visits
within each person. Keep original P0/P1 and P2 estimates separate from the all-four intersection.
Report full ROI coverage and fixed-effects-only subsets. Two-sided participant sign flips
use 99,999 random flips plus the observed result, or exact signs for up to 16 people.
Use the original 25,000 participant bootstrap draws for the mean and sample SD for d_z.
Within each outcome/model, Holm adjustment spans the original three P1 tests, the separate
six P2 follow-ups or all 18 exploratory matched tests. Also report Holm across three tasks
per comparison and across the nine matched P3 additions. Pipeline-specific age slopes form
one family per sample. Sensitivity models have their own families. No claim across families.

Age is verified visit age, allowing baseline age only at visit one. Fit OLS per decade
with HC3 standard errors and normal 95% limits. Use equal person averages of age and
outcome across qualifying visits. Absolute-change models take the absolute visit change
before averaging. Adjusted sensitivity uses complete visits, mean constituent pre-denoising
FD and indicators for scanner era and sex, averaged within person. Constant categories drop.
Insufficient samples, singular fits and unavailable covariates give blank estimates.
Public curves use a fixed two-year grid with at least ten people within five years.
Nonsignificance cannot establish equivalence.

Pearson and tied-rank Spearman intervals resample people 2,000 times and rerank each draw.
Cross-task correlations require identical sessions within person. Distribution percentiles use
person means. No ratios to individual baseline COPEs. Regional summaries are descriptive,
with 80% bilateral coverage per side except 50% for the broad cerebral cortex reference.
Excess change compares each region to cortex on the same eligible visits. VARCOPE, Z and
DOF are averages of voxelwise statistics. L1 residual variance and L1 residual DOF complement
the selected fit's DOF, including the local effective DOF for fixed effects. No independent
variance sum is used to test paired changes. A lower Z alone cannot identify signal attenuation.

## Mask provenance

The [RF1 wrapper](https://github.com/DVS-Lab/rf1-sra-linux2/blob/53c2bf2f02b1e5dee693b44d4f40d594e47cb311/code/fmriprep.sh)
mounted participant scratch as the work directory. Look there for the three final binary
mapflow outputs, requiring the right workflow entities, 25.2.5 provenance, matching saved
WM and CSF series and a common native grid. An unverified candidate is insufficient.
Missing scratch, removed intermediates or absent corroborating signals leave availability
unresolved. The search does not cover backups or other users' private scratch.

For retained masks, volume uses the native affine determinant. For anatomy, use the unique
inverse MNI152NLin6Asym normalization and inverse BOLD-reference-to-T1w registration in
ANTs with nearest labels. GM uses linear interpolation of a genuine T1w probability map
when available. Native overlap is in voxels and ROI fraction. Distance is minimum center-to-center
distance in mm to the six-neighbor ROI boundary. GM fraction is an estimated proxy. Age and
signed-change correlations average complete runs and matched visits before correlating people.
No regional or mask significance tests.

If masks are gone, reconstruction would require the original segmentations, FreeSurfer route,
BOLD reference, brain mask, alignment and versioned workflow. The
[25.2.5 implementation](https://github.com/nipreps/fmriprep/blob/25.2.5/fmriprep/utils/confounds.py)
dilates the GM exclusion for WM and combined masks and handles CSF separately.
The [confound workflow](https://github.com/nipreps/fmriprep/blob/25.2.5/fmriprep/workflows/bold/confounds.py)
projects into BOLD, applies the brain mask and binarizes at 0.99 before extracting
signals and components. A reconstruction would need agreement with the original time series.
No masks were rebuilt. Standard-space tissue probability maps cannot substitute for those masks.

[Workflow and validation](../../docs/closeout.md) · [Primary comparisons](../p01-group.html) ·
[Original inference](../randomise/README.md) · [P2 ROI results](../p2-nacc/README.md)
