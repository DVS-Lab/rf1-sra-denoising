"""Read-only exact intersections, product receipts, ROI extraction and design diagnostics."""
from __future__ import annotations

from collections import defaultdict
import hashlib
import io
from itertools import groupby
import json
from pathlib import Path
import time
import xml.etree.ElementTree as ET

import nibabel as nib
import numpy as np
import pandas as pd

import common as c
import jobs
import membership
import models
import pairs
import p01_followup as follow
import p01_group as group
from p01_group import require
import randomise_group as rg
from scheduler import identical

P = c.PIPES
OLD = {"P1-P0": (1, 0), "P2-P0": (2, 0), "P2-P1": (2, 1)}
NEW = {"P3-P0": (3, 0), "P3-P1": (3, 1), "P3-P2": (3, 2)}
REGIONS = dict(nacc="Accumbens", caudate="Caudate", putamen="Putamen",
               pallidum="Pallidum", cortex="Cerebral Cortex")
METRICS = ("cope", "varcope", "zstat", "dof", "residual")


def atlas(fsl):
    nacc, info = group.atlas(fsl)
    root = Path(fsl) / "data/atlases"
    source = nib.load(root / "HarvardOxford" / info["image"])
    points = nib.affines.apply_affine(np.linalg.inv(source.affine) @ group.AFFINE,
                                      np.indices(group.GRID).reshape(3, -1).T)
    labels = np.asarray(source.dataobj)[tuple(np.floor(points + .5).astype(int).T)].reshape(group.GRID)
    tree = ET.parse(root / "HarvardOxford-Subcortical.xml")
    index = {x.text.strip(): int(x.attrib["index"]) + 1 for x in tree.findall("./data/label")}
    rois = {key: np.stack([labels == index[side + " " + label] for side in ("Left", "Right")])
            for key, label in REGIONS.items()}
    require(np.array_equal(rois["nacc"], nacc) and info["voxels"] == [35, 31], "Unexpected NAcc grid")
    require(all(r.any() for pair in rois.values() for r in pair), "Empty reference region")
    return rois, info


def final(folder, plan, stage):
    last = c.read(folder / "latest.json")
    hand = c.read(folder / "latest-handoff.json")
    run = c.safe_child(folder, hand["directory"])
    require(hand["complete"] is True and hand["plan"] == plan["id"] and run.parent == folder / "runs"
            and last["revision"] == plan["revision"] and last["stage"] == stage and last["result"] == "passed"
            and c.read(run / "summary.json")["aggregate"] == last["counts"]
            and c.read(folder / "records" / (c.digest(last)[:16] + ".json")) == last,
            "Unverified final handoff")
    return run, last["counts"]


