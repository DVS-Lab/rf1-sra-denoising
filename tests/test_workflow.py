"""Portable coordinator and privacy tests. All run identities are synthetic."""
import csv
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from copy import deepcopy
from pathlib import Path
import runpy
import subprocess
import sys
from threading import Event
from types import SimpleNamespace

import pytest

import common
from common import PIPES, digest, group, read, rid, write
import handoff
import jobs
import membership
import p3
import preflight
import records
import scheduler
import workflow


def row(task="trust", run="1", session="ses-01", pipes=PIPES):
    r = dict(subject="sub-synthetic", session=session, task=task, run=run,
             eligible=list(pipes), approved=True, issues=[], prepared={}, source={},
             ev={"files": [], "empty": []}, bold="canonical", mask="mask", events="events",
             candidate={"status": "missing", "source": {}},
             nuisance=dict(variants={p: dict(columns=[], sidecar="columns", common_sha256="same")
                                     for p in pipes}))
    r["id"] = rid(r)
    return r


def plan(tmp_path, rows):
    return dict(id="a" * 16, revision="d" * 40, rows=rows, pilot=preflight.pilot_groups(rows),
                roots={"output": str(tmp_path / "images"), "scratch": str(tmp_path / "scratch")},
                tools={"tools": {k: {} for k in jobs.spatial.TOOLS}}, counts={"discovered": len(rows)})


def test_combined_doors_requires_both_tasks_in_same_session_and_variant():
    a, b = row("doors"), row("socialdoors")
    available = {(a["id"], p): True for p in PIPES} | {(b["id"], PIPES[0]): True}
    estimates, partial = membership.sets([a, b], available)
    only, = estimates
    assert only["members"] == [b["id"], a["id"]]
    assert only["scopes"] == ["variant"] and only["reward_measure"] == "combineddoors"
    assert any(r["scope"] == "p01" and r["missing_tasks"] == ["socialdoors"] for r in partial)
    assert not list(membership.matched(estimates, "p01"))
    for other in (row("trust"), row("doors", session="ses-02"), dict(a, subject="sub-other")):
        with pytest.raises(ValueError):
            membership.sets([a, other], available)


@pytest.mark.parametrize("task", ["trust", "sharedreward"])
def test_overlapping_matched_units_and_single_run_handoff(task):
    a, b = row(task), row(task, "2")
    available = {(a["id"], p): 1 for p in PIPES} | {(b["id"], PIPES[0]): 1}
    estimates, partial = membership.sets([b, a], available)
    assert not partial
    one = list(membership.matched(estimates, "p01"))
    four = list(membership.matched(estimates, "all_four"))
    assert len(one) == 2 and len(four) == 4
    assert all(r["members"] == [a["id"]] and r["analysis_level"] == "L1_passthrough" for r in four)
    paired, = [e for e in estimates if e["analysis_level"] == "L2"]
    assert paired["members"] == [a["id"], b["id"]] and paired["membership"] != one[0]["membership"]
    assert not list(membership.matched(four[:-1], "all_four"))
    disjoint, _ = membership.sets([a, b], {(a["id"], PIPES[0]), (b["id"], PIPES[1])})
    assert not list(membership.matched(disjoint, "p01"))


def test_matched_subset_has_distinct_output_path(tmp_path):
    rows = [row(run=str(i)) for i in (1, 2, 3)]
    parents = {(r["id"], p): {"seal": p} for r in rows for p in PIPES}
    del parents[rows[-1]["id"], PIPES[1]]
    estimates, _ = membership.sets(rows, parents)
    paths = [jobs.l2_job(plan(tmp_path, rows), r, parents).output for r in estimates if r["pipeline"] == PIPES[0]]
    assert len(set(paths)) == 2
    assert all(path.name.endswith("_smTo-6.gfeat") for path in paths)


def test_pilot_covers_complete_and_partial_groups():
    rows = [row("doors"), row("socialdoors"), row("doors", session="ses-02"),
            row(), row(run="2"), row(session="ses-02"), row("sharedreward")]
    rows[-1]["candidate"]["status"] = "reuse"
    assert set(preflight.pilot_groups(rows)) == set(map(group, rows))


