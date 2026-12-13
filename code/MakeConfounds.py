"""Build four nuisance variants from original fMRIPrep TSVs, with private audits.

Only the fMRIPrep columns participate in selection. Optional historical evidence
is inspected separately and cannot select runs, columns or values for a fit.
"""
from __future__ import annotations

from collections import Counter, defaultdict
import hashlib
import io
import json
import math
from pathlib import Path
import re

import nibabel as nib
import numpy as np
import pandas as pd

from common import PIPES, PROJECT, encode, rid, sha

SPEC = json.loads((PROJECT / "config/pipelines.json").read_text())
PIPELINES = tuple(SPEC)
P0, P1, P2, P3 = PIPES
LITERAL = [f"a_comp_cor_{i:02d}" for i in range(6)]
MOTION = ["trans_x", "trans_y", "trans_z", "rot_x", "rot_y", "rot_z", "framewise_displacement"]
COMPONENT = re.compile(r"[acw]_comp_cor_(\d+)")
MASK_PREFIX = {"WM": "w_comp_cor_", "CSF": "c_comp_cor_"}

if (PIPELINES != PIPES or SPEC[P0]["tissue"] or SPEC[P1]["tissue"] != LITERAL
        or SPEC[P2]["tissue"] != ["white_matter", "csf"]
        or SPEC[P3] != {"masks": ["WM", "CSF"], "components_per_mask": 5}):
    raise ValueError("The pipeline configuration does not match the four approved conditions")


def _strict_object(items):
    data = dict(items)
    if len(data) != len(items):
        raise ValueError("Duplicate JSON key")
    return data


def _metadata(path):
    if not path or not Path(path).is_file():
        return {}, "missing"
    try:
        info = json.loads(Path(path).read_text(), object_pairs_hook=_strict_object)
        if isinstance(info, dict):
            return info, "ok"
    except ValueError:
        pass
    return {}, "malformed"


def _mask(label):
    if not isinstance(label, str):
        return "unknown"
    normalized = re.sub(r"[\s_-]", "", label.lower())
    return {"wm": "WM", "whitematter": "WM", "csf": "CSF", "cerebrospinalfluid": "CSF",
            "combined": "combined", "wm+csf": "combined", "csf+wm": "combined"}.get(normalized, "unknown")


def _component(raw, position):
    if not isinstance(raw, dict):
        raw = {}
    result = {"mask": _mask(raw.get("Mask")), "tsv_position": position}
    for name in ("Mask", "Method", "Retained", "VarianceExplained", "CumulativeVarianceExplained", "SingularValue"):
        value = raw.get(name)
        if isinstance(value, str) or isinstance(value, (int, float)) and math.isfinite(value):
            result[name] = value
    return result


def _fractions(selected, components):
    # Fractions from different PCA decompositions have different denominators.
    groups = defaultdict(list)
    for name in selected:
        info = components.get(name)
        if info and info["mask"] != "unknown":
            groups[info["mask"]].append(info.get("VarianceExplained"))
    return {mask: math.fsum(values) for mask, values in groups.items()
            if all(type(x) in (int, float) and 0 <= x <= 1 for x in values)
            and math.fsum(values) <= 1.00001}


def _read(path, nvols):
    data = Path(path).read_bytes()
    lines = data.decode("utf-8-sig").splitlines()
    if nvols is None:
        nvols = len(lines) - 1
    if not lines or len(lines) != nvols + 1:
        raise ValueError("BOLD/confound row mismatch")
    names = lines[0].split("\t")
    if (len(set(names)) != len(names) or "" in names or any(line.count("\t") != len(names) - 1 for line in lines[1:])):
        raise ValueError("Malformed confounds table")
    if not set(MOTION) <= set(names):
        raise ValueError("Missing common motion or framewise displacement column")
    common = MOTION + [c for c in names if c.startswith("cosine")] + [
        c for c in names if c.startswith("non_steady_state")]
    components = [c for c in names if COMPONENT.fullmatch(c)]
    desired = common + components + SPEC[P2]["tissue"]
    frame = pd.read_csv(io.BytesIO(data), sep="\t", usecols=lambda c: c in desired)
    if len(frame) != nvols or not len(frame):
        raise ValueError("Incorrect number of parsed confound observations")
    matrix = frame[common].apply(pd.to_numeric, errors="raise")
    if matrix.isna().all().any():
        raise ValueError("Unobserved common nuisance column")
    missing = matrix.isna().sum().to_dict()
    base = matrix.fillna(0).to_numpy(dtype=float)
    if not np.isfinite(base).all():
        raise ValueError("Nonfinite common nuisance series")
    tissue, invalid = {}, {}
    for name in components + SPEC[P2]["tissue"]:
        if name not in frame:
            continue
        series = pd.to_numeric(frame[name], errors="coerce").to_numpy(dtype=float)
        if not np.isfinite(series).all() or np.ptp(series) == 0:
            invalid[name] = "invalid_or_constant"
        else:
            tissue[name] = series
    return common, components, names, base, tissue, invalid, missing, hashlib.sha256(data).hexdigest()


