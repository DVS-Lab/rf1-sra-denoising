"""Private technical inventory and membership-preserving analysis handoff."""
from __future__ import annotations

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from itertools import chain
import subprocess
from pathlib import Path

from common import PIPES, table, write, verify
import jobs
import membership
import models

QC = ("scanner_era", "fmriprep_version", "mean_fd", "tsnr", "coverage", "qc_present",
      "acquisition", "fd_mean_outlier", "tsnr_outlier", "brain_coverage_outlier")
PATHS = ("cope_path", "varcope_path", "zstat_path", "mask_path", "dof_path")
HANDOFF = ("subject", "session", "reward_measure", "pipeline", "analysis_level", "membership",
           "constituent_tasks", "constituent_runs", "source_contrast_index", "source_contrast_name",
           "source_contrast_vector", "contrast_scaling", *PATHS, "source_L1_manifest",
           "canonical_bold_paths", "smoothed_bold_paths", "smoothness_receipts", "input_fingerprint",
           "completion_status")
RUN = ("id", "subject", "session", "task", "run", "pipeline", "completion_status")
LEVEL2 = ("subject", "session", "reward_measure", "pipeline", "membership", "members", "scopes")


def demographics(row):
    return {k: row.get(k) for k in ("baseline_age", "visit_age", "sex")}


def contrast(task):
    a = models.primary(task)
    return dict(source_contrast_index=a["index"], source_contrast_name=a["name"],
                source_contrast_vector=a["vector"], contrast_scaling=a["scaling"])


def details(marker):
    return dict(**marker["result"], marker=marker["marker"], output=marker["output"],
                rendered_design=marker["rendered"], input_fingerprint=marker["input_fingerprint"],
                completion_status="validated")


def verify_integrity(queue, workers=1):
    """Recheck sealed products with bounded metadata reads and visible progress."""
    def check(marker):
        if jobs.unseal(marker["marker"]) != marker:
            raise ValueError("Receipt changed during processing")
        jobs.verify_products(marker)

    collections = (queue.smooth, queue.l1, queue.l2)
    total = sum(map(len, collections))
    markers = chain.from_iterable(c.values() for c in collections)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for done, _ in enumerate(pool.map(check, markers), 1):
            if done % 250 == 0 or done == total:
                print("Verified product receipts", done, "of", total, flush=True)


