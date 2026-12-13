"""Check FSL cluster extent and combine synchronized positive/negative sign flips."""
from __future__ import annotations

from itertools import product

import nibabel as nib
import numpy as np

import common
import p01_group as group
from p01_group import require

THRESHOLD = 3.1
SEEDS = (4401, 4402, 4403)
BATCH = 3334  # FSL puts the observed assignment first in every batch.
PAIRS = {"P1-P0": (1, 0), "P2-P0": (2, 0), "P2-P1": (2, 1)}
SIDES = ("positive", "negative")
FAMILY = len(group.TASKS) * len(PAIRS)
ALPHA = .05


def permutations():
    return 1 + len(SEEDS) * (BATCH - 1)


def command(binary, inputs, pair, side, seed):
    return [str(binary), "-i", str(inputs / f"{pair}_{side}.nii"),
            "-m", str(inputs / "mask.nii.gz"), "-o", "fit", "-1",
            "-c", str(THRESHOLD), "-n", str(BATCH), f"--seed={seed}", "-R", "-N", "-P"]


def image(path):
    img = nib.load(path)
    require(img.shape == group.GRID and np.allclose(img.affine, group.AFFINE, rtol=0, atol=1e-4),
            f"Unexpected group grid in {path.name}")
    data = img.get_fdata(dtype=np.float32)
    require(np.isfinite(data).all(), f"Nonfinite values in {path.name}")
    return data


def probabilities(maxima, extent):
    """Inclusive upper tail, with the observed maximum already in the vector."""
    smaller = np.searchsorted(np.sort(maxima), extent, side="left")
    return (len(maxima) - smaller) / len(maxima)


def read_fit(path, mask):
    t = image(path / "fit_tstat1.nii.gz")
    extent = image(path / "fit_clustere_tstat1.nii.gz")
    corr = image(path / "fit_clustere_corrp_tstat1.nii.gz")
    null = np.loadtxt(path / "fit_clustere_corrp_tstat1.txt")
    require(null.shape == (BATCH,) and np.isfinite(null).all()
            and (null >= 0).all() and (null <= mask.sum()).all()
            and np.array_equal(null, np.rint(null)) and null[0] == extent.max(),
            "Invalid FSL maximum-extent series")
    require(np.array_equal(extent, np.rint(extent)) and (extent >= 0).all()
            and not np.any(extent[~mask]) and not np.any(t[~mask])
            and not np.any((extent > 0) & (t < THRESHOLD - 1e-5))
            and not np.any((extent == 0) & (t > THRESHOLD + 1e-5)),
            "Invalid FSL extent or t map")
    require(np.allclose(corr, 1 - probabilities(null, extent), rtol=0, atol=1e-6),
            "FSL corrected map disagrees with its maximum-extent series")
    return t, extent.astype(np.int32), null.astype(np.int32)


def assignments(pos, neg, n):
    """Check actual permutations, including order. Same seed alone is insufficient."""
    filename = "fit_perm_tstat1.txt"
    require(common.sha(pos / filename) == common.sha(neg / filename), "Unsynchronized FSL signs")
    signs = np.loadtxt(pos / filename)
    require(signs.shape == (BATCH, n) and np.all(signs[0] == 1) and np.all(np.abs(signs) == 1),
            "Unexpected sign-flip design or observed row")
    # A sign vector and its negative give the same two-sided maximum.
    return np.packbits(signs == signs[:, :1], axis=1)


def merge(fragments, mask, n):
    """One shared maximum over the two spatial searches at each sign assignment."""
    flips, maxima = [], []
    reference = None
    for i, (pos, neg) in enumerate(fragments):
        keep = slice(int(i > 0), None)
        flips.append(assignments(pos, neg, n)[keep])
        t, high, plus = read_fit(pos, mask)
        reverse, low, minus = read_fit(neg, mask)
        require(np.allclose(t, -reverse, rtol=1e-5, atol=1e-5) and not ((high > 0) & (low > 0)).any(),
                "Opposite directions do not match")
        if reference is None:
            reference = t, high, low
        else:
            require(all(np.array_equal(a, b) for a, b in zip(reference, (t, high, low))),
                    "Observed maps differ between seeds")
        maxima.append(np.maximum(plus, minus)[keep])
    null = np.concatenate(maxima)
    require(len(null) == permutations() == len(np.unique(np.concatenate(flips), axis=0)),
            "Repeated or missing two-sided sign assignments")
    t, high, low = reference
    extent = high - low
    p = probabilities(null, np.abs(extent))
    return t, extent, null, p


def clusters(t, extent, p, rois):
    """Locate peaks and optional NAcc overlap, verifying each size against FSL -R."""
    neighbours = [offset for offset in product((-1, 0, 1), repeat=3) if any(offset)]
    todo = set(zip(*np.nonzero(extent)))
    rows = []
    while todo:
        first = todo.pop()
        size = int(extent[first])
        voxels = [first]
        for x, y, z in voxels:
            for a, b, c in neighbours:
                v = (x + a, y + b, z + c)
                if v in todo and np.sign(extent[v]) == np.sign(size):
                    voxels.append(v)
                    todo.remove(v)
        ix = tuple(np.asarray(voxels).T)
        require(len(voxels) == abs(size) and np.all(extent[ix] == size),
                "Connected component size differs from FSL extent")
        peak = min(voxels, key=lambda v: (-abs(t[v]), v))
        x, y, z = nib.affines.apply_affine(group.AFFINE, peak)
        prob = float(p[first])
        row = dict(direction="positive" if size > 0 else "negative", voxels=abs(size),
                   p_pair=prob, p_nine=round(min(1., prob * FAMILY), 12), peak_t=round(float(t[peak]), 4),
                   x_mm=round(float(x), 2), y_mm=round(float(y), 2), z_mm=round(float(z), 2))
        if rois is not None:
            row.update(nacc_left=int(rois[0][ix].sum()), nacc_right=int(rois[1][ix].sum()))
        rows.append(row)
    return sorted(rows, key=lambda r: (-r["voxels"], -abs(r["peak_t"]), r["x_mm"], r["y_mm"], r["z_mm"]))


def report(output, task, pair, meta, mask, fragments, rois):
    t, extent, null, p = merge(fragments, mask, meta["people"])
    adjusted = np.minimum(1., FAMILY * p)
    for key, values in {"t": t, "signed_extent": extent.astype(float), "corrp_pair": 1 - p,
                        "corrp_nine": 1 - adjusted, "t_pair05": t * (p <= ALPHA),
                        "t_nine05": t * (adjusted <= ALPHA)}.items():
        group.save_image(output / f"{key}.nii.gz", values)
    np.savetxt(output / "max_extent.txt", null, fmt="%d")
    rows = clusters(t, extent, p, rois)
    summary = dict(measure=task, contrast=pair, people=meta["people"], visits=meta["visits"],
                   mask_voxels=int(mask.sum()), largest=int(null[0]), min_p_pair=float(p.min()),
                   min_p_nine=round(float(adjusted.min()), 12),
                   clusters_pair05=sum(r["p_pair"] <= ALPHA for r in rows),
                   clusters_nine05=sum(r["p_nine"] <= ALPHA for r in rows))
    if rois is not None:
        summary.update(nacc_left_searched=int((rois[0] & mask).sum()),
                       nacc_right_searched=int((rois[1] & mask).sum()))
    return summary, [dict(measure=task, contrast=pair, **row) for row in rows]
