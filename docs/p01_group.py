"""Preliminary paired P1 minus P0 group contrasts on the original RF1 grid.

Run from the Linux2 runbook with the frozen parent's Python. No refitting, GUI
or participant-level export. Inference is restricted to three bilateral ROIs.
"""
from __future__ import annotations

import argparse
from collections import defaultdict, deque
from concurrent.futures import ThreadPoolExecutor
from itertools import groupby
import math
import os
from pathlib import Path
import sys
import tempfile
import time
import xml.etree.ElementTree as ET

import nibabel as nib
import numpy as np

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", type=Path)
    parser.add_argument("--readers", type=int, default=6, choices=range(1, 13))
    args = parser.parse_args()
    sys.path.insert(0, str(args.base.resolve(strict=True) / "code"))

import common
import models
import pairs
import spatial

TASKS = {"combineddoors": "Combined Doors", "sharedreward": "Shared Reward", "trust": "Trust"}
GRID = spatial.SHAPE
AFFINE = spatial.AFFINE
BOOTSTRAPS = 25_000
FLIPS = 99_999
SEED = 7041


def require(condition, message):
    if not condition:
        raise ValueError(message)


def atlas(fsl):
    """FSL summary labels are one-based. Move only the independent anatomical atlas."""
    root = Path(fsl) / "data/atlases"
    xml = root / "HarvardOxford-Subcortical.xml"
    spec = ET.parse(xml)
    labels = {}
    for side in ("Left", "Right"):
        nodes = [node for node in spec.findall("./data/label") if node.text.strip() == side + " Accumbens"]
        require(len(nodes) == 1, "Missing or ambiguous accumbens label")
        labels[side] = int(nodes[0].attrib["index"]) + 1
    stem = "HarvardOxford/HarvardOxford-sub-maxprob-thr25-1mm"
    require(stem in {node.text.strip().lstrip("/") for node in spec.findall("./header/images/summaryimagefile")},
            "Unrecognized Harvard-Oxford summary atlas")
    path = root / (stem + ".nii.gz")
    source = nib.load(path)
    require(source.shape == (182, 218, 182) and np.allclose(source.affine,
            [[-1, 0, 0, 90], [0, 1, 0, -126], [0, 0, 1, -72], [0, 0, 0, 1]], rtol=0, atol=1e-4),
            "Unexpected atlas space or grid")
    points = np.indices(GRID).reshape(3, -1).T
    xyz = nib.affines.apply_affine(AFFINE, points)
    nearest = np.floor(nib.affines.apply_affine(np.linalg.inv(source.affine), xyz) + .5).astype(int)
    require(np.all((nearest >= 0) & (nearest < source.shape)), "Atlas does not span RF1 grid")
    values = np.asarray(source.dataobj)[tuple(nearest.T)]
    masks = np.stack([(values == v).reshape(GRID) for v in labels.values()])
    for side, mask in enumerate(masks):
        region = xyz[mask.ravel()]
        require(len(region) > 0 and np.all((1 if side else -1) * region[:, 0] > 0),
                "Empty or reversed accumbens mask")
    return masks, dict(image=path.name, sha256=common.sha(path), xml_sha256=common.sha(xml),
                       labels=labels, voxels=masks.sum(axis=(1, 2, 3)).tolist())


def read_pair(plan, status, rows, pair, *, include_p2=False):
    """Check the receipt chain, then fingerprint just the masks and estimates being used."""
    markers, _ = pairs.resolve_pair(plan, status, pair, rows, include_p2=include_p2)
    files = {}
    for marker in markers:
        for field in ("cope_path", "mask_path"):
            path = marker["result"][field]
            files[path] = marker["products"][path]
    require(len(files) == 2 * len(markers), "Pipelines must have distinct products")
    common.verify(files)
    mask, estimates = None, []
    for marker in markers:
        for field in ("mask_path", "cope_path"):
            image = nib.load(marker["result"][field])
            require(image.shape == GRID and np.allclose(image.affine, AFFINE, rtol=0, atol=1e-4),
                    "Image is off the frozen RF1 grid")
            data = image.get_fdata(dtype=np.float32)
            if field == "mask_path":
                binary = data > 0
                require(np.isfinite(data).all() and binary.any() and
                        models._hash(binary) == marker["result"]["mask_sha256"], "Mask checksum mismatch")
                require(mask is None or np.array_equal(mask, binary), "Different P0 and P1 masks")
                mask = binary
            else:
                require(np.isfinite(data[mask]).all(), "Nonfinite within-mask COPE")
                data[~mask] = 0
                estimates.append(data)
    common.verify(files)
    return np.stack(estimates), mask


