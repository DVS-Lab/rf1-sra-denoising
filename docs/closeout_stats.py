"""Participant-weighted group statistics. Never pass individual observations to the publisher."""
from __future__ import annotations

from collections import defaultdict
import csv
from itertools import combinations
import math
from pathlib import Path

import numpy as np
import pandas as pd

import closeout_data as data
import p01_group as group
from p01_group import require
import p01_followup as follow

TASKS = group.TASKS
BOOT = 2_000
MIN_N = 10
Z = 1.959963984540054


def average(entries):
    by = defaultdict(list)
    for person, value in entries:
        by[person].append(value)
    return np.array([np.mean(rows, axis=0) for rows in by.values()])


def regress(rows, adjusted=False):
    """Participant averages of eligible visit data and design rows, with HC3 covariance."""
    keys = ("fd", "era", "sex") if adjusted else ()
    entries = [(r, y) for r, y in rows if r["age"] is not None and all(r[k] is not None for k in keys)]
    result = dict(n=len({r["subject"] for r, _ in entries}), visits=len(entries))
    if result["n"] < MIN_N:
        return result, None
    categories = [(k, z) for k in keys if k != "fd" for z in sorted({r[k] for r, _ in entries})[1:]]
    values = average((r["subject"], [r["age"], y] + (
        [r["fd"]] + [float(r[k] == z) for k, z in categories] if adjusted else [])) for r, y in entries)
    age, y = values[:, :2].T
    x = np.column_stack((np.ones(len(y)), (age - age.mean()) / 10, values[:, 2:]))
    if np.linalg.matrix_rank(x) != x.shape[1] or x.shape[1] >= len(y) - 1:
        return result, None
    pinv = np.linalg.pinv(x)
    b = pinv @ y
    denom = 1 - np.einsum("ij,ji->i", x, pinv)
    if denom.min() <= 1e-10:
        return result, None
    adjusted_scores = pinv * ((y - x @ b) / denom)
    cov = adjusted_scores @ adjusted_scores.T
    se = math.sqrt(cov[1, 1])
    if se <= np.finfo(float).eps * max(1., abs(b[1])):
        return result, None
    result.update(slope=float(b[1]), hc3_se=se, lower=float(b[1] - Z * se), upper=float(b[1] + Z * se),
                  p=math.erfc(abs(b[1] / se) / math.sqrt(2)))
    return result, (age, y, b, cov)


def curve(model):
    # Only fixed grid points supported by at least ten participants within five years.
    if model is None:
        return []
    ages, _, b, cov = model
    grid = []
    for x in range(0, 111, 2):
        if np.sum(np.abs(ages - x) <= 5) >= MIN_N:
            v = np.array([1., (x - ages.mean()) / 10])
            fit, width = float(v @ b), Z * math.sqrt(max(0., v @ cov @ v))
            grid.append(dict(grid_year=x, fit=fit, lower=fit-width, upper=fit+width))
    return grid


def corr(x, y):
    a, b = x - x.mean(axis=-1, keepdims=True), y - y.mean(axis=-1, keepdims=True)
    den = np.linalg.norm(a, axis=-1) * np.linalg.norm(b, axis=-1)
    return np.divide((a * b).sum(axis=-1), den, where=den > 0, out=np.full_like(den, np.nan))


def ranks(x):
    return pd.DataFrame(np.atleast_2d(x)).rank(axis=1, method="average").to_numpy()


def stability(xy, seed):
    result = dict(n=len(xy))
    if len(xy) < MIN_N:
        return result
    x, y = xy.T
    rng = np.random.default_rng(seed)
    for name in ("pearson", "spearman"):
        def estimate(a, b):
            return corr(ranks(a), ranks(b)) if name == "spearman" else corr(a, b)
        r = float(estimate(x, y).item())
        if not np.isfinite(r):
            continue
        boot = []
        for start in range(0, BOOT, 100):
            ix = rng.integers(len(x), size=(min(100, BOOT-start), len(x)))
            boot.extend(estimate(x[ix], y[ix]))
        valid = np.asarray(boot)[np.isfinite(boot)]
        if len(valid) >= .95 * BOOT:
            lo, hi = np.quantile(valid, [.025, .975])
            result.update({name: r, name + "_low": float(lo), name + "_high": float(hi)})
    return result


