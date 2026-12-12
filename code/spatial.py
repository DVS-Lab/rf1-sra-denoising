"""One AFNI target-6 input per acquired run. See docs/smoothing-specification.md."""
from __future__ import annotations

import csv
import hashlib
import json
import math
import os
from functools import lru_cache
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

import nibabel as nib
import numpy as np


# Geometry only, from Shared Reward's audited, zero-valued RF1 reference grid.
SHAPE = (57, 70, 54)
AFFINE = np.array([[2.7, 0, 0, -74.8], [0, 2.7, 0, -109.8],
                   [0, 0, 2.97, -72], [0, 0, 0, 1]])
TARGET, LOWER, UPPER = 6., 5.4, 6.6
SPACE = "MNI152NLin6Asym"
COMBINED = "classic_fwhm_combined"
METRICS = ("classic_fwhm_x", "classic_fwhm_y", "classic_fwhm_z", COMBINED,
           "acf_a", "acf_b", "acf_c", "acf_effective_fwhm")
TOOLS = ("afni", "3dFWHMx", "3dBlurToFWHM")
CODE = Path(__file__).resolve().parent
# Reviewed Shared Reward scripts copied into the historical Linux2 evaluation.
FROZEN = {
    "measure_smoothness.sh": "8967e0922feac1dd441a6a6a531d24d5ac467f35272520c7d1248142be7ce00a",
    "smooth_to_target.sh": "1f1eaf79eddfb6829e41a6a86afbe2ced5f5ba8f52b536462e2108d4725e0596",
    "project_config.sh": "b538a9edb2040a8da53b84e424cc07e6e0ede34f89167a4922452b250abd65f5",
}


class NeedsReview(ValueError):
    """An input already exceeds the classic FWHM upper bound."""


def _require(ok, message):
    if not ok:
        raise ValueError(message)


def geometry(bold, mask):
    image, brain = nib.load(bold), nib.load(mask)
    _require(len(image.shape) == 4 and image.shape[3] >= 2 and len(brain.shape) == 3,
             "Expected 4D BOLD with multiple volumes and 3D brain mask")
    for data in image, brain:
        _require(data.shape[:3] == SHAPE and np.allclose(data.affine, AFFINE, atol=1e-4, rtol=0)
                 and np.allclose(data.header.get_zooms()[:3], np.diag(AFFINE)[:3], atol=1e-5, rtol=0),
                 "Noncanonical RF1 MNI grid")
    _require(np.allclose(image.affine, brain.affine, atol=1e-5, rtol=0), "BOLD/mask mismatch")
    mask_data = np.asarray(brain.dataobj)
    _require(np.isfinite(mask_data).all() and np.any(mask_data > 0) and np.all(mask_data >= 0),
             "Invalid brain mask")
    tr = float(image.header.get_zooms()[3])
    spatial, temporal = image.header.get_xyzt_units()
    _require(math.isfinite(tr) and tr > 0 and spatial in {"mm", "unknown"}
             and temporal in {"sec", "unknown"}, "Invalid BOLD units or TR")
    return dict(nvols=image.shape[3], tr=tr, shape=list(image.shape),
                mask_voxels=int(np.count_nonzero(mask_data)), affine=image.affine.tolist())


def _stamp(path):
    p = Path(path).resolve(strict=True)
    st = p.stat()
    return dict(path=str(p), device=st.st_dev, inode=st.st_ino, size=st.st_size,
                mtime_ns=st.st_mtime_ns, ctime_ns=st.st_ctime_ns)


def _digest(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(2**20), b""):
            h.update(block)
    return h.hexdigest()


@lru_cache(maxsize=256)
def _metadata_digest(path, stamp):
    # Avoid rereading the same cohort plan for every run. Key includes ctime.
    return _digest(path)


def _metadata(paths):
    return {str(p): _metadata_digest(str(p), tuple(_stamp(p).items())) for p in paths}


def _verify_image(stamp, sha, cache):
    """Memoize *successful* cryptographic checks for immutable large inputs."""
    _require(re.fullmatch("[0-9a-f]{64}", sha), "Bad image digest")
    key = json.dumps([stamp, sha], sort_keys=True)
    if cache is not None:
        memo = cache / (hashlib.sha256(key.encode()).hexdigest() + ".json")
        if memo.is_file() and memo.read_text() == key:
            return
    _require(_digest(stamp["path"]) == sha, "Image SHA-256 mismatch")
    _require(_stamp(stamp["path"]) == stamp, "File changed during verification")
    if cache is not None:
        cache.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=cache, mode="w", delete=False) as tmp:
            tmp.write(key)
        os.replace(tmp.name, memo)


