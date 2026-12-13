"""Discover and freeze a session-aware inventory. No model fits or smoothing here."""
from __future__ import annotations

import gzip
import os
import platform
import re
import shutil
import subprocess
import sys
import traceback
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import nibabel
import numpy as np
import psutil
import pandas

import MakeConfounds
import inventory
import models
import records
import spatial
from common import (GIB, PROJECT, PIPES, REPOS, WORK, code_state, digest, freeze, git, group,
                    load_plan, read, rid, safe_child, sha, table, verify, write)


def numerical_threads():
    # Inspect the actual loaded BLAS and OpenMP pools when the runtime supports it.
    try:
        from threadpoolctl import threadpool_info
    except ImportError:
        return None
    pools = [{k: pool.get(k) for k in ("internal_api", "version", "num_threads")}
             for pool in threadpool_info()]
    if any((pool["num_threads"] or 0) > 1 for pool in pools):
        raise RuntimeError("Unexpected nested BLAS or OpenMP threads")
    return pools


def dependencies(roots):
    if sys.version_info < (3, 10):
        raise RuntimeError("Use Python 3.10 or later")
    for name in (*REPOS, "bids", "fmriprep", "exclusions", "scratch"):
        if not Path(roots[name]).is_dir():
            raise FileNotFoundError(f"Missing {name} directory")
    fsl = Path(os.environ["FSLDIR"])
    if not (fsl / "etc/flirtsch/ident.mat").is_file():
        raise ValueError("Missing FSL identity transform")
    tools = {}
    for name in ("feat", "feat_model", "film_gls", "flameo", "fsl_sub", "fslmaths", "afni",
                 "3dBlurToFWHM", "3dFWHMx"):
        exe = shutil.which(name)
        if not exe:
            raise FileNotFoundError(f"Missing executable {name}")
        tools[name] = dict(path=str(Path(exe).resolve()), sha256=sha(exe))
    config = subprocess.check_output(["fsl_sub", "--show_config"], text=True)
    if not re.search(r"^method:\s+shell\s*$", config, re.M):
        raise RuntimeError("Require local synchronous fsl_sub shell backend")
    def version(*args):
        return subprocess.check_output(args, stderr=subprocess.STDOUT, text=True).strip()
    return dict(tools=tools, numeric_pools=numerical_threads(), fsl=(fsl / "etc/fslversion").read_text().strip(),
                afni=version("afni", "-ver").splitlines()[0],
                fsl_sub=version("fsl_sub", "--version"), backend="shell",
                python=platform.python_version(), numpy=np.__version__, pandas=pandas.__version__,
                nibabel=nibabel.__version__, psutil=psutil.__version__)


def scan(roots, workers=1):
    print("Checking acquisition inventory with", workers, "readers", flush=True)
    rows = sorted(inventory.discover(roots, workers), key=rid)
    if len(set(map(rid, rows))) != len(rows) or not rows:
        raise ValueError("Empty inventory or duplicate BIDS keys")

    def fingerprint(row):
        row["id"] = rid(row)
        row["source"] = {}
        if row["approved"]:
            row["source"] = freeze(row[k] for k in ("bold", "mask", "events", "confounds",
                                                    "confounds_json", "raw_bold") if row.get(k) and Path(row[k]).is_file())
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for n, _ in enumerate(pool.map(fingerprint, rows), 1):
            if n % 250 == 0 or n == len(rows):
                print("Checked source runs", n, "of", len(rows), flush=True)
    return rows


def prepare(row, folder, idx, roots):
    row["eligible"] = []
    if row["issues"] or not row["approved"]:
        if row["approved"] and row.get("confounds"):
            try:
                row["nuisance"] = MakeConfounds.audit_only(row, roots)
            except (ValueError, FileNotFoundError):
                row["issues"].append("confound_audit_unavailable")
        return row
    directory = safe_child(folder, "inputs", row["id"])
    directory.mkdir(parents=True)
    step = "geometry"
    try:
        row.update(spatial.geometry(row["bold"], row["mask"]))
        step = "confounds"
        nuisance = row["nuisance"] = MakeConfounds.prepare(row, directory / "nuisance", roots)
        variants = nuisance["variants"]
        if not variants:
            row["issues"].append("no_valid_variants")
            return row
        if len({v["common_sha256"] for v in variants.values()}) != 1:
            raise RuntimeError("Unequal common nuisance matrices")
        step = "events"
        row["ev"] = models.prepare_events(row, directory / "ev")
        step = "smoothing_lineage"
        row["candidate"] = spatial.lookup(row, idx)
        row["prepared"] = freeze(p for p in directory.rglob("*") if p.is_file())
        verify(row["source"])
        row["eligible"] = [p for p in PIPES if p in variants]
    except (ValueError, OSError, EOFError, KeyError, nibabel.filebasedimages.ImageFileError) as exc:
        if isinstance(exc, OSError) and not isinstance(exc, (FileNotFoundError, gzip.BadGzipFile)):
            raise
        row["issues"].append("invalid_" + step)
        (directory / "diagnostic.txt").write_text(traceback.format_exc())
    return row


