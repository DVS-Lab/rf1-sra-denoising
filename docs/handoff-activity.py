"""Sample both RF1 coordinators and their workers on Linux2 without touching either queue."""
import json
import os
import re
import shutil
import time
from collections import Counter
from datetime import datetime
from pathlib import Path


BASE = Path("/ZPOOL/data/projects/rf1-sra-denoising")
PROC = Path("/proc")
TOOLS = {"feat", "feat_model", "film_gls", "flameo", "fslmaths", "fslstats", "tsplot"}
TABLES = ("status.json", "run-status.tsv", "smoothing.tsv", "L1.tsv", "L2.tsv",
          "reward.tsv", "all_four-reward.tsv", "summary.json", "problems.json", "parent-handoff.json")


def read(path):
    try:
        return json.loads(path.read_text())
    except FileNotFoundError:
        return {}


def signature(path):
    try:
        s = path.stat()
        return s.st_ino, s.st_size, s.st_mtime_ns
    except FileNotFoundError:
        return None


def records(work):
    name = read(work / "current.json").get("plan", "")
    if not re.fullmatch(r"[a-f0-9]{16}", name):
        return {}, {}, {}, {}
    plan = work / name
    run = max((p for p in (plan / "runs").glob("*") if p.name.isdecimal()), default=None)
    paths = [plan / "latest-handoff.json", plan / "latest.json", plan / "progress.json"]
    if run:
        paths.extend(run / table for table in TABLES)
    return (read(plan / "latest.json"), read(plan / "progress.json"), read(plan / "latest-handoff.json"),
            {p: signature(p) for p in paths})


def kernel_locks(proc, paths):
    """Kernel rows beginning with an arrow describe blocked requests."""
    keys = {}
    for label, path in paths.items():
        if path.is_file():
            s = path.stat()
            keys[os.major(s.st_dev), os.minor(s.st_dev), s.st_ino] = label
    locks = {}
    try:
        lines = (proc / "locks").read_text().splitlines()
    except OSError:
        return locks
    for line in lines:
        fields = line.split()[1:]
        waiting = fields[:1] == ["->"]
        if waiting:
            fields = fields[1:]
        if fields[:3] != ["FLOCK", "ADVISORY", "WRITE"]:
            continue
        major, minor, inode = fields[4].split(":")
        label = keys.get((int(major, 16), int(minor, 16), int(inode)))
        if label:
            locks[label, int(fields[3])] = "waiting" if waiting else "holding"
    return locks


def processes(proc, roots):
    procs, coords = {}, {}
    for path in proc.iterdir():
        if not path.name.isdecimal():
            continue
        try:
            head, tail = (path / "stat").read_text().rsplit(") ", 1)
            name, s = head.split(" (", 1)[1], tail.split()
            pid = int(path.name)
            procs[pid] = (int(s[1]), name, int(s[19]), int(s[11]) + int(s[12]), s[0])
            if not name.startswith("python"):
                continue
            root = (path / "cwd").readlink()
            modes = roots.get(root)
            if modes is None:
                continue
            args = (path / "cmdline").read_bytes().split(b"\0")
            out = (path / "fd/1").readlink()
            # Forked workers share argv and cwd. Only the detached coordinator
            # writes to the launch log at the top of this checkout's work tree.
            if (out.parent == root / "work" and out.suffix == ".log" and
                    any(a.split(b"/")[-2:] == [b"code", b"workflow.py"] and b in modes
                        for a, b in zip(args, args[1:]))):
                coords[root] = pid
        except (OSError, ValueError, IndexError):
            continue  # exited between reads, or inaccessible
    return procs, coords


def ancestry(pid, procs, roots):
    seen = set()
    while pid > 1 and pid in procs and pid not in seen:
        if pid in roots:
            return roots[pid]
        seen.add(pid)
        pid = procs[pid][0]
    return None


