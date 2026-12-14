"""Private Trust sensitivity analysis on the two reviewed low-coverage acquisitions."""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

import numpy as np

import closeout
import closeout_data as data
import closeout_p3 as p3
import closeout_report
import closeout_stats as stats
import common as c
import inventory
import models
import p01_group as group
from p01_group import require
import randomise_group as rg


# Pin the entire upstream QC release, never individual identifiers or their hashes.
QC_SHA = "e2adf0c556dc5d32f2622cb1a06c7f9adce5f11e84bec3080001eb3035c8dab5"
QC_REV = "53c2bf2f02b1e5dee693b44d4f40d594e47cb311"


def reviewed(rows):
    trust = [r for r in rows if r["task"] == "trust"]
    by_key = inventory.indexed(trust, inventory.key)
    candidates = {}
    for key, row in by_key.items():
        pct = inventory.number(row["brain_coverage_pct"])
        require(pct is not None and 0 <= pct <= 100, "Invalid Trust coverage")
        if pct < 95:
            candidates[key] = pct
    require(len(candidates) == 2 and len({k[:2] for k in candidates}) == 1
            and max(candidates.values()) < 85, "Unexpected Trust review set")
    return candidates


def targets(plan):
    upstream = Path(plan["roots"]["upstream"])
    path = upstream/"qc/run_qc.tsv"
    raw = path.read_bytes() if path.is_file() else b""
    if hashlib.sha256(raw).hexdigest() != QC_SHA:
        raw = subprocess.check_output(["git", "-C", str(upstream), "show", QC_REV+":qc/run_qc.tsv"])
    require(hashlib.sha256(raw).hexdigest() == QC_SHA, "Unexpected QC release")
    candidates = reviewed(csv.DictReader(io.StringIO(raw.decode("utf-8-sig")), delimiter="\t"))
    excluded = set()
    for r in plan["rows"]:
        key = inventory.key(r)
        if key in candidates:
            if r["eligible"]:
                require(r["coverage"] == candidates[key], "Frozen and reviewed coverage disagree")
            excluded.add(r["id"])
    return excluded


def select(items, visits, excluded):
    """The frozen Trust samples have one visit per person, with one or two runs."""
    require(len({r["subject"] for r in visits}) == len(visits), "Expected unique Trust participants")
    keep, removed = [], []
    for item, record in zip(items, visits, strict=True):
        members = set(record["members"])
        require(item[:2] == (record["subject"], record["session"]) and members and
                all(e["members"] == record["members"] for e in item[3].values()),
                "Changed matched Trust membership")
        if members & excluded:
            require(members <= excluded, "Cannot reuse a fixed effect containing a retained run")
            removed.append(record)
        else:
            keep.append(record)
    require(len(removed) <= 1 and len(keep) >= stats.MIN_N, "Unexpected Trust sample")
    return keep, removed


def selected_images(cohort, item, sources):
    """Only read the common mask and the selected Trust COPEs. Check both receipts."""
    _, _, markers = cohort.resolve(item)
    files = {}
    for marker in markers:
        for field in ("cope_path", "mask_path"):
            name = marker["result"][field]
            files[name] = marker["products"][name]
            require(files[name] == sources.get(name), "Product outside the saved Trust extraction")
    c.verify(files)
    info = markers[0]["result"]
    mask = data.image(info["mask_path"]) > 0
    require(models._hash(mask) == info["mask_sha256"], "Changed Trust mask")
    values = np.stack([data.image(m["result"]["cope_path"]) for m in markers])
    require(np.isfinite(values[:, mask]).all(), "Invalid Trust estimate")
    c.verify(files)
    return mask, np.where(mask, values, 0.)


