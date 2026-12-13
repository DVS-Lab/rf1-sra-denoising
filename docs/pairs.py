"""Private matched P0/P1 quality check. Use the parent runtime and its frozen job definitions."""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
import sys


LABELS = {"combineddoors": "Combined Doors   /   Win minus loss",
          "sharedreward": "Shared Reward   /   Reward minus punishment",
          "trust": "Trust   /   Reciprocation minus defection"}


def require(ok):
    if not ok:
        raise ValueError("Incomplete or inconsistent matched outputs")


def index(folder):
    """Rebuild just the matched P0/P1 jobs. Never read a pilot reward table."""
    import common
    import membership

    plan = common.load_plan(folder)
    latest = common.read(folder / "latest.json")
    progress = common.read(folder / "progress.json")
    failure = folder.parent / "failures/latest.json"
    require(not failure.exists() or failure.stat().st_mtime_ns <= (folder / "latest.json").stat().st_mtime_ns)
    require("parent" not in plan and latest["revision"] == plan["revision"]
            and latest["stage"] in ("pilot", "full") and latest["result"] == "passed")
    require(not (progress["pilot"] or progress["failures"] or progress["review"]
                 or any(progress["active"].values()) or any(progress["ready"].values())))
    run = max(p for p in (folder / "runs").iterdir() if p.name.isdecimal())
    status = common.read(common.safe_child(folder, run, "status.json"))
    require(len(status) == progress["completed"] and
            all(s["status"] == "complete" and s["marker"] for s in status.values()))
    valid = {(r["id"], p) for r in plan["rows"] for p in r["eligible"]}
    require(len(valid) == sum(s["stage"] == "l1" for s in status.values()))
    require(all(status[f"l1-{p[:2]}-{m}"]["stage"] == "l1" for m, p in valid))

    pairs, expected = {}, {}
    for (subject, session, measure), rows in membership.partition(plan["rows"]).items():
        estimates = membership.sets(rows, valid)[0]
        pair = {e["pipeline"]: e for e in membership.matched(estimates, "p01")}
        if not pair:
            continue
        for p, e in pair.items():
            key = (f"l2-{p[:2]}-{e['membership']}" if e["analysis_level"] == "L2"
                   else f"l1-{p[:2]}-{e['members'][0]}")
            expected[p, e["membership"]] = (subject, session, measure, tuple(e["members"]),
                                            e["analysis_level"], status[key]["marker"])
        pairs.setdefault((subject, session), {})[measure] = pair
    require(pairs and len(expected) == 2 * sum(map(len, pairs.values())))
    final = latest["stage"] == "full"
    if final:
        handoff = common.read(folder / "latest-handoff.json")
        require(handoff["complete"] is True and handoff["plan"] == plan["id"]
                and handoff["directory"] == str(run)
                and common.read(run / "summary.json")["aggregate"] == latest["counts"]
                and len(expected) == 2 * latest["counts"]["p01"])
        with (run / "p01-reward.tsv").open(newline="") as f:
            for r in csv.DictReader(f, delimiter="\t"):
                require(r["completion_status"] == "validated" and "p01" in json.loads(r["scopes"]))
                require(expected.pop((r["pipeline"], r["membership"])) ==
                        (r["subject"], r["session"], r["reward_measure"], tuple(json.loads(r["members"])),
                         r["analysis_level"], r["marker"]))
        require(not expected)
    # Stable visit numbers independent of signal. Show complete visits first.
    order = sorted(pairs, key=lambda k: (-len(pairs[k]), common.digest(k)))
    return plan, status, [pairs[k] for k in order], final


def receipt(plan, status, job):
    import common
    import jobs

    item = status[job.key]
    require(item["status"] == "complete" and item["stage"] == job.stage and
            item["marker"] == str(job.marker) and not job.marker.is_symlink())
    marker = jobs.unseal(job.marker)
    require(marker["marker"] == item["marker"] and all(marker[k] == v for k, v in job.identity.items())
            and marker["parents"] == [m["marker"] for m in job.parents])
    if job.stage != "smoothing":
        require((marker["plan"], marker["revision"]) == (plan["id"], plan["revision"]))
    return marker


