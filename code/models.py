"""Canonical RF1 activation models, EVs, fixed effects and fitted-design audits.

See docs/source-model-audit.md for the sources of the model and validation logic.
The caller owns run selection, smoothing receipts, output locks and FEAT execution.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import os
import re
from collections import defaultdict
from functools import lru_cache
from pathlib import Path

import nibabel as nib
import numpy as np


ROOT = Path(__file__).resolve().parents[1]
DOORS = ("win", "loss", "decision", "decision-missed")
PARTNERS = ("computer", "friend", "stranger")
LABELS = {
    "doors": DOORS,
    "socialdoors": DOORS,
    "sharedreward": (
        *(f"event_{p}_{o}" for p in PARTNERS for o in ("punish", "reward")),
        *(f"event_{p}_neutral" for p in PARTNERS),
        "missed_decision", "missed_outcome", "friend_face", "stranger_face", "computer_non-face",
    ),
    "trust": (
        *(f"choice_{p}" for p in PARTNERS),
        *(f"outcome_{p}_{o}" for p in PARTNERS for o in ("defect", "recip")),
        "missed_trial",
    ),
}
OPTIONAL = {"decision-missed", "missed_trial", *LABELS["sharedreward"][6:11]}
NCON = {"doors": 4, "socialdoors": 4, "sharedreward": 34, "trust": 18}
MEASURES = {"combineddoors": "doors", "sharedreward": "sharedreward", "trust": "trust"}
PRIMARY = {
    "doors": (4, "win-loss", [1, -1, 0, 0]),
    "sharedreward": (10, "rew-pun", [-1, 1] * 3 + [0] * 8),
    "trust": (10, "rec-def", [0] * 3 + [-1, 1] * 3 + [0]),
}


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def primary(task):
    key = "doors" if task in ("socialdoors", "combineddoors") else task
    index, name, vector = PRIMARY[key]
    return dict(index=index, name=name, vector=list(vector),
                scaling="unit difference" if index == 4 else "sum of three partner differences")


def _trust_trials(rows):
    """Check explicit BIDS feedback. Never infer outcomes from the schedule."""
    by_id = defaultdict(list)
    for row in rows:
        label = row["trial_type"]
        if label.startswith("outcome_"):
            if "trust_value" in row:
                _require(float(row["trust_value"]) > 0, "feedback without positive investment")
            if "reciprocate" in row:
                _require(row["reciprocate"] == label.split("_")[-1], "inconsistent experienced outcome")
        if "trial_id" in row:
            _require(row["trial_id"] not in ("", "n/a"), "missing trial_id")
            by_id[row["trial_id"]].append(row)
    for trial in by_id.values():
        choices = [r for r in trial if r["trial_type"].startswith("choice_") or r["trial_type"] == "missed_trial"]
        outcomes = [r for r in trial if r["trial_type"].startswith("outcome_")]
        _require(len(choices) == 1 and len(outcomes) <= 1, "ambiguous Trust trial")
        choice = choices[0]
        label = choice["trial_type"]
        if label == "missed_trial":
            _require(not outcomes, "feedback after missed trial")
            continue
        if "trust_value" in choice:
            amount = float(choice["trust_value"])
            _require(math.isfinite(amount) and amount >= 0 and len(outcomes) == int(amount > 0),
                     "feedback inconsistent with Trust choice")
        if outcomes:
            _require(outcomes[0]["trial_type"].startswith(f"outcome_{label[7:]}_"),
                     "Trust partner mismatch")


def _event_contents(row):
    task = row["task"]
    by_label = {label: [] for label in LABELS[task]}
    with Path(row["events"]).open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream, delimiter="\t")
        fields = reader.fieldnames or []
        _require(len(fields) == len(set(fields)) and {"onset", "duration", "trial_type"} <= set(fields),
                 "missing or duplicate BIDS events columns")
        rows = list(reader)
    for event in rows:
        _require(None not in event and None not in event.values(), "malformed BIDS events row")
        onset, duration = float(event["onset"]), float(event["duration"])
        _require(math.isfinite(onset) and math.isfinite(duration) and duration >= 0, "invalid timing")
        _require(task != "sharedreward" or onset >= 0, "negative phase onset")
        label = event["trial_type"]
        if label in by_label:
            by_label[label].append(f"{onset:.15g}\t{duration:.15g}\t1\n")
    missing = [label for label, lines in by_label.items() if not lines and label not in OPTIONAL]
    _require(not missing, "missing required EVs: " + ", ".join(missing))
    if task == "trust":
        _trust_trials(rows)
    return {label: "".join(lines) for label, lines in by_label.items()}


def prepare_events(row, directory):
    """Write the shared EVs once. A genuinely empty slot has a zero-byte file."""
    directory = Path(directory).resolve()
    contents = _event_contents(row)
    directory.mkdir(parents=True, exist_ok=True)
    paths = []
    for label, data in contents.items():
        path = directory / f"run-{row['run']}_{label}.txt"
        if path.exists():
            _require(not path.is_symlink() and path.read_text() == data, "stale EV file")
        else:
            with path.open("x") as stream:
                stream.write(data)
        paths.append(str(path))
    return dict(files=paths, empty=[label for label, text in contents.items() if not text],
                counts={label: data.count("\n") for label, data in contents.items()})


def _settings(text):
    return {key: value.strip().strip('"') for key, value in
            re.findall(r"^set[ \t]+(\S+)[ \t]+([^\n]+)", text, re.M)}


def _check_numeric(settings, wanted):
    for field, value in wanted.items():
        key = f"fmri({field})"
        _require(key in settings and math.isclose(float(settings[key]), value, abs_tol=1e-6),
                 f"wrong {key}, expected {value}")


def _template(level, task):
    return ROOT / "templates" / f"L{level}_task-{task}_model-1_type-act.fsf"


def _contrast(settings, number, n, mode="real"):
    name = settings[f"fmri(conname_{mode}.{number})"]
    values = [float(settings[f"fmri(con_{mode}{number}.{i})"]) for i in range(1, n + 1)]
    return name, [int(v) if v.is_integer() else v for v in values]


@lru_cache(maxsize=4)
def _contract(task):
    settings = _settings(_template(1, task).read_text())
    n = len(LABELS[task])
    _check_numeric(settings, {"evs_orig": n, "evs_real": n, "ncon_orig": NCON[task],
                              "ncon_real": NCON[task], "smooth": 0})
    contrasts = []
    for i in range(1, NCON[task] + 1):
        pair = _contrast(settings, i, n)
        _require(pair == _contrast(settings, i, n, "orig"), "original and real contrasts differ")
        contrasts.append(pair)
    info = primary(task)
    _require(contrasts[info["index"] - 1] == (info["name"], info["vector"]), "reward contrast changed")
    return settings, contrasts


def crosswalk():
    """Return a deterministic TSV. Regenerate with python code/models.py."""
    stream = io.StringIO()
    writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
    writer.writerow(["acquired_task", "model", "cope", "contrast_name", "ev_names",
                     "contrast_vector", "contrast_scaling", "primary_reward", "l2_reward_measure"])
    for task, labels in LABELS.items():
        info = primary(task)
        for index, (name, vector) in enumerate(_contract(task)[1], 1):
            selected = info["index"] == index
            writer.writerow([task, "model-1", index, name, ",".join(labels),
                             json.dumps(vector, separators=(",", ":")),
                             info["scaling"] if selected else "native template weights", int(selected),
                             "combineddoors" if task.endswith("doors") else task])
    return stream.getvalue()


def _path(value):
    name = str(Path(value).absolute())
    _require(re.fullmatch(r"[a-zA-Z0-9./_+\-]+", name), "unsafe character in FEAT path")
    return name


def _fill(template, output, values):
    standard = Path(os.environ.get("FSLDIR", "/usr/local/fsl")) / "data/standard/MNI152_T1_2mm_brain"
    values.update(OUTPUT=_path(Path(output).with_suffix("")), STANDARD=_path(standard))
    return re.sub(r"@(\w+)@", lambda hit: str(values[hit.group(1)]), template)


def _write(fsf, text):
    fsf = Path(_path(fsf))
    fsf.parent.mkdir(parents=True, exist_ok=True)
    if fsf.exists():
        _require(not fsf.is_symlink() and fsf.read_text() == text, "conflicting FEAT design")
    else:
        with fsf.open("x") as stream:
            stream.write(text)


def _l1_text(row, events, bold, confounds, output):
    task = row["task"]
    _require(Path(output).suffix == ".feat", "expected .feat output")
    _require(float(row["tr"]) > 0 and math.isfinite(float(row["tr"])) and int(row["nvols"]) > 0,
             "invalid TR or volume count")
    values = dict(TR=format(float(row["tr"]), ".9g"), NVOLUMES=int(row["nvols"]),
                  DATA=_path(bold), CONFOUNDS=_path(confounds))
    contents = _event_contents(row)
    _require(len(events["files"]) == len(contents) and
             events["empty"] == [label for label, data in contents.items() if not data],
             "EV slots changed")
    for i, (label, data) in enumerate(contents.items(), 1):
        path = Path(events["files"][i - 1])
        _require(path.read_text() == data, f"EV differs from canonical BIDS timings: {label}")
        values[f"EV{i}"] = _path(path)
        values[f"SHAPE{i}"] = 3 if data else 10
    text = _fill(_template(1, task).read_text(), output, values)
    settings = _settings(text)
    _contract(task)
    _check_numeric(settings, {"level": 1, "analysis": 7, "featwatcher_yn": 0, "smooth": 0,
                              "norm_yn": 0, "temphp_yn": 0, "templp_yn": 0, "prewhiten_yn": 1,
                              "confoundevs": 1, "motionevs": 0, "regstandard_yn": 0, "mc": 0,
                              "paradigm_hp": 200 if task == "sharedreward" else 100})
    for i in range(1, len(contents) + 1):
        _check_numeric(settings, {f"tempfilt_yn{i}": 0, f"deriv_yn{i}": 0, f"convolve{i}": 3,
                                  f"shape{i}": values[f"SHAPE{i}"]})
    return text


def render_l1(row, events, bold, confounds, output, fsf):
    _write(fsf, _l1_text(row, events, bold, confounds, output))


def _l2_text(measure, inputs, output):
    task = MEASURES[measure]
    n = len(inputs)
    _require(n >= 2 and len({Path(p).resolve() for p in inputs}) == n, "need distinct L1 inputs")
    _require(Path(output).suffix == ".gfeat" and all(Path(p).suffix == ".feat" for p in inputs),
             "expected FEAT directories as inputs and a GFEAT directory as output")
    # A second guard at the FSF boundary for the production layout. The
    # manifest builder has already matched the constituent IDs across pipelines.
    paths = [Path(p).resolve() for p in inputs]
    if any(p.name.startswith("L1_task-") for p in paths):
        _require(len({p.parent for p in paths}) == 1, "mixed L2 subject, session, pipeline or plan")
        session = paths[0].parent.name
        labels = []
        for p in paths:
            match = re.fullmatch(r"L1_task-([a-z]+)_" + re.escape(session) +
                                 r"_model-1_type-act_run-([0-9]+)_smTo-6\.feat", p.name)
            _require(match is not None, "wrong L1 session or filename")
            labels.append((match[1], int(match[2])))
        expected = ["socialdoors", "doors"] if measure == "combineddoors" else [measure]
        _require({kind for kind, _ in labels} == set(expected) and len(set(labels)) == n and
                 labels == sorted(labels, key=lambda pair: (expected.index(pair[0]), pair[1])),
                 "wrong L2 task membership or order")
    template = _template(2, measure).read_text()
    if n > 2:
        template = re.sub(r"^set fmri\((npts|multiple)\) 2$", rf"set fmri(\1) {n}", template, flags=re.M)
        for i in range(3, n + 1):
            template += f'set feat_files({i}) "@INPUT{i}@"\nset fmri(evg{i}.1) 1\nset fmri(groupmem.{i}) 1\n'
    text = _fill(template, output, {f"INPUT{i}": _path(path) for i, path in enumerate(inputs, 1)})
    settings = _settings(text)
    _check_numeric(settings, {"level": 2, "mixed_yn": 3, "npts": n, "multiple": n, "inputtype": 1,
                              "ncopeinputs": NCON[task], "evs_real": 1, "evs_orig": 1,
                              "ncon_real": 1, "con_real1.1": 1, "smooth": 0})
    for i in range(1, n + 1):
        _check_numeric(settings, {f"evg{i}.1": 1, f"groupmem.{i}": 1})
    for i in range(1, NCON[task] + 1):
        _check_numeric(settings, {f"copeinput.{i}": int(i == primary(task)["index"])})
    return text


def render_l2(measure, inputs, output, fsf):
    _write(fsf, _l2_text(measure, inputs, output))


def link_identity(output):
    """Provide the lab's identity links on the pre-existing MNI grid."""
    directory = Path(output).resolve()
    identity = Path(os.environ["FSLDIR"]) / "etc/flirtsch/ident.mat"
    _require(np.array_equal(np.loadtxt(identity), np.eye(4)), "invalid FSL identity matrix")
    mean = directory / "mean_func.nii.gz"
    _require(mean.is_file(), "missing mean_func")
    reg = directory / "reg"
    _require(not reg.is_symlink(), "unexpected registration symlink")
    reg.mkdir(exist_ok=True)
    for name, source in (("example_func2standard.mat", identity), ("standard2example_func.mat", identity),
                         ("standard.nii.gz", mean)):
        link = reg / name
        if link.exists():
            _require(link.samefile(source), "conflicting registration file")
        else:
            link.symlink_to(source)


