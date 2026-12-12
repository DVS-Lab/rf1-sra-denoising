"""Synthetic NIfTI files, historical receipt examples and stand-ins for AFNI."""
import csv
import json
import os
from pathlib import Path
import shutil

import nibabel as nib
import numpy as np
import pytest

import spatial as sp


def save(path, shape, value=1):
    nii = nib.Nifti1Image(np.full(shape, value, np.float32), sp.AFFINE)
    nii.header.set_xyzt_units("mm", "sec")
    nib.save(nii, path)


def write_json(path, data):
    path.write_text(json.dumps(data))


def write_tsv(path, row):
    with path.open("w", newline="") as f:
        writer = csv.DictWriter(f, delimiter="\t", fieldnames=list(row))
        writer.writeheader()
        writer.writerow(row)


@pytest.fixture
def run(tmp_path):
    roots = {k: str(tmp_path / k) for k in ("upstream", "sharedreward", "cache")}
    stem = "sub-Test_ses-02_task-sharedreward_run-1"
    folder = Path(roots["upstream"]) / "derivatives/fmriprep"
    folder.mkdir(parents=True)
    base = folder / f"{stem}_part-mag_space-MNI152NLin6Asym"
    bold, mask = f"{base}_desc-preproc_bold.nii.gz", f"{base}_desc-brain_mask.nii.gz"
    save(bold, (*sp.SHAPE, 3))
    save(mask, sp.SHAPE)
    row = dict(subject="sub-Test", session="ses-02", task="sharedreward", run="1",
               bold=bold, mask=mask, tr=1., nvols=3)
    return roots, row


@pytest.fixture
def completed(run, monkeypatch):
    roots, row = run
    ident = dict(subject="Test", session="02", task="sharedreward", run="1")
    key = "sub-Test_ses-02_task-sharedreward_run-1"
    root = Path(roots["upstream"]) / "derivatives/smoothness-evaluation-6mm-v1"
    run_dir = root / "runs" / key
    run_dir.mkdir(parents=True)
    (root / "code").mkdir()
    image = run_dir / f"{key}_space-MNI152NLin6Asym_desc-smoothToFWHM6_bold.nii.gz"
    save(image, (*sp.SHAPE, 3), 2)
    measured = str(root / "attempts/example" / image.name)
    write_json(root / "validation.json", dict(technical_complete=True, all_active_runs_within_target=False))
    wrappers = {}
    for name in sp.FROZEN:
        script = root / "code" / name
        script.write_text(f"# {name}")
        wrappers[name] = sp._digest(script)
    monkeypatch.setattr(sp, "FROZEN", wrappers)
    tools = {k: dict(path=f"/test/{k}", sha256="0" * 64) for k in sp.TOOLS}
    inputs = dict(input_bold=row["bold"], input_mask=row["mask"])
    hashes = {k: sp._digest(p) for k, p in inputs.items()}
    pre = dict(zip(sp.METRICS, (3, 3, 3, 3, .5, 2, 3, 7)), afni_version="synthetic")
    post = dict(pre, classic_fwhm_combined=6.7)
    plan_row = dict(**ident, **inputs, before=pre, evaluation_action="smooth", input_hashes=hashes)
    write_json(root / "plan.json", dict(schema=1, project=roots["upstream"], rows=[plan_row],
        blurmaster="default subset, identical to Shared Reward; no automatic bmall retry",
        tools=tools, wrappers=wrappers, target_mm=6.))
    pairs = {f"{key}_{m}": data[m] for key, data in (("before", pre), ("after", post)) for m in sp.METRICS}
    write_tsv(root / "run_results.tsv", dict(**ident, **inputs, **pairs, output_bold=str(image),
              status="outside_tolerance"))
    write_tsv(run_dir / "after.tsv", dict(**post, input=measured, mask=row["mask"]))
    write_json(run_dir / "receipt.json", dict(measured_path=measured, input_hashes=hashes,
               tools=tools, wrappers=wrappers, output_sha256=sp._digest(image), target_mm=6.,
               measurement_sha256=sp._digest(run_dir / "after.tsv")))
    return roots, row, image


def test_reuse_and_verified_cache(completed, monkeypatch, tmp_path):
    roots, row, image = completed
    candidate = sp.lookup(row, sp.index(roots))
    assert candidate["status"] == "reuse"
    assert candidate["outside_band"] and candidate["before"][sp.COMBINED] == 3.
    assert candidate["after"][sp.COMBINED] == 6.7
    assert Path(candidate["bold"]) == image
    assert len(list(Path(roots["cache"]).rglob("*.json"))) == 3
    prior = sp._digest

    def counted(path):
        assert not str(path).endswith(".nii.gz"), "Rehashed an unchanged NIfTI"
        return prior(path)

    monkeypatch.setattr(sp, "_digest", counted)
    assert sp.lookup(row, sp.index(roots)) == candidate
    assert sp.ensure(row, candidate, tmp_path / "not-used") == candidate
    assert not (tmp_path / "not-used").exists()
    sp.validate(row, json.loads(json.dumps(candidate)))