def pilot_groups(rows):
    """Cover observed conditions with whole participant/session/measure groups."""
    groups = defaultdict(list)
    for row in rows:
        if row["eligible"]:
            groups[group(row)].append(row)
    tags = {}
    for key, cohort in groups.items():
        features = set()
        for r in cohort:
            t = r["task"]
            features.update((t, attr) for attr in (r["session"], r.get("scanner_era") or "unknown",
                             r["candidate"]["status"], *r["eligible"], *r["ev"]["empty"]))
        features.add((key[2], tuple(sorted(r["task"] for r in cohort))))
        for p in PIPES:
            tasks = sorted(r["task"] for r in cohort if p in r["eligible"])
            if tasks:
                features.add((key[2], p, tuple(tasks)))
        tags[key] = features
    uncovered = set().union(*tags.values())
    selected = []
    while uncovered:
        chosen = max(sorted(tags), key=lambda k: len(tags[k] & uncovered))
        selected.append(chosen)
        uncovered.difference_update(tags[chosen])
    return selected


def estimate(rows, roots):
    cache = fits = scratch = l2 = 0
    counts = Counter()
    for row in rows:
        if not row["eligible"]:
            continue
        size = int(np.prod(row["shape"])) * 4
        count = len(row["eligible"])
        if row["candidate"]["status"] == "missing":
            cache += size
        # Filtered data, residuals, intermediate/preprocessed series, stats and registration.
        fits += count * (size * 3 + size // row["nvols"] * (12 * models.NCON[row["task"]] + 32))
        scratch = max(scratch, size * 5)
        l2 += count * size // row["nvols"] * 32
        counts.update((row["task"], row["session"], p) for p in row["eligible"])
    return dict(cache_bytes=cache, l1_bytes=fits, l2_allowance_bytes=l2,
                scratch_per_worker=scratch, derivative_free=shutil.disk_usage(roots["output"]).free,
                scratch_free=shutil.disk_usage(roots["scratch"]).free,
                total_estimate=cache + fits + l2, l1_jobs=sum(counts.values()),
                jobs_by_task_session_pipeline=[[*k, n] for k, n in sorted(counts.items())])


def preview(rows, folder, fds):
    # Never pass the preview to feat. An unavailable smoothed path is reserved only for feat_model.
    seen = set()
    for r in rows:
        for p in r["eligible"]:
            key = (r["task"], p)
            if key in seen:
                continue
            seen.add(key)
            d = folder / "preview" / "_".join(key)
            conf = r["nuisance"]["variants"][p]["path"]
            models.render_l1(r, r["ev"], r["candidate"].get("bold", d / "pending.nii.gz"),
                             conf, d / "preview.feat", d / "design.fsf")
            with (d / "preview.log").open("w") as log:
                subprocess.run(["feat_model", str(d / "design"), conf], check=True, cwd=d,
                               stdout=log, stderr=subprocess.STDOUT, pass_fds=fds)
            models.check_design(r, r["ev"], conf, d / "design")
            if not all((d / f"design.{ext}").stat().st_size > 0 for ext in ("mat", "con")):
                raise ValueError("Empty feat_model preview")


def inventory_report(rows, folder):
    table(folder / "inventory.tsv", [{k: v for k, v in r.items() if k not in
          ("source", "nuisance", "candidate", "ev", "prepared")} |
          {"smoothing": r.get("candidate", {}).get("status"),
           "variant_issues": r.get("nuisance", {}).get("issues"),
           "empty_evs": r.get("ev", {}).get("empty")} for r in rows])
    write(folder / "confound-audit.json", MakeConfounds.audit_summary(rows))
    write(folder / "preparation-issues.json", dict(Counter(
        issue for row in rows for issue in row["issues"])))
    counts = Counter(discovered=len(rows), approved=sum(r["approved"] for r in rows),
                     participants=len({r["subject"] for r in rows}),
                     visits=len({group(r)[:2] for r in rows}),
                     eligible=sum(bool(r["eligible"]) for r in rows),
                     fewer_than_six=sum(bool(r.get("nuisance", {}).get("audit", {}).get("fewer_than_six"))
                                        for r in rows))
    counts["ineligible"] = counts["discovered"] - counts["eligible"]
    for row in rows:
        if row.get("candidate", {}).get("status") == "reuse":
            counts["reuse"] += 1
        elif row["eligible"]:
            counts["missing_smoothing"] += 1
        for p in row["eligible"]:
            counts[f"planned_{row['task']}_{p[:2]}"] += 1
    return counts


def candidate_inventory(idx, rows, workers=1):
    # Bind the plan to the upstream per-run evidence, even when a reuse is unavailable.
    def evidence(row):
        if not row["approved"] or not row["bold"]:
            return {}
        label = Path(row["bold"]).name.split("_space-")[0].removesuffix("_part-mag")
        name = f"{label}_space-{spatial.SPACE}_desc-smoothToFWHM6_bold.nii.gz"
        base = idx["root"] / "runs" / label
        paths = [base / "receipt.json", base / "after.tsv", base / name]
        if row["task"] == "sharedreward":
            paths.append(idx["harmonized"] / row["subject"] / row["session"] / "func" / name)
        return freeze(p for p in paths if p.is_file())

    states = {}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for files in pool.map(evidence, rows):
            states.update(files)
    return digest(states)


def preflight(roots, tools, workers, fds):
    if tuple(MakeConfounds.PIPELINES) != PIPES:
        raise ValueError("Pipeline configuration mismatch")
    state = code_state()
    revision = git("rev-parse", "HEAD")
    rows = scan(roots, workers)
    identity = dict(roots=roots, tools=tools, code=state, inventory_sha256=digest(rows),
                    pipelines=read(PROJECT / "config/pipelines.json"),
                    references={k: git("rev-parse", "HEAD", root=roots[k]) for k in REPOS},
                    templates=freeze((PROJECT / "templates").glob("*.fsf")))
    idx = spatial.index(roots)
    identity["spatial_evidence"] = {k: {"sha256": v} for k, v in idx.get("files", {}).items()}
    identity["candidate_inventory"] = candidate_inventory(idx, rows, workers)
    # Upstream aggregate-only commits must not trigger another cohort of FEAT fits.
    name = digest({k: v for k, v in identity.items() if k != "references"})[:16]
    folder = safe_child(WORK, name)
    if (folder / "seal.json").is_file():
        plan = load_plan(folder)
        verify_plan(plan, roots, tools, rows, workers=workers, observed=identity["candidate_inventory"])
        print("Using verified frozen plan", name)
    else:
        if folder.exists():
            folder.rename(WORK / f"incomplete-{name}-{time.time_ns()}")
        folder.mkdir()
        print("Preparing", len(rows), "discovered runs under", folder, flush=True)
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for n, _ in enumerate(pool.map(lambda r: prepare(r, folder, idx, roots), rows), 1):
                if n % 100 == 0:
                    print("Audited", n, "runs", flush=True)
        counts = inventory_report(rows, folder)
        if not counts["eligible"]:
            raise ValueError(f"No technically eligible runs. Inspect {folder}/inventory.tsv")
        storage = estimate(rows, roots)
        write(folder / "estimate.json", storage)
        preview(rows, folder, fds)
        plan = dict(**identity, id=name, revision=revision, rows=rows, counts=counts,
                    storage=storage, pilot=pilot_groups(rows))
        write(folder / "plan.json", plan)
        write(folder / "seal.json", {"sha256": digest(plan)})
    write(folder / "last-preflight.json", {"revision": revision, "references": identity["references"]})
    write(WORK / "current.json", {"plan": name})
    records.save(folder, plan["revision"], "preflight", "passed", plan["counts"])
    report = plan["storage"]
    print("Frozen plan", name, "| estimated GiB", round(report["total_estimate"] / GIB),
          "| free GiB", shutil.disk_usage(roots["output"]).free // GIB)
    print("Private inventory, storage estimates and confound audit:", folder)
    return plan


def verify_plan(plan, roots, tools, rows=None, *, workers=1, observed=None):
    if plan["roots"] != roots or plan["tools"] != tools or plan["code"] != code_state():
        raise ValueError("Changed roots, tools or workflow. Run preflight for a new plan.")
    verify_inputs(plan, roots, rows, workers=workers, observed=observed)
    if "parent" in plan:
        verify(plan["parent"]["files"])


def verify_inputs(plan, roots, rows=None, *, workers=1, observed=None):
    """Recheck frozen sources, governance, spatial evidence, templates and prepared inputs."""
    if rows is None:
        rows = scan(roots, workers)
        observed = None
    if digest(rows) != plan["inventory_sha256"]:
        raise ValueError("Inputs, eligibility or inventory changed. Run preflight for a new plan.")
    if observed is None:
        print("Checking smoothing inventory", flush=True)
        observed = candidate_inventory(spatial.index(roots), rows, workers)
    if observed != plan["candidate_inventory"]:
        raise ValueError("Upstream smoothing inventory changed. Run preflight again.")
    verify(plan["templates"])
    verify(plan["spatial_evidence"])
    prepared = [row["prepared"] for row in plan["rows"] if row["eligible"]]
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for n, _ in enumerate(pool.map(verify, prepared), 1):
            if n % 250 == 0 or n == len(prepared):
                print("Checked prepared runs", n, "of", len(prepared), flush=True)
    return observed