def test_plan_and_path_guards(tmp_path, monkeypatch):
    path = tmp_path / "a"
    path.mkdir()
    write(path / "plan.json", {"id": "a"})
    write(path / "seal.json", {"sha256": digest({"id": "a"})})
    assert common.load_plan(path)["id"] == "a"
    write(path / "plan.json", {"id": "a", "rows": []})
    with pytest.raises(ValueError):
        common.load_plan(path)
    with common.lock(path / "lock"), pytest.raises(RuntimeError):
        with common.lock(path / "lock"):
            pass
    source = tmp_path / "input"
    source.mkdir()
    (path / "redirect").symlink_to(source)
    with pytest.raises(ValueError):
        common.safe_child(path, "redirect", "bad")
    monkeypatch.setenv("FMRIPREP_ROOT", str(source))
    monkeypatch.setenv("DEN_OUTPUT_ROOT", str(path / "redirect" / "derivatives"))
    with pytest.raises(ValueError, match="overlaps"):
        common.roots()
    with pytest.raises(ValueError):
        rid(dict(row(), run="../../outside"))


def test_sealed_completion_recheck_and_scoped_retry(tmp_path, monkeypatch):
    r = row()
    source = tmp_path / "x.nii.gz"
    source.write_bytes(b"mock")
    job = jobs.smooth_job(plan(tmp_path, [r]), r)
    calls = []

    def ensure(*args):
        calls.append(args)
        return {"bold": str(source)}
    monkeypatch.setattr(jobs.spatial, "ensure", ensure)
    monkeypatch.setattr(jobs.spatial, "validate", lambda *a: None)
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    monkeypatch.setenv("DEN_LOCK_FDS", "")
    job.output.mkdir(parents=True)
    (job.output / "broken").write_text("partial")
    def execute(retry=False):
        return jobs.execute(plan(tmp_path, [r]), job, tmp_path / "logs", retry, ())
    with pytest.raises(FileExistsError):
        execute()
    marker = execute(True)
    assert next(job.output.parent.glob("archives/*/broken")).read_text() == "partial"
    assert execute() == marker and len(calls) == 1
    job.checking = True
    assert execute() == marker and len(calls) == 1
    source.write_bytes(b"changed")
    with pytest.raises(ValueError, match="Changed"):
        execute()
    with pytest.raises(ValueError):
        jobs.archive(job)
    write(job.marker, dict(marker, result={}))
    with pytest.raises(ValueError, match="seal"):
        execute()


def test_queue_and_handoff(tmp_path, monkeypatch):
    """Exercise scheduling and the real handoff, with fake worker completions."""
    monkeypatch.setattr(scheduler, "WORK", tmp_path)
    rows = [row("doors"), row("socialdoors"), row(), row(run="2", pipes=PIPES[:1])]
    args = workflow.arguments(["run", "--jobs", "2"])
    fake = SimpleNamespace(snapshot=lambda: dict(cpu_percent=52), capacity=lambda *args:
                           {"smoothing": 1, "l1": 1, "l2": 1})
    q = scheduler.Queue(plan(tmp_path, rows), args, (), fake)
    order = []

    def start(job):
        order.append(job)
        m = dict(job.identity, marker="mock", seal="ok", rendered="design",
                 result=dict(mask_sha256="same", mean_func_sha256="same", task_design_sha256="same",
                             rank=1, dof=20, **dict.fromkeys(handoff.PATHS, "image")))
        if job.stage == "smoothing":
            m["result"].update(status="generated", outside_band=False, before={}, after={}, bold="input")
        q.finish(job, m, {"status": "complete"})

    monkeypatch.setattr(q, "start", start)
    q.phase(membership.partition(rows), True)
    assert len(q.smooth) == 4 and len(q.l1) == 13 and len(q.l2) == 5
    assert next(i for i, j in enumerate(order) if j.stage == "l2") < next(
        i for i, j in enumerate(order) if j.pipeline == PIPES[2])
    counts = handoff.report(q, True)
    assert counts["p01"] == counts["all_four"] == 2
    records.validate(dict(stage="full", result="passed", revision="b" * 40, counts=dict(counts)))
    with (q.history / "p01-reward.tsv").open() as f:
        matched = list(csv.DictReader(f, delimiter="\t"))
    assert len(matched) == 4
    assert all(r["analysis_level"] == "L1_passthrough" for r in matched if r["reward_measure"] == "trust")
    assert {r["source_contrast_index"] for r in matched} == {"4", "10"}
    assert read(q.folder / "latest-handoff.json")["complete"]
    with pytest.raises(ValueError, match="Inconsistent"):
        scheduler.identical([{"result": {"mask": x}} for x in (1, 2)], ("mask",))


