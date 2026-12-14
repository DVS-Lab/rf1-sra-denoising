"""Synthetic subject data and group products only. Never contact GitHub."""
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "docs"))
import common as c
import closeout
import closeout_data as data
import closeout_shift as shift
import closeout_stats as stats
import closeout_masks as masks
import p01_group as group
import randomise_group as rg
import closeout_p3 as p3
import closeout_release as release
import trust_coverage as trust


def sample(k=3, n=32):
    rng = np.random.default_rng(12)
    tasks = {}
    for task in group.TASKS:
        visits = []
        for i in range(n):
            v = rng.normal(25, 18, size=(2, 1)) + rng.normal(0, 2, size=(2, k))
            v[:, 2] -= 4 + i / n
            r = {key: dict(coverage=1., **{m: (v * .9 if key == "cortex" else v).tolist()
                                           for m in data.METRICS}) for key in data.REGIONS}
            temp = {f"P{j}": {"task_joint_r2": .04, "wm_conditional": -.1, "csf_conditional": .06}
                    for j in range(1, k)}
            visits.append(dict(subject=f"unit{i}", session="ses-01", age=19+i, sex="MF"[i%2],
                               fixed=True, fd=rng.random(), era="AB"[i%3 == 0], members=[f"{task}-{i}-1",
                               f"{task}-{i}-2"], regions=r, l1=[r, r], temporal=[temp, temp]))
        tasks[task] = visits
    return tasks


def small(monkeypatch):
    monkeypatch.setattr(group, "BOOTSTRAPS", 300)
    monkeypatch.setattr(group, "sign_p", lambda d, rng: .02)
    monkeypatch.setattr(stats, "BOOT", 100)


def test_summaries(monkeypatch):
    small(monkeypatch)
    original, four = sample(), sample(4, 24)
    counts = dict(eligible=192, ineligible=9)
    a = stats.summarize("original", original, original, counts)
    b = stats.summarize("four", four, original, counts)
    assert len(a["effects"]) == 9 and len(b["effects"]) == 18
    assert len(b["cross_task"]) == 18
    assert all(r["n"] == 24 for r in b["cross_task"])
    assert all(r["holm_p3"] == .18 for r in b["effects"] if r["contrast"].startswith("P3-"))
    assert all(r["holm_family"] == .36 for r in b["effects"])
    assert {r["holm_family"] for r in a["effects"]} == {.06, .12}
    assert b["coverage"][0]["missing_sets"] == 8
    assert len([r for r in a["age"] if r["model"] == "adjusted" and r.get("slope")]) == 9
    assert {r["grid_year"] % 2 for r in b["curves"]} == {0}
    b["effects"][0]["change"] += 10
    with pytest.raises(ValueError):
        stats.review(b)


def test_no_visit_leakage(monkeypatch):
    small(monkeypatch)
    entries = sample()
    visits = entries["trust"]
    for v in visits[:10]:
        v.update(session="ses-02", age=None)
    x = stats.summarize("original", entries, entries, dict(eligible=100, ineligible=4))
    assert all(r["n"] == 22 for r in x["cross_task"] if r["other"] == "trust")
    assert all(r["n"] == 22 for r in x["age"] if r["measure"] == "trust")
    assert all(r["n"] == 32 for r in x["stability"])


def test_additive_and_proportional():
    x = np.arange(-8, 9, dtype=float)
    r, centered, residual = shift.spatial(x, x-5)
    assert np.allclose(centered, 0) and np.allclose(residual, 0) and r["shift_share"] == 1
    r, centered, residual = shift.spatial(x, x*.7)
    assert r["proportional_slope"] == pytest.approx(.7) and r["rms_proportional"] < 1e-10
    assert r["rms_additive"] > 0 and np.allclose(residual, 0)
    s = shift.signed(x, x, x*.7, "same")
    assert s[0]["change"] < 0 < s[1]["change"]
    assert s[0]["closer_zero"] == s[1]["closer_zero"] == 1
    r, _, _ = shift.spatial(x, x*x)
    assert r["rms_affine"] > 1


def test_t_and_negative_control():
    rng = np.random.default_rng(13)
    d = rng.normal(-2, 2, size=(25, 120))
    ref = d.mean(0)/d.std(0, ddof=1)*5
    assert np.allclose(shift.compare_t(d, d, ref)[0], ref)
    with pytest.raises(ValueError):
        shift.compare_t(d, d, -ref)
    with pytest.raises(ValueError):
        shift.compare_t(d, d[::-1]*.5-1, ref)
    assert shift.global_means(d, 1)["upper"] < 0


