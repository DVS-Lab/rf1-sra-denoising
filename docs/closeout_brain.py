"""Check the completed two-sided family. Original volumes are immutable and never scheduled here."""
from __future__ import annotations

import csv
from pathlib import Path
import tempfile
import zipfile

import numpy as np

import common as c
import closeout_data as data
import closeout_shift as shift
import collect_randomise as collector
import randomise_group as rg
import randomise_stats as stats
import p01_group as group
from p01_group import require


def original(folder):
    root = folder.parent / f"randomise-p012-{folder.name}-7c0f8465a273"
    method = c.read(root / "method.json")
    require(method["plan"] == folder.name and method["seal"] == c.read(folder / "seal.json")
            and method["handoff"] == c.sha(folder / "latest-handoff.json")
            and root.name.endswith(c.digest(method)[:12]) and method["revision"] == collector.REVISION
            and method["extent_t"] == stats.THRESHOLD and method["assignments"] == stats.permutations()
            and method["pairs"] == {k: list(v) for k, v in data.OLD.items()},
            "Wrong original permutation run")
    return root


def verify_tables(root, analysis, name, atlas, rois, prior=None):
    results = root / "results"
    require(name == "original", "Only the completed original family is authorized")
    meta, names = collector.verify(results)
    summary, clusters = collector.validate(results, meta)
    require(meta["atlas"] == atlas, "Atlas or labels changed since randomise")
    tests, hits = [], []
    for task, pair, n, visits, search, largest, p, p9, n1, n9, overlap, _ in summary:
        directory = analysis / task
        item = rg.cached(directory)
        require(n == item["people"] and visits == item["visits"], "Permutation sample changed")
        inputs = root / "inputs" / task
        require(rg.cached(inputs) == meta["measures"][task], "Changed participant stack")
        mask = stats.image(inputs / "mask.nii.gz") > 0
        coverage = stats.image(directory / "coverage.nii.gz")
        require(np.array_equal(coverage, stats.image(inputs / "coverage.nii.gz"))
                and np.all(coverage[mask] == n) and mask.sum() == search, "Wrong search coverage")
        target = results / f"{task}_{pair}"
        t = stats.image(target / "t.nii.gz")
        extent = stats.image(target / "signed_extent.nii.gz")
        null = np.loadtxt(target / "max_extent.txt")
        ps = stats.probabilities(null, abs(extent))
        # Validate map direction against independently extracted group means.
        delta = stats.image(directory / (pair + ".nii.gz"))
        require(not t[~mask].any() and not extent[~mask].any()
                and not np.any((t * delta < 0) & (abs(t) > 1e-4))
                and np.allclose(1-ps, stats.image(target / "corrp_pair.nii.gz"), atol=1e-6)
                and np.allclose(1-np.minimum(1., 9*ps), stats.image(target / "corrp_nine.nii.gz"), atol=1e-6)
                and np.array_equal(t*(ps <= .05), stats.image(target / "t_pair05.nii.gz"))
                and np.array_equal(t*(ps*9 <= .05), stats.image(target / "t_nine05.nii.gz")),
                "Wrong sign or spatial correction")
        rows = [r for r in stats.clusters(t, extent.astype(int), ps, rois["nacc"]) if r["p_pair"] <= .05]
        found = sorted((r[2:] for r in clusters if r[:2] == (task, pair)))
        require(found == sorted((r["voxels"], r["p_pair"], r["p_nine"], r["peak_t"],
                r["x_mm"], r["y_mm"], r["z_mm"], f'{r["nacc_left"]}/{r["nacc_right"]}') for r in rows),
                "Cluster table differs from signed map")
        for r in rows:
            hits.append(dict(sample=name, measure=task, contrast=pair, **r, search=search,
                             percent=100*r["voxels"]/search))
        left, right = map(int, overlap.split("/"))
        tests.append(dict(sample=name, measure=task, contrast=pair, n=n, visits=visits, search=search,
                          nacc_left=left, nacc_right=right, largest=largest, min_pair=p,
                          min_nine=p9, hits_pair=n1, hits_nine=n9))
    if prior is not None:
        def released(file):
            with (prior / file).open(newline="") as f:
                return list(csv.DictReader(f, delimiter="\t"))
        previous = released("clusters.tsv")
        columns = ["voxels", "p_pair", "p_nine", "peak_t", "x_mm", "y_mm", "z_mm", "nacc_left", "nacc_right"]
        def key(row):
            return (row["measure"], row["contrast"], *(float(row[k]) for k in columns))
        require(sorted(map(key, previous)) == sorted(map(key, hits)), "Original cluster release mismatch")
        old = released("comparisons.tsv")
        require(len(old) == len(tests) == 9, "Original comparison count changed")
        for r in old:
            t = next(x for x in tests if (r["measure"], r["contrast"]) == (x["measure"], x["contrast"]))
            for a, b in zip("people visits mask_voxels largest min_p_pair min_p_nine clusters_pair05 clusters_nine05".split(),
                            "n visits search largest min_pair min_nine hits_pair hits_nine".split()):
                require(float(r[a]) == t[b], "Original summary changed")
    return dict(brain=tests, clusters=hits)


def archive(target, analyses, runs):
    """Never collect a directory recursively. Restrict transfer to named 3D group volumes."""
    checksum = target.with_suffix(".sha256")
    if target.is_file() and checksum.is_file() and checksum.read_text() == c.sha(target)+"  "+target.name+"\n":
        return
    volumes = {}
    for name, analysis in analyses.items():
        pairs = data.OLD if name == "original" else data.NEW
        means = ["P0", "P1", "P2", *data.OLD]
        if name == "four":
            means += ["P3", *data.NEW]
        for task in group.TASKS:
            for key in [*means, "coverage"]:
                volumes[f"{name}/{task}/{key}.nii.gz"] = analysis / task / (key + ".nii.gz")
            if name not in runs:
                continue
            for key in (*shift.DIAGNOSTICS, "fixed_support"):
                volumes[f"{name}/{task}/{key}.nii.gz"] = analysis / task / (key + ".nii.gz")
            run = runs[name]
            volumes[f"{name}/{task}/search.nii.gz"] = run / "inputs" / task / "mask.nii.gz"
            for pair in pairs:
                root = run / "results" / f"{task}_{pair}"
                for key in collector.MAPS:
                    volumes[f"{name}/{task}/{pair}/{key}.nii.gz"] = root / (key + ".nii.gz")
    sums = {}
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        partial = Path(tmp) / "group.zip"
        with zipfile.ZipFile(partial, "w") as z:
            for name, path in sorted(volumes.items()):
                stats.image(path)
                sums[name] = c.sha(path)
                z.write(path, name)
            z.writestr("SHA256SUMS", "".join(v + "  " + k + "\n" for k, v in sums.items()))
        import hashlib
        with zipfile.ZipFile(partial) as z:
            require(set(z.namelist()) == set(sums) | {"SHA256SUMS"} and z.testzip() is None and
                    all(hashlib.sha256(z.read(k)).hexdigest() == v for k, v in sums.items()), "Archive mismatch")
        partial.replace(target)
    checksum.write_text(c.sha(target) + "  " + target.name + "\n")
