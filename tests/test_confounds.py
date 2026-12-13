"""Use generated signals only. No historical runs participate in testing."""
import json
from pathlib import Path
from types import SimpleNamespace

import nibabel as nib
import numpy as np
import pandas as pd
import pytest

from common import freeze, rid, verify
import MakeConfounds as conf
import p3

P0, P1, P2, P3 = conf.PIPELINES
N = 40


@pytest.fixture
def source(tmp_path):
    generator = np.random.default_rng(73)
    tsv = tmp_path / "sources/confounds.tsv"
    tsv.parent.mkdir()
    components = [f"a_comp_cor_{x:02d}" for x in range(13)]
    common = [*conf.MOTION, "cosine02", "cosine00", "non_steady_state_outlier00"]
    columns = [*reversed(components), "white_matter", "csf", "global_signal",
               "motion_outlier00", "trans_x_derivative1", *common[:7], common[-1], *common[7:9]]
    frame = pd.DataFrame(generator.normal(size=(N, len(columns))), columns=columns)
    frame.loc[0, "framewise_displacement"] = np.nan
    frame.to_csv(tsv, sep="\t", index=False, na_rep="n/a")
    info = {c: {"Mask": "combined" if i < 3 else "WM" if i % 2 else "CSF",
                "Retained": True, "Method": "aCompCor",
                "VarianceExplained": .05, "CumulativeVarianceExplained": .1}
            for i, c in enumerate(components)}
    sidecar = tsv.with_suffix(".json")
    sidecar.write_text(json.dumps(info))
    row = dict(subject=f"sub-{7:05d}", session="ses-02", task="doors", run="1", nvols=N,
               confounds=str(tsv), confounds_json=str(sidecar), tr=2, scanner_era="E11")
    return row, tsv, sidecar, frame, common


def test_exact_matrices_mask_order_sidecars_and_summary(source, tmp_path):
    row, tsv, _, _, common = source
    out = tmp_path / "prepared"
    result = conf.prepare(row, out, {})
    assert not result["issues"]
    variants = result["variants"]
    assert list(variants) == [P0, P1, P2, P3]
    assert variants[P0]["columns"] == common
    assert variants[P1]["columns"] == conf.LITERAL + common
    assert variants[P2]["columns"] == ["white_matter", "csf", *common]
    assert variants[P3]["tissue_columns"] == [f"a_comp_cor_{i:02d}" for i in (3, 5, 7, 9, 11, 4, 6, 8, 10, 12)]
    assert variants[P3]["variance_by_mask"] == {"WM": .25, "CSF": .25}
    assert variants[P1]["variance_by_mask"] == pytest.approx({"combined": .15, "WM": .10, "CSF": .05})
    frame = pd.read_csv(tsv, sep="\t")
    for details in variants.values():
        matrix = np.loadtxt(details["path"])
        np.testing.assert_array_equal(matrix[:, -len(common):], frame[common].fillna(0).values)
        assert json.loads(Path(details["sidecar"]).read_text()) == details
        assert details["common_filled_zero"]["framewise_displacement"] == 1
    assert conf.prepare(row, out, {}) == result
    summary = conf.audit_summary([{}, dict(row, nuisance=result)])
    assert summary["runs"][P1] == 1
    assert summary["strata"][0]["scanner_era"] == "E11"
    assert row["subject"] not in json.dumps(summary)
    Path(variants[P3]["path"]).write_text("changed")
    with pytest.raises(ValueError, match="Stale"):
        conf.prepare(row, out, {})


