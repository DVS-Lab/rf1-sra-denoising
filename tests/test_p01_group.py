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


def synthetic(root, masks, *, with_p2=False):
    """Real seals, distinct paths, repeated visits, single L1 and fixed effects."""
    pipelines = common.PIPES[:3 if with_p2 else 2]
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
                    elif job.pipeline == common.PIPES[2]:
                        values[masks.any(axis=0)] += 5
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
                     candidate={"source": {}, "status": "reuse"}, prepared={}, visit_age=20 + int(visit))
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
            if "p01" in e["scopes"]:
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

def test_age_and_membership_rules():
    import p01_followup as follow
    first = dict(session="ses-01", baseline_age=30)
    second = dict(first, session="ses-02")
    assert follow.scan_age({"a": first}, ["a"]) == 30
    assert follow.scan_age({"a": second}, ["a"]) is None
    with pytest.raises(ValueError):
        follow.scan_age({"a": first, "b": dict(first, visit_age=29)}, ["a", "b"])
    observations = [("a", "ses-01", 18, 4., True), ("a", "ses-02", 22, 6., False),
                    ("b", "ses-01", 30, 3., True), ("c", "ses-01", 40, 0., True),
                    ("d", "ses-01", 50, 2., True), ("d", "ses-02", None, 25., True)]
    r = follow.moderation(observations)
    assert r["n"] == 4 and r["visits"] == 5
    assert r["slope"] == pytest.approx(-1.2)
    # The first participant is 18 at baseline and averages 20 across visits.
    assert follow.moderation(observations, baseline=True)["slope"] == pytest.approx(-4.85 / 5.63)
    assert follow.moderation(observations, fixed_only=True)["slope"] == pytest.approx(-4.85 / 5.63)
    assert "slope" not in follow.moderation([(str(i), "", 20, i, True) for i in range(6)])
    members = ["a", "b"]
    pair = {p: dict(members=members, membership="id") for p in common.PIPES[:2]}
    rows = {m: dict(eligible=common.PIPES) for m in members}
    assert follow.add_p2(pair, {"l2-P2-other": {}}, rows) == pair
    assert len(follow.add_p2(pair, {"l2-P2-id": {}}, rows)) == 3


def test_followup_preserves_original(tmp_path, monkeypatch, capsys):
    import p01_followup as follow
    monkeypatch.setattr(group, "GRID", (5, 4, 3))
    masks = np.zeros((2, *group.GRID), dtype=bool)
    masks[0, 1, :, :] = masks[1, 3, :, :] = True
    monkeypatch.setattr(group, "atlas", lambda _: (masks, dict(voxels=[12, 12])))
    monkeypatch.setattr(common, "WORK", tmp_path / "work")
    monkeypatch.setattr(common, "code_state", lambda: {"code": "unchanged"})
    monkeypatch.setenv("FSLDIR", str(tmp_path))
    synthetic(tmp_path, masks, with_p2=True)
    group.run(common.PROJECT, 2)
    original, = common.WORK.glob("p01-group-*")
    original_file = original / "report.html"
    verify = follow.verify_original
    template = original_file.read_text()
    large = {k: {"n": 300, "map_n": 301} for k in group.TASKS}
    with pytest.raises(ValueError):
        verify(original_file, template, {k: {"n": 2, "map_n": 2} for k in group.TASKS})
    with pytest.raises(ValueError):
        verify(original_file, template + "extra content", large)
    monkeypatch.setattr(follow, "verify_original", lambda path, html, results: verify(path, html, large))
    follow.run(common.PROJECT, original, 2, False)
    assert "Exact match" in capsys.readouterr().out
    output, = common.WORK.glob("age-p012-*")
    html = (output / "compare.html").read_text()
    for person in ("sub-alpha", "sub-beta"):
        assert person not in html + (output / "age.txt").read_text()
    for task in group.TASKS:
        for contrast, delta in [("P2_minus_P0", 5.), ("P2_minus_P1", 6.), ("P1_minus_P0", -1.)]:
            data = nib.load(output / f"{task}_{contrast}.nii.gz").get_fdata()
            np.testing.assert_equal(data, delta * masks.any(axis=0))
    assert original_file.read_text() == template


def test_isolated_report_publish(tmp_path):
    import subprocess
    import p01_followup as follow
    root = tmp_path / "local"
    remote = tmp_path / "remote"
    (root / "work").mkdir(parents=True)
    def git(*args):
        return subprocess.check_output(["git", "-C", str(root), *args], text=True).strip()
    git("init", "--quiet", "-b", "main")
    git("config", "user.name", "Synthetic Test")
    git("config", "user.email", "test@example.org")
    git("init", "--quiet", "--bare", str(remote))
    git("remote", "add", "origin", str(remote))
    git("commit", "--quiet", "--allow-empty", "-m", "fixture")
    git("push", "-q", "origin", "main")
    (root / "keep-local").write_text("private")
    git("add", "keep-local")
    local = git("rev-parse", "HEAD")
    with pytest.raises(ValueError):
        follow.publish(root, b"fixture")
    new = follow.append_report(root, b"fixture")
    assert git("diff", "--name-only", local, new) == follow.TARGET
    assert git("rev-parse", "HEAD") == local and git("diff", "--cached", "--name-only") == "keep-local"
    assert follow.append_report(root, b"fixture") == new
    with pytest.raises(ValueError):
        follow.append_report(root, b"replacement")
