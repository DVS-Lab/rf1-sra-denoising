"""Portable synthetic EV, model, map and fixed-effect validation."""
import csv
import io
import shutil
from pathlib import Path

import nibabel as nib
import numpy as np
import pytest

import models


def events(tmp_path, task="doors", optional=False):
    path = tmp_path / "events.tsv"
    labels = [label for label in models.LABELS[task] if optional or label not in models.OPTIONAL]
    path.write_text("onset\tduration\ttrial_type\n" + "".join(
        f"{i + 0.5}\t0.75\t{label}\n" for i, label in enumerate(labels)))
    row = dict(task=task, run="1", events=str(path), nvols=70, tr=1.615,
               bold=str(tmp_path / "bold.nii.gz"))
    return row, models.prepare_events(row, tmp_path / "ev")


@pytest.mark.parametrize("task", models.LABELS)
@pytest.mark.parametrize("optional", (False, True))
def test_canonical_ev_order_timing_empty_slots_and_fsf(tmp_path, task, optional):
    row, ev = events(tmp_path, task, optional)
    assert models.prepare_events(row, tmp_path / "ev") == ev
    fsf = tmp_path / "render.fsf"
    bold = tmp_path / "smoothToFWHM6_bold.nii.gz"
    conf = tmp_path / "nuisance.tsv"
    models.render_l1(row, ev, bold, conf, tmp_path / "run.feat", fsf)
    settings = models._settings(fsf.read_text())
    assert settings["fmri(smooth)"] == "0"
    assert settings["fmri(norm_yn)"] == "0"
    assert settings["fmri(prewhiten_yn)"] == settings["fmri(confoundevs)"] == "1"
    assert settings["feat_files(1)"] == str(bold)
    assert settings["confoundev_files(1)"] == str(conf)
    assert settings["fmri(temphp_yn)"] == "0"
    assert settings["fmri(paradigm_hp)"] == ("200" if task == "sharedreward" else "100")
    present = 0
    for i, label in enumerate(models.LABELS[task], 1):
        file = Path(ev["files"][i - 1])
        empty = not optional and label in models.OPTIONAL
        assert (label in ev["empty"]) == empty
        assert settings[f"fmri(shape{i})"] == ("10" if empty else "3")
        assert settings[f"fmri(custom{i})"] == str(file)
        assert settings[f"fmri(tempfilt_yn{i})"] == "0"
        assert settings[f"fmri(convolve{i})"] == "3"
        if empty:
            assert file.stat().st_size == 0
        else:
            np.testing.assert_allclose(np.loadtxt(file), [present + 0.5, 0.75, 1])
            present += 1


def test_trust_observed_only(tmp_path):
    data = ["onset\tduration\ttrial_type\ttrial_id\ttrust_value\treciprocate\tscheduled_reciprocation"]
    # The schedule cannot supply an experienced outcome or replace the trial_type.
    for i, partner in enumerate(("computer", "friend", "stranger")):
        for j, outcome in enumerate(("recip", "defect")):
            trial = 2 * i + j
            data.append(f"{trial * 4}\t1\tchoice_{partner}\t{trial}\t2\tn/a\trecip")
            data.append(f"{trial * 4 + 2}\t1\toutcome_{partner}_{outcome}\t{trial}\t2\t{outcome}\trecip")
    data.extend(["26\t1\tchoice_friend\t6\t0\tn/a\tdefect", "30\t3\tmissed_trial\t7\tn/a\tn/a\trecip"])
    path = tmp_path / "trust.tsv"
    row = dict(events=str(path), task="trust", run="1")
    path.write_text("\n".join(data))
    result = models.prepare_events(row, tmp_path / "ev")
    assert result["counts"]["choice_friend"] == 3
    assert all(result["counts"][name] == 1 for name in models.LABELS["trust"][3:])
    for trial in (6, 7):
        path.write_text("\n".join(data + [f"32\t1\toutcome_friend_recip\t{trial}\t2\trecip\trecip"]))
        with pytest.raises(ValueError, match="feedback"):
            models.prepare_events(row, tmp_path / "bad")
    path.write_text("\n".join(line for line in data if "outcome_friend_defect" not in line))
    with pytest.raises(ValueError, match="missing required EVs: outcome_friend_defect"):
        models.prepare_events(row, tmp_path / "bad")


def test_ev_corruption_and_invalid_duration(tmp_path):
    row, ev = events(tmp_path)
    fsf = tmp_path / "run.fsf"
    Path(ev["files"][0]).write_text("1 2 3\n")
    with pytest.raises(ValueError, match="differs from canonical"):
        models.render_l1(row, ev, row["bold"], tmp_path / "conf", tmp_path / "run.feat", fsf)
    with pytest.raises(ValueError, match="stale EV"):
        models.prepare_events(row, tmp_path / "ev")
    Path(row["events"]).write_text("onset\tduration\ttrial_type\n1\t-0.1\twin\n")
    with pytest.raises(ValueError, match="timing"):
        models.prepare_events(row, tmp_path / "bad")


