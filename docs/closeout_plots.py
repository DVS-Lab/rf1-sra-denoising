"""Headless renderer. The public job accepts only 3D group maps and closed aggregate tables."""
from __future__ import annotations

import json
from pathlib import Path
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.colors import LinearSegmentedColormap, Normalize
from matplotlib.lines import Line2D
import numpy as np
from PIL import Image

TASKS = dict(combineddoors="Combined Doors", sharedreward="Shared Reward", trust="Trust")
COLORS = ("#19798c", "#7060b1", "#c55529", "#ab376b", "#2162a7", "#846821")
ATLAS = ("#ffe162", "#47f1c0", "#cc92fe", "#fe87a4")
BG = "#0c1827"
INK = "#152944"
PAPER = "#fafbfc"
DIVERGE = LinearSegmentedColormap.from_list("signed", ["#53f0ff", "#2780d4", "#273c60", "#ab432f", "#ffcc59"])
plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 10, "axes.spines.right": False,
                     "axes.spines.top": False, "axes.edgecolor": "#b7c6d3", "axes.labelcolor": INK,
                     "xtick.color": "#53637a", "ytick.color": "#53637a", "text.color": INK,
                     "axes.titleweight": "bold", "figure.facecolor": PAPER, "axes.facecolor": PAPER})


def save(fig, path):
    fig.canvas.draw()
    img = Image.fromarray(np.asarray(fig.canvas.buffer_rgba())).convert("RGB")
    img.quantize(256, dither=0).save(path, format="PNG", optimize=True)
    plt.close(fig)


def axes(rows, cols, heading, subtitle, height=3.35):
    fig, axs = plt.subplots(rows, cols, squeeze=False, figsize=(14.8, rows*height+1.55), dpi=175)
    fig.subplots_adjust(left=.077, right=.968, top=1-1.15/fig.get_figheight(), bottom=.68/fig.get_figheight(),
                        wspace=.32, hspace=.58)
    fig.text(.042, .98, heading, size=17, weight="bold", va="top")
    fig.text(.042, 1-.51/fig.get_figheight(), subtitle, size=10, color="#475c72", va="top")
    return fig, axs


def slices(arrays):
    # RF1 and FSL T1 are axis-aligned. Sample 1 mm world coordinates to preserve aspect.
    for axis, steps in ((2, (-6, 3, 15, 33)), (1, (-18, 0, 11)), (0, (-11, 11, 25))):
        dims = [d for d in range(3) if d != axis]
        for step in steps:
            limits = [(-80, 80), (-112, 82), (-66, 87)]
            x, y = np.meshgrid(*(np.arange(*limits[d]) for d in dims))
            world = np.empty((*x.shape, 3))
            world[:, :, dims[0]] = x
            world[:, :, dims[1]] = y
            aff = arrays["grid"]
            coord = round((step-aff[axis, 3])/aff[axis, axis])*aff[axis, axis]+aff[axis, 3]
            world[:, :, axis] = coord

            def index(matrix, shape):
                ijk = np.rint((world - matrix[:3, 3])/np.diag(matrix)[:3]).astype(int)
                valid = np.all((ijk >= 0) & (ijk < np.array(shape)), axis=-1)
                return tuple(np.clip(ijk, 0, np.array(shape)-1).transpose(2, 0, 1)), valid
            ref, _ = index(arrays["standard"], arrays["t1"].shape)
            ijk, inside = index(aff, arrays["labels"].shape)
            labels = np.where(inside, arrays["labels"][ijk], 0)
            yield (f"{'xyz'[axis]} {coord:+.1f}", "P   A" if axis == 0 else "L   R",
                   arrays["t1"][ref], ijk, inside, labels)