def adjust(rows, name, grouping):
    families = defaultdict(list)
    for r in rows:
        families[grouping(r)].append(r)
    for family in families.values():
        maximum = 0.
        for i, r in enumerate(sorted(family, key=lambda x: x.get("p", 1.))):
            if "p" in r:
                maximum = min(1., max(maximum, (len(family)-i) * r["p"]))
                r[name] = maximum


def multiplicity(tables):
    for table in ("effects", "age"):
        rows = tables[table]
        adjust(rows, "holm_measure", lambda r: (r["sample"], r.get("model"), r["contrast"]))
        adjust(rows, "holm_family", lambda r: (r["sample"], r.get("model"),
               "pipelines" if len(r["contrast"]) == 2 else r["contrast"][:2]
               if r["sample"] == "original" else "all"))
        adjust([r for r in rows if r["contrast"].startswith("P3-")], "holm_p3",
               lambda r: r.get("model"))


def measurement(r, region="nacc", metric="cope", level="selected"):
    units = r["l1"] if level == "l1_equal" else [r["regions"]]
    if any(metric not in x.get(region, {}) for x in units):
        return None
    return np.mean([x[region][metric] for x in units], axis=(0, 1))


def precision(measure, visits, pairs, out):
    """Compare regional effects, uncertainty and cortex differences on the same observations."""
    for region in data.REGIONS:
        for level in ("selected", "l1_equal", "weighting"):
            for metric in data.METRICS:
                if (metric == "residual" and level != "l1_equal") or (level == "weighting" and metric != "cope"):
                    continue
                entries, cortex = [], []
                for r in visits:
                    v = measurement(r, region, metric, level)
                    if v is None:
                        continue
                    if level == "weighting":
                        simple = measurement(r, region, metric, "l1_equal")
                        if not r["fixed"] or simple is None:
                            continue
                        v = v - simple
                    entries.append((r["subject"], v))
                    if metric == "cope" and level == "selected" and region != "cortex":
                        ref = measurement(r, "cortex")
                        if ref is not None:
                            cortex.append((r["subject"], np.stack((v, ref))))
                people, matched = average(entries), average(cortex)
                for contrast, (a, b) in pairs.items():
                    row = dict(**measure, contrast=contrast, region=region, level=level,
                               metric=metric, visits=len(entries), n=len(people))
                    if len(people) >= MIN_N:
                        x, y = people[:, b], people[:, a]
                        row.update(reference_mean=float(x.mean()), test_mean=float(y.mean()),
                                   change=float((y - x).mean()))
                    if len(matched) >= MIN_N:
                        diffs = matched[:, :, a] - matched[:, :, b]
                        diff = diffs[:, 0] - diffs[:, 1]
                        row.update(common_n=len(diff), region_change=float(diffs[:, 0].mean()),
                                   cortical_change=float(diffs[:, 1].mean()),
                                   excess_change=float(diff.mean()))
                    out.append(row)


def temporal(measure, visits, out):
    groups = defaultdict(list)
    for r in visits:
        for run in r["temporal"]:
            for pipe, metrics in run.items():
                for key, value in metrics.items():
                    groups[pipe, key].append((r["subject"], value))
    for (pipe, key), items in sorted(groups.items()):
        values = np.array([x[1] for x in items])
        if len(set(x[0] for x in items)) >= MIN_N:
            lo, med, hi = np.quantile(values, [.25, .5, .75])
            out.append(dict(**measure, pipeline=pipe, diagnostic=key, runs=len(items),
                            n=len(set(x[0] for x in items)), q25=float(lo), median=float(med),
                            q75=float(hi), median_absolute=float(np.median(abs(values)))))


def coverage(sample, records, prior, counts):
    rows = []
    for task in [*TASKS, "any", "all"]:
        def subset(source):
            result = {}
            for key, entries in source.items():
                if task in ("any", "all", key):
                    for r in entries:
                        result[r["subject"], r["session"], key] = tuple(r["members"])
            if task == "all":
                complete = set.intersection(*({k[:2] for k in result if k[2] == t} for t in TASKS))
                result = {k: v for k, v in result.items() if k[:2] in complete}
            return result
        items, reference = subset(records), subset(prior)
        rows.append(dict(sample=sample, measure=task, n=len({k[0] for k in items}),
                         visits=len({k[:2] for k in items}), sets=len(items), runs=sum(map(len, items.values())),
                         l2_visits=sum(len(m) > 1 for m in items.values()),
                         retained_sets=len(items.keys() & reference.keys()),
                         missing_sets=len(reference.keys() - items.keys()),
                         different_runs=sum(items[k] != reference[k] for k in items.keys() & reference.keys()),
                         extra_sets=len(items.keys() - reference.keys()),
                         eligible_runs=counts["eligible"] if task == "any" else None,
                         ineligible_runs=counts["ineligible"] if task == "any" else None,
                         unavailable_l2=counts.get("unavailable_parent_l2", 0) if task == "any" else None))
    return rows