def rebuild(cohort, prior, out, removed):
    """Reconstruct means where the original complete-case map was zeroed out."""
    items = cohort.groups["trust"]
    n = len(items)
    old = data.image(prior/"coverage.nii.gz")
    pairs = data.OLD if cohort.name == "original" else data.OLD | data.NEW
    if not removed:
        for key in ["coverage", *[p[:2] for p in cohort.pipes], *pairs]:
            name = key+".nii.gz"
            shutil.copyfile(prior/name, out/name)
        return old == n, old == n
    sources = c.read(prior/"sources.json")
    discard = {r["subject"] for r in removed}
    count = np.zeros(group.GRID, dtype=int)
    sums = np.zeros((len(cohort.pipes), *group.GRID), dtype=float)
    omitted = None
    def reader(item):
        return selected_images(cohort, item, sources)
    for i, (item, (mask, values)) in enumerate(group.stream(items, reader, 4), 1):
        if item[0] in discard:
            omitted = mask, values
        else:
            count += mask
            sums += values
        if i % 50 == 0 or i == n:
            rg.log(cohort.name, "Trust images", i, "of", n)
    require(omitted is not None and np.array_equal(count + omitted[0], old),
            "Original Trust coverage does not reproduce")
    before, after = old == n, count == n-1
    require(np.all(after[before]) and before.any(), "Unexpected coverage loss")
    group.save_image(out/"coverage.nii.gz", count)
    for i, pipe in enumerate(cohort.pipes):
        name = pipe[:2]+".nii.gz"
        restored = (sums[i]+omitted[1][i])/n
        require(np.allclose(restored[before], data.image(prior/name)[before], atol=1e-5, rtol=1e-6),
                "Original Trust mean does not reproduce")
        sums[i, ~after] = 0
        sums[i] /= n-1
        group.save_image(out/name, sums[i])
    for pair, (a, b) in pairs.items():
        group.save_image(out/(pair+".nii.gz"), sums[a]-sums[b])
    return before, after


def compare(old, updated):
    """Before and after estimates stay private, including the paired mean changes."""
    rows = []
    for table, model in (("effects", "mean"), ("age", "signed"), ("age", "absolute"),
                         ("age", "adjusted")):
        def select_rows(t):
            return {r["contrast"]:r for r in t[table] if r["measure"] == "trust"
                    and r.get("model", "mean") == model}
        prior, current = select_rows(old), select_rows(updated)
        require(prior.keys() == current.keys(), "Incomplete paired sensitivity results")
        field = "change" if table == "effects" else "slope"
        for pair, row in current.items():
            rows.append(dict(model=model, pair=pair, n=row["n"], before=prior[pair].get(field),
                             after=row.get(field), lower=row.get("lower"), upper=row.get("upper"),
                             old_holm=prior[pair].get("holm_family"), holm=row.get("holm_family")))
    return rows


def run_sample(source, root, cohort, original, rois, excluded, revision):
    name = cohort.name
    old = closeout.saved_tables(source, cohort, rois)
    prior = source/name
    records = {t: c.read(prior/t/"visits.json") for t in stats.TASKS}
    records["trust"], removed = select(cohort.groups["trust"], records["trust"], excluded)
    if original is None:
        original = records
    dest = root/name
    key = dict(revision=revision, qc=QC_SHA, input=closeout.analysis_key(cohort, prior),
               reference=c.digest(original["trust"]))
    receipt = rg.cached(dest)
    if receipt is not None:
        require(receipt == key, "Different saved Trust analysis")
    else:
        with tempfile.TemporaryDirectory(dir=root) as tmp:
            out = Path(tmp)/"ready"
            out.mkdir()
            before, after = rebuild(cohort, prior/"trust", out, removed)
            for label, mask in (("before", before), ("after", after)):
                group.save_image(out/(label+".nii.gz"), mask)
            if removed:
                others = {t: old for t in stats.TASKS if t != "trust"}
                updated = stats.summarize(name, records, original, cohort.counts, unchanged=others)
            else:
                updated = old
            for tab in ("effects", "age", "curves", "stability", "cross_task", "regional", "temporal"):
                c.table(out/(tab+".tsv"), updated[tab])
            c.write(out/"comparison.json", compare(old, updated))
            c.table(out/"membership.tsv", [{k:r[k] for k in ("subject", "session", "members", "fixed")}
                                            for r in records["trust"]])
            c.write(out/"visits.json", records["trust"])
            summary = dict(removed_runs=sum(len(r["members"]) for r in removed),
                           removed_visits=len(removed), people=len(records["trust"]),
                           voxels_before=int(before.sum()), voxels_after=int(after.sum()),
                           nacc_before=int((before & rois["nacc"].any(axis=0)).sum()),
                           nacc_after=int((after & rois["nacc"].any(axis=0)).sum()))
            c.write(out/"summary.json", summary)
            rg.commit(out, dest, key)
    print(name, "Trust", c.read(dest/"summary.json"))
    return records