def _matrix(path):
    raw = path.read_text()
    _require("/Matrix" in raw, f"no FSL matrix in {path}")
    data = np.loadtxt(io.StringIO(raw.split("/Matrix", 1)[1]), ndmin=2)
    _require(np.isfinite(data).all(), f"nonfinite matrix in {path}")
    return data


def _hash(data):
    # Hash actual values in voxel or design order, independent of gzip timestamps.
    return hashlib.sha256(np.ascontiguousarray(data)).hexdigest()


def check_design(row, events, confounds, design):
    """Audit a feat_model prefix (without extension) or the fitted design prefix."""
    task = row["task"]
    n = len(LABELS[task])
    x = _matrix(Path(f"{design}.mat"))
    c = _matrix(Path(f"{design}.con"))
    nuisance = np.loadtxt(confounds, ndmin=2)
    _require(nuisance.shape[0] == int(row["nvols"]) and nuisance.shape[1] > 0 and
             np.isfinite(nuisance).all(), "invalid nuisance matrix")
    _require(x.shape == (int(row["nvols"]), n + nuisance.shape[1]) and
             c.shape == (NCON[task], x.shape[1]), "wrong fitted dimensions")
    # With temporal filtering disabled feat_model demeans the appended columns.
    demeaned = nuisance - nuisance.mean(axis=0)
    _require(np.allclose(x[:, n:], demeaned, atol=1e-7, rtol=1e-6), "fitted nuisance values or order changed")
    rank = int(np.linalg.matrix_rank(x))
    _require(x.shape[0] - rank > 1, "no residual degrees of freedom")
    names = dict(re.findall(r"^/ContrastName(\d+)[ \t]+([^\n]+)", Path(f"{design}.con").read_text(), re.M))
    projection = np.linalg.pinv(x) @ x
    empty = {i for i, name in enumerate(LABELS[task]) if name in events["empty"]}
    for i in range(n):
        _require(bool(np.all(x[:, i] == 0)) == (i in empty), f"unexpected EV support: {LABELS[task][i]}")
    neutral = {6, 7, 8} if task == "sharedreward" else set()
    zeroed, exceptions = [], []
    for i, (name, vector) in enumerate(_contract(task)[1], 1):
        _require(names.get(str(i), "").strip().strip('"') == name, f"design.con name mismatch: COPE{i}")
        support = set(np.flatnonzero(vector))
        intended = np.pad(vector, (0, x.shape[1] - n))
        # FSL may zero a pure, genuinely empty neutral contrast only.
        if support and support <= (neutral & empty) and np.all(c[i - 1] == 0):
            zeroed.append(i)
        else:
            _require(np.allclose(c[i - 1], intended, rtol=0, atol=1e-6), f"wrong fitted COPE{i} weights")
        if support & neutral:
            exceptions.append(i)
        else:
            _require(np.max(np.abs(intended - intended @ projection)) < 1e-5,
                     f"non-estimable COPE{i}")
    return dict(rank=rank, n_columns=int(x.shape[1]), neutral_zeroed=zeroed,
                neutral_exceptions=exceptions, task_design_sha256=_hash(x[:, :n]))