@pytest.mark.parametrize("file", ["bold", "mask", "output", "measurement", "receipt", "wrapper"])
def test_stale_files_not_reused(completed, file):
    roots, row, image = completed
    receipt = sp.lookup(row, sp.index(roots))
    path = {"bold": Path(row["bold"]), "mask": Path(row["mask"]), "output": image,
            "measurement": image.parent / "after.tsv", "receipt": image.parent / "receipt.json",
            "wrapper": image.parents[2] / "code/measure_smoothness.sh"}[file]
    st = path.stat()
    if file in {"bold", "mask", "output"}:
        data = bytearray(path.read_bytes())
        data[4] ^= 1  # gzip mtime field. Keep size and decompressed voxels unchanged.
        path.write_bytes(data)
        os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))
    else:
        path.write_text("changed")
    with pytest.raises(ValueError):
        sp.validate(row, receipt)
    assert sp.lookup(row, sp.index(roots))["status"] == "missing"


def test_harmonized_copy_requires_evaluation_lineage(completed):
    roots, row, image = completed
    index = sp.index(roots)
    copy = index["harmonized"] / "sub-Test/ses-02/func" / image.name
    copy.parent.mkdir(parents=True)
    shutil.copy(image, copy)
    assert sp.lookup(row, index)["bold"] == str(image)
    image.unlink()
    assert sp.lookup(row, index)["bold"] == str(copy)
    # Same grid and filename provide no evidence on their own.
    save(copy, (*sp.SHAPE, 3), 4)
    assert sp.lookup(row, index)["status"] == "missing"


def test_wrong_grid_or_ambiguous_source(run):
    roots, row = run
    index = sp.index(roots)
    with pytest.raises(ValueError, match="non-echo"):
        sp.lookup(dict(row, bold=row["bold"].replace("desc-preproc", "desc-smoothToFWHM6")), index)
    with pytest.raises(ValueError, match="non-echo"):
        sp.lookup(dict(row, run="2"), index)
    with pytest.raises(ValueError, match="TR"):
        sp.lookup(dict(row, tr=1.5), index)
    save(row["mask"], sp.SHAPE, 0)
    with pytest.raises(ValueError, match="mask"):
        sp.lookup(row, index)
    save(row["mask"], (2, 2, 2))
    with pytest.raises(ValueError, match="grid"):
        sp.lookup(row, index)


@pytest.fixture
def fake_afni(tmp_path, monkeypatch):
    programs = {
        "afni": 'echo "synthetic version"',
        "3dFWHMx": """
[[ "$#" == 8 && "$1 $2 $3 $5 $6 $7" == "-ShowMeClassicFWHM -detrend -mask -acf NULL -input" ]]
[[ -f "$4" && -f "$8" && "$OMP_NUM_THREADS" == 1 ]]
if [[ "$8" == *smoothToFWHM6* ]]; then
  echo '6 6 6 6.1'
else
  echo "3 3 3 ${TEST_BASELINE:-3.2}"
fi
echo '0.5 2 3 8.1'""",
        "3dBlurToFWHM": """
[[ "$#" == 9 && "$1 $2 $3 $4 $6 $8" == "-quiet -FWHM 6 -mask -input -prefix" ]]
[[ -f "$5" && "$7" == *_desc-preproc_bold.nii.gz && "$OMP_NUM_THREADS" == 1 ]]
cp "$7" "$9" """,
    }
    for name, body in programs.items():
        script = tmp_path / name
        script.write_text("#!/usr/bin/env bash\nset -euo pipefail\n" + body + "\n")
        script.chmod(0o700)
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    monkeypatch.setenv("AFNI_OMP_NUM_THREADS", "1")
    return tmp_path / "output"


@pytest.mark.parametrize("baseline", ["3.5", "5.9", "6", "6.6", "6.7", "nan"])
def test_command_contract(run, fake_afni, baseline, monkeypatch):
    roots, row = run
    monkeypatch.setenv("TEST_BASELINE", baseline)
    candidate = sp.lookup(row, sp.index(roots))
    assert candidate["status"] == "missing"
    if baseline in {"6.7", "nan"}:
        with pytest.raises(sp.NeedsReview if baseline == "6.7" else ValueError):
            sp.ensure(row, candidate, fake_afni)
        assert not (fake_afni / "blur").exists()
        if baseline == "6.7":
            assert (fake_afni / "before.tsv").exists()
        return
    receipt = sp.ensure(row, candidate, fake_afni)
    sp.validate(row, json.loads(json.dumps(receipt)))
    assert not receipt["outside_band"]  # ACF effective FWHM of 8.1 is diagnostic only.
    assert receipt["before"][sp.COMBINED] == float(baseline)
    if float(baseline) >= 6:
        assert receipt["status"] == "passthrough" and receipt["bold"] == row["bold"]
        assert not (fake_afni / "blur").exists()
    else:
        assert receipt["status"] == "generated" and receipt["bold"] != row["bold"]
        assert receipt["after"][sp.COMBINED] == 6.1
    with pytest.raises(FileExistsError):
        sp.ensure(row, candidate, fake_afni)


def test_cache_cannot_write_through_symlink(run):
    roots, _ = run
    private = Path(roots["cache"])
    private.mkdir()
    (private / "spatial-sha256").symlink_to(roots["upstream"], target_is_directory=True)
    with pytest.raises(ValueError, match="cache symlink"):
        sp.index(roots)


def test_reject_preproc_link_to_smoothed_input(run):
    roots, row = run
    source = Path(row["bold"])
    existing = source.with_name("smoothToFWHM6.nii.gz")
    source.rename(existing)
    source.symlink_to(existing)
    with pytest.raises(ValueError, match="already smoothed"):
        sp.lookup(row, sp.index(roots))
