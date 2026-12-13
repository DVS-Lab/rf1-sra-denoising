"""Reproduce the completed report, measure age moderation and inspect matched P2 maps."""
from __future__ import annotations

import argparse
from collections import defaultdict
import hashlib
from itertools import groupby
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", type=Path)
    parser.add_argument("original", type=Path)
    parser.add_argument("--publish-original", action="store_true")
    parser.add_argument("--readers", type=int, choices=range(1, 13), default=6)
    args = parser.parse_args()
    sys.path.insert(0, str(args.base.resolve(strict=True) / "code"))

import numpy as np

import common
import pairs
import p01_group as group
from p01_group import require
import p01_report as display

TARGET = "reports/p01-group.html"


def scan_age(rows, members):
    """Use only the sealed visit age. The baseline fallback is specific to visit one."""
    ages = set()
    for m in members:
        row = rows[m]
        value = row.get("visit_age")
        if value is None and row["session"] == "ses-01":
            value = row.get("baseline_age")
        if value is not None:
            require(isinstance(value, (float, int)) and math.isfinite(value) and value > 0,
                    "Invalid age in the frozen cohort")
            ages.add(value)
    require(len(ages) <= 1, "Age disagrees across constituent runs")
    return next(iter(ages), None)


def moderation(observations, *, baseline=False, fixed_only=False):
    """OLS difference-on-age slope with HC3 covariance. Each person has unit weight."""
    people = defaultdict(list)
    for subject, session, age, change, fixed in observations:
        if age is None or (baseline and session != "ses-01") or (fixed_only and not fixed):
            continue
        people[subject].append((age, change))
    n = len(people)
    used = sum(map(len, people.values()))
    result = dict(n=n, visits=used)
    if n < 3:
        return result
    ages, y = np.array([np.mean(v, axis=0) for v in people.values()]).T
    x = (ages - ages.mean()) / 10.
    ss = float(x @ x)
    if ss <= 0:
        return result
    slope = float(x @ (y - y.mean()) / ss)
    h = 1. / n + x * x / ss
    if np.any(1 - h <= 1e-10):
        return result
    errors = (y - y.mean() - slope * x) / (1 - h)
    se = float(np.linalg.norm(x * errors) / ss)
    if se <= np.finfo(float).eps * max(1., abs(slope)):
        return result
    critical = 1.959963984540054
    result.update(slope=slope, se=se, low=slope - critical * se, high=slope + critical * se,
                  p=math.erfc(abs(slope / se) / math.sqrt(2)))
    return result


def add_p2(pair, status, rows):
    """Missing exact-subset P2 fits affect only the three-pipeline display."""
    a, _, c = common.PIPES[:3]
    e = pair[a]
    members = e["members"]
    if not all(c in rows[m]["eligible"] for m in members):
        return pair
    key = "l2-P2-" + e["membership"] if len(members) > 1 else "l1-P2-" + members[0]
    if key not in status:
        return pair
    return {**pair, c: dict(e, pipeline=c)}


def collect(items, reader, workers, rows, rois):
    """Recompute exactly the first analysis, keeping three-way maps on their own support."""
    kept, observations = [], []
    original = group.Maps()
    comparisons = [group.Maps() for _ in range(3)]
    triples = 0
    done = 0
    for subject, person in groupby(group.stream(items, reader, workers), key=lambda item: item[0][0]):
        sums = np.zeros_like(original.sums)
        counts = np.zeros_like(original.count)
        all_sums = np.zeros((3, *group.GRID))
        all_counts = np.zeros_like(counts)
        for (_, session, fixed, pair), (values, mask) in person:
            sums += np.where(mask, values[:2], 0)
            counts += mask
            if len(values) == 3:
                all_sums += np.where(mask, values, 0)
                all_counts += mask
                triples += 1
            entry = group.region(values[:2], mask, rois)
            if entry is not None:
                kept.append((subject, *entry, fixed))
                sides = entry[0]
                age = scan_age(rows, pair[common.PIPES[0]]["members"])
                change = float(sides[:, 1].mean() - sides[:, 0].mean())
                observations.append((subject, session, age, change, fixed))
            done += 1
            if done % 100 == 0 or done == len(items):
                print("  Checked", done, "of", len(items), "matched visits", flush=True)
        original.add(sums, counts)
        if all_counts.any():
            for maps, indexes in zip(comparisons, ([0, 1], [0, 2], [1, 2])):
                maps.add(all_sums[indexes], all_counts)
    age = moderation(observations)
    age.update(missing=sum(item[2] is None for item in observations),
               baseline=moderation(observations, baseline=True),
               fixed=moderation(observations, fixed_only=True))
    return kept, original, age, comparisons, triples


