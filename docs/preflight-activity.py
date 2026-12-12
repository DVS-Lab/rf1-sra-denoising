"""Read-only companion to the Linux2 runbook. Run from the RF1 checkout."""
import os
from pathlib import Path
import re
import subprocess
import sys
import time


def lock_owner(work):
    listing = subprocess.check_output(
        ["lslocks", "--notruncate", "-n", "-o", "PID,PATH"], text=True
    )
    for line in listing.splitlines():
        parts = line.split(maxsplit=1)
        if len(parts) == 2 and parts[0].isdecimal() and parts[1] == str(work / "project.lock"):
            return int(parts[0])
    return None


def audit_progress(log):
    total = audited = None
    for line in log:
        if line.startswith(("Frozen plan ", "Using verified frozen plan ", "Private diagnostics and reports ")):
            return "Plan sealed. Use bash code/run_logged.sh status for the worker queue.", True
        if line.startswith("Traceback "):
            return "An exception appeared in this launch's private log.", True
        match = re.match(r"Preparing (\d+) discovered runs under ", line)
        if match:
            total = int(match[1])
        match = re.fullmatch(r"Audited (\d+) runs\s*", line)
        if match:
            audited = int(match[1])
    if total is None:
        return "The launch has not logged its first inventory count.", False
    count = "Waiting for the first audit count." if audited is None else f"Last logged completion count {audited}."
    return f"Input audit. Discovered {total} runs. {count}", False


def launch_progress(proc, work):
    # The coordinator's own stdout identifies this invocation even if several logs exist.
    try:
        target = (proc / "fd/1").readlink()
        if target.parent == work and target.suffix == ".log" and target.is_file():
            with target.open(errors="replace") as log:
                return audit_progress(log)
    except (FileNotFoundError, PermissionError):
        pass
    return "A detached log for this coordinator is unavailable.", False


def file_checks(work):
    cache = work / "verified/spatial-sha256"
    try:
        with os.scandir(cache) as entries:
            return sum(e.name.endswith(".json") and e.is_file(follow_symlinks=False) for e in entries)
    except FileNotFoundError:
        return 0


def process_sample(proc):
    # /proc/PID/stat field 3 follows the process name in parentheses.
    fields = (proc / "stat").read_text().rsplit(")", 1)[1].split()
    try:
        counters = dict(line.split(": ", 1) for line in (proc / "io").read_text().splitlines())
    except PermissionError:
        counters = {}
    return dict(time=time.monotonic(), start=fields[19], threads=int(fields[17]),
                cpu=int(fields[11]) + int(fields[12]),
                io={k: int(counters[k]) for k in ("read_bytes", "rchar") if k in counters})


def main(proc_root=Path("/proc")):
    work = Path.cwd() / "work"
    if not (work / "project.lock").is_file():
        sys.exit("Run from the RF1 checkout containing work/project.lock.")
    pid = lock_owner(work)
    if pid is None:
        print("No holder of this checkout's RF1 project lock is visible.")
        return
    proc = proc_root / str(pid)
    try:
        args = (proc / "cmdline").read_bytes().split(b"\0")
        if not any(arg.split(b"/")[-2:] == [b"code", b"workflow.py"] and mode in (b"preflight", b"launch")
                   for arg, mode in zip(args, args[1:])):
            print("The project lock is held by another operation. Use bash code/run_logged.sh status.")
            return
        phase, finished = launch_progress(proc, work)
        print(f"RF1 coordinator {pid}. {phase}", flush=True)
        if finished:
            return
        checks = file_checks(work)
        before = process_sample(proc)
        time.sleep(5)
        after = process_sample(proc)
        if before["start"] != after["start"] or lock_owner(work) != pid:
            print("The coordinator changed during the sample.")
            return
        phase_after, finished = launch_progress(proc, work)
        if phase_after != phase:
            print(phase_after)
        if finished:
            return
    except (FileNotFoundError, ProcessLookupError):
        print("The coordinator exited during inspection. Check its private launch log.")
        return
    elapsed = after["time"] - before["time"]
    cpu_seconds = (after["cpu"] - before["cpu"]) / os.sysconf("SC_CLK_TCK")
    print(f"{elapsed:.1f} s sample, {after['threads']} threads, {cpu_seconds:.2f} CPU-seconds.")
    if not (before["io"].keys() & after["io"].keys()):
        print("Process read counters are unavailable for this sample.")
    for key, label in (("read_bytes", "Storage reads"), ("rchar", "Reads including cached data")):
        if key in before["io"] and key in after["io"]:
            mib = (after["io"][key] - before["io"][key]) / (1024 ** 2)
            print(f"{label} {mib / elapsed:.1f} MiB/s.")
    total = file_checks(work)
    print(f"Verified spatial file hashes in this checkout {total} ({total - checks:+d} during sample).")


if __name__ == "__main__":
    main()