def test_crosswalk_records_all_contrasts():
    text = (models.ROOT / "docs/contrast-crosswalk.tsv").read_text()
    assert text == models.crosswalk()
    rows = list(csv.DictReader(io.StringIO(text), delimiter="\t"))
    assert len(rows) == 60
    selected = [r for r in rows if r["primary_reward"] == "1"]
    assert [(r["acquired_task"], r["cope"], r["contrast_name"], r["contrast_vector"]) for r in selected] == [
        ("doors", "4", "win-loss", "[1,-1,0,0]"),
        ("socialdoors", "4", "win-loss", "[1,-1,0,0]"),
        ("sharedreward", "10", "rew-pun", "[-1,1,-1,1,-1,1,0,0,0,0,0,0,0,0]"),
        ("trust", "10", "rec-def", "[0,0,0,-1,1,-1,1,-1,1,0]"),
    ]
    assert all(r["contrast_scaling"] == "sum of three partner differences" for r in selected[2:])


def matrix(path, data, header=""):
    np.savetxt(path, data, header=header + "/Matrix", comments="")


def design(tmp_path, row, ev):
    task = row["task"]
    rng = np.random.default_rng(42)
    n = len(ev["files"])
    x = rng.normal(size=(row["nvols"], n + 7))
    for i, label in enumerate(models.LABELS[task]):
        if label in ev["empty"]:
            x[:, i] = 0
    x -= x.mean(axis=0)
    names, vectors = zip(*models._contract(task)[1])
    con = np.pad(np.array(vectors, dtype=float), ((0, 0), (0, 7)))
    header = "".join(f"/ContrastName{i}\t{name}\n" for i, name in enumerate(names, 1))
    matrix(tmp_path / "design.mat", x)
    matrix(tmp_path / "design.con", con, header)
    confounds = tmp_path / "confoundevs.txt"
    np.savetxt(confounds, x[:, n:] + 100)
    return confounds, con, header


def test_specific_empty_neutral_exception_and_actual_nuisance(tmp_path):
    row, ev = events(tmp_path, "sharedreward")
    conf, con, header = design(tmp_path, row, ev)
    con[6:9] = 0
    matrix(tmp_path / "design.con", con, header)
    result = models.check_design(row, ev, conf, tmp_path / "design")
    assert result["neutral_zeroed"] == [7, 8, 9]
    assert result["neutral_exceptions"] == [7, 8, 9, 20, 21, 22]
    con[19] = 0
    matrix(tmp_path / "design.con", con, header)
    with pytest.raises(ValueError, match="wrong fitted COPE20"):
        models.check_design(row, ev, conf, tmp_path / "design")
    np.savetxt(conf, np.loadtxt(conf)[:, ::-1])
    with pytest.raises(ValueError, match="fitted nuisance"):
        models.check_design(row, ev, conf, tmp_path / "design")


def image(path, value=1.0, shape=(2, 3, 4), affine=None):
    data = np.full(shape, value, dtype=np.float32)
    nib.save(nib.Nifti1Image(data, np.eye(4) if affine is None else affine), path)


def l1(tmp_path, task, monkeypatch):
    tmp_path.mkdir(exist_ok=True)
    fsl = tmp_path / "fsl"
    (fsl / "etc/flirtsch").mkdir(parents=True)
    np.savetxt(fsl / "etc/flirtsch/ident.mat", np.eye(4))
    monkeypatch.setenv("FSLDIR", str(fsl))
    row, ev = events(tmp_path, task)
    row["tr"] = 1.0
    image(row["bold"], shape=(2, 3, 4, row["nvols"]))
    out = tmp_path / "L1.feat"
    stats = out / "stats"
    stats.mkdir(parents=True)
    conf, _, _ = design(out, row, ev)
    models.render_l1(row, ev, row["bold"], conf, out, out / "design.fsf")
    image(out / "mean_func.nii.gz")
    image(out / "mask.nii.gz")
    models.link_identity(out)
    (stats / "dof").write_text("52\n")
    image(stats / "sigmasquareds.nii.gz")
    for i in range(1, models.NCON[task] + 1):
        for kind in ("cope", "varcope", "zstat"):
            image(stats / f"{kind}{i}.nii.gz")
    return row, ev, conf, out


