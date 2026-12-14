#!/usr/bin/env python3
"""RF1-SRA reward activation. Run with code/run_logged.sh in an FSL-enabled shell."""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import ExitStack
import json
import subprocess
import os
from pathlib import Path
import shutil
import sys
import time

from common import (GIB, WORK, current, git, load_plan, lock,
                    read, roots, safe_child, single_thread, write)

single_thread()
import records


def limit(value):
    if value == "auto":
        return value
    n = int(value)
    if n < 1:
        raise argparse.ArgumentTypeError("Expected auto or a positive worker count")
    return n


def arguments(argv):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("command", choices=["doctor", "preflight", "launch", "run", "pilot", "p3",
                                       "smoothing", "l1", "l2", "check", "status", "limit", "publish"])
    p.add_argument("--jobs", type=limit, default="auto", help="global limit, or live cap with limit")
    p.add_argument("--smooth-jobs", type=int)
    p.add_argument("--l2-jobs", type=int)
    p.add_argument("--reserve-cpu", type=int, default=2)
    p.add_argument("--reserve-gib", type=float, default=12)
    p.add_argument("--base-plan", type=Path, help="parent plan directory for the P3 follow-up")
    p.add_argument("--overlap", action="store_true",
                   help="fit P3 from sealed spatial inputs while the parent finishes")
    p.add_argument("--resume-patient", action="store_true",
                   help="sealed P3 only, wait through pressure and recover interrupted attempts")
    p.add_argument("--stage", choices=["smoothing", "l1", "l2"], default="l2", help="check through stage")
    p.add_argument("--retry", action="append", default=[], metavar="JOB_ID",
                   help="archive and retry this failed/unmarked job only, repeatable")
    args = p.parse_args(argv)
    if (args.command == "p3") != (args.base_plan is not None):
        p.error("p3 requires --base-plan, which applies only to p3")
    if args.overlap and args.command != "p3":
        p.error("--overlap applies only to p3")
    if args.resume_patient and args.command != "p3":
        p.error("--resume-patient applies only to p3")
    if args.retry and args.command not in ("doctor", "run", "pilot", "smoothing", "l1", "l2", "p3"):
        p.error("--retry requires a processing command for an existing plan")
    args.through = args.command if args.command in ("smoothing", "l1", "l2") else (
        args.stage if args.command == "check" else "l2")
    return args


def status(folder):
    print("Plan", folder)
    if (WORK / "failures/latest.json").is_file():
        last = WORK / "failures/latest.json"
        if not (folder / "latest.json").is_file() or last.stat().st_mtime_ns > (folder / "latest.json").stat().st_mtime_ns:
            print("A newer invocation failed, showing the last frozen plan.", read(last))
    for name in ("latest", "progress", "limit", "latest-handoff"):
        path = folder / f"{name}.json"
        if path.exists():
            print(name, json.dumps(read(path), indent=2))


def disk_guard(plan, queue):
    """Scale pilot disk use to pending fits. Keep a free-space margin on resume."""
    obs = []
    for stage, collection in (("smoothing", queue.smooth), ("l1", queue.l1), ("l2", queue.l2)):
        for marker in collection.values():
            if "parent" in plan and (stage == "smoothing" or marker["plan"] != plan["id"]):
                continue
            d = Path(marker["output"])
            size = sum(p.stat().st_blocks * 512 for p in d.rglob("*") if p.is_file() and not p.is_symlink())
            obs.append((stage, size))
    pilot_sum = Counter()
    for stage, size in obs:
        pilot_sum[stage] += size
    expected = plan["storage"]
    measured_l1 = sum(stage == "l1" for stage, _ in obs)
    per_job = pilot_sum["l1"] / max(1, measured_l1)
    pending = expected["l1_jobs"] - measured_l1
    root = Path(plan["roots"]["output"])
    existing = sum(1 for _ in (root / plan["id"] / "fsl").glob("*/*/*/*.feat.complete.json"))
    remaining = max(0, expected["l1_jobs"] - existing)
    extra = int(remaining * per_job * 1.25 + (expected["cache_bytes"] + expected["l2_allowance_bytes"])
                * remaining / max(expected["l1_jobs"], 1))
    free = shutil.disk_usage(root).free
    write(queue.history / "pilot-storage.json", dict(pilot_bytes=dict(pilot_sum), estimated_extra=extra,
          available=free, remaining_l1=remaining, outside_pilot=pending, peak_rss=queue.budget.estimates()))
    if remaining and free < extra + 2 * GIB:
        raise RuntimeError("Insufficient space for projected full run. See pilot-storage.json")


