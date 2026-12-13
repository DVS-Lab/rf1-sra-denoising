"""Exercise the read-only handoff probe with synthetic Linux processes and locks."""
import importlib.util
import json
import os
from pathlib import Path
from types import SimpleNamespace


script = Path(__file__).resolve().parents[1] / "docs/handoff-activity.py"
spec = importlib.util.spec_from_file_location("handoff_activity", script)
activity = importlib.util.module_from_spec(spec)
spec.loader.exec_module(activity)


def write_stat(path, name, ppid, ticks=0):
    s = ["0"] * 20
    s[0], s[1], s[11], s[19] = "S", str(ppid), str(ticks), path.name
    (path / "stat").write_text(f"{path.name} ({name}) " + " ".join(s))


def test_waiter_is_distinct_from_holder_and_then_starts(tmp_path, monkeypatch, capsys):
    base, runner, proc = (tmp_path / s for s in ("rf1", "rf1-p3", "proc"))
    proc.mkdir()
    for root, pid, job in [(base, 101, "launch"), (runner, 202, "p3")]:
        work = root / "work"
        work.mkdir(parents=True)
        p = proc / str(pid)
        (p / "fd").mkdir(parents=True)
        (p / "cwd").symlink_to(root)
        (p / "cmdline").write_bytes(b"python\0code/workflow.py\0" + job.encode() + b"\0")
        log = work / ("time-p3-1.log" if job == "p3" else "source.log")
        log.write_text("Waiting for the parent coordinator and its workers to finish\n")
        (p / "fd/1").symlink_to(log)
        write_stat(p, "python3", 1)
    for pid, name, parent in [(110, "du", 101), (211, "film_gls", 202), (301, "film_gls", 1), (302, "fslmaths", 301)]:
        p = proc / str(pid)
        (p / "fd").mkdir(parents=True)
        write_stat(p, name, parent)
    work = base / "work"
    lock = work / "project.lock"
    lock.touch()
    s = lock.stat()
    key = f"{os.major(s.st_dev):02x}:{os.minor(s.st_dev):02x}:{s.st_ino}"
    kernel = proc / "locks"
    kernel.write_text(f"3: FLOCK ADVISORY WRITE 101 {key} 0 EOF\n3: -> FLOCK ADVISORY WRITE 202 {key} 0 EOF\n")
    plan = work / ("a" * 16)
    (plan / "runs/123").mkdir(parents=True)
    (work / "current.json").write_text(json.dumps({"plan": plan.name}))
    (plan / "latest.json").write_text('{"stage":"pilot","result":"passed"}')
    (plan / "progress.json").write_text('{"active":{},"ready":{},"completed":12,"failures":0,"review":0}')
    io = proc / "110/io"
    io.write_text("rchar: 0\nread_bytes: 0\nsyscr: 0\n")
    clock = [0]

    def sleep(seconds):
        clock[0] += seconds
        if clock[0] == 4:
            io.write_text("rchar: 3145728\nread_bytes: 0\nsyscr: 42\n")
            write_stat(proc / "110", "du", 101, os.sysconf("SC_CLK_TCK"))
            (proc / "110/fd/3").symlink_to(plan / "private-data-name")
        if clock[0] == 20:
            kernel.write_text(f"9: FLOCK ADVISORY WRITE 202 {key} 0 EOF\n")
            (proc / "101").rename(proc / "finished")
            (plan / "latest.json").write_text('{"stage":"full","result":"passed"}')
            (plan / "latest-handoff.json").write_text('{"complete":true}')

    monkeypatch.setattr(activity, "time", SimpleNamespace(monotonic=lambda: clock[0], sleep=sleep))
    activity.main(base, proc)
    out = capsys.readouterr().out
    assert "P3 initially queued and waiting for the parent project lock" in out
    assert "P3 now acquired the parent project lock" in out and "full passed" in out
    assert "Reads including cache 3.00 MiB" in out and "Storage reads 0.00 MiB" in out
    assert "Parent tree CPU 1.00" in out and "read calls = 42" in out
    assert "reporting checkpoint during the sample" in out and "private-data-name" not in out
    assert "P0–P2  none" in out and "P3  film_gls=1" in out
    assert "Outside these visible trees  film_gls=1, fslmaths=1" in out


def test_p3_log_reports_preflight_pilot_failure_and_completion(tmp_path):
    assert activity.p3_phase(tmp_path, None, {}) == "no submission log"
    log = tmp_path / "time-p3-1.log"
    log.write_text("Checking parent cohort, source fingerprints and smoothing evidence\n")
    assert activity.p3_phase(tmp_path, 1, {}) == "checking parent inputs"
    with log.open("a") as f:
        f.write('{"active":{},"pilot":true}\n{"active":')
    assert activity.p3_phase(tmp_path, 1, {}) == "running P3 pilot"
    assert activity.p3_phase(tmp_path, None, {}).startswith("has no visible coordinator")
    with log.open("a") as f:
        f.write('\nTraceback (most recent call last):\n')
    assert activity.p3_phase(tmp_path, None, {}) == "error in latest launch"
    with log.open("a") as f:
        f.write('  File "/private/code/p3.py", line 76, in prepare\nValueError: private-path\n')
    assert activity.p3_phase(tmp_path, None, {}) == "error in latest launch (p3.py line 76)"
    log.write_text("Reports private-directory\n")
    assert activity.p3_phase(tmp_path, None, {}) == "finished reporting"
    log.write_text("Independent P3 fits finished. Joining the parent handoff.\nWaiting for the parent\n")
    locks = {("parent project", 202): "waiting"}
    assert "finished independent fits" in activity.p3_phase(tmp_path, 202, locks, tmp_path / "proc")