def plate(path, arrays, title, unit, rows, limit, coverage=False):
    panels = list(slices(arrays))
    f = plt.figure(figsize=(16, 2.12+len(rows)*1.89), dpi=172, facecolor=BG)
    height = f.get_figheight()
    f.text(.03, 1-.23/height, title, color="white", va="top", fontsize=16, weight="bold")
    f.text(.03, 1-.65/height, unit, color="#ceddec", va="top", fontsize=10)
    gs = f.add_gridspec(len(rows), len(panels), top=1-1.24/height, bottom=.93/height,
                        left=.135, right=.982, wspace=.032, hspace=.04)
    scale = Normalize(0 if coverage else -limit, limit)
    cmap = plt.get_cmap("viridis") if coverage else DIVERGE
    for i, (label, volume, mask) in enumerate(rows):
        for j, (name, sides, underlay, ix, inside, roi) in enumerate(panels):
            ax = f.add_subplot(gs[i, j])
            ax.imshow(underlay, cmap="gray", vmin=0, vmax=float(arrays["brightness"]), origin="lower")
            keep = (mask[ix] > 0) & inside
            values = volume[ix]
            rgba = cmap(scale(values))
            rgba[..., 3] = keep * (.84 if coverage else .25 + .68*np.minimum(1, abs(values)/limit)**.45)
            ax.imshow(rgba, origin="lower", interpolation="nearest")
            if not coverage:
                for k, color in enumerate(ATLAS, 1):
                    if (roi == k).any():
                        ax.contour(roi == k, levels=[.5], colors=[color], linewidths=.82, origin=None)
            ax.axis("off")
            if i == 0:
                ax.set_title(name, color="#cee1ef", size=9, pad=5)
            if j == 0:
                ax.text(-.07, .5, label, color="white", transform=ax.transAxes, va="center", ha="right", size=9)
            for side, x in zip(sides.split(), (.055, .945)):
                ax.text(x, .04, side, transform=ax.transAxes, color="white", ha="center", size=7)
    f.colorbar(plt.cm.ScalarMappable(norm=scale, cmap=cmap), orientation="horizontal",
               cax=f.add_axes((.63, .48/height, .34, .15/height))).ax.tick_params(colors="white", labelsize=9)
    if not coverage:
        f.legend([Line2D([0], [0], color=k) for k in ATLAS], ["NAcc", "Caudate", "Putamen", "Pallidum"],
                 ncol=4, loc="lower left", bbox_to_anchor=(.03, .24/height), labelcolor="white", frameon=False,
                 fontsize=9)
    else:
        f.text(.04, .4/height, "Coverage fraction or exact binary search mask", color="white")
    save(f, path)


def scale(rows):
    # Same symmetric endpoint for all comparable rows of the same measure.
    return max(.001, max(float(np.percentile(abs(a[m]), 99)) for _, a, m in rows if m.any()))


