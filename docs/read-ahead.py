"""One bounded, read-only look ahead for the running Linux2 verification passes."""
import argparse
from collections import Counter, deque
from concurrent.futures import ThreadPoolExecutor
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import time
from threading import Lock
from typing import NamedTuple


MIB = 2**20
PROC = Path("/proc")


def read(path):
    return json.loads(path.read_bytes())


def sealed(folder):
    plan = read(folder / "plan.json")
    blob = json.dumps(plan, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    if (not re.fullmatch("[a-f0-9]{16}", folder.name) or folder.name != plan["id"]
            or read(folder.parent / "current.json")["plan"] != folder.name
            or read(folder / "seal.json") != {"sha256": hashlib.sha256(blob).hexdigest()}):
        raise ValueError("Expected the current, sealed parent plan")
    return plan


def coordinator(root, command, folder, proc):
    """Require the live holder of this checkout's project lock, including the exact P3 parent."""
    path = root / "work/project.lock"
    if not path.is_file():
        return None
    s = path.stat()
    key = os.major(s.st_dev), os.minor(s.st_dev), s.st_ino
    for line in (proc / "locks").read_text().splitlines():
        parts = line.split()
        if parts[1:4] != ["FLOCK", "ADVISORY", "WRITE"]:
            continue
        major, minor, ino = parts[5].split(":")
        if (int(major, 16), int(minor, 16), int(ino)) != key:
            continue
        p = proc / parts[4]
        try:
            args = (p / "cmdline").read_bytes().split(b"\0")[1:]
            if (p.stat().st_uid == os.getuid() and (p / "cwd").readlink() == root
                    and args[:2] == [b"code/workflow.py", command]
                    and (command != b"p3" or args[2:4] == [b"--base-plan", os.fsencode(folder)])):
                return p
        except OSError:
            pass
    return None


def phases(folder, proc):
    base = folder.parent.parent
    runner = base.with_name(base.name + "-p3")
    parent = coordinator(base, b"launch", folder, proc)
    p3 = coordinator(runner, b"p3", folder, proc)
    if parent:
        progress, latest = read(folder / "progress.json"), read(folder / "latest.json")
        if (progress["pilot"] or any(progress["active"].values()) or any(progress["ready"].values())
                or latest["stage"] != "pilot" or latest["result"] != "passed"):
            parent = None
    if p3:
        log = (p3 / "fd/1").readlink()
        if log.parent != runner / "work" or not log.match("*-p3-*.log"):
            return None, None
        # Avoid competing with the full queue. A bounded pilot leaves the parent eligible.
        if (runner / "work/current.json").exists():
            name = read(runner / "work/current.json")["plan"]
            if not re.fullmatch("[0-9a-f]{16}", name):
                return None, None
            progress = runner / "work" / name / "progress.json"
            if progress.is_file() and read(progress).get("pilot") is True:
                return parent, None
            return None, None
        with log.open("rb") as stream:
            tail = stream.read(256 * 1024).splitlines()
        if not tail or not tail[-1].startswith(b"Checking parent cohort"):
            p3 = None
    return parent, p3


def product_cursor(parent, products):
    """Only speculate on fits if the serial verifier is visibly in a specific FEAT output."""
    for _ in range(12):
        for fd in (parent / "fd").iterdir():
            try:
                target = fd.readlink()
                if not target.is_relative_to(products):
                    continue
                for p in (target, *target.parents):
                    for suffix, stage in ((".gfeat", "l2"), (".feat", "l1")):
                        if p.name.endswith((suffix, suffix + ".complete.json")):
                            marker = p if p.suffix == ".json" else p.with_name(p.name + ".complete.json")
                            if marker.is_file():
                                return stage, marker.stat().st_mtime_ns
            except OSError:
                continue
        time.sleep(.25)
    return None


def input_groups(plan, folder):
    """Mirror discovery, source hashing, smoothing evidence and prepared files in that order."""
    roots = plan["roots"]
    sources = (Path(roots["bids"]), Path(roots["fmriprep"]))
    upstream = Path(roots["upstream"]) / "derivatives/smoothness-evaluation-6mm-v1/runs"
    stages = [[], [], [], []]
    for row in plan["rows"]:
        if not row["approved"]:
            continue
        discovery, paths, receipts = [], [], []
        for field in ("bold", "raw_bold", "mask", "events", "confounds", "confounds_json"):
            name = row.get(field)
            if not name or name not in row["source"]:
                continue
            path = Path(name)
            if path.is_relative_to(sources[0]) or path.is_relative_to(sources[1]):
                paths.append(path)
                if field in ("bold", "raw_bold") and name.endswith(".nii.gz"):
                    discovery.append(Path(name[:-7] + ".json"))
        for name in row.get("candidate", {}).get("metadata_sha256", {}):
            path = Path(name)
            if path.is_relative_to(upstream) and path.name in ("receipt.json", "after.tsv"):
                receipts.append(path)
        stages[0].append(discovery)
        stages[1].append(paths)
        stages[2].append(receipts)
        if row["eligible"]:
            stages[3].append([Path(n) for n in row["prepared"] if Path(n).is_relative_to(folder / "inputs")])
    return [group for stage in stages for group in stage if group]


def upcoming(groups, process, fallback):
    """An observed open input provides a hint. Never report this as verification progress."""
    order = {p: i for i, group in enumerate(groups) for p in group}
    for _ in range(8):
        positions = []
        for fd in (process / "fd").iterdir():
            try:
                path = fd.readlink()
                if path in order:
                    positions.append(order[path])
            except OSError:
                continue
        if positions:
            return groups[min(positions) + 1:]
        time.sleep(.15)
    return groups if fallback else []


class Marker(NamedTuple):
    path: Path
    cutoff: int


def markers(folder, products, cursor):
    history = max((d for d in (folder / "runs").iterdir() if d.name.isdecimal()), default=None)
    if not history or not (history / "status.json").is_file():
        return
    stage, cutoff = cursor
    # Completion order is approximately file time for fresh jobs. It is only a cache hint.
    for item in read(history / "status.json").values():
        if (item["stage"] == stage and item["status"] == "complete" and item.get("fresh")
                and Path(item["marker"]).is_relative_to(products)):
            yield Marker(Path(item["marker"]), cutoff)


class Reader:
    """Never open image payloads. Bound all speculative reads across both trees."""

    def __init__(self, products, limit=3 * 1024 * MIB):
        self.products = products
        self.remaining = limit
        self.seen = set()
        self.lock = Lock()

    def fetch(self, path, counts, cutoff=None):
        if ".." in path.parts or not path.is_absolute():
            return
        with self.lock:
            if path in self.seen:
                return
            self.seen.add(path)
        try:
            s = path.lstat()
            if not stat.S_ISREG(s.st_mode):
                return
            counts["stats"] += 1
            if cutoff is not None and s.st_mtime_ns <= cutoff:
                return
            if (path.suffix not in {".tsv", ".json", ".txt", ".mat", ".con", ".grp", ".fsf"}
                    and path.name != "dof") or not 0 < s.st_size <= MIB:
                return
            with self.lock:
                if self.remaining < s.st_size:
                    return
                self.remaining -= s.st_size
            with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb", buffering=0) as f:
                if not os.path.samestat(s, os.fstat(f.fileno())):
                    return
                data = f.read(s.st_size)
            counts["reads"] += 1
            counts["bytes"] += len(data)
            return data
        except OSError:
            counts["unavailable"] += 1

    def group(self, item):
        counts = Counter()
        if not item:
            return counts
        if isinstance(item, Marker):
            marker, cutoff = item
            blob = self.fetch(marker, counts, cutoff)
            if not blob:
                return counts
            data = json.loads(blob)
            directory = Path(data["output"])
            if (not directory.is_relative_to(self.products) or marker != directory.with_name(
                    directory.name + ".complete.json") or data["marker"] != str(marker)):
                return counts
            item = (Path(n) for n in data["products"] if Path(n).is_relative_to(directory))
        for path in item:
            self.fetch(path, counts)
        return counts


def capacity(proc, maximum):
    """Stop on heavy shared-storage or memory pressure, slow down at the first signs."""
    mem = (proc / "meminfo").read_text()
    available = int(re.search(r"^MemAvailable:\s+(\d+)", mem, re.M)[1]) / 2**20

    def pressure(resource):
        path = proc / "pressure" / resource
        if not path.is_file():
            return None
        match = re.search(r"^full avg10=([\d.]+)", path.read_text(), re.M)
        return float(match[1]) if match else None

    io, memory = pressure("io"), pressure("memory")
    if available < 16 or (io or 0) >= 15 or (memory or 0) >= 5:
        return 0
    if available < 24 or io is None or io >= 5 or memory is None or memory >= 1:
        return min(maximum, 2)
    return maximum


def run(folder, proc=PROC):
    start = time.monotonic()
    maximum = min(12, max(1, len(os.sched_getaffinity(0)) - 2))
    if not capacity(proc, maximum):
        print("Storage or memory pressure is high. Skipped read-ahead.")
        return
    parent, p3 = phases(folder, proc)
    if not (parent or p3):
        print("No matching verification phase. Leaving the running jobs alone.")
        return
    plan = sealed(folder)
    products = folder.parent.parent / "derivatives" / plan["id"] / "fsl"
    cursor = product_cursor(parent, products) if parent else None
    groups = []
    if p3 or not cursor:
        groups = upcoming(input_groups(plan, folder), p3 or parent, fallback=bool(p3))
    if not (groups or cursor):
        print("No visible fit verification or P3 input check. Skipped read-ahead.")
        return
    print("Read-ahead only. P3 input checks", bool(p3), "| parent fit checks",
          cursor[0] if cursor else "not observed", "| input groups", len(groups),
          "| maximum readers", maximum, flush=True)
    reader = Reader(products)
    streams = deque()
    if groups:
        streams.append(iter(groups))
    if cursor:
        streams.append(markers(folder, products, cursor))
    totals = Counter()
    next_log = start + 15
    reason = "finished the selected files"
    with ThreadPoolExecutor(max_workers=maximum) as pool:
        while streams:
            if time.monotonic() - start > 600 or reader.remaining <= 0:
                reason = "reached the time or byte limit"
                break
            if phases(folder, proc) != (parent, p3):
                reason = "the live phase changed"
                break
            size = capacity(proc, maximum)
            if not size:
                reason = "storage or memory pressure rose"
                break
            batch = []
            while streams and len(batch) < 2 * size:
                stream = streams.popleft()
                item = next(stream, None)
                if item is not None:
                    batch.append(item)
                    streams.append(stream)
            # Each batch is bounded even if an individual storage request blocks.
            for offset in range(0, len(batch), size):
                for counts in pool.map(reader.group, batch[offset:offset + size]):
                    totals.update(counts)
            if time.monotonic() >= next_log:
                print("Readers", size, "| file stats", totals["stats"], "| small files read",
                      totals["reads"], "| MiB", round(totals["bytes"] / MIB, 1), flush=True)
                next_log = time.monotonic() + 15
    print("Read-ahead stopped because", reason, "| file stats", totals["stats"],
          "| small files read", totals["reads"], "| MiB", round(totals["bytes"] / MIB, 1),
          "| unavailable", totals["unavailable"])


def main(folder):
    os.umask(0o077)
    path = folder.parent / "read-ahead.lock"
    with os.fdopen(os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600), "r+") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("A verification read-ahead helper is already running.")
            return
        try:
            run(folder)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            print("Read-ahead stopped.", type(exc).__name__, "The coordinators are unaffected.")
            return 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    args = parser.parse_args()
    raise SystemExit(main(args.folder.resolve(strict=True)))
