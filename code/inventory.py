"""Discover the live RF1 acquisition union and apply upstream governance.

Keep all returned records private. Source approvals and technical readiness are
different gates; imaging QC flags and age never decide either gate.
"""
from __future__ import annotations

import csv
import json
import math
import os
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from itertools import groupby
from pathlib import Path
import re

from common import fingerprint

TASKS = ("doors", "socialdoors", "sharedreward", "trust")
KEY = ("subject", "session", "task", "run")
SPACE = "MNI152NLin6Asym"
STEM = re.compile(r"^(sub-\d{5})_(ses-\d{2,})_task-([a-zA-Z0-9]+)_run-(\d+)(_.+)$")


def sha(path):
    return fingerprint(path)["sha256"]


def table(path, required):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream, delimiter="\t")
        fields = reader.fieldnames or ()
        if not set(required) <= set(fields) or len(fields) != len(set(fields)):
            raise ValueError(f"Invalid table header in {path.name}")
        for row in reader:
            if None in row or None in row.values():
                raise ValueError(f"Ragged row in {path.name}")
            yield row


def subject(value):
    identifier = value.removeprefix("sub-")
    if not re.fullmatch(r"\d{5}", identifier):
        raise ValueError("Invalid RF1 participant identifier")
    return "sub-" + identifier


def session(value):
    identifier = value.removeprefix("ses-")
    if not identifier.isdigit():
        raise ValueError("Invalid RF1 visit identifier")
    return "ses-" + identifier.zfill(2)


def key(row):
    run = row["run"].removeprefix("run-")
    if not run.isdigit() or not row["task"]:
        raise ValueError("Invalid RF1 task/run key")
    return subject(row["subject"]), session(row["session"]), row["task"], str(int(run))


def indexed(records, index):
    result = {}
    for row in records:
        k = index(row)
        if k in result:
            raise ValueError("Duplicate key in an upstream table")
        result[k] = row
    return result


def number(value):
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def age(value):
    m = re.fullmatch(r"(\d+(?:\.\d+)?)([YM]?)", (value or "").strip())
    if not m or number(m[1]) is None:
        return None
    return round(float(m[1]) / 12, 2) if m[2] == "M" else float(m[1])


def metadata(path):
    try:
        data = json.loads(path.read_text())
    except (ValueError, FileNotFoundError):
        return {}
    return data if isinstance(data, dict) else {}


def _settled(upstream):
    """Resolve binding baseline dispositions not yet in the holds TSV.

    Inputs are the reviewed clauses at the audited Linux2 revision. Never
    hard-code, publish or log participant keys or rationale. Stop on a changed
    contract instead of dropping a restriction. Exclude no follow-up by analogy.
    """
    docs = upstream / "docs"
    reward = (docs / "sharedreward-source-validity.md").read_text()
    decisions = (docs / "open-decisions.md").read_text()
    repairs = (docs / "behavior-source-repairs.md").read_text()
    first = re.findall(r"For `(\d{5})`, \*\*exclude Shared Reward run 1 and retain run 2\*\*", reward)
    other = re.findall(r"^- `(\d{5})` [^\n]*invalidates both Shared Reward\s+runs and Trust run 1", decisions, re.M)
    missing = repairs.partition("### Confirmed unavailable or intrinsically invalid")[2].split("\n\n**")[0]
    if len(first) != 1 or len(other) != 1 or first == other:
        raise ValueError("Unrecognized upstream settled dispositions, review governance before continuing")
    result = {(subject(first[0]), "ses-01", "sharedreward", "1")}
    for task, run in (("sharedreward", "1"), ("sharedreward", "2"), ("trust", "1")):
        result.add((subject(other[0]), "ses-01", task, run))
    # One unavailable Trust slot has since become a Shared Reward acquisition.
    # Only its old Trust key is blocked, never the reconstructed reward runs.
    for label, expected in (("Shared Reward", 2), ("Trust", 4)):
        clause = missing.partition("- " + label + ":")[2].split("\n- ")[0]
        matches = re.findall(r"`(\d{5})` run (\d+)", clause)
        if len(matches) != expected:
            raise ValueError("Upstream source-availability contract changed, review before continuing")
        result.update((subject(s), "ses-01", label.replace(" ", "").lower(), r) for s, r in matches)
    return result