def _selections(components, tissue, json_status):
    eligible = {P0: []}
    issues = {}
    for pipeline in (P1, P2):
        columns = SPEC[pipeline]["tissue"]
        if all(c in tissue for c in columns):
            eligible[pipeline] = columns
        else:
            issues[pipeline] = "incomplete_literal_six" if pipeline == P1 else "missing_or_invalid_mean_tissue"
    if json_status != "ok":
        issues[P3] = f"{json_status}_confounds_json"
    else:
        selected = []
        n = SPEC[P3]["components_per_mask"]
        for mask in SPEC[P3]["masks"]:
            valid = [c for c, info in components.items() if c in tissue and info["mask"] == mask]
            choices = [c for c in valid if c.startswith(MASK_PREFIX[mask])]
            # Older exports number all decompositions under a_comp_cor. Use
            # one complete, sidecar-confirmed series per mask in either format.
            if len(choices) < n:
                choices = [c for c in valid if c.startswith("a_comp_cor_")]
            if len(choices) < n:
                issues[P3] = f"insufficient_{mask.lower()}_components"
                break
            selected.extend(choices[:n])
        if P3 not in issues:
            eligible[P3] = selected
    return eligible, issues


def _matches(actual, expected):
    """FEAT can demean and rescale nuisance columns. Test each observed series."""
    if actual.shape != expected.shape or not np.isfinite(actual).all():
        return False
    x = actual - actual.mean(axis=0)
    y = expected - expected.mean(axis=0)
    scale = np.linalg.norm(x, axis=0)
    ref = np.linalg.norm(y, axis=0)
    return bool((scale > 0).all() and (ref > 0).all()
                and np.allclose(x / scale, y / ref, atol=1e-5, rtol=1e-4))


