"""All subject labels and data here are synthetic."""
import hashlib
import json
from pathlib import Path

import pytest

import inventory


def label(n):
    return f"sub-{n:05d}"


def put(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value)
    return path


def governance(root):
    """Synthetic stand-ins for the reviewed upstream clauses, without source data."""
    docs = root / "docs"

    def mark(n):
        return chr(96) + f"{n:05d}" + chr(96)

    put(docs / "sharedreward-source-validity.md",
        f"For {mark(41)}, **exclude Shared Reward run 1 and retain run 2**.")
    put(docs / "open-decisions.md",
        f"- {mark(42)} synthetic rule invalidates both Shared Reward\nruns and Trust run 1.")
    put(docs / "behavior-source-repairs.md", "### Confirmed unavailable or intrinsically invalid\n\n"
        f"- Shared Reward: {mark(43)} run 2; {mark(44)} run 2.\n"
        f"- Trust: {mark(45)} run 2; {mark(46)} run 2; {mark(47)} run 2; {mark(48)} run 1.\n\n**Update**")
    put(root / "code/task_availability_holds.tsv", "subject\tsession\ttask\trun\treason\tevidence\n")


def certify(root, events):
    contract = root / "qc/trust_analysis"
    exclusion = put(contract / "source_exclusions.tsv", "participant_id\n")
    cert = put(contract / "run_eligibility.tsv",
               "participant_id\tsession\trun\tevents_sha256\tsource_excluded\tstructural_status\n"
               f"{label(1)}\t01\t1\t{hashlib.sha256(events.read_bytes()).hexdigest()}\tfalse\tpass\n")
    put(contract / "provenance.json", json.dumps({
        p.stem + "_sha256": hashlib.sha256(p.read_bytes()).hexdigest() for p in (cert, exclusion)}))
    return cert


def acquire(roots, n=1, task="doors", session="ses-01", run="1"):
    prefix = f"{label(n)}_{session}_task-{task}_run-{run}"
    rel = Path(label(n)) / session / "func"
    bids, pre = (Path(roots[k]) / rel for k in ("bids", "fmriprep"))
    events = put(bids / (prefix + "_events.tsv"), "onset\tduration\ttrial_type\n1\t1\twin\n")
    put(bids / (prefix + "_part-mag_events.tsv"), "onset\tduration\ttrial_type\n")
    put(bids / (prefix + "_echo-2_part-mag_bold.nii.gz"), "synthetic")
    put(bids / (prefix + "_echo-2_part-mag_bold.json"),
        json.dumps({"SoftwareVersions": "syngo MR XA60", "RepetitionTime": 2, "PatientName": "forbidden"}))
    put(pre / (prefix + "_part-mag_space-MNI152NLin6Asym_desc-preproc_bold.nii.gz"), "synthetic")
    put(pre / (prefix + "_part-mag_space-MNI152NLin6Asym_desc-brain_mask.nii.gz"), "synthetic")
    put(pre / (prefix + "_part-mag_desc-confounds_timeseries.tsv"), "synthetic")
    return events


@pytest.fixture
def roots(tmp_path, monkeypatch):
    monkeypatch.delenv("RF1_RUN_DISPOSITIONS", raising=False)
    monkeypatch.delenv("RF1_VISIT_AGES", raising=False)
    mapping = {k: str(tmp_path / k) for k in ("upstream", "bids", "fmriprep", "exclusions")}
    for v in mapping.values():
        Path(v).mkdir()
    governance(Path(mapping["upstream"]))
    put(Path(mapping["bids"]) / "participants.tsv", "participant_id\tage\tsex\n"
        f"{label(1)}\t32Y\tF\n{label(2)}\tn/a\tM\n{label(41)}\t600M\tF\n{label(42)}\t73\tM\n")
    return mapping


