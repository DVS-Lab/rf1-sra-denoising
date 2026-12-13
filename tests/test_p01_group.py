"""Paired group summaries and privacy checks on synthetic cohorts only."""
import os
from pathlib import Path
import sys

import nibabel as nib
import numpy as np
import pytest

import common
import jobs
import membership
import models
import spatial

sys.path.append(str(Path(__file__).resolve().parents[1] / "docs"))
import p01_group as group


def test_sign_flips_holm_and_zero_change():
    rng = np.random.default_rng(4)
    assert group.sign_p(np.array([1., 1., 1.]), rng) == .25
    assert group.sign_p(np.zeros(6), rng) == 1.
    assert group.sign_p(np.ones(25), rng, draws=99) == .01
    results = {"a": {"p": .024}, "b": {"p": .001}, "c": {"p": .03}}
    group.adjust(results)
    assert [r["holm"] for r in results.values()] == pytest.approx([.048, .003, .048])
    results = {"a": {"p": .003}, "b": {}, "c": {}}
    group.adjust(results)
    assert results["a"]["holm"] == pytest.approx(.009)
    assert "holm" not in results["b"]
    s = group.statistics([(k, np.zeros((2, 2)), 1., False) for k in ("a", "b")], 7)
    assert s["dz"] is None and s["p"] == 1 and s["fixed_only"]["delta"] is None


def test_hemi_coverage_and_subject_weighting():
    rois = np.array([[True] * 5 + [False] * 10, [False] * 5 + [True] * 10])
    mask = np.ones(15, bool)
    mask[0] = False
    values = np.array([[2.] * 5 + [6.] * 10, [1.] * 5 + [3.] * 10])
    values[:, 0] = np.nan
    sides, fraction = group.region(values, mask, rois)
    assert fraction == .8
    np.testing.assert_equal(sides, [[2., 1.], [6., 3.]])
    mask[1] = False
    assert group.region(values, mask, rois) is None
    visits = [("a", sides, fraction, False), ("a", 3 * sides, 1., True), ("b", sides, 1., True)]
    result = group.statistics(visits, 7)
    assert (result["n"], result["visits"], result["l2_visits"]) == (2, 3, 2)
    assert (result["p0"], result["p1"], result["delta"]) == (6., 3., -3.)
    assert (result["lower"], result["upper"]) == (-4., -2.)
    assert result["complete_mask"] == result["fixed_only"] == dict(n=2, delta=-4.)
    assert result["dz"] == pytest.approx(-3 / np.sqrt(2))


def test_group_map_uses_paired_visit_coverage(monkeypatch):
    monkeypatch.setattr(group, "GRID", (3,))
    stats = group.Maps()
    stats.add(np.array([[6., 0., 2.], [10., 0., 2.]]), np.array([2, 0, 1]))
    stats.add(np.array([[4., 5., 5.], [10., 4., 5.]]), np.array([1, 1, 1]))
    maps = stats.finish()
    np.testing.assert_equal(maps["count"], [2, 1, 2])
    np.testing.assert_equal(maps["support"], [1, 0, 1])
    np.testing.assert_equal(maps["P1_minus_P0"], [4, 0, 0])
    np.testing.assert_allclose(maps["paired_t"], [2, 0, 0])
    np.testing.assert_equal(maps["t_support"], [1, 0, 0])


