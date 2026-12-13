"""Add P3 to a frozen RF1 cohort in a separate checkout and output namespace."""
from __future__ import annotations

import csv
import json
import re
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import MakeConfounds
import jobs
import preflight
import records
from scheduler import identical
from common import (PIPES, PROJECT, WORK, code_state, digest, freeze, git, group, load_plan,
                    lock, read, safe_child, verify, write)

P3 = PIPES[3]


def wait_for_parent(path, stack):
    folder = Path(path).resolve(strict=True)
    if (not re.fullmatch(r"[0-9a-f]{16}", folder.name) or folder.parent.name != "work"
            or folder.parent == WORK or not (folder.parent / "project.lock").is_file()):
        raise ValueError("Supply the sealed plan directory in the separate parent checkout")
    print("Waiting for the parent coordinator and its workers to finish", folder.name, flush=True)
    project_fd = stack.enter_context(lock(safe_child(folder.parent, "project.lock"), wait=True))
    parent = load_plan(folder)
    out = Path(parent["roots"]["output"])
    if not (out / ".denoising.lock").is_file():
        raise ValueError("Missing parent derivative lock")
    output_fd = stack.enter_context(lock(safe_child(out, ".denoising.lock"), wait=True))
    return folder, parent, (project_fd, output_fd)


def final_report(folder, parent):
    """Select a final full-run report, including a partial run with validated outputs."""
    terminal = {}
    for path in (folder / "records").glob("*.json"):
        data = read(path)
        if (data["stage"] == "full" and data["result"] in ("passed", "partial")
                and data["revision"] == parent["revision"] and path.stem == digest(data)[:16]):
            records.validate(data)
            terminal[digest(data["counts"])] = path
    if terminal:
        # A subsequent check can have replaced latest-handoff.json. A pilot
        # report alone cannot authorize the follow-up.
        for path in sorted((folder / "runs").glob("*/summary.json"), reverse=True):
            counts = read(path)["aggregate"]
            record = terminal.get(digest(counts))
            if record:
                return safe_child(folder, path.parent), record, counts
    raise ValueError("Parent has no final full-run report. Inspect its private launch log before retrying P3.")


def entries(path):
    with path.open(newline="") as stream:
        yield from csv.DictReader(stream, delimiter="\t")


def checked_marker(job, path, parent):
    if str(job.marker) != path or job.marker.is_symlink():
        raise ValueError("Parent handoff points to an unexpected completion marker")
    marker = jobs.unseal(path)
    if (any(marker[k] != v for k, v in job.identity.items()) or marker["marker"] != path
            or marker["parents"] != [p["marker"] for p in job.parents]
            or (job.stage != "smoothing" and
                (marker["plan"], marker["revision"]) != (parent["id"], parent["revision"]))):
        raise ValueError("Parent completion marker disagrees with its frozen job")
    return marker  # all product fingerprints are checked before publishing each handoff


class ParentFits:
    """Index validated parent outputs. Keep the original FEAT directories read-only."""

    def __init__(self, folder, parent):
        self.plan = parent
        self.rows = {r["id"]: r for r in parent["rows"]}
        report, record, counts = final_report(folder, parent)
        manifests = [safe_child(report, name) for name in ("smoothing.tsv", "L1.tsv", "L2.tsv")]
        self.lineage = dict(plan=parent["id"], folder=str(folder), report=str(report), result=read(record)["result"],
                            files=freeze([folder / "seal.json", record, report / "summary.json", *manifests]))
        self.smooth = {r["id"]: (r["marker"], r["bold"], r["status"]) for r in entries(manifests[0])}
        self.l1 = {(r["id"], r["pipeline"]): r["marker"] for r in entries(manifests[1])}
        self.l2 = defaultdict(list)
        seen = set()
        for r in entries(manifests[2]):
            key = r["membership"], r["pipeline"]
            if key in seen:
                raise ValueError("Duplicate parent L2 membership")
            seen.add(key)
            if r["pipeline"] in PIPES[:3]:
                members = json.loads(r["members"])
                unit = r["subject"], r["session"], r["reward_measure"]
                if (not members or digest(members)[:16] != r["membership"]
                        or any(group(self.rows[m]) != unit for m in members)):
                    raise ValueError("Inconsistent parent L2 membership")
                self.l2[unit].append((dict(r, members=members), r["marker"]))
        if (len(self.l1) != counts["l1"] or len(seen) != counts["l2"] or
                len(self.smooth) != sum(counts.get(k, 0) for k in ("generated", "reuse", "passthrough"))
                or not self.smooth.keys() <= self.rows.keys()
                or any(m not in self.smooth or p not in self.rows[m]["eligible"] for m, p in self.l1)):
            raise ValueError("Parent manifests disagree with the final full-run counts or eligibility")

    def seed(self, queue, rows):
        """Load the seals for one group without submitting any of its parent jobs."""
        def reuse(collection, key, job, path):
            marker = checked_marker(job, path, self.plan)
            collection[key] = marker
            queue.status[job.key] = dict(stage=job.stage, status="complete", fresh=False,
                                         parent_plan=self.plan["id"])
            return marker

        for row in rows:
            m = row["id"]
            if m not in self.smooth:
                continue
            original = self.rows[m]
            path, bold, status = self.smooth[m]
            smooth = reuse(queue.smooth, m, jobs.smooth_job(self.plan, original), path)
            if (smooth["result"]["bold"], smooth["result"]["status"]) != (bold, status):
                raise ValueError("Parent smoothing handoff disagrees with the sealed image")
            inherited = []
            for p in PIPES[:3]:
                if (m, p) in self.l1:
                    job = jobs.l1_job(self.plan, original, p, smooth)
                    inherited.append(reuse(queue.l1, (m, p), job, self.l1[m, p]))
            identical(inherited, ("mask_sha256", "mean_func_sha256", "task_design_sha256"))
        by_members = defaultdict(list)
        for est, path in self.l2.get(group(rows[0]), ()):
            job = jobs.l2_job(self.plan, est, queue.l1)
            marker = reuse(queue.l2, (est["membership"], est["pipeline"]), job, path)
            by_members[est["membership"]].append(marker)
        for markers in by_members.values():
            identical(markers, ("mask_sha256",))


