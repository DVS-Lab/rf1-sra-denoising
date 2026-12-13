"""Shared admission controls and passive resource sampling for Linux2."""
from __future__ import annotations

from collections import Counter
import math
import os
import re
from pathlib import Path
import shutil
import time

import psutil

from common import GIB, read

STAGES = ("smoothing", "l1", "l2")
# Before learning from this cohort, allow for whole 4D intermediates. A rapid
# reuse check must never be mistaken for the peak of a full AFNI blur.
INITIAL_GIB = {"smoothing": 3, "l1": 3, "l2": 2}
FLOOR_GIB = {"smoothing": 3, "l1": 1.5, "l2": 1}
IMAGING = {"3dBlurToFWHM", "3dFWHMx", "feat", "feat_model", "film_gls", "flameo",
           "fsl_sub", "fslmaths", "fslmerge", "fslstats", "flirt", "randomise",
           "antsRegistration", "fmriprep", "recon-all", "mriqc"}
OBSERVED = IMAGING | {"bash", "sh", "python", "python3", "tclsh", "afni"}
UNAVAILABLE = (OSError, psutil.Error, NotImplementedError)


def _tool(name):
    # Linux comm names may be truncated. Never retain a command line or path.
    if name and re.fullmatch(r"(python|tclsh)[0-9.]+", name):
        return "python" if name.startswith("python") else "tclsh"
    return next((t for t in OBSERVED if name == t or name == t[:15]), "other")


def _tree(proc):
    """Avoid scanning every system PID once per worker on Linux."""
    if not Path(f"/proc/{proc.pid}/task/{proc.pid}/children").is_file():
        try:
            return [proc, *proc.children(recursive=True)]
        except UNAVAILABLE:
            return [proc]
    tree, seen = [proc], {proc.pid}
    for child in tree:
        tasks = Path(f"/proc/{child.pid}/task")
        try:
            for thread in tasks.iterdir():
                # A child can belong to any thread in a multithreaded parent.
                for token in _text(thread / "children").split():
                    pid = int(token)
                    if pid not in seen:
                        seen.add(pid)
                        try:
                            tree.append(psutil.Process(pid))
                        except UNAVAILABLE:
                            pass
        except OSError:
            continue
    return tree


def sample(pid):
    """One snapshot of the worker and all extant descendants, including grandchildren."""
    total = count = 0
    threads = {}
    try:
        proc = psutil.Process(pid)
        tree = _tree(proc)
    except UNAVAILABLE:
        return dict(rss=0, threads={}, processes=0)
    for child in tree:
        try:
            with child.oneshot():
                name = _tool(child.name())
                n = child.num_threads()
                rss = child.memory_info().rss
        except UNAVAILABLE:  # short-lived helpers can exit between calls
            continue
        total += rss
        count += 1
        threads[name] = max(threads.get(name, 0), n)
    return dict(rss=total, threads=threads, processes=count)


def _other_imaging():
    try:
        own = {os.getpid(), *(c.pid for c in psutil.Process().children(recursive=True))}
        counts = Counter(_tool(p.info["name"]) for p in psutil.process_iter(["name"])
                         if p.pid not in own)
        return {name: n for name, n in counts.items() if name in IMAGING}
    except UNAVAILABLE:
        return None


def _text(path):
    try:
        return path.read_text().strip()
    except OSError:
        return ""


def _int(path):
    value = _text(path)
    return int(value) if value.isdecimal() else None


def _hierarchies(membership, mount):
    """Walk visible parents too. A child can have an unlimited local cpu.max."""
    for line in membership.splitlines():
        _, names, relative = line.split(":", 2)
        bases = [mount] if not names else [mount / k for k in [names, *names.split(",")]]
        for base in bases:
            if not base.is_dir():
                continue
            suffix = Path(relative.lstrip("/"))
            group = base if ".." in suffix.parts else base / suffix
            while group != base:
                if group.is_dir():
                    yield group
                group = group.parent
            yield base
            break


def _cpuset(value):
    result = set()
    for part in value.split(","):
        lo, _, hi = part.partition("-")
        result.update(range(int(lo), int(hi or lo) + 1))
    return result