def _load(path, reference, extra_shape=()):
    image = nib.load(str(path))
    _require(image.shape == reference.shape[:3] + extra_shape and
             np.allclose(image.affine, reference.affine, rtol=0, atol=1e-4), f"geometry mismatch: {path}")
    return image


def _values(path, reference, mask=None):
    values = _load(path, reference).get_fdata(dtype=np.float32)
    _require(np.isfinite(values if mask is None else values[mask]).all(), f"nonfinite image: {path}")
    return values


def _maps(directory, reference, ncon, target, exceptions=(), *, fixed=False):
    mask_path = directory / "mask.nii.gz"
    mask = _values(mask_path, reference) > 0
    _require(mask.any(), "empty analysis mask")
    stats = directory / "stats"
    dof_file = stats / "dof"
    dof = None
    if not fixed or dof_file.is_file():
        dof = float(dof_file.read_text().strip())
        _require(math.isfinite(dof) and dof > 0, "invalid residual degrees of freedom")
    result = dict(mask_path=str(mask_path), mask_sha256=_hash(mask), dof=dof,
                  dof_path=str(dof_file) if dof is not None else None, design_path=str(directory / "design.mat"),
                  contrast_path=str(directory / "design.con"), feat_directory=str(directory))
    for number in range(1, ncon + 1):
        for kind in ("cope", "varcope", "zstat"):
            path = stats / f"{kind}{number}.nii.gz"
            if number in exceptions:
                # Retain and verify grid and presence even for unestimable neutral contrasts.
                _load(path, reference)
                continue
            values = _values(path, reference, mask)[mask]
            if kind == "varcope":
                _require((values >= 0).all() and (values > 0).any(), f"invalid variance: COPE{number}")
            if number == target:
                result[f"{kind}_path"] = str(path)
    result["all_contrasts"] = ncon
    return result, mask