class Cohort:
    def __init__(self, folder, extra=None):
        parent, status, visits, complete = pairs.index(folder)
        require(complete, "Full parent handoff required")
        self.original = parent
        self.original_rows = {r["id"]: r for r in parent["rows"]}
        report, counts = final(folder, parent, "full")
        self.groups = {t: [] for t in group.TASKS}
        self.name, self.plan, self.rows = "original", parent, self.original_rows
        self.pipes, self.status, self.parent_status = P[:3], status, status
        if extra:
            self.name, self.plan, self.pipes = "four", c.load_plan(extra), P
            self.rows = {r["id"]: r for r in self.plan["rows"]}
            link = self.plan["parent"]
            require(link["plan"] == parent["id"] and link["folder"] == str(folder) and
                    self.rows.keys() == self.original_rows.keys(), "Different parent cohort")
            prior = report
            report, counts = final(extra, self.plan, "p3")
            summary = c.read(report / "summary.json")
            require(summary["parent_result"] == "passed" and summary["parent_report"] == str(prior),
                    "Supplement references a different final report")
            self.status = c.read(report / "status.json")
            valid = {(m, p) for m, r in self.rows.items() for p in r["eligible"]}
            require(len(valid) == counts["l1"] and all(
                self.status[f"l1-{p[:2]}-{m}"]["status"] == "complete" for m, p in valid),
                "Incomplete eligible L1 handoff")
            expected = {}
            for unit, rows in membership.partition(self.plan["rows"]).items():
                est, _ = membership.sets(rows, valid)
                batch = {e["pipeline"]: e for e in membership.matched(est, "all_four")}
                if batch:
                    expected[unit] = batch
            recorded = set()
            import csv
            with (report / "all_four-reward.tsv").open(newline="") as f:
                for r in csv.DictReader(f, delimiter="\t"):
                    key = r["subject"], r["session"], r["reward_measure"]
                    p = r["pipeline"]
                    e = expected[key][p]
                    jid = ("l2-" + p[:2] + "-" + e["membership"] if len(e["members"]) > 1
                           else "l1-" + p[:2] + "-" + e["members"][0])
                    require((key, p) not in recorded and r["completion_status"] == "validated"
                            and json.loads(r["members"]) == e["members"] and r["membership"] == e["membership"]
                            and e["analysis_level"] == r["analysis_level"] and "all_four" in json.loads(r["scopes"])
                            and (self.status if p == P[3] else status)[jid]["marker"] == r["marker"],
                            "Wrong four-way membership or marker")
                    recorded.add((key, p))
            visits = []
            for key, batch in expected.items():
                found = [p for p in P if (key, p) in recorded]
                if not found:
                    e = batch[P[0]]
                    require(len(e["members"]) > 1 and any(
                        "l2-" + p[:2] + "-" + e["membership"] not in status for p in P[:3]),
                        "Unexplained missing four-way estimate")
                    continue
                require(len(found) == 4, "Partial four-way intersection")
                visits.append({key[2]: batch})
            require(len(visits) == counts["all_four"], "Missing four-way visits")
        self.counts = counts
        self.key = c.digest([self.plan["id"], c.digest(self.plan), c.sha(report / "status.json"),
                             c.sha(report / ("all_four-reward.tsv" if extra else "p01-reward.tsv"))])
        for visit in visits:
            for task, batch in visit.items():
                if not extra:
                    batch = follow.add_p2(batch, status, self.rows)
                require(set(batch) == set(self.pipes), "Missing exact matched fit")
                e = batch[P[0]]
                self.groups[task].append((e["subject"], e["session"], e["analysis_level"], batch))
        for items in self.groups.values():
            items.sort(key=lambda item: item[:2])
            require(items and len(set(v[:2] for v in items)) == len(items), "Empty or duplicated visit")

    def resolve(self, item):
        batch = item[3]
        trio = {p: batch[p] for p in P[:3]}
        markers, chain = pairs.resolve_pair(self.original, self.parent_status, trio,
                                            self.original_rows, include_p2=True)
        fitted = {(m["key"][6:], m["key"][3:5]): m for m in chain if m["stage"] == "l1"}
        members = batch[P[0]]["members"]
        levels = []
        new = {}
        for m in members:
            run = [fitted[m, p[:2]] for p in P[:3]]
            if len(batch) == 4:
                row = self.rows[m]
                variant = row["nuisance"]["variants"][P[3]]
                require([variant["components"][x]["mask"] for x in variant["tissue_columns"]]
                        == ["WM"] * 5 + ["CSF"] * 5, "Wrong P3 tissue selection")
                smooth = pairs.receipt(self.original, self.parent_status,
                                       jobs.smooth_job(self.original, self.original_rows[m]))
                fit = pairs.receipt(self.plan, self.status, jobs.l1_job(self.plan, row, P[3], smooth))
                run.append(fit)
                new[m, P[3]] = fit
            identical(run, ("mask_sha256", "mean_func_sha256", "task_design_sha256"))
            levels.append(run)
        if new:
            marker = (new[members[0], P[3]] if len(members) == 1 else
                      pairs.receipt(self.plan, self.status, jobs.l2_job(self.plan, batch[P[3]], new)))
            markers.append(marker)
        identical(markers, ("mask_sha256",))
        return members, levels, markers


def residualize(x, z):
    return x - z @ np.linalg.lstsq(z, x, rcond=None)[0]


def correlations(a, b):
    norm = np.linalg.norm(a, axis=0)[:, None] * np.linalg.norm(b, axis=0)
    return np.divide(a.T @ b, norm, out=np.full(norm.shape, np.nan), where=norm > 1e-12)


def explained(x, z):
    d = (x * x).sum(axis=0)
    rem = residualize(x, z)
    return 1 - np.divide((rem * rem).sum(axis=0), d, out=np.full_like(d, np.nan), where=d > 1e-12)


