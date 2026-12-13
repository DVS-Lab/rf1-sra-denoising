"""Print aggregate RF1 coverage from queue checkpoints or checked handoffs. No imaging reads."""
import csv
from collections import Counter
from datetime import datetime
import json
from pathlib import Path
import re
import sys


def read(path):
    return json.loads(path.read_text()) if path.is_file() else {}


def current(work):
    name = read(work / "current.json").get("plan", "")
    if not name:
        return None
    if not re.fullmatch("[0-9a-f]{16}", name) or (work / name).is_symlink():
        raise ValueError("Unexpected plan path")
    return work / name


def table(path):
    with path.open(newline="") as f:
        yield from csv.DictReader(f, delimiter="\t")


def provisional(folder, progress, membership):
    """Use only the drained original queue. The pilot can occupy the same run directory."""
    if (not progress or progress["pilot"] or any(progress["active"].values()) or
            any(progress["ready"].values()) or progress["review"] or progress["failures"]):
        return None
    run = max((p for p in (folder / "runs").glob("*") if p.name.isdecimal()), default=None)
    if not run:
        return None
    status = read(run / "status.json")
    if (not status or len(status) != progress["completed"] or
            any(v["status"] != "complete" for v in status.values())):
        return None
    inventory = []
    valid = set()
    for row in table(folder / "inventory.tsv"):
        row["eligible"] = json.loads(row["eligible"])
        inventory.append(row)
        for pipe in row["eligible"]:
            if status.get(f"l1-{pipe[:2]}-{row['id']}", {}).get("stage") != "l1":
                return None
            valid.add((row["id"], pipe))
    stages = Counter(v["stage"] for v in status.values())
    if len(valid) != stages["l1"] or sum(bool(r["eligible"]) for r in inventory) != stages["smoothing"]:
        return None
    estimates = []
    for rows in membership.partition(inventory).values():
        for e in membership.sets(rows, valid)[0]:
            if "p01" not in e["scopes"]:
                continue
            if e["analysis_level"] == "L2":
                key = f"l2-{e['pipeline'][:2]}-{e['membership']}"
                if status.get(key, {}).get("stage") != "l2":
                    return None
            estimates.append(e)
    primary = membership.SCOPES["p01"]
    pairs = sum(all((r["id"], p) in valid for p in primary) for r in inventory)
    return stages, pairs, list(membership.matched(estimates, "p01"))


def checked(folder, latest, scope, parent, membership):
    handoff = read(folder / "latest-handoff.json")
    path = Path(handoff["directory"])
    if (handoff["plan"] != folder.name or path.parent != folder / "runs" or
            not path.name.isdecimal() or path.is_symlink()):
        raise ValueError("Unexpected handoff directory")
    summary = read(path / "summary.json")
    counts = latest["counts"]
    if (summary.get("aggregate") != counts or (scope == "all_four" and
            (not parent or summary.get("parent_plan") != parent.name))):
        raise ValueError("Record does not match this handoff")
    rows = []
    for r in table(path / (scope + "-reward.tsv")):
        r["members"] = json.loads(r["members"])
        r["scopes"] = json.loads(r["scopes"])
        if (r["completion_status"] != "validated" or not r["members"] or
                membership.digest(r["members"])[:16] != r["membership"]):
            raise ValueError("Unverified membership")
        rows.append(r)
    matched = list(membership.matched(rows, scope))
    if len(matched) != len(rows) or len(matched) != counts[scope] * len(membership.SCOPES[scope]):
        raise ValueError("Matched reward count disagrees with the report")
    complete = handoff.get("complete") is True and latest["result"] == "passed"
    return complete, counts["matched_l1_" + scope], matched


