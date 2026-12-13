"""Model Linux locks and PID descriptors without signalling host processes."""
import ctypes
import errno
import importlib.util
import os
from pathlib import Path
import signal
import subprocess
from types import SimpleNamespace

import pytest


script = Path(__file__).resolve().parents[1] / "docs/advance-p3.py"
spec = importlib.util.spec_from_file_location("advance_p3", script)
advance = importlib.util.module_from_spec(spec)
spec.loader.exec_module(advance)


def key(path):
    stat = path.stat()
    return f"{os.major(stat.st_dev):02x}:{os.minor(stat.st_dev):02x}:{stat.st_ino}"


@pytest.fixture
def waiter(tmp_path, monkeypatch):
    plan = tmp_path / "base/work" / ("a" * 16)
    runner = tmp_path / "base-p3"
    proc = tmp_path / "proc"
    process = proc / "303"
    plan.mkdir(parents=True)
    work = runner / "work"
    work.mkdir(parents=True)
    (plan / "seal.json").touch()
    (work / "p3-launch.lock").touch()
    files = dict(parent=plan.parent / "project.lock", runner=work / "project.lock")
    for path in files.values():
        path.touch()
    (process / "fd").mkdir(parents=True)
    (process / "task/303").mkdir(parents=True)
    (process / "task/303/children").touch()
    (process / "cwd").symlink_to(runner)
    (process / "cmdline").write_bytes(b"python\0code/workflow.py\0p3\0--base-plan\0"
                                     + os.fsencode(plan) + b"\0--jobs\0auto\0")
    log = work / "time-p3-1.log"
    log.write_text("Waiting for the parent coordinator and its workers to finish " + plan.name + "\n")
    (process / "fd/1").symlink_to(log)
    (proc / "locks").write_text(
        f"3: FLOCK ADVISORY WRITE 201 {key(files['parent'])} 0 EOF\n"
        f"3: -> FLOCK ADVISORY WRITE 303 {key(files['parent'])} 0 EOF\n"
        f"4: FLOCK ADVISORY WRITE 303 {key(files['runner'])} 0 EOF\n")
    (process / "stat").write_text("303 (python) T")
    sent = []

    def open_pid(pid):
        assert pid == 303
        return os.open(os.devnull, os.O_RDONLY)

    monkeypatch.setattr(advance.os, "pidfd_open", open_pid, raising=False)
    monkeypatch.setattr(advance.signal, "pidfd_send_signal", lambda fd, sig: sent.append(sig), raising=False)
    monkeypatch.setattr(advance.select, "select", lambda descriptors, *args: (descriptors, [], []))
    return proc, plan, runner, files, sent


@pytest.mark.parametrize("change", ["already_active", "different_plan", "started_workers", "new_launcher"])
def test_only_the_exact_waiter_can_be_replaced(waiter, change):
    proc, plan, runner, files, sent = waiter
    process = proc / "303"
    if change == "already_active":
        (proc / "locks").write_text((proc / "locks").read_text().replace("->", ""))
    elif change == "different_plan":
        plan = plan.with_name("b" * 16)
    elif change == "started_workers":
        (process / "task/303/children").write_text("305")
    else:
        args = process / "cmdline"
        args.write_bytes(args.read_bytes() + b"--overlap\0")
    assert not advance.retire_waiter(proc, files, plan, runner)
    assert not sent


def test_parent_finishes_during_switch(waiter, monkeypatch):
    proc, plan, runner, files, sent = waiter

    def transfer(fd, sig):
        sent.append(sig)
        (proc / "locks").write_text(f"1: FLOCK ADVISORY WRITE 303 {key(files['parent'])} 0 EOF\n")

    monkeypatch.setattr(advance.signal, "pidfd_send_signal", transfer)
    assert not advance.retire_waiter(proc, files, plan, runner)
    assert sent == [signal.SIGSTOP, signal.SIGCONT]


