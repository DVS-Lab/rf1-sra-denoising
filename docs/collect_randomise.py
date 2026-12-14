"""Inspect the P012 run and collect verified group outputs. Never submit jobs."""
from __future__ import annotations

from bisect import bisect_left
import csv
from datetime import datetime
import fcntl
from itertools import product
import math
import os
from pathlib import Path
import re
import sys
import tempfile
import zipfile

if __name__ == "__main__":
    sys.path.insert(0, str(Path(sys.argv[1]).resolve(strict=True) / "code"))

import common

REVISION = "6d08cf8c00d006918c0b27fd6f4848523597c543"
TESTS = tuple(product(common.MEASURES, ("P1-P0", "P2-P0", "P2-P1")))
MAPS = ("t", "signed_extent", "corrp_pair", "corrp_nine", "t_pair05", "t_nine05")
N = 10_000


class Invalid(ValueError):
    pass


def check(ok, message):
    if not ok:
        raise Invalid(message)


def snapshot(root):
    lock = root / "run.lock"
    held = False
    if lock.is_file():
        with lock.open("rb") as f:
            try:
                fcntl.flock(f, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                held = True
    path = root / "progress.json"
    sample = common.read(path) if path.exists() else {}
    count = sum(1 for _ in (root / "fragments").glob("*/complete.json"))
    when = datetime.fromtimestamp(path.stat().st_mtime).astimezone().strftime("%F %T %Z") if sample else "-"
    print("Lock", "held" if held else "free", "| saved batches", f"{count}/54", "| queue sample", when)
    if not (root / "results/complete.json").is_file():
        print("No final results.", "Run still active." if held else "No active launcher detected.")
        if sample:
            print("Last sample", {k: sample.get(k) for k in
                  ("completed", "active", "ready", "preparing", "available_gib", "memory_stall_percent",
                   "io_stall_percent", "swap_bytes_per_second")})
        if not held and (root / "run.log").is_file():
            log = (root / "run.log").read_text(errors="replace").split("Checking the original handoff")[-1]
            frames = re.findall(r'File "(?:[^"]*/)?(randomise_(?:stats|group)\.py)", line (\d+)', log)
            errors = re.findall(r"^([A-Za-z]+Error|[A-Za-z]+Exception):", log, re.M)
            if errors:
                print("Last error", errors[-1], "at", " ".join(frames[-1]) if frames else "unknown location")
            print("Private diagnostics", Path("work") / root.name / "run.log")
        return False
    return True


def verify(results):
    receipt = common.read(results / "complete.json")
    data = receipt["data"]
    check(common.digest(data) == receipt["digest"], "Broken result receipt")
    check(set(data["files"]) == {"summary.tsv", "clusters.tsv", "maps.json"}, "Unexpected result files")
    common.verify({str(common.safe_child(results, k)): v for k, v in data["files"].items()})
    maps = common.read(results / "maps.json")
    names = [*(m + ".nii.gz" for m in MAPS), "max_extent.txt"]
    expected = {f"{m}_{p}/{f}" for m, p in TESTS for f in names}
    check(set(maps) == expected, "Missing or unexpected map or maximum series")
    common.verify({str(common.safe_child(results, k)): v for k, v in maps.items()})
    return data["meta"], sorted(expected)


def rows(path):
    with path.open(newline="") as f:
        for row in csv.DictReader(f, delimiter="\t"):
            key = row["measure"], row["contrast"]
            check(key in TESTS, "Unknown comparison")
            yield key, row


def validate(results, meta):
    summary = list(rows(results / "summary.tsv"))
    check(len(summary) == len(TESTS) and set(dict(summary)) == set(TESTS), "Expected all nine comparisons")
    groups = {k: [] for k in TESTS}
    for key, row in rows(results / "clusters.tsv"):
        groups[key].append(row)

    overview, details = [], []
    for (task, pair), row in summary:
        meta_task = meta["measures"][task]
        people, visits, mask = (int(row[k]) for k in ("people", "visits", "mask_voxels"))
        check(1 < people <= visits and mask > 0 and
              all(int(row[k]) == meta_task[k] for k in ("people", "visits", "mask_voxels")),
              "Sample or mask mismatch")
        left, right = ((int(row[k + "_searched"]) for k in ("nacc_left", "nacc_right"))
                       if meta["atlas"] else (None, None))
        filename = results / f"{task}_{pair}" / "max_extent.txt"
        dist = [int(x) for x in filename.read_text().split()]
        entries = groups[task, pair]
        largest = max((int(r["voxels"]) for r in entries), default=0)
        check(len(dist) == N and min(dist) >= 0 and max(dist) <= mask
              and dist[0] == int(row["largest"]) == largest, "Incorrect maximum extent series")
        dist.sort()

        def probabilities(size):
            exceedances = N - bisect_left(dist, size)
            return exceedances / N, min(N, 9 * exceedances) / N

        pair_count = nine_count = 0
        overlap = []
        for r in entries:
            size = int(r["voxels"])
            p, adjusted = probabilities(size)
            t, x, y, z = (float(r[k]) for k in ("peak_t", "x_mm", "y_mm", "z_mm"))
            check(0 < size <= mask and all(math.isfinite(v) for v in (t, x, y, z)) and abs(t) >= 3.1
                  and r["direction"] == ("positive" if t > 0 else "negative")
                  and float(r["p_pair"]) == p and float(r["p_nine"]) == adjusted,
                  "Inconsistent cluster direction, size or p value")
            pair_count += p <= .05
            nine_count += adjusted <= .05
            lateral = "-"
            if meta["atlas"]:
                a, b = int(r["nacc_left"]), int(r["nacc_right"])
                check(0 <= a <= left and 0 <= b <= right and a + b <= size, "Invalid NAcc overlap")
                lateral = f"{a}/{b}"
                if a + b:
                    overlap.append(p)
            if p <= .05:
                details.append((task, pair, size, p, adjusted, t, x, y, z, lateral))
        best, adjusted = probabilities(largest)
        check((best, adjusted, pair_count, nine_count) ==
              (float(row["min_p_pair"]), float(row["min_p_nine"]),
               int(row["clusters_pair05"]), int(row["clusters_nine05"])), "Inconsistent summary")
        coverage = f"{left}/{right}" if meta["atlas"] else "-"
        best_overlap = min(overlap) if overlap else ("none" if meta["atlas"] else "-")
        overview.append((task, pair, people, visits, mask, largest, best, adjusted, pair_count, nine_count,
                         coverage, best_overlap))
    return overview, details


NOTES = """RF1 whole-brain group contrasts
P1-P0, P2-P0 and P2-P1 are signed differences in reward COPEs, with repeat
visits averaged within participants. P1 adds six aCompCor terms to P0.
P2 adds mean WM and CSF to P0. The common mask requires all participants.

FSL randomise, cluster extent at t = 3.1, 10,000 sign assignments.
p_pair accounts for space and both directions. p_nine also accounts for
the nine comparisons by Bonferroni correction. Tables give p values.
corrp images contain 1 minus p. t_pair05 and t_nine05 retain significant
clusters at p <= .05. Cluster significance does not localize the effect
to each voxel. NAcc overlap is descriptive. Peak coordinates are MNI mm.
"""


def bundle(root, results, names, details):
    # Only group tables and the exact group map set. No recursive directory export.
    out = root.parent / f"{root.name}-group.zip"
    columns = ("measure", "contrast", "voxels", "p_pair", "p_nine", "peak_t", "x_mm", "y_mm", "z_mm",
               "nacc_L/R")
    with tempfile.TemporaryDirectory(dir=root.parent) as temp:
        partial = Path(temp) / "group.zip"
        with zipfile.ZipFile(partial, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=1) as z:
            z.writestr("README.txt", NOTES + "Analysis commit " + REVISION + "\n")
            for name in ["summary.tsv", "clusters.tsv", *names]:
                z.write(results / name, name)
            for name, index in (("clusters_pair05.tsv", 3), ("clusters_nine05.tsv", 4)):
                table = [columns] + [r for r in details if r[index] <= .05]
                z.writestr(name, "".join("\t".join(map(str, r)) + "\n" for r in table))
        with zipfile.ZipFile(partial) as z:
            check(z.testzip() is None, "Group ZIP verification failed")
        verify(results)
        os.replace(partial, out)
    return out


def collect(root, folder):
    if not snapshot(root):
        return False
    method = common.read(root / "method.json")
    check(method["plan"] == folder.name and method["seal"] == common.read(folder / "seal.json")
          and method["handoff"] == common.sha(folder / "latest-handoff.json")
          and root.name == f"randomise-p012-{folder.name}-{common.digest(method)[:12]}"
          and method["revision"] == REVISION and method["extent_t"] == 3.1 and method["assignments"] == N,
          "Run does not match the original handoff or launch settings")
    results = root / "results"
    meta, names = verify(results)
    overview, details = validate(results, meta)
    print("Verified all 9 comparisons, 54 group maps and 9 maximum-extent series.")
    print("Measure pair people visits mask largest minP_pair minP_nine hits_pair hits_nine NAcc_L/R bestOverlapP_pair")
    for row in overview:
        print(*row)
    print("Clusters at p_pair <= .05 |", len(details), "| also p_nine <= .05 |",
          sum(r[4] <= .05 for r in details))
    if details:
        print("Measure pair voxels p_pair p_nine peak_t x_mm y_mm z_mm NAcc_overlap_L/R")
        for row in sorted(details, key=lambda r: (r[3], -r[2]))[:60]:
            print(*row)
        if len(details) > 60:
            print("Showing 60 clusters. All passing clusters are in the group archive.")
    print("Private group archive", bundle(root, results, names, details))
    return True


def main():
    os.umask(0o077)
    folder = common.current()
    roots = sorted((p for p in common.WORK.glob(f"randomise-p012-{folder.name}-*")
                    if p.is_dir() and not p.is_symlink() and re.fullmatch("[0-9a-f]{12}", p.name.split("-")[-1])),
                   key=lambda p: p.stat().st_mtime_ns, reverse=True)
    if not roots:
        print("No randomise launch directory for the current original plan.")
        return 1
    complete = True
    for root in roots:
        print("Run", root.name)
        try:
            complete &= collect(root, folder)
        except Invalid as error:
            print("Collection stopped.", error)
            complete = False
        except (OSError, ValueError, KeyError, TypeError, zipfile.BadZipFile) as error:
            print("Check failed.", type(error).__name__, "at collector line", last_line(error))
            complete = False
    return 0 if complete else 1


def last_line(error):
    tb = error.__traceback__
    while tb.tb_next and tb.tb_next.tb_frame.f_code.co_filename == __file__:
        tb = tb.tb_next
    return tb.tb_lineno


if __name__ == "__main__":
    sys.exit(main())
