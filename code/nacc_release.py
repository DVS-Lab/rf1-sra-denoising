"""Closed, numeric P2 accumbens tables and their deterministic GitHub report."""
from __future__ import annotations

import math
import os
from pathlib import Path
import re
import subprocess
import tempfile

DIRECTORY = "reports/p2-nacc"
REPORT, EFFECTS, AGE = (DIRECTORY + "/" + f for f in ("README.md", "effects.tsv", "age.tsv"))
PATHS = frozenset((REPORT, EFFECTS, AGE))
LABELS = {"combineddoors": "Combined Doors", "sharedreward": "Shared Reward", "trust": "Trust"}
PAIRS = ("P2-P0", "P2-P1")
KEYS = tuple((task, pair) for pair in PAIRS for task in LABELS)
EFFECT_FIELDS = ("eligible visits l2_visits n reference_mean p2_mean change lower upper sd_change dz p "
                 "left_change right_change full_n full_change l2_n l2_change").split()
AGE_FIELDS = ("n visits missing_age_visits slope hc3_se lower upper p baseline_n baseline_slope "
              "l2_n l2_slope").split()
COUNTS = {"eligible", "visits", "l2_visits", "n", "full_n", "l2_n", "missing_age_visits", "baseline_n"}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def adjust(rows):
    """Holm within each pair's three tasks, and across the six P2 tests."""
    for name, keys in [("holm3", KEYS[:3]), ("holm3", KEYS[3:]), ("holm6", KEYS)]:
        previous = 0.
        for i, key in enumerate(sorted(keys, key=lambda k: rows[k]["p"])):
            previous = min(1., max(previous, (len(keys) - i) * rows[key]["p"]))
            rows[key][name] = previous


def table(source, fields):
    require(set(source) == set(KEYS), "Expected six aggregate estimates")
    rows = {}
    for key in KEYS:
        row = source[key]
        require(set(row) == set(fields), "Unexpected aggregate columns")
        for name, x in row.items():
            require(type(x) is (int if name in COUNTS else float) and math.isfinite(x),
                    "Expected finite numeric results")
        require(0 <= row["p"] <= 1 and row["lower"] <= row["upper"], "Invalid interval or probability")
        rows[key] = dict(row)
    adjust(rows)
    columns = [*fields, "holm3", "holm6"]
    lines = ["\t".join(["measure", "contrast", *columns])]
    for key in KEYS:
        lines.append("\t".join([*key, *(str(rows[key][k]) for k in columns)]))
    return rows, "\n".join(lines) + "\n"


def check_counts(effects, age):
    """Apply the original large-cohort release rule to every reported estimate."""
    for task, pair in KEYS:
        e, a = effects[task, pair], age[task, pair]
        require(100 <= e["n"] <= e["visits"] <= e["eligible"]
                and 100 <= e["full_n"] <= e["n"]
                and 100 <= e["l2_n"] <= min(e["n"], e["l2_visits"])
                and e["l2_visits"] <= e["visits"], "Insufficient or inconsistent ROI groups")
        require(100 <= a["n"] <= min(a["visits"], e["n"]) and 0 <= a["missing_age_visits"]
                and a["visits"] + a["missing_age_visits"] == e["visits"]
                and 100 <= a["baseline_n"] <= a["n"]
                and 100 <= a["l2_n"] <= min(e["l2_n"], a["n"]), "Insufficient or inconsistent age groups")
        require(e["sd_change"] > 0 and a["hc3_se"] > 0
                and math.isclose(e["p2_mean"] - e["reference_mean"], e["change"], abs_tol=1e-8)
                and math.isclose((e["left_change"] + e["right_change"]) / 2, e["change"], abs_tol=1e-8),
                "Inconsistent paired estimates")
        for rows in (effects, age):
            first = rows[task, PAIRS[0]]
            require(all(x == first[k] for k, x in rows[task, pair].items()
                        if k in COUNTS or k == "p2_mean"), "Unmatched P2 samples")