def choices(counter):
    return ", ".join(f"{k}={n}" for k, n in sorted(counter.items()) if n) or "none"


def sample(proc, base, runner):
    procs, coords = processes(proc, {base: (b"launch", b"run", b"pilot"), runner: (b"p3",)})
    owners = {v: k for k, v in coords.items()}
    fsl = {scope: Counter() for scope in (base, runner, None)}
    trees = {root: ({}, set(), set()) for root in (base, runner)}
    for pid, (_, tool, start, cpu, _) in procs.items():
        scope = ancestry(pid, procs, owners)
        if tool in TOOLS:
            fsl[scope][tool] += 1
        if scope is None:
            continue
        counters, opened, helpers = trees[scope]
        path = proc / str(pid)
        values = {"cpu": cpu}
        try:
            for line in (path / "io").read_text().splitlines():
                key, value = line.split(":")
                if key in ("rchar", "read_bytes", "wchar", "syscr"):
                    values[key] = int(value)
        except OSError:
            pass
        counters[pid, start] = values
        if pid != coords[scope]:
            helpers.add(tool)
        try:
            for fd in (path / "fd").iterdir():
                try:
                    target = fd.readlink()
                except OSError:
                    continue
                if target.is_relative_to(base.parent) and target.suffix not in (".log", ".lock"):
                    opened.add(target)
        except OSError:
            pass
    return coords, fsl, trees


def p3_log(work, pid, proc):
    if pid is not None:
        try:
            target = (proc / str(pid) / "fd/1").readlink()
            if target.parent == work and target.is_file():
                return target
        except OSError:
            pass
    return max(work.glob("*-p3-*.log"), key=lambda p: p.stat().st_mtime_ns, default=None)


def p3_phase(work, pid, locks, proc=PROC):
    log = p3_log(work, pid, proc)
    phase = "submitted" if log else "no submission log"
    independent_done = False
    frame = None
    prefixes = [("Waiting for the parent", "last logged a wait for the parent"),
                ("Reading sealed parent smoothing", "checking the original spatial receipts"),
                ("Waiting for parent spatial", "waiting for remaining spatial receipts"),
                ("Matching P3 to the final", "matching P3 to the parent"),
                ("Verified product receipts", "verifying completed products"),
                ("Dependencies ", "preparing P3"), ("Checking parent cohort", "checking parent inputs"),
                ("Checking acquisition inventory", "checking acquisition inventory"),
                ("Checked source runs", "checking source runs"),
                ("Checking smoothing inventory", "checking smoothing inventory"),
                ("Checked prepared runs", "checking prepared runs"),
                ("Auditing P3", "auditing P3 eligibility"), ("Audited ", "auditing P3 eligibility"),
                ("P3 eligible runs", "sealed P3 plan"), ("Private diagnostics", "entered the worker queue"),
                ("Traceback ", "error in latest launch"), ("Reports ", "finished reporting")]
    if log:
        with log.open(errors="replace") as stream:
            for line in stream:
                if line.startswith("Independent P3 fits finished"):
                    independent_done = True
                for prefix, label in prefixes:
                    if line.startswith(prefix):
                        phase = label
                if phase == "error in latest launch":
                    # Only public workflow source locations, never exception text or paths.
                    match = re.match(r'  File "(?:.*/)?code/(p3|preflight|workflow|common|handoff|jobs|'
                                     r'MakeConfounds|scheduler|resources|spatial|inventory|models)\.py", line (\d+)', line)
                    if match:
                        frame = f"{match[1]}.py line {match[2]}"
                count = re.fullmatch(r"(?:Audited (\d+) runs|(?:Verified product receipts|"
                                     r"Checked (?:source|prepared) runs) (\d+) of (\d+)|"
                                     r"Waiting for parent spatial receipts (\d+)|P3 eligible runs (\d+) \| .+)", line.strip())
                if count:
                    phase += " (" + " / ".join(n for n in count.groups() if n) + ")"
                if line.startswith('{"active":'):
                    try:
                        data = json.loads(line)
                    except json.JSONDecodeError:
                        continue  # the last telemetry line can still be in flight
                    if any(data.get("active", {}).values()):
                        phase = "running P3 pilot" if data["pilot"] else "running P3 full queue"
                    elif any(data.get("ready", {}).values()):
                        phase = "has pending jobs and no workers in the last snapshot"
                    elif "ready" in data:
                        phase = "in post-pilot checks" if data["pilot"] else "drained the last fit queue"
                    else:
                        phase = "running P3 pilot" if data["pilot"] else "entered the P3 full queue"
    for label in ("parent project", "parent derivatives"):
        if locks.get((label, pid)) == "waiting":
            if independent_done:
                return f"finished independent fits and is waiting for the {label} lock to combine results"
            return f"queued and waiting for the {label} lock"
    if phase == "last logged a wait for the parent" and locks.get(("parent project", pid)) == "holding":
        if locks.get(("parent derivatives", pid)) == "holding":
            return "acquired both parent locks and is reading the handoff"
        return "acquired the parent project lock"
    if phase == "error in latest launch" and frame:
        return f"{phase} ({frame})"
    if pid is None and phase not in ("finished reporting", "error in latest launch", "no submission log"):
        return f"has no visible coordinator (last log phase = {phase})"
    return phase