def region(values, mask, rois):
    """Hold voxels fixed across pipelines, then weight left and right equally."""
    fractions, sides = [], []
    for roi in rois:
        keep = roi & mask
        fractions.append(float(keep.sum() / roi.sum()))
        if fractions[-1] < .8:
            return None
        sides.append(values[:, keep].mean(axis=1, dtype=np.float64))
    return np.stack(sides), min(fractions)


def participant_means(visits, *, full_mask=False, l2_only=False):
    grouped = defaultdict(list)
    for subject, sides, coverage, fixed in visits:
        if (not full_mask or coverage == 1) and (not l2_only or fixed):
            grouped[subject].append(sides)
    return np.asarray([np.mean(entries, axis=0) for entries in grouped.values()], dtype=float).reshape(-1, 2, 2)


def sign_p(delta, rng, draws=FLIPS):
    """Two-sided participant sign flips. Include ties and use a Monte Carlo plus-one correction."""
    n = len(delta)
    exact = n <= 16
    count = 2 ** n if exact else draws
    tol = 32 * np.finfo(float).eps * np.abs(delta).sum()
    threshold = abs(delta.sum()) - tol
    extreme = 0
    for start in range(0, count, 512):
        size = min(512, count - start)
        if exact:
            bits = (np.arange(start, start + size)[:, None] >> np.arange(n)) & 1
        else:
            bits = rng.integers(0, 2, size=(size, n), dtype=np.int8)
        sums = ((bits * 2 - 1) * delta).sum(axis=1)
        extreme += int(np.count_nonzero(np.abs(sums) >= threshold))
    return extreme / count if exact else (extreme + 1) / (count + 1)


def statistics(visits, seed):
    """One equally weighted row per participant, paired across columns."""
    sides = participant_means(visits)
    result = {"n": len(sides), "visits": len(visits), "l2_visits": sum(v[3] for v in visits)}
    if len(sides) < 2:
        return result
    values = sides.mean(axis=1)
    delta = values[:, 1] - values[:, 0]
    sd = float(delta.std(ddof=1))
    boot, flips = (np.random.default_rng(s) for s in np.random.SeedSequence(seed).spawn(2))
    means = []
    for start in range(0, BOOTSTRAPS, 512):
        ix = boot.integers(len(delta), size=(min(512, BOOTSTRAPS - start), len(delta)))
        means.append(delta[ix].mean(axis=1))
    lo, hi = np.quantile(np.concatenate(means), [.025, .975])
    left, right = (sides[:, :, 1] - sides[:, :, 0]).mean(axis=0)
    result.update(p0=float(values[:, 0].mean()), p1=float(values[:, 1].mean()), delta=float(delta.mean()),
                  lower=float(lo), upper=float(hi), sd_delta=sd, dz=float(delta.mean() / sd) if sd else None,
                  p=sign_p(delta, flips), left=float(left), right=float(right))
    for label, options in (("complete_mask", dict(full_mask=True)), ("fixed_only", dict(l2_only=True))):
        subset = participant_means(visits, **options)
        result[label] = dict(n=len(subset), delta=float((subset[:, :, 1] - subset[:, :, 0]).mean())
                             if len(subset) > 1 else None)
    return result


def adjust(results):
    """Holm family always includes all three planned bilateral measures."""
    maximum = 0.
    for i, row in enumerate(sorted(results.values(), key=lambda r: r.get("p", 1.))):
        if "p" in row:
            maximum = min(1., max(maximum, (len(TASKS) - i) * row["p"]))
            row["holm"] = maximum


