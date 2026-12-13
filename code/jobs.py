"""One owned smoothing cache per source, one immutable FEAT attempt per job."""
from __future__ import annotations

from dataclasses import dataclass, field
import os
from pathlib import Path
import subprocess
import tempfile
import time

import models
import spatial
from common import PROJECT, digest, freeze, lock, read, safe_child, sha, verify, write


@dataclass
class Job:
    stage: str
    key: str
    output: Path
    row: dict
    signature: str
    pipeline: str = ""
    parents: list = field(default_factory=list)
    checking: bool = False

    @property
    def marker(self):
        return self.output.parent / (self.output.name + ".complete.json")

    @property
    def identity(self):
        return dict(stage=self.stage, key=self.key, input_fingerprint=self.signature,
                    output=str(self.output))


def smooth_job(plan, row):
    candidate = row["candidate"]
    signature = digest([candidate["source"], candidate.get("output"), candidate["status"],
                        candidate.get("metadata_sha256"),
                        {k: plan["tools"]["tools"][k] for k in spatial.TOOLS},
                        [sha(PROJECT / "code" / f) for f in
                         ("spatial.py", "measure_smoothness.sh", "smooth_to_target.sh")]])
    output = safe_child(plan["roots"]["output"], "smoothed", row["id"], signature[:16])
    return Job("smoothing", "smooth-" + row["id"], output, row, signature)


def l1_job(plan, row, pipeline, smooth):
    stem = f"L1_task-{row['task']}_{row['session']}_model-1_type-act_run-{row['run']}_smTo-6.feat"
    output = safe_child(plan["roots"]["output"], plan["id"], "fsl", pipeline,
                        row["subject"], row["session"], stem)
    key = "l1-" + pipeline[:2] + "-" + row["id"]
    return Job("l1", key, output, row, digest([plan["id"], key, smooth["seal"], row["prepared"]]),
               pipeline, [smooth])


def l2_job(plan, estimate, valid):
    p, mid = estimate["pipeline"], estimate["membership"]
    session, measure = estimate["session"], estimate["reward_measure"]
    name = f"L2_task-{measure}_{session}_model-1_type-act_smTo-6.gfeat"
    output = safe_child(plan["roots"]["output"], plan["id"], "fsl", p, estimate["subject"],
                        session, "set-" + mid, name)
    key = "l2-" + p[:2] + "-" + mid
    parents = [valid[m, p] for m in estimate["members"]]
    return Job("l2", key, output, estimate, digest([plan["id"], key, [m["seal"] for m in parents]]),
               p, parents)


def unseal(path):
    data = read(path)
    if digest({k: v for k, v in data.items() if k != "seal"}) != data.get("seal"):
        raise ValueError("Invalid completion seal")
    return data


def verify_products(marker):
    """Use version hints only from a checked receipt. Older receipts use full checks."""
    verify(marker["products"], versions=marker.get("product_versions"))


def verify_dependencies(job):
    if job.stage != "l2":
        verify(job.row["source"])
        verify(job.row["prepared"])
    for parent in job.parents:
        if unseal(parent["marker"]) != parent:
            raise ValueError("Parent receipt changed")
        verify_products(parent)
        if job.stage == "l1":
            spatial.validate(job.row, parent["result"])


def archive(job):
    if job.marker.exists() or job.marker.is_symlink() or job.output.is_symlink():
        raise ValueError("Refusing archival of a marked output or symlink")
    if job.output.exists():
        destination = safe_child(job.output.parent, "archives", f"{job.output.name}-{time.time_ns()}")
        destination.parent.mkdir(exist_ok=True)
        job.output.rename(destination)