def maps(output, task, a, tables, mode):
    title = TASKS[task]
    tests = [r for r in tables["brain"] if r["measure"] == task]
    n = tests[0]["n"]
    search = a["search"] > 0
    if mode == "p2-spatial":
        support = a["fixed_support"] > 0
        fixed_n = next(r["n"] for r in tables["global_change"] if r["measure"] == task and r["level"] == "fixed_l2")
        rows = [("P2 − P0", a["P2-P0"], search), ("Mean-centered", a["centered"], search),
                ("Affine residual", a["affine_residual"], search), (f"Equal L1\nN = {fixed_n}", a["equal_l1"], support),
                (f"Fixed L2\nN = {fixed_n}", a["fixed_l2"], support),
                ("L2 − equal L1", a["weighting"], support)]
        plate(output / (task + "-shift.png"), a, title + "   /   Spatial shift and residual structure",
              f"COPE units   ·   original N = {n}   ·   last three rows use matched multi-run visits   ·   MNI mm",
              rows, scale(rows))
        t = a["P2-P0_t"]
        corrected = a["P2-P0_corrected"]
        rows = [("Original paired t", t, search), ("Corrected t", corrected, corrected != 0),
                ("Centered t\nDiagnostic only", a["centered_t"], search)]
        plate(output / (task + "-audit.png"), a, title + "   /   P2 − P0   ·   paired t",
              f"N = {n}   ·   Original cluster extent at |t| ≥ 3.1, two sides and nine tests, α = .05   ·   MNI mm",
              rows, max(5., scale(rows)))
        return
    means, deltas, cover = [], [], []
    for label, prefix, keys in (("Original", "", ("P0", "P1", "P2")), ("Four-way", "four_", ("P0","P1","P2","P3"))):
        if prefix+"coverage" not in a:
            continue
        size = next(r["n"] for r in tables["coverage"] if r["sample"] == ("four" if prefix else "original")
                    and r["measure"] == task)
        coverage = a[prefix+"coverage"]/size
        cover.append((f"{label}\nN = {size}", coverage, coverage > 0))
        for i, k in enumerate(keys):
            means.append((f"{label}   {k}\nN = {size}", a[prefix+k], coverage == 1))
            for base in keys[:i]:
                pair = k+"-"+base
                deltas.append((f"{label}\n{pair}   N = {size}", a[prefix+pair], coverage == 1))
    cover.append(("Original search", search.astype(float), search))
    for suffix, heading, rows in (("means","Mean reward COPE",means), ("changes","Paired COPE change",deltas)):
        plate(output / f"{task}-{suffix}.png", a, title + "   /   " + heading,
              "Unthresholded   ·   common participant support within each sample   ·   MNI mm", rows, scale(rows))
    plate(output / f"{task}-coverage.png", a, title + "   /   Anatomical coverage", "Participant fraction   ·   MNI mm",
          cover, 1., True)
    rows = []
    for test in tests:
        pair = test["contrast"]
        corrected = a[pair+"_corrected"]
        rows += [(pair + "\nPaired t", a[pair+"_t"], search), (pair+"\nCorrected", corrected, corrected != 0)]
    plate(output / f"{task}-inference.png", a, title + "   /   Original whole-brain tests",
          f"N = {n}   ·   t maps and cluster extent at |t| ≥ 3.1, two sides and nine tests, α = .05   ·   MNI mm",
          rows, max(5., scale(rows)))


def spatial_plots(output, inputs, tables):
    fig, axs = axes(3, 3, "How does P2 change the spatial pattern?",
                     "Each point represents a voxel in the original search mask. Color indicates log density. "
                     "The diagonal marks equality. Orange shows the affine fit.")
    for i, task in enumerate(TASKS):
        r = next(z for z in tables["spatial"] if z["measure"] == task)
        with np.load(inputs / (task+".npz")) as a:
            mask = a["search"] > 0
            x, y = a["P0"][mask], a["P2"][mask]
            d = a["P2-P0"][mask]
            centered = a["centered"][mask]
        ax = axs[i, 0]
        bounds = np.array([min(x.min(), y.min()), max(x.max(), y.max())])
        ax.hexbin(x, y, gridsize=60, bins="log", mincnt=1, linewidths=0, cmap="viridis")
        ax.plot(bounds, bounds, "--", color=INK, lw=1)
        ax.plot(bounds, r["affine_intercept"]+r["affine_slope"]*bounds, color=COLORS[2], lw=1.6)
        ax.set(xlim=bounds, ylim=bounds, xlabel="P0 mean COPE", ylabel="P2 mean COPE")
        ax.set_title(TASKS[task] + f"    /    {len(x):,} voxels", loc="left", fontsize=11)
        ax = axs[i, 1]
        bins = np.histogram_bin_edges(np.r_[d, centered], bins=66)
        for vals, k, name in ((centered, 0, "Centered"), (d, 2, "Original")):
            ax.hist(vals, bins=bins, histtype="stepfilled", color=COLORS[k], alpha=.56, label=name)
        ax.axvline(0, color=INK, lw=1)
        ax.legend(frameon=False, fontsize=8)
        ax.set(xlabel="P2 − P0, COPE units", ylabel="Voxels")
        ax.set_title(f"{100*r['negative']:.1f}% of changes negative", fontsize=11)
        ax = axs[i, 2]
        colors = (COLORS[1], COLORS[2])
        bins = np.histogram_bin_edges(d, bins=55)
        for label, color, keep in zip(("P0 < 0","P0 > 0"), colors, (x < 0,x > 0)):
            if keep.any():
                ax.hist(d[keep], bins=bins, weights=np.full(keep.sum(),100./keep.sum()),
                        histtype="step", label=label, color=color, linewidth=1.6)
        ax.axvline(0, color=INK, lw=1)
        ax.legend(frameon=False, fontsize=8)
        ax.set(xlabel="P2 − P0, COPE units", ylabel="Within sign (%)")
        ax.set_title("Change by starting sign", fontsize=11)
    save(fig, output / "spatial.png")
    fig, axs = axes(1, 3, "Search-mask means across participants",
                    "Dot and thick line show the mean and its bootstrap 95% interval. Thin line spans the 10th–90th percentiles.")
    for ax, (task, name) in zip(axs[0], TASKS.items()):
        rows = [r for r in tables["global_change"] if r["measure"] == task]
        ax.axvline(0, color="#9daebc", lw=1)
        for j, r in enumerate(rows):
            for thickness, fields in ((1.4, ("q10","q90")), (6,("lower","upper"))):
                ax.plot([r[f] for f in fields], [j,j], color=COLORS[j], lw=thickness, solid_capstyle="round")
            ax.scatter(r["change"], j, color=INK, s=32, zorder=3)
        ax.set(yticks=range(4), yticklabels=["Primary","Equal L1","Fixed L2","L2 − L1"], ylim=(3.6,-.6),
               xlabel="P2 − P0, COPE units")
        ax.set_title(name)
    save(fig, output / "global.png")