def design(row, markers, files):
    """Model-space diagnostics before FILM prewhitening. Tissue columns precede common EVs."""
    n = len(models.LABELS[row["task"]])
    extra = []
    for i, marker in enumerate(markers):
        info = marker["result"]
        variant = row["nuisance"]["variants"][P[i]]
        path = variant["path"]
        files[path] = {"sha256": variant["matrix_sha256"]}
        x = models._matrix(Path(info["design_path"]))
        con = models._matrix(Path(info["contrast_path"]))
        nuisance = np.loadtxt(path, ndmin=2)
        if i == 2:
            # Rebuild just the two series from the original export independently
            # of the nuisance selector, including the direction of their order.
            raw = Path(row["confounds"]).read_bytes()
            require(hashlib.sha256(raw).hexdigest() == variant["source_tsv_sha256"],
                    "Changed original confounds export")
            tissues = ["white_matter", "csf"]
            original = pd.read_csv(io.BytesIO(raw), sep="\t", usecols=tissues)[tissues].to_numpy(float)
            require(variant["tissue_columns"] == tissues and np.allclose(
                original, nuisance[:, :2], rtol=1e-10, atol=1e-10), "P2 tissue series mismatch")
        k = (0, 6, 2, 10)[i]
        require(x.shape == (int(row["nvols"]), n + nuisance.shape[1])
                and len(variant["tissue_columns"]) == k and np.all(np.isfinite(nuisance))
                and np.allclose(x[:, n:], nuisance - nuisance.mean(0), atol=1e-7, rtol=1e-6),
                "Fitted nuisance block differs from the prepared series")
        target = models.primary(row["task"])
        cvec = con[target["index"] - 1]
        require(np.array_equal(cvec[:n], target["vector"]) and not np.any(cvec[n:]),
                "Unexpected primary contrast")
        if not i:
            common = x[:, n:]
            task = x[:, :n]
        require(np.array_equal(task, x[:, :n]) and np.array_equal(common, x[:, n+k:]),
                "Task or common columns changed")
        extra.append(x[:, n:n+k])
    # Rotate the task block to one reward direction and its orthogonal complement.
    v = cvec[:n]
    v = v / np.linalg.norm(v)
    other = task @ np.linalg.svd(v[None, :], full_matrices=True)[2][1:].T
    control = np.column_stack((np.ones(len(x)), common, other))
    reward = residualize(task @ v[:, None], control)
    result = {}
    for i in range(1, len(extra)):
        partial = residualize(extra[i], control)
        metrics = {"task_joint_r2": explained(reward, partial)[0]}
        if i == 2:
            for j, label in enumerate(("wm", "csf")):
                other_tissue = partial[:, [1-j]]
                target = residualize(reward, other_tissue)
                tissue = residualize(partial[:, [j]], other_tissue)
                metrics[label + "_conditional"] = correlations(target, tissue)[0, 0]
                for ev in np.flatnonzero(v):
                    z = np.column_stack((np.ones(len(task)), common, np.delete(task, ev, axis=1),
                                         extra[i][:, 1-j]))
                    x = residualize(task[:, [ev]], z)
                    y = residualize(extra[i][:, [j]], z)
                    metrics[f"{label}_ev{ev+1}"] = correlations(x, y)[0, 0]
        for j, r in enumerate(correlations(reward, partial)[0]):
            metrics[f"task_r{j+1}"] = r
        if i != 2:
            raw = extra[i] - extra[i].mean(0)
            tissue = extra[2] - extra[2].mean(0)
            corr = correlations(tissue, raw)
            for h, label in enumerate(("wm", "csf")):
                metrics[label + "_pca_r2"] = explained(tissue, raw)[h]
                metrics[label + "_partial_r2"] = explained(residualize(tissue, control), partial)[h]
                for j, r in enumerate(corr[h]):
                    metrics[f"{label}_r{j+1}"] = r
        result[P[i][:2]] = {k: float(z) for k, z in metrics.items() if np.isfinite(z)}
    return result


def image(path):
    img = nib.load(path)
    require(img.shape == group.GRID and np.allclose(img.affine, group.AFFINE, atol=1e-4, rtol=0),
            "Unexpected RF1 image geometry")
    return img.get_fdata(dtype=np.float32)


def products(markers, task, files, rois, *, l1):
    values, mask = defaultdict(list), None
    for marker in markers:
        info = marker["result"]
        root = Path(marker["output"])
        index = models.primary(task)["index"]
        if not l1:
            require(info["source_cope"] == index, "Wrong fixed-effects parent contrast")
            root, index = root / f"cope{index}.feat", 1
        require(root == Path(info["feat_directory"]), "Wrong fitted directory")
        for metric in ("mask", "cope", "varcope", "zstat", "dof", "residual"):
            if metric == "residual":
                path = root / "stats/sigmasquareds.nii.gz"
                if not l1:
                    continue
                require(info["residual_variance_path"] == str(path), "Unexpected residual path")
                files[str(path)] = marker["products"][str(path)]
            else:
                path = Path(info[metric + "_path"])
                name = dict(mask="mask.nii.gz", dof="stats/dof" if l1 else "stats/tdof_t1.nii.gz")
                require(path == root / name.get(metric, f"stats/{metric}{index}.nii.gz"),
                        "Unexpected selected statistic")
                files[str(path)] = marker["products"][str(path)]
            c.safe_child(root, path)
            if metric == "dof" and l1:
                dof = float(path.read_text().strip())
                require(dof > 0 and dof == info["dof"], "Residual DOF mismatch")
                data = np.full(group.GRID, dof, dtype=float)
            else:
                data = image(path)
            if metric == "mask":
                require(np.isfinite(data).all() and models._hash(data > 0) == info["mask_sha256"],
                        "Changed analysis mask")
                require(mask is None or np.array_equal(mask, data > 0), "Mismatched pipeline masks")
                mask = data > 0
                continue
            require(np.isfinite(data[mask]).all() and (metric not in ("varcope", "dof", "residual")
                    or np.all(data[mask] >= 0)), "Invalid precision or effect map")
            values[metric].append(data)
    regions = {}
    for name, sides in rois.items():
        keep = sides & mask
        coverage = float(np.min(keep.sum((1, 2, 3)) / sides.sum((1, 2, 3))))
        if coverage < (.5 if name == "cortex" else .8):
            continue
        regions[name] = dict(coverage=coverage)
        for metric, arrays in values.items():
            if len(arrays) == len(markers):
                regions[name][metric] = [[float(a[h].mean(dtype=np.float64)) for a in arrays] for h in keep]
    return regions, np.stack(values["cope"]), mask


