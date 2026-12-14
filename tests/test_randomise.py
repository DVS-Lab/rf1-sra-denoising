"""Whole-brain inference uses synthetic inputs only."""
import os
from pathlib import Path
import sys

import nibabel as nib
import numpy as np
import pytest

import common
from test_p01_group import synthetic

sys.path.append(str(Path(__file__).resolve().parents[1] / "docs"))
import p01_group as group
import randomise_group as runner
import randomise_stats as stats
import collect_randomise as collect


def test_handoff_and_triples(tmp_path, monkeypatch):
    monkeypatch.setattr(group, "GRID", (5, 4, 3))
    monkeypatch.setattr(common, "code_state", lambda: {"code": "unchanged"})
    folder = synthetic(tmp_path, np.ones((2, *group.GRID), bool), with_p2=True)
    groups, reader = runner.cohort(folder)
    for task, items in groups.items():
        assert [v[2] for v in items] == ["L2" if task == "combineddoors" else "L1_passthrough"] * 3
        values, mask = reader(items[0])
        assert mask.all() and values.shape == (3, *group.GRID)
        np.testing.assert_array_equal(values[:, 0, 0, 0], [2, 3, 7])
    handoff = folder / "latest-handoff.json"
    common.write(handoff, dict(common.read(handoff), complete=False))
    with pytest.raises(ValueError):
        runner.cohort(folder)


def test_stacks_and_recovery(tmp_path, monkeypatch):
    monkeypatch.setattr(group, "GRID", (4, 3, 2))
    monkeypatch.setattr(stats, "BATCH", 2)
    monkeypatch.setattr(stats, "SEEDS", (3,))
    items = [("a", "first", "L2", 1), ("a", "second", "L2", 3), ("b", "first", "L1", -4)]

    def reader(item):
        x = np.ones((3, *group.GRID), np.float32) * 50
        x[1] += item[3]
        x[2] += 3 * item[3]
        x[2, 3] = 5
        valid = np.ones(group.GRID, bool)
        if item[3] == 3:
            valid[1] = False
        if item[0] == "b":
            valid[2] = False
        x[:, ~valid] = np.nan
        return x, valid

    task = "trust"
    meta = runner.prepare(tmp_path, task, items, reader, 2)
    assert (meta["people"], meta["visits"], meta["l2_visits"], meta["mask_voxels"]) == (2, 3, 2, 12)
    root = tmp_path / "inputs" / task
    np.testing.assert_equal(stats.image(root / "coverage.nii.gz")[:, 0, 0], [2, 2, 1, 2])
    np.testing.assert_equal(stats.image(root / "mask.nii.gz")[:, 0, 0], [1, 1, 0, 0])
    for pair, multiplier in zip(stats.PAIRS, (1, 3, 2)):
        x = nib.load(root / f"{pair}_positive.nii").get_fdata()
        y = nib.load(root / f"{pair}_negative.nii").get_fdata()
        np.testing.assert_array_equal(x, -y)
        np.testing.assert_array_equal(x[:, 0, 0], np.array([[2, -4], [1, -4], [0, 0], [0, 0]]) * multiplier)
    assert runner.prepare(tmp_path, task, items, None, 2) == meta
    (root / "mask.nii.gz").write_bytes(b"changed")
    with pytest.raises(ValueError, match="Changed"):
        runner.prepare(tmp_path, task, items, None, 2)


def test_extent_maxima_and_ties(tmp_path, monkeypatch):
    # Two batches of three, each starting with the same observed assignment.
    monkeypatch.setattr(stats, "SEEDS", (2, 4))
    monkeypatch.setattr(stats, "BATCH", 3)
    monkeypatch.setattr(group, "GRID", (4, 3, 2))
    t = np.zeros(group.GRID)
    t[0, 0, 0] = 4
    t[1, 1, 1] = 5
    t[2] = -6
    mask = np.ones(group.GRID, bool)
    paths = []
    for i, (plus, minus) in enumerate([([2, 1, 2], [6, 3, 1]), ([2, 0, 8], [6, 1, 0])]):
        paths.append([])
        for sign, null in [(1, plus), (-1, minus)]:
            path = tmp_path / f"{i}_{sign}"
            paths[-1].append(path)
            path.mkdir()
            u = sign * t
            extent = (u > 3.1).astype(float) * (2 if sign == 1 else 6)
            group.save_image(path / "fit_clustere_tstat1.nii.gz", extent)
            group.save_image(path / "fit_tstat1.nii.gz", u)
            corr = (extent > 0) * sum(v < max(extent.ravel()) for v in null) / 3
            group.save_image(path / "fit_clustere_corrp_tstat1.nii.gz", corr)
            np.savetxt(path / "fit_clustere_corrp_tstat1.txt", null)
            design = np.ones((3, 6))
            design[1, i * 2 + 1] = -1
            design[2, i * 2 + 2] = -1
            np.savetxt(path / "fit_perm_tstat1.txt", design)
    observed, extent, null, p = stats.merge(paths, mask, 6)
    np.testing.assert_equal(observed, t)
    np.testing.assert_equal(null, [6, 3, 2, 1, 8])
    np.testing.assert_equal(p[t > 0], 4 / 5)
    np.testing.assert_equal(p[t < 0], 2 / 5)
    np.testing.assert_equal(p[t == 0], 1.)
    rows = stats.clusters(t, extent, p, np.stack([t > 0, t < 0]))
    assert [(row["voxels"], row["peak_t"], row["nacc_right"]) for row in rows] == [(6, -6, 6), (2, 5, 0)]
    assert all(row["p_nine"] == 1. for row in rows)
    with pytest.raises(ValueError, match="Repeated"):
        stats.merge(paths[:1] * 2, mask, 6)
    (paths[0][0] / "fit_perm_tstat1.txt").write_text("bad")
    with pytest.raises(ValueError, match="Unsynchronized"):
        stats.merge(paths, mask, 6)
    group.save_image(paths[0][0] / "fit_clustere_corrp_tstat1.nii.gz", np.zeros_like(t))
    with pytest.raises(ValueError, match="corrected map"):
        stats.read_fit(paths[0][0], mask)