def resolve_pair(plan, status, pair, rows=None, *, include_p2=False):
    """Authenticate job identities and ancestry. Callers verify the products they read."""
    import common
    import jobs
    import models
    from scheduler import identical

    if rows is None:
        rows = {r["id"]: r for r in plan["rows"]}
    primary = common.PIPES[:3 if include_p2 else 2]
    members = pair[primary[0]]["members"]
    require(set(pair) == set(primary) and members and all(
        pair[p]["pipeline"] == p and pair[p]["members"] == members
        and all(pair[p][k] == pair[primary[0]][k] for k in
                ("subject", "session", "reward_measure", "membership", "analysis_level"))
        for p in primary))
    fitted, chain = {}, []
    for m in members:
        row = rows[m]
        smooth = receipt(plan, status, jobs.smooth_job(plan, row))
        chain.append(smooth)
        for p in primary:
            fitted[m, p] = receipt(plan, status, jobs.l1_job(plan, row, p, smooth))
            chain.append(fitted[m, p])
        identical([fitted[m, p] for p in primary], ("mask_sha256", "mean_func_sha256", "task_design_sha256"))
    markers = []
    for p in primary:
        e = pair[p]
        index = models.primary(e["reward_measure"])["index"]
        if len(members) > 1:
            marker = receipt(plan, status, jobs.l2_job(plan, e, fitted))
            chain.append(marker)
            require(marker["result"]["source_cope"] == index)
            root, number = Path(marker["output"]) / f"cope{index}.feat", 1
        else:
            marker = fitted[members[0], p]
            root, number = Path(marker["output"]), index
        for kind in ("mask", "cope", "varcope", "zstat"):
            path = root / ("mask.nii.gz" if kind == "mask" else f"stats/{kind}{number}.nii.gz")
            require(marker["result"][kind + "_path"] == str(path) and str(path) in marker["products"]
                    and common.safe_child(root, path) == path)
        markers.append(marker)
    identical(markers, ("mask_sha256",))
    return markers, chain


def selected(plan, status, pair):
    """The interactive viewer checks every retained product for the selected pair."""
    import common
    markers, chain = resolve_pair(plan, status, pair)
    for marker in chain:
        common.verify(marker["products"])
    return markers


def maps(markers, kind):
    """One common scale and slice grid. Keep image data in memory on the viewing machine."""
    import common
    import models
    import nibabel as nib
    import numpy as np

    arrays = []
    paths = {}
    reference = mask = None
    for m in markers:
        for field in ("mask", kind):
            path = m["result"][field + "_path"]
            paths[path] = m["products"][path]
            image = nib.load(path)
            if reference is None:
                reference = image
            require(len(image.shape) == 3 and image.shape == reference.shape and
                    np.allclose(image.affine, reference.affine, rtol=0, atol=1e-4))
            if field == "mask":
                raw = image.get_fdata(dtype=np.float32)
                require(np.isfinite(raw).all() and models._hash(raw > 0) == m["result"]["mask_sha256"])
            image = nib.as_closest_canonical(image)
            require(nib.aff2axcodes(image.affine) == ("R", "A", "S"))
            data = image.get_fdata(dtype=np.float32)
            if field == "mask":
                require(mask is None or np.array_equal(mask, data > 0))
                mask = data > 0
                require(mask.any())
            else:
                require(np.isfinite(data[mask]).all())
                arrays.append(np.where(mask, data, 0))
    common.verify(paths)
    values = np.stack(arrays)
    vmax = float(np.percentile(np.abs(values[:, mask]), 99)) or 1.
    slices = np.flatnonzero(mask.any(axis=(0, 1)))
    return values, mask, vmax, slices, image.header.get_zooms()[:2]


def pixels(values, mask, vmax, z, spacing, size):
    """Neurological convention. Closest voxel for display, preserving in-plane aspect."""
    import numpy as np

    plane = np.rot90(values[:, :, :, z], axes=(1, 2)) / vmax
    fraction = np.clip(np.abs(plane), 0, 1)[..., None]
    color = np.where((plane < 0)[..., None], [69, 188, 246], [255, 171, 70])
    rgb = (1 - fraction) * [44, 53, 69] + fraction * color
    rgb[:, ~np.rot90(mask[:, :, z])] = [10, 21, 33]
    extent = np.array(rgb.shape[1:3]) * spacing[::-1]
    h, w = np.maximum(1, np.rint(size * extent / max(extent)).astype(int))
    y = ((np.arange(h) + .5) * rgb.shape[1] / h).astype(int)
    x = ((np.arange(w) + .5) * rgb.shape[2] / w).astype(int)
    return rgb[:, y[:, None], x].astype("uint8")