def _check_identity(directory):
    reg = directory / "reg"
    for name in ("example_func2standard.mat", "standard2example_func.mat"):
        _require(np.array_equal(np.loadtxt(reg / name), np.eye(4)), "nonidentity registration")
    _require((reg / "standard.nii.gz").samefile(directory / "mean_func.nii.gz"), "wrong FEAT reference")


def validate_l1(row, events, confounds, output):
    """Verify timing, fitted model, native grid, maps and retained products."""
    directory = Path(output).resolve()
    task = row["task"]
    source = row.get("smoothed_bold", row["bold"])
    reference = nib.load(str(source))
    _require(len(reference.shape) == 4 and reference.shape[3] == int(row["nvols"]) and
             math.isclose(reference.header.get_zooms()[3], float(row["tr"]), abs_tol=1e-5),
             "BOLD dimensions or TR changed")
    expected = _l1_text(row, events, source, confounds, directory)
    _require(_settings((directory / "design.fsf").read_text()) == _settings(expected), "wrong fitted L1 FSF")
    _check_identity(directory)
    design = check_design(row, events, confounds, directory / "design")
    _require(np.array_equal(np.loadtxt(directory / "confoundevs.txt", ndmin=2),
                            np.loadtxt(confounds, ndmin=2)), "FEAT nuisance source mismatch")
    result, mask = _maps(directory, reference, NCON[task], primary(task)["index"], design["neutral_exceptions"])
    _require(result["dof"] < int(row["nvols"]), "impossible residual degrees of freedom")
    variance = directory / "stats/sigmasquareds.nii.gz"
    values = _values(variance, reference, mask)[mask]
    _require((values >= 0).all() and (values > 0).any(), "invalid residual variance")
    residuals = directory / "stats/res4d.nii.gz"
    if residuals.exists():
        _load(residuals, reference, (int(row["nvols"]),))
    mean = _values(directory / "mean_func.nii.gz", reference, mask)
    _require((mean[mask] > 0).any(), "invalid mean intensity")
    result.update(design, residual_variance_path=str(variance),
                  residual_timeseries_path=str(residuals) if residuals.exists() else None,
                  mean_func_sha256=_hash(mean), confounds_path=str(confounds))
    return result


