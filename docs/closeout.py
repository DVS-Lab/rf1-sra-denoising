"""Detached, restartable Linux2 closeout. No permutation submission path."""
from __future__ import annotations

import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
import traceback

import common as c
import closeout_p3 as p3
import closeout_release as release

PKG = Path(__file__).resolve().parents[1]
TASKS = release.TASKS
PLAN = "2f948ef79ac5d419"
# The completed extractions belong to this analysis revision, independent of rendering fixes.
REPORT_SOURCE = "c8e89db9b2ee628c2c5477125b44050b43084315"
FINISHED = "Reports verified on main | P3 fits complete | new permutations deferred"
log = lambda *args: print(time.strftime("%F %T"), *args, flush=True)


def verify_source(base, revision):
    """Never mix analysis code from a frozen checkout with an unpinned release."""
    if not re.fullmatch("[a-f0-9]{40}", revision):
        raise ValueError("Invalid package revision")
    release.check_destination(base)
    for sub in ("code","docs","templates","config","reports/p2-nacc","reports/randomise","reports/p01-group.html"):
        tree = c.git("ls-tree","-r",revision,"--",sub,root=base)
        if not tree:
            raise ValueError("Missing analysis source")
        for line in tree.splitlines():
            info, path = line.split("\t")
            blob = info.split()[2]
            file = c.safe_child(PKG, path)
            if c.git("hash-object","--no-filters",str(file),root=base) != blob:
                raise ValueError("Package differs from pinned revision")
    if p3.current(base).name != PLAN:
        raise ValueError("Wrong original cohort")


def status(root, runner):
    info = p3.read_if(root/"state.json")
    print("Closeout", info.get("stage","not started"), "|", "active" if p3.held(root/"lock") else "inactive")
    print("Private log", root/"run.log")
    if (root/"run.log").is_file() and info.get("stage") != FINISHED:
        with (root/"run.log").open("rb") as f:
            f.seek(max(0, f.seek(0,2)-4096))
            print("\n".join(f.read().decode(errors="replace").splitlines()[-3:]))
    if (runner/"work/current.json").is_file():
        state, q = p3.phase(p3.current(runner))
        print("P3",state,"| last worker counts", {k:q.get(k) for k in
              ("completed","new_fits","active","ready","failures","review","eta_minutes")})
        print("Private P3 log", root/"p3.log")
    else:
        print("P3 checkout or plan missing. Original diagnostics remain available.")
    for mode in release.MODES:
        if (root / (mode+".published")).exists():
            print("Published", mode, (root / (mode+".published")).read_text().strip())