def simulate_linux(monkeypatch, missing, sent, *, fail=None):
    if missing in ("open", "both"):
        monkeypatch.delattr(advance.os, "pidfd_open")
    if missing in ("signal", "both"):
        monkeypatch.delattr(advance.signal, "pidfd_send_signal")
    host = SimpleNamespace(sysname="Linux", machine="x86_64")
    monkeypatch.setattr(advance.os, "uname", lambda: host)
    opened = []

    def syscall(number, *args):
        if number == fail:
            ctypes.set_errno(errno.ENOSYS)
            return -1
        if number == 434:
            assert args == (303, 0)
            opened.append(os.open(os.devnull, os.O_RDONLY))
            return opened[-1]
        fd, sig, info, flags = args
        assert number == 424 and (fd, info, flags) == (opened[-1], None, 0)
        sent.append(sig)
        return 0

    def libc(name, *, use_errno):
        assert name is None and use_errno
        return SimpleNamespace(syscall=syscall)

    monkeypatch.setattr(ctypes, "CDLL", libc)
    return opened


@pytest.mark.parametrize("fail", [434, 424])
def test_unavailable_kernel_call_keeps_waiter(waiter, monkeypatch, fail, capsys):
    proc, plan, runner, files, sent = waiter
    opened = simulate_linux(monkeypatch, "both", sent, fail=fail)
    assert not advance.retire_waiter(proc, files, plan, runner)
    assert "Keeping the original submission" in capsys.readouterr().out
    assert not sent
    for fd in opened:
        with pytest.raises(OSError) as exc:
            os.fstat(fd)
        assert exc.value.errno == errno.EBADF


@pytest.fixture
def upgrade(waiter, tmp_path, monkeypatch):
    runner = waiter[2]
    source = tmp_path / "source"

    def git(folder, *args):
        return subprocess.check_output(["git", "-C", str(folder), *args], text=True).strip()

    source.mkdir()
    git(source, "init", "-b", "main")
    git(source, "config", "user.name", "Fixture")
    git(source, "config", "user.email", "fixture@example.invalid")
    (source / "code").mkdir()
    (source / ".gitignore").write_text("work/\n")
    (source / "code/workflow.py").write_text("# old\n")
    git(source, "add", ".")
    git(source, "commit", "-m", "initial")
    git(runner, "init", "-b", "main")
    git(runner, "remote", "add", "origin", str(source))
    git(runner, "pull", "origin", "main")
    (source / "code/workflow.py").write_text("# --overlap\n")
    (source / "code/launch_p3.sh").write_text('echo "$@" >>work/launches\n')
    git(source, "add", "code")
    git(source, "commit", "-m", "new")
    git(runner, "fetch", "origin", "main")
    revision = git(runner, "rev-parse", "FETCH_HEAD")
    monkeypatch.setattr(advance.shutil, "which", lambda tool: tool)
    return git, revision


@pytest.mark.parametrize("preparing", [True, False])
def test_status_without_pidfd_support(waiter, upgrade, monkeypatch, preparing, capsys):
    proc, plan, runner, files, sent = waiter
    git, revision = upgrade
    previous = git(runner, "rev-parse", "HEAD")
    opened = simulate_linux(monkeypatch, "both", sent, fail=424)
    if preparing:
        (proc / "locks").write_text(
            f"3: FLOCK ADVISORY WRITE 303 {key(files['parent'])} 0 EOF\n"
            f"4: FLOCK ADVISORY WRITE 303 {key(files['runner'])} 0 EOF\n")
    advance.advance(plan, runner, revision, proc)
    output = capsys.readouterr().out
    if preparing:
        assert not opened and "preparing its inputs" in output
    else:
        assert opened and "remains queued" in output
    assert not sent and not (runner / "work/launches").exists()
    assert git(runner, "rev-parse", "HEAD") == previous


@pytest.mark.parametrize("missing", [None, "open", "signal", "both"])
def test_switch_updates_only_sibling_and_launches_once(waiter, upgrade, monkeypatch, missing):
    proc, plan, runner, files, sent = waiter
    git, revision = upgrade
    if missing:
        simulate_linux(monkeypatch, missing, sent)
    advance.advance(plan, runner, revision, proc)
    assert git(runner, "rev-parse", "HEAD") == revision
    assert sent == [signal.SIGSTOP, signal.SIGTERM, signal.SIGCONT]
    (runner / "work/current.json").write_text('{"plan":"bbbbbbbbbbbbbbbb"}')
    advance.advance(plan, runner, revision, proc)
    assert (runner / "work/launches").read_text().splitlines() == [f"{plan} --jobs auto --overlap"]
    assert len(sent) == 3