def verify_original(path, regenerated, results):
    """Return only the independently rendered document. No source HTML enters the git index."""
    require(not path.is_symlink() and path.is_file(), "Original HTML unavailable")
    require(all(r["n"] >= 100 and r["map_n"] >= 100 for r in results.values())
            and len(results) == 3, "Expected three large group summaries")
    output = regenerated.encode("utf-8")
    require(regenerated.count("data:image/png;base64,") == 9, "Expected nine group panels")
    require(path.read_bytes() == output, "Original file differs from the independently regenerated report")
    return output


def append_report(root, data):
    """One fixed target on remote main. No checkout updates or inherited staged entries."""
    def git(*argv, **kwargs):
        return subprocess.check_output(["git", "-C", str(root), *argv], **kwargs).decode().strip()

    git("fetch", "-q", "origin", "main")
    tip = git("rev-parse", "FETCH_HEAD")
    oid = git("hash-object", "-w", "--stdin", input=data)
    old = git("ls-tree", tip, "--", TARGET)
    if old:
        require(old.split()[:3] == ["100644", "blob", oid], "Refusing to replace an existing HTML report")
        return tip
    with tempfile.TemporaryDirectory(dir=root / "work") as tmp:
        env = dict(os.environ, GIT_INDEX_FILE=str(Path(tmp) / "index"))
        git("read-tree", tip, env=env)
        git("update-index", "--add", "--cacheinfo", f"100644,{oid},{TARGET}", env=env)
        tree = git("write-tree", env=env)
        change = git("diff-tree", "--no-commit-id", "--name-status", "-r", tip, tree)
        require(change == "A\t" + TARGET, "Unexpected files in publication tree")
        commit = git("commit-tree", tree, "-p", tip, "-m",
                     "Publish the independently reproduced aggregate P0 and P1 reward report")
        git("push", "origin", commit + ":refs/heads/main")
        return commit


def publish(root, data):
    expected = r"(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)DVS-Lab/rf1-sra-denoising(?:\.git)?"
    for flag in ([], ["--push"]):
        urls = common.git("remote", "get-url", *flag, "--all", "origin", root=root)
        require(re.fullmatch(expected, urls, re.I), "Unexpected GitHub destination")
    commit = append_report(root, data)
    print("Verified aggregate HTML on main", commit, "SHA256", hashlib.sha256(data).hexdigest())


def summary(ages, counts):
    def fmt(value):
        return "NA" if value is None else f"{value:.7g}"
    output = ["P1 minus P0 in bilateral NAcc | age in decades",
              "Measure | people visits missing-age-visits slope HC3-SE CI-low CI-high p Holm-p "
              "baseline-N slope L2-N slope | P012-map-N visits"]
    for task, name in group.TASKS.items():
        r = ages[task]
        values = [r.get(k) for k in ("n", "visits", "missing", "slope", "se", "low", "high", "p", "holm")]
        for key in ("baseline", "fixed"):
            values.extend([r[key]["n"], r[key].get("slope")])
        output.append(name + " | " + " ".join(map(fmt, values)) + " | " + " ".join(map(str, counts[task])))
    return "\n".join(output)


def export_maps(output, task, comparisons):
    """All six volumes share participants and the same paired within-visit mask."""
    if comparisons[0].n < 2:
        return None
    a, b, c = (m.finish() for m in comparisons)
    require(all(np.array_equal(a["count"], m["count"]) for m in (b, c)), "Inconsistent three-way support")
    images = [a["P0"], a["P1"], b["P1"], a["P1_minus_P0"], b["P1_minus_P0"], c["P1_minus_P0"]]
    names = ["P0", "P1", "P2", "P1_minus_P0", "P2_minus_P0", "P2_minus_P1"]
    for name, data in zip(names, images):
        group.save_image(output / f"{task}_{name}.nii.gz", data)
    for name, m in zip(names[3:], (a, b, c)):
        for field in ("paired_t", "t_support"):
            group.save_image(output / f"{task}_{name}_{field}.nii.gz", m[field])
    for field in ("support", "count"):
        group.save_image(output / f"{task}_{field}.nii.gz", a[field])
    return images, a["support"]