def show(label, work, pid, snapshot, proc):
    latest, q, handoff, files = snapshot
    print(f"{label} coordinator PID {pid or 'not visible'}. Last record "
          f"{latest.get('stage', 'none')} {latest.get('result', '')}. "
          f"Handoff complete = {handoff.get('complete', 'pending')}.")
    progress = next((sig for p, sig in files.items() if p.name == "progress.json"), None)
    if q and progress:
        stamp = datetime.fromtimestamp(progress[2] / 1e9).astimezone()
        print(f"  Worker snapshot {stamp:%F %T %Z}, completed={q['completed']}, "
              f"active {choices(q['active'])}, ready {choices(q['ready'])}, "
              f"failures={q['failures']}, review={q['review']}.")
        if label == "P3" and any(q["ready"].values()):
            print("  Last queue sample", {k: round(q[k], 2) for k in (
                "io_stall_percent", "iowait_percent", "memory_stall_percent",
                "swap_bytes_per_second") if q.get(k) is not None})
    if label == "P3" and "eligible" in latest.get("counts", {}):
        print("  Eligible P3 runs =", latest["counts"]["eligible"])
    fail = work / "failures/latest.json"
    if fail.is_file() and fail.stat().st_mtime_ns > max((s[2] for s in files.values() if s), default=0):
        f = read(fail)
        print("  Last recorded failure", f.get("stage"), f.get("counts", {}))
    if label == "P3":
        p3_detail(work, pid, snapshot, proc)


def stopped_by(sample):
    """Reconstruct the hard stops used by the original P3 scheduler, per saved sample."""
    for field, threshold, reason in [
        ("io_stall_percent", 15, "I/O pressure"), ("iowait_percent", 25, "I/O wait"),
        ("memory_stall_percent", 5, "RAM pressure"), ("swap_bytes_per_second", 2**20, "swap traffic")
    ]:
        if (sample.get(field) or 0) >= threshold:
            yield reason
    if any(d["free"] < 2**30 for d in sample.get("disk", {}).values()):
        yield "disk space"
    if "available_bytes" in sample and "rss_budget" in sample:
        free = sample["available_bytes"] - sample["reserve_bytes"] - sample.get("parent_peak_allowance", 0)
        costs = [sample["rss_budget"][stage] for key, stage in (("other", "l1"), ("l2", "l2"))
                 if sample.get("ready", {}).get(key)]
        if costs and free < min(costs):
            yield "worker RAM"


