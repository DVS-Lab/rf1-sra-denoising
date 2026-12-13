"""Launch private paired cluster-extent tests on the original, completed RF1 handoff."""
from __future__ import annotations

import argparse
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from itertools import groupby, product
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", type=Path)
    parser.add_argument("revision")
    parser.add_argument("--worker-fd", type=int, help=argparse.SUPPRESS)
    args = parser.parse_args()
    sys.path.insert(0, str(args.base.resolve(strict=True) / "code"))

import nibabel as nib
import numpy as np

import common
import models
import pairs
import p01_followup
import p01_group as group
from p01_group import require
import randomise_stats as stats
import resources


def log(*message):
    print(time.strftime("%F %T"), *message, flush=True)


def cached(path):
    """Only accept a fully committed directory with unchanged contents."""
    if not path.exists():
        return None
    receipt = common.read(path / "complete.json")
    require(common.digest(receipt["data"]) == receipt["digest"], "Checkpoint digest changed")
    data = receipt["data"]
    common.verify({str(path / name): state for name, state in data["files"].items()})
    return data["meta"]


def commit(partial, path, meta):
    data = dict(meta=meta, files={p.name: common.fingerprint(p) for p in partial.iterdir() if p.is_file()})
    common.write(partial / "complete.json", dict(data=data, digest=common.digest(data)))
    partial.rename(path)


def staging(path):
    path.parent.mkdir(exist_ok=True, parents=True)
    return Path(tempfile.mkdtemp(prefix=f".{path.name}-", dir=path.parent))


def cohort(folder):
    plan, status, visits, final = pairs.index(folder)
    require(final and plan["code"] == common.code_state(), "Expected completed original handoff and code")
    require(tuple(common.PIPES[:3]) == ("P0-noacompcor", "P1-acompcor6", "P2-wmcsf"),
            "Unexpected pipelines")
    rows = {r["id"]: r for r in plan["rows"]}
    groups = {task: [] for task in group.TASKS}
    for visit in visits:
        for task, pair in visit.items():
            e = pair[common.PIPES[0]]
            triple = p01_followup.add_p2(pair, status, rows)
            require(len(triple) == 3, "P2 is missing for a matched P0/P1 estimate")
            groups[task].append((e["subject"], e["session"], e["analysis_level"], triple))
    for task, items in groups.items():
        items.sort(key=lambda v: v[:2])
        require(items and len({v[:2] for v in items}) == len(items), "Empty or duplicate visit")
        log(group.TASKS[task], "|", len(items), "matched visits |", len({v[0] for v in items}), "people")

    def reader(item):
        return group.read_pair(plan, status, rows, item[3], include_p2=True)

    return groups, reader


def stacks(task, items, reader, workers):
    """One volume per person, equal weighting of available matched visits at a voxel."""
    n = len({v[0] for v in items})
    require(n > 1 and 2 ** (n - 1) >= stats.permutations(), "Insufficient sign assignments")
    data = {pair: np.empty((*group.GRID, n), np.float32, order="F") for pair in stats.PAIRS}
    coverage = np.zeros(group.GRID, np.int32)
    order = []
    done = 0
    stream = group.stream(items, reader, workers)
    for i, (who, person) in enumerate(groupby(stream, key=lambda row: row[0][0])):
        sums = np.zeros((3, *group.GRID))
        counts = np.zeros(group.GRID, np.int32)
        sessions = []
        for (_, session, level, _), (values, mask) in person:
            sums += np.where(mask, values, 0)
            counts += mask
            sessions.append([session, level])
            done += 1
            if done % 50 == 0 or done == len(items):
                log(task, "| read", done, "of", len(items), "visits")
        order.append(dict(volume=i, subject=who, visits=sessions))
        coverage += counts > 0
        for pair, (a, b) in stats.PAIRS.items():
            data[pair][..., i] = (sums[a] - sums[b]) / np.maximum(counts, 1)
    require(len(order) == n and done == len(items), "Incomplete participant stack")
    mask = coverage == n
    for values in data.values():
        lo, hi = values.min(axis=-1), values.max(axis=-1)
        require(np.isfinite(lo).all() and np.isfinite(hi).all(), "Invalid paired difference")
        mask &= hi > lo
    require(mask.any(), f"Empty complete-coverage mask for {task}")
    for values in data.values():
        values[~mask] = 0
    return data, coverage, mask, order