def fit_fixture(queue, final=True):
    """Write sealed sentinel products through the normal scheduler and handoff."""
    dispatched = []

    def start(job):
        dispatched.append((job.stage, job.pipeline))
        job.output.mkdir(parents=True)
        product = job.output / "sentinel"
        product.write_text(job.key)
        result = dict(mask_sha256="mask", mean_func_sha256="mean", task_design_sha256="task",
                      rank=1, dof=10, **dict.fromkeys(handoff.PATHS, str(product)))
        if job.stage == "smoothing":
            result.update(status="reuse", outside_band=False, before={}, after={}, bold=str(product))
        marker = dict(job.identity, marker=str(job.marker), plan=queue.plan["id"],
                      revision=queue.plan["revision"], rendered=None, result=result,
                      parents=[m["marker"] for m in job.parents], products=common.freeze([product]))
        marker["seal"] = digest(marker)
        write(job.marker, marker)
        queue.finish(job, marker, dict(status="complete", fresh=True))

    queue.start = start
    queue.phase(membership.partition(queue.plan["rows"]), False)
    handoff.verify_integrity(queue)
    return dispatched, handoff.report(queue, final)


@pytest.fixture
def completed_parent(tmp_path, monkeypatch):
    base = tmp_path / "base"
    monkeypatch.setattr(scheduler, "WORK", base / "work")
    original = plan(base, [row(run=str(n), pipes=PIPES[:3]) for n in (1, 2, 3)])
    budget = SimpleNamespace(snapshot=lambda: dict(cpu_percent=10), capacity=lambda *a:
                             dict(smoothing=1, l1=1, l2=1))
    queue = scheduler.Queue(original, workflow.arguments(["run"]), (), budget)
    write(queue.folder / "plan.json", original)
    write(queue.folder / "seal.json", dict(sha256=digest(original)))
    _, counts = fit_fixture(queue)
    records.save(queue.folder, original["revision"], "pilot", "passed", counts)
    with pytest.raises(ValueError, match="no final full-run report"):
        p3.ParentFits(queue.folder, original)
    records.save(queue.folder, original["revision"], "full", "passed", counts)
    return queue


def test_coverage_keeps_pending_counts_separate_and_private(completed_parent, capsys):
    helper = runpy.run_path(str(Path(__file__).parents[1] / "docs/coverage.py"))
    q = completed_parent
    folder = q.folder
    work = folder.parent
    write(work / "current.json", dict(plan=folder.name))
    common.table(folder / "inventory.tsv", q.plan["rows"])
    final = read(folder / "latest.json")
    capsys.readouterr()
    helper["sample"](work, "p01", None, membership)
    out = capsys.readouterr().out
    assert "Completed handoff" in out and "Matched runs 3 | matched visit-measure sets 1" in out
    assert "Distinct participants 1 | distinct visits 1 | visits with all three measures 0" in out
    assert "sub-synthetic" not in out and str(folder) not in out

    write(folder / "latest.json", dict(stage="pilot", result="passed"))
    progress = dict(completed=len(q.status), active={}, ready={}, failures=0, review=0, pilot=False)
    write(folder / "progress.json", progress)
    helper["sample"](work, "p01", None, membership)
    out = capsys.readouterr().out
    assert "Provisional" in out and "Completed handoff" not in out and "matched visit-measure sets 1" in out
    for changes in (dict(pilot=True), dict(active={"l1": 2}), dict(ready={"l2": 1}),
                    dict(failures=1), dict(completed=1)):
        assert helper["provisional"](folder, progress | changes, membership) is None
    path = q.history / "p01-reward.tsv"
    path.write_text("\n".join(path.read_text().splitlines()[:2]) + "\n")
    with pytest.raises(ValueError, match="disagrees"):
        helper["checked"](folder, final, "p01", None, membership)


def test_pair_viewer_separates_final_and_provisional_tables(completed_parent):
    viewer = runpy.run_path(str(Path(__file__).parents[1] / "docs/pairs.py"))
    q = completed_parent
    for key, s in q.status.items():
        collection = {"l1": q.l1, "l2": q.l2, "smoothing": q.smooth}[s["stage"]]
        s["marker"] = next(m["marker"] for m in collection.values() if m["key"] == key)
    write(q.history / "status.json", q.status)
    _, _, visits, final = viewer["index"](q.folder)
    assert final and len(visits) == 1 and set(visits[0]["trust"]) == set(PIPES[:2])
    path = q.history / "p01-reward.tsv"
    path.write_text("\n".join(path.read_text().splitlines()[:2]) + "\n")
    with pytest.raises(ValueError):
        viewer["index"](q.folder)
    # During reporting this table can still be the pilot. Require the complete queue.
    write(q.folder / "latest.json", dict(stage="pilot", result="passed", revision=q.plan["revision"]))
    _, _, proposal, final = viewer["index"](q.folder)
    assert proposal == visits and not final
    progress = read(q.folder / "progress.json")
    for change in (dict(pilot=True), dict(ready={"l2": 1}), dict(review=1), dict(failures=1),
                   dict(active={"l1": 2}), dict(completed=0)):
        write(q.folder / "progress.json", progress | change)
        with pytest.raises(ValueError):
            viewer["index"](q.folder)