def test_tissue_specific_prefixes_require_matching_masks_and_preserve_primary_fits(source, tmp_path):
    row, tsv, sidecar, frame, _ = source
    info = json.loads(sidecar.read_text())
    for column in info.values():
        column["Mask"] = "combined"
    sidecar.write_text(json.dumps(info))
    before = conf.prepare(row, tmp_path / "combined", {})
    assert before["issues"][P3] == "insufficient_wm_components"

    rng = np.random.default_rng(13)
    for prefix, mask in (("c", "CSF"), ("w", "WM")):
        for i in reversed(range(6)):
            name = f"{prefix}_comp_cor_{i:02d}"
            frame[name] = rng.normal(size=N)
            info[name] = {"Mask": mask, "Method": "aCompCor", "Retained": True}
    info["w_comp_cor_01"]["Retained"] = False
    frame["c_comp_cor_00"] = 0
    frame.to_csv(tsv, sep="\t", index=False, na_rep="n/a")
    sidecar.write_text(json.dumps(info))
    result = conf.prepare(row, tmp_path / "split", {})
    picked = result["variants"][P3]
    expected = [f"w_comp_cor_{i:02d}" for i in (0, 2, 3, 4, 5)]
    expected.extend(f"c_comp_cor_{i:02d}" for i in range(1, 6))
    assert picked["tissue_columns"] == expected
    assert [picked["components"][c]["mask"] for c in expected] == ["WM"] * 5 + ["CSF"] * 5
    for p in (P0, P1, P2):
        assert result["variants"][p]["columns"] == before["variants"][p]["columns"]
        assert result["variants"][p]["matrix_sha256"] == before["variants"][p]["matrix_sha256"]

    info["c_comp_cor_02"]["Mask"] = "unknown"
    info["a_comp_cor_00"]["Mask"] = "CSF"
    sidecar.write_text(json.dumps(info))
    short = conf.prepare(row, tmp_path / "short", {})
    assert short["issues"][P3] == "insufficient_csf_components"
    assert P3 not in short["variants"]


@pytest.mark.parametrize("contents", ["not JSON", "[]", '{"repeated":1,"repeated":2}', None])
def test_bad_metadata_only_blocks_p3(source, tmp_path, contents):
    row, _, sidecar, _, _ = source
    if contents is None:
        sidecar.unlink()
    else:
        sidecar.write_text(contents)
    result = conf.prepare(row, tmp_path / "prepared", {})
    assert list(result["issues"]) == [P3]
    assert result["audit"]["json_status"] == ("missing" if contents is None else "malformed")
    assert result["variants"][P1]["variance_by_mask"] == {}


def test_missing_columns_independent_variant_eligibility(source, tmp_path):
    row, tsv, _, frame, _ = source
    frame.drop(columns=["a_comp_cor_02", "white_matter"]).to_csv(tsv, sep="\t", index=False)
    result = conf.prepare(row, tmp_path / "prepared", {})
    assert set(result["variants"]) == {P0, P3}
    assert result["audit"]["fewer_than_six"]
    assert result["audit"]["valid_literal_count"] == 5
    assert result["issues"][P1] == "incomplete_literal_six"


def test_metadata_and_invalid_series_excluded_from_mask_selection(source, tmp_path):
    row, tsv, sidecar, frame, _ = source
    frame["a_comp_cor_07"] = np.inf
    frame["a_comp_cor_09"] = 0
    frame.to_csv(tsv, sep="\t", index=False)
    info = json.loads(sidecar.read_text())
    info["a_comp_cor_12"]["Retained"] = False
    sidecar.write_text(json.dumps(info))
    result = conf.prepare(row, tmp_path / "prepared", {})
    assert set(result["variants"]) == {P0, P1, P2}
    assert set(result["audit"]["invalid"]) == {"a_comp_cor_07", "a_comp_cor_09", "a_comp_cor_12"}


def test_common_columns_and_alignment(source, tmp_path):
    row, tsv, _, frame, _ = source
    with pytest.raises(ValueError, match="mismatch"):
        conf.prepare(dict(row, nvols=N + 1), tmp_path / "bad", {})
    with pytest.raises(ValueError, match="TR"):
        conf.prepare(dict(row, acquisition=[{"RepetitionTime": 1}]), tmp_path / "bad", {})
    raw = tmp_path / "test.nii.gz"
    nib.save(nib.Nifti1Image(np.zeros((2, 2, 2, N)), np.eye(4)), raw)
    with pytest.raises(ValueError, match="TR"):
        conf.prepare(dict(row, raw_bold=str(raw)), tmp_path / "bad", {})
    frame.drop(columns=["rot_x"]).to_csv(tsv, sep="\t", index=False)
    with pytest.raises(ValueError, match="common"):
        conf.prepare(row, tmp_path / "bad", {})
    with pytest.raises(ValueError, match="source trees"):
        conf.prepare(row, tsv.parent / "unsafe", {"fmriprep": str(tsv.parent)})