def extract(cohort, item, rois):
    members, levels, markers = cohort.resolve(item)
    files = {}
    l1, temporal, l1_images = [], [], []
    rows = [cohort.rows[m] for m in members]
    for row, run in zip(rows, levels):
        for marker in run:
            for field in ("design_path", "contrast_path"):
                path = marker["result"][field]
                files[path] = marker["products"][path]
        temporal.append(design(row, run, files))
        regions, estimates, mask = products(run, row["task"], files, rois, l1=True)
        l1.append(regions)
        if cohort.name == "original":
            l1_images.append((estimates[[0, 2]], mask))
    if len(members) > 1:
        regions, estimates, mask = products(markers, item[3][P[0]]["reward_measure"], files, rois, l1=False)
    c.verify(files)
    fd = [r.get("mean_fd") for r in rows]
    sexes, eras = ({r.get(k) for r in rows} for k in ("sex", "scanner_era"))
    record = dict(subject=item[0], session=item[1], fixed=len(members) > 1, members=members,
                  age=follow.scan_age(cohort.rows, members), regions=regions, l1=l1, temporal=temporal,
                  fd=float(np.mean(fd)) if None not in fd and min(fd) >= 0 else None,
                  sex=next(iter(sexes)) if len(sexes) == 1 else None,
                  era=next(iter(eras)) if len(eras) == 1 and "unknown" not in eras else None)
    return record, estimates, mask, files, l1_images


def extraction_key(cohort, task, rois):
    return c.digest([cohort.key, task, {k: models._hash(v) for k, v in rois.items()}])


def read_task(root, cohort, task, rois, workers, run=None):
    """One bounded pass. Keep group maps and private per-visit sufficient data for restart."""
    items = cohort.groups[task]
    checkpoint = root / task
    key = extraction_key(cohort, task, rois)
    prior = rg.cached(checkpoint)
    if prior:
        require(prior["key"] == key, "Mismatched extraction checkpoint")
        rg.log(cohort.name, task, "using completed extraction")
        return c.read(checkpoint / "visits.json")
    output = rg.staging(checkpoint)
    shift = None
    if run:
        import closeout_shift
        shift = closeout_shift.Audit(run, task, items)
    count = np.zeros(group.GRID, int)
    means = np.zeros((len(cohort.pipes), *group.GRID))
    v = []
    files = {}
    started = time.monotonic()
    people = len({i[0] for i in items})
    stream = group.stream(items, lambda x: extract(cohort, x, rois), workers)
    for who, person in groupby(stream, key=lambda r: r[0][0]):
        sums, visits = np.zeros_like(means), np.zeros_like(count)
        if shift:
            shift.begin(who)
        for item, (entry, values, mask, used, l1_images) in person:
            v.append(entry)
            files.update(used)
            sums[:, mask] += values[:, mask]
            visits += mask
            if shift:
                shift.visit(item, values, mask, l1_images)
            if len(v) % 40 == 0 or len(v) == len(items):
                mins = (time.monotonic() - started) / 60
                rg.log(cohort.name, task, f"{len(v)}/{len(items)} visits",
                       f"| task ETA {mins * (len(items) / len(v) - 1):.1f} min")
        count += visits > 0
        means += sums / np.maximum(1, visits)
        if shift:
            shift.person(sums, visits)
    require(len(v) == len(items) and np.any(count == people), "Incomplete group extraction")
    means /= np.maximum(1, count)
    means[:, count != people] = 0
    if shift:
        shift.finish(output, means, count)
    group.save_image(output / "coverage.nii.gz", count)
    for i, data in enumerate(means):
        group.save_image(output / f"P{i}.nii.gz", data)
    for name, (a, b) in (OLD if cohort.name == "original" else OLD | NEW).items():
        group.save_image(output / f"{name}.nii.gz", means[a] - means[b])
    c.write(output / "visits.json", v)
    c.write(output / "sources.json", files)
    rg.commit(output, checkpoint, dict(key=key, people=people, visits=len(v)))
    return v
