"""Allow only a closed numeric schema through the aggregate publication path."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

from common import WORK, TASKS, MEASURES, PIPES, current, digest, encode, git, read, write
import nacc_release

STAGES = {"doctor", "preflight", "pilot", "full", "check", "smoothing", "l1", "l2", "tests",
          "p3_preflight", "p3_pilot", "p3"}
COUNTS = {"discovered", "approved", "eligible", "participants", "visits", "failures",
          "generated", "reuse", "passthrough", "fsl_design_checks", "fsl_l1_checks",
          "fsl_l2_checks", "missing_smoothing", "failed_l1", "failed_l2", "failed_smoothing",
          "dependency_error", "storage_error", "validation_error", "tool_error", "workflow_error", "outside_band", "l1", "l2", "p01",
          "all_four", "partial_doors", "single_run", "fewer_than_six", "tests_passed",
          "cpu_percent", "peak_workers", "elapsed_seconds", "peak_worker_mib",
          "new_l1", "new_l2", "new_smoothing", "validated_existing", "unavailable_parent_l2",
          "parent_smoothing", "parent_l1", "parent_l2",
          "matched_l1_p01", "matched_l1_all_four", "review", "ineligible", "disk_gib", "worker_seconds", "jobs_per_hour"}
COUNTS.update(f"{stage}_{name}_{p[:2]}" for stage, names in (("planned", TASKS),
              ("l1", TASKS), ("reward", MEASURES)) for name in names for p in PIPES)
RECORD = re.compile(r"logs/records/aggregate-[0-9a-f]{16}\.json")
# Reviewed group releases only. A new file or a single changed byte fails closed.
GROUP_REPORT = "reports/p01-group.html"
GROUP_SHA256 = "0f8332ed9637d3749e74ab2950a3456b2de96f496a14802f78ddf34a4386894a"
REVIEWED_REPORTS = {
    GROUP_REPORT: GROUP_SHA256,
    "reports/randomise/README.md": "1db9bc54846d4abda5a6250c2b11a96d95f4566a6087a600710b85d017af1321",
    "reports/randomise/comparisons.tsv": "c340134933dd40466a243fa49eae4d3603366a5479dfa9920af0133b07de1089",
    "reports/randomise/clusters.tsv": "779f7a345f98bbc3cef895928c200144b31e1faa339fd63b51f31db2bb362648",
}
PRIVATE = re.compile(r"(?i)\b(?:sub-|Smith-SRA-)[0-9]{3,}|/User[s]/[^/\s]+/|"
                     r"(?<![\w.])1[0-9]{4}(?![\w.])|(?<!\d)20\d\d[-/]\d\d[-/]\d\d|"
                     r"(?i:github_pat_|ghp_)[a-zA-Z0-9_]{15,}")


def validate(data):
    if type(data) is not dict or set(data) != {"revision", "stage", "result", "counts"}:
        raise ValueError("Unknown aggregate fields")
    if (not re.fullmatch(r"[0-9a-f]{40}", data["revision"]) or data["stage"] not in STAGES
            or data["result"] not in ("passed", "failed", "partial")):
        raise ValueError("Invalid aggregate metadata")
    counts = data["counts"]
    if not isinstance(counts, dict) or not counts or set(counts) - COUNTS:
        raise ValueError("Unapproved category")
    if any(type(n) is not int or not 0 <= n <= 10**10 for n in counts.values()):
        raise ValueError("Only nonnegative integer aggregates allowed")


def save(folder, revision, stage, result, counts):
    data = dict(revision=revision, stage=stage, result=result, counts=dict(counts))
    validate(data)
    write(folder / "records" / (digest(data)[:16] + ".json"), data)
    write(folder / "latest.json", data)
    print(encode(data), flush=True)


def inspect_file(name, content):
    if name in REVIEWED_REPORTS:
        if hashlib.sha256(content.encode("utf-8")).hexdigest() != REVIEWED_REPORTS[name]:
            raise ValueError("Unexpected group report content")
    elif RECORD.fullmatch(name):
        data = json.loads(content)
        validate(data)
        if name != filename(data) or content.strip() != encode(data):
            raise ValueError(f"Noncanonical aggregate {name}")
    elif (not re.fullmatch(r"(?:README\.md|templates/LICENSE|LICENSE|Makefile|requirements\.txt|\.gitignore|"
                           r"(?:code|tests|docs|config|templates)/[\w./-]+"
                           r"(?:\.md|\.py|\.sh|\.fsf|\.json|/LICENSE)|docs/contrast-crosswalk\.tsv)", name)
          or PRIVATE.search(name + "\n" + content) or "\x00" in content):
        raise ValueError(f"Potential private or unapproved material in {name}")


def check():
    import closeout_release
    names = git("ls-files", "-z").split("\0")
    nacc = {}
    releases = {}
    for name in filter(None, names):
        if git("ls-files", "-s", "--", name).startswith("120000"):
            raise ValueError("Symlinks may not be staged")
        if name.split("/")[:1] == ["reports"] and name.split("/")[1] in closeout_release.MODES:
            _, mode, part = name.split("/", 2)
            releases.setdefault(mode, {})[part] = subprocess.check_output(
                ["git", "-C", str(WORK.parent), "show", ":" + name])
            continue
        # git() trims text. Verify every byte of each group release.
        if name in REVIEWED_REPORTS or name in nacc_release.PATHS:
            content = subprocess.check_output(["git", "-C", str(WORK.parent), "show",
                                               ":" + name]).decode("utf-8")
        else:
            content = git("show", ":" + name)
        if name in nacc_release.PATHS:
            nacc[name] = content
        else:
            inspect_file(name, content)
    if nacc:
        nacc_release.validate_files(nacc)
    for mode, files in releases.items():
        closeout_release.check(mode, files)
    print("Checked tracked and staged blobs, including all aggregate records.")


def filename(data):
    return f"logs/records/aggregate-{digest(data)[:16]}.json"


def publish():
    # Write one new tree on the remote tip. Never checkout, merge, stage or copy a raw log.
    entries = []
    paths = list((WORK / "failures" / "records").glob("*.json"))
    if (WORK / "current.json").exists():
        paths.extend((current() / "records").glob("*.json"))
    for path in sorted(paths):
        if path.is_symlink() or path.resolve() != path or not path.is_file():
            raise ValueError("Unsafe aggregate record path")
        data = read(path)
        validate(data)
        name = filename(data)
        inspect_file(name, path.read_text())
        entries.append((name, encode(data) + "\n"))
    if not entries:
        raise ValueError("No aggregate records found")
    git("fetch", "origin", "main")
    tip = git("rev-parse", "FETCH_HEAD")
    for name, content in entries:
        revision = json.loads(content)["revision"]
        git("merge-base", "--is-ancestor", revision, tip)
    with tempfile.TemporaryDirectory(dir=WORK) as tmp:
        env = dict(os.environ, GIT_INDEX_FILE=str(Path(tmp) / "index"))
        git("read-tree", tip, env=env)
        added = 0
        for name, content in entries:
            oid = git("hash-object", "-w", "--stdin", input=content)
            existing = git("ls-tree", tip, "--", name)
            if existing:
                if existing.split()[2] != oid:
                    raise ValueError("Remote aggregate collision")
                continue
            git("update-index", "--add", "--cacheinfo", f"100644,{oid},{name}", env=env)
            added += 1
        if not added:
            print("All records already published")
            return
        tree = git("write-tree", env=env)
        revision = git("commit-tree", tree, "-p", tip, "-m", f"Record {added} aggregate workflow checks")
        git("push", "origin", revision + ":refs/heads/main")
        print("Published", revision)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("check", "publish"))
    args = parser.parse_args()
    check() if args.command == "check" else publish()