def _check_stacks(child, reference, inputs, index, mask):
    """Confirm actual fixed-effect input order, variances and L1 DOF contributions."""
    n = len(inputs)
    values = {}
    for kind, filename in (("cope", "filtered_func_data"), ("varcope", "var_filtered_func_data"),
                           ("dof", "tdof_filtered_func_data")):
        stack = _load(child / f"{filename}.nii.gz", reference, (n,)).get_fdata(dtype=np.float32)
        if kind != "dof":
            values[kind] = stack[mask].astype(float)
        for i, parent in enumerate(inputs):
            if kind == "dof":
                expected = float((parent / "stats/dof").read_text().strip())
            else:
                registered = parent / f"reg_standard/stats/{kind}{index}.nii.gz"
                expected = _values(registered, reference, mask)[mask]
                native = _values(parent / f"stats/{kind}{index}.nii.gz", reference, mask)[mask]
                # Identity registration can incur interpolation round-off.
                scale = max(1.0, float(np.max(np.abs(native))))
                _require(np.allclose(native, expected, rtol=1e-4, atol=1e-4 * scale),
                         "identity transform changed L1 estimates")
            _require(np.allclose(stack[..., i][mask], expected, rtol=1e-6, atol=1e-6),
                     f"L2 {kind} stack mismatch at input {i + 1}")

    # On voxels where all variances are positive the FE model has a closed
    # form, independent of FSL's z conversion and effective DOF calculation.
    varcope = _values(child / "stats/varcope1.nii.gz", reference, mask)[mask]
    cope = _values(child / "stats/cope1.nii.gz", reference, mask)[mask]
    use = (values["varcope"] > 0).all(axis=1) & (varcope > 0)
    _require(use.any(), "no common positive-variance L2 voxels")
    precision = 1.0 / values["varcope"][use]
    variance = 1.0 / precision.sum(axis=1)
    mean = (values["cope"][use] * precision).sum(axis=1) * variance
    _require(np.allclose(variance, varcope[use], atol=1e-6, rtol=1e-4) and
             np.allclose(mean, cope[use], atol=1e-4, rtol=1e-4), "fixed-effects estimates differ from inputs")