class TestBudget:
    """Simulate a pause then a four-worker allocation even on small laptops."""
    calls = 0

    def snapshot(self):
        self.calls += 1
        return dict(usable_cpus=8, available_bytes=32 * common.GIB, cpu_percent=10,
                    io_stall_percent=0, memory_stall_percent=20 if self.calls == 1 else 0,
                    swap_bytes_per_second=0)

    def capacity(self, snapshot, running, pilot, override):
        return {"l1": 0 if snapshot["memory_stall_percent"] else 4 - len(running)}

    def observe(self, stage, peak):
        assert stage == "l1"


def test_fsl_all_nine_if_available(tmp_path, monkeypatch):
    binary = Path(os.environ.get("FSLDIR", "/not-installed")) / "bin/randomise"
    if not binary.is_file():
        pytest.skip("FSL optional for portable tests")
    monkeypatch.setenv("FSLOUTPUTTYPE", "NIFTI_GZ")
    monkeypatch.setattr(group, "GRID", (6, 7, 8))
    monkeypatch.setattr(stats, "BATCH", 34)
    monkeypatch.setattr(group, "atlas", lambda _: (None, None))
    monkeypatch.setattr(runner.resources, "sample", lambda pid: {"rss": 0})
    items = [(str(j), "first", "L2", j) for j in range(40)]
    groups = {key: items for key in group.TASKS}

    def reader(item):
        x = np.random.default_rng(item[3]).normal(size=(3, *group.GRID))
        x[1, 1:3, 2:5, 1:3] += 3
        x[1, 4:6, 4:7, 4:6] -= 3
        mask = np.ones(group.GRID, bool)
        mask[0] = False
        return x, mask

    with common.lock(tmp_path / "lock") as fd:
        meta = runner.schedule(tmp_path, binary, groups, reader, fd, TestBudget(), poll=.02)
        assert common.read(tmp_path / "progress.json")["completed"] == 54
        runner.combine(tmp_path, meta, binary.parents[1])
        # Resume cannot need source data or a working executable for completed batches.
        assert runner.schedule(tmp_path, Path("missing"), groups, None, fd, TestBudget(), poll=.02) == meta
    results = tmp_path / "results"
    assert runner.cached(results)["measures"] == meta
    assert len((results / "summary.tsv").read_text().splitlines()) == 10
    monkeypatch.setattr(collect, "N", stats.permutations())
    receipt, names = collect.verify(results)
    overview, details = collect.validate(results, receipt)
    assert len(names) == 63 and len(overview) == 9
    assert details and all(r[3] <= .05 < r[4] for r in details)
    for task in groups:
        path = results / f"{task}_P1-P0"
        t = stats.image(path / "t.nii.gz")
        data = nib.load(tmp_path / "inputs" / task / "P1-P0_positive.nii").get_fdata()
        np.testing.assert_allclose(t[1:], data[1:].mean(-1) * np.sqrt(40) / data[1:].std(-1, ddof=1),
                                   atol=1e-5)
        assert (t[0] == 0).all() and t[1, 2, 1] > 3.1 and t[4, 4, 4] < -3.1
        assert np.loadtxt(path / "max_extent.txt").shape == (100,)
        p = stats.image(path / "corrp_pair.nii.gz")
        assert p.max() == pytest.approx(.99)
        assert stats.image(path / "corrp_nine.nii.gz").max() == pytest.approx(.91)
        assert not stats.image(path / "t_nine05.nii.gz").any()