def test_projection_with_common_ev():
    rng = np.random.default_rng(111)
    w, csf, reward = rng.normal(size=(3, 200))
    x = np.column_stack((np.ones(len(w)), w))
    a = data.residualize((w*6+reward)[:, None], x)
    b = data.residualize((w*3+reward)[:, None], x)
    assert data.correlations(a, b)[0, 0] == pytest.approx(1)
    assert data.explained(a, b)[0] == pytest.approx(1)
    assert data.explained(a, csf[:, None])[0] < .1


def test_native_mask_audit(tmp_path):
    import nibabel as nib
    row = dict(task="trust", session="ses-01", run="1", fmriprep_version="25.2.5")
    node = tmp_path / "bold_ses_01_task_trust_run_01_wf/confounds_wf/acc_msk_bin"
    assert masks.matches(node, row)
    assert not masks.matches(node, dict(row, run="2"))
    assert masks.verified_masks(node, row) is None
    labels = np.arange(3*3*3).reshape(3, 3, 3)
    mask = labels == 11
    a = masks.anatomy(nib.Nifti1Image(mask.astype("u1"), np.eye(4)),
                      dict(wm=mask), dict(BG=labels, GM=mask*.3))
    assert a["wm_nacc_overlap"] == 1 and a["wm_nacc_distance_mm"] == 0
    assert a["wm_gm_fraction"] == pytest.approx(.3)


def test_private_stacks(tmp_path, monkeypatch):
    monkeypatch.setattr(group, "GRID", (4, 3, 2))
    grid = group.GRID
    who = [(str(i), "s", "L2", {}) for i in range(19)]
    rng = np.random.default_rng(8)
    d = rng.normal(0, 3, (len(who), 3, *grid)).astype("f4")
    d[:, 2] -= 1.
    task = "trust"
    rg.prepare(tmp_path, task, who, lambda item: (d[int(item[0])], np.ones(grid, bool)), 2)
    for pair, (a, b) in data.OLD.items():
        out = tmp_path / "results" / f"{task}_{pair}"
        out.mkdir(parents=True)
        group.save_image(out / "t.nii.gz", shift.paired_t(d[:, a]-d[:, b]))
    audit = shift.Audit(tmp_path, task, who)
    for item, values in zip(who, d):
        audit.begin(item[0])
        mask = np.ones(grid, bool)
        audit.visit(item, values, mask, [(values[[0, 2]], mask)]*2)
        audit.person(values.astype(float), mask.astype(int))
    audit.finish(tmp_path, d.astype(float).mean(0), mask*len(who))
    assert np.allclose(data.image(tmp_path / "weighting.nii.gz"), 0)
    assert abs(data.image(tmp_path / "centered.nii.gz").mean()) < 1e-6
    assert len(c.read(tmp_path/"diagnostics.json")["reconstruction"]) == 3
    audit.index = 0
    with pytest.raises(ValueError):
        audit.begin("wrong")
    audit.begin("0")
    audit.sessions = [["s", "L2"]]
    with pytest.raises(ValueError):
        audit.person(d[0, ::-1], mask.astype(int))


def test_launch_state_separates_pressure_verification_and_completion(tmp_path):
    work = tmp_path / "work"
    folder = work / ("f"*16)
    c.write(folder / "progress.json", dict(ready=dict(other=4), active={}, memory_stall_percent=20))
    assert "inactive" in p3.phase(folder)[0] and "RAM pressure" in p3.phase(folder)[0]
    with c.lock(work/"project.lock"):
        assert "live" in p3.phase(folder)[0]
        c.write(folder/"progress.json", dict(ready={},active={}))
        assert "verifying" in p3.phase(folder)[0]
    c.write(folder/"latest-handoff.json",dict(complete=True))
    c.write(folder/"latest.json",dict(stage="p3", result="passed"))
    assert p3.phase(folder)[0] == "handoff complete"


def test_closed_release_gate():
    assert release.cell("diagnostic","wm_conditional","temporal") == "wm_conditional"
    for field,value in (("diagnostic","participant"), ("measure","not-a-task"), ("contrast","id"),
                        ("n",-1), ("p",1.2), ("change",float("nan"))):
        with pytest.raises(ValueError):
            release.cell(field,value,"temporal")
    with pytest.raises(ValueError):
        release.names("private")
    with pytest.raises(ValueError):
        release.png(b"private participant graphic")
    with pytest.raises(ValueError):
        release.validate(dict(subject=[]), "p2-spatial")