def prepare(root, task, items, reader, workers):
    path = root / "inputs" / task
    meta = cached(path)
    if meta is not None:
        log("Reusing participant stacks for", task)
        return meta
    log("Building participant stacks for", task, "| readers", workers)
    output = staging(path)
    data, coverage, mask, order = stacks(task, items, reader, workers)
    common.table(output / "participants.tsv", order)
    group.save_image(output / "coverage.nii.gz", coverage)
    group.save_image(output / "mask.nii.gz", mask)
    for key, values in data.items():
        group.save_image(output / f"{key}_positive.nii", values)
        np.negative(values, out=values)
        group.save_image(output / f"{key}_negative.nii", values)
    meta = dict(people=len(order), visits=len(items), mask_voxels=int(mask.sum()),
                l2_visits=sum(v[2] == "L2" for v in items), contrast=models.primary(task))
    commit(output, path, meta)
    log(task, "|", meta["people"], "people |", meta["mask_voxels"], "voxels searched")
    return meta


def location(root, job):
    task, pair, seed, side = job
    return root / "fragments" / f"{task}_{pair}_{seed}_{side}"


def start(binary, root, job, fd):
    task, pair, seed, side = job
    output = staging(location(root, job))
    cmd = stats.command(binary, root / "inputs" / task, pair, side, seed)
    common.write(output / "command.json", cmd)
    with (output / "fsl.log").open("w") as stream:
        process = subprocess.Popen(cmd, cwd=output, pass_fds=(fd,), stdin=subprocess.DEVNULL,
                                   stdout=stream, stderr=subprocess.STDOUT)
    return process, output


def finish(root, job, process, output):
    require(process.wait() == 0, f"FSL failed in {output}. See fsl.log")
    mask = stats.image(root / "inputs" / job[0] / "mask.nii.gz") > 0
    stats.read_fit(output, mask)
    require((output / "fit_perm_tstat1.txt").stat().st_size > 0, "No FSL permutation vectors")
    commit(output, location(root, job), dict(job=list(job)))


def iteration(output):
    """Best-effort progress only. No inference depends on the FSL console text."""
    with (output / "fsl.log").open("rb") as stream:
        stream.seek(max(0, stream.seek(0, os.SEEK_END) - 1024))
        positions = re.findall(rb"Starting permutation (\d+)", stream.read())
    return int(positions[-1]) if positions else 0