def fitted_products(stage, result, output, rendered, *, versions=None):
    directories = {output, Path(result["feat_directory"])}
    paths = {rendered, output / "design.fsf"}
    for d in directories:
        paths.update(p for p in [d / "design.mat", d / "design.con", d / "design.grp",
                                 d / "mask.nii.gz", d / "mean_func.nii.gz"] if p.is_file())
        for pattern in ("cope*.nii.gz", "varcope*.nii.gz", "zstat*.nii.gz", "tdof*.nii.gz", "dof"):
            paths.update((d / "stats").glob(pattern))
    paths.update(v for k, v in result.items() if k.endswith("_path") and v)
    if stage == "l1":
        paths.update([output / "confoundevs.txt", output / "reg/example_func2standard.mat",
                      output / "reg/standard2example_func.mat"])
    return freeze(sorted(map(str, paths)), versions=versions)


def fit(job, attempt, rendered, fds):
    row = job.row
    if job.stage == "l1":
        conf = row["nuisance"]["variants"][job.pipeline]["path"]
        bold = job.parents[0]["result"]["bold"]
        models.render_l1(row, row["ev"], bold, conf, job.output, rendered)
    else:
        models.render_l2(row["reward_measure"], [p["output"] for p in job.parents],
                         job.output, rendered)
    with (attempt / "feat.log").open("x") as log:
        subprocess.run(["feat", str(rendered)], cwd=attempt, check=True, stdout=log,
                       stderr=subprocess.STDOUT, pass_fds=fds)
    if job.stage == "l1":
        models.link_identity(job.output)


def execute(plan, job, attempt, retry, inherited):
    """Must run in its own process, with the project locks inherited by children."""
    output, row = job.output, job.row
    safe_child(plan["roots"]["output"], output)
    with lock(safe_child(output.parent, "." + output.name + ".lock")) as fd:
        fds = (*inherited, fd)
        os.environ["DEN_LOCK_FDS"] = ",".join(map(str, fds))
        verify_dependencies(job)
        if job.marker.is_symlink():
            raise ValueError("Unsafe completion marker")
        old = unseal(job.marker) if job.marker.exists() else None
        rendered = attempt / "design.fsf"
        if old is not None:
            if any(old[k] != v for k, v in job.identity.items()):
                raise ValueError("Output belongs to a different job or parent set")
            verify_products(old)
            if job.stage != "smoothing":
                rendered = Path(old["rendered"])
        elif job.checking:
            raise ValueError("No validated completion marker")
        else:
            if retry:
                archive(job)
            if output.exists():
                raise FileExistsError("Unmarked output, inspect and retry only this job")
            scratch = safe_child(plan["roots"]["scratch"], "rf1-sra-denoising", plan["id"])
            scratch.mkdir(parents=True, exist_ok=True)
            os.environ["TMPDIR"] = tempfile.mkdtemp(prefix=job.key + "-", dir=scratch)
            write(attempt / "started.json", dict(**job.identity, scratch=os.environ["TMPDIR"]))
            if job.stage == "smoothing":
                output.mkdir()
                result = spatial.ensure(row, row["candidate"], output)
            else:
                fit(job, attempt, rendered, fds)
        versions = {}
        if job.stage == "smoothing":
            if old is not None:
                result = old["result"]
            spatial.validate(row, result)
            products = freeze([result["bold"]])
        else:
            if job.stage == "l1":
                files = row["nuisance"]["variants"][job.pipeline]
                linked = dict(row, smoothed_bold=job.parents[0]["result"]["bold"])
                result = models.validate_l1(linked, row["ev"], files["path"], output)
            else:
                result = models.validate_l2(row["reward_measure"], [p["output"] for p in job.parents], output)
            products = fitted_products(job.stage, result, output, rendered, versions=versions)
        if old is not None:
            if old["result"] != result or old["products"] != products:
                raise ValueError("Fitted result differs from validated receipt")
            return old
        verify_dependencies(job)
        marker = dict(**job.identity, marker=str(job.marker), plan=plan["id"],
                      revision=plan["revision"], result=result, products=products,
                      parents=[p["marker"] for p in job.parents],
                      rendered=None if job.stage == "smoothing" else str(rendered))
        if versions:
            marker["product_versions"] = versions
        marker["seal"] = digest(marker)
        write(job.marker, marker)
        return marker