def plot_python(fsl):
    for exe in dict.fromkeys([sys.executable, str(fsl/"bin/python"), shutil.which("python3")]):
        if exe and Path(exe).is_file() and subprocess.run(
                [exe,"-B","-c","import matplotlib.pyplot, numpy, PIL.Image"], stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0:
            return exe
    raise RuntimeError("Need an existing Python with Matplotlib, NumPy and Pillow for rendering")


def stage(root, text):
    c.write(root/"state.json", dict(stage=text))
    log(text)


def sample(root, cohort, rois, run=None):
    import resources
    import closeout_data as data
    result = {}
    budget = resources.Budget(dict(output=root,scratch=root), "auto", 2, 8, None, None)
    for task in TASKS:
        stage(root, f"{cohort.name} | checking {task}")
        directory = root / cohort.name
        old = directory / task / "sources.json"
        if old.exists():
            # Only the files used by this task. No new scans of unrelated FEAT directories.
            import randomise_group as rg
            rg.cached(old.parent)
            states = c.read(old)
            def verify(item):
                k,v = item
                c.verify({k:v})
            with ThreadPoolExecutor(max_workers=6) as pool:
                list(pool.map(verify, states.items()))
        while True:
            s = budget.snapshot()
            if s["available_bytes"] >= 6*c.GIB and not (s["memory_stall_percent"] or 0) >= 5:
                break
            log("Waiting for RAM headroom before opening paired images")
            time.sleep(30)
        workers = max(1,min(8, s["usable_cpus"]//4, s["available_bytes"]//(2*c.GIB)))
        if (s["io_stall_percent"] or 0) > 10:
            workers = min(workers,3)
        result[task] = data.read_task(directory,cohort,task,rois,workers,run)
    return result


def merge(*groups):
    result = defaultdict(list)
    for tables in groups:
        for key, rows in tables.items():
            result[key].extend(rows)
    return dict(result)


def diagnostics(root, run, records, rois, atlas):
    import closeout_brain as brain
    import closeout_stats as stats
    stage(root,"Independent P2 spatial audit and original cluster validation")
    result = brain.verify_tables(run, root/"original", "original", atlas, rois, PKG/"reports/randomise")
    more = defaultdict(list)
    for task, visits in records.items():
        rows = c.read(root/"original"/task/"diagnostics.json")
        for name, entries in rows.items():
            more[name].extend(dict(measure=task,**row) for row in entries)
        stats.temporal(dict(sample="original", measure=task),visits,more["temporal"])
        log(task, release.report.spatial_text(rows_with_measure(more, task),task))
    return merge(result, more)


def rows_with_measure(tables, task):
    return {k:[r for r in rows if r["measure"] == task] for k,rows in tables.items()}


def plate_background(fsl, rois):
    import nibabel as nib
    import numpy as np
    import p01_group as group
    reference = nib.load(fsl/"data/standard/MNI152_T1_1mm_brain.nii.gz")
    expected = [[-1,0,0,90],[0,1,0,-126],[0,0,1,-72],[0,0,0,1]]
    if reference.shape != (182,218,182) or not np.allclose(reference.affine,expected,rtol=0,atol=1e-4):
        raise ValueError("Unexpected MNI152 anatomical underlay")
    t1 = np.asarray(reference.dataobj)
    regions = sum((i+1)*rois[k].any(axis=0) for i,k in enumerate(("nacc","caudate","putamen","pallidum")))
    return dict(grid=group.AFFINE, standard=reference.affine, t1=t1, labels=regions,
                brightness=np.percentile(t1, 99.9))


def plate_input(directory, root, mode, fsl, run, rois, tables):
    import numpy as np
    import closeout_data as data
    import closeout_shift as shift
    from randomise_stats import image
    background = plate_background(fsl, rois)
    c.write(directory/"tables.json",tables)
    for task in TASKS:
        arrays = dict(background, search=image(run/"inputs"/task/"mask.nii.gz"))
        for name in (["original","four"] if mode=="final" else ["original"]):
            cohort = root/name/task
            keys = ["coverage","P0","P1","P2",*data.OLD]
            if name=="four":
                keys.extend(["P3",*data.NEW])
            elif mode=="p2-spatial":
                keys.extend([*shift.DIAGNOSTICS,"fixed_support"])
            for key in keys:
                arrays[("" if name=="original" else "four_")+key] = image(cohort/(key+".nii.gz"))
        for pair in data.OLD:
            target = run/"results"/f"{task}_{pair}"
            arrays[pair+"_t"] = image(target/"t.nii.gz")
            arrays[pair+"_corrected"] = image(target/"t_nine05.nii.gz")
        np.savez(directory/(task+".npz"),**arrays)


def publish(root, base, rev, mode, tables, fsl, run, rois):
    stage(root, f"{mode} | validating aggregate cells")
    tables = {k:tables[k] for k in release.names(mode)[0]}
    release.validate(tables,mode)
    destination = root/mode
    if destination.exists():
        files = {str(p.relative_to(destination)):p.read_bytes() for p in destination.rglob("*") if p.is_file()}
        release.check(mode,files)
        plates = {k:files["figures/"+k+".png"] for k in release.names(mode)[1]}
        if files != release.render(mode,tables,plates):
            raise ValueError("Saved analysis differs from current results")
    else:
        stage(root,f"{mode} | rendering verified group images")
        with tempfile.TemporaryDirectory(dir=root) as tmp:
            source, output = Path(tmp), Path(tmp)/"output"
            output.mkdir()
            plate_input(source,root,mode,fsl,run,rois,tables)
            subprocess.run([plot_python(fsl),"-B",str(PKG/"docs/closeout_plots.py"),
                            mode,str(source),str(output)],check=True)
            plates = {k:(output/(k+".png")).read_bytes() for k in release.names(mode)[1]}
            files = release.render(mode,tables,plates)
            release.check(mode,files)
            draft = source/"ready"
            for name,blob in files.items():
                path = draft/name
                path.parent.mkdir(parents=True,exist_ok=True)
                path.write_bytes(blob)
            draft.rename(destination)
    stage(root,f"{mode} | publishing approved aggregate files")
    commit = release.publish(base,mode,files,rev)
    (root/(mode+".published")).write_text(commit+"\n")
    log("Verified on GitHub",commit,"reports/"+mode+"/report.html")


def private_plots(directory, records, fsl):
    import closeout_data as data
    import closeout_stats as stats
    pairs = data.OLD if directory.name == "original" else data.OLD | data.NEW
    for task, visits in records.items():
        people = [(r,stats.measurement(r)) for r in visits if "nacc" in r["regions"]]
        payload = {}
        for label,(a,b) in pairs.items():
            xy = stats.average((r["subject"], v[[b,a]]) for r,v in people)
            _, model = stats.regress([(r,v[a]-v[b]) for r,v in people])
            payload[label] = dict(xy=xy.tolist(),model=[v.tolist() for v in model] if model else None)
        c.write(directory/("private-"+task+".json"),payload)
    subprocess.run([plot_python(fsl),"-B",str(PKG/"docs/closeout_plots.py"),
                    "private",str(directory),str(directory)],check=True)


def analysis_key(cohort, target):
    return c.digest([cohort.key, [c.sha(target/task/"complete.json") for task in TASKS]])


def analyze(root, cohort, records, prior, fsl, native=None):
    import closeout_masks as masks
    import closeout_stats as stats
    import randomise_group as rg
    target = root/cohort.name
    stage(root,f"{cohort.name} | ROI, age, stability, precision and anatomy")
    key = analysis_key(cohort, target)
    checkpoint = target/"analysis"
    if rg.cached(checkpoint):
        if c.read(checkpoint/"key.json") != key:
            raise ValueError("Different cohort for the saved statistics")
        tables, native = c.read(checkpoint/"tables.json"), c.read(checkpoint/"native.json")
    else:
        temp = rg.staging(checkpoint)
        tables = stats.summarize(cohort.name,records,prior,cohort.counts)
        if cohort.name == "original":
            stats.verify_prior(tables,PKG/"reports")
        if native is None or not all(m in native for rows in records.values() for r in rows for m in r["members"]):
            stage(root,"Auditing native mask availability and provenance")
            native = masks.audit(target,cohort,records,fsl)
        tables.update(masks.summarize(cohort.name,records,native))
        c.write(temp/"tables.json",tables)
        c.write(temp/"native.json",native)
        c.write(temp/"key.json",key)
        rg.commit(temp,checkpoint,dict(key=key))
    stats.review(tables)
    if cohort.name == "original":
        stats.verify_prior(tables,PKG/"reports")
    if not all((target/("private-"+task+".png")).is_file() for task in TASKS):
        private_plots(target,records,fsl)
    return tables,native


def saved_tables(root, cohort, rois):
    """Require the completed group products and the statistics derived from exactly them."""
    import closeout_data as data
    import closeout_stats as stats
    import randomise_group as rg
    target = root/cohort.name
    for task in TASKS:
        items = cohort.groups[task]
        expected = dict(key=data.extraction_key(cohort, task, rois),
                        people=len({item[0] for item in items}), visits=len(items))
        if rg.cached(target/task) != expected:
            raise ValueError(f"Missing or mismatched {cohort.name} group checkpoint for {task}")
    checkpoint = target/"analysis"
    key = analysis_key(cohort, target)
    if rg.cached(checkpoint) != dict(key=key) or c.read(checkpoint/"key.json") != key:
        raise ValueError(f"Missing or mismatched {cohort.name} analysis checkpoint")
    tables = c.read(checkpoint/"tables.json")
    stats.review(tables)
    if cohort.name == "original":
        stats.verify_prior(tables, PKG/"reports")
    return tables


def reports_only(base, runner, root, rev):
    """Render the two pending reports. There is no fallback to fitting or extraction."""
    import closeout_brain as brain
    import closeout_data as data
    import collect_randomise as collector
    import randomise_group as rg
    stage(root, "Checking saved group maps, handoffs and aggregate tables")
    folder = p3.current(base)
    run_dir = brain.original(folder)
    meta, _ = collector.verify(run_dir/"results")
    fsl = Path(os.environ["FSLDIR"])
    rois, atlas = data.atlas(fsl)
    if meta["atlas"] != atlas or any(rg.cached(run_dir/"inputs"/t) != meta["measures"][t] for t in TASKS):
        raise ValueError("Atlas or saved search inputs changed")
    directory = root/"p2-spatial"
    files = {str(p.relative_to(directory)):p.read_bytes() for p in directory.rglob("*") if p.is_file()}
    if files.get("SHA256SUMS", b"").decode().strip() != c.git("show", rev+":reports/p2-spatial/SHA256SUMS", root=base):
        raise ValueError("Expected the published spatial diagnostic for the saved analysis")
    diag = release.check("p2-spatial", files)
    del diag["temporal"]  # Included in the original analysis checkpoint.
    original = saved_tables(root, data.Cohort(folder), rois)
    four = saved_tables(root, data.Cohort(folder, p3.current(runner)), rois)
    initial = merge(diag, original)
    publish(root, base, rev, "final", merge(initial, four), fsl, run_dir, rois)
    publish(root, base, rev, "initial", initial, fsl, run_dir, rois)
    stage(root, FINISHED)


def start_p3(root, runner, folder, rev, fd):
    stage(root,"Checking P3 status independently of the spatial audit")
    if p3.inspect(p3.current(runner),folder):
        return None
    with (root/"p3.log").open("a") as stream:
        proc = subprocess.Popen([sys.executable,"-B",str(PKG/"docs/closeout_p3.py"),str(runner),str(folder),rev],
                                pass_fds=(fd,),stdin=subprocess.DEVNULL,stdout=stream,stderr=subprocess.STDOUT)
    log("P3 supervisor PID",proc.pid,"| waiting for any active holder before resuming")
    return proc


def wait_p3(root, runner, proc):
    if proc is None:
        return True
    folder = p3.current(runner)
    stage(root,"Original reporting complete | waiting for the P3 handoff")
    while proc.poll() is None:
        state, q = p3.phase(folder)
        log("P3",state,"| latest", {k:q.get(k) for k in ("completed","active","ready","failures","review","eta_minutes")})
        try:
            proc.wait(timeout=90)
        except subprocess.TimeoutExpired:
            pass
    return proc.returncode == 0


def run(base, runner, root, rev, fd):
    import closeout_data as data
    import closeout_brain as brain
    import collect_randomise as collector
    folder = p3.current(base)
    proc = None
    try:
        proc = start_p3(root,runner,folder,rev,fd)
        available = True
    except Exception:
        traceback.print_exc()
        log("P3 blocked. Continuing original reporting.")
        available = False
    fsl = Path(os.environ["FSLDIR"])
    stage(root,"Checking original handoff and saved randomise receipts")
    original = data.Cohort(folder)
    if original.original["code"] != {k:c.git("rev-parse","HEAD:"+k,root=base) for k in original.original["code"]}:
        raise ValueError("Original fit definitions changed")
    run_dir = brain.original(folder)
    meta,_ = collector.verify(run_dir/"results")
    collector.validate(run_dir/"results",meta)
    rois, atlas = data.atlas(fsl)
    records = sample(root,original,rois,run_dir)
    diag = diagnostics(root,run_dir,records,rois,atlas)
    errors = []
    def attempt(mode,tables):
        try:
            publish(root,base,rev,mode,tables,fsl,run_dir,rois)
        except Exception:
            traceback.print_exc()
            log(mode,"release stopped. Retaining validated checkpoints.")
            errors.append(mode)
    attempt("p2-spatial",diag)
    brain.archive(root/"original-group.zip",dict(original=root/"original"),dict(original=run_dir))
    baseline,native = analyze(root,original,records,records,fsl)
    original_tables = merge({k:v for k,v in diag.items() if k!="temporal"},baseline)
    if not available or (proc and proc.poll()!=0) or (root/"initial").exists():
        attempt("initial",original_tables)
    if not available or not wait_p3(root,runner,proc):
        raise RuntimeError("P3 incomplete. See p3.log for the scoped failure. No additional permutations submitted.")
    stage(root,"Checking final P3 handoff and exact four-pipeline membership")
    extra = data.Cohort(folder,p3.current(runner))
    four = sample(root,extra,rois)
    follow,_ = analyze(root,extra,four,records,fsl,native)
    all_tables = merge(original_tables,follow)
    attempt("final",all_tables)
    brain.archive(root/"matched-group.zip",dict(original=root/"original",four=root/"four"),dict(original=run_dir))
    if errors:
        raise RuntimeError("Publication incomplete for "+", ".join(errors)+". Rerun to resume.")
    stage(root, FINISHED)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base",type=Path)
    parser.add_argument("revision")
    parser.add_argument("--status",action="store_true")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--reports-only", action="store_true",
                      help="Publish from the completed RF1 checkpoints without running analyses")
    mode.add_argument("--worker",type=int,help=argparse.SUPPRESS)
    args = parser.parse_args()
    os.umask(0o077)
    base,rev = args.base.resolve(strict=True),args.revision
    runner = base.with_name(base.name+"-p3").resolve()
    source = REPORT_SOURCE if args.reports_only else rev
    root = c.safe_child(base/"work","closeout-"+PLAN+"-"+source[:12])
    if args.status or p3.held(root/"lock") and args.worker is None:
        status(root,runner)
        return
    if args.worker is not None:
        os.fstat(args.worker)
        try:
            log("Pinned closeout",rev,"| permutation testing deferred")
            run(base,runner,root,rev,args.worker)
        except Exception:
            traceback.print_exc()
            stage(root,"Stopped | see private log | rerun the same block after resolving the reported issue")
            sys.exit(1)
        return
    verify_source(base,rev)
    if not os.environ.get("FSLDIR"):
        raise ValueError("Use the original FSL-enabled shell")
    if args.reports_only:
        if not root.is_dir():
            raise ValueError("Completed closeout directory missing. No analyses started.")
        os.environ.update(MPLCONFIGDIR=str(root/"mpl"), MPLBACKEND="Agg")
        with c.lock(root/"lock"):
            try:
                reports_only(base, runner, root, rev)
            except Exception:
                stage(root, "Report publication stopped | saved analysis retained")
                raise
        return
    root.mkdir(exist_ok=True)
    if (runner/"work/current.json").is_file():
        state, q = p3.phase(p3.current(runner))
        print("P3",state,"| last worker sample", {k:q.get(k) for k in ("completed","active","ready","failures","review")})
    if (root/"final.published").exists() and p3.read_if(root/"state.json").get("stage","").startswith("Reports verified"):
        status(root,runner)
        return
    with c.lock(root/"lock") as fd, (root/"run.log").open("a") as stream:
        proc = subprocess.Popen([sys.executable,"-B",str(Path(__file__).resolve()),str(base),rev,"--worker",str(fd)],
                                pass_fds=(fd,), cwd=base, stdin=subprocess.DEVNULL, stdout=stream,
                                stderr=subprocess.STDOUT, start_new_session=True,
                                env=dict(os.environ,MPLCONFIGDIR=str(root/"mpl"),MPLBACKEND="Agg",
                                         GIT_TERMINAL_PROMPT="0"))
    print("Detached closeout PID",proc.pid,"| no permutation submissions")
    print("Private logs",root/"run.log","and",root/"p3.log")
    print("Paste the same block to check status or resume. GitHub receives aggregate releases only.")


if __name__ == "__main__":
    main()