def _cgroup(membership=None, mount=Path("/sys/fs/cgroup")):
    """Support Linux cgroup v2 and common v1 CPU, cpuset and memory mounts."""
    if membership is None:
        membership = _text(Path("/proc/self/cgroup"))
    quotas, limits, available = [], [], []
    cpus = None
    for group in set(_hierarchies(membership, mount)):
        spec = _text(group / "cpu.max").split()
        if spec:
            if spec[0] != "max":
                quotas.append(int(spec[0]) / int(spec[1]))
        else:
            quota = _int(group / "cpu.cfs_quota_us")
            period = _int(group / "cpu.cfs_period_us")
            if quota and period:
                quotas.append(quota / period)
        cpulist = _text(group / "cpuset.cpus.effective") or _text(group / "cpuset.cpus")
        if cpulist:
            cpus = _cpuset(cpulist) if cpus is None else cpus & _cpuset(cpulist)
        current = _int(group / "memory.current")
        if current is None:
            current = _int(group / "memory.usage_in_bytes")
        for name in ("memory.max", "memory.high", "memory.limit_in_bytes"):
            limit = _int(group / name)
            if limit is None or limit >= 2**60:  # v1's unlimited sentinel
                continue
            limits.append(limit)
            if current is not None:
                # File cache need not strand an entire job after reading large NIfTIs.
                stats = dict(line.split() for line in _text(group / "memory.stat").splitlines())
                reclaimable = int(stats.get("total_inactive_file", stats.get("inactive_file", 0)))
                available.append(max(0, limit - max(0, current - reclaimable)))
    return dict(quota=min(quotas, default=None), cpus=cpus,
                memory=min(limits, default=None), available=min(available, default=None))


def _pressure(resource):
    for line in _text(Path(f"/proc/pressure/{resource}")).splitlines():
        if line.startswith("full "):
            return float(line.split()[1].split("=")[1])
    return None


def _counters():
    try:
        swap = psutil.swap_memory()
    except UNAVAILABLE:
        swap = None
    try:
        disks = psutil.disk_io_counters(perdisk=True) or {}
    except UNAVAILABLE:
        disks = {}
    return dict(time=time.monotonic(), cpu=psutil.cpu_times(percpu=True), swap=swap, disks=disks)


def _utilization(prev, now, allowed):
    """Compute interval deltas. Retain unavailable counters as null."""
    elapsed = max(1e-6, now["time"] - prev["time"])
    total = idle = wait = 0
    for i, (old, new) in enumerate(zip(prev["cpu"], now["cpu"])):
        if i not in allowed:
            continue
        total += sum(getattr(new, k) - getattr(old, k) for k in new._fields
                     if k not in ("guest", "guest_nice"))
        idle += new.idle - old.idle
        wait += getattr(new, "iowait", 0) - getattr(old, "iowait", 0)
    cpu = min(100., max(0., 100 * (total - idle - wait) / total)) if total > 0 else 0.
    io = max(0., 100 * wait / total) if total > 0 else None
    swap = None
    if prev["swap"] and now["swap"]:
        swap = sum(max(0, getattr(now["swap"], k) - getattr(prev["swap"], k))
                   for k in ("sin", "sout")) / elapsed
    busy = []
    for name, new in now["disks"].items():
        if name in prev["disks"] and hasattr(new, "busy_time"):
            busy.append(min(100., max(0., (new.busy_time - prev["disks"][name].busy_time) / elapsed / 10)))
    return dict(cpu_percent=cpu, iowait_percent=io, swap_bytes_per_second=swap,
                busiest_disk_percent=max(busy, default=None))