def aggregate_plots(output, tables, sample):
    effects = [r for r in tables["effects"] if r["sample"] == sample]
    pairs = list(dict.fromkeys(r["contrast"] for r in effects))
    title = "Original" if sample == "original" else "Four-way"
    fig, axes_ = axes(3, 3, title + "   /   Bilateral nucleus accumbens",
                     "Top row shows paired means and bootstrap 95% intervals. Other rows show participant medians, "
                     "interquartile ranges and 10th–90th percentiles.", 2.65)
    for i, t in enumerate(TASKS):
        for j, key in enumerate(("effects", "signed", "absolute")):
            ax = axes_[j, i]
            ax.axvline(0, color="#a0aeb6", lw=1)
            for k, pair in enumerate(pairs):
                row = next(r for r in tables["effects" if j == 0 else "stability"]
                           if r["sample"] == sample and r["measure"] == t and r["contrast"] == pair)
                if j:
                    ax.plot([row[key+"10"], row[key+"90"]], [k,k], color=COLORS[k])
                names = ("lower", "change", "upper") if not j else (key+"25",key+"50",key+"75")
                l, m, h = [row[n] for n in names]
                ax.plot([l,h],[k,k],color=COLORS[k],lw=5)
                ax.scatter(m,k,s=20,color=INK,zorder=3)
            ax.set(yticks=range(len(pairs)), yticklabels=pairs, ylim=(len(pairs)-.5,-.5),
                   xlabel=["Mean change", "Signed change","Absolute change"][j])
            if not j:
                ax.set_title(TASKS[t] + f"   /   N = {row['n']}")
    save(fig, output / (sample+"-effects.png"))
    for label, models, keys in (("age", ("signed", "absolute"), pairs),
                                ("pipeline", ("pipeline",), [f"P{i}" for i in range(3 + (sample=="four"))])):
        fig, axs = axes(len(keys), 3, title + "   /   " + ("Age and paired change" if label == "age"
                          else "Age and pipeline-specific reward response"),
                          "HC3 pointwise 95% intervals. Teal shows signed COPE. Orange shows absolute paired change. "
                          "Only supported age ranges are shown." if label == "age" else
                          "Fitted bilateral mean COPE with pointwise HC3 95% intervals. Age in years.", 2.22)
        for j, task in enumerate(TASKS):
            limits = []
            for i, key in enumerate(keys):
                ax = axs[i, j]
                for idx, model in enumerate(models):
                    series = [r for r in tables["curves"] if (r["measure"], r["sample"], r["contrast"],r["model"])
                              == (task, sample, key, model)]
                    if not series:
                        continue
                    x, y, lo, hi = [[r[f] for r in series] for f in ("grid_year","fit","lower","upper")]
                    color = COLORS[idx*2 if label == "age" else i]
                    ax.plot(x, y, color=color)
                    ax.fill_between(x, lo, hi, color=color, alpha=.16)
                    limits.extend(lo+hi)
                if not i:
                    ax.set_title(TASKS[task])
                ax.set_ylabel(key)
                if i == len(keys)-1:
                    ax.set_xlabel("Age in years")
            if limits:
                pad = max(1., np.ptp(limits)*.06)
                for ax in axs[:, j]:
                    ax.set_ylim(min(limits)-pad, max(limits)+pad)
                    if min(limits) <= 0 <= max(limits):
                        ax.axhline(0, color="#a0aeb6", lw=.8)
        save(fig, output / f"{sample}-{label}.png")