def view(plan, status, visits, final):
    try:
        import tkinter as tk
        from tkinter import ttk
    except ImportError:
        raise SystemExit("The current Python lacks Tk. Open the paired maps from the private handoff in FSLeyes.")
    try:
        window = tk.Tk()
    except tk.TclError:
        raise SystemExit("Use a graphical Linux2 terminal with access to the desktop display.") from None

    window.title("RF1   /   Matched reward maps")
    window.bind("<Escape>", lambda event: window.destroy())
    size = min(410, max(160, window.winfo_screenheight() - 350), window.winfo_screenwidth() // 2 - 50)
    body = ttk.Frame(window, padding=16)
    body.pack(fill="both", expand=True)
    header = "Completed handoff" if final else "Provisional   /   Final report pending"
    ttk.Label(body, text=f"{header}      •      One visit at a time      •      Private QC").pack(anchor="w")
    controls = ttk.Frame(body)
    controls.pack(fill="x", pady=12)

    def menu(options, width):
        widget = ttk.Combobox(controls, values=options, width=width, state="readonly", exportselection=False)
        widget.pack(side="left", padx=3)
        if options:
            widget.current(0)
        return widget

    visit = menu([f"Visit {n} of {len(visits)}" for n in range(1, len(visits) + 1)], 17)
    measure = menu([], 45)
    kind = menu(["COPE", "VARCOPE", "ZSTAT"], 10)
    caption = ttk.Label(body)
    caption.pack(anchor="w", pady=(0, 8))
    frames = ttk.Frame(body)
    frames.pack()
    panels = []
    for title in ["P0   /   Common nuisance terms", "P1   /   Common terms + 6 aCompCor"]:
        panel = ttk.Frame(frames)
        panel.pack(side="left", padx=4)
        ttk.Label(panel, text=title, font="TkHeadingFont").pack(pady=4)
        canvas = tk.Canvas(panel, width=size, height=size, bg="#0a1521", highlightthickness=0)
        canvas.pack()
        panels.append(canvas)
    legend = ttk.Label(body)
    legend.pack(pady=(10, 0))
    position = tk.IntVar()
    slider = tk.Scale(body, orient="horizontal", showvalue=False, highlightthickness=0, variable=position)
    slider.pack(fill="x", pady=3)
    location = ttk.Label(body)
    location.pack()
    ttk.Label(body, text="Display limits use the 99th percentile of absolute values across this pair. "
                         "No statistical threshold.").pack(pady=(8, 0))
    loaded = {}

    def draw(*_):
        if not loaded:
            return
        values, mask, vmax, slices, spacing = loaded["data"]
        z = slices[min(position.get(), len(slices) - 1)]
        for panel, rgb in zip(panels, pixels(values, mask, vmax, z, spacing, size)):
            h, w = rgb.shape[:2]
            panel.image = tk.PhotoImage(data=f"P6\n{w} {h}\n255\n".encode() + rgb.tobytes(), format="PPM")
            panel.delete("all")
            panel.create_image(size // 2, size // 2, image=panel.image)
            for x, label in ((13, "L"), (size - 13, "R")):
                panel.create_text(x, size // 2, fill="white", text=label)
        location.config(text=f"Axial slice {z + 1} of {mask.shape[2]}     /     Anterior at top")

    def refresh(event=None):
        group = visits[visit.current()]
        if event is None or event.widget == visit:
            prior = measure.get()
            choices = [label for k, label in LABELS.items() if k in group]
            measure.configure(values=choices)
            measure.current(choices.index(prior) if prior in choices else 0)
        pair = group[next(key for key, label in LABELS.items() if label == measure.get())]
        keep_slice = event is not None and event.widget == kind and loaded.get("pair") is pair
        markers = loaded.get("markers") if keep_slice else None
        loaded.clear()
        for panel in panels:
            panel.delete("all")
        caption.config(text="Checking matched inputs and reading maps ...")
        legend.config(text="")
        location.config(text="")
        window.update_idletasks()
        try:
            field = kind.get().lower()
            if markers is None:
                markers = selected(plan, status, pair)
            data = maps(markers, field)
        except Exception:
            caption.config(text="Pair withheld. Check the private fit receipts, maps and handoff.")
            return
        _, _, vmax, slices, _ = data
        count = len(next(iter(pair.values()))["members"])
        text = f"Fixed effects (L2)   /   {count} matched runs" if count > 1 else "Single matched run (L1)"
        caption.config(text=text)
        left = "0" if field == "varcope" else f"Blue   −{vmax:.3g}      /      0"
        legend.config(text=f"{left}      /      +{vmax:.3g}   Orange      •      Shared {kind.get()} scale")
        slider.configure(to=len(slices) - 1)
        if not keep_slice:
            position.set(len(slices) // 2)
        loaded.update(data=data, markers=markers, pair=pair)
        draw()

    slider.configure(command=draw)
    for widget in visit, measure, kind:
        widget.bind("<<ComboboxSelected>>", refresh)
    refresh()
    window.mainloop()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", type=Path)
    parser.add_argument("--check", action="store_true", help="Verify the first pair without opening a window")
    args = parser.parse_args()
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(args.base.resolve(strict=True) / "code"))
    import common
    common.single_thread()
    try:
        plan, status, visits, final = index(common.current())
        label = "Completed handoff" if final else "Provisional, final report pending"
        print(f"{label} | Visits {len(visits):,} | Matched P0/P1 pairs {sum(map(len, visits)):,}", flush=True)
        if args.check:
            markers = selected(plan, status, next(iter(visits[0].values())))
            for field in ("cope", "varcope", "zstat"):
                maps(markers, field)
            print("First pair passed receipt, grid and mask checks.")
            return
    except (ValueError, KeyError, TypeError, IndexError, OSError, csv.Error):
        raise SystemExit("No consistent, drained P0/P1 snapshot. Check the private parent status.") from None
    view(plan, status, visits, final)


if __name__ == "__main__":
    main()