class Budget:
    def __init__(self, roots, jobs, reserve_cpu, reserve_gib, smooth_limit, l2_limit):
        if ((jobs != "auto" and (type(jobs) is not int or jobs < 1)) or
                any(n is not None and (type(n) is not int or n < 1) for n in (smooth_limit, l2_limit))):
            raise ValueError("Job limits must be positive integers")
        if type(reserve_cpu) is not int or reserve_cpu < 0 or reserve_gib < 0 or not math.isfinite(reserve_gib):
            raise ValueError("Invalid resource reserve")
        self.roots = roots
        self.jobs = jobs
        self.reserve_cpu = reserve_cpu
        self.reserve_bytes = math.ceil(reserve_gib * GIB)
        self.scratch_per_worker = 0  # set from the frozen cohort estimate after preflight
        self.parent_progress = None
        self.limits = {"smoothing": smooth_limit, "l2": l2_limit}
        self.peaks = dict.fromkeys(STAGES, 0)
        self.logical = psutil.cpu_count() or os.cpu_count() or 1
        self.physical = psutil.cpu_count(logical=False)
        self.previous = _counters()
        self._last = None

    def observe(self, stage, peak_bytes):
        self.peaks[stage] = max(self.peaks[stage], peak_bytes)

    def estimates(self):
        return {stage: max(math.ceil(peak * 1.25), int(FLOOR_GIB[stage] * GIB))
                if peak else INITIAL_GIB[stage] * GIB for stage, peak in self.peaks.items()}

    def snapshot(self):
        # A newly created budget needs a short first interval for CPU deltas.
        delay = .1 - (time.monotonic() - self.previous["time"])
        if delay > 0:
            time.sleep(delay)
        now = _counters()
        limits = _cgroup()
        v = psutil.virtual_memory()
        affinity = os.sched_getaffinity(0) if hasattr(os, "sched_getaffinity") else set(range(self.logical))
        allowed = affinity if limits["cpus"] is None else affinity & limits["cpus"]
        threads = len(allowed)
        if limits["quota"] is not None:
            threads = min(threads, max(1, math.floor(limits["quota"])))
        total, available = v.total, v.available
        if limits["memory"] is not None:
            total = min(total, limits["memory"])
        if limits["available"] is not None:
            available = min(available, limits["available"])
        available = min(available, total)
        if threads <= self.reserve_cpu or total <= self.reserve_bytes:
            raise ValueError("CPU or RAM reserve consumes entire allocation")
        stats = _utilization(self.previous, now, allowed)
        self.previous = now
        usage = {key: shutil.disk_usage(self.roots[key])._asdict() for key in ("scratch", "output")}
        if self.parent_progress is not None:
            stats.update(self.parent_usage())
        return dict(**stats, logical_cpus=self.logical, physical_cores=self.physical,
                    affinity_cpus=len(affinity), cpuset_cpus=len(allowed), cgroup_quota=limits["quota"],
                    usable_cpus=threads, host_ram=v.total, host_available=v.available,
                    cgroup_ram_limit=limits["memory"], total_bytes=total, available_bytes=available,
                    memory_percent=100 * (1 - min(total, available) / total),
                    swap_used=now["swap"].used if now["swap"] else None, disk=usage,
                    io_stall_percent=_pressure("io"), memory_stall_percent=_pressure("memory"),
                    other_imaging=_other_imaging(), rss_budget=self.estimates(),
                    peak_tree_bytes=self.peaks.copy(),
                    scratch_per_worker=self.scratch_per_worker,
                    reserve_cpu=self.reserve_cpu, reserve_bytes=self.reserve_bytes)

    def parent_usage(self):
        """Reserve slots and peak memory for the parent's remaining workers."""
        path = self.parent_progress
        # Worker telemetry is atomic every 30 s. Expire stale snapshots after
        # three intervals. Host load and available RAM are always measured live.
        if not path.is_file() or time.time() - path.stat().st_mtime > 90:
            return {}
        parent = read(path)
        counts = parent["active"]
        return dict(parent_active=counts, parent_peak_allowance=sum(
            count * parent["rss_budget"][stage] for stage, count in counts.items()))

    def capacity(self, snapshot, running, pilot, override):
        """Additional slots by stage if that stage were chosen next. Never sum them."""
        s = snapshot
        if self._last is not s:
            self._last = s
            self._at_sample = len(running)
        cpus = s["usable_cpus"] - self.reserve_cpu
        target = math.ceil(.9 * cpus) if self.jobs == "auto" else min(cpus, self.jobs)
        if override is not None:
            target = min(target, max(0, override))
        parent = Counter(s.get("parent_active", {}))
        wait, io = s["iowait_percent"] or 0, s["io_stall_percent"] or 0
        memory = s["memory_stall_percent"] or 0
        swapping = s["swap_bytes_per_second"] or 0
        if (wait >= 25 or io >= 15 or memory >= 5 or swapping >= 2**20
                or min(d["free"] for d in s["disk"].values()) < GIB):
            return dict.fromkeys(STAGES, 0)
        if wait >= 10 or io >= 5 or memory >= 1 or swapping or (s["busiest_disk_percent"] or 0) >= 95:
            target = min(target, max(1, cpus // 2))
        if self.scratch_per_worker:
            # Reserve an entire peak per active or newly starting worker. Do not
            # rely on the filesystem reporting transient writes immediately.
            headroom = max(0, s["disk"]["scratch"]["free"] - GIB)
            target = min(target, headroom // self.scratch_per_worker)
        target = max(0, target - sum(parent.values()))
        if pilot:
            target = min(target, 8)
        # Account for other work without subtracting our own workers twice.
        idle = math.ceil(s["cpuset_cpus"] * (1 - (s["cpu_percent"] or 0) / 100))
        target = min(target, self._at_sample + max(0, idle - self.reserve_cpu))
        costs = self.estimates()
        for stage, rss in running:
            costs[stage] = max(costs[stage], math.ceil(rss * 1.25))
        # Available bytes already exclude resident pages. Reserve the remaining
        # peak for each worker, including new starts that have no RSS sample.
        free = s["available_bytes"] - self.reserve_bytes - s.get("parent_peak_allowance", 0) - sum(
            max(0, costs[stage] - rss) for stage, rss in running)
        counts = Counter(stage for stage, _ in running)
        slots = {}
        for stage in STAGES:
            limit = self.limits.get(stage)
            limit = target if limit is None else limit - parent[stage]
            slots[stage] = max(0, min(target - len(running), limit - counts[stage], free // costs[stage]))
        return slots