def test_weighting_and_registered_geometry():
    from closeout_stats import measurement
    run = lambda x: dict(nacc=dict(cope=[[x,x+1],[x+2,x+3]]))
    entry = dict(regions=run(20),l1=[run(1),run(7)])
    assert measurement(entry).tolist() == [21,22]
    assert measurement(entry,level="l1_equal").tolist() == [5,6]
    entry["l1"][0] = {}
    assert measurement(entry,level="l1_equal") is None


@pytest.mark.parametrize("mode,panels", [
    ("p2-spatial", [6, 3]), ("initial", [3, 3, 2, 6]), ("final", [7, 9, 3, 6])
])
def test_maps_use_only_their_exported_arrays(tmp_path, monkeypatch, mode, panels):
    """Exercise the real group map handoff. A superset of arrays hides missing keys."""
    pytest.importorskip("matplotlib")
    import closeout_plots as plots
    import randomise_stats
    import nibabel
    task = "combineddoors"
    grid = np.ones((4, 4, 4))
    atlas = {k: np.zeros((2, *grid.shape), bool) for k in data.REGIONS}
    ref = SimpleNamespace(shape=(182,218,182), dataobj=grid,
                          affine=[[-1,0,0,90],[0,1,0,-126],[0,0,1,-72],[0,0,0,1]])
    monkeypatch.setattr(nibabel, "load", lambda path: ref)
    monkeypatch.setattr(randomise_stats, "image", lambda path: grid)
    tables = dict(brain=[dict(measure=task, n=1, contrast=k) for k in data.OLD],
                  coverage=[dict(measure=task, n=1, sample=s) for s in ("original", "four")])
    if mode == "p2-spatial":
        tables["global_change"] = [dict(measure=task, n=1, level="fixed_l2")]
    closeout.plate_input(tmp_path, tmp_path, mode, tmp_path, tmp_path, atlas, tables)
    counts = []
    monkeypatch.setattr(plots, "plate", lambda path, a, title, note, rows, *args: counts.append(len(rows)))
    with np.load(tmp_path/(task+".npz")) as a:
        assert ("fixed_support" in a) == (mode == "p2-spatial")
        assert ("four_P3" in a) == (mode == "final")
        plots.maps(tmp_path, task, a, tables, mode)
    assert counts == panels


def test_report_recovery_requires_matching_checkpoints(tmp_path):
    groups = {task: [("a", 1), ("a", 2), ("b", 1)] for task in closeout.TASKS}
    cohort = SimpleNamespace(key="test", groups=groups, name="four")
    rois = {"nacc": np.array([True, False])}
    target = tmp_path/cohort.name
    with pytest.raises(ValueError, match="group checkpoint"):
        closeout.saved_tables(tmp_path, cohort, rois)
    for task in groups:
        path = target/task
        rg.commit(rg.staging(path), path, dict(key=data.extraction_key(cohort, task, rois), people=2, visits=3))
    with pytest.raises(ValueError, match="analysis checkpoint"):
        closeout.saved_tables(tmp_path, cohort, rois)
    key = closeout.analysis_key(cohort, target)
    path = target/"analysis"
    tmp = rg.staging(path)
    c.write(tmp/"key.json", key)
    c.write(tmp/"tables.json", dict(effects=[]))
    rg.commit(tmp, path, dict(key=key))
    assert closeout.saved_tables(tmp_path, cohort, rois) == dict(effects=[])
    with pytest.raises(ValueError, match="group checkpoint"):
        closeout.saved_tables(tmp_path, cohort, {})
    c.write(path/"tables.json", dict(effects=[{}]))
    with pytest.raises(ValueError, match="Changed input"):
        closeout.saved_tables(tmp_path, cohort, rois)


def test_reports_only_uses_old_run_or_stops(tmp_path, monkeypatch):
    rev = "a"*40
    monkeypatch.setattr(sys, "argv", ["closeout.py", str(tmp_path), rev, "--reports-only"])
    monkeypatch.setenv("FSLDIR", str(tmp_path))
    monkeypatch.setenv("MPLCONFIGDIR", str(tmp_path))
    monkeypatch.setenv("MPLBACKEND", "Agg")
    monkeypatch.setattr(closeout, "verify_source", lambda base, revision: None)
    monkeypatch.setattr(closeout.subprocess, "Popen", lambda *a, **kw: pytest.fail("launched worker"))
    root = tmp_path/"work"/("closeout-"+closeout.PLAN+"-c8e89db9b2ee")
    with pytest.raises(ValueError, match="directory missing"):
        closeout.main()
    root.mkdir(parents=True)
    seen = []
    def recover(base, runner, directory, revision):
        assert p3.held(directory/"lock")
        seen.append((directory, revision))
    monkeypatch.setattr(closeout, "reports_only", recover)
    closeout.main()
    assert seen == [(root, rev)] and not p3.held(root/"lock")
    assert list((tmp_path/"work").iterdir()) == [root]