def run(plan, args, fds, budget, baseline=None, *, stack=None, workers=1):
    from preflight import verify_plan
    import handoff
    import membership
    import scheduler

    groups = membership.partition(plan["rows"])
    selected = {tuple(k) for k in plan["pilot"]}
    pilot = {k: groups[k] for k in groups if k in selected}
    queue = scheduler.Queue(plan, args, fds, budget, baseline=baseline)
    print("Private diagnostics and reports", queue.history, flush=True)
    full = args.command in ("run", "launch", "pilot")
    if full or (baseline is not None and pilot):
        queue.phase(pilot, True)
        handoff.verify_integrity(queue, workers)
        if args.overlap:
            baseline.check_pilot(queue)
        counts = handoff.report(queue, False)
        passed = queue.has_target_l1() and not queue.failures
        pilot_result = ("partial" if queue.reviews else "passed") if passed else "failed"
        records.save(queue.folder, plan["revision"], "p3_pilot" if baseline is not None else "pilot",
                     pilot_result, counts)
        if not passed or args.command == "pilot":
            return int(not passed or bool(queue.reviews))
        disk_guard(plan, queue)
        if not getattr(args, "resume_patient", False) or any(v.get("fresh") for v in queue.status.values()):
            verify_plan(plan, plan["roots"], plan["tools"], workers=workers)
        groups = {k: v for k, v in groups.items() if k not in selected}
    queue.phase(groups, False)
    if args.overlap:
        baseline.reconcile(queue, stack, workers)
    if queue.retries:
        raise ValueError("Unknown or unavailable retry keys, see private prior problems.json")
    handoff.verify_integrity(queue, workers)
    verify_plan(plan, plan["roots"], plan["tools"], workers=workers)
    counts = handoff.report(queue, args.through == "l2")
    stage = "full" if full else args.command
    missing_p3 = baseline is not None and not queue.has_target_l1()
    if missing_p3:
        print("No P3 fits qualified. See inventory.tsv and the eligibility reasons in this log.", flush=True)
    outcome = "partial" if queue.reviews or queue.failures or missing_p3 else "passed"
    records.save(queue.folder, plan["revision"], stage, outcome, counts)
    print("Reports", queue.history, "| inspect problems.json for scoped recovery")
    return int(outcome != "passed")


def record_failure(stage, exc):
    if isinstance(exc, (ImportError, FileNotFoundError, KeyError)):
        category = "dependency_error"
    elif isinstance(exc, subprocess.CalledProcessError):
        category = "tool_error"
    elif isinstance(exc, ValueError):
        category = "validation_error"
    elif isinstance(exc, OSError) or "space" in str(exc).lower():
        category = "storage_error"
    else:
        category = "workflow_error"
    records.save(safe_child(WORK, "failures"), git("rev-parse", "HEAD"), stage, "failed",
                 {"failures": 1, category: 1})


def main(argv=None):
    os.umask(0o077)
    args = arguments(argv)
    if args.command == "publish":
        records.publish()
        return 0
    if args.command == "status":
        if not (WORK / "current.json").exists():
            print("No sealed plan yet. See the private launch log.")
            if (WORK / "failures/latest.json").is_file():
                print(read(WORK / "failures/latest.json"))
            return 0
        status(current())
        return 0
    if args.command == "limit":
        write(current() / "limit.json", {"cap": None if args.jobs == "auto" else args.jobs})
        print("Updated live limit", args.jobs)
        return 0
    with ExitStack() as stack:
        project_fd = stack.enter_context(lock(safe_child(WORK, "project.lock"), wait=args.resume_patient))
        stage = "p3_preflight" if args.command == "p3" else "doctor"
        try:
            import preflight
            import resources
            baseline = None
            parent_fds = ()
            if args.command == "p3":
                import p3
                base = p3.parent_folder(args.base_plan)
                previous = p3.existing_plan(base)
                if args.resume_patient:
                    if not previous:
                        raise ValueError("Expected a sealed P3 plan for this parent")
                    done = current() / "latest-handoff.json"
                    if done.exists() and read(done).get("complete"):
                        print("P3 already complete. Checking handoff in the analysis stage.")
                        return 0
                if previous:
                    args.overlap = "smoothing_sha256" in previous["parent"]
                    print("Resuming P3 plan", previous["id"], flush=True)
                if args.overlap:
                    parent = load_plan(base)
                else:
                    base, parent, parent_fds = p3.wait_for_parent(args.base_plan, stack)
                paths = roots(parent["roots"])
                for dest in (Path(paths["output"]), WORK):
                    for source in (Path(parent["roots"]["output"]), base.parent):
                        if dest.is_relative_to(source) or source.is_relative_to(dest):
                            raise ValueError("P3 work and derivatives must be separate from the parent")
            else:
                paths = roots()
            out = Path(paths["output"])
            fds = (project_fd, *parent_fds, stack.enter_context(lock(safe_child(out, ".denoising.lock"))))
            tools = preflight.dependencies(paths)
            budget = resources.Budget(paths, args.jobs, args.reserve_cpu, args.reserve_gib,
                                      args.smooth_jobs, args.l2_jobs)
            time.sleep(.15)
            snapshot = budget.snapshot()
            print("Dependencies", json.dumps(tools, sort_keys=True), flush=True)
            print("Resources", json.dumps(snapshot, sort_keys=True), flush=True)
            if args.command == "doctor":
                return 0
            workers = max(1, min(8, snapshot["usable_cpus"] - args.reserve_cpu,
                                  8 if args.jobs == "auto" else args.jobs,
                                  (snapshot["available_bytes"] - budget.reserve_bytes) // GIB))
            if args.command == "p3":
                if args.overlap:
                    baseline = p3.SpatialInputs(base, parent, workers)
                    budget.parent_progress = base / "progress.json"
                else:
                    baseline = p3.ParentFits(base, parent)
            stage = "p3_preflight" if baseline is not None else "preflight"
            if args.command in ("preflight", "launch", "p3"):
                if baseline is not None:
                    plan = p3.prepare(baseline, paths, tools, workers, fds, previous)
                else:
                    plan = preflight.preflight(paths, tools, workers, fds)
                if args.command == "preflight":
                    return 0
            else:
                plan = load_plan(current())
                if "parent" in plan:
                    raise ValueError("Use the P3 launcher and its original parent plan to resume or validate")
                preflight.verify_plan(plan, paths, tools, workers=workers)
            stage = "full" if args.command in ("run", "launch") else args.command
            budget.scratch_per_worker = plan["storage"]["scratch_per_worker"]
            return run(plan, args, fds, budget, baseline, stack=stack, workers=workers)
        except Exception as exc:
            record_failure(stage, exc)
            raise


if __name__ == "__main__":
    sys.exit(main())