def coverage(rows, first, matched_l1):
    units = [r for r in rows if r["pipeline"] == first]
    visits = {(r["subject"], r["session"], r["reward_measure"]) for r in units}
    names = {"combineddoors": "Combined Doors", "sharedreward": "Shared Reward", "trust": "Trust"}
    if len(visits) != len(units) or any(r["reward_measure"] not in names for r in units):
        raise ValueError("Duplicate or unknown reward unit")
    counts = Counter((r["reward_measure"], r["analysis_level"]) for r in units)
    if any(level not in ("L2", "L1_passthrough") for _, level in counts):
        raise ValueError("Unknown estimate level")
    print(f"Matched runs {matched_l1:,} | matched visit-measure sets {len(units):,}")
    measures_per_visit = Counter((s, v) for s, v, _ in visits)
    print(f"Distinct participants {len({s for s, _, _ in visits}):,} | "
          f"distinct visits {len(measures_per_visit):,} | "
          f"visits with all three measures {sum(n == len(names) for n in measures_per_visit.values()):,}")
    print(f"{'Reward measure':<20}{'L2':>7}{'Single L1':>12}{'Total':>9}")
    for key, label in names.items():
        paired, single = counts[key, "L2"], counts[key, "L1_passthrough"]
        print(f"{label:<20}{paired:>7,}{single:>12,}{paired+single:>9,}")


def last_preparation(work):
    path = max(work.glob("*-p3-*.log"), key=lambda p: p.stat().st_mtime_ns, default=None)
    if not path:
        return
    label = "submitted"
    phases = {"Waiting for the parent": "waiting for parent", "Reading sealed": "reading spatial receipts",
              "Checking parent cohort": "checking parent inputs", "Auditing P3": "auditing eligibility",
              "Traceback ": "launch error"}
    with path.open(errors="replace") as lines:
        for line in lines:
            for prefix, phase in phases.items():
                if line.startswith(prefix):
                    label = phase
            count = re.fullmatch(r"Audited (\d+) runs\s*", line)
            if count:
                label = f"audited {count[1]} runs"
    print("Last logged P3 step", label)


def sample(work, scope, parent, membership):
    original = scope == "p01"
    label = "P0 vs P1" if original else "All four pipelines"
    print(f"\n{label}")
    folder = current(work)
    failure = work / "failures/latest.json"
    if failure.exists() and (not folder or not (folder / "latest.json").is_file() or
            failure.stat().st_mtime_ns > (folder / "latest.json").stat().st_mtime_ns):
        print("A failed invocation was recorded. Check the latest private launch log.")
    if not folder:
        print("No sealed plan recorded.")
        if not original:
            last_preparation(work)
        return
    latest = read(folder / "latest.json")
    progress = read(folder / "progress.json")
    if not original and latest.get("stage") in ("p3_preflight", "p3_pilot", "p3"):
        print(f"P3 eligible runs {latest['counts']['eligible']:,}")
    if progress:
        stamp = datetime.fromtimestamp((folder / "progress.json").stat().st_mtime).astimezone()
        print(f"Queue snapshot {stamp:%H:%M %Z} | completed {progress['completed']:,} | "
              f"active {sum(progress['active'].values())} | ready {sum(progress['ready'].values())} | "
              f"failed {progress['failures']} | review {progress['review']}")
    if latest.get("stage") == ("full" if original else "p3") and latest.get("result") in ("passed", "partial"):
        complete, paired, rows = checked(folder, latest, scope, parent, membership)
        print("Completed handoff" if complete else "Partial handoff")
        c = latest["counts"]
        if original:
            print(f"Original fits | L1 {c['l1']:,} | L2 {c['l2']:,}")
        else:
            print(f"P3 fits | L1 {c['l1']-c.get('parent_l1', 0):,} | L2 {c['l2']-c.get('parent_l2', 0):,}")
        coverage(rows, membership.SCOPES[scope][0], paired)
    else:
        result = None
        if original and latest.get("stage") == "pilot" and latest.get("result") == "passed":
            result = provisional(folder, progress, membership)
        if result:
            stages, paired, rows = result
            print("Provisional from completed queue entries. Final verification pending.")
            print(f"Original fits | L1 {stages['l1']:,} | L2 {stages['l2']:,}")
            coverage(rows, membership.SCOPES[scope][0], paired)
        else:
            print("No final handoff recorded for this stage.")
    return folder


def main(base):
    # Use the original checkout's exact constituent grouping rules. No workflow invocation.
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(base / "code"))
    import membership
    parent = None
    for root, scope in [(base, "p01"), (base.with_name(base.name + "-p3"), "all_four")]:
        try:
            # The launcher stores physical paths even when the sibling is a symlink.
            folder = sample(root.resolve() / "work", scope, parent, membership)
            if scope == "p01":
                parent = folder
        except (OSError, ValueError, KeyError, TypeError, csv.Error):
            print("Could not reconcile this snapshot. Withholding coverage for this stage.")


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve(strict=True))
