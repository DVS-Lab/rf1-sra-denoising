"""Deterministic, offline scientific pages, built exclusively from public aggregate cells."""
from __future__ import annotations

from base64 import b64encode
from html import escape

TITLES = {"p2-spatial": "Investigate the spatial distribution of P2 minus P0",
          "initial": "Consolidate the original three-pipeline reward analyses",
          "final": "Compare all four pipelines on matched reward observations"}
NAMES = dict(combineddoors="Combined Doors", sharedreward="Shared Reward", trust="Trust")
ROOT = "https://github.com/DVS-Lab/rf1-sra-denoising/blob/main/"
SUMMARY = """The three contrasts are win minus loss for Combined Doors, reward minus punishment for Shared Reward,
and reciprocation minus defection for Trust. The latter two sum the three original partner differences.
Magnitudes are in fitted COPE units. Compare pipelines within a measure.

P0 includes the common motion, FD, cosine and nonsteady-state regressors.
P1 adds six combined-mask aCompCor columns. P2 adds mean white matter and CSF.
P3 adds five WM-specific and five CSF-specific components. The event definitions, inputs and
AFNI target-6 smoothing remain fixed. The observed differences cannot establish which estimate is more valid."""


def methods(mode):
    return """# RF1 reward comparisons

""" + SUMMARY + """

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
"""


def subset(rows, **criteria):
    return [r for r in rows if all(r.get(k) == v for k,v in criteria.items())]


def spatial_text(t, task):
    s = subset(t["spatial"], measure=task)[0]
    signed = subset(t["sign"], measure=task, subset="same")
    signs = {r["sign"]: r for r in signed}
    g = {r["level"]:r for r in subset(t["global_change"], measure=task)}
    q = g["selected"]
    better = "offset" if s["rms_additive"] < s["rms_proportional"] else "proportional"
    comparison = (f"The {better} model has the smaller residual. "
                  if s["rms_additive"] != s["rms_proportional"] else "The two residuals are equal. ")
    text = (f"The mean shift was {s['change']:+.2f} COPE units "
            f"(participant bootstrap 95% CI {q['lower']:+.2f} to {q['upper']:+.2f}). "
            f"{s['negative']:.1%} of voxels and {q['negative']:.1%} of participant means were negative. "
            f"A constant shift accounts for {s['shift_share']:.1%} of the map’s mean squared change. ")
    if len(signs) == 2:
        a,b = signs["positive"]["change"], signs["negative"]["change"]
        text += (f"Mean changes were {a:+.2f} where P0 was positive and {b:+.2f} where P0 was negative. "
                 + ("Both moved downward, inconsistent with pure proportional shrinkage toward zero. "
                    if a < 0 and b < 0 else "Check the held-out splits below for sensitivity to sign selection. "))
    text += (comparison + f"Allowing both an offset and a scale leaves an RMS residual of {s['rms_affine']:.2f}. "
             f"In the matched multi-run subset the equal-L1 shift was {g['equal_l1']['change']:+.2f} "
             f"and the fixed-L2 shift was {g['fixed_l2']['change']:+.2f}.")
    return text


def summary(mode, tables):
    lines = ["# "+TITLES[mode], "", "[Download the self-contained report](report.html) and open it locally. "
             "[Methods](methods.md) · [Tables](tables/) · [Figures](figures/) · [Checksums](SHA256SUMS)", ""]
    for t, label in NAMES.items():
        lines += ["## "+label, "", spatial_text(tables, t), ""]
    lines += ["These are descriptive checks on the original P2 minus P0 results. Spatial centering "
              "does not replace the original inference. Additional permutation tests are deferred.", ""]
    if mode != "p2-spatial":
        lines += ["## Matched NAcc results", "", "| Sample | Measure | Pair | N | Change | 95% CI | Holm p |",
                  "|---|---|---|---:|---:|---:|---:|"]
        for r in tables["effects"]:
            lines.append(f"| {r['sample']} | {NAMES[r['measure']]} | {r['contrast']} | {r['n']} | "
                         f"{r['change']:.3f} | {r['lower']:.3f} to {r['upper']:.3f} | {r['holm_family']:.4g} |")
    return "\n".join(lines)+"\n"


STYLE = """
*{box-sizing:border-box}body{font:16px/1.55 system-ui;margin:0;background:#f5f6f9;color:#172e43}
header{background:#102337;color:white;padding:3rem max(4vw,calc(50% - 610px))}
header small{color:#92e5e0;font-weight:bold;letter-spacing:.17em}header a{color:#abebee}
h1{font:normal clamp(2rem,4.2vw,3.55rem)/1.09 Georgia;margin:.6em 0;max-width:22em}
h2{font:normal 2rem/1.2 Georgia;color:#0e606a;margin-top:2em;border-top:2px solid #3896a2;padding-top:.55em}
h3{font-size:1.25rem}main{max-width:1280px;margin:auto;padding:0 3vw 5rem}
p{max-width:86ch}a{color:#126776}img{width:100%;height:auto;display:block;border-radius:8px;margin:1.3em 0}
.scroll{max-height:65vh;overflow:auto;background:white;border:1px solid #dae3e7;border-radius:7px;margin:1em 0}
table{border-collapse:collapse;font:13px/1.4 system-ui;font-variant-numeric:tabular-nums;width:100%}
th,td{text-align:right;white-space:nowrap;padding:9px 12px}thead{background:#213d54;color:white;position:sticky;top:0}
tr:nth-child(even){background:#eef4f6}td:first-child,th:first-child{text-align:left}
details{margin:1em 0}summary{cursor:pointer;font-weight:600;color:#0f626b}figure{margin:0}
@media print{.scroll{max-height:none;overflow:visible}table{font-size:8px}td,th{padding:3px}figure{break-inside:avoid}}
"""