def test_union_session_aware_qc_age_scanner(roots):
    acquire(roots, run="01")
    acquire(roots, session="ses-02", task="socialdoors")
    acquire(roots, session="ses-03", task="doors")
    acquire(roots, n=2, task="ugr")
    lonely = acquire(roots, n=2, task="sharedreward", run="2")
    for path in lonely.parent.iterdir():
        path.unlink()
    other = acquire(roots, n=3)
    put(other.parent / other.name.replace("events.tsv", "part-phase_events.tsv"), "bad\n1\n")
    root = Path(roots["upstream"])
    put(root / "qc/run_qc.tsv",
        "subject\tsession\ttask\trun\tfd_mean\ttsnr\tbrain_coverage_pct\tfd_mean_outlier\n"
        f"0000{1}\t1\tdoors\t1\t0.44\t11\t70\tTRUE\n")
    put(Path(roots["fmriprep"]) / "dataset_description.json",
        '{"GeneratedBy":[{"Name":"fMRIPrep","Version":"test"}]}')
    put(Path(roots["bids"]) / label(1) / f"{label(1)}_sessions.tsv", "session_id\tage\nses-03\t37\n")
    rows = inventory.discover(roots)
    assert inventory.discover(roots, workers=4) == rows
    assert len(rows) == 5
    one, two, three, four, five = rows
    assert [r["task"] for r in rows] == ["doors", "socialdoors", "doors", "sharedreward", "doors"]
    assert [r["visit_age"] for r in rows] == [32, None, 37, None, None]
    assert one["mean_fd"] == .44 and one["tsnr"] == 11 and one["coverage"] == 70
    assert one["fd_mean_outlier"] and not one["issues"]
    assert one["scanner_era"] == "XA60" and one["fmriprep_version"] == "test"
    assert "forbidden" not in json.dumps(rows)
    assert "missing_confounds_json" in two["warnings"] and two["baseline_age"] == 32
    assert four["approved"] and "missing_events" in four["issues"]
    assert not five["approved"] and not five["events"]


def test_authoritative_holds_and_disposition_precedence(roots, monkeypatch, tmp_path):
    acquire(roots)
    acquire(roots, session="ses-02")
    acquire(roots, n=2, task="socialdoors")
    root = Path(roots["upstream"])
    holds = root / "code/task_availability_holds.tsv"
    put(holds, holds.read_text() + f"{label(1)}\tses-01\tdoors\t1\tprivate\tprivate\n")
    Path(roots["exclusions"], "Smith-SRA-" + f"{2:05d}" + "-2").mkdir()
    decisions = put(tmp_path / "review.tsv", "subject\tsession\ttask\trun\tdecision\treason\tevidence\n"
                    f"{label(1)}\t1\tdoors\t1\tinclude\tprivate\tprivate\n"
                    f"{label(1)}\t2\tdoors\t1\treview\tprivate\tprivate\n")
    monkeypatch.setenv("RF1_RUN_DISPOSITIONS", str(decisions))
    rows = inventory.discover(roots)
    assert all(not r["approved"] for r in rows)
    assert "private" not in json.dumps(rows)
    put(decisions, decisions.read_text().replace("\treview\t", "\tinvalid\t"))
    with pytest.raises(ValueError, match="disposition"):
        inventory.discover(roots)


def test_missing_or_duplicate_source_contract_fails_closed(roots):
    acquire(roots)
    roster = Path(roots["bids"]) / "participants.tsv"
    saved = roster.read_text()
    put(roster, saved + saved.splitlines()[1] + "\n")
    with pytest.raises(ValueError, match="Duplicate"):
        inventory.discover(roots)
    put(roster, saved)
    Path(roots["exclusions"]).rmdir()
    with pytest.raises(FileNotFoundError):
        inventory.discover(roots)


def test_source_decisions_are_scoped(roots):
    acquire(roots, n=41, task="sharedreward")
    acquire(roots, n=41, task="sharedreward", run="2")
    acquire(roots, n=42, task="sharedreward", run="2")
    acquire(roots, n=42, task="sharedreward", run="2", session="ses-02")
    one, two, three, four = inventory.discover(roots)
    assert [r["approved"] for r in (one, two, three, four)] == [False, True, False, True]
    assert two["baseline_age"] == 50
    put(Path(roots["upstream"]) / "docs/open-decisions.md", "changed")
    with pytest.raises(ValueError, match="settled"):
        inventory.discover(roots)


