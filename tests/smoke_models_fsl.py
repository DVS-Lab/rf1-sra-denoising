"""Optional real FSL smoke on synthetic images, separate from portable pytest.

Run in an FSL environment with the local shell fsl_sub backend. No AFNI, BIDS
or project derivatives are required. Outputs remain in a new private directory.
"""
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "code"))
from common import WORK, single_thread

single_thread()
import nibabel as nib
import numpy as np

import models


def run(command, directory):
    with (directory / "smoke.log").open("a") as log:
        subprocess.run(command, cwd=directory, stdout=log, stderr=subprocess.STDOUT, check=True)


def main():
    config = subprocess.check_output(["fsl_sub", "--show_config"], text=True)
    if not re.search(r"^method:\s+shell\s*$", config, re.M):
        raise RuntimeError("This smoke test requires local synchronous FSL execution")
    WORK.mkdir(exist_ok=True)
    root = Path(tempfile.mkdtemp(prefix="synthetic-fsl-", dir=WORK))
    print("Synthetic inputs, FEAT designs, logs and outputs in", root, flush=True)
    rng = np.random.default_rng(234)
    n = 160
    mask = np.sum(np.mgrid[-16:16, -16:16, -16:16] ** 2, axis=0) < 14 ** 2
    image = rng.normal(500, 4, (*mask.shape, n)).astype(np.float32) * mask[..., None]
    bold = root / "phantom.nii.gz"
    data = nib.Nifti1Image(image, np.diag([4, 4, 4, 1]))
    data.header.set_zooms([4, 4, 4, 1.615])
    data.header.set_xyzt_units("mm", "sec")
    nib.save(data, bold)
    version = (Path(os.environ["FSLDIR"]) / "etc/fslversion").read_text().strip()
    checks = {"fsl": version, "designs": {}, "l1": {}, "l2": {}}
    parents = {}
    destination = root / "ses-synthetic"
    destination.mkdir()
    for task, names in models.LABELS.items():
        for i in (1, 2):
            name = f"{task}-{i}"
            folder = root / name
            folder.mkdir()
            chosen = [ev for ev in names if i == 2 or ev not in models.OPTIONAL]
            lines = ["onset\tduration\ttrial_type"]
            for j, label in enumerate(rng.permutation(chosen * 4)):
                lines.append(f"{j * 4 + rng.random():.3f}\t1\t{label}")
            events = folder / "events.tsv"
            events.write_text("\n".join(lines) + "\n")
            row = dict(task=task, run=str(i), events=str(events), bold=str(bold), tr=1.615, nvols=n)
            ev = models.prepare_events(row, folder / "ev")
            conf = folder / "nuisance.tsv"
            nuisance = rng.normal(3, 0.5, (n, 9))
            nuisance[:, 7] = np.cos(np.arange(n) / 120)
            nuisance[:, 8] = np.arange(n) == 0
            np.savetxt(conf, nuisance, delimiter="\t")
            output = destination / f"L1_task-{task}_ses-synthetic_model-1_type-act_run-{i}_smTo-6.feat"
            fsf = folder / "design.fsf"
            models.render_l1(row, ev, bold, conf, output, fsf)
            run(["feat_model", str(folder / "design"), str(conf)], folder)
            checks["designs"][name] = models.check_design(row, ev, conf, folder / "design")
            if i == 2 and task.endswith("doors"):
                continue
            run(["feat", str(fsf)], folder)
            models.link_identity(output)
            checks["l1"][name] = models.validate_l1(row, ev, conf, output)
            parents[task, i] = output
            print("Validated L1", name, flush=True)
    for measure in models.MEASURES:
        inputs = ([parents["socialdoors", 1], parents["doors", 1]] if measure == "combineddoors"
                  else [parents[measure, 1], parents[measure, 2]])
        folder = root / f"fixed-{measure}"
        folder.mkdir()
        output = folder / f"{measure}.gfeat"
        fsf = folder / "design.fsf"
        models.render_l2(measure, inputs, output, fsf)
        run(["feat", str(fsf)], folder)
        checks["l2"][measure] = models.validate_l2(measure, inputs, output)
        print("Validated L2", measure, flush=True)
    (root / "validation.json").write_text(json.dumps(checks, indent=2) + "\n")


if __name__ == "__main__":
    main()
