"""Status and patient resume of the existing supplemental checkout only."""
from __future__ import annotations

from collections import Counter
import fcntl
import os
from pathlib import Path
import sys
import time

import common as c


def current(root):
    name = c.read(root / "work/current.json")["plan"]
    if len(name) != 16 or any(x not in "0123456789abcdef" for x in name):
        raise ValueError("Invalid sealed plan")
    return c.safe_child(root / "work", name)


def held(path):
    if not path.exists():
        return False
    with path.open("rb") as stream:
        try:
            fcntl.flock(stream, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
    return False


def read_if(path):
    return c.read(path) if path.is_file() else {}


def phase(folder):
    q = read_if(folder / "progress.json")
    last = read_if(folder / "latest.json")
    live = held(folder.parent / "project.lock")
    if (read_if(folder / "latest-handoff.json").get("complete") and last.get("result") == "passed"
            and last.get("stage") == "p3"):
        return "handoff complete", q
    ready = sum(q.get("ready", {}).values())
    active = sum(q.get("active", {}).values())
    issues = []
    if (q.get("memory_stall_percent") or 0) >= 5:
        issues.append("RAM pressure")
    if (q.get("io_stall_percent") or 0) >= 15 or (q.get("iowait_percent") or 0) >= 25:
        issues.append("I/O pressure")
    if (q.get("swap_bytes_per_second") or 0) >= 2**20:
        issues.append("swapping")
    seconds = time.time() - (folder / "progress.json").stat().st_mtime if q else None
    if live and (seconds is None or seconds > 100 or not (ready or active)):
        return "live, checking inputs or verifying handoff | queue sample stale or drained", q
    state = "live" if live else "inactive, last checkpoint"
    if issues and ready and not active:
        state += " | " + ", ".join(issues)
    return state, q


def inspect(folder, base):
    plan = c.load_plan(folder)
    if plan["parent"]["folder"] != str(base):
        raise ValueError("Wrong supplemental parent")
    state, q = phase(folder)
    last = read_if(folder / "latest.json")
    eligible = [r for r in plan["rows"] if c.PIPES[3] in r["eligible"]]
    for row in eligible:
        variant = row["nuisance"]["variants"][c.PIPES[3]]
        if [variant["components"][k]["mask"] for k in variant["tissue_columns"]] != ["WM"]*5 + ["CSF"]*5:
            raise ValueError("Wrong P3 selector")
    print("P3", state, "| eligible", len(eligible), "| ineligible", len(plan["rows"])-len(eligible), flush=True)
    if state == "handoff complete":
        counts = last["counts"]
        print("P3 validated L1", sum(counts.get(f"l1_{t}_P3", 0) for t in c.TASKS),
              "| all-four matched sets", counts["all_four"], "| failures", counts.get("failures", 0))
        return True
    print("P3 queue sample | active", sum(q.get("active", {}).values()), "| ready",
          sum(q.get("ready", {}).values()), "| failed", q.get("failures"), "| review", q.get("review"))
    return False


def resume(runner, base, revision):
    # The supervision scripts come from the pinned archive. Numerical definitions
    # and the identity used for all jobs must match the immutable P3 checkout.
    c.PROJECT, c.WORK = runner, runner / "work"
    os.chdir(runner)
    os.environ.update(DEN_OUTPUT_ROOT=str(runner / "derivatives"), DEN_PROJECT=str(runner))
    c.single_thread()
    import models
    import spatial
    import jobs
    import workflow
    import MakeConfounds
    import membership

    models.ROOT = runner
    folder = current(runner)
    with c.lock(runner / "work/p3-launch.lock", wait=True):
        if inspect(folder, base):
            return 0
        plan = c.load_plan(folder)
        if c.code_state() != plan["code"] or plan["roots"]["output"] != str(runner / "derivatives"):
            raise ValueError("P3 checkout or derivative root changed since sealing")
        for module in (models, spatial, MakeConfounds, membership):
            if c.sha(runner / "code" / Path(module.__file__).name) != c.sha(module.__file__):
                raise ValueError("P3 scientific definitions have changed")
        print("Supplement supervisor", revision, "| sealed fit revision", plan["revision"], flush=True)
        # A lock holder may be in the last verification pass. Never count its
        # incomplete attempts as failures or take over until all workers leave.
        with c.lock(runner / "work/project.lock", wait=True):
            if read_if(folder/"latest-handoff.json").get("complete"):
                return 0
            counts = Counter()
            targets = 0
            for row in plan["rows"]:
                if c.PIPES[3] not in row["eligible"]:
                    continue
                targets += 1
                path = folder / "attempts" / f"l1-P3-{row['id']}.json"
                status = read_if(path)
                if status.get("status") == "complete":
                    marker = jobs.unseal(status["marker"])
                    if (marker["key"] != path.stem or marker["plan"] != plan["id"]
                            or marker["revision"] != plan["revision"]):
                        raise ValueError("Wrong P3 receipt")
                counts[status.get("status", "pending")] += 1
            print("L1 sealed checkpoints", counts["complete"], "of", targets, "| pending", counts["pending"],
                  "| interrupted", counts["running"], "| failed", counts["failed"], "| review", counts["review"])
            l2 = Counter(c.read(p)["status"] for p in (folder/"attempts").glob("l2-P3-*.json"))
            print("L2 attempts", dict(l2), "| additional L2 jobs depend on validated run membership")
        return workflow.main(["p3", "--resume-patient", "--base-plan", str(base),
                              "--jobs", "auto", "--reserve-cpu", "4", "--reserve-gib", "16"])


if __name__ == "__main__":
    sys.exit(resume(Path(sys.argv[1]).resolve(strict=True), Path(sys.argv[2]).resolve(strict=True), sys.argv[3]))