def _trust_contract(upstream):
    """Validate certification for exported runs, without imposing a historical run list."""
    base = upstream / "qc/trust_analysis"
    provenance = json.loads((base / "provenance.json").read_text())
    for name in ("source_exclusions", "run_eligibility"):
        if sha(base / f"{name}.tsv") != provenance[name + "_sha256"]:
            raise ValueError("Stale Trust certification digest")
    excluded = {subject(r["participant_id"]) for r in table(base / "source_exclusions.tsv", ["participant_id"])}
    fields = ("participant_id", "session", "run", "events_sha256", "source_excluded", "structural_status")
    trust = indexed(table(base / "run_eligibility.tsv", fields),
                    lambda r: key(dict(r, subject=r["participant_id"], task="trust")))
    for k, row in trust.items():
        if row["source_excluded"].lower() != str(k[0] in excluded).lower():
            raise ValueError("Inconsistent upstream Trust certification")
    return trust, excluded


def _governance(roots, tasks):
    upstream = Path(roots["upstream"])
    roster = indexed(table(Path(roots["bids"]) / "participants.tsv", ["participant_id"]),
                     lambda r: subject(r["participant_id"]))
    if not roster:
        raise ValueError("Empty BIDS roster")
    excluded = set()
    for entry in Path(roots["exclusions"]).iterdir():
        match = re.match(r"Smith-SRA-(\d{5})(?:-|$)", entry.name)
        if match:
            if not entry.is_dir():
                raise ValueError("Unreadable or malformed exclusion entry")
            excluded.add(subject(match[1]))
    hold_table = upstream / "code/task_availability_holds.tsv"
    blocked = set(indexed(table(hold_table, (*KEY, "reason", "evidence")), key))
    if tasks.intersection({"sharedreward", "trust"}):
        blocked |= _settled(upstream)
    trust, trust_excluded = _trust_contract(upstream) if "trust" in tasks else ({}, set())
    sources = [upstream / "qc/run_disposition.tsv", upstream / "qc/run_disposition_reviews.tsv"]
    if os.getenv("RF1_RUN_DISPOSITIONS"):
        sources.append(Path(os.environ["RF1_RUN_DISPOSITIONS"]))
    for index, path in enumerate(sources):
        if index < 2 and not path.exists() and not path.is_symlink():
            continue
        records = indexed(table(path, (*KEY, "decision", "reason", "evidence")), key)
        for k, r in records.items():
            if (r["decision"] not in {"include", "review", "exclude", "unavailable"}
                    or not r["reason"].strip() or not r["evidence"].strip()):
                raise ValueError("Invalid reviewed disposition")
            if r["decision"] != "include":
                blocked.add(k)
    return roster, excluded, blocked, trust, trust_excluded


def _subject_files(item):
    name, sub = item
    result = defaultdict(lambda: defaultdict(list))
    if not sub.is_dir():
        return result
    for ses in sub.iterdir():
        if not re.fullmatch(r"ses-\d{2,}", ses.name) or not ses.is_dir():
            continue
        folder = ses / "func"
        if not folder.is_dir():
            continue
        for path in folder.iterdir():
            match = STEM.fullmatch(path.name)
            if not match or match[3] not in TASKS:
                continue
            s, v, task, run, suffix = match.groups()
            if (s, v) != (sub.name, ses.name):
                raise ValueError("Task filename disagrees with its containing directory")
            k = s, v, task, str(int(run))
            if name == "bids":
                if suffix == "_events.tsv":
                    result[k]["events"].append(path)
                elif suffix.endswith("_events.tsv"):
                    result[k]["extra_events"].append(path)
                elif re.fullmatch(r"(?:_echo-\d+)?(?:_part-mag)?_bold\.nii\.gz", suffix):
                    result[k]["raw"].append(path)
                elif re.fullmatch(r"(?:_echo-\d+)?(?:_part-mag)?_bold\.json", suffix):
                    result[k]["acquisition"].append(path)
            elif suffix.endswith(("_bold.nii.gz", "_mask.nii.gz", "_timeseries.tsv", "_timeseries.json")):
                entry = result[k]
                pattern = rf"(?:_part-mag)?_space-{SPACE}(?:_res-[0-9A-Za-z]+)?_desc-preproc_bold\.nii\.gz"
                if re.fullmatch(pattern, suffix):
                    entry["bold"].append(path)
                elif re.fullmatch(r"(?:_part-mag)?_desc-confounds_timeseries\.tsv", suffix):
                    entry["confounds"].append(path)
    return result