@pytest.mark.parametrize("task", ["trust", "sharedreward"])
def test_pair_viewer_single_run_receipts_and_linked_slices(tmp_path, task):
    import nibabel as nib
    import numpy as np
    import models

    viewer = runpy.run_path(str(Path(__file__).parents[1] / "docs/pairs.py"))
    r = row(task, pipes=PIPES[:2])
    original = plan(tmp_path, [r])
    status = {}
    shape = (4, 5, 2)
    brain = np.ones(shape, dtype="uint8")
    brain[0, 0, 0] = 0

    def save(job, result, products):
        marker = dict(job.identity, result=result, marker=str(job.marker), products=common.freeze(products),
                      plan=original["id"], revision=original["revision"], parents=[m["marker"] for m in job.parents])
        marker["seal"] = digest(marker)
        write(job.marker, marker)
        status[job.key] = dict(status="complete", stage=job.stage, marker=str(job.marker))
        return marker

    smooth = save(jobs.smooth_job(original, r), {}, [])
    for i, p in enumerate(PIPES[:2]):
        job = jobs.l1_job(original, r, p, smooth)
        (job.output / "stats").mkdir(parents=True)
        result = dict(mask_sha256=models._hash(brain > 0), task_design_sha256="same", mean_func_sha256="mean")
        products = []
        for field in ("mask", "cope", "varcope", "zstat"):
            path = job.output / ("mask.nii.gz" if field == "mask" else f"stats/{field}10.nii.gz")
            values = brain if field == "mask" else np.ones(shape, dtype="float32") * (i + 1)
            nib.save(nib.Nifti1Image(values, np.eye(4)), path)
            products.append(path)
            result[field + "_path"] = str(path)
        save(job, result, products)
    estimates, _ = membership.sets([r], {(r["id"], p) for p in PIPES[:2]})
    pair = {e["pipeline"]: e for e in membership.matched(estimates, "p01")}
    markers = viewer["selected"](original, status, pair)
    for field in ("cope", "varcope", "zstat"):
        data, mask, vmax, slices, spacing = viewer["maps"](markers, field)
        assert vmax == 2 and list(slices) == [0, 1]
        rgb = viewer["pixels"](data, mask, vmax, 0, spacing, 5)
        assert rgb.shape == (2, 5, 4, 3)
        assert rgb[0, 0, 0, 0] < rgb[1, 0, 0, 0]
        assert (rgb[:, -1, 0] == [10, 21, 33]).all()
    swapped = dict(status)
    swapped[markers[0]["key"]] = status[markers[1]["key"]]
    with pytest.raises(ValueError):
        viewer["selected"](original, swapped, pair)
    path = markers[1]["result"]["cope_path"]
    nib.save(nib.Nifti1Image(brain, np.diag([2., 1, 1, 1])), path)
    with pytest.raises(ValueError):
        viewer["selected"](original, status, pair)
    markers[1]["products"].update(common.freeze([path]))
    with pytest.raises(ValueError):
        viewer["maps"](markers, "cope")


def test_only_reviewed_html_is_permitted():
    report = (Path(__file__).parents[1] / records.GROUP_REPORT).read_bytes().decode("utf-8")
    records.inspect_file(records.GROUP_REPORT, report)
    for extra in (" ", "<!-- unrelated notes -->", "<script></script>"):
        with pytest.raises(ValueError, match="Unexpected group report"):
            records.inspect_file(records.GROUP_REPORT, report + extra)
    with pytest.raises(ValueError):
        records.inspect_file("reports/other.html", report)


def test_coverage_before_seal_reports_only_safe_step(tmp_path, capsys):
    helper = runpy.run_path(str(Path(__file__).parents[1] / "docs/coverage.py"))
    log = tmp_path / "time-p3-1.log"
    log.write_text("Checking parent cohort\nprivate-name\nAudited 400 runs\n")
    helper["sample"](tmp_path, "all_four", None, membership)
    out = capsys.readouterr().out
    assert "audited 400 runs" in out and "private-name" not in out