def _history(row, roots, base, tissue):
    """Read only documented fMRIPrep prefix and corresponding FEAT columns."""
    if not roots.get("upstream"):
        return []
    stem = rid(row)
    up = Path(roots["upstream"])
    s, v, task, run = (row[x] for x in ("subject", "session", "task", "run"))
    matrix = up / "derivatives/fsl/confounds_tedana" / s / f"{stem}_desc-TedanaPlusConfounds.tsv"
    matrices = [matrix] + sorted((up / "work").glob(
        f"no-tedana-*/confounds/{stem}_desc-FmriprepOnlyConfounds.tsv"))
    folder = roots.get("socdoors" if task in ("doors", "socialdoors") else task)
    fits = defaultdict(list)
    reports = []
    if folder:
        pattern = f"fsl*/{s}/{v}/L1_task-{task}_{v}_model-1_type-act_run-{run}_sm*.feat/design.fsf"
        for fsf in sorted((Path(folder) / "derivatives").glob(pattern)):
            try:
                text = fsf.read_text()
                link = re.search(r'^\s*set confoundev_files\(1\)\s+"([^"]+)"', text, re.M)
                if not link:
                    raise ValueError()
                path = (fsf.parent / link[1]).resolve()
                local = fsf.with_name("confoundevs.txt")
                if not (path.is_relative_to(up.resolve()) and path.name in (
                        matrix.name, f"{stem}_desc-FmriprepOnlyConfounds.tsv")):
                    if not local.is_file() or local.is_symlink():
                        raise ValueError()
                    path = local
                if path not in matrices:
                    matrices.append(path)
                fits[path].append((fsf, text))
            except (ValueError, OSError):
                reports.append({"design": str(fsf), "status": "unresolved_design_link"})
    literal = [c for c in LITERAL if c in tissue]
    for path in matrices:
        if not path.is_file() and not fits[path]:
            continue
        record = {"matrix": str(path), "designs": [], "status": "unverified_prefix"}
        reports.append(record)
        try:
            # Historical files can contain fewer literal columns than the current TSV.
            # Anchor their identity to the entire ordered motion/cosine/steady-state block.
            with path.open() as stream:
                width = len(stream.readline().split())
            limit = min(len(literal) + base.shape[1], width)
            if limit < base.shape[1]:
                continue
            actual = np.loadtxt(path, ndmin=2, usecols=range(limit))
            if len(actual) != len(base):
                continue
            offsets = [j for j in range(limit - base.shape[1] + 1)
                       if np.allclose(actual[:, j:j + base.shape[1]], base, atol=1e-12, rtol=1e-10)]
            if len(offsets) != 1:
                continue
            observed_names = []
            for col in actual[:, :offsets[0]].T:
                matches = [c for c in literal if np.allclose(col, tissue[c], atol=1e-12, rtol=1e-10)]
                if len(matches) != 1 or matches[0] in observed_names:
                    break
                observed_names.append(matches[0])
            if len(observed_names) != offsets[0]:
                continue
            record.update(status="verified_prefix", literal_columns=observed_names)
        except (ValueError, OSError):
            continue
        for fsf, text in fits[path]:
            design = fsf.with_name("design.mat")
            check = {"path": str(design), "status": "unverified_design"}
            record["designs"].append(check)
            try:
                start = int(re.search(r"^set fmri\(evs_real\)\s+(\d+)", text, re.M)[1])
                body = design.read_text().split("/Matrix", 1)[1]
                if not observed_names or not re.search(r"^set fmri\(confoundevs\)\s+1\b", text, re.M):
                    continue
                observed = np.loadtxt(io.StringIO(body), ndmin=2, usecols=range(start, start + len(observed_names)))
                if _matches(observed, actual[:, :len(observed_names)]):
                    check.update(status="verified_design", literal_columns=observed_names,
                                 design_sha256=sha(design), fsf_sha256=sha(fsf))
            except (TypeError, IndexError, ValueError, OSError):
                pass
    return reports


def _save(path, data):
    if path.is_symlink() or (path.exists() and path.read_bytes() != data):
        raise ValueError("Stale nuisance product, use a new frozen plan")
    if not path.exists():
        with path.open("xb") as stream:
            stream.write(data)


def _inspect(row, roots, nvols, historical=None):
    tsv = row["confounds"]
    sidecar = row.get("confounds_json")
    common, available, names, base, tissue, invalid, missing, digest = _read(tsv, nvols)
    metadata, status = _metadata(sidecar)
    components = {}
    for c in sorted(available, key=lambda c: int(COMPONENT.fullmatch(c)[1])):
        info = components[c] = _component(metadata.get(c), names.index(c))
        method = str(info.get("Method", "aCompCor")).lower()
        if str(info.get("Retained", True)).lower() == "false" or method != "acompcor":
            invalid[c] = "inconsistent_component_metadata"
            tissue.pop(c, None)
        info["valid"] = c in tissue
    audit = dict(rows=len(base), ordered_components=list(components), requested=LITERAL,
                 available=[c for c in LITERAL if c in available],
                 valid_literal_count=sum(c in tissue for c in LITERAL), components=components,
                 fewer_than_six=sum(c in available for c in LITERAL) < 6,
                 json_status=status, invalid=invalid, fmriprep_version=row.get("fmriprep_version", "unknown"),
                 historical=_history(row, roots, base, tissue) if historical is None else historical)
    return common, base, tissue, missing, digest, audit


def audit_only(row, roots):
    """Describe an available TSV without implying BOLD alignment or preparing a fit."""
    if not row.get("approved"):
        raise ValueError("Source approval required for audit")
    audit = _inspect(row, roots, None)[-1]
    return dict(audit=audit, variants={}, issues={})