def p3_detail(work, pid, snapshot, proc):
    latest, q, _, files = snapshot
    status_path = next((path for path in files if path.name == "status.json"), None)
    if status_path:
        entries = read(status_path)
        counts = Counter(job["stage"] for key, job in entries.items()
                         if key.startswith(("l1-P3-", "l2-P3-")) and job["status"] == "complete")
        if q and sum(counts.values()) == q["completed"]:
            eligible = latest.get("counts", {}).get("eligible")
            detail = f" of {eligible} ({100 * counts['l1'] / eligible:.1f}%)" if eligible else ""
            print(f"  P3 checkpoint | L1 {counts['l1']}{detail} | L2 {counts['l2']}")
    log = p3_log(work, pid, proc)
    if not log:
        return
    with log.open("rb") as stream:
        stream.seek(max(0, os.fstat(stream.fileno()).st_size - 65536))
        lines = stream.read().splitlines()
    if b"RuntimeError: No safe admission for ten minutes, inspect progress.json" not in lines:
        return
    print("  P3 exited after ten minutes without a safe worker slot.")
    if not status_path:
        return
    path = status_path.parent / "resources.jsonl"
    samples = []
    if path.is_file():
        with path.open() as stream:
            for line in stream:
                try:
                    s = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if any(s["active"].values()) or not any(s["ready"].values()):
                    samples.clear()
                else:
                    samples.append(s)
    if samples:
        stops = Counter(reason for s in samples for reason in stopped_by(s))
        print(f"  Stop conditions across {len(samples)} idle queue samples | {choices(stops)}")


def host(proc, runner):
    """Current pressure gauges, separate from historical readings at the failed launch."""
    values = []
    for resource in ("io", "memory"):
        try:
            raw = (proc / "pressure" / resource).read_text()
            m = re.search(r"^full avg10=([\d.]+)", raw, re.M)
            if m:
                values.append(f"{resource} full stall {float(m[1]):.2f}%")
        except OSError:
            pass
    try:
        m = re.search(r"^MemAvailable:\s+(\d+)", (proc / "meminfo").read_text(), re.M)
        if m:
            values.append(f"available RAM {int(m[1])/2**20:.1f} GiB")
        values.append(f"P3 filesystem free {shutil.disk_usage(runner).free / 2**30:.1f} GiB")
    except OSError:
        pass
    if values:
        print("Host now | " + " | ".join(values))