def private(directory):
    # This separate process has no path into the public rendering interface.
    for task in TASKS:
        pairs = json.loads((directory/("private-"+task+".json")).read_text())
        fig, axs = axes(len(pairs), 3, TASKS[task]+"   /   Private participant plots",
                        "Equal weights per person. Shading shows pointwise HC3 95% intervals.", 3)
        for i, (label, entry) in enumerate(pairs.items()):
            a, b = label.split("-")
            xy = np.asarray(entry["xy"])
            ax = axs[i,0]
            ax.scatter(*xy.T, s=9, alpha=.45)
            lim = [xy.min(), xy.max()]
            ax.plot(lim,lim,color=INK)
            ax.set(xlabel=b, ylabel=a, xlim=lim, ylim=lim)
            if entry["model"]:
                age, y, beta, cov = map(np.asarray,entry["model"])
                xx = np.linspace(age.min(), age.max())
                x = np.column_stack((np.ones(len(xx)), (xx-age.mean())/10))
                ci = 1.96*np.sqrt(np.diag(x@cov@x.T))
                ax = axs[i,1]
                ax.scatter(age, y, s=8, alpha=.38)
                ax.plot(xx, x@beta, color=COLORS[2])
                ax.fill_between(xx, x@beta-ci, x@beta+ci, color=COLORS[2], alpha=.2)
                ax.set(xlabel="Age in years", ylabel=label)
            diff = np.diff(xy, axis=1).ravel()
            axs[i,2].hist(diff, bins=35, alpha=.7)
            axs[i,2].hist(abs(diff), bins=25, alpha=.5)
            axs[i,2].set(xlabel=label+"   /   signed and absolute", ylabel="Participants")
        save(fig, directory / ("private-"+task+".png"))


def trust_coverage(source, output):
    with np.load(source, allow_pickle=False) as bundle:
        a = dict(bundle)
    rows, means = [], []
    for sample, label, count in (("original", "Original", 3), ("four", "Four-way", 4)):
        for phase in ("before", "after"):
            mask = a[sample+"_"+phase]
            rows.append((label+"\n"+phase, mask.astype(float), mask))
        for i in range(count):
            means.append((f"{label}   P{i}", a[f"{sample}_P{i}"], mask))
    plate(output/"coverage.png", a, "Trust   /   Complete coverage before and after review",
          "Yellow shows voxels covered by every participant   ·   descriptive masks   ·   MNI mm",
          rows, 1., True)
    plate(output/"means.png", a, "Trust   /   Mean reward COPE after review",
          "Reciprocation minus defection   ·   unthresholded   ·   common scale   ·   MNI mm",
          means, scale(means))


if __name__ == "__main__":
    mode, source, output = sys.argv[1:]
    source, output = Path(source), Path(output)
    if mode == "private":
        private(source)
    elif mode == "trust-coverage":
        trust_coverage(source, output)
    else:
        tables = json.loads((source/"tables.json").read_text())
        for task in TASKS:
            with np.load(source / (task+".npz"), allow_pickle=False) as f:
                maps(output, task, dict(f), tables, mode)
        if mode == "p2-spatial":
            spatial_plots(output, source, tables)
        else:
            for sample in ("original", "four") if mode == "final" else ("original",):
                aggregate_plots(output, tables, sample)