def synthetic(root, masks):
    """Real seals, distinct paths, repeated visits, single L1 and fixed effects."""
    pipelines = common.PIPES[:2]
    plan = dict(id="b" * 16, revision="a" * 40, roots={"output": str(root / "products")},
                code=common.code_state(), tools={"tools": {k: {} for k in spatial.TOOLS}}, rows=[])
    work = root / "work"
    folder = work / plan["id"]
    run = folder / "runs/1"
    status, l1, matched = {}, {}, []
    mask = np.ones(group.GRID, dtype="uint8")

    def fit(job, shift=0.):
        result = {}
        paths = []
        if job.stage != "smoothing":
            fixed = job.stage == "l2"
            index = models.primary(job.row["reward_measure"] if fixed else job.row["task"])["index"]
            if fixed:
                result["source_cope"] = index
            directory = job.output / f"cope{index}.feat" if fixed else job.output
            (directory / "stats").mkdir(parents=True)
            result.update(mask_sha256=models._hash(mask > 0), mean_func_sha256="mean", task_design_sha256="same")
            for field in ("mask", "cope", "zstat", "varcope"):
                path = directory / ("mask.nii.gz" if field == "mask" else f"stats/{field}{1 if fixed else index}.nii.gz")
                values = np.ones(group.GRID, dtype="float32")
                if field == "cope":
                    values *= 2
                    if job.pipeline == pipelines[1]:
                        values[masks.any(axis=0)] += shift
                nib.save(nib.Nifti1Image(values, group.AFFINE), path)
                paths.append(path)
                result[field + "_path"] = str(path)
        marker = dict(job.identity, marker=str(job.marker), result=result, products=common.freeze(paths),
                      parents=[m["marker"] for m in job.parents], plan=plan["id"], revision=plan["revision"])
        marker["seal"] = common.digest(marker)
        common.write(job.marker, marker)
        status[job.key] = dict(status="complete", marker=str(job.marker), stage=job.stage)
        return marker

    for subject, visit, shift in [("sub-alpha", "1", 1.), ("sub-alpha", "2", 3.), ("sub-beta", "1", -4.)]:
        for task in common.TASKS:
            r = dict(subject=subject, session="ses-" + visit, task=task, run="1", eligible=list(pipelines),
                     candidate={"source": {}, "status": "reuse"}, prepared={})
            r["id"] = common.rid(r)
            plan["rows"].append(r)
            parent = fit(jobs.smooth_job(plan, r))
            for p in pipelines:
                l1[r["id"], p] = fit(jobs.l1_job(plan, r, p, parent), shift)
    for rows in membership.partition(plan["rows"]).values():
        for e in membership.sets(rows, l1)[0]:
            first = rows[0]
            shift = -4. if first["subject"] == "sub-beta" else 2. * int(first["session"][-1]) - 1.
            marker = fit(jobs.l2_job(plan, e, l1), shift) if e["analysis_level"] == "L2" else l1[e["members"][0], e["pipeline"]]
            matched.append(dict(e, marker=marker["marker"], completion_status="validated"))
    counts = dict(p01=len(matched) // 2)
    common.write(work / "current.json", dict(plan=plan["id"]))
    common.write(folder / "seal.json", dict(sha256=common.digest(plan)))
    common.write(folder / "plan.json", plan)
    common.write(folder / "progress.json", dict(completed=len(status), active={}, ready={}, pilot=False, failures=0, review=0))
    common.write(folder / "latest.json", dict(stage="full", result="passed", revision=plan["revision"], counts=counts))
    common.write(folder / "latest-handoff.json", dict(complete=True, directory=str(run), plan=plan["id"]))
    common.write(run / "summary.json", dict(aggregate=counts))
    common.write(run / "status.json", status)
    common.table(run / "p01-reward.tsv", matched)
    return folder


def test_end_to_end_group(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(group, "GRID", (5, 4, 3))
    masks = np.zeros((2, *group.GRID), dtype=bool)
    masks[0, 1, :, :] = masks[1, 3, :, :] = True
    monkeypatch.setattr(group, "atlas", lambda _: (masks, dict(voxels=[12, 12])))
    monkeypatch.setattr(common, "WORK", tmp_path / "work")
    monkeypatch.setattr(common, "code_state", lambda: {"code": "unchanged"})
    monkeypatch.setenv("FSLDIR", str(tmp_path))
    folder = synthetic(tmp_path, masks)
    group.run(common.PROJECT, 2)
    output, = common.WORK.glob("p01-group-*")
    result = common.read(output / "summary.json")
    html = (output / "report.html").read_text()
    assert html.count("data:image/png;base64,") == 9
    assert result["method"]["status"] == "completed handoff"
    for task, row in result["results"].items():
        assert (row["n"], row["visits"], row["delta"]) == (2, 3, -1.)
        assert row["l2_visits"] == (3 if task == "combineddoors" else 0)
        image = nib.load(output / f"{task}_P1_minus_P0.nii.gz")
        np.testing.assert_equal(image.get_fdata(), -masks.any(axis=0).astype(float))
    for name in ("sub-alpha", "sub-beta", "ses-1"):
        assert name not in html + str(result) + (output / "summary.txt").read_text()
    assert "sub-alpha" not in capsys.readouterr().out
    p = folder / "latest.json"
    common.write(p, {**common.read(p), "stage": "pilot"})
    group.run(common.PROJECT, 1)
    assert any("provisional" in common.read(p)["method"]["status"] for p in common.WORK.glob("p01-group-*/summary.json"))
    path = next((tmp_path / "products").rglob("cope1.nii.gz"))
    path.write_bytes(b"changed")
    with pytest.raises(ValueError, match="Changed"):
        group.run(common.PROJECT, 2)


def test_installed_harvard_oxford_if_available():
    fsl = Path(os.environ.get("FSLDIR", "/not-installed"))
    if not (fsl / "data/atlases/HarvardOxford-Subcortical.xml").is_file():
        pytest.skip("Installed atlas optional for portable testing")
    masks, info = group.atlas(fsl)
    assert info["labels"] == {"Left": 11, "Right": 21}
    assert not (masks[0] & masks[1]).any() and min(info["voxels"]) > 10
