"""Audit P2 minus P0 in the original searched mask. No new spatial inference."""
from __future__ import annotations

import csv
import json

import nibabel as nib
import numpy as np

import common as c
import closeout_data as data
import p01_group as group
from p01_group import require
import randomise_group as rg
import randomise_stats as stats

DIAGNOSTICS = ("centered", "centered_t", "affine_residual", "equal_l1", "fixed_l2", "weighting",
               "reconstructed_t")


def rms(x):
    return float(np.sqrt(np.mean(np.square(x))))


def spatial(x, y):
    """OLS summaries over equal-weighted voxels. Do not assign voxel-independent p values."""
    x, y = np.asarray(x, float), np.asarray(y, float)
    d = y - x
    require(x.shape == y.shape and np.ptp(x) > 0 and np.isfinite(d).all(), "Invalid spatial maps")
    addition = d.mean()
    scale = x @ y / (x @ x)
    intercept, slope = np.linalg.lstsq(np.column_stack((np.ones(len(x)), x)), y, rcond=None)[0]
    residual = y - intercept - slope*x
    raw = rms(d)
    centered = d - addition
    mid = (x+y)/2
    result = dict(p0=float(x.mean()), p2=float(y.mean()), change=float(addition), voxels=len(x),
                  median=float(np.median(d)), negative=float(np.mean(d < 0)),
                  rms_raw=raw, rms_additive=rms(centered), proportional_slope=float(scale),
                  rms_proportional=rms(y-scale*x), affine_intercept=float(intercept), affine_slope=float(slope),
                  rms_affine=rms(residual), shift_share=float((addition/raw)**2) if raw else 0.,
                  centered_negative=float(np.mean(centered < 0)),
                  midpoint_slope=float((mid-mid.mean()) @ centered/np.sum((mid-mid.mean())**2))
                  if np.ptp(mid) else None)
    return result, centered, residual


def signed(reference, x, y, kind):
    rows = []
    for sign, use in (("positive", reference > 0), ("negative", reference < 0)):
        n = int(use.sum())
        if not n:
            continue
        delta = y[use] - x[use]
        rows.append(dict(subset=kind, sign=sign, voxels=n, p0=float(x[use].mean()),
                         p2=float(y[use].mean()), change=float(delta.mean()),
                         negative=float(np.mean(delta < 0)), closer_zero=float(np.mean(abs(y[use]) < abs(x[use])))))
    return rows


def paired_t(values, strict=True):
    n = len(values)
    mean = np.mean(values, axis=0, dtype=np.float64)
    sd = np.std(values, axis=0, dtype=np.float64, ddof=1)
    require(n >= 2 and np.isfinite(mean).all() and np.isfinite(sd).all()
            and (not strict or np.all(sd > 0)), "Degenerate paired stack")
    return np.divide(np.sqrt(n)*mean, sd, out=np.zeros_like(mean), where=sd > 0)


def compare_t(stack, rebuilt, target):
    t = paired_t(stack)
    direct = paired_t(rebuilt)
    require(np.allclose(t, target, rtol=5e-5, atol=5e-5) and np.allclose(direct, target, rtol=5e-5, atol=5e-5),
            "Observed paired t mismatch. Stop scientific release and inspect the private stacks.")
    return t, dict(max_error=float(abs(t-target).max()), rms_error=rms(t-target),
                   cope_t_error=float(abs(direct-target).max()), voxels=len(t), n=len(stack))


def global_means(matrix, seed):
    means = matrix.mean(axis=1, dtype=np.float64)
    rng = np.random.default_rng(seed)
    boot = [means[rng.integers(len(means), size=(100, len(means)))].mean(axis=1) for _ in range(100)]
    lo, hi = np.percentile(np.concatenate(boot), [2.5, 97.5])
    quantiles = {f"q{q}": float(np.percentile(means, q)) for q in (10, 25, 50, 75, 90)}
    return dict(n=len(means), change=float(means.mean()), sd=float(means.std(ddof=1)),
                lower=float(lo), upper=float(hi), negative=float(np.mean(means < 0)), **quantiles)