def summarize(sample, records, prior, counts, *, unchanged=None):
    tables = defaultdict(list)
    tables["coverage"] = coverage(sample, records, prior, counts)
    pairs = data.OLD if sample == "original" else data.OLD | data.NEW
    changes = defaultdict(dict)
    for ti, task in enumerate(TASKS):
        measure = dict(sample=sample, measure=task)
        seed = group.SEED + ti
        visits = records[task]
        valid = [r for r in visits if "nacc" in r["regions"]]
        require(len(valid) >= MIN_N, "Insufficient NAcc coverage")
        values = np.array([measurement(r) for r in valid])
        for pair, (a, b) in pairs.items():
            for r, y in zip(valid, values[:, a] - values[:, b]):
                changes[pair, task][r["subject"], r["session"]] = y
        if unchanged and task in unchanged:
            # Keep matched estimates for untouched tasks, but recompute the joint
            # Holm families and cross-task intersections after a scoped exclusion.
            for name in ("effects", "age", "curves", "regional", "temporal", "stability"):
                tables[name].extend(dict(r) for r in unchanged[task].get(name, [])
                                    if r["sample"] == sample and r["measure"] == task)
            require(sum(r["measure"] == task for r in tables["effects"]) == len(pairs),
                    "Incomplete unchanged task estimates")
            continue
        precision(measure, visits, pairs, tables["regional"])
        temporal(measure, visits, tables["temporal"])
        def age(key, model, entries):
            result, fitted = regress(entries, adjusted=model == "adjusted")
            if model != "adjusted":
                ref = follow.moderation([(r["subject"], r["session"], r["age"], y, r["fixed"])
                                         for r, y in entries])
                if "slope" in ref:
                    require(result["n"] < MIN_N or all(math.isclose(ref[k], result[f], rel_tol=1e-7, abs_tol=1e-9)
                            for k, f in (("slope", "slope"), ("se", "hc3_se"), ("p", "p"))),
                            "Age regression failed independent check")
            tables["age"].append(dict(**key, model=model, **result, omitted=len(valid)-result["visits"]))
            if model in ("signed", "pipeline", "absolute"):
                for point in curve(fitted):
                    tables["curves"].append(dict(**key, model=model, **point))
        for i in range(values.shape[1]):
            age(dict(**measure, contrast=f"P{i}"), "pipeline", list(zip(valid, values[:, i])))
        for pair, (a, b) in pairs.items():
            key = dict(**measure, contrast=pair)
            paired = [(r["subject"], np.array(r["regions"]["nacc"]["cope"])[:, [b, a]],
                       r["regions"]["nacc"]["coverage"], r["fixed"]) for r in valid]
            s = group.statistics(paired, seed)
            require(s["n"] >= MIN_N and s.get("dz") is not None, "Insufficient paired variation")
            effect = dict(**key, eligible=len(visits), n=s["n"], visits=s["visits"], l2_visits=s["l2_visits"],
                          reference_mean=s["p0"], test_mean=s["p1"], change=s["delta"], sd_change=s["sd_delta"],
                          lower=s["lower"], upper=s["upper"], p=s["p"], dz=s["dz"],
                          left_change=s["left"], right_change=s["right"])
            sides = group.participant_means(paired)
            for i, name in enumerate(("left", "right")):
                effect[name + "_ref"], effect[name + "_test"] = map(float, sides[:, i, :].mean(0))
            for label, field in (("full", "complete_mask"), ("l2", "fixed_only")):
                effect[label + "_n"] = s[field]["n"]
                if s[field]["n"] >= MIN_N:
                    effect[label + "_change"] = s[field]["delta"]
            tables["effects"].append(effect)
            xy = average((r["subject"], row[[b, a]]) for r, row in zip(valid, values))
            d = xy[:, 1] - xy[:, 0]
            stable = dict(**key, **stability(xy, seed))
            for label, vec in (("signed", d), ("absolute", abs(d))):
                for pct, z in zip((10, 25, 50, 75, 90), np.percentile(vec, [10, 25, 50, 75, 90])):
                    stable[label + str(pct)] = float(z)
            stable["mean_absolute"] = float(abs(d).mean())
            tables["stability"].append(stable)
            entries = list(zip(valid, values[:, a] - values[:, b]))
            for model in ("signed", "baseline", "l2", "adjusted", "absolute"):
                age(key, model, [(r, abs(y) if model == "absolute" else y) for r, y in entries
                    if (model != "baseline" or r["session"] == "ses-01") and (model != "l2" or r["fixed"])])
    for pair in pairs:
        for a, b in combinations(TASKS, 2):
            x, y = (changes[pair, t] for t in (a, b))
            both = sorted(x.keys() & y.keys())
            xy = average((k[0], (x[k], y[k])) for k in both)
            tables["cross_task"].append(dict(sample=sample, measure=a, other=b, contrast=pair,
                                            visits=len(both), **stability(xy, group.SEED)))
    multiplicity(tables)
    review(tables)
    return dict(tables)