def _read_table(path):
    with Path(path).open(newline="") as f:
        return list(csv.DictReader(f, delimiter="\t"))


def _label(r):
    return f"sub-{r['subject']}_ses-{r['session']}_task-{r['task']}_run-{r['run']}"


def _keyed(rows):
    result = {_label(r): r for r in rows}
    _require(len(result) == len(rows), "Duplicate upstream smoothing key")
    return result


def index(roots):
    """Read the cohort plans once. No dependency on a historical N or QC label."""
    upstream = Path(roots["upstream"]).resolve()
    root = upstream / "derivatives/smoothness-evaluation-6mm-v1"
    harmonized = Path(roots["sharedreward"]) / "derivatives/harmonized"
    cache = Path(roots["cache"]).resolve() / "spatial-sha256" if roots.get("cache") else None
    if cache:
        _require(not Path(roots["cache"]).is_symlink() and not cache.is_symlink(),
                 "Unsafe hash cache symlink")
        for key in ("upstream", "sharedreward", "bids", "fmriprep", "socdoors", "trust", "exclusions"):
            if roots.get(key):
                _require(not cache.is_relative_to(Path(roots[key]).resolve()), "Unsafe hash cache root")
    result = dict(root=root, harmonized=harmonized, cache=cache)
    try:
        version, plan, table = (root / name for name in ("validation.json", "plan.json", "run_results.tsv"))
        files = _metadata([version, plan, table, *(root / "code" / name for name in FROZEN)])
        _require(json.loads(version.read_text())["technical_complete"] is True, "Incomplete evaluation")
        data = json.loads(plan.read_text())
        _require(data["schema"] == 1 and Path(data["project"]).resolve() == upstream
                 and data["target_mm"] == TARGET and data["wrappers"] == FROZEN
                 and data["blurmaster"].startswith("default subset, identical to Shared Reward;")
                 and all(files[str(root / "code" / name)] == sha for name, sha in FROZEN.items()),
                 "Unrecognized evaluation method or lineage")
        _require(all(data["tools"][name]["path"] and re.fullmatch("[0-9a-f]{64}", data["tools"][name]["sha256"])
                     for name in TOOLS), "Incomplete executable provenance")
        result.update(rows=_keyed(data["rows"]), paired=_keyed(_read_table(table)),
                      files=files, tools=data["tools"])
    except (OSError, ValueError, KeyError, TypeError, AttributeError, csv.Error) as exc:
        result["unavailable"] = str(exc)
    return result


def _source(row):
    path, mask = Path(row["bold"]), Path(row["mask"])
    stem = f"{row['subject']}_{row['session']}_task-{row['task']}_run-"
    hit = re.fullmatch(re.escape(stem) + r"(\d+)(?:_part-mag)?_space-" + SPACE
                       + r"(?:_res-[a-zA-Z0-9]+)?_desc-preproc_bold\.nii\.gz", path.name)
    _require(hit and int(hit[1]) == int(row["run"]) and
             mask == path.with_name(path.name.replace("_desc-preproc_bold.", "_desc-brain_mask.")),
             "Expected canonical non-echo fMRIPrep BOLD and its matching mask")
    _require("smoothToFWHM" not in path.resolve().name, "Refusing an already smoothed source")
    return dict(label=stem + hit[1], input_bold=_stamp(path), input_mask=_stamp(mask))


def _check_geometry(row, path):
    info = geometry(path, row["mask"])
    _require(info["nvols"] == row["nvols"] and abs(info["tr"] - row["tr"]) <= 1e-5,
             "Volume count or TR changed")
    return info


def _metrics(values):
    result = {k: float(values[k]) for k in METRICS}
    _require(all(math.isfinite(x) and x > 0 for x in result.values()) and result["acf_a"] <= 1
             and values["afni_version"].strip(), "Invalid AFNI measurement or version")
    return dict(**result, afni_version=values["afni_version"])


