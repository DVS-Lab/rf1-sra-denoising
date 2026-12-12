"""Portable coordinator and privacy tests. All run identities are synthetic."""
import csv
from types import SimpleNamespace

import pytest

import common
from common import PIPES, digest, group, read, rid, write
import handoff
import jobs
import membership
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


def test_cli_live_limit_and_retries():
    for cmd in ("doctor", "run"):
        parsed = workflow.arguments([cmd, "--retry", "job", "--jobs", "auto"])
        assert parsed.retry == ["job"] and parsed.jobs == "auto"
    for bad in (["run", "--jobs", "0"], ["check", "--retry", "unknown"]):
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