def html(mode, t, figures):
    link = ROOT+"reports/"+mode+"/"
    body = [f'<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" '
            f'content="width=device-width,initial-scale=1"><title>{TITLES[mode]}</title><style>{STYLE}</style>'
            '<header><small>RF1–SRA &nbsp; / &nbsp; REWARD ACTIVATION</small>'
            f'<h1>{TITLES[mode]}</h1><a href="{link}methods.md">Methods</a> &nbsp; '
            f'<a href="{link}tables">Full aggregate tables</a> &nbsp; <a href="#brain">Brain maps</a></header><main>']
    def p(text):
        body.append("<p>"+escape(text)+"</p>")
    def section(title):
        body.append("<h2>"+escape(title)+"</h2>")
    def image(name):
        src = b64encode(figures[name]).decode("ascii")
        body.append(f'<figure><img loading="lazy" alt="{name}" src="data:image/png;base64,{src}"></figure>')
    def table(rows, fields, label=None):
        if not rows:
            return
        if label:
            body.append("<details><summary>"+escape(label)+"</summary>")
        keys = fields.split()
        body.append('<div class="scroll"><table><thead><tr>'+''.join("<th>"+k.replace("_"," ")+"</th>"
                    for k in keys)+"</tr></thead><tbody>")
        for r in rows:
            def fmt(value):
                if value is None:
                    return "—"
                if isinstance(value,str):
                    return escape(NAMES.get(value,value))
                return str(value) if type(value) is int else f"{value:.5g}"
            body.append("<tr>"+''.join("<td>"+fmt(r.get(k))+"</td>" for k in keys)+"</tr>")
        body.append("</tbody></table></div>"+("</details>" if label else ""))
    section("Does P2 shift the whole reward map?")
    for key, name in NAMES.items():
        body.append("<h3>"+name+"</h3>")
        p(spatial_text(t,key))
    p("The search mask is the common usable part of the brain for that measure. "
      "A widespread negative difference can include a more negative response where the starting COPE was already negative.")
    if mode == "p2-spatial":
        image("spatial")
    table(t["spatial"], "measure p0 p2 change rms_raw rms_additive proportional_slope rms_proportional "
          "affine_intercept affine_slope rms_affine")
    p("The offset model fixes the slope at one. The proportional model fixes the intercept at zero. "
      "The affine fit estimates both. Smaller residual RMS means closer agreement. Residuals include sampling noise. "
      "The voxelwise fits describe this cohort. Spatially correlated voxels do not provide independent tests.")
    table(t["sign"], "measure subset sign voxels p0 p2 change negative closer_zero",
          "Positive and negative P0 voxels, including independent split-half sign selection")
    p("Each held-out row evaluates participants excluded from the sign definition. Negative and closer zero are fractions.")
    if mode == "p2-spatial":
        image("global")
    table(t["global_change"], "measure level n voxels change lower upper sd negative q10 q50 q90",
          "Participant means and multi-run weighting sensitivity")
    section("Checks on the fitted estimates")
    maximum = max(max(r["max_error"],r["cope_t_error"]) for r in t["reconstruction"])
    p(f"All nine signed stacks matched the reconstructed COPE differences. The largest absolute departure from "
      f"the observed paired t maps was {maximum:.3g}. The recorded memberships, direction, designs, masks and "
      "cluster results passed the audit. Shared upstream model errors remain possible.")
    table(t["reconstruction"],"measure contrast n voxels max_error rms_error cope_t_error","Independent t-map checks")
    p("The two P2 columns matched the original fMRIPrep tissue signals. These fitted-design correlations "
      "control common nuisance terms and other task directions. "
      "Conditional WM and CSF correlations also control the other tissue. Joint R² measures the fraction of "
      "residual reward-design variance shared with that block. Neither estimate identifies the origin of the shared variation.")
    temp = [r for r in t["temporal"] if r["diagnostic"] in
            ("task_joint_r2","wm_conditional","csf_conditional","wm_pca_r2","csf_pca_r2","wm_partial_r2","csf_partial_r2")]
    table([r for r in temp if r["pipeline"]=="P2"],"sample measure diagnostic runs n q25 median q75 median_absolute")
    table([r for r in temp if r["pipeline"]!="P2"],"sample measure pipeline diagnostic runs n q25 median q75",
          "PCA overlap with the tissue means and task direction")
    if mode != "p2-spatial":
        section("Which observations contribute?")
        p(SUMMARY)
        p("Original and matched four-way estimates are separate. The different runs column counts retained sets with changed "
          "constituents. Any and all count visits with at least one or all three measures. N counts people.")
        table(t["coverage"], "sample measure n visits sets runs l2_visits missing_sets different_runs extra_sets")
        for sample in (("original","four") if mode=="final" else ("original",)):
            section("Nucleus accumbens · "+("original sample" if sample=="original" else "four-way matched sample"))
            p("Positive values indicate larger responses under the first pipeline named. "
              "Original P1 tests use Holm across three measures. The P2 follow-up spans six tests. "
              "The four-way sample uses all 18 exploratory comparisons and a separate nine-test P3 adjustment.")
            image(sample+"-effects")
            def rows(name):
                return subset(t[name],sample=sample)
            table(rows("effects"), "measure contrast n visits reference_mean test_mean change lower upper sd_change dz p holm_family holm_p3")
            table(rows("effects"), "measure contrast left_change right_change full_n full_change l2_n l2_change",
                  "Hemispheres, complete coverage and L2-only estimates")
            body.append("<h3>Age slopes per decade</h3>")
            p("The signed slope tests how the paired difference varies with age. Each person has equal weight. "
              "Curves show supported ages only. A nonsignificant slope cannot establish equivalence.")
            image(sample+"-age")
            for models, label in ((("signed",),None), (("adjusted","baseline","l2","absolute"),"Sensitivity and absolute change"),
                                  (("pipeline",),"Pipeline-specific slopes")):
                table([r for r in rows("age") if r["model"] in models],
                      "measure contrast model n visits slope hc3_se lower upper p holm_family holm_p3",label)
            image(sample+"-pipeline")
            body.append("<h3>Individual differences</h3>")
            p("Pearson measures linear agreement and Spearman measures rank stability. A high correlation can coexist "
              "with a substantial shift in the mean. Cross-task estimates use common visits.")
            for name, label in (("stability",None),("cross_task","Change correlations between tasks")):
                table(rows(name), "measure "+("other " if label else "")+
                      "contrast n pearson pearson_low pearson_high spearman spearman_low spearman_high",label)
            body.append("<h3>Effect size, precision and anatomy</h3>")
            p("VARCOPE, Z and degrees of freedom summarize fitted voxel statistics. Residual variance is measured at L1. "
              "Excess change is regional minus cortical change on matched observations, in COPE units. "
              "A larger absolute shift does not establish anatomical specificity.")
            table([r for r in rows("regional") if r["level"]=="selected" and r["metric"]=="cope"],
                  "measure contrast region n change common_n region_change cortical_change excess_change", "Regional contrasts against cortex")
            table([r for r in rows("regional") if r["region"]=="nacc"],
                  "measure contrast level metric n reference_mean test_mean change","NAcc precision and weighting")
        section("Anatomical mask feasibility")
        table(t["masks"],"sample measure runs version candidates verified mapped gm errors")
        p("Counts progress from version 25.2.5 provenance to scratch candidates, native masks with matching signals, "
          "registered anatomical labels and usable GM estimates. Missing corroboration leaves overlap unresolved. "
          "The methods describe the required reconstruction inputs. No preprocessing was repeated.")
        table(t["anatomy"],"sample measure diagnostic n mean contrast age_n age_r change_r","Native mask diagnostics")
    body.append('<div id="brain"></div>')
    section("Original whole-brain evidence")
    p("MNI152NLin6Asym in mm, left on left, posterior on the left in sagittal views. "
      "Signed maps use blue for negative and orange for positive. Color endpoints are shared across comparable maps "
      "within each measure. Values beyond the endpoints saturate. Only the original nine comparisons have permutation inference.")
    table(t["brain"], "measure contrast n visits search largest min_pair min_nine hits_pair hits_nine")
    table([r for r in t["clusters"] if r["p_nine"]<=.05],
          "measure contrast voxels percent p_pair p_nine peak_t x_mm y_mm z_mm nacc_left nacc_right",
          "Clusters surviving spatial and nine-comparison correction")
    p("Percent refers to each actual search mask. Cluster evidence does not apply to every voxel within the cluster. "
      "NAcc overlap counts voxels and cannot establish regional specificity.")
    for key, label in NAMES.items():
        body.append("<h3>"+label+"</h3>")
        if mode == "p2-spatial":
            p("Centering subtracts each participant’s own spatial mean. These centered maps and affine residuals are "
              "descriptive. The original threshold and correction apply only to the corrected row.")
            image(key+"-shift")
            image(key+"-audit")
        else:
            for suffix in ("means","changes","inference","coverage"):
                image(key+"-"+suffix)
    section("Interpretation limits")
    p("Mean changes, rank stability and precision answer different questions. Neither a smaller COPE nor a smaller Z "
      "establishes removal of neural signal. A large cluster cannot identify a physiological mechanism or a preferred pipeline. "
      "Additional permutation work remains deferred.")
    body.append(f'<p><a href="{link}methods.md">Technical methods and limitations</a></p></main></html>')
    return "".join(body)