def test_historical_available_subset_and_actual_design_evidence(source, tmp_path):
    row, tsv, _, frame, common = source
    roots = {"upstream": str(tmp_path / "up"), "socdoors": str(tmp_path / "tasks")}
    frame = frame.drop(columns=[conf.LITERAL[-1]])
    frame.to_csv(tsv, sep="\t", index=False)
    hist = Path(roots["upstream"]) / "work/no-tedana-test/confounds" / (rid(row) + "_desc-FmriprepOnlyConfounds.tsv")
    hist.parent.mkdir(parents=True)
    matrix = frame[conf.LITERAL[:-1] + common].fillna(0).to_numpy()
    np.savetxt(hist, matrix)
    directory = (Path(roots["socdoors"]) / "derivatives/fsl-no-tedana-age55" /
                 row["subject"] / "ses-02/L1_task-doors_ses-02_model-1_type-act_run-1_sm-5.feat")
    directory.mkdir(parents=True)
    (directory / "design.fsf").write_text(
        f'set fmri(evs_real) 4\nset fmri(confoundevs) 1\nset confoundev_files(1) "{hist}"\n')
    design = directory / "design.mat"
    fitted = np.column_stack((matrix[:, :4], 2 * matrix - matrix.mean(axis=0)))
    np.savetxt(design, fitted, header="/Matrix", comments="")
    result = conf.prepare(row, tmp_path / "prepared", roots)
    assert P1 not in result["variants"]
    record, = result["audit"]["historical"]
    assert record["literal_columns"] == conf.LITERAL[:-1]
    assert record["designs"][0]["status"] == "verified_design"
    design.write_text("bad VEST")
    updated = conf.prepare(row, tmp_path / "prepared", roots)
    assert updated["audit"]["historical"][0]["designs"][0]["status"] == "unverified_design"
    assert updated["variants"] == result["variants"]


def test_audit_only_never_grants_fit_or_reads_blocked_source(source):
    row, *_ = source
    row.pop("nvols")
    with pytest.raises(ValueError, match="Source approval"):
        conf.audit_only(row, {})
    row["approved"] = True
    result = conf.audit_only(row, {})
    assert result["audit"]["valid_literal_count"] == 6
    assert result["audit"]["rows"] == N and not result["variants"]


def test_followup_prepares_only_p3_with_the_parents_common_block(source, tmp_path, monkeypatch):
    row, _, _, _, _ = source
    original = tmp_path / "original"
    nuisance = conf.prepare(row, original, {}, pipelines=(P0, P1, P2))
    event = original / "ev.txt"
    event.write_text("1 2 1\n")
    sentinel = freeze(original.iterdir())
    old = dict(row, id=rid(row), eligible=[P0, P1, P2], nuisance=nuisance, candidate={"status": "missing"},
               ev={"files": [str(event)]}, prepared=sentinel)
    baseline = SimpleNamespace(smooth={rid(row): ("receipt", "validated-image", "generated")})
    monkeypatch.setattr(conf, "_history", lambda *args: pytest.fail("Repeated parent audit"))
    new = p3.prepare_row(old, tmp_path / "followup", baseline, {})
    variant = new["nuisance"]["variants"][P3]
    assert new["prepared"] == {str(event): sentinel[str(event)], **freeze([variant["path"], variant["sidecar"]])}
    assert {p.name for p in Path(variant["path"]).parent.iterdir()} == {P3 + ".tsv", P3 + ".json"}
    assert new["eligible"] == [P0, P1, P2, P3] and new["candidate"]["bold"] == "validated-image"
    assert old["eligible"] == [P0, P1, P2]
    verify(sentinel)
    assert p3.prepare_row(old, tmp_path / "missing", SimpleNamespace(smooth={}), {})[
        "nuisance"]["issues"][P3] == "parent_smoothing_unavailable"
    nuisance["variants"][P0]["common_sha256"] = "changed"
    with pytest.raises(ValueError, match="common nuisance"):
        p3.prepare_row(old, tmp_path / "changed", baseline, {})