def test_coverage_uses_physical_sibling_paths(completed_parent, tmp_path):
    base = completed_parent.folder.parent.parent
    project = Path(__file__).resolve().parents[1]
    (base / "code").symlink_to(project / "code")
    write(base / "work/current.json", dict(plan=completed_parent.folder.name))
    sibling = tmp_path / "runner"
    (tmp_path / "base-p3").symlink_to(sibling)
    plan = sibling / "work" / ("b" * 16)
    run = plan / "runs/2"
    counts = dict(eligible=0, l1=9, parent_l1=9, l2=3, parent_l2=3, all_four=0, matched_l1_all_four=0)
    write(plan.parent / "current.json", dict(plan=plan.name))
    write(plan / "latest-handoff.json", dict(plan=plan.name, directory=str(run), complete=False))
    write(plan / "latest.json", dict(stage="p3", result="partial", counts=counts))
    write(run / "summary.json", dict(aggregate=counts, parent_plan=completed_parent.folder.name))
    common.table(run / "all_four-reward.tsv", [], ("pipeline", "reward_measure"))
    text = subprocess.check_output([sys.executable, "-B", str(project / "docs/coverage.py"), str(base)],
                                   text=True, cwd=tmp_path)
    assert "Completed handoff" in text and "Partial handoff" in text
    assert "P3 eligible runs 0" in text and "Withholding" not in text


@pytest.mark.parametrize("eligible,matched,missing_l2", [(3, 1, 0), (2, 0, 3), (1, 1, 0), (0, 0, 0)])
def test_p3_reuses_parent_and_requires_exact_membership(tmp_path, monkeypatch, completed_parent,
                                                        eligible, matched, missing_l2):
    base = completed_parent
    baseline = p3.ParentFits(base.folder, base.plan)
    parent_files = common.freeze(p for p in base.folder.parent.parent.rglob("*") if p.is_file())
    runner = tmp_path / "p3"
    rows = deepcopy(base.plan["rows"])
    for r in rows[:eligible]:
        r["eligible"].append(PIPES[3])
        r["nuisance"]["variants"][PIPES[3]] = r["nuisance"]["variants"][PIPES[0]]
    child = dict(plan(runner, rows), id="b" * 16, parent=baseline.lineage)
    monkeypatch.setattr(scheduler, "WORK", runner / "work")
    args = workflow.arguments(["p3", "--base-plan", str(base.folder)])
    queue = scheduler.Queue(child, args, (), base.budget, baseline=baseline)
    with pytest.raises(ValueError, match="Only P3"):
        queue.enqueue(jobs.smooth_job(child, rows[0]))
    with pytest.raises(ValueError, match="Only P3"):
        queue.enqueue(jobs.l1_job(child, rows[0], PIPES[2], base.smooth[rows[0]["id"]]))
    dispatched, counts = fit_fixture(queue)
    assert dispatched == [("l1", PIPES[3])] * eligible + [("l2", PIPES[3])] * (eligible >= 2)
    assert (counts["parent_smoothing"], counts["parent_l1"], counts["parent_l2"]) == (3, 9, 3)
    assert counts["matched_l1_all_four"] == eligible
    assert counts["all_four"] == matched and counts["p01"] == 1
    assert counts["unavailable_parent_l2"] == missing_l2
    assert len(list(p3.entries(queue.history / "unavailable-parent-L2.tsv"))) == missing_l2
    assert len(list(p3.entries(queue.history / "all_four-reward.tsv"))) == 4 * matched
    assert read(queue.folder / "latest-handoff.json")["complete"] is bool(eligible)
    assert read(queue.history / "summary.json")["parent_report"] == str(base.history)
    common.verify(parent_files)
    records.validate(dict(stage="p3", result="passed", revision=child["revision"], counts=counts))