def schedule(root, binary, groups, reader, fd, budget, poll=3):
    """Prepare the next measure while finished stacks are already being permuted."""
    pending = deque(group.TASKS)
    ready = deque()
    active = {}
    completed = 0
    total = len(pending) * len(stats.PAIRS) * len(stats.SEEDS) * len(stats.SIDES)
    meta = {}
    build = None
    next_message = 0
    with ThreadPoolExecutor(max_workers=1) as pool:
        try:
            while completed < total:
                for job, (proc, output) in list(active.items()):
                    if proc.poll() is not None:
                        del active[job]
                        finish(root, job, proc, output)
                        completed += 1
                if build is not None and build.done():
                    meta[task] = build.result()
                    build = None
                    for pair, seed, side in product(stats.PAIRS, stats.SEEDS, stats.SIDES):
                        job = task, pair, seed, side
                        previous = cached(location(root, job))
                        if previous is None:
                            ready.append(job)
                        else:
                            require(previous["job"] == list(job), "Wrong fragment checkpoint")
                            completed += 1
                s = budget.snapshot()
                # Reuse the frozen workflow's 4D ('l1') resource class, including
                # instantaneous affinity, cgroup, I/O, swap and PSI checks.
                rss = [resources.sample(proc.pid)["rss"] for proc, _ in active.values()]
                # Keep the initial 3 GiB allowance while the first stacks load.
                # Once permutations begin, learn the peak with the existing safety margin.
                if rss and any(iteration(output) > 1 for _, output in active.values()):
                    budget.observe("l1", max(rss))
                running = [("l1", r) for r in rss]
                if build is not None:
                    running.append(("l1", 0))
                slots = budget.capacity(s, running, pilot=False, override=total)["l1"]
                if pending and build is None and slots:
                    task = pending.popleft()
                    workers = min(10, max(1, slots), max(1, s["usable_cpus"] // 2))
                    build = pool.submit(prepare, root, task, groups[task], reader, workers)
                    slots -= 1
                for _ in range(min(slots, 4, len(ready))):
                    job = ready.popleft()
                    active[job] = start(binary, root, job, fd)
                iterations = [iteration(output) for _, output in active.values()]
                progress = dict(completed=completed, total=total, active=len(active), ready=len(ready),
                                preparing=task if build else None, pending=list(pending),
                                batch_size=stats.BATCH, iterations=iterations,
                                available_gib=round(s["available_bytes"] / common.GIB, 1),
                                cpu_percent=round(s["cpu_percent"], 1),
                                io_stall_percent=s["io_stall_percent"],
                                memory_stall_percent=s["memory_stall_percent"],
                                swap_bytes_per_second=s["swap_bytes_per_second"])
                common.write(root / "progress.json", progress)
                if time.monotonic() >= next_message or completed == total:
                    log(f"{completed}/{total} batches done | active {len(active)} | ready {len(ready)}",
                        f"| preparing {progress['preparing'] or '-'} | {progress['available_gib']} GiB available",
                        f"| CPU {progress['cpu_percent']}% | I/O stall {s['io_stall_percent']}%",
                        f"| RAM stall {s['memory_stall_percent']}% | swap B/s {s['swap_bytes_per_second']}",
                        f"| active iterations {min(iterations)}–{max(iterations)} of {stats.BATCH}"
                        if iterations else ("| waiting for headroom" if not build and completed < total else ""))
                    next_message = time.monotonic() + 60
                if completed < total:
                    # Pressure only pauses admissions. Never abandon the queue on a timer.
                    time.sleep(poll)
        finally:
            # Preserve successful in-flight batches if another batch fails.
            for job, (proc, output) in active.items():
                try:
                    finish(root, job, proc, output)
                except Exception as exc:
                    log("Additional failure", job, str(exc))
    return meta


def combine(root, meta, fsl):
    rois = None
    try:
        rois, atlas = group.atlas(fsl)
    except (OSError, ValueError) as exc:
        log("Skipping optional anatomical annotations", str(exc))
        atlas = None
    rows, clusters = [], []
    path = root / "results"
    output = staging(path)
    for task in group.TASKS:
        mask = stats.image(root / "inputs" / task / "mask.nii.gz") > 0
        for pair in stats.PAIRS:
            fragments = [[location(root, (task, pair, seed, side)) for side in stats.SIDES]
                         for seed in stats.SEEDS]
            target = output / f"{task}_{pair}"
            target.mkdir()
            row, found = stats.report(target, task, pair, meta[task], mask, fragments, rois)
            rows.append(row)
            clusters.extend(found)
            log(task, pair, "| minimum two-sided p", row["min_p_pair"],
                "| clusters passing pair / all nine", row["clusters_pair05"], "/", row["clusters_nine05"])
    common.table(output / "summary.tsv", rows)
    common.table(output / "clusters.tsv", clusters,
                 required=("measure", "contrast", "direction", "voxels", "p_pair", "p_nine",
                           "peak_t", "x_mm", "y_mm", "z_mm"))
    # Include nested NIfTIs in the final receipt as well as both aggregate tables.
    common.write(output / "maps.json", {str(p.relative_to(output)): common.fingerprint(p)
                                        for p in output.glob("*/*")})
    commit(output, path, dict(measures=meta, atlas=atlas))


def configuration(base, revision, folder, binary):
    require(base == common.PROJECT and re.fullmatch("[0-9a-f]{40}", revision), "Wrong project or revision")
    require(binary.is_file() and os.access(binary, os.X_OK), "Use an FSL-enabled shell with randomise")
    require(common.read(folder / "latest-handoff.json").get("complete"), "Original handoff incomplete")
    scripts = ("pairs", "p01_group", "p01_followup", "p01_report", "randomise_group", "randomise_stats")
    sources = {name: common.sha(Path(__file__).with_name(name + ".py")) for name in scripts}
    version = binary.parents[1] / "etc/fslversion"
    return dict(plan=folder.name, seal=common.read(folder / "seal.json"),
                handoff=common.sha(folder / "latest-handoff.json"), revision=revision, sources=sources,
                fsl=version.read_text().strip() if version.exists() else None,
                randomise=common.sha(binary), numpy=np.__version__, nibabel=nib.__version__,
                python=sys.version.split()[0], seed=list(stats.SEEDS), batch=stats.BATCH,
                assignments=stats.permutations(), extent_t=stats.THRESHOLD, pairs=stats.PAIRS,
                correction="maximum extent over both signs, then Bonferroni across nine comparisons")


def run(folder, root, binary, fd):
    log("Checking the original handoff for whole-brain randomise", stats.permutations(), "assignments")
    groups, reader = cohort(folder)
    required = sum(6 * 4 * int(np.prod(group.GRID)) * len({v[0] for v in items})
                   for task, items in groups.items() if not (root / "inputs" / task).exists())
    require(shutil.disk_usage(root).free >= required + 4 * common.GIB, "Insufficient work space")
    budget = resources.Budget({"scratch": root, "output": root}, "auto", 4, 16, None, None)
    meta = schedule(root, binary, groups, reader, fd, budget)
    log("Verifying synchronized signs and combining maximum extents")
    combine(root, meta, binary.parents[1])
    log("Complete", root / "results/summary.tsv")


def main(base, revision, worker_fd):
    os.umask(0o077)
    common.single_thread()
    folder = common.current()
    binary = Path(os.environ.get("FSLDIR", "/missing")) / "bin/randomise"
    config = configuration(base, revision, folder, binary)
    root = common.safe_child(common.WORK, f"randomise-p012-{folder.name}-{common.digest(config)[:12]}")
    if worker_fd is not None:
        os.fstat(worker_fd)
        require(common.digest(common.read(root / "method.json")) == common.digest(config), "Changed launch")
        run(folder, root, binary, worker_fd)
        return
    root.mkdir(exist_ok=True)
    logfile = root / "run.log"
    print("Private output", root)
    try:
        with common.lock(root / "run.lock") as fd:
            if cached(root / "results") is not None:
                results = root / "results"
                common.verify({str(results / name): state
                               for name, state in common.read(results / "maps.json").items()})
                print("Already complete", results / "summary.tsv")
                print((results / "summary.tsv").read_text())
                return
            common.write(root / "method.json", config)
            with logfile.open("a") as out:
                cmd = [sys.executable, "-Bu", str(Path(__file__).resolve()), str(base), revision,
                       "--worker-fd", str(fd)]
                child = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                                         cwd=root, start_new_session=True, pass_fds=(fd,))
            print("Detached randomise coordinator PID", child.pid)
            try:
                code = child.wait(timeout=2)
            except subprocess.TimeoutExpired:
                pass
            else:
                require(code == 0, f"Coordinator failed at startup. See {logfile}")
    except RuntimeError as exc:
        if not isinstance(exc.__cause__, BlockingIOError):
            raise
        print("Already running. No duplicate launch.")
        if (root / "progress.json").exists():
            progress = common.read(root / "progress.json")
            print({k: progress[k] for k in ("completed", "total", "active", "ready",
                                           "preparing", "available_gib", "cpu_percent")})
    print("Progress log", logfile)
    print("Final table", root / "results/summary.tsv")


if __name__ == "__main__":
    main(args.base.resolve(strict=True), args.revision, args.worker_fd)