def _receipt(row, source, image, status, before, after, files, tools, **lineage):
    return dict(status=status, source=source, bold=str(image.absolute()), output=_stamp(image),
                geometry=_check_geometry(row, image), before=before, after=after,
                target_mm=TARGET, outside_band=not LOWER <= after[COMBINED] <= UPPER,
                method="passthrough" if status == "passthrough" else "3dBlurToFWHM",
                blurmaster="default", metadata_sha256=files, tools=tools, **lineage)


def _reuse(row, idx, source, image, shared):
    key = source["label"]
    plan, paired = idx["rows"][key], idx["paired"][key]
    run = image.parent
    receipt = run / "receipt.json"
    after = run / "after.tsv"
    files = {**idx["files"], **_metadata([receipt, after])}
    record = json.loads(receipt.read_text())
    _require(plan["evaluation_action"] == "smooth" and record["target_mm"] == TARGET
             and record["wrappers"] == FROZEN and record["tools"] == idx["tools"]
             and record["input_hashes"] == plan["input_hashes"]
             and record["measurement_sha256"] == files[str(after)]
             and Path(paired["output_bold"]) == image, "Mismatched evaluation receipt")
    for name in ("input_bold", "input_mask"):
        _require(all(str(Path(r[name]).resolve()) == source[name]["path"] for r in (paired, plan)),
                 "Different canonical input")
    measured, = _read_table(after)
    original = Path(record["measured_path"])
    _require(original.name == image.name and original.parent.parent == idx["root"] / "attempts"
             and Path(measured["input"]) == original and Path(measured["mask"]).resolve() == Path(row["mask"]).resolve(),
             "Measurement does not identify this image and mask")
    baseline, achieved = _metrics(plan["before"]), _metrics(measured)
    status = "within_tolerance" if LOWER <= achieved[COMBINED] <= UPPER else "outside_tolerance"
    _require(paired["status"] == status and baseline[COMBINED] < TARGET and
             all(float(paired[f"{prefix}_{m}"]) == values[m]
                 for prefix, values in (("before", baseline), ("after", achieved)) for m in METRICS),
             "Inconsistent evaluation table or measurements")
    for name in ("input_bold", "input_mask"):
        _verify_image(source[name], record["input_hashes"][name], idx["cache"])
    # Historical harmonized QC alone cannot establish unchanged source BOLD.
    # A byte-identical copy can use the original evaluation receipt.
    for candidate in (image, shared):
        if candidate is None or not candidate.is_file():
            continue
        stamp = _stamp(candidate)
        try:
            _verify_image(stamp, record["output_sha256"], idx["cache"])
        except ValueError:
            continue
        result = _receipt(row, source, candidate, "reuse", baseline, achieved, files, record["tools"],
                          input_hashes=record["input_hashes"], output_sha256=record["output_sha256"],
                          evaluation_receipt=str(receipt))
        _require(result["output"] == stamp, "Output changed during verification")
        return result
    raise ValueError("No image matches verified evaluation digest")


def lookup(row, index):
    """Choose a verified target image or report why a new one is needed."""
    source = _source(row)
    _check_geometry(row, row["bold"])
    key = source["label"]
    filename = f"{key}_space-{SPACE}_desc-smoothToFWHM6_bold.nii.gz"
    image = index["root"] / "runs" / key / filename
    shared = index["harmonized"] / row["subject"] / row["session"] / "func" / filename
    if row["task"] != "sharedreward" or not shared.is_file():
        shared = None
    try:
        if "unavailable" in index:
            raise ValueError(index["unavailable"])
        result = _reuse(row, index, source, image, shared)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, csv.Error, nib.filebasedimages.ImageFileError) as exc:
        result = dict(status="missing", source=source, reason=str(exc))
    if shared is not None:
        result["harmonized_candidate"] = str(shared)
    return result


def _run(cmd, cwd, name):
    fds = tuple(int(fd) for fd in os.environ.get("DEN_LOCK_FDS", "").split(",") if fd)
    with (cwd / f"{name}.log").open("x") as err:
        result = subprocess.run(cmd, cwd=cwd, text=True, stdout=subprocess.PIPE, stderr=err,
                                pass_fds=fds, check=True)
    (cwd / f"{name}.txt").write_text(result.stdout)
    return result.stdout