def test_p3_patient_resume_rechecks_seals_without_launching_feat(completed_parent, tmp_path, monkeypatch):
    base = completed_parent
    runner = tmp_path / "existing"
    monkeypatch.setattr(scheduler, "WORK", runner/"work")
    inputs = p3.ParentFits(base.folder, base.plan)
    rows = [row(run=str(n)) for n in (1, 2, 3)]
    child = dict(plan(runner, rows), id="c"*16, parent=inputs.lineage)
    args = workflow.arguments(["p3", "--base-plan", str(base.folder), "--resume-patient"])
    def queue():
        return scheduler.Queue(child, args, (), base.budget, baseline=inputs)
    fit_fixture(queue())
    monkeypatch.setattr(scheduler.os, "fork", lambda: pytest.fail("restarted an existing fit"))
    resumed = queue()
    resumed.phase(membership.partition(rows), False)
    handoff.verify_integrity(resumed)
    assert all(not v["fresh"] for v in resumed.status.values())
    assert handoff.report(resumed, True)["all_four"] == 1
    marker = resumed.l1[rows[0]["id"], PIPES[3]]
    Path(marker["marker"]).rename(tmp_path/"missing")
    write(resumed.folder/"attempts"/(marker["key"]+".json"), {"status": "complete"})
    with pytest.raises(ValueError, match="lost its seal"):
        queue().phase(membership.partition(rows), False)
    with pytest.raises(SystemExit):
        workflow.arguments(["launch","--resume-patient"])


def test_p3_rejects_broken_parent_lineage(completed_parent):
    base = completed_parent
    baseline = p3.ParentFits(base.folder, base.plan)
    row = base.plan["rows"][0]
    job = jobs.l1_job(base.plan, row, PIPES[0], base.smooth[row["id"]])
    marker = read(job.marker)
    marker["parents"] = []
    marker["seal"] = digest({k: v for k, v in marker.items() if k != "seal"})
    write(job.marker, marker)
    with pytest.raises(ValueError, match="disagrees with its frozen job"):
        baseline.seed(base, base.plan["rows"])


def test_p3_without_qualifying_runs_reports_partial(tmp_path, monkeypatch, completed_parent):
    base = completed_parent
    baseline = p3.ParentFits(base.folder, base.plan)
    monkeypatch.setattr(scheduler, "WORK", tmp_path / "runner" / "work")
    child = dict(plan(tmp_path / "runner", base.plan["rows"]), id="c" * 16, parent=baseline.lineage, pilot=[])
    monkeypatch.setattr(preflight, "verify_plan", lambda *args, **kwargs: None)
    args = workflow.arguments(["p3", "--base-plan", str(base.folder)])
    assert workflow.run(child, args, (), base.budget, baseline) == 1
    latest = read(scheduler.WORK / child["id"] / "latest.json")
    assert latest["stage"] == "p3" and latest["result"] == "partial"
    assert latest["counts"]["parent_l1"] == 9 and latest["counts"].get("new_l1", 0) == 0


def test_p3_waits_for_both_parent_locks(completed_parent, monkeypatch):
    base = completed_parent
    project_lock = base.folder.parent / "project.lock"
    output_lock = Path(base.plan["roots"]["output"]) / ".denoising.lock"
    attempts = {path: Event() for path in (project_lock, output_lock)}

    def observed_lock(path, *, wait):
        assert wait
        attempts[path].set()
        return common.lock(path, wait=wait)

    def follow():
        with ExitStack() as held:
            _, parent, fds = p3.wait_for_parent(base.folder, held)
            assert len(fds) == 2
            for path in attempts:
                with pytest.raises(RuntimeError, match="Already in use"), common.lock(path):
                    pass
            return parent["id"]

    monkeypatch.setattr(p3, "lock", observed_lock)
    with ThreadPoolExecutor(max_workers=1) as pool:
        with common.lock(output_lock):
            with common.lock(project_lock):
                waiting = pool.submit(follow)
                assert attempts[project_lock].wait(5) and not waiting.done()
            assert attempts[output_lock].wait(5) and not waiting.done()
        assert waiting.result(timeout=5) == base.plan["id"]