def markdown(effects, age):
    def fmt(x):
        return format(x, ".5g")

    def row(*cells):
        return "| " + " | ".join(fmt(x) if type(x) is float else str(x) for x in cells) + " |"

    def ci(r):
        return f"[{fmt(r['lower'])}, {fmt(r['upper'])}]"

    def sensitivity(n, estimate):
        return f"{n} / {fmt(estimate)}"

    main, slopes, checks, age_checks = [], [], [], []
    for task, pair in KEYS:
        e, a = effects[task, pair], age[task, pair]
        label = (LABELS[task], pair.replace("-", "−"))
        main.append(row(*label, e["n"], e["reference_mean"], e["p2_mean"], e["change"], ci(e),
                        e["dz"], e["p"], e["holm3"], e["holm6"]))
        slopes.append(row(*label, a["n"], a["visits"], a["missing_age_visits"], a["slope"],
                          a["hc3_se"], ci(a), a["p"], a["holm3"], a["holm6"]))
        checks.append(row(*label, e["eligible"], e["visits"], e["l2_visits"], e["left_change"],
                          e["right_change"], sensitivity(e["full_n"], e["full_change"]),
                          sensitivity(e["l2_n"], e["l2_change"])))
        age_checks.append(row(*label, sensitivity(a["baseline_n"], a["baseline_slope"]),
                              sensitivity(a["l2_n"], a["l2_slope"])))
    changes, interactions = (sum(r["holm6"] <= .05 for r in rows.values()) for rows in (effects, age))
    return "\n".join([
        "# P2 and bilateral nucleus accumbens reward responses", "",
        f"At the six-test Holm threshold of 0.05, **{changes} of 6 mean differences** and "
        f"**{interactions} of 6 age slopes** passed correction. The two questions use separate families.", "",
        "[Paired estimates](effects.tsv) · [Age models](age.tsv) · [Analysis details](../../docs/p2-nacc.md)", "",
        "P0 uses the common nuisance regressors. P1 adds six aCompCor terms to P0. P2 adds mean "
        "white matter and CSF signals to P0. The reference is the second pipeline in each difference. "
        "Negative changes indicate lower signed reward contrasts with P2.", "",
        "## Bilateral mean change", "",
        "Participants count once per measure. Intervals are 95% paired bootstrap intervals in COPE units. "
        "The two-sided p values use participant sign flips. Compare magnitudes within a measure.", "",
        "| Measure | Pair | N | Reference | P2 | Change | 95% CI | d_z | p | Holm 3 | Holm 6 |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|", *main, "",
        "## Does the difference depend on age?", "",
        "The slope measures change in the signed P2 difference per decade of age. A negative slope means "
        "the difference becomes more negative at older ages. The model estimates a between-person "
        "association. Missing ages exclude visits from this regression only.", "",
        "| Measure | Pair | N | Visits | Missing age | Slope | HC3 SE | 95% CI | p | Holm 3 | Holm 6 |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|", *slopes, "",
        "Holm 3 adjusts the three measures for each pipeline pair, as in the original P1−P0 analysis. "
        "Holm 6 adjusts all six P2 tests within each question. Intervals are per test.", "",
        "## Sensitivity checks", "",
        "Eligible, used and L2 are visit counts. Left and right are mean hemisphere changes. "
        "Full coverage and L2 only show participants / bilateral change.", "",
        "| Measure | Pair | Eligible | Used | L2 | Left | Right | Full coverage | L2 only |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|", *checks, "",
        "Age sensitivity analyses show participants / slope per decade.", "",
        "| Measure | Pair | Baseline only | L2 only |", "|---|---|---:|---:|", *age_checks, "",
        "The anatomical ROI is independent of the whole-brain clusters. These exploratory comparisons "
        "cannot establish whether a pipeline removed noise or meaningful signal.", "",
    ])