def stream(items, reader, workers):
    """Bound the number of paired arrays in memory, independent of cohort size."""
    with ThreadPoolExecutor(max_workers=workers) as pool:
        pending = deque()
        for item in items:
            pending.append((item, pool.submit(reader, item)))
            if len(pending) >= workers * 2:
                key, future = pending.popleft()
                yield key, future.result()
        for key, future in pending:
            yield key, future.result()


class Maps:
    """Paired mean maps on common support, with an equal vote for each participant."""
    def __init__(self):
        self.n = 0
        self.count = np.zeros(GRID, dtype=np.int32)
        self.sums = np.zeros((2, *GRID))
        self.squares = np.zeros(GRID)

    def add(self, sums, counts):
        self.n += 1
        eligible = counts > 0
        self.count += eligible
        pair = sums / np.maximum(counts, 1)
        self.sums += pair
        self.squares += (pair[1] - pair[0]) ** 2

    def finish(self):
        require(self.n >= 2, "Insufficient distinct participants for group maps")
        n = np.maximum(self.count, 1)
        support = self.count >= max(2, math.ceil(.9 * self.n))
        means = self.sums / n
        diff = means[1] - means[0]
        ss = np.maximum(0, self.squares - n * diff ** 2)
        valid = support & (ss > np.finfo(float).eps * 128 * self.squares)
        t = np.zeros(GRID, dtype=float)
        t[valid] = diff[valid] * np.sqrt(n[valid] * (n[valid] - 1.) / ss[valid])
        return dict(count=self.count, support=support, P0=means[0] * support, P1=means[1] * support,
                    P1_minus_P0=diff * support, paired_t=t, t_support=valid)


def analyze(items, rois, reader, workers):
    """Stream in participant order. Missing voxels never enter group means as zeros."""
    visits, group = [], Maps()
    total = len(items)
    done = 0
    for subject, rows in groupby(stream(items, reader, workers), key=lambda x: x[0][0]):
        sums = np.zeros_like(group.sums)
        counts = np.zeros_like(group.count)
        for (_, _, fixed, _), (values, mask) in rows:
            sums += np.where(mask, values, 0)
            counts += mask
            entry = region(values, mask, rois)
            if entry is not None:
                visits.append((subject, *entry, fixed))
            done += 1
            if done % 50 == 0 or done == total:
                print(f"  Read {done} of {total} matched visits", flush=True)
        group.add(sums, counts)
    return visits, group


def save_image(path, values):
    dtype = np.float32 if values.dtype.kind == "f" else np.int16
    image = nib.Nifti1Image(values.astype(dtype), AFFINE)
    image.header.set_xyzt_units("mm")
    image.set_qform(AFFINE, code=4)
    image.set_sform(AFFINE, code=4)
    nib.save(image, path)


def summary(meta, results):
    lines = [f"RF1 P1-P0 | {meta['status']} | NAcc voxels L/R {meta['atlas']['voxels']}",
             "Bilateral NAcc | eligible visits, used visits, used L2 visits, N people, P0, P1, "
             "change, CI low, CI high, dz, p, Holm p"]
    def label(value):
        return f"{value:.6g}" if value is not None else "NA"
    for task, name in TASKS.items():
        r = results[task]
        keys = ("available", "visits", "l2_visits", "n", "p0", "p1", "delta", "lower", "upper", "dz", "p", "holm")
        lines.append(name + " | " + " ".join(label(r.get(k)) for k in keys))
    lines.append("Sensitivity | left change, right change, full mask N/change, L2 only N/change")
    for task, name in TASKS.items():
        r = results[task]
        if "delta" in r:
            values = [r["left"], r["right"]]
            for check in ("complete_mask", "fixed_only"):
                values += [r[check]["n"], r[check]["delta"]]
            lines.append(name + " | " + " ".join(map(label, values)))
    return "\n".join(lines)