class Audit:
    def __init__(self, root, task, items):
        self.root, self.task = root, task
        folder = root / "inputs" / task
        meta = rg.cached(folder)
        self.mask = stats.image(folder / "mask.nii.gz") > 0
        self.coverage = stats.image(folder / "coverage.nii.gz")
        with (folder / "participants.tsv").open(newline="") as f:
            self.order = list(csv.DictReader(f, delimiter="\t"))
        n, m = len(self.order), int(self.mask.sum())
        require(meta["visits"] == len(items) and meta["people"] == n and n >= 10
                and meta["mask_voxels"] == m and np.all(self.coverage[self.mask] == n),
                "Wrong randomise participant count or search mask")
        self.values = np.empty((n, 3, m), dtype=np.float64)
        self.fixed = []
        self.index = 0
        self.sessions = []
        self.stack = {}
        for pair in data.OLD:
            volume = nib.load(folder / f"{pair}_positive.nii")
            require(volume.shape == (*group.GRID, n) and
                    np.allclose(volume.affine, group.AFFINE, rtol=0, atol=1e-4), "Stack geometry mismatch")
            self.stack[pair] = np.asanyarray(volume.dataobj)

    def begin(self, who):
        meta = self.order[self.index]
        require(int(meta["volume"]) == self.index and meta["subject"] == who, "Incorrect stack order")
        self.sessions = []
        self.levels = []

    def visit(self, item, values, mask, l1):
        self.sessions.append([item[1], item[2]])
        if len(l1) == 1:
            return
        valid = mask & np.logical_and.reduce([m for _, m in l1]) & self.mask
        simple = np.mean([v[1, valid].astype(float) - v[0, valid] for v, _ in l1], axis=0)
        selection = values[2, valid].astype(float) - values[0, valid]
        array = np.zeros((2, int(self.mask.sum())))
        array[:, valid[self.mask]] = np.stack((simple, selection))
        self.levels.append((array, valid[self.mask]))

    def person(self, sums, visits):
        i, mask = self.index, self.mask
        require(self.sessions == json.loads(self.order[i]["visits"]) and np.all(visits[mask] > 0),
                "Incorrect participant sessions or voxel support")
        x = sums[:, mask] / visits[mask]
        self.values[i] = x
        for pair, (a, b) in data.OLD.items():
            volume = self.stack[pair][..., i]
            require(np.array_equal((x[a]-x[b]).astype(np.float32), volume[mask])
                    and not volume[~mask].any(), "Saved participant difference differs from COPEs")
        if self.levels:
            total = np.sum([v for v, _ in self.levels], axis=0)
            n = np.sum([ok for _, ok in self.levels], axis=0)
            self.fixed.append((i, total/np.maximum(n, 1), n > 0))
        self.index += 1

    def finish(self, output, means, coverage):
        require(self.index == len(self.order) and np.array_equal(coverage, self.coverage),
                "Independent coverage mismatch")
        mask = self.mask
        def save(key, value, within=None):
            v = np.zeros(group.GRID)
            if within is None:
                v[mask] = value
            else:
                support = mask.copy()
                support[mask] = within
                v[support] = value
            group.save_image(output / (key + ".nii.gz"), v)
        checks = []
        for pair, (a, b) in data.OLD.items():
            t = stats.image(self.root / "results" / f"{self.task}_{pair}" / "t.nii.gz")
            require(not t[~mask].any(), "Observed t outside search mask")
            stack = self.stack[pair][mask].T
            direct = self.values[:, a] - self.values[:, b]
            estimate, row = compare_t(stack, direct, t[mask])
            checks.append(dict(contrast=pair, **row))
            if pair == "P2-P0":
                save("reconstructed_t", estimate)
        x, y = self.values[:, 0], self.values[:, 2]
        d = y-x
        p0, p2 = x.mean(0), y.mean(0)
        require(np.allclose(means[[0, 2]][:, mask], np.stack([p0, p2]), atol=1e-7),
                "Wrong participant averaging")
        result, centered, residual = spatial(p0, p2)
        adjusted = d - d.mean(1, keepdims=True)
        require(np.allclose(adjusted.mean(0), centered) and np.allclose(adjusted.mean(1), 0.),
                "Spatial centering identity failed")
        save("centered", centered)
        save("centered_t", paired_t(adjusted, strict=False))
        save("affine_residual", residual)
        # Define signs on one half and describe the other, then reverse the halves.
        rows = signed(p0, p0, p2, "same")
        split = np.random.default_rng(group.SEED).permutation(len(x))
        halves = np.array_split(split, 2)
        for i, ix in enumerate(halves):
            rows += signed(x[halves[1-i]].mean(0), x[ix].mean(0), y[ix].mean(0), f"held{i+1}")
        require(len(self.fixed) >= 10, "Insufficient matched L2 sensitivity data")
        support = np.logical_and.reduce([m for _, _, m in self.fixed])
        require(support.any(), "No common L1/L2 support")
        levels = np.stack([a[:, support] for _, a, _ in self.fixed])
        weights = levels[:, 1]-levels[:, 0]
        results = [dict(level="selected", voxels=int(mask.sum()), **global_means(d, group.SEED))]
        for key, values in (("equal_l1", levels[:, 0]), ("fixed_l2", levels[:, 1]), ("weighting", weights)):
            save(key, values.mean(0), support)
            results.append(dict(level=key, voxels=int(support.sum()), **global_means(values, group.SEED)))
        save("fixed_support", support)
        c.table(output / "private-spatial-means.tsv",
                [dict(subject=person["subject"], p0=float(x[i].mean()), p2=float(y[i].mean()),
                      change=float(d[i].mean())) for i, person in enumerate(self.order)])
        c.write(output / "diagnostics.json", dict(spatial=[result], sign=rows, reconstruction=checks, global_change=results))
        rg.log(self.task, "verified all three observed t maps | mean P2-P0", round(result["change"], 4),
               "| negative voxels", round(result["negative"]*100, 2), "%")