def test_p3_overlap_fits_before_parent_report_and_reconciles_once(tmp_path, monkeypatch, completed_parent):
    base = completed_parent
    plan_lock = base.folder.parent / "project.lock"
    output_lock = Path(base.plan["roots"]["output"]) / ".denoising.lock"
    # Hide the final record until P3 has completed all its independent fits.
    record = next(p for p in (base.folder / "records").glob("*.json") if read(p)["stage"] == "full")
    pending = record.rename(record.with_suffix(".pending"))
    runner = tmp_path / "p3"
    monkeypatch.setattr(scheduler, "WORK", runner / "work")
    args = workflow.arguments(["p3", "--base-plan", str(base.folder), "--overlap"])
    rows = [row(run=str(n)) for n in (1, 2, 3)]
    with common.lock(plan_lock), common.lock(output_lock):
        inputs = p3.SpatialInputs(base.folder, base.plan, workers=2)
        child = dict(plan(runner, rows), id="b" * 16, parent=inputs.lineage)
        queue = scheduler.Queue(child, args, (), base.budget, baseline=inputs)
        dispatched, counts = fit_fixture(queue, final=False)
        assert dispatched == [("l1", PIPES[3])] * 3 + [("l2", PIPES[3])]
        assert counts["all_four"] == 0 and not (queue.folder / "latest-handoff.json").exists()
        inputs.check_pilot(queue)
        with pytest.raises(ValueError, match="requires the parent"):
            handoff.report(queue, True)
        with pytest.raises(ValueError, match="no final full-run report"):
            p3.ParentFits(base.folder, base.plan)
        pending.rename(record)
    refreshed = p3.SpatialInputs(base.folder, base.plan, workers=2)
    assert refreshed.lineage == inputs.lineage
    with ExitStack() as stack:
        inputs.reconcile(queue, stack, workers=2)
        assert len(queue.fds) == 2
        handoff.verify_integrity(queue, workers=2)
        combined = handoff.report(queue, True)
    assert len(dispatched) == 4
    assert (combined["parent_l1"], combined["parent_l2"]) == (9, 3)
    assert (combined["matched_l1_all_four"], combined["all_four"]) == (3, 1)
    assert read(queue.history / "parent-handoff.json")["result"] == "passed"
    assert read(queue.folder / "latest-handoff.json")["complete"]


def test_overlap_rejects_changed_spatial_receipt(completed_parent, monkeypatch, tmp_path):
    base = completed_parent
    (base.folder.parent / "project.lock").touch()
    (Path(base.plan["roots"]["output"]) / ".denoising.lock").touch()
    inputs = p3.SpatialInputs(base.folder, base.plan, workers=2)
    runner = tmp_path / "p3"
    monkeypatch.setattr(scheduler, "WORK", runner / "work")
    args = workflow.arguments(["p3", "--base-plan", str(base.folder), "--overlap"])
    child = dict(plan(runner, [row(run=str(n)) for n in (1, 2, 3)]), id="b" * 16, parent=inputs.lineage)
    queue = scheduler.Queue(child, args, (), base.budget, baseline=inputs)
    fit_fixture(queue, final=False)
    marker = deepcopy(next(iter(inputs.markers.values())))
    marker["result"]["outside_band"] = True
    marker["seal"] = digest({k: v for k, v in marker.items() if k != "seal"})
    write(marker["marker"], marker)
    with ExitStack() as stack, pytest.raises(ValueError, match="smoothing seal changed"):
        inputs.reconcile(queue, stack, workers=2)
    assert not (queue.folder / "latest-handoff.json").exists()


def test_overlap_adds_only_new_matched_p3_subset_at_join(monkeypatch, tmp_path):
    base = tmp_path / "base"
    monkeypatch.setattr(scheduler, "WORK", base / "work")
    rows = [row(run="1", pipes=PIPES[:3]), row(run="2", pipes=PIPES[:3]),
            row(run="3", pipes=PIPES[:2])]
    parent = plan(base, rows)
    budget = SimpleNamespace(snapshot=lambda: dict(cpu_percent=15), capacity=lambda *a:
                             dict(smoothing=1, l1=1, l2=1))
    original = scheduler.Queue(parent, workflow.arguments(["run"]), (), budget)
    write(original.folder / "plan.json", parent)
    write(original.folder / "seal.json", dict(sha256=digest(parent)))
    (original.folder.parent / "project.lock").touch()
    _, summary = fit_fixture(original)
    (Path(parent["roots"]["output"]) / ".denoising.lock").touch()
    inputs = p3.SpatialInputs(original.folder, parent, workers=2)
    runner = tmp_path / "p3"
    monkeypatch.setattr(scheduler, "WORK", runner / "work")
    child_rows = deepcopy(rows)
    for r in child_rows:
        r["eligible"].append(PIPES[3])
        r["nuisance"]["variants"][PIPES[3]] = r["nuisance"]["variants"][PIPES[0]]
    child = dict(plan(runner, child_rows), id="b" * 16, parent=inputs.lineage)
    args = workflow.arguments(["p3", "--base-plan", str(original.folder), "--overlap"])
    queue = scheduler.Queue(child, args, (), budget, baseline=inputs)
    dispatched, _ = fit_fixture(queue, final=False)
    assert len(dispatched) == 4
    records.save(original.folder, parent["revision"], "full", "passed", summary)
    with ExitStack() as stack:
        inputs.reconcile(queue, stack, workers=2)
        handoff.verify_integrity(queue, workers=2)
        counts = handoff.report(queue, True)
    assert dispatched[4:] == [("l2", PIPES[3])]
    assert counts["new_l1"] == 3 and counts["new_l2"] == 2
    assert counts["unavailable_parent_l2"] == 2 and counts["all_four"] == 0
    assert counts["matched_l1_all_four"] == 2 and counts["p01"] == 1


