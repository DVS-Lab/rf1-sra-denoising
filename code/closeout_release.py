"""Allow only fixed aggregate tables, generated group plates and deterministic prose."""
from __future__ import annotations

import hashlib
import math
import os
from pathlib import Path
import re
import struct
import subprocess
import tempfile
import zlib

from nacc_release import require, check_destination
import closeout_report as report

MODES = ("p2-spatial", "initial", "final")
TASKS = ("combineddoors", "sharedreward", "trust")
PAIRS = ("P1-P0", "P2-P0", "P2-P1", "P3-P0", "P3-P1", "P3-P2")
PIPES = ("P0", "P1", "P2", "P3")
CORR = "pearson pearson_low pearson_high spearman spearman_low spearman_high"
KEY = "sample measure contrast "
TEST = " p holm_measure holm_family holm_p3"
SCHEMA = {
    "spatial": "measure voxels p0 p2 change median negative rms_raw rms_additive proportional_slope "
               "rms_proportional affine_intercept affine_slope rms_affine shift_share centered_negative midpoint_slope",
    "reconstruction": "measure contrast n voxels max_error rms_error cope_t_error",
    "sign": "measure subset sign voxels p0 p2 change negative closer_zero",
    "global_change": "measure level voxels n change sd lower upper negative q10 q25 q50 q75 q90",
    "temporal": "sample measure pipeline diagnostic runs n q25 median q75 median_absolute",
    "brain": KEY+"n visits search nacc_left nacc_right largest min_pair min_nine hits_pair hits_nine",
    "clusters": KEY+"direction voxels search percent p_pair p_nine peak_t x_mm y_mm z_mm nacc_left nacc_right",
    "effects": KEY+"eligible visits l2_visits n reference_mean test_mean change sd_change lower upper dz "
               "left_ref left_test left_change right_ref right_test right_change full_n full_change l2_n l2_change"+TEST,
    "age": KEY+"model n visits omitted slope hc3_se lower upper"+TEST,
    "curves": KEY+"model grid_year fit lower upper",
    "coverage": "sample measure n visits sets runs l2_visits retained_sets missing_sets different_runs extra_sets "
                "eligible_runs ineligible_runs unavailable_l2",
    "stability": KEY+"n "+CORR+" signed10 signed25 signed50 signed75 signed90 absolute10 absolute25 absolute50 "
                 "absolute75 absolute90 mean_absolute",
    "cross_task": KEY+"other n visits "+CORR,
    "regional": KEY+"region level metric visits n reference_mean test_mean change common_n region_change "
                "cortical_change excess_change",
    "masks": "sample measure runs version candidates verified mapped gm errors",
    "anatomy": KEY+"diagnostic n mean age_n age_r change_r",
}
DIAG = ("spatial", "reconstruction", "sign", "global_change", "temporal", "brain", "clusters")
ENUM = dict(sample=("original", "four"), measure=(*TASKS,"any","all"), other=TASKS,
            contrast=(*PAIRS,*PIPES), pipeline=PIPES, level=("equal_l1","fixed_l2","selected","weighting","l1_equal"),
            sign=("negative","positive"), direction=("positive","negative"), subset=("same","held1","held2"),
            model=("baseline","signed","l2","adjusted","pipeline","absolute"),
            region=("nacc","caudate","putamen","pallidum","cortex"),
            metric=("cope","zstat","dof","residual","varcope"))
TEMP = (r"(?:task_joint_r2|(?:wm|csf)_(?:(?:partial_|pca_)r2|conditional|ev(?:[1-9]|1[0-4]))|"
        r"(?:wm|csf|task)_r(?:[1-9]|10))")
NATIVE = r"(?:wm|csf|combined)_(?:gm_fraction|volume_mm3|(?:nacc|caudate|putamen|pallidum)_(?:overlap|fraction|distance_mm))"
COUNTS = set(("n age_n common_n visits runs l2_visits full_n l2_n eligible sets voxels search largest hits_pair hits_nine "
              "retained_sets missing_sets different_runs extra_sets eligible_runs ineligible_runs unavailable_l2 "
              "nacc_left nacc_right omitted candidates version verified mapped gm errors grid_year").split())
BOUNDED = set("p p_pair p_nine min_pair min_nine holm_p3 holm_family holm_measure negative closer_zero shift_share".split())


def names(mode):
    require(mode in MODES, "Unrecognized report type")
    if mode == "p2-spatial":
        return DIAG, ["spatial", "global"] + [t+"-"+p for t in TASKS for p in ("shift","audit")]
    return tuple(SCHEMA), [t+"-"+p for t in TASKS for p in ("means","changes","coverage","inference")] + [
        s+"-"+p for s in ("original","four") if s == "original" or mode == "final"
        for p in ("effects","age","pipeline")]