def review(tables):
    """Numerical review gate uses no direction, p-value or effect-size criterion."""
    for r in tables["effects"]:
        def same(x, y):
            return math.isclose(x, y, abs_tol=1e-7, rel_tol=1e-8)
        keys = ("sample", "measure", "contrast")
        def match(t):
            return all(t[k] == r[k] for k in keys)
        check = next(t for t in tables["regional"] if match(t) and
                     (t["region"], t["level"], t["metric"]) == ("nacc", "selected", "cope"))
        require(check["n"] == r["n"] and same(check["change"], r["change"])
                and same(r["test_mean"] - r["reference_mean"], r["change"])
                and same(r["change"] / r["sd_change"], r["dz"])
                and same((r["left_change"] + r["right_change"]) / 2, r["change"]),
                "Paired estimate failed independent ROI review")
        a, b = r["contrast"].split("-")
        age = {t["contrast"]: t for t in tables["age"] if t["measure"] == r["measure"]
               and t["sample"] == r["sample"] and t["model"] in ("pipeline", "signed")}
        if all("slope" in age[x] for x in (a, b, r["contrast"])):
            require(same(age[a]["slope"] - age[b]["slope"], age[r["contrast"]]["slope"]),
                    "Pipeline and paired age slopes disagree")


def verify_prior(tables, base):
    """Reproduce the released P2 estimates and P1 primary effects on the original sample."""
    from common import sha
    from records import GROUP_SHA256
    require(sha(base / "p01-group.html") == GROUP_SHA256, "Unknown P01 report")
    for name in ("effects", "age"):
        source = base / "p2-nacc" / (name + ".tsv")
        with source.open(newline="") as f:
            old = list(csv.DictReader(f, delimiter="\t"))
        require(len(old) == 6, "Missing historical results")
        for row in old:
            current = {x.get("model"): x for x in tables[name] if x["sample"] == "original"
                       and x["measure"] == row["measure"] and x["contrast"] == row["contrast"]}
            main = current.get("signed", current.get(None))
            mapping = dict(holm3="holm_measure", holm6="holm_family", p2_mean="test_mean", missing_age_visits="omitted")
            for field, value in row.items():
                if field in ("measure", "contrast"):
                    continue
                if name == "age" and field.startswith(("baseline_", "l2_")):
                    model, key = field.split("_", 1)
                    estimate = current[model][key]
                else:
                    estimate = main[mapping.get(field, field)]
                require(math.isclose(float(value), estimate, abs_tol=1e-8, rel_tol=1e-8),
                        f"Original {name} estimate changed for {field}")
    for r in tables["effects"]:
        if r["sample"] == "original" and r["contrast"] == "P1-P0":
            expected = {"combineddoors": (-.438185, .84437), "sharedreward": (-8.74043, .37788),
                        "trust": (.676356, .86916)}
            delta, p = expected[r["measure"]]
            require(abs(r["change"]-delta) < .00001 and abs(r["p"]-p) < 1e-8, "P1 primary result changed")
