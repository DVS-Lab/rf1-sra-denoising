"""Supply missing runtime dependencies without writing to the lab interpreter."""
from __future__ import annotations

from contextlib import redirect_stdout
import importlib.util
import os
import subprocess
import sys
import time

from common import PROJECT, WORK, git, lock, roots, safe_child, write
import records


def requirements():
    # Only runtime packages. This project uses simple name>=version requirements.
    return {spec.partition(">=")[0]: spec
            for spec in (PROJECT / "requirements.txt").read_text().splitlines()
            if spec and not spec.startswith(("#", "pytest"))}


def probe(executable, packages):
    """Probe the exact interpreter that will run FEAT orchestration."""
    subprocess.run([str(executable), "-c", "import " + ", ".join(packages)], check=True,
                   stdout=sys.stderr)


def prepare():
    if sys.version_info < (3, 10):
        raise RuntimeError("Select Python 3.10+ with DEN_PYTHON")
    packages = requirements()
    missing = [spec for name, spec in packages.items() if importlib.util.find_spec(name) is None]
    if not missing:
        return sys.executable

    env = safe_child(WORK, "runtime")
    python = env / "bin/python"
    ready = env / ".ready.json"
    if ready.is_file():
        probe(python, packages)
        return python
    if env.exists():
        # Preserve interrupted setup attempts. Never install into an unknown environment.
        env.rename(WORK / f"incomplete-runtime-{time.time_ns()}")
    print("Preparing private Python environment for", ", ".join(missing), file=sys.stderr)
    subprocess.run([sys.executable, "-m", "venv", "--system-site-packages", str(env)],
                   check=True, stdout=sys.stderr)
    # Honor an offline wheelhouse or lab index, but never an external installation target.
    settings = os.environ.copy()
    for name in ("PIP_TARGET", "PIP_PREFIX", "PIP_ROOT", "PIP_USER", "PYTHONUSERBASE"):
        settings.pop(name, None)
    settings["PIP_CONFIG_FILE"] = os.devnull
    # A new venv created from an existing venv inherits only its base packages.
    # Let pip check all runtime requirements in that case, without upgrading.
    specs = missing if sys.prefix == sys.base_prefix else list(packages.values())
    subprocess.run([str(python), "-I", "-m", "pip", "--require-virtualenv",
                    "--disable-pip-version-check", "install", "--no-user", "--only-binary=:all:",
                    *specs], check=True, env=settings, stdout=sys.stderr)
    probe(python, packages)
    write(ready, {"base": sys.executable, "requirements": missing})
    return python


def main():
    os.umask(0o077)
    roots()
    with lock(safe_child(WORK, "project.lock")):
        try:
            python = prepare()
        except Exception:
            with redirect_stdout(sys.stderr):
                records.save(safe_child(WORK, "failures"), git("rev-parse", "HEAD"),
                             "doctor", "failed", {"dependency_error": 1, "failures": 1})
            print("Runtime setup failed before detaching. Check the package source or set "
                  "DEN_PYTHON to a complete Python environment.", file=sys.stderr)
            raise
    print(python)


if __name__ == "__main__":
    main()