def _tool_info(directory):
    tools = {}
    for name in TOOLS:
        path = shutil.which(name)
        _require(path, f"Missing {name}")
        tools[name] = dict(path=str(Path(path).resolve()), sha256=_digest(path))
    version = _run(["afni", "-ver"], directory, "afni-version")
    text = version.strip() or (directory / "afni-version.log").read_text().strip()
    _require(text, "Missing AFNI version")
    return tools, text.splitlines()[0].replace("\t", " ")


def _measure(path, mask, directory, stage, version):
    folder = directory / stage
    folder.mkdir()
    stdout = _run(["bash", str(CODE / "measure_smoothness.sh"), "--input", str(path),
                   "--mask", str(mask)], folder, "3dFWHMx")
    numeric = []
    for line in stdout.splitlines():
        words = line.split()
        if len(words) >= 4:
            try:
                numeric.append([float(v) for v in words[:4]])
            except ValueError:
                continue
    _require(len(numeric) >= 2, "Missing paired classic/ACF measurement")
    values = _metrics(dict(zip(METRICS, numeric[-2] + numeric[-1]), afni_version=version))
    record = dict(input=str(path), mask=str(mask), **values)
    with (directory / f"{stage}.tsv").open("x", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(record), delimiter="\t")
        writer.writeheader()
        writer.writerow(record)
    return values


def _finite(path):
    data = nib.load(path, keep_file_open=True)
    for i in range(0, data.shape[-1], 16):
        _require(np.isfinite(data.dataobj[..., i:i + 16]).all(), "Nonfinite AFNI input or output")


def ensure(row, candidate, directory):
    """Run once under the caller's output lock. Never repair or replace a frozen derivative."""
    source = _source(row)
    _require(candidate["source"] == source, "Canonical source changed since preflight")
    if candidate["status"] == "reuse":
        validate(row, candidate)
        return candidate
    _require(candidate["status"] == "missing", "Unknown smoothing plan")
    directory = Path(directory).absolute()
    directory.mkdir(parents=True, exist_ok=True)
    image, mask = Path(row["bold"]).absolute(), Path(row["mask"]).absolute()
    _check_geometry(row, image)
    tools, version = _tool_info(directory)
    before = _measure(image, mask, directory, "before", version)
    evidence = [directory / "before.tsv", CODE / "measure_smoothness.sh"]
    if before[COMBINED] > UPPER:
        raise NeedsReview(f"Baseline {before[COMBINED]} mm exceeds {UPPER} mm, see before.tsv")
    if before[COMBINED] >= TARGET:
        status, after = "passthrough", before
    else:
        status = "generated"
        blur = directory / "blur"
        blur.mkdir()
        _run(["bash", str(CODE / "smooth_to_target.sh"), "--input", str(image),
              "--mask", str(mask)], blur, "3dBlurToFWHM")
        image = blur / "smoothToFWHM6.nii.gz"
        _check_geometry(row, image)
        after = _measure(image, mask, directory, "after", version)
        evidence.extend([directory / "after.tsv", CODE / "smooth_to_target.sh"])
    _finite(image)
    result = _receipt(row, source, image, status, before, after, _metadata(evidence), tools,
                      output_sha256=_digest(image), reuse_unavailable=candidate["reason"])
    validate(row, result)
    return result


def validate(row, receipt):
    """Validate against a sealed receipt. A file or FEAT directory alone never suffices."""
    source = _source(row)
    image = Path(receipt["bold"])
    _require(source == receipt["source"] and _stamp(image) == receipt["output"],
             "Stale source, mask or output")
    _require(_check_geometry(row, image) == receipt["geometry"], "Smoothing geometry changed")
    files = receipt["metadata_sha256"]
    _require(files and files == _metadata(files), "Stale smoothing evidence")
    before, after = (_metrics(receipt[key]) for key in ("before", "after"))
    _require(receipt["target_mm"] == TARGET and receipt["blurmaster"] == "default"
             and receipt["outside_band"] == (not LOWER <= after[COMBINED] <= UPPER),
             "Wrong target, method or achieved-smoothness flag")
    if receipt["status"] == "passthrough":
        _require(receipt["method"] == "passthrough" and source["input_bold"] == receipt["output"]
                 and TARGET <= before[COMBINED] <= UPPER and before == after,
                 "Invalid target-compatible passthrough")
    else:
        _require(receipt["status"] in {"reuse", "generated"} and before[COMBINED] < TARGET
                 and receipt["method"] == "3dBlurToFWHM" and source["input_bold"] != receipt["output"],
                 "Invalid smoothing method or source")
