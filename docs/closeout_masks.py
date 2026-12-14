"""Read-only search of the RF1 fMRIPrep work layout. Never deserialize Nipype pickles."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from collections import defaultdict
import getpass
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

import nibabel as nib
import numpy as np
import pandas as pd

import common as c
import closeout_data as data
from closeout_stats import average, corr, measurement, MIN_N
from p01_group import require

TISSUES = ("csf", "wm", "combined")
BG = tuple(data.REGIONS)[:4]


def locate(scratch, subject):
    # RF1 run wrapper mounts this directory at /scratch, including repair variants.
    for root in scratch.glob("fmriprep-" + subject + "*"):
        if root.name != "fmriprep-" + subject and not root.name.startswith("fmriprep-" + subject + "-"):
            continue
        for node in root.glob("**/acc_msk_bin"):
            yield node


def matches(node, row):
    name = str(node).lower().replace("-", "_")
    return all(re.search(r"(?:^|[/_])" + re.escape(label) + r"_0*" + re.escape(str(value).lstrip("0"))
                         + r"(?=[/_]|$)", name) for label, value in (
        ("ses", row["session"][4:].lower()), ("task", row["task"]), ("run", str(row["run"]))))


def verified_masks(node, row):
    if "25.2.5" not in str(row.get("fmriprep_version")):
        return None
    images = []
    for i in range(3):
        paths = [p for p in (node / "mapflow" / f"_acc_msk_bin{i}").glob("*.nii*")
                 if p.name.endswith((".nii.gz", ".nii")) and "mask" in p.name.lower()]
        if len(paths) != 1:
            return None
        images.append(paths[0])
    # These are the three native binary products, never a standard-space probseg.
    if not all(word in path.name.lower() for word, path in zip(("csf", "wm", "wmcsf"), images)):
        return None
    sig = node.parent / "signals"
    for path in sig.glob("*.tsv"):
        table = pd.read_csv(path, sep="\t")
        if not {"white_matter", "csf"} <= set(table):
            continue
        v = row["nuisance"]["variants"][data.P[2]]
        require(c.sha(v["path"]) == v["matrix_sha256"], "P2 source changed")
        tissue = np.loadtxt(v["path"], ndmin=2)[:, :2]
        signals = table[["white_matter", "csf"]].to_numpy()
        if signals.shape == tissue.shape and np.allclose(signals, tissue, rtol=1e-7, atol=1e-6):
            return images
    return None


def native(paths):
    images = [nib.load(path) for path in paths]
    ref = images[0]
    require(len(ref.shape) == 3 and np.isfinite(ref.affine).all(), "Invalid native geometry")
    masks = {}
    for key, img in zip(TISSUES, images):
        arr = np.asarray(img.dataobj)
        require(img.shape == ref.shape and np.allclose(img.affine, ref.affine, atol=1e-4, rtol=0)
                and np.isin(arr, (0, 1)).all() and arr.any(), "Invalid native binary mask")
        masks[key] = arr > 0
    return ref, masks


def transform(row, roots, reference, masks, tmp, fsl):
    """Use only explicit, uniquely paired ANTs transforms. Restrict resampling to anatomy."""
    subject = row["subject"]
    func = Path(row["confounds"]).parent
    stem = Path(row["confounds"]).name.split("_desc-confounds")[0].removesuffix("_part-mag")
    anat = Path(roots["fmriprep"]) / subject / "anat"
    if (func.parent / "anat").is_dir():
        anat = func.parent / "anat"

    def one(choices):
        available = list(choices)
        if len(available) != 1:
            raise ValueError("Missing or ambiguous native transform or anatomy")
        return available[0].resolve(strict=True)

    bold = one(p for p in func.glob(stem + "_*from-boldref_to-T1w_*xfm.txt")
               if "_task-" in p.name and ("_desc-coreg_" in p.name or "_desc-" not in p.name))
    warp = one(anat.glob(subject + "*_from-MNI152NLin6Asym_to-T1w_mode-image_xfm.h5"))
    atlas = Path(fsl) / "data/atlases/HarvardOxford/HarvardOxford-sub-maxprob-thr25-1mm.nii.gz"
    ref = nib.load(reference)
    labels = {}
    for label, path in [("BG", atlas), ("GM", next(iter(anat.glob(subject + "*_label-GM_probseg.nii.gz")), None))]:
        if not path:
            continue
        if label == "GM":
            path = one(anat.glob(subject + "*_label-GM_probseg.nii.gz"))
        output = tmp / (label + ".nii.gz")
        command = ["antsApplyTransforms"]
        if not shutil.which(command[0]):
            container = Path(os.environ["TOOLS_ROOT"]) / "fmriprep-25.2.5.simg"
            require(container.is_file() and shutil.which("apptainer"), "ANTs unavailable")
            command = ["apptainer", "exec", "--cleanenv", "--env", "ITK_GLOBAL_DEFAULT_NUMBER_OF_THREADS=1"]
            for parent in sorted({x.resolve().parent for x in (path, bold, warp, reference, output)}):
                command += ["-B", f"{parent}:{parent}" + ("" if parent == tmp.resolve() else ":ro")]
            command += [str(container), "antsApplyTransforms"]
        command += ["-d", "3", "-i", str(path), "-r", str(reference), "-o", str(output),
                    "-n", "NearestNeighbor" if label == "BG" else "Linear", "-t", f"[{bold},1]"]
        if label == "BG":
            command += ["-t", str(warp)]
        subprocess.run(command, check=True, env=dict(os.environ, ITK_GLOBAL_DEFAULT_NUMBER_OF_THREADS="1"),
                       timeout=180, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        img = nib.load(output)
        require(img.shape == ref.shape and np.allclose(img.affine, ref.affine, rtol=0, atol=1e-3),
                "Invalid registration grid")
        values = np.asarray(img.dataobj)
        require(np.isfinite(values).all(), "Nonfinite registered anatomy")
        labels[label] = values
    return labels


def anatomy(ref, masks, labels):
    result = {}
    gm = labels.get("GM")
    for tissue, mask in masks.items():
        if gm is not None and np.all((gm >= 0) & (gm <= 1)) and np.any((gm > .01) & (gm < .99)):
            result[tissue + "_gm_fraction"] = float(gm[mask].mean())
    for region, ids in zip(BG, ((11, 21), (5, 16), (6, 17), (7, 18))):
        roi = np.isin(labels["BG"], ids)
        require(all((labels["BG"] == i).any() for i in ids), "Incomplete bilateral registration")
        inside = roi.copy()
        for axis in range(3):
            inside &= np.roll(roi, 1, axis) & np.roll(roi, -1, axis)
        boundary = np.argwhere(roi & ~inside)
        # Shortest voxel-centre distance in world coordinates, also valid on oblique grids.
        points = nib.affines.apply_affine(ref.affine, boundary)
        for tissue, mask in masks.items():
            mark = tissue + "_" + region
            result[mark + "_overlap"] = int((roi & mask).sum())
            result[mark + "_fraction"] = float((roi & mask).sum()/roi.sum())
            voxels = nib.affines.apply_affine(ref.affine, np.argwhere(mask))
            lo, hi = points.min(0), points.max(0)
            bound = min(np.linalg.norm(voxels - points[0], axis=1))
            near = voxels[np.all((voxels >= lo-bound) & (voxels <= hi+bound), axis=1)]
            if len(near) == 0:
                near = voxels
            distance = min(np.linalg.norm(near - v, axis=1).min() for v in points)
            result[mark + "_distance_mm"] = float(distance)
    return result


def audit(root, cohort, records, fsl):
    cache = root / "native"
    cache.mkdir(exist_ok=True)
    scratch = Path(cohort.plan["roots"]["scratch"]) / getpass.getuser()
    ids = {m for entries in records.values() for r in entries for m in r["members"]}
    subjects = {cohort.rows[m]["subject"] for m in ids}
    def paths(s):
        try:
            return s, list(locate(scratch, s))
        except OSError:
            return s, []
    with ThreadPoolExecutor(max_workers=4) as pool:
        nodes = dict(pool.map(paths, sorted(subjects)))
    def check(m):
        row = cohort.rows[m]
        matches_run = [p for p in nodes[row["subject"]] if matches(p, row)]
        info = dict(candidates=int(bool(matches_run)), verified=0, mapped=0, gm=0, errors=0,
                    version=int("25.2.5" in str(row.get("fmriprep_version"))))
        metrics = {}
        try:
            hits = [p for node in matches_run if (p := verified_masks(node, row))]
            if len(hits) != 1:
                return info, metrics
            paths = hits[0]
            ref, masks = native(paths)
            info.update(verified=1)
            metrics = {k + "_volume_mm3": float(abs(np.linalg.det(ref.affine[:3, :3])) * mask.sum())
                       for k, mask in masks.items()}
            with tempfile.TemporaryDirectory(dir=cache) as tmp:
                labels = transform(row, cohort.plan["roots"], paths[0], masks, Path(tmp), fsl)
                other = anatomy(ref, masks, labels)
                metrics.update(other)
                info.update(mapped=1, gm=int("wm_gm_fraction" in metrics))
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, nib.filebasedimages.ImageFileError) as exc:
            c.write(cache / (c.digest(m)[:16] + ".json"), dict(error=str(exc)))
            info["errors"] = 1
        return info, metrics
    with ThreadPoolExecutor(max_workers=3) as pool:
        results = dict(zip(sorted(ids), pool.map(check, sorted(ids))))
    c.write(cache / "audit.json", results)
    return results


def summarize(sample, records, audit):
    rows, metrics = [], []
    pairs = data.OLD if sample == "original" else data.OLD | data.NEW
    for task, visits in records.items():
        ids = {m for r in visits for m in r["members"]}
        counts = {k: sum(audit[m][0][k] for m in ids) for k in next(iter(audit.values()))[0]}
        rows.append(dict(sample=sample, measure=task, runs=len(ids), **counts))
        for feature in sorted({k for m in ids for k in audit[m][1]}):
            entries = []
            for r in visits:
                values = measurement(r)
                runs = [audit[m][1].get(feature) for m in r["members"]]
                if None not in runs and values is not None:
                    entries.append((r, float(np.mean(runs)), values))
            if len({r["subject"] for r, _, _ in entries}) < MIN_N:
                continue
            for contrast, (a, b) in pairs.items():
                xy = average((r["subject"], [z, v[a]-v[b]]) for r, z, v in entries)
                ages = average((r["subject"], [z, r["age"]]) for r, z, v in entries if r["age"] is not None)
                item = dict(sample=sample, measure=task, diagnostic=feature, contrast=contrast,
                            n=len(xy), mean=float(xy[:, 0].mean()), age_n=len(ages))
                for key, obs in (("age_r", ages), ("change_r", xy)):
                    if len(obs) >= MIN_N and np.all(np.ptp(obs, axis=0) > 0):
                        item[key] = float(corr(*obs.T))
                metrics.append(item)
    return dict(masks=rows, anatomy=metrics)