def cell(k, v, name):
    if v is None:
        return ""
    if k in ENUM or k == "diagnostic":
        require(isinstance(v, str) and (v in ENUM[k] if k in ENUM else
                re.fullmatch(NATIVE if name == "anatomy" else TEMP, v)), "Unapproved category")
        return v
    require(type(v) in (float, int) and math.isfinite(v) and abs(v) < 1e10, "Invalid numeric field")
    if k in COUNTS:
        require(type(v) is int and 0 <= v <= 300_000, "Invalid aggregate count")
        return str(v)
    if k in BOUNDED:
        require(0 <= v <= 1+1e-10, "Probability or fraction out of range")
    return repr(float(v))


def validate(tables, mode):
    """No free text, row-level keys, dates, arbitrary bins or participant graphics."""
    require(set(tables) == set(names(mode)[0]), "Missing or unexpected tables")
    samples = ("original", "four") if mode == "final" else ("original",)
    for table, rows in tables.items():
        require(len(rows) <= (9000 if table == "curves" else 3000), "Too many aggregate rows")
        fields = SCHEMA[table].split()
        seen = set()
        for row in rows:
            require(set(row) <= set(fields) and row["measure"] in (ENUM["measure"] if table=="coverage" else TASKS),
                    "Invalid table fields")
            for field, value in row.items():
                cell(field, value, table)
            keys = tuple(row.get(k) for k in fields if k in ENUM or k in ("diagnostic","grid_year"))
            if table == "clusters":
                keys += tuple(row[k] for k in ("x_mm", "y_mm", "z_mm"))
                require(0 < row["p_pair"] <= .05 and abs(row["p_nine"]-min(1,9*row["p_pair"])) < 1e-10
                        and row["voxels"] <= row["search"] and abs(row["percent"]-100*row["voxels"]/row["search"]) < 1e-7,
                        "Incorrect corrected cluster")
            require(keys not in seen, "Duplicate table row")
            seen.add(keys)
            sample = row.get("sample","original")
            require(sample in samples, "Unexpected cohort")
            if "contrast" in fields:
                require(row["contrast"] in ((PIPES if sample=="four" else PIPES[:3]) if row.get("model")=="pipeline"
                        else (PAIRS if sample=="four" else PAIRS[:3])), "Wrong comparison family")
            if "n" in fields:
                n = row["n"]
                require(n <= row.get("visits", row.get("runs", n)) and n <= 3000, "Invalid denominator")
                if n < 10:
                    require(all(v is None or k in COUNTS or k in ENUM or k == "diagnostic" for k,v in row.items()),
                            "Small cell cannot include estimates")
            if table == "curves":
                require(row["grid_year"] in range(0,111,2) and row["lower"] <= row["fit"] <= row["upper"],
                        "Invalid fixed age grid")
            if table == "effects":
                require(row["n"] >= 10 and row["sd_change"] > 0 and
                        abs(row["test_mean"]-row["reference_mean"]-row["change"]) < 1e-6 and
                        abs(row["change"]/row["sd_change"]-row["dz"]) < 1e-7,
                        "Inconsistent effect")
                for prefix in ("full", "l2"):
                    require(row[prefix+"_n"] >= 10 or row.get(prefix+"_change") is None, "Small sensitivity cell")
            if table == "reconstruction":
                require(row["n"] >= 10 and max(row["max_error"], row["cope_t_error"]) < .005,
                        "Unresolved t-map disagreement")
    require(len(tables["brain"]) == len(tables["reconstruction"]) == 9 and len(tables["spatial"]) == 3
            and len(tables["global_change"]) == 12, "Incomplete diagnostic")
    for t in TASKS:
        q = next(r for r in tables["spatial"] if r["measure"] == t)
        means = next(r for r in tables["global_change"] if r["measure"] == t and r["level"] == "selected")
        require(abs(q["change"]-means["change"]) < 1e-6 and q["voxels"] == means["voxels"],
                "Spatial and participant means disagree")
    for r in tables["brain"]:
        hits = [v for v in tables["clusters"] if (v["measure"], v["contrast"]) == (r["measure"], r["contrast"])]
        require(r["hits_pair"] == len(hits) and r["hits_nine"] == sum(v["p_nine"]<=.05 for v in hits),
                "Wrong cluster count")
    if mode != "p2-spatial":
        expected = 27 if mode == "final" else 9
        require(all(len(tables[k]) == expected for k in ("effects", "stability", "cross_task"))
                and len(tables["coverage"]) == 5*len(samples) and len(tables["masks"]) == 3*len(samples),
                "Incomplete precision or ROI tables")
        for r in tables["curves"]:
            require(any(all(x[k] == r[k] for k in ("sample","measure","contrast","model")) and
                        x["n"] >= 10 and x.get("slope") is not None for x in tables["age"]), "Orphan fit")