def test_outputs_require_actual_design_and_maps(tmp_path, monkeypatch):
    args = l1(tmp_path, "doors", monkeypatch)
    out = args[-1]
    valid = models.validate_l1(*args)
    assert valid["rank"] == 10
    assert valid["dof"] == 52
    assert valid["residual_timeseries_path"] is None
    assert valid["cope_path"].endswith("stats/cope4.nii.gz")
    fsf = out / "design.fsf"
    text = fsf.read_text()
    fsf.write_text(text.replace("fmri(smooth) 0", "fmri(smooth) 6"))
    with pytest.raises(ValueError, match="fitted L1 FSF"):
        models.validate_l1(*args)
    fsf.write_text(text)
    varcope = out / "stats/varcope4.nii.gz"
    for value, error in [(np.nan, "nonfinite"), (0.0, "invalid variance"), (-1.0, "invalid variance")]:
        image(varcope, value)
        with pytest.raises(ValueError, match=error):
            models.validate_l1(*args)
    image(varcope, affine=np.diag([1, 2, 1, 1]))
    with pytest.raises(ValueError, match="geometry"):
        models.validate_l1(*args)


def test_l2_mask_ancestry_design_and_output_mapping(tmp_path, monkeypatch):
    social = l1(tmp_path / "social", "socialdoors", monkeypatch)[-1]
    doors = l1(tmp_path / "doors", "doors", monkeypatch)[-1]
    inputs = [social, doors]
    for p in inputs:
        (p / "reg_standard/stats").mkdir(parents=True)
        shutil.copy(p / "mask.nii.gz", p / "reg_standard")
        for kind in ("cope", "varcope"):
            shutil.copy(p / f"stats/{kind}4.nii.gz", p / "reg_standard/stats")
    out = tmp_path / "L2.gfeat"
    child = out / "cope4.feat"
    stats = child / "stats"
    stats.mkdir(parents=True)
    models.render_l2("combineddoors", inputs, out, out / "design.fsf")
    for directory in (out, child):
        matrix(directory / "design.mat", [[1], [1]])
        matrix(directory / "design.con", [[1]])
        matrix(directory / "design.grp", [[1], [1]])
    image(child / "mask.nii.gz")
    image(stats / "tdof_t1.nii.gz", 103)
    for kind in ("cope", "varcope", "zstat"):
        image(stats / f"{kind}1.nii.gz", 0.5 if kind == "varcope" else 1)
    for prefix in ("", "var_", "tdof_"):
        image(child / f"{prefix}filtered_func_data.nii.gz", 52 if prefix == "tdof_" else 1, (2, 3, 4, 2))
    result = models.validate_l2("combineddoors", inputs, out)
    assert result["cope_path"].endswith("cope4.feat/stats/cope1.nii.gz")
    assert result["source_cope"] == 4
    assert result["dof_path"].endswith("stats/tdof_t1.nii.gz")
    assert result["design_dof_path"] is None
    with pytest.raises(ValueError, match="parents"):
        models.validate_l2("combineddoors", inputs[::-1], out)
    matrix(child / "design.mat", [[1], [-1]])
    with pytest.raises(ValueError, match="wrong fixed-effects"):
        models.validate_l2("combineddoors", inputs, out)
    matrix(child / "design.mat", [[1], [1]])
    image(stats / "cope1.nii.gz", 100)
    with pytest.raises(ValueError, match="estimates differ"):
        models.validate_l2("combineddoors", inputs, out)


def test_l2_rejects_unmatched_fits_and_selects_only_target(tmp_path):
    def name(task, run=1, visit="ses-A"):
        return tmp_path / visit / f"L1_task-{task}_{visit}_model-1_type-act_run-{run}_smTo-6.feat"
    output = tmp_path / "combined.gfeat"
    fsf = tmp_path / "combined.fsf"
    for inputs in [[name("doors")], [name("doors"), name("doors")],
                   [name("socialdoors"), name("doors", visit="ses-B")],
                   [name("socialdoors"), name("trust")], [name("doors"), name("socialdoors")]]:
        with pytest.raises(ValueError):
            models.render_l2("combineddoors", inputs, output, fsf)
    models.render_l2("combineddoors", [name("socialdoors"), name("doors")], output, fsf)
    s = models._settings(fsf.read_text())
    assert s["fmri(mixed_yn)"] == "3"
    assert [s[f"fmri(copeinput.{i})"] for i in range(1, 5)] == ["0", "0", "0", "1"]
    models.render_l2("trust", [name("trust", r) for r in (1, 2, 3)], output, tmp_path / "trust.fsf")
    s = models._settings((tmp_path / "trust.fsf").read_text())
    assert s["fmri(copeinput.10)"] == s["fmri(evg3.1)"] == "1"
    assert s["fmri(npts)"] == "3"