def run(base, workers):
    from p01_report import panel, report

    folder = common.current()
    require(base == common.PROJECT, "Use the original checkout's Python modules")
    print("Checking the original plan and matched membership", flush=True)
    plan, status, visits, final = pairs.index(folder)
    require(common.code_state() == plan["code"], "The original workflow has changed")
    require(tuple(common.PIPES[:2]) == ("P0-noacompcor", "P1-acompcor6"), "Unexpected pipelines")
    root = os.environ.get("FSLDIR")
    require(root, "Use a Linux2 terminal with FSL configured")
    rois, atlas_meta = atlas(root)
    rows = {r["id"]: r for r in plan["rows"]}
    grouped = defaultdict(list)
    for visit in visits:
        for task, pair in visit.items():
            e = pair[common.PIPES[0]]
            grouped[task].append((e["subject"], e["session"], e["analysis_level"] == "L2", pair))
    require(set(grouped) == set(TASKS), "Expected all three matched measures")
    status_label = "completed handoff" if final else "provisional from drained queue"
    print(f"Using {status_label} | {len(visits)} visits | {workers} readers", flush=True)
    output = Path(tempfile.mkdtemp(prefix="p01-group-", dir=common.WORK))
    print("Private report directory", output, flush=True)
    save_image(output / "accumbens.nii.gz", rois[0] + 2 * rois[1])
    code = Path(__file__).parent
    meta = dict(plan=plan["id"], revision=plan["revision"], status=status_label, atlas=atlas_meta,
                python=sys.version.split()[0], numpy=np.__version__, nibabel=nib.__version__,
                code={p: common.sha(code / p) for p in ("pairs.py", "p01_group.py", "p01_report.py")},
                seed=SEED, flips=FLIPS, bootstraps=BOOTSTRAPS, coverage_per_side=.8, map_coverage=.9,
                comparison="P1 minus P0, visits averaged within participant per measure",
                contrasts={k: models.primary(k) for k in TASKS})
    start = time.monotonic()
    results, panels = {}, []
    for i, (task, label) in enumerate(TASKS.items()):
        items = sorted(grouped[task], key=lambda item: item[:2])
        require(len({r[:2] for r in items}) == len(items), "Duplicate matched visit")
        print(label, flush=True)
        kept, group = analyze(items, rois, lambda item: read_pair(plan, status, rows, item[3]), workers)
        stats = statistics(kept, SEED + i)
        stats.update(available=len(items), map_n=group.n, dropped=len(items) - len(kept))
        results[task] = stats
        maps = group.finish()
        for field, values in maps.items():
            save_image(output / f"{task}_{field}.nii.gz", values)
        panels.append(panel(label, maps, rois, AFFINE))
    adjust(results)
    # A reporting transition is fine if matching and the recorded queue remain identical.
    require(folder == common.current(), "Current plan changed")
    if not final:
        after_plan, after_status, after_visits, after_final = pairs.index(folder)
        require(after_plan["id"] == plan["id"] and after_status == status and after_visits == visits,
                "Queue changed during extraction")
        if after_final:
            meta["status"] = "completed handoff"
    else:
        require(common.read(folder / "latest-handoff.json")["complete"] is True and
                common.read(folder / "latest.json")["result"] == "passed", "Final handoff changed")
    meta["elapsed_seconds"] = round(time.monotonic() - start, 1)
    text = summary(meta, results)
    common.write(output / "summary.json", dict(method=meta, results=results))
    (output / "summary.txt").write_text(text + "\n")
    (output / "report.html").write_text(report(meta, results, panels, TASKS), encoding="utf-8")
    print(f"Ready in {meta['elapsed_seconds']} seconds. Open {output / 'report.html'} on Linux2.")
    print("Aggregate summary")
    print(text)


if __name__ == "__main__":
    os.umask(0o077)
    common.single_thread()
    try:
        run(args.base.resolve(), args.readers)
    except (OSError, ValueError, KeyError, TypeError, IndexError, ET.ParseError) as exc:
        # Keep any data paths and keys out of the terminal text shared back in chat.
        reason = str(exc) if isinstance(exc, ValueError) and "/" not in str(exc) and "sub-" not in str(exc) else type(exc).__name__
        raise SystemExit(f"Group comparison stopped. {reason}. Check the private original handoff and FSL atlas.") from None