def run(base, original, workers, publish_original):
    from p012_view import interactive
    require(base == common.PROJECT, "Expected original checkout")
    folder = common.current()
    require(original.parent == common.WORK and original.name.startswith("p01-group-"),
            "Expected the original group report directory")
    plan, status, visits, final = pairs.index(folder)
    require(final and common.code_state() == plan["code"], "Expected complete original P0-P2 handoff")
    require(tuple(common.PIPES[:3]) == ("P0-noacompcor", "P1-acompcor6", "P2-wmcsf"), "Unexpected pipelines")
    rois, atlas = group.atlas(os.environ["FSLDIR"])
    output = Path(tempfile.mkdtemp(prefix="age-p012-", dir=common.WORK))
    print("Private follow-up", output, flush=True)
    rows = {r["id"]: r for r in plan["rows"]}
    grouped = defaultdict(list)
    for visit in visits:
        for task, pair in visit.items():
            e = pair[common.PIPES[0]]
            grouped[task].append((e["subject"], e["session"], e["analysis_level"] == "L2",
                                  add_p2(pair, status, rows)))

    def read(item):
        return group.read_pair(plan, status, rows, item[3], include_p2=len(item[3]) == 3)

    results, ages, counts, panels, images = {}, {}, {}, [], {}
    for i, (task, label) in enumerate(group.TASKS.items()):
        items = sorted(grouped[task], key=lambda item: item[:2])
        require(items and len({row[:2] for row in items}) == len(items), "Empty or repeated visit")
        print(label, flush=True)
        kept, maps, ages[task], comparisons, triples = collect(items, read, workers, rows, rois)
        r = group.statistics(kept, group.SEED + i)
        r.update(available=len(items), map_n=maps.n, dropped=len(items) - len(kept))
        results[task] = r
        panels.append(display.panel(label, maps.finish(), rois, group.AFFINE))
        counts[task] = [comparisons[0].n, triples]
        images[task] = export_maps(output, task, comparisons)
    group.adjust(ages)
    group.adjust(results)
    require(common.current() == folder and common.read(folder / "latest-handoff.json")["complete"]
            and common.read(folder / "latest.json")["result"] == "passed", "Original handoff changed")
    common.write(output / "age.json", dict(plan=plan["id"], atlas=atlas, ages=ages, three_way=counts,
                 method="P1 minus P0 versus mean visit age in decades, participant means, HC3 normal reference"))
    text = summary(ages, counts)
    (output / "age.txt").write_text(text + "\n")
    print("Aggregate age and coverage results", text, sep="\n", flush=True)
    meta = dict(status="completed handoff", atlas=atlas, bootstraps=group.BOOTSTRAPS, flips=group.FLIPS)
    rebuilt = display.report(meta, results, panels, group.TASKS)
    try:
        checked = verify_original(original / "report.html", rebuilt, results)
        print("Exact match to independently rendered aggregate report.", flush=True)
        if publish_original:
            publish(base, checked)
    except (OSError, subprocess.CalledProcessError, ValueError) as exc:
        print("Report publication not confirmed.", str(exc) if isinstance(exc, ValueError) else type(exc).__name__)
    print("Rendering private P0/P1/P2 group maps", flush=True)
    (output / "compare.html").write_text(interactive(ages, counts, images, rois), encoding="utf-8")
    print("Open", output / "compare.html", flush=True)


if __name__ == "__main__":
    os.umask(0o077)
    common.single_thread()
    try:
        run(args.base.resolve(), args.original.resolve(), args.readers, args.publish_original)
    except (OSError, ValueError, KeyError, TypeError, IndexError) as exc:
        message = str(exc) if isinstance(exc, ValueError) and "/" not in str(exc) and "sub-" not in str(exc) else type(exc).__name__
        raise SystemExit(f"Follow-up stopped. {message}. Check the original handoff.") from None
