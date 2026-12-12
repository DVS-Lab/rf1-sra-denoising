"""Exercise the runbook probe against synthetic Linux counters and launch logs."""
import importlib.util
import io
import os
from pathlib import Path
from types import SimpleNamespace


script = Path(__file__).resolve().parents[1] / "docs/preflight-activity.py"
spec = importlib.util.spec_from_file_location("preflight_activity", script)
activity = importlib.util.module_from_spec(spec)
spec.loader.exec_module(activity)


def test_live_audit_uses_own_log_and_counts_successful_checks(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    work = tmp_path / "work"
    work.mkdir()
    lock = work / "project.lock"
    lock.touch()
    root = tmp_path / "proc"
    proc = root / "123"
    (proc / "fd").mkdir(parents=True)
    (proc / "cmdline").write_bytes(b"python\x00code/workflow.py\x00launch\x00--jobs\x00auto\x00")
    log = work / "active.log"
    log.write_text("Preparing 500 discovered runs under private-location\nAudited 100 runs\n")
    (proc / "fd/1").symlink_to(log)
    (work / "other.log").write_text("Frozen plan previous-launch\n")
    monkeypatch.setattr(activity.subprocess, "check_output", lambda *a, **kw: f"123 {lock}\n")
    cache = work / "verified/spatial-sha256"
    cache.mkdir(parents=True)
    (cache / "earlier.json").touch()
    (cache / "unfinished.tmp").touch()
    elapsed = [0]

    def sample(seconds):
        elapsed[0] = seconds
        fields = ["0"] * 20
        fields[0], fields[11], fields[17], fields[19] = "S", str(seconds * os.sysconf("SC_CLK_TCK")), "9", "77"
        (proc / "stat").write_text("123 (name)with)paren) " + " ".join(fields))
        (proc / "io").write_text(f"rchar: {seconds * 2**20}\nread_bytes: {seconds * 2**21}\n")
        if seconds:
            (cache / "completed.json").touch()

    sample(0)
    monkeypatch.setattr(activity, "time", SimpleNamespace(monotonic=lambda: elapsed[0], sleep=sample))
    activity.main(root)
    out = capsys.readouterr().out
    assert "Discovered 500 runs. Last logged completion count 100" in out
    assert "9 threads, 5.00 CPU-seconds" in out and "Storage reads 2.0 MiB/s" in out
    assert "Reads including cached data 1.0 MiB/s" in out and "2 (+1 during sample)" in out
    assert "private-location" not in out and "previous-launch" not in out


def test_launch_phase_transitions_and_cache_before_first_hash(tmp_path):
    assert activity.file_checks(tmp_path) == 0
    assert activity.audit_progress(io.StringIO("Resources {}\n"))[1] is False
    for line in ("Frozen plan old\n", "Traceback (most recent call last):\n"):
        assert activity.audit_progress(io.StringIO(line))[1] is True


def test_free_project_lock_reports_no_holder(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    work = tmp_path / "work"
    work.mkdir()
    (work / "project.lock").touch()
    monkeypatch.setattr(activity.subprocess, "check_output", lambda *a, **kw: "123 /unrelated/work/project.lock\n")
    activity.main(tmp_path / "proc")
    assert "No holder" in capsys.readouterr().out
