"""Move a detached, still-waiting Linux2 P3 launch to the overlap runner."""
import argparse
import errno
import fcntl
import json
import os
from pathlib import Path
import re
import select
import shutil
import signal
import subprocess
import time
from contextlib import contextmanager


@contextmanager
def exclusive(path, timeout=0):
    if path.is_symlink():
        raise ValueError("Unexpected lock symlink")
    with path.open("a") as stream:
        deadline = time.monotonic() + timeout
        while True:
            try:
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(.05)
        yield


def locks(proc, files):
    """Use kernel file identities to distinguish ownership from a pending flock."""
    keys = {}
    for name, path in files.items():
        stat = path.stat()
        keys[os.major(stat.st_dev), os.minor(stat.st_dev), stat.st_ino] = name
    owners, waiting = {}, set()
    for line in (proc / "locks").read_text().splitlines():
        fields = line.split()[1:]
        blocked = fields[:1] == ["->"]
        if blocked:
            fields = fields[1:]
        if fields[:3] != ["FLOCK", "ADVISORY", "WRITE"]:
            continue
        major, minor, inode = fields[4].split(":")
        role = keys.get((int(major, 16), int(minor, 16), int(inode)))
        if role is not None:
            pid = int(fields[3])
            if blocked:
                waiting.add((role, pid))
            else:
                owners[role] = pid
    return owners, waiting


def is_original_waiter(process, plan, runner):
    """Require this user's exact original detached P3 invocation and a wait-only log."""
    try:
        if process.stat().st_uid != os.getuid() or (process / "cwd").readlink() != runner:
            return False
        args = (process / "cmdline").read_bytes().rstrip(b"\0").split(b"\0")
        if args[1:] != [b"code/workflow.py", b"p3", b"--base-plan", os.fsencode(plan), b"--jobs", b"auto"]:
            return False
        log = (process / "fd/1").readlink()
        if log.parent != runner / "work" or not log.match("*-p3-*.log") or log.stat().st_size > 512:
            return False
        return (log.read_text().strip() == "Waiting for the parent coordinator and its workers to finish " + plan.name
                and not any(p.read_text().strip() for p in (process / "task").glob("*/children")))
    except OSError:
        return False


def pidfd_api():
    """Use stable Linux process descriptors even on Python builds missing the bindings."""
    if hasattr(os, "pidfd_open") and hasattr(signal, "pidfd_send_signal"):
        return os.pidfd_open, signal.pidfd_send_signal

    import ctypes

    host = os.uname()
    if (host.sysname != "Linux" or host.machine not in ("x86_64", "aarch64")
            or ctypes.sizeof(ctypes.c_void_p) != 8):
        raise OSError(errno.ENOSYS, "Unsupported Linux pidfd ABI")

    # Linux x86-64 syscall_64.tbl and asm-generic/unistd.h (arm64).
    sys_pidfd_open = 434
    sys_pidfd_send_signal = 424
    syscall = ctypes.CDLL(None, use_errno=True).syscall
    syscall.argtypes = [ctypes.c_long]
    syscall.restype = ctypes.c_long

    def checked_call(number, *args):
        result = syscall(number, *args)
        if result == -1:
            code = ctypes.get_errno()
            raise OSError(code, os.strerror(code))
        return result

    def open_descriptor(pid):
        return checked_call(sys_pidfd_open, pid, 0)

    def send_signal(fd, sig):
        checked_call(sys_pidfd_send_signal, fd, int(sig), None, 0)

    return open_descriptor, send_signal


def retire_waiter(proc, files, plan, runner):
    owners, waiting = locks(proc, files)
    pid = owners.get("runner")
    if not pid or ("parent", pid) not in waiting or not owners.get("parent") or owners["parent"] == pid:
        return False
    process = proc / str(pid)
    if not is_original_waiter(process, plan, runner):
        return False
    # A referenced process descriptor cannot be redirected by PID recycling.
    # Freeze briefly and recheck ownership, since the parent could finish
    # between the kernel snapshot and delivery of the stop signal.
    try:
        open_descriptor, send_signal = pidfd_api()
        fd = open_descriptor(pid)
    except (ImportError, AttributeError, OSError) as exc:
        print("Could not open a Linux process descriptor. Keeping the original submission.", exc)
        return False
    try:
        if locks(proc, files) != (owners, waiting) or not is_original_waiter(process, plan, runner):
            return False
        try:
            send_signal(fd, signal.SIGSTOP)
        except OSError as exc:
            print("Linux could not pause the verified waiter. Keeping the original submission.", exc)
            return False
        try:
            deadline = time.monotonic() + 3
            while (process / "stat").read_text().rsplit(")", 1)[1].split()[0] != "T":
                if time.monotonic() >= deadline:
                    return False
                time.sleep(.02)
            # A stopped waiter may have dropped out of the kernel wait list.
            # The original owner must still hold the parent lock.
            if (locks(proc, files)[0] != owners or not is_original_waiter(process, plan, runner)
                    or (runner / "work/current.json").exists()):
                return False
            send_signal(fd, signal.SIGTERM)
        finally:
            try:
                send_signal(fd, signal.SIGCONT)
            except ProcessLookupError:
                pass
        if not select.select([fd], [], [], 5)[0]:
            raise RuntimeError("The previous P3 waiter is still present")
        print("Retired the verified idle P3 waiter", pid, flush=True)
        return True
    finally:
        os.close(fd)


