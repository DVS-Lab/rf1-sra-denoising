"""Paired P2 NAcc changes and age slopes on one matched P0/P1/P2 cohort."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from xml.etree.ElementTree import ParseError

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", type=Path)
    parser.add_argument("revision")
    parser.add_argument("--readers", type=int, default=8, choices=range(1, 13))
    parser.add_argument("--publish", action="store_true")
    args = parser.parse_args()
    # The archive contains the release module only under code/. Load all workflow
    # definitions from the actual parent checkout that created the sealed plan.
    sys.path.insert(0, str(args.base.resolve(strict=True) / "code"))
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "code"))

import numpy as np
import nibabel as nib

import common
import nacc_release as release
import pairs
import p01_group as group
from p01_group import require
import p01_followup as follow


def extract(items, reader, workers, rows, rois):
    """Read all three estimates once. Keep exactly the same voxels in both contrasts."""
    visits = []
    for i, (item, product) in enumerate(group.stream(items, reader, workers), start=1):
        subject, session, fixed, triple = item
        values, mask = product
        require(values.shape[0] == 3, "Expected three pipelines")
        entry = group.region(values, mask, rois)
        if entry is not None:
            sides, coverage = entry
            age = follow.scan_age(rows, triple[common.PIPES[0]]["members"])
            visits.append((subject, session, fixed, age, sides, coverage))
        if i % 100 == 0 or i == len(items):
            print("  Checked", i, "of", len(items), "visits", flush=True)
    return visits


def estimate(visits, eligible, ref, seed):
    """Use the original estimators with reference first and P2 second."""
    require(ref in (0, 1), "Unknown comparator")
    paired, obs = [], []
    for subject, session, fixed, age, sides, coverage in visits:
        both = sides[:, [ref, 2]]
        paired.append((subject, both, coverage, fixed))
        delta = float(both[:, 1].mean() - both[:, 0].mean())
        obs.append((subject, session, age, delta, fixed))
    r = group.statistics(paired, seed)
    a = follow.moderation(obs)
    baseline = follow.moderation(obs, baseline=True)
    fixed = follow.moderation(obs, fixed_only=True)
    require("delta" in r and r["dz"] is not None and all("slope" in fit for fit in (a, baseline, fixed)),
            "Insufficient variation for the paired difference or age model")
    effect = dict(eligible=eligible, visits=r["visits"], l2_visits=r["l2_visits"], n=r["n"],
                  reference_mean=r["p0"], p2_mean=r["p1"], change=r["delta"], lower=r["lower"],
                  upper=r["upper"], sd_change=r["sd_delta"], dz=r["dz"], p=r["p"],
                  left_change=r["left"], right_change=r["right"], full_n=r["complete_mask"]["n"],
                  full_change=r["complete_mask"]["delta"], l2_n=r["fixed_only"]["n"],
                  l2_change=r["fixed_only"]["delta"])
    age = dict(n=a["n"], visits=a["visits"], missing_age_visits=len(obs) - a["visits"],
               slope=a["slope"], hc3_se=a["se"], lower=a["low"], upper=a["high"], p=a["p"],
               baseline_n=baseline["n"], baseline_slope=baseline["slope"],
               l2_n=fixed["n"], l2_slope=fixed["slope"])
    return effect, age


def analyze(folder, rois, workers):
    plan, status, visits, final = pairs.index(folder)
    require(final and plan["code"] == common.code_state(), "Expected the complete original P0-P2 handoff")
    require(common.PIPES[:3] == ("P0-noacompcor", "P1-acompcor6", "P2-wmcsf"), "Unexpected pipelines")
    rows = {r["id"]: r for r in plan["rows"]}
    groups = {task: [] for task in group.TASKS}
    for visit in visits:
        for task, pair in visit.items():
            triple = follow.add_p2(pair, status, rows)
            require(len(triple) == 3, "Missing P2 fit for a matched P0/P1 estimate")
            e = triple[common.PIPES[0]]
            groups[task].append((e["subject"], e["session"], e["analysis_level"] == "L2", triple))

    def reader(item):
        return group.read_pair(plan, status, rows, item[3], include_p2=True)

    effects, age = {}, {}
    for i, (task, label) in enumerate(group.TASKS.items()):
        items = sorted(groups[task], key=lambda v: v[:2])
        require(items and len({v[:2] for v in items}) == len(items), "Missing or duplicated visit")
        print(label, flush=True)
        kept = extract(items, reader, workers, rows, rois)
        for ref, pair in enumerate(release.PAIRS):
            key = task, pair
            effects[key], age[key] = estimate(kept, len(items), ref, group.SEED + i)
    return effects, age


def source_check(base, revision):
    """Match the analysis modules to the pinned Git objects before processing."""
    require(re.fullmatch("[a-f0-9]{40}", revision), "Invalid analysis revision")
    scripts = [("docs/" + name, Path(__file__).with_name(name)) for name in
               ("p2_nacc.py", "p01_followup.py", "p01_group.py", "p01_report.py", "pairs.py")]
    scripts.append(("code/nacc_release.py", Path(release.__file__)))
    for name, file in scripts:
        raw = subprocess.check_output(["git", "-C", str(base), "show", revision + ":" + name],
                                      stderr=subprocess.PIPE)
        require(raw == file.read_bytes(), "Archived analysis code changed")


def run(base, revision, workers, publish):
    require(base == common.PROJECT, "Use the original checkout and the pinned analysis archive")
    source_check(base, revision)
    if publish:
        release.check_destination(base)
    folder = common.current()
    require(os.environ.get("FSLDIR"), "Use an FSL-enabled terminal")
    rois, atlas = group.atlas(os.environ["FSLDIR"])
    state = common.freeze([folder / name for name in
                           ("seal.json", "latest-handoff.json", "latest.json", "progress.json")])
    method = dict(analysis=revision, plan=folder.name, handoff=state, atlas=atlas,
                  seed=group.SEED, bootstraps=group.BOOTSTRAPS, sign_draws=group.FLIPS,
                  coverage_per_side=.8, python=sys.version.split()[0],
                  numpy=np.__version__, nibabel=nib.__version__)
    out = common.safe_child(common.WORK, "p2-nacc-" + common.digest(method)[:16])
    with common.lock(common.WORK / "p2-nacc.lock"):
        if out.exists():
            print("Checking the completed aggregate cache", flush=True)
            meta = common.read(out / "receipt.json")
            files = {name: (out / Path(name).name).read_text(encoding="utf-8") for name in release.PATHS}
            require(meta == dict(method=method, digest=common.digest(files)), "Aggregate cache has changed")
        else:
            print("Checking the completed handoff | NAcc voxels L/R", atlas["voxels"],
                  "| readers", workers, flush=True)
            effects, ages = analyze(folder, rois, workers)
            files = release.render(effects, ages)
            require(common.current() == folder, "Original plan changed")
            common.verify(state)
            partial = Path(tempfile.mkdtemp(dir=common.WORK, prefix=".p2-nacc-"))
            for name, text in files.items():
                (partial / Path(name).name).write_text(text, encoding="utf-8")
            common.write(partial / "receipt.json", dict(method=method, digest=common.digest(files)))
            partial.rename(out)
        release.validate_files(files)
        print("Local aggregate results", out, flush=True)
        print(files[release.REPORT], flush=True)
        if publish:
            commit = release.publish(base, files, revision)
            print("Verified the three aggregate files on main", commit, flush=True)
            print("https://github.com/DVS-Lab/rf1-sra-denoising/tree/main/" + release.DIRECTORY)


if __name__ == "__main__":
    os.umask(0o077)
    common.single_thread()
    try:
        run(args.base.resolve(), args.revision, args.readers, args.publish)
    except subprocess.CalledProcessError as exc:
        raise SystemExit(f"Git {exc.cmd[3]} failed. Check GitHub access and retry the same block. "
                         "Saved analyses are reused.") from None
    except (OSError, ValueError, RuntimeError, KeyError, IndexError, TypeError, ParseError) as exc:
        msg = str(exc) if isinstance(exc, ValueError) and "/" not in str(exc) and "sub-" not in str(exc) else type(exc).__name__
        raise SystemExit("P2 NAcc analysis or publication stopped. " + msg) from None