def render(effects, age):
    effects, changes = table(effects, EFFECT_FIELDS)
    age, slopes = table(age, AGE_FIELDS)
    check_counts(effects, age)
    return {EFFECTS: changes, AGE: slopes, REPORT: markdown(effects, age)}


def validate_files(files):
    """Regenerate every byte from fixed table cells. Never accept arbitrary Markdown."""
    require(set(files) == PATHS, "Incomplete or unexpected P2 report files")
    tables = []
    for path, fields in ((EFFECTS, EFFECT_FIELDS), (AGE, AGE_FIELDS)):
        lines = files[path].splitlines()
        require(len(lines) == 1 + len(KEYS), "Unexpected P2 table length")
        rows = {}
        for key, line in zip(KEYS, lines[1:]):
            values = line.split("\t")
            require(tuple(values[:2]) == key and len(values) == len(fields) + 4, "Unexpected P2 row")
            rows[key] = {k: (int if k in COUNTS else float)(v) for k, v in zip(fields, values[2:-2])}
        tables.append(rows)
    require(render(*tables) == files, "P2 report does not match canonical numeric tables")


def check_destination(root):
    expected = r"(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)DVS-Lab/rf1-sra-denoising(?:\.git)?"
    for flags in ([], ["--push"]):
        urls = subprocess.check_output(["git", "-C", str(root), "remote", "get-url", *flags,
                                        "--all", "origin"], text=True, stderr=subprocess.PIPE)
        require(re.fullmatch(expected, urls.strip(), re.I), "Unexpected GitHub destination")


def publish(root, files, revision):
    """Append just the validated release to main, with a fresh isolated index."""
    validate_files(files)
    check_destination(root)
    require(re.fullmatch("[a-f0-9]{40}", revision), "Invalid analysis revision")

    def git(*args, **kwargs):
        return subprocess.check_output(["git", "-C", str(root), *args], text=True,
                                       stderr=subprocess.PIPE, **kwargs).strip()

    def fetch():
        git("fetch", "-q", "origin", "refs/heads/main:refs/remotes/origin/main")
        return git("rev-parse", "refs/remotes/origin/main")

    tip = fetch()
    git("merge-base", "--is-ancestor", revision, tip)
    blobs = {path: git("hash-object", "-w", "--stdin", input=files[path]) for path in sorted(PATHS)}
    expected = [f"100644 blob {oid}\t{path}" for path, oid in blobs.items()]

    def present(commit):
        entries = git("ls-tree", "-r", commit, "--", DIRECTORY).splitlines()
        require(not entries or entries == expected, "Refusing to overwrite a different P2 report")
        return bool(entries)

    for attempt in range(3):
        if present(tip):
            return tip
        with tempfile.TemporaryDirectory(dir=root / "work") as tmp:
            env = dict(os.environ, GIT_INDEX_FILE=str(Path(tmp) / "index"))
            git("read-tree", tip, env=env)
            for name, oid in blobs.items():
                git("update-index", "--add", "--cacheinfo", f"100644,{oid},{name}", env=env)
            tree = git("write-tree", env=env)
            diff = git("diff-tree", "--no-commit-id", "--name-status", "-r", tip, tree).splitlines()
            require(diff == ["A\t" + name for name in blobs] and present(tree), "Unexpected publication tree")
            commit = git("commit-tree", tree, "-p", tip, "-m",
                         "Publish paired P2 accumbens effects and age moderation",
                         "-m", "Analysis code " + revision)
        try:
            git("push", "origin", commit + ":refs/heads/main")
        except subprocess.CalledProcessError:
            # Another commit may have advanced main, or a push may have lost its acknowledgement.
            current = fetch()
            if current == tip:
                raise
            tip = current
            continue
        require(present(fetch()), "Remote release did not verify")
        return commit
    require(present(tip), "Remote main continued changing during publication")
    return tip