def status(work, *, preparing=False, queued=False):
    if (work / "current.json").is_file():
        folder = work / json.loads((work / "current.json").read_text())["plan"]
        print("P3 already has a frozen plan.", folder.name)
        for name, fields in (("latest", ("stage", "result")),
                             ("progress", ("active", "ready", "completed", "failures", "review"))):
            path = folder / (name + ".json")
            if path.is_file():
                info = json.loads(path.read_text())
                label = "Last stage" if name == "latest" else "Worker snapshot"
                print(label, {k: info[k] for k in fields if k in info})
    else:
        if preparing:
            print("P3 has acquired the parent project lock and is preparing its inputs.")
        elif queued:
            print("P3 remains queued for the parent project lock.")
        else:
            print("The previous launch could not be confirmed as a waiting coordinator.")
        latest = max(work.glob("*-p3-*.log"), key=lambda p: p.stat().st_mtime_ns, default=None)
        if latest:
            print("Latest private log", latest)
    print("Skipped the switch to prevent duplicate fits.")


def advance(plan, runner, revision, proc=Path("/proc")):
    work = runner / "work"
    if (runner == plan.parent.parent or plan.parent.name != "work" or not re.fullmatch("[0-9a-f]{16}", plan.name)
            or not (plan / "seal.json").is_file() or work.is_symlink() or not work.is_dir()):
        raise ValueError("Expected an existing sibling P3 checkout and a sealed original plan")
    files = dict(parent=plan.parent / "project.lock", runner=work / "project.lock")
    if (work / "current.json").exists() or any(work.glob("*/seal.json")):
        return status(work)
    if not files["runner"].is_file() or not (work / "p3-launch.lock").is_file():
        raise ValueError("Expected a previous detached P3 submission")
    if not re.fullmatch("[a-f0-9]{40}", revision):
        raise ValueError("Supply the fetched Git revision")

    def git(*args):
        return subprocess.check_output(["git", "-C", str(runner), *args], text=True).strip()

    if git("branch", "--show-current") != "main" or git("status", "--porcelain"):
        raise ValueError("P3 checkout must be clean on main")
    git("merge-base", "--is-ancestor", "HEAD", revision)
    git("merge-base", "--is-ancestor", revision, "origin/main")
    if "--overlap" not in git("show", revision + ":code/workflow.py"):
        raise ValueError("Fetched code lacks P3 overlap support")
    for tool in ("flock", "nohup", "setsid", "feat", "feat_model", "fsl_sub", "afni"):
        if not shutil.which(tool):
            raise ValueError("Missing executable in this shell: " + tool)

    with exclusive(work / "p3-upgrade.lock"):
        previous = git("rev-parse", "HEAD")
        launcher = ["bash", "code/launch_p3.sh", str(plan), "--jobs", "auto"]
        if not retire_waiter(proc, files, plan, runner):
            owners, waiting = locks(proc, files)
            preparing = "runner" in owners and owners["runner"] == owners.get("parent")
            return status(work, preparing=preparing, queued=("parent", owners.get("runner")) in waiting)
        try:
            # setsid -w can retain the launch lock briefly while reaping Python.
            with exclusive(work / "p3-launch.lock", timeout=5), exclusive(files["runner"]):
                if (work / "current.json").exists():
                    return status(work)
                git("merge", "--ff-only", revision)
        except subprocess.CalledProcessError:
            if git("rev-parse", "HEAD") == previous and not git("status", "--porcelain"):
                print("Fast-forward failed. Restoring the original queued launch.")
                subprocess.run(launcher, cwd=runner, check=True)
            raise
        print("Starting P3 from sealed spatial inputs with automatic resource limits.", flush=True)
        subprocess.run([*launcher, "--overlap"], cwd=runner, check=True)


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan", type=Path)
    parser.add_argument("runner", type=Path)
    parser.add_argument("revision")
    args = parser.parse_args()
    advance(args.plan.resolve(strict=True), args.runner.resolve(strict=True), args.revision)