def report(queue, final):
    plan, folder = queue.plan, queue.history
    if final and "parent" in plan and queue.baseline.lineage["result"] not in ("passed", "partial"):
        raise ValueError("Final P3 handoff requires the parent full-run report")
    rows = {r["id"]: r for r in plan["rows"]}
    counts = Counter(plan["counts"])
    counts.update(queue.metrics())
    counts["reuse"] = counts["passthrough"] = counts["generated"] = 0
    for meta in queue.status.values():
        if meta["status"] == "complete":
            counts["new_" + meta["stage"] if meta.get("fresh") else "validated_existing"] += 1
            if "parent_plan" in meta:
                counts["parent_" + meta["stage"]] += 1
    counts["l1"], counts["l2"] = len(queue.l1), len(queue.l2)
    counts.update("failed_" + queue.status[key]["stage"] for key in queue.failures)
    root = Path(plan["roots"]["output"])
    spaces = [p for p in [root / plan["id"], root / "smoothed", queue.folder] if p.is_dir()]
    sizes = {str(p): int(subprocess.check_output(["du", "-sk", str(p)]).split()[0]) for p in spaces}
    counts["disk_gib"] = round(sum(sizes.values()) / 2**20)
    smooth, runs, fits, rewards, all_states = [], [], [], [], []
    for key, r in rows.items():
        record = queue.smooth.get(key)
        receipt = record["result"] if record else {}
        if record:
            counts[receipt["status"]] += 1
            counts["outside_band"] += int(receipt["outside_band"])
            smooth.append(dict(id=key, marker=record["marker"], **receipt))
        status = queue.status.get("smooth-" + key, {}).get("status")
        state = dict(id=key, approved=r["approved"], issues=r["issues"], eligible=r["eligible"],
                     smoothing=status or ("pending" if r["eligible"] else "ineligible"))
        for p in PIPES:
            entry = queue.l1.get((key, p))
            absent = "pending" if p in r["eligible"] else "ineligible"
            if final and "parent" in plan and p in PIPES[:3] and p in r["eligible"]:
                absent = "unavailable_in_parent"
            state[p] = queue.status.get(f"l1-{p[:2]}-{key}", {}).get(
                "status", absent)
            if entry is None:
                continue
            counts[f"l1_{r['task']}_{p[:2]}"] += 1
            variant = r["nuisance"]["variants"][p]
            runs.append(dict(**{k: r[k] for k in ("id", "subject", "session", "task", "run")},
                             **demographics(r), **{k: r.get(k) for k in QC},
                             **details(entry), **contrast(r["task"]), pipeline=p,
                             model="model-1_type-act", events=r["ev"]["files"], source_events=r["events"],
                             confound_columns=variant["columns"], column_sidecar=variant["sidecar"],
                             common_sha256=variant["common_sha256"], canonical_bold=r["bold"],
                             canonical_mask=r["mask"], smoothed_bold=receipt["bold"],
                             smoothness_receipt=record["marker"], before=receipt["before"], after=receipt["after"]))
        all_states.append(state)
    table(folder / "run-status.tsv", all_states)
    table(folder / "smoothing.tsv", smooth, ("id", "marker", "status", "bold", "before", "after"))
    table(folder / "L1.tsv", runs, RUN + PATHS)
    table(folder / "L2-plan.tsv", queue.planned, LEVEL2)
    if "parent" in plan:
        table(folder / "unavailable-parent-L2.tsv", queue.unavailable_parent_l2, LEVEL2)
        counts["unavailable_parent_l2"] = len(queue.unavailable_parent_l2)
    table(folder / "partial-doors.tsv", queue.partial, ("subject", "session", "pipeline",
                                                      "scope", "missing_tasks", "available_l1"))
    counts["partial_doors"] = sum(p["scope"] == "variant" for p in queue.partial)
    for est in queue.planned:
        members, p = est["members"], est["pipeline"]
        subset = [rows[m] for m in members]
        source = [queue.l1[m, p]["marker"] for m in members]
        if est["analysis_level"] == "L2":
            marker = queue.l2.get((est["membership"], p))
            if marker is None:
                continue
            fits.append(dict(**est, **details(marker), source_L1_receipts=source))
        else:
            marker = queue.l1[members[0], p]
            counts["single_run"] += 1
        counts[f"reward_{est['reward_measure']}_{p[:2]}"] += 1
        rewards.append(dict(**est, **contrast(est["reward_measure"]), **demographics(subset[0]),
                            **{k: marker["result"][k] for k in PATHS},
                            constituent_tasks=[r["task"] for r in subset],
                            constituent_runs=[r["run"] for r in subset],
                            source_L1_manifest=str(folder / "L1.tsv"), source_L1_receipts=source,
                            canonical_bold_paths=[r["bold"] for r in subset],
                            smoothed_bold_paths=[queue.smooth[m]["result"]["bold"] for m in members],
                            smoothness_receipts=[queue.smooth[m]["marker"] for m in members],
                            **{key: [r.get(key) for r in subset] for key in QC},
                            input_fingerprint=marker["input_fingerprint"], marker=marker["marker"],
                            completion_status="validated"))
    table(folder / "L2.tsv", fits, LEVEL2 + PATHS)
    table(folder / "reward.tsv", rewards, HANDOFF)
    for scope, pipelines in membership.SCOPES.items():
        matched = list(membership.matched(rewards, scope))
        counts[scope] = len(matched) // len(pipelines)
        table(folder / f"{scope}-reward.tsv", matched, HANDOFF)
        run_matches = [r for r in runs if r["pipeline"] in pipelines and
                       all((r["id"], p) in queue.l1 for p in pipelines)]
        counts["matched_l1_" + scope] = len(run_matches) // len(pipelines)
        table(folder / f"{scope}-L1.tsv", run_matches, RUN + PATHS)
    thread_peaks = {}
    for metric in queue.status.values():
        for name, peak in metric.get("threads", {}).items():
            thread_peaks[name] = max(thread_peaks.get(name, 0), peak)
    summary = dict(aggregate=counts, storage_kib=sizes, observed_thread_peaks=thread_peaks,
                   problems=dict(Counter(v["error"] for v in queue.status.values() if v.get("error"))),
                   smoothing_unverified=dict(Counter(r.get("candidate", {}).get("reason", "")
                       for r in rows.values() if r.get("candidate", {}).get("status") == "missing")),
                   l1_by_rank_dof=dict(Counter(f"{r['task']}/{r['pipeline']}/{r['rank']}/{r['dof']}" for r in runs)),
                   reward_by_scope=dict(Counter(f"{r['reward_measure']}/{r['pipeline']}/{len(r['members'])}/{scope}"
                                      for r in rewards for scope in r["scopes"])),
                   missing_inputs=dict(Counter(issue for r in rows.values() for issue in r["issues"])),
                   variant_issues=dict(Counter(f"{p}/{issue}" for r in rows.values() for p, issue in
                                       r.get("nuisance", {}).get("issues", {}).items())))
    if "parent" in plan:
        summary["parent_plan"] = plan["parent"]["plan"]
        summary["parent_result"] = queue.baseline.lineage["result"]
        summary["parent_report"] = queue.baseline.lineage["report"]
        summary["requested_pipelines"] = [PIPES[3]]
    write(folder / "summary.json", summary)
    write(folder / "problems.json", {k: queue.status[k] for k in queue.failures + queue.reviews})
    if final:
        if "parent" in plan:
            verify(queue.baseline.lineage["files"])
        complete = not queue.failures and not queue.reviews and ("parent" not in plan or queue.has_target_l1())
        write(queue.folder / "latest-handoff.json", dict(directory=str(folder), complete=complete, plan=plan["id"]))
    return counts