def _acquisitions(roots, workers):
    # Recognize events-only, derivative-only, raw-only and incomplete runs.
    # Use iterdir so inaccessible directories cause errors, not silent omissions.
    result = defaultdict(lambda: defaultdict(list))
    folders = []
    for name in ("bids", "fmriprep"):
        root = Path(roots[name]).resolve(strict=True)
        folders.extend((name, sub) for sub in root.iterdir() if re.fullmatch(r"sub-\d{5}", sub.name))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for subset in pool.map(_subject_files, folders):
            for key, fields in subset.items():
                # Keep derivative-only entries even when there are no canonical fields.
                entry = result[key]
                for field, paths in fields.items():
                    entry[field].extend(paths)
    if not result:
        raise ValueError("No RF1 runs discovered")
    return result


def _present(path):
    return path.is_file() and path.stat().st_size > 0


def _single(paths, field, issues):
    if len(paths) > 1:
        issues.append(f"ambiguous_{field}")
    elif not paths or not _present(paths[0]):
        issues.append(f"missing_{field}")
    return str(paths[0]) if len(paths) == 1 else ""


def _fmriprep_version(info):
    generated = info.get("GeneratedBy") or []
    pipeline = info.get("PipelineDescription")
    if isinstance(generated, list):
        for p in [*generated, pipeline]:
            if isinstance(p, dict) and str(p.get("Name", "")).lower() == "fmriprep" and p.get("Version"):
                return str(p["Version"])
    return "unknown"


def _acquisition(paths, qc_era):
    # Restrict to approved metadata. No dates, IDs or free-text descriptions.
    acquisition = []
    eras = set()
    for path in sorted(paths):
        source = metadata(path)
        software = str(source.get("SoftwareVersions", "")).upper()
        eras.update(e for e in ("E11", "XA30", "XA60") if e in software)
        info = {k: number(source.get(k)) for k in (
            "RepetitionTime", "EchoTime", "FlipAngle", "MultibandAccelerationFactor",
            "EffectiveEchoSpacing", "TotalReadoutTime", "MagneticFieldStrength")}
        direction = source.get("PhaseEncodingDirection")
        if direction in ("i", "i-", "j", "j-", "k", "k-"):
            info["PhaseEncodingDirection"] = direction
        acquisition.append(info)
    if qc_era in ("E11", "XA30", "XA60"):
        eras.add(qc_era)
    return next(iter(eras)) if len(eras) == 1 else "unknown", acquisition