def validate_l2(measure, inputs, output):
    """Check the actual selected COPE child and the all-ones fitted model."""
    directory = Path(output).resolve()
    expected = _l2_text(measure, inputs, directory)
    _require(_settings((directory / "design.fsf").read_text()) == _settings(expected), "wrong L2 FSF or parents")
    index = primary(measure)["index"]
    child = directory / f"cope{index}.feat"
    _require(list(directory.glob("cope*.feat")) == [child], "wrong GFEAT contrast mapping")
    for design in (directory, child):
        x = _matrix(design / "design.mat")
        c = _matrix(design / "design.con")
        group = _matrix(design / "design.grp")
        _require(x.shape == group.shape == (len(inputs), 1) and c.shape == (1, 1) and
                 np.all(x == 1) and np.all(c == 1) and np.all(group == 1), "wrong fixed-effects matrices")
    parents = [Path(p) for p in inputs]
    reference = nib.load(str(parents[0] / "mask.nii.gz"))
    result, mask = _maps(child, reference, 1, 1, fixed=True)
    intersection = np.ones(reference.shape, dtype=bool)
    for parent in parents:
        _check_identity(parent)
        intersection &= _values(parent / "reg_standard/mask.nii.gz", reference) > 0
    _require(np.array_equal(mask, intersection), "unexpected L2 mask")
    _check_stacks(child, reference, parents, index, mask)
    tdof = child / "stats/tdof_t1.nii.gz"
    values = _values(tdof, reference, mask)[mask]
    _require((values >= 0).all() and (values > 0).any(), "invalid L2 contrast DOF")
    result["design_dof_path"] = result["dof_path"]
    result["dof_path"] = str(tdof)
    result.update(rank=1, source_cope=index, lower_level_paths=[str(p) for p in parents])
    return result


if __name__ == "__main__":
    print(crosswalk(), end="")