def test_reviewed_trust_keys(tmp_path, monkeypatch):
    import hashlib
    subject = "0" * 5
    rows = [dict(task="trust", subject=subject, session="01", run=str(i), brain_coverage_pct=p)
            for i, p in enumerate((76, 78, 95), 1)]
    rows.append(dict(rows[0], task="doors"))
    assert len(trust.reviewed(rows)) == 2
    for changed in (dict(brain_coverage_pct=90), dict(subject="2"*5), dict(brain_coverage_pct="")):
        with pytest.raises(ValueError):
            trust.reviewed([rows[0], dict(rows[1], **changed)])
    path = tmp_path/"qc/run_qc.tsv"
    c.table(path, rows)
    monkeypatch.setattr(trust, "QC_SHA", hashlib.sha256(path.read_bytes()).hexdigest())
    plan = dict(roots=dict(upstream=str(tmp_path)), rows=[
        dict(r, id=str(i), eligible=["P0"], coverage=r["brain_coverage_pct"]) for i, r in enumerate(rows)])
    assert trust.targets(plan) == {"0", "1"}
    plan["rows"][0]["coverage"] = 100
    with pytest.raises(ValueError, match="disagree"):
        trust.targets(plan)


@pytest.mark.parametrize("name,k", [("original",3), ("four",4)])
def test_trust_sensitivity_reuses_untouched_estimates(tmp_path, monkeypatch, name, k):
    small(monkeypatch)
    records = sample(k, 18)
    counts = dict(eligible=108, ineligible=1)
    before = stats.summarize(name, records, records, counts)
    old = json.dumps(before)
    items = [(r["subject"], r["session"], "L2", {p:dict(members=r["members"]) for p in c.PIPES[:k]})
             for r in records["trust"]]
    excluded = set(records["trust"][0]["members"])
    assert trust.select(items, records["trust"], set())[1] == []
    with pytest.raises(ValueError, match="retained run"):
        trust.select(items, records["trust"], {next(iter(excluded))})
    keep, dropped = trust.select(items, records["trust"], excluded)
    assert len(dropped) == 1 and len(keep) == 17
    revised = dict(records, trust=keep)
    expected = stats.summarize(name, revised, records, counts)
    calls = []
    original = group.statistics
    def count_pairs(visits, seed):
        calls.append(len(visits))
        return original(visits, seed)
    monkeypatch.setattr(group, "statistics", count_pairs)
    actual = stats.summarize(name, revised, records, counts,
                             unchanged={"combineddoors":before, "sharedreward":before})
    assert actual == expected and json.dumps(before) == old
    assert calls == [17]*(3 if k == 3 else 6)


def test_trust_rebuild_recovers_voxels_and_checks_original(tmp_path, monkeypatch):
    monkeypatch.setattr(group, "GRID", (3, 2, 2))
    prior, out = tmp_path/"prior", tmp_path/"out"
    prior.mkdir()
    out.mkdir()
    items = [("one",), ("two",), ("three",)]
    cohort = SimpleNamespace(groups=dict(trust=items), pipes=c.PIPES, name="four")
    c.write(prior/"sources.json", {})
    def read(cohort, item, sources):
        good = np.ones(group.GRID, bool)
        if item == items[0]:
            good[0] = False
        if item == items[1]:
            good[2] = False
        return good, np.stack([good*(items.index(item)+i) for i in range(4)])
    monkeypatch.setattr(trust, "selected_images", read)
    hits = sum(read(cohort,i,{})[0].astype(int) for i in items)
    group.save_image(prior/"coverage.nii.gz", hits)
    for i in range(4):
        group.save_image(prior/f"P{i}.nii.gz", (hits == 3)*(1+i))
    removed = [dict(subject="one")]
    before, after = trust.rebuild(cohort, prior, out, removed)
    assert np.array_equal(after & ~before, np.indices(group.GRID)[0] == 0)
    assert np.allclose(data.image(out/"P3.nii.gz"), after*4.5)
    assert np.allclose(data.image(out/"P3-P0.nii.gz"), after*3)
    group.save_image(prior/"P2.nii.gz", hits*5)
    with pytest.raises(ValueError, match="mean does not reproduce"):
        trust.rebuild(cohort, prior, out, removed)