def discover(roots, workers=1):
    found = _acquisitions(roots, workers)
    roster, excluded, blocked, trust, trust_excluded = _governance(roots, {k[2] for k in found})
    qc_root = Path(roots["upstream"]) / "qc"
    qc, eras = (indexed(table(p, KEY), key) if p.exists() else {}
                for p in (qc_root / "run_qc.tsv", qc_root / "scanner_era/run_metrics.tsv"))
    version = _fmriprep_version(metadata(Path(roots["fmriprep"]) / "dataset_description.json"))
    visits = {}
    if os.getenv("RF1_VISIT_AGES"):
        visits = indexed(table(Path(os.environ["RF1_VISIT_AGES"]), ("participant_id", "session_id", "age")),
                         lambda r: (subject(r["participant_id"]), session(r["session_id"])))

    def prepare(k, files, sessions):
        s, v, task, run = k
        issues, warnings = [], []
        row = dict(zip(KEY, k), approved=True, issues=issues, warnings=warnings,
                   fmriprep_version=version, scanner_era="unknown", acquisition=[],
                   baseline_age=None, visit_age=None, sex=None, mean_fd=None, tsnr=None, coverage=None)
        if s in excluded or s not in roster or k in blocked or (task == "trust" and s in trust_excluded):
            issues.append("source_blocked")
        certificate = trust.get(k)
        if certificate and certificate["structural_status"] != "pass":
            issues.append("trust_structural_hold")
        if issues:
            row.update(approved=False, bold="", raw_bold="", mask="", events="", confounds="", confounds_json="")
            return row
        for field in ("events", "bold", "confounds"):
            row[field] = _single(files[field], field, issues)
        for extra in files["extra_events"]:
            # HeuDiConv emits empty, sometimes header-only, imaging templates.
            with extra.open(encoding="utf-8-sig", newline="") as stream:
                if (not re.search(r"_part-(mag|phase)_events\.tsv$", extra.name)
                        or next(csv.DictReader(stream, delimiter="\t"), None) is not None):
                    issues.append("noncanonical_events")
                    break
        raw = [p for p in files["raw"] if "_echo-2_" in p.name] or files["raw"]
        row["raw_bold"] = str(raw[0]) if len(raw) == 1 else ""
        if not raw:
            warnings.append("no_raw_bold")
        elif len(raw) > 1:
            warnings.append("ambiguous_raw_bold")
        if certificate:
            event = Path(row["events"])
            if not _present(event) or sha(event) != certificate["events_sha256"]:
                row["approved"] = False
                issues.append("trust_certification_mismatch")
        elif task == "trust":
            warnings.append("outside_trust_export")
        mask = row["bold"].replace("_desc-preproc_bold.nii.gz", "_desc-brain_mask.nii.gz")
        row["mask"] = mask
        if not mask or not _present(Path(mask)):
            issues.append("missing_mask")
        tsv = row["confounds"]
        sidecar = Path(tsv).with_suffix(".json") if tsv else None
        row["confounds_json"] = str(sidecar) if sidecar else ""
        if not sidecar or not _present(sidecar):
            row["confounds_json"] = ""
            warnings.append("missing_confounds_json")
        if row["bold"] and tsv:
            stem = Path(row["bold"]).name.split("_space-")[0]
            if Path(tsv).name.split("_desc-")[0] != stem:
                issues.append("confound_identity_mismatch")
        if row["bold"]:
            info = metadata(Path(row["bold"].removesuffix(".nii.gz") + ".json"))
            run_version = _fmriprep_version(info)
            row.update(fmriprep_version=version if run_version == "unknown" else run_version,
                       version_source="dataset" if run_version == "unknown" else "run")
        row["scanner_era"], row["acquisition"] = _acquisition(files["acquisition"], eras.get(k, {}).get("software_era"))
        if s not in sessions:
            path = Path(roots["bids"]) / s / f"{s}_sessions.tsv"
            sessions[s] = (indexed(table(path, ["session_id"]), lambda r: session(r["session_id"]))
                           if path.exists() else {})
        baseline = age(roster[s].get("age"))
        visit = visits.get((s, v), sessions[s].get(v, {}))
        sex = roster[s].get("sex")
        row.update(baseline_age=baseline, sex=sex if sex in ("F", "M", "O") else None,
                   visit_age=age(visit.get("age")) if visit.get("age") else baseline if v == "ses-01" else None)
        metrics = qc.get(k, {})
        row.update(mean_fd=number(metrics.get("fd_mean")), tsnr=number(metrics.get("tsnr")),
                   coverage=number(metrics.get("brain_coverage_pct")), qc_present=bool(metrics))
        for flag in ("fd_mean_outlier", "tsnr_outlier", "brain_coverage_outlier"):
            row[flag] = {"true": True, "false": False, "1": True, "0": False}.get(metrics.get(flag, "").lower())
        return row

    def visit_rows(items):
        sessions = {}
        return [prepare(k, files, sessions) for k, files in items]

    # Keep each subject's session lookup local to one worker, and preserve sorted order.
    batches = [list(group) for _, group in groupby(sorted(found.items()), key=lambda item: item[0][0])]
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return [row for batch in pool.map(visit_rows, batches) for row in batch]