def test_cli_live_limit_and_retries():
    for cmd in ("doctor", "run"):
        parsed = workflow.arguments([cmd, "--retry", "job", "--jobs", "auto"])
        assert parsed.retry == ["job"] and parsed.jobs == "auto"
    for bad in (["run", "--jobs", "0"], ["check", "--retry", "unknown"], ["run", "--overlap"]):
        with pytest.raises(SystemExit):
            workflow.arguments(bad)


def test_aggregate_gate_rejects_private_text_and_unknown_counts():
    r = dict(stage="tests", result="passed", revision="b" * 40, counts={"tests_passed": 3})
    records.inspect_file(records.filename(r), common.encode(r))
    for columns in ({"participant": 1}, {"participants": "1"}, {"discovered": True}, {"l1": -5}):
        with pytest.raises(ValueError):
            records.validate(dict(r, counts=columns))
    with pytest.raises(ValueError):
        records.validate(dict(r, raw_log="never published"))
    for path in ("logs/records/bad.json", "work/details.tsv", "code/private.py", "docs/info.md"):
        with pytest.raises(ValueError):
            records.inspect_file(path, "sub-" + "9" * 5)


def test_publication_is_idempotent_and_preserves_checkout(tmp_path, monkeypatch):
    def git(*args, **kwargs):
        return common.git(*args, root=tmp_path, **kwargs)
    git("init", "-b", "main")
    git("config", "user.email", "synthetic@example.invalid")
    git("config", "user.name", "Synthetic")
    git("commit", "--allow-empty", "-m", "synthetic")
    remote = tmp_path / "origin.git"
    git("init", "--bare", str(remote))
    git("remote", "add", "origin", str(remote))
    git("push", "origin", "main")
    original = git("rev-parse", "HEAD")
    work = tmp_path / "work"
    folder = work / ("a" * 16)
    write(work / "current.json", {"plan": folder.name})
    write(folder / "private.json", {"private": True})
    records.save(folder, original, "preflight", "passed", {"approved": 7})
    monkeypatch.setattr(records, "git", git)
    monkeypatch.setattr(records, "WORK", work)
    monkeypatch.setattr(records, "current", lambda: folder)
    for _ in range(2):
        records.publish()
    assert git("rev-parse", "HEAD") == original
    assert git("rev-list", "--count", "origin/main") == "2"
    assert records.RECORD.fullmatch(git("ls-tree", "-r", "--name-only", "origin/main"))
    assert not git("ls-files")


def test_cross_pipeline_discrepancy_quarantines_only_affected_run(tmp_path, monkeypatch):
    monkeypatch.setattr(scheduler, "WORK", tmp_path)
    rows = [row(run="1", pipes=PIPES[:2]), row(run="2", pipes=PIPES[:2])]
    q = scheduler.Queue(plan(tmp_path, rows), workflow.arguments(["run"]), (), None)
    for i, r in enumerate(rows):
        for p in r["eligible"]:
            key = r["id"] + p
            q.status[key] = {"status": "complete", "stage": "l1"}
            q.l1[r["id"], p] = dict(key=key, marker=key, result=dict(
                mask_sha256=p if i == 0 else "same", mean_func_sha256="same", task_design_sha256="same"))
    q.plan_l2(rows)
    assert len(q.failures) == 2
    assert all(e["members"] == [rows[1]["id"]] for e in q.planned)
    assert len(q.l1) == 2


def test_live_concurrency_respects_serial_numerical_libraries(monkeypatch):
    import sys
    mod = SimpleNamespace(threadpool_info=lambda: [dict(internal_api="blas", num_threads=1)])
    monkeypatch.setitem(sys.modules, "threadpoolctl", mod)
    assert preflight.numerical_threads()[0]["num_threads"] == 1
    mod.threadpool_info = lambda: [dict(num_threads=3)]
    with pytest.raises(RuntimeError, match="nested"):
        preflight.numerical_threads()