def test_overlap_before_plan_shows_its_own_io_without_exposing_inputs(tmp_path, monkeypatch, capsys):
    base, runner, proc = (tmp_path / s for s in ("rf1", "rf1-p3", "proc"))
    (base / "work").mkdir(parents=True)
    (runner / "work").mkdir(parents=True)
    log = runner / "work/time-p3-1.log"
    log.write_text("Checking parent cohort, source fingerprints and smoothing evidence\n")
    pid = proc / "201"
    (pid / "fd").mkdir(parents=True)
    (pid / "cwd").symlink_to(runner)
    (pid / "cmdline").write_bytes(b"python\0code/workflow.py\0p3\0--overlap\0")
    (pid / "fd/1").symlink_to(log)
    (pid / "io").write_text("rchar: 0\nread_bytes: 0\nsyscr: 0\n")
    write_stat(pid, "python", 1)
    clock = [0]

    def sleep(seconds):
        clock[0] += seconds
        if clock[0] == 8:
            (pid / "io").write_text("rchar: 5242880\nread_bytes: 2097152\nsyscr: 17\n")
            write_stat(pid, "python", 1, os.sysconf("SC_CLK_TCK") * 2)
            (pid / "fd/5").symlink_to(base / "private-name")
            log.write_text("Audited 300 runs\n")

    monkeypatch.setattr(activity, "time", SimpleNamespace(monotonic=lambda: clock[0], sleep=sleep))
    activity.main(base, proc)
    out = capsys.readouterr().out
    assert "P3 initially checking parent inputs" in out
    assert "P3 now auditing P3 eligibility (300)" in out and "includes --overlap = True" in out
    assert "P3 tree CPU 2.00" in out and "Reads including cache 5.00 MiB" in out
    assert "Storage reads 2.00 MiB" in out and "read calls = 17" in out
    assert "P3 opened different project files" in out and "private-name" not in out
    assert "Parent tree CPU" not in out


def test_empty_queues_and_product_verification_have_distinct_phases(tmp_path):
    log = tmp_path / "time-p3-1.log"
    log.write_text('{"active":{},"ready":{"other":20},"pilot":false}\n')
    assert "pending jobs" in activity.p3_phase(tmp_path, 2, {})
    log.write_text('{"active":{},"ready":{"other":0},"pilot":false}\n')
    assert "drained" in activity.p3_phase(tmp_path, 2, {})
    log.write_text("Verified product receipts 250 of 420\n")
    assert "250 / 420" in activity.p3_phase(tmp_path, 2, {})
    log.write_text("Checked prepared runs 250 of 400\n")
    assert "checking prepared runs (250 / 400)" == activity.p3_phase(tmp_path, 2, {})
    log.write_text("Waiting for parent spatial receipts 7\n")
    assert "remaining spatial receipts (7)" in activity.p3_phase(tmp_path, 2, {})


def test_p3_exit_separates_saved_fits_from_admission_failure(tmp_path, capsys):
    folder = tmp_path / ("a" * 16)
    run = folder / "runs/2"
    run.mkdir(parents=True)
    (tmp_path / "current.json").write_text(json.dumps({"plan": folder.name}))
    (folder / "latest.json").write_text('{"stage":"p3_pilot","counts":{"eligible":4}}')
    q = dict(completed=3, active={}, ready={"other": 2}, io_stall_percent=20.5)
    (folder / "progress.json").write_text(json.dumps(q))
    (run / "status.json").write_text(json.dumps({
        f"{stage}-{variant}-private-{n}": dict(stage=stage, status="complete")
        for n, (stage, variant) in enumerate([("l1", "P3"), ("l2", "P3"), ("l1", "P3"), ("l2", "P0")])}))
    (run / "resources.jsonl").write_text("\n".join(map(json.dumps, [
        q, dict(q, active={"l1": 1}), q, dict(q, memory_stall_percent=9)])))
    log = tmp_path / "time-p3-1.log"
    log.write_text("Traceback (most recent call last):\nRuntimeError: No safe admission for ten minutes, inspect progress.json\n")
    activity.p3_detail(tmp_path, None, activity.records(tmp_path), tmp_path)
    out = capsys.readouterr().out
    assert "L1 2 of 4 (50.0%) | L2 1" in out and "private" not in out
    assert "ten minutes" in out and "I/O pressure=2" in out and "RAM pressure=1" in out
    (folder / "progress.json").write_text(json.dumps(dict(q, completed=4)))
    log.write_text("Traceback (most recent call last):\nValueError: private\n")
    activity.p3_detail(tmp_path, None, activity.records(tmp_path), tmp_path)
    assert not capsys.readouterr().out
