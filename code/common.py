"""Filesystem, provenance and publication primitives for the private workflow."""
from __future__ import annotations

import csv
import fcntl
import hashlib
import json
import os
import re
import stat
import subprocess
import tempfile
import time
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
WORK = PROJECT / "work"
REPOS = ("upstream", "socdoors", "sharedreward", "trust")
PIPES = ("P0-noacompcor", "P1-acompcor6", "P2-wmcsf", "P3-acompcor10")
TASKS = ("socialdoors", "doors", "sharedreward", "trust")
MEASURES = ("combineddoors", "sharedreward", "trust")
GIB = 1024 ** 3


def single_thread():
    for key in ("OMP_NUM_THREADS", "AFNI_OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS",
                "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS", "VECLIB_MAXIMUM_THREADS",
                "FSLSUB_PARALLEL"):
        os.environ[key] = "1"
    os.environ["FSLOUTPUTTYPE"] = "NIFTI_GZ"


def git(*args, root=None, **kwargs):
    return subprocess.check_output(["git", "-C", str(root or PROJECT), *args], text=True, **kwargs).strip()


def encode(data):
    return json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(data):
    return hashlib.sha256(encode(data).encode()).hexdigest()


def sha(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _version(info):
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _stable(info):
    # Do not reuse results on a coarse clock tick or for files still being written.
    return (stat.S_ISREG(info.st_mode) and info.st_ino and info.st_ctime_ns % 10**9
            and info.st_ctime_ns < time.time_ns() - 10**9)


def _read_sha(path, version):
    value = sha(path)
    if _version(path.stat()) != version:
        raise ValueError(f"Changed during hashing: {path}")
    return value


# Private, bounded to the lifetime of this invocation and inherited by forked workers.
_cached_sha = lru_cache(maxsize=65536)(_read_sha)


def fingerprint(path, *, versions=None, prior=None):
    path = Path(path)
    info = path.stat()
    if path.name.endswith((".nii", ".nii.gz")):
        return {"bytes": info.st_size, "inode": info.st_ino, "device": info.st_dev,
                "mtime_ns": info.st_mtime_ns, "ctime_ns": info.st_ctime_ns}
    version = _version(info)
    if not _stable(info):
        return {"sha256": _read_sha(path, version)}
    if prior is not None:
        expected, saved = prior
        if (set(expected) == {"sha256"} and saved == digest([str(path), version, expected["sha256"]])):
            return expected
    value = _cached_sha(path, version)
    if versions is not None:
        # Bound to the observed bytes, path and file identity, inside the job seal.
        versions[str(path)] = digest([str(path), version, value])
    return {"sha256": value}


def freeze(paths, *, versions=None):
    return {str(p): fingerprint(p, versions=versions) for p in paths if p}


def verify(files, *, versions=None):
    for name, state in files.items():
        prior = (state, versions[name]) if versions and name in versions else None
        if fingerprint(name, prior=prior) != state:
            raise ValueError(f"Changed input or product: {name}")


def read(path):
    return json.loads(Path(path).read_text())


@contextmanager
def atomic(path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False, newline="") as f:
        yield f
    os.replace(f.name, path)


def write(path, data):
    with atomic(path) as stream:
        stream.write(encode(data) + "\n")


def table(path, rows, required=()):
    fields = dict.fromkeys(required)
    for row in rows:
        fields.update(dict.fromkeys(row))
    with atomic(path) as f:
        out = csv.DictWriter(f, fields, delimiter="\t", lineterminator="\n")
        out.writeheader()
        for row in rows:
            out.writerow({k: encode(v) if isinstance(v, (dict, list, tuple)) else v
                          for k, v in row.items()})


def safe_child(base, *parts):
    path = Path(base).joinpath(*parts)
    if path.resolve() != path.absolute() or not path.resolve().is_relative_to(Path(base).resolve()):
        raise ValueError(f"Unsafe path or symlink: {path}")
    return path


@contextmanager
def lock(path, *, wait=False):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():
        raise ValueError("Refusing symlink lock")
    with path.open("a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX if wait else fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as e:
            raise RuntimeError(f"Already in use: {path}") from e
        yield handle.fileno()


def roots(source=None):
    up = os.getenv("RF1_SRA_UPSTREAM_ROOT", "/ZPOOL/data/projects/rf1-sra-linux2")
    values = dict(upstream=up, bids=os.getenv("BIDS_ROOT", f"{up}/bids"),
                  fmriprep=os.getenv("FMRIPREP_ROOT", f"{up}/derivatives/fmriprep"),
                  exclusions=os.getenv("SOURCE_EXCLUSIONS_ROOT", "/ZPOOL/data/sourcedata/sourcedata/rf1-sra-exclusions"),
                  scratch=os.getenv("SCRATCH_ROOT", "/ZPOOL/data/scratch"),
                  output=os.getenv("DEN_OUTPUT_ROOT", str(PROJECT / "derivatives")),
                  cache=str(WORK / "verified"))
    for name in REPOS[1:]:
        values[name] = os.getenv(name.upper() + "_ROOT", f"/ZPOOL/data/projects/rf1-sra-{name}")
    if source is not None:
        for key in (*REPOS, "bids", "fmriprep", "exclusions", "scratch"):
            values[key] = source[key]
    for name, value in values.items():
        if not value or not Path(value).is_absolute():
            raise ValueError(f"Require absolute {name} root")
    paths = {k: Path(v).resolve() for k, v in values.items()}
    protected = [paths[k] for k in (*REPOS, "bids", "fmriprep", "exclusions")]
    for dest in (paths["output"], WORK, paths["scratch"] / "rf1-sra-denoising"):
        if any(dest.is_relative_to(src) or src.is_relative_to(dest) for src in protected):
            raise ValueError("Output, work or scratch overlaps a protected input")
        if not re.fullmatch(r"[/A-Za-z0-9._+-]+", str(dest)):
            raise ValueError("Unsafe FEAT output path")
    safe_child(PROJECT, "work")
    safe_child(WORK, "verified")
    if paths["output"].is_relative_to(PROJECT):
        safe_child(PROJECT / "derivatives", paths["output"])
    if PROJECT.is_relative_to(paths["output"]):
        raise ValueError("Output would contain the checkout")
    return {k: str(v) for k, v in paths.items()}


def code_state():
    folders = ("code", "templates", "config")
    if git("status", "--porcelain", "--", *folders, "requirements.txt"):
        raise ValueError("Commit or restore workflow edits before preparing or running")
    return {name: git("rev-parse", "HEAD:" + name) for name in (*folders, "requirements.txt")}


def rid(row):
    sub, ses, task, run = (row[x] for x in ("subject", "session", "task", "run"))
    if (not re.fullmatch("sub-[A-Za-z0-9]+", sub) or not re.fullmatch("ses-[A-Za-z0-9]+", ses)
            or task not in TASKS or not re.fullmatch("[0-9]+", str(run))):
        raise ValueError("Invalid run key")
    return f"{sub}_{ses}_task-{task}_run-{run}"


def group(row):
    task = row["task"]
    return row["subject"], row["session"], "combineddoors" if task in TASKS[:2] else task


def current():
    name = read(WORK / "current.json")["plan"]
    if not re.fullmatch(r"[0-9a-f]{16}", name):
        raise ValueError("Invalid plan identifier")
    return safe_child(WORK, name)


def load_plan(folder):
    plan = read(folder / "plan.json")
    if digest(plan) != read(folder / "seal.json")["sha256"] or folder.name != plan["id"]:
        raise ValueError("Plan integrity check failed")
    return plan
