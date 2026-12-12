"""The launcher can repair missing Python packages without touching the shared environment."""
import os
import shutil
import subprocess
import sys

import pytest

import prepare_runtime as rt
from common import PROJECT, read


def test_complete_runtime_needs_no_install(monkeypatch):
    monkeypatch.setattr(rt.importlib.util, "find_spec", lambda name: object())
    monkeypatch.setattr(rt.subprocess, "run", lambda *a, **kw: pytest.fail("unexpected subprocess"))
    assert rt.prepare() == sys.executable
    assert "pytest" not in rt.requirements()


@pytest.fixture
def missing_psutil(tmp_path, monkeypatch):
    monkeypatch.setattr(rt, "WORK", tmp_path)
    monkeypatch.setattr(rt.sys, "prefix", sys.base_prefix)
    monkeypatch.setattr(rt.importlib.util, "find_spec", lambda name: None if name == "psutil" else object())
    return tmp_path / "runtime"


def test_install_only_missing_psutil_and_reuse(missing_psutil, monkeypatch):
    calls = []
    for key in ("PIP_TARGET", "PIP_ROOT", "PIP_USER", "PIP_PREFIX"):
        monkeypatch.setenv(key, "unsafe")
    monkeypatch.setenv("PIP_FIND_LINKS", "wheels")
    monkeypatch.setattr(rt.subprocess, "run", lambda cmd, **kw: calls.append((cmd, kw)))
    python = rt.prepare()
    assert python == missing_psutil / "bin/python"
    assert calls[0][0] == [sys.executable, "-m", "venv", "--system-site-packages", str(missing_psutil)]
    install, options = calls[1]
    assert install[0] == str(python) and "--require-virtualenv" in install
    assert install[install.index("--only-binary=:all:") + 1:] == ["psutil>=5.9"]
    assert options["env"]["PIP_FIND_LINKS"] == "wheels"
    assert "unsafe" not in options["env"].values()
    assert calls[2][0][0] == str(python) and "psutil" in calls[2][0][-1]
    assert read(missing_psutil / ".ready.json")["base"] == sys.executable
    assert rt.prepare() == python
    assert len(calls) == 4 and calls[-1] == calls[2]


def test_failed_setup_is_never_selected(missing_psutil, monkeypatch):
    def run(cmd, **kw):
        if "venv" in cmd:
            missing_psutil.mkdir()
        else:
            raise subprocess.CalledProcessError(1, cmd)
    monkeypatch.setattr(rt.subprocess, "run", run)
    with pytest.raises(subprocess.CalledProcessError):
        rt.prepare()
    assert not (missing_psutil / ".ready.json").exists()


def test_launcher_hands_same_python_to_doctor_and_detached_job(tmp_path):
    code = tmp_path / "code"
    code.mkdir()
    (tmp_path / "work").mkdir()
    for name in ("project_config.sh", "launch.sh"):
        shutil.copy(PROJECT / "code" / name, code)
    (code / "prepare_runtime.py").write_text("print('selected-python')\n")
    (code / "run_logged.sh").write_text('echo "$DEN_PYTHON" > "work/$1.interpreter"\n')
    # Make the detached command a synchronous local stub without requiring Linux setsid.
    shim = tmp_path / "setsid"
    shim.write_text('#!/bin/sh\nshift\nexec "$@"\n')
    shim.chmod(0o700)
    with (code / "launch.sh").open("a") as stream:
        stream.write("wait\n")
    env = dict(os.environ, PATH=str(tmp_path) + os.pathsep + os.environ["PATH"], DEN_PYTHON=sys.executable)
    subprocess.run(["bash", "code/launch.sh", "--jobs", "auto"], env=env, cwd=tmp_path, check=True)
    for stage in ("doctor", "launch"):
        assert (tmp_path / "work" / f"{stage}.interpreter").read_text().strip() == "selected-python"