def report(root, fsl, rois):
    dest = root/"report"
    key = {s:c.sha(root/s/"complete.json") for s in ("original", "four")}
    cached = rg.cached(dest)
    if cached is not None:
        require(key == cached, "Report inputs changed")
        return
    arrays = closeout.plate_background(fsl, rois)
    body = ['<!doctype html><meta charset="utf-8"><title>Trust coverage review</title>',
            '<style>'+closeout_report.STYLE+'</style><header><small>RF1–SRA / PRIVATE</small>',
            '<h1>Trust coverage review</h1></header><main>',
            '<p>Only the two reviewed Trust acquisitions were eligible for removal. '
            'All other tasks and the original reports remain unchanged. '
            'The masks show complete participant coverage. No new whole-brain tests were run.</p>',
            '<img src="coverage.png" alt="Trust masks before and after review">']
    def fmt(value):
        return "—" if value is None else f"{value:.4g}"
    for name, label, n in (("original", "Original P0–P2", 3), ("four", "Matched P0–P3", 4)):
        folder = root/name
        for phase in ("before", "after"):
            arrays[name+"_"+phase] = data.image(folder/(phase+".nii.gz")) > 0
        for i in range(n):
            arrays[f"{name}_P{i}"] = data.image(folder/f"P{i}.nii.gz")
        s = c.read(folder/"summary.json")
        body += [f"<h2>{label}</h2><p>Removed {s['removed_runs']} runs from {s['removed_visits']} visits. "
                 f"Retained {s['people']} people. Complete coverage changed from {s['voxels_before']:,} "
                 f"to {s['voxels_after']:,} voxels. Bilateral NAcc coverage changed from "
                 f"{s['nacc_before']} to {s['nacc_after']} of 66 voxels.</p>",
                 "<p>Mean is the paired NAcc COPE difference. Age slopes are per decade for the signed "
                 "difference, the absolute difference and the signed difference adjusted for motion, "
                 "scanner era and sex. Intervals are unadjusted 95% intervals after review. "
                 "Holm correction applies separately to each outcome across all tasks, using the original "
                 "three P1 or six P2 tests, or the 18 four-way tests.</p>",
                 "<table><thead><tr><th>Outcome</th><th>Pair</th><th>N</th><th>Before</th><th>After</th>"
                 "<th>95% interval</th><th>Holm p before</th><th>Holm p after</th></tr></thead><tbody>"]
        for r in c.read(folder/"comparison.json"):
            body.append(f"<tr><td>{r['model']}</td><td>{r['pair']}</td><td>{r['n']}</td>"
                        f"<td>{fmt(r['before'])}</td><td>{fmt(r['after'])}</td>"
                        f"<td>{fmt(r['lower'])} to {fmt(r['upper'])}</td>"
                        f"<td>{fmt(r['old_holm'])}</td><td>{fmt(r['holm'])}</td></tr>")
        body.append("</tbody></table>")
    body.append('<h2>Revised descriptive maps</h2><img src="means.png" alt="Trust mean COPE maps"></main>')
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        bundle, out = Path(tmp)/"trust.npz", Path(tmp)/"ready"
        out.mkdir()
        np.savez(bundle, **arrays)
        subprocess.run([closeout.plot_python(fsl), "-B", str(closeout.PKG/"docs/closeout_plots.py"),
                        "trust-coverage", str(bundle), str(out)], check=True)
        (out/"index.html").write_text("\n".join(body))
        rg.commit(out, dest, key)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", type=Path)
    parser.add_argument("revision")
    args = parser.parse_args()
    os.umask(0o077)
    base, rev = args.base.resolve(strict=True), args.revision
    closeout.verify_source(base, rev)
    folder = p3.current(base)
    runner = base.with_name(base.name+"-p3")
    source = c.safe_child(base/"work", "closeout-"+folder.name+"-"+closeout.REPORT_SOURCE[:12])
    root = c.safe_child(base/"work", "trust-coverage-"+folder.name+"-"+rev[:12])
    with c.lock(root/"lock"):
        fsl = Path(os.environ["FSLDIR"])
        os.environ.update(MPLCONFIGDIR=str(root/"mpl"), MPLBACKEND="Agg")
        rois, _ = data.atlas(fsl)
        cohort = data.Cohort(folder)
        excluded = targets(cohort.original)
        rg.log("Reviewed Trust acquisitions found in the inventory", len(excluded), "of 2")
        original = run_sample(source, root, cohort, None, rois, excluded, rev)
        four = data.Cohort(folder, p3.current(runner))
        run_sample(source, root, four, original, rois, excluded, rev)
        report(root, fsl, rois)
        print("Private Trust sensitivity results", root/"report/index.html")
        print("Complete participant coverage only. No new whole-brain inference.")


if __name__ == "__main__":
    main()