def summarize(label, root, proc, samples, before):
    """Keep the two trees separate, including during preparation before progress.json exists."""
    pid = samples[-1][0].get(root)
    work = root / "work"
    after = records(work)
    show(label, work, pid, after, proc)
    initial_open = samples[0][2][root][1]
    previous, opened, helpers = {}, set(), set()
    deltas = {"coordinator": Counter(), "sampled helpers": Counter()}
    for coords, _, trees in samples:
        current, files, children = trees[root]
        for key in current.keys() & previous.keys():
            delta = deltas["coordinator" if key[0] == coords.get(root) else "sampled helpers"]
            for field in current[key].keys() & previous[key].keys():
                delta[field] += max(0, current[key][field] - previous[key][field])
        previous = current
        opened.update(files)
        helpers.update(children)
    changed = sorted(p.name for p, sig in after[3].items()
                     if p.name != "progress.json" and sig and sig != before[3].get(p))
    if changed:
        print("  Handoff files created or updated =", ", ".join(changed))
    if pid is None and not any(deltas.values()) and not changed:
        return
    tree = "Parent" if label == "P0–P2" else "P3"
    print("  Newly observed open project paths =", len(opened - initial_open))
    if tree == "Parent" and opened:
        kinds = Counter()
        for path in opened:
            if path.is_relative_to(root / "derivatives"):
                if any(p.endswith((".gfeat", ".gfeat.complete.json")) for p in path.parts):
                    kinds["L2"] += 1
                elif any(p.endswith((".feat", ".feat.complete.json")) for p in path.parts):
                    kinds["L1"] += 1
                else:
                    kinds["other derivatives"] += 1
            elif path.is_relative_to(root / "work"):
                kinds["work files"] += 1
            elif not path.is_relative_to(root):
                kinds["external project files"] += 1
        print("  Parent open file categories sampled |", choices(kinds))
    if helpers:
        print(f"  {tree} helper processes seen =", ", ".join(sorted(helpers)))
    if any(deltas.values()):
        ticks = sum(d["cpu"] for d in deltas.values())
        print(f"  {tree} tree CPU {ticks / os.sysconf('SC_CLK_TCK'):.2f} CPU-seconds.")
        # Linux can charge waited-for child I/O to its parent. Keep the two
        # counter changes separate instead of adding them into a throughput.
        for role, delta in deltas.items():
            if "cpu" not in delta:
                continue
            values = []
            for field, label in [("rchar", "Reads including cache"), ("read_bytes", "Storage reads"), ("wchar", "Writes")]:
                amount = f"{delta[field] / 2**20:.2f} MiB" if field in delta else "unavailable"
                values.append(f"{label} {amount}")
            print(f"  {role} I/O — " + ", ".join(values) + f", read calls = {delta.get('syscr', 'unavailable')}")
    else:
        print("  No continuous process sample.")
    if pid:
        try:
            print(f"  {tree} kernel wait channel =", (proc / str(pid) / "wchan").read_text().strip())
        except OSError:
            pass
    first, last = before[1].get("completed"), after[1].get("completed")
    if first is not None and last is not None and first != last:
        print(f"  {tree} queue completion counter changed from {first} to {last}.")
    elif changed:
        print(f"  {tree} wrote a reporting checkpoint during the sample.")
    elif opened - initial_open:
        print(f"  {tree} opened different project files during the sample.")
    elif any(any(d.values()) for d in deltas.values()):
        print(f"  {tree} showed activity without a new reporting checkpoint.")
    else:
        print(f"  No measurable {tree} activity during this sample.")


def main(base=BASE, proc=PROC):
    base = base.resolve()
    runner = base.with_name(base.name + "-p3")
    original, extra = base / "work", runner / "work"
    if not original.is_dir():
        raise SystemExit("Original RF1 work directory unavailable on this host.")
    paths = {"parent project": original / "project.lock", "parent derivatives": base / "derivatives/.denoising.lock"}
    start = time.monotonic()
    before = {root: records(root / "work") for root in (base, runner)}
    samples = [sample(proc, base, runner)]
    p3pid = samples[0][0].get(runner)
    print("P3 initially", p3_phase(extra, p3pid, kernel_locks(proc, paths), proc), flush=True)
    print("Sampling both process trees for 20 seconds ...", flush=True)
    for _ in range(5):
        time.sleep(4)
        samples.append(sample(proc, base, runner))
    print(f"Observed {time.monotonic() - start:.0f} seconds.")
    coords, fsl, _ = samples[-1]
    p3pid = coords.get(runner)
    print("P3 now", p3_phase(extra, p3pid, kernel_locks(proc, paths), proc))
    if p3pid:
        try:
            args = (proc / str(p3pid) / "cmdline").read_bytes().split(b"\0")
            print("  Live P3 command includes --overlap =", b"--overlap" in args)
        except OSError:
            pass
    log = p3_log(extra, p3pid, proc)
    if log and (sig := signature(log)):
        stamp = datetime.fromtimestamp(sig[2] / 1e9).astimezone()
        print(f"  Last P3 log write {stamp:%F %T %Z}.")
    summarize("P3", runner, proc, samples, before[runner])
    summarize("P0–P2", base, proc, samples, before[base])
    host(proc, runner)
    print("FSL processes by visible ancestry at the final sample")
    for name, key in (("P0–P2", base), ("P3", runner), ("Outside these visible trees", None)):
        print(f"  {name}  {choices(fsl[key])}")


if __name__ == "__main__":
    main()