def prepare_row(old, folder, baseline, roots):
    row = dict(old, eligible=[p for p in old["eligible"] if p != P3])
    if not old["eligible"]:
        return row
    original = old["nuisance"]
    variants = {p: v for p, v in original["variants"].items() if p != P3}
    issues = {p: v for p, v in original["issues"].items() if p != P3}
    row["nuisance"] = dict(variants=variants, issues=issues, audit=original["audit"])
    if row["id"] not in baseline.smooth:
        issues[P3] = "parent_smoothing_unavailable"
        return row
    directory = safe_child(folder, "inputs", row["id"], "nuisance")
    result = MakeConfounds.prepare(row, directory, roots, pipelines=(P3,),
                                   historical=original["audit"]["historical"])
    row["nuisance"]["audit"] = result["audit"]
    issues.update(result["issues"])
    if P3 in result["variants"]:
        new = result["variants"][P3]
        if any(new[k] != v[k] for v in variants.values() for k in ("common_sha256", "common_columns")):
            raise ValueError("P3 common nuisance block differs from the parent plan")
        variants[P3] = new
        row["eligible"].append(P3)
        _, bold, status = baseline.smooth[row["id"]]
        row["candidate"] = dict(old["candidate"], status="reuse", bold=bold, parent_status=status)
        # Bind new fits to the parent's actual EVs and the new P3 matrix.
        row["prepared"] = {p: old["prepared"][p] for p in row["ev"]["files"]}
        row["prepared"].update(freeze([new["path"], new["sidecar"]]))
    return row


def prepare(baseline, paths, tools, workers, fds):
    parent = baseline.plan
    state = code_state()
    revision = git("rev-parse", "HEAD")
    templates = freeze((PROJECT / "templates").glob("*.fsf"))
    if (tools != parent["tools"] or state["config"] != parent["code"]["config"]
            or {Path(k).name: v for k, v in templates.items()} !=
               {Path(k).name: v for k, v in parent["templates"].items()}
            or git("rev-parse", "HEAD:code/models.py") != git("rev-parse", parent["revision"] + ":code/models.py")):
        raise ValueError("Parent and P3 must use the same tools, model definitions, configuration and templates")
    identity = dict(roots=paths, tools=tools, code=state, parent=baseline.lineage, templates=templates,
                    **{k: parent[k] for k in ("inventory_sha256", "candidate_inventory", "spatial_evidence",
                                               "references", "pipelines")})
    name = digest(identity)[:16]
    folder = safe_child(WORK, name)
    sealed = (folder / "seal.json").is_file()
    print("Checking parent cohort, source fingerprints and smoothing evidence", flush=True)
    # Both plans use identical source roots. Hash the source inventory once on resume.
    inventory = preflight.scan(parent["roots"]) if sealed else None
    preflight.verify_inputs(parent, parent["roots"], inventory)
    if sealed:
        plan = load_plan(folder)
        if plan["parent"] != baseline.lineage:
            raise ValueError("P3 plan has a different parent handoff")
        preflight.verify_plan(plan, paths, tools, inventory)
    else:
        if folder.exists():
            folder.rename(WORK / f"incomplete-{name}-{time.time_ns()}")
        folder.mkdir()
        print("Auditing P3 eligibility across the frozen cohort", flush=True)
        rows = [None] * len(parent["rows"])
        with ThreadPoolExecutor(max_workers=workers) as pool:
            pending = {pool.submit(prepare_row, row, folder, baseline, paths): i
                       for i, row in enumerate(parent["rows"])}
            for n, future in enumerate(as_completed(pending), 1):
                rows[pending[future]] = future.result()
                if n % 100 == 0:
                    print("Audited", n, "runs", flush=True)
        targets = [dict(r, eligible=[P3]) if P3 in r["eligible"] else dict(r, eligible=[], candidate={})
                   for r in rows]
        counts = preflight.inventory_report(targets, folder)
        storage = preflight.estimate(targets, paths)
        write(folder / "estimate.json", storage)
        preflight.preview(targets, folder, fds)
        plan = dict(**identity, id=name, revision=revision, rows=rows, counts=counts, storage=storage,
                    pilot=preflight.pilot_groups(targets))
        verify(baseline.lineage["files"])
        write(folder / "plan.json", plan)
        write(folder / "seal.json", {"sha256": digest(plan)})
    write(WORK / "current.json", {"plan": name})
    records.save(folder, plan["revision"], "p3_preflight", "passed" if plan["counts"]["eligible"] else "partial",
                 plan["counts"])
    print("P3 eligible runs", plan["counts"]["eligible"], "| follow-up plan", name, flush=True)
    reasons = Counter(r["nuisance"]["issues"][P3] for r in plan["rows"]
                      if P3 in r.get("nuisance", {}).get("issues", {}))
    if reasons:
        print("P3 eligibility reasons", json.dumps(reasons, sort_keys=True), flush=True)
    return plan