def prepare(row, directory, roots, *, pipelines=PIPES, historical=None):
    """Write matrices once to a unique run directory and verify their common block."""
    directory = Path(directory).resolve()
    if any(directory.is_relative_to(Path(roots[k]).resolve()) for k in (
            "upstream", "bids", "fmriprep", "socdoors", "sharedreward", "trust", "exclusions") if roots.get(k)):
        raise ValueError("Cannot write nuisance matrices into source trees")
    if row.get("raw_bold"):
        image = nib.load(row["raw_bold"])
        if (len(image.shape) != 4 or image.shape[3] != row["nvols"]
                or not math.isclose(float(image.header.get_zooms()[3]), row["tr"], abs_tol=1e-4)):
            raise ValueError("BIDS/fMRIPrep volume count or TR mismatch")
    if any(m.get("RepetitionTime") is not None
           and not math.isclose(m["RepetitionTime"], row["tr"], abs_tol=1e-4)
           for m in row.get("acquisition", [])):
        raise ValueError("BIDS sidecar and preprocessed header disagree on TR")
    sidecar = row.get("confounds_json")
    common, base, tissue, missing, digest, audit = _inspect(row, roots, int(row["nvols"]), historical)
    components, status = audit["components"], audit["json_status"]
    selected, issues = _selections(components, tissue, status)
    common_hash = hashlib.sha256(base.astype("<f8").tobytes()).hexdigest()
    meta_hash = sha(sidecar) if sidecar and Path(sidecar).is_file() else None
    directory.mkdir(parents=True, exist_ok=True)
    variants = {}
    for pipeline, extra in selected.items():
        if pipeline not in pipelines:
            continue
        columns = extra + common
        matrix = np.column_stack([*(tissue[c] for c in extra), base])
        target = directory / (pipeline + ".tsv")
        buffer = io.StringIO()
        np.savetxt(buffer, matrix, delimiter="\t", fmt="%.17g")
        _save(target, buffer.getvalue().encode())
        actual = np.loadtxt(target, ndmin=2)
        if not np.array_equal(actual, matrix) or not np.array_equal(actual[:, len(extra):], base):
            raise ValueError("Nuisance export changed numeric values")
        info = dict(pipeline=pipeline, path=str(target), columns=columns, sidecar=str(target.with_suffix(".json")),
                    common_columns=common, common_sha256=common_hash, common_filled_zero=missing,
                    tissue_columns=extra, components={c: components[c] for c in extra if c in components},
                    variance_by_mask=_fractions(extra, components), nvols=len(matrix), matrix_sha256=sha(target),
                    source_tsv_sha256=digest, source_json_sha256=meta_hash,
                    json_status=status)
        _save(Path(info["sidecar"]), (encode(info) + "\n").encode())
        variants[pipeline] = info
    return dict(variants=variants, issues={p: issue for p, issue in issues.items() if p in pipelines},
                audit=audit)


def audit_summary(rows):
    """Descriptive run counts only. The detailed strata are private."""
    counts, history, masks = Counter(), Counter(), Counter()
    strata = defaultdict(Counter)
    for row in rows:
        result = row.get("nuisance") or {}
        if not result.get("audit"):
            continue
        audit = result["audit"]
        group = (row["task"], row["session"], row.get("scanner_era", "unknown"), audit["fmriprep_version"])
        by_group = strata[group]
        for target in (counts, by_group):
            target["audited"] += 1
            target["fewer_than_six"] += int(audit["fewer_than_six"])
            target["invalid_or_missing_literal_six"] += int(audit["valid_literal_count"] < 6)
            target["json_" + audit["json_status"]] += 1
            target["valid_literal_" + str(audit["valid_literal_count"])] += 1
            target.update(result["variants"].keys())
        for record in audit["historical"]:
            history[record["status"]] += 1
            for design in record.get("designs", []):
                history[design["status"]] += 1
                if design["status"] == "verified_design":
                    by_group["historical_design_literal_" + str(len(design["literal_columns"]))] += 1
        for name, variant in result["variants"].items():
            pattern = ",".join(variant["components"][c]["mask"] for c in variant["tissue_columns"]
                               if c in variant["components"])
            if pattern:
                masks[name + ":" + pattern] += 1
                by_group[name + ":" + pattern] += 1
    return dict(runs=dict(counts), historical_evidence=dict(history), anatomical_patterns=dict(masks),
                strata=[dict(task=t, session=s, scanner_era=e, fmriprep_version=v, counts=dict(c))
                        for (t, s, e, v), c in sorted(strata.items())])
