"""Collection only uses approved group outputs, even when private files coexist."""
from pathlib import Path
import sys
import zipfile

import pytest

import common

sys.path.append(str(Path(__file__).resolve().parents[1] / "docs"))
import collect_randomise as collect
import randomise_group as runner


def example(tmp_path):
    folder = tmp_path / ("a" * 16)
    common.write(folder / "latest-handoff.json", {"complete": True})
    common.write(folder / "seal.json", {"sha256": "b" * 64})
    config = dict(plan=folder.name, seal=common.read(folder / "seal.json"),
                  revision=collect.REVISION, handoff=common.sha(folder / "latest-handoff.json"),
                  extent_t=3.1, assignments=collect.N)
    root = tmp_path / f"randomise-p012-{folder.name}-{common.digest(config)[:12]}"
    common.write(root / "method.json", config)
    return root, folder


def test_incomplete(tmp_path, capsys):
    root, folder = example(tmp_path)
    common.write(root / "progress.json", dict(completed=54, active=0))
    with common.lock(root / "run.lock"):
        assert not collect.collect(root, folder)
    assert "still active" in capsys.readouterr().out
    (root / "run.log").write_text('File "/private/randomise_stats.py", line 82\nValueError: private\n')
    assert not collect.collect(root, folder)
    out = capsys.readouterr().out
    assert "ValueError at randomise_stats.py 82" in out and "/private/" not in out
    assert not list(tmp_path.glob("*.zip"))


def test_bundle(tmp_path, capsys):
    root, folder = example(tmp_path)
    results = root / "results"
    partial = runner.staging(results)
    rows, peaks = [], []
    for i, (task, pair) in enumerate(collect.TESTS):
        target = partial / f"{task}_{pair}"
        target.mkdir()
        for key in collect.MAPS:
            (target / f"{key}.nii.gz").write_bytes(b"group")
        k = [0, 16, 50][i % 3]
        maxima = [k] + [50] * 54 + [16] * 445 + [0] * 9500
        (target / "max_extent.txt").write_text("".join(f"{x}\n" for x in maxima))
        p = {0: 1, 16: .05, 50: .0055}[k]
        adjusted = round(min(1, p * 9), 12)
        rows.append(dict(measure=task, contrast=pair, people=300, visits=310, mask_voxels=500,
                         largest=k, min_p_pair=p, min_p_nine=adjusted, clusters_pair05=int(p <= .05),
                         clusters_nine05=int(adjusted <= .05), nacc_left_searched=34, nacc_right_searched=30))
        if k:
            peaks.append(dict(measure=task, contrast=pair, direction="negative", voxels=k, p_pair=p,
                              p_nine=adjusted, peak_t=-4, x_mm=-6, y_mm=4, z_mm=-6, nacc_left=2, nacc_right=0))
    common.write(partial / "maps.json", {str(p.relative_to(partial)): common.fingerprint(p)
                                         for p in partial.glob("*/*")})
    common.table(partial / "summary.tsv", rows)
    common.table(partial / "clusters.tsv", peaks)
    measures = {m: dict(people=300, visits=310, mask_voxels=500) for m in common.MEASURES}
    runner.commit(partial, results, dict(measures=measures, atlas=dict(voxels=[35, 31])))
    (results / "participants.tsv").write_text("private")
    (root / "run.log").write_text("private")
    assert collect.collect(root, folder)
    text = capsys.readouterr().out
    assert "Verified all 9" in text and "34/30" in text and "2/0" in text
    out, = tmp_path.glob("*.zip")
    with zipfile.ZipFile(out) as z:
        assert len(z.namelist()) == 68
        assert not any(b"private" in z.read(k) for k in z.namelist())
        assert len(z.read("clusters_pair05.tsv").splitlines()) == 7
        assert len(z.read("clusters_nine05.tsv").splitlines()) == 4
    peaks[0]["p_pair"] = .01
    common.table(results / "clusters.tsv", peaks)
    with pytest.raises(collect.Invalid, match="Inconsistent cluster"):
        collect.validate(results, dict(measures=measures, atlas=True))
    with pytest.raises(ValueError, match="Changed"):
        collect.collect(root, folder)
