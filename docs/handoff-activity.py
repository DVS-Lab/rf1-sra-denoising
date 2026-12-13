"""Sample the original RF1 handoff and the queued P3 follow-up on Linux2."""
import json
import os
import re
import time
from collections import Counter
from datetime import datetime
from pathlib import Path


BASE = Path("/ZPOOL/data/projects/rf1-sra-denoising")
PROC = Path("/proc")
TOOLS = {"feat", "film_gls", "flameo", "fslmaths"}
TABLES = ("status.json", "run-status.tsv", "smoothing.tsv", "L1.tsv", "L2.tsv",
          "reward.tsv", "all_four-reward.tsv", "summary.json", "problems.json")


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
    counters, opened, helpers = {}, set(), set()
    for pid, (_, tool, start, cpu, _) in procs.items():
        scope = ancestry(pid, procs, owners)
        if tool in TOOLS:
            fsl[scope][tool] += 1
        if scope != base:
            continue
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
        if pid != coords[base]:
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
    return coords, fsl, counters, opened, helpers


def p3_phase(work, pid, locks, proc=PROC):
    log = None
    if pid is not None:
        try:
            target = (proc / str(pid) / "fd/1").readlink()
            if target.parent == work and target.is_file():
                log = target
        except OSError:
            pass
    if log is None:
        log = max(work.glob("*-p3-*.log"), key=lambda p: p.stat().st_mtime_ns, default=None)
    phase = "submitted" if log else "no submission log"
    independent_done = False
    prefixes = [("Waiting for the parent", "last logged a wait for the parent"),
                ("Reading sealed parent smoothing", "checking the original spatial receipts"),
                ("Waiting for parent spatial", "waiting for remaining spatial receipts"),
                ("Matching P3 to the final", "matching P3 to the parent"),
                ("Verified product receipts", "verifying completed products"),
                ("Dependencies ", "preparing P3"), ("Checking parent cohort", "checking parent inputs"),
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
                if line.startswith('{"active":'):
                    try:
                        data = json.loads(line)
                    except json.JSONDecodeError:
                        continue  # the last telemetry line can still be in flight
                    phase = "running P3 pilot" if data["pilot"] else "in P3 full queue or final checks"
    for label in ("parent project", "parent derivatives"):
        if locks.get((label, pid)) == "waiting":
            if independent_done:
                return f"finished independent fits and is waiting for the {label} lock to combine results"
            return f"queued and waiting for the {label} lock"
    if phase == "last logged a wait for the parent" and locks.get(("parent project", pid)) == "holding":
        if locks.get(("parent derivatives", pid)) == "holding":
            return "acquired both parent locks and is reading the handoff"
        return "acquired the parent project lock"
    if pid is None and phase not in ("finished reporting", "error in latest launch", "no submission log"):
        return f"has no visible coordinator (last log phase = {phase})"
    return phase


def show(label, work, pid):
    latest, q, handoff, files = records(work)
    print(f"{label} coordinator PID {pid or 'not visible'}. Last record "
          f"{latest.get('stage', 'none')} {latest.get('result', '')}. "
          f"Handoff complete = {handoff.get('complete', 'pending')}.")
    progress = next((sig for p, sig in files.items() if p.name == "progress.json"), None)
    if q and progress:
        stamp = datetime.fromtimestamp(progress[2] / 1e9).astimezone()
        print(f"  Worker snapshot {stamp:%F %T %Z}, completed={q['completed']}, "
              f"active {choices(q['active'])}, ready {choices(q['ready'])}, "
              f"failures={q['failures']}, review={q['review']}.")
    fail = work / "failures/latest.json"
    if fail.is_file() and fail.stat().st_mtime_ns > max((s[2] for s in files.values() if s), default=0):
        f = read(fail)
        print("  Last recorded failure", f.get("stage"), f.get("counts", {}))
    return {p: sig for p, sig in files.items() if p.name != "progress.json"}


def main(base=BASE, proc=PROC):
    base = base.resolve()
    runner = base.with_name(base.name + "-p3")
    original, extra = base / "work", runner / "work"
    if not original.is_dir():
        raise SystemExit("Original RF1 work directory unavailable on this host.")
    paths = {"parent project": original / "project.lock", "parent derivatives": base / "derivatives/.denoising.lock"}
    start = time.monotonic()
    coords, fsl, previous, opened, helpers = sample(proc, base, runner)
    initial_files = show("P0–P2", original, coords.get(base))
    p3pid = coords.get(runner)
    print("P3 initially", p3_phase(extra, p3pid, kernel_locks(proc, paths), proc), flush=True)
    print("Sampling the parent process tree for 20 seconds ...", flush=True)
    initial_open = opened.copy()
    deltas = {"coordinator": Counter(), "sampled helpers": Counter()}
    for _ in range(5):
        time.sleep(4)
        coords, fsl, current, files, children = sample(proc, base, runner)
        for key in current.keys() & previous.keys():
            delta = deltas["coordinator" if key[0] == coords.get(base) else "sampled helpers"]
            for field in current[key].keys() & previous[key].keys():
                delta[field] += max(0, current[key][field] - previous[key][field])
        previous = current
        opened.update(files)
        helpers.update(children)
    seconds = time.monotonic() - start
    print(f"Observed {seconds:.0f} seconds.")
    final_files = show("P0–P2", original, coords.get(base))
    changed = sorted(p.name for p, sig in final_files.items() if sig and sig != initial_files.get(p))
    print("  Handoff files created or updated =", ", ".join(changed) or "none in this sample")
    print("  Newly observed open project paths =", len(opened - initial_open))
    print("  Parent helper processes seen =", ", ".join(sorted(helpers)) or "none")
    if any(deltas.values()):
        ticks = sum(d["cpu"] for d in deltas.values())
        print(f"  Parent tree CPU {ticks / os.sysconf('SC_CLK_TCK'):.2f} CPU-seconds.")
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
        print("  No continuous parent process sample.")
    p3pid = coords.get(runner)
    parent_pid = coords.get(base)
    if parent_pid:
        try:
            print("  Parent kernel wait channel =", (proc / str(parent_pid) / "wchan").read_text().strip())
        except OSError:
            pass
    if changed:
        print("  The original coordinator wrote a reporting checkpoint during the sample.")
    elif opened - initial_open:
        print("  The parent tree moved through project files during the sample.")
    elif any(any(d.values()) for d in deltas.values()):
        print("  The parent tree showed activity. Its reporting checkpoints stayed at the same timestamps.")
    else:
        print("  This interval showed no measurable forward movement.")
    print("P3 now", p3_phase(extra, p3pid, kernel_locks(proc, paths), proc))
    show("P3", extra, p3pid)
    print("FSL processes by visible ancestry at the final sample")
    for name, key in (("P0–P2", base), ("P3", runner), ("Outside these visible trees", None)):
        print(f"  {name}  {choices(fsl[key])}")


if __name__ == "__main__":
    main()
