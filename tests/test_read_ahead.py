"""A private miniature checkout and Linux process tree for speculative metadata reads."""
import fcntl
import importlib.util
import os
from pathlib import Path

import pytest

from common import digest, write


script = Path(__file__).resolve().parents[1] / "docs/read-ahead.py"
spec = importlib.util.spec_from_file_location("ahead", script)
ahead = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ahead)


@pytest.fixture
def live(tmp_path, monkeypatch):
    base, runner, proc = (tmp_path / s for s in ("rf1", "rf1-p3", "proc"))
    folder = base / "work" / ("a" * 16)
    (proc / "pressure").mkdir(parents=True)
    (proc / "meminfo").write_text(f"MemAvailable: {60 * 2**20} kB\n")
    for name in ("io", "memory"):
        (proc / "pressure" / name).write_text("full avg10=0.30\n")
    monkeypatch.setattr(os, "sched_getaffinity", lambda pid: set(range(32)), raising=False)
    monkeypatch.setattr(ahead.time, "sleep", lambda _: None)
    locks = []
    for root, pid, command in [(base, "101", b"launch"), (runner, "202", b"p3")]:
        work = root / "work"
        work.mkdir(parents=True)
        lock = work / "project.lock"
        lock.touch()
        st = lock.stat()
        key = f"{os.major(st.st_dev):02x}:{os.minor(st.st_dev):02x}:{st.st_ino}"
        locks.append(f"3: FLOCK ADVISORY WRITE {pid} {key} 0 EOF\n")
        p = proc / pid
        (p / "fd").mkdir(parents=True)
        (p / "cwd").symlink_to(root)
        (p / "cmdline").write_bytes(b"python\0code/workflow.py\0" + command + b"\0--base-plan\0"
                                    + os.fsencode(folder) + b"\0--jobs\0auto\0--overlap\0")
    (proc / "locks").write_text("".join(locks))
    log = runner / "work/time-p3-1.log"
    log.write_text("Checking parent cohort, source fingerprints and smoothing evidence\n")
    (proc / "202/fd/1").symlink_to(log)
    roots = {k: str(tmp_path / k) for k in ("bids", "fmriprep", "upstream")}
    source = tmp_path / "fmriprep/private-confounds.tsv"
    source.parent.mkdir()
    source.write_text("columns")
    (proc / "202/fd/3").symlink_to(source)
    prepared = folder / "inputs/events.txt"
    prepared.parent.mkdir(parents=True)
    prepared.write_text("data")
    row = dict(source={str(source): {}}, confounds=str(source), approved=True, eligible=["P0"],
               prepared={str(prepared): {}})
    plan = dict(id=folder.name, roots=roots, rows=[row, dict(row, approved=False)])
    write(folder / "plan.json", plan)
    write(folder / "seal.json", {"sha256": digest(plan)})
    write(folder.parent / "current.json", {"plan": folder.name})
    write(folder / "progress.json", dict(active={}, ready={}, pilot=False))
    write(folder / "latest.json", dict(stage="pilot", result="passed"))
    products = base / "derivatives" / folder.name / "fsl"
    entries = {}
    for n in range(3):
        directory = products / f"job{n}.feat"
        directory.mkdir(parents=True)
        marker = directory.with_suffix(".feat.complete.json")
        items = {}
        for name in ("design.mat", "cope.nii.gz"):
            path = directory / name
            path.write_text("test")
            items[str(path)] = {}
        write(marker, dict(marker=str(marker), output=str(directory), products=items))
        os.utime(marker, ns=(n + 1, n + 1))
        entries[str(n)] = dict(status="complete", stage="l1", fresh=True, marker=str(marker))
    write(folder / "runs/1/status.json", entries)
    (proc / "101/fd/3").symlink_to(products / "job1.feat/design.mat")
    return proc, folder, log, products


def test_both_passes_read_only_upcoming_small_files(live, monkeypatch, capsys):
    proc, folder, log, products = live
    before = {p: p.stat().st_mtime_ns for p in proc.parent.rglob("*") if p.is_file()}
    opened = []
    original = os.open

    def record(path, flags):
        assert not flags & (os.O_CREAT | os.O_WRONLY | os.O_RDWR)
        opened.append(Path(path))
        return original(path, flags)

    monkeypatch.setattr(os, "open", record)
    ahead.run(folder, proc)
    assert set(opened) == {folder / "inputs/events.txt", products / "job2.feat.complete.json",
                           products / "job2.feat/design.mat"}
    assert before == {p: p.stat().st_mtime_ns for p in proc.parent.rglob("*") if p.is_file()}
    out = capsys.readouterr().out
    assert "small files read 3" in out and "private-" not in out


def test_inactive_or_moved_on(live, monkeypatch, capsys):
    proc, folder, log, _ = live
    write(log.parent / "current.json", {"plan": "b" * 16})
    ahead.run(folder, proc)
    assert "No matching" in capsys.readouterr().out
    (proc / "locks").write_text("")
    assert ahead.phases(folder, proc) == (None, None)
    with (folder.parent / "read-ahead.lock").open("a") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        ahead.main(folder)
        assert "already running" in capsys.readouterr().out


def test_limits_and_stale_seal(live):
    proc, folder, log, products = live
    assert ahead.capacity(proc, 12) == 12
    (proc / "pressure/io").write_text("full avg10=6.00\n")
    assert ahead.capacity(proc, 12) == 2
    (proc / "pressure/io").write_text("full avg10=15.00\n")
    assert ahead.capacity(proc, 12) == 0
    write(folder / "seal.json", {"sha256": "bad"})
    with pytest.raises(ValueError, match="sealed"):
        ahead.sealed(folder)
    reader = ahead.Reader(products, limit=6)
    p = products / "job2.feat/design.mat"
    link = p.with_name("link.mat")
    link.symlink_to(p)
    counts = reader.group([p, p, link, products / "job1.feat/design.mat"])
    assert counts["reads"] == 1 and counts["bytes"] == 4