def png(blob):
    """Require one indexed group plate, without text, EXIF, overlays or ancillary chunks."""
    require(len(blob) <= 8*1024**2 and blob[:8] == b"\x89PNG\r\n\x1a\n", "Invalid PNG")
    pos, tags, pixels = 8, [], bytearray()
    while pos < len(blob):
        n, tag = struct.unpack(">I4s", blob[pos:pos+8])
        content = blob[pos+8:pos+8+n]
        require(tag in (b"IHDR",b"PLTE",b"IDAT",b"IEND") and len(content)==n
                and zlib.crc32(tag+content) == int.from_bytes(blob[pos+8+n:pos+12+n], "big"), "Invalid PNG chunk")
        pos += n+12
        tags.append(tag)
        if tag == b"IHDR":
            w,h = struct.unpack(">II", content[:8])
            require(w in (2590,2752) and 650 <= h <= 4100 and content[8:] == bytes([8,3,0,0,0]), "Invalid plate")
        if tag == b"IDAT":
            pixels.extend(content)
        if tag == b"IEND":
            require(n == 0, "Unexpected image trailer")
    require(pos == len(blob) and tags[:2] == [b"IHDR", b"PLTE"] and tags[-1] == b"IEND"
            and set(tags[2:-1]) == {b"IDAT"}, "Unexpected PNG structure")
    decoder = zlib.decompressobj()
    raw = decoder.decompress(pixels, (w+1)*h+1)
    require(decoder.eof and not decoder.unused_data and len(raw) == (w+1)*h, "Invalid group plate payload")


def render(mode, tables, figures):
    allowed, plates = names(mode)
    require(set(figures) == set(plates), "Unexpected figure set")
    validate(tables, mode)
    files = {}
    for name in allowed:
        fields = SCHEMA[name].split()
        body = ["\t".join(fields)] + ["\t".join(cell(k, row.get(k), name) for k in fields) for row in tables[name]]
        files["tables/"+name+".tsv"] = ("\n".join(body)+"\n").encode()
    for name, blob in figures.items():
        png(blob)
        files["figures/"+name+".png"] = blob
    files["report.html"] = report.html(mode, tables, figures).encode()
    require(len(files["report.html"]) < 85*1024**2, "Single-file report exceeds publication limit")
    files["methods.md"] = report.methods(mode).encode()
    files["README.md"] = report.summary(mode, tables).encode()
    files["SHA256SUMS"] = "".join(hashlib.sha256(v).hexdigest()+"  "+k+"\n" for k,v in sorted(files.items())).encode()
    return files


def check(mode, files):
    allowed, plates = names(mode)
    tables = {}
    for name in allowed:
        lines = files["tables/"+name+".tsv"].decode().splitlines()
        fields = SCHEMA[name].split()
        require(lines[0] == "\t".join(fields), "Unapproved columns")
        tables[name] = [{k: (x if k in ENUM or k == "diagnostic" else int(x) if k in COUNTS else float(x))
                         for k,x in zip(fields,line.split("\t"),strict=True) if x} for line in lines[1:]]
    figures = {k: files["figures/"+k+".png"] for k in plates}
    require(render(mode, tables, figures)==files, "Noncanonical aggregate report")
    return tables


def publish(root, mode, files, revision):
    check(mode, files)
    check_destination(root)
    require(re.fullmatch("[a-f0-9]{40}", revision), "Invalid closeout revision")
    target = "reports/" + mode + "/"
    def git(*args, **kw):
        return subprocess.check_output(["git","-C",str(root),*args], **kw).decode().strip()
    blobs = {target+k: git("hash-object","-w","--stdin",input=v) for k,v in sorted(files.items())}
    expected = [f"100644 blob {v}\t{k}" for k,v in blobs.items()]
    def remote():
        git("fetch","-q","origin","refs/heads/main:refs/remotes/origin/main")
        head = git("rev-parse","refs/remotes/origin/main")
        git("merge-base","--is-ancestor",revision,head)
        return head
    def present(ref):
        tree = git("ls-tree","-r",ref,"--",target).splitlines()
        require(not tree or tree==expected, "Different published report already exists. Refusing to replace it.")
        return bool(tree)
    for _ in range(3):
        tip = remote()
        if present(tip):
            return tip
        with tempfile.TemporaryDirectory(dir=root/"work") as tmp:
            env = dict(os.environ, GIT_INDEX_FILE=str(Path(tmp)/"index"))
            git("read-tree",tip,env=env)
            for name,oid in blobs.items():
                git("update-index","--add","--cacheinfo",f"100644,{oid},{name}",env=env)
            tree = git("write-tree",env=env)
            diff = git("diff-tree","--no-commit-id","--name-status","-r",tip,tree).splitlines()
            require(diff == ["A\t"+k for k in blobs] and present(tree), "Unexpected Git changes")
            commit = git("commit-tree",tree,"-p",tip,"-m",report.TITLES[mode],"-m","Analysis code "+revision)
        try:
            git("push","origin",commit+":refs/heads/main")
        except subprocess.CalledProcessError:
            if remote() == tip:
                raise
            continue
        require(present(remote()), "Remote blobs did not verify")
        return commit
    raise RuntimeError("Remote main keeps advancing. Rerun to publish the saved release.")