def test_trust_certification_and_new_runs(roots):
    event = acquire(roots, task="trust")
    cert = certify(Path(roots["upstream"]), event)
    acquire(roots, task="trust", session="ses-02")
    acquire(roots, task="trust", n=42)
    acquire(roots, task="trust", n=42, run="2")
    rows = inventory.discover(roots)
    assert [r["approved"] for r in rows] == [True, True, False, True]
    assert "outside_trust_export" in rows[1]["warnings"]
    event.write_text("changed")
    assert "trust_certification_mismatch" in inventory.discover(roots)[0]["issues"]
    cert.write_text("changed")
    with pytest.raises(ValueError, match="digest"):
        inventory.discover(roots)


def test_ambiguous_canonical_input_and_phase_only(roots):
    event = acquire(roots)
    folder = Path(roots["fmriprep"]) / label(1) / "ses-01/func"
    bold, = folder.glob("*_bold.nii.gz")
    put(bold.with_name(bold.name.replace("_part-mag_", "_echo-1_part-mag_")), "echo")
    put(bold.with_name(bold.name.replace("_part-mag_", "_part-phase_")), "phase")
    assert not inventory.discover(roots)[0]["issues"]
    alt = put(bold.with_name(bold.name.replace("_desc-", "_res-2_desc-")), "res")
    assert "ambiguous_bold" in inventory.discover(roots)[0]["issues"]
    bold.unlink()
    alt.unlink()
    put(event.with_name(event.name.replace("_events", "_part-mag_events")), "onset\n1\n")
    issues = inventory.discover(roots)[0]["issues"]
    assert "missing_bold" in issues and "noncanonical_events" in issues


def test_private_preflight_prepares_each_condition_once(roots, tmp_path):
    """Exercise the full preflight preparation route up to the external tools."""
    import nibabel as nib
    import numpy as np
    import pandas as pd

    import MakeConfounds
    from common import PIPES, verify
    import preflight
    import spatial

    roots.update(sharedreward=str(tmp_path / "sharedreward"))
    events = acquire(roots)
    events.write_text("onset\tduration\ttrial_type\n1\t1\tdecision\n3\t1\twin\n5\t1\tloss\n")
    func = Path(roots["fmriprep"]) / label(1) / "ses-01/func"
    bold, = func.glob("*_bold.nii.gz")
    raw, = events.parent.glob("*_bold.nii.gz")
    mask, = func.glob("*_mask.nii.gz")
    confounds, = func.glob("*timeseries.tsv")
    volume_count = 36
    image = nib.Nifti1Image(np.zeros((*spatial.SHAPE, volume_count), "u1"), spatial.AFFINE)
    image.header.set_zooms((*image.header.get_zooms()[:3], 2.))
    nib.save(image, bold)
    nib.save(image, raw)
    nib.save(nib.Nifti1Image(np.ones(spatial.SHAPE, "u1"), spatial.AFFINE), mask)
    metadata = {f"a_comp_cor_{i:02d}": {"Mask": "WM" if i < 5 else "CSF"} for i in range(10)}
    put(confounds.with_suffix(".json"), json.dumps(metadata))
    fields = [*MakeConfounds.MOTION, *metadata, "white_matter", "csf"]
    data = np.random.default_rng(5).normal(size=(volume_count, len(fields)))
    pd.DataFrame(data, columns=fields).to_csv(confounds, sep="\t", index=False)
    row, = preflight.scan(roots)
    snapshot = preflight.scan(roots)
    result = preflight.prepare(row, tmp_path.resolve() / "plan", spatial.index(roots), roots)
    assert result["eligible"] == list(PIPES)
    assert result["ev"]["empty"] == ["decision-missed"]
    assert result["candidate"]["status"] == "missing"
    assert len(result["ev"]["files"]) == 4
    assert preflight.scan(roots) == snapshot
    verify(result["source"])
    verify(result["prepared"])
    confounds.write_text("mutated upstream input")
    with pytest.raises(ValueError, match="Changed"):
        verify(result["source"])
