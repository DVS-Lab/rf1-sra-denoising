"""Offline aggregate report. Only group maps, atlas geometry and summary statistics enter this file."""
import base64
from html import escape
import struct
import zlib

import numpy as np


def number(x, signed=False):
    return ("—" if x is None else format(x, "+.4g" if signed else ".4g")).replace("-", "−")


def png(data):
    def block(tag, payload):
        return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", zlib.crc32(tag + payload))
    h, w, _ = data.shape
    header = struct.pack(">2I5B", w, h, 8, 2, 0, 0, 0)
    raw = b"".join(b"\0" + row.tobytes() for row in data)
    image = b"\x89PNG\r\n\x1a\n" + block(b"IHDR", header) + block(b"IDAT", zlib.compress(raw)) + block(b"IEND", b"")
    return base64.b64encode(image).decode("ascii")


def slice_png(values, limit, support, roi):
    """Native voxel colors, neurological convention, white anatomical outline."""
    amount = np.clip(np.abs(values) / limit, 0, 1)[..., None]
    color = np.where((values < 0)[..., None], [61, 180, 251], [255, 157, 59])
    rgb = amount * color + (1 - amount) * [47, 55, 75]
    rgb[~support] = [11, 24, 37]
    def expand(data):
        return np.rot90(data).repeat(5, axis=0).repeat(5, axis=1)
    data = expand(rgb)
    mask = expand(roi)
    border = mask & ~np.logical_and.reduce([np.roll(mask, sign, axis) for sign in (-1, 1) for axis in (0, 1)])
    data[border] = 255
    return png(data.astype("uint8"))


def panel(name, maps, rois, affine):
    both = rois.any(axis=0)
    z = int(np.rint(np.argwhere(both)[:, 2].mean()))
    height = affine[2, 2] * z + affine[2, 3]
    valid = maps["support"]
    if not valid.any() or not valid[:, :, z].any():
        return f"<h3>{name}</h3><p>No voxels with sufficient group coverage on this slice.</p>"
    def limit(*fields):
        return float(np.percentile(np.abs(np.concatenate([maps[f][valid] for f in fields])), 99)) or 1.
    shared = limit("P0", "P1")
    cards = []
    for field, title, scale in [("P0", "P0", shared), ("P1", "P1", shared),
                                ("P1_minus_P0", "P1 − P0", limit("P1_minus_P0"))]:
        heat = slice_png(maps[field][:, :, z], scale, valid[:, :, z], both[:, :, z])
        cards.append(f'<figure><figcaption>{title}</figcaption><img alt="{name} {title} group mean" '
                     f'src="data:image/png;base64,{heat}"><div class="scale"></div>'
                     f'<span>−{number(scale)} &nbsp; / &nbsp; 0 &nbsp; / &nbsp; +{number(scale)}</span></figure>')
    return f'<section><h3>{name} <small>z = {height:.1f} mm</small></h3><div class="maps">{"".join(cards)}</div></section>'


def interval(r):
    """Zero-centered display in each task's own COPE units."""
    lo, mid, hi = r["lower"], r["delta"], r["upper"]
    extent = max(abs(lo), abs(hi), abs(mid)) or 1.
    a, b, c = (130 + 115 * value / extent for value in (lo, mid, hi))
    return f'''<svg viewBox="0 0 260 32" role="img" aria-label="Paired change and 95% interval around zero">
      <path d="M5 16H255 M130 0V32" stroke="#aab9bd"/>
      <path d="M{a} 16H{c} M{a} 10V22 M{c} 10V22" stroke="#006f69" stroke-width="2.5"/>
      <circle cx="{b}" cy="16" r="5.5" fill="#006f69"/></svg>'''


def report(meta, results, panels, names):
    primary, sensitivity, counts = [], [], []
    for task, name in names.items():
        r = results[task]
        counts.append(f"<tr><th>{name}</th><td>{r['map_n']}</td><td>{r['available']}</td>"
                      f"<td>{r['dropped']}</td><td>{r['visits']}</td><td>{r['l2_visits']}</td><td>{r['n']}</td></tr>")
        if "delta" not in r:
            primary.append(f'<tr><th>{name}</th><td colspan="7">Fewer than two participants with coverage</td></tr>')
            continue
        primary.append(f"""<tr><th>{name}<small>{r['n']} participants</small></th>
            <td>{number(r['p0'])}</td><td>{number(r['p1'])}</td>
            <td class="diff"><b>{number(r['delta'], True)}</b><small>[{number(r['lower'])}, {number(r['upper'])}]</small></td>
            <td>{interval(r)}</td><td>{number(r['dz'])}</td><td>{number(r['p'])}</td><td>{number(r['holm'])}</td></tr>""")
        cells = "".join(f"<td>{number(r[key]['delta'], True)} <small>n = {r[key]['n']}</small></td>"
                        for key in ("complete_mask", "fixed_only"))
        sensitivity.append(f"<tr><th>{name}</th><td>{number(r['left'], True)}</td>"
                           f"<td>{number(r['right'], True)}</td>{cells}</tr>")
    atlas = meta["atlas"]
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>RF1 | P0 and P1 paired group comparisons</title>
    <style>
    *{{box-sizing:border-box}} body{{margin:0 auto;padding:3rem 4%;max-width:1140px;color:#183449;
      font:16px/1.48 system-ui,sans-serif;background:#fcfdfc;border-top:7px solid #076e65}}
    header{{font-size:.85rem;letter-spacing:1px;color:#08645d;font-weight:700;text-transform:uppercase}}
    h1,h2{{font:normal 2.5rem/1.1 Georgia,serif;letter-spacing:-.02em;margin:1rem 0}}h2{{font-size:1.65rem;margin-top:2rem}}
    h3{{margin:1.5rem 0 .7rem}}p{{max-width:95ch;color:#3d5361}}small{{display:block;font-weight:400;color:#536b76}}
    table{{width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums;font-size:.93rem}}
    td,th{{text-align:right;border-bottom:1px solid #d5dfe0;padding:.8rem .55rem;white-space:nowrap}}
    th:first-child{{text-align:left}} thead{{background:#19384b;color:white;font-size:.8rem}}
    .diff{{background:#e3f2ee;color:#00645b}}svg{{width:100%;min-width:8rem;max-width:220px;display:block;margin:auto}}
    .axis{{text-align:center}}
    .scroll{{overflow-x:auto}}.maps{{display:flex;background:#0b1825;color:white;padding:.65rem}}
    figure{{text-align:center;margin:0;width:33.33%}}figure img{{display:block;width:100%;max-width:255px;margin:0 auto}}
    figure span{{font-size:.8rem;color:#d3e0e7}}.scale{{height:5px;margin:.4rem auto;width:70%;
    background:linear-gradient(90deg,#3db4fb,#2f374b,#ff9d3b)}}section,table{{break-inside:avoid}}
    @media print{{body{{padding:0;font-size:12px}}td,th{{padding:5px}}figure img{{max-width:145px}}
    *{{print-color-adjust:exact;-webkit-print-color-adjust:exact}}}}
    </style></head><body>
    <header>RF1-SRA &nbsp; / &nbsp; Preliminary &nbsp; / &nbsp; {escape(meta['status'])}</header>
    <h1>Reward contrasts with and without aCompCor</h1>
    <p>P0 uses the common nuisance regressors. P1 adds the first six aCompCor regressors.
    A positive P1 − P0 means a larger reward contrast after adding these regressors.
    Size alone cannot establish which pipeline is more valid.</p>
    <h2>Bilateral nucleus accumbens</h2><div class="scroll"><table>
    <thead><tr><th>Measure</th><th>P0</th><th>P1</th><th>Change [95% CI]</th><th class="axis">Zero at center</th>
    <th>Paired d<sub>z</sub></th><th>p</th><th>Holm p</th></tr></thead><tbody>{''.join(primary)}</tbody></table></div>
    <p>Each row uses its own COPE scale. Combined Doors is win minus loss across the two Doors tasks.
    Shared Reward is reward minus punishment and Trust is reciprocation minus defection.
    Both latter contrasts sum the three partner differences. Compare pipelines within a row.</p>
    <h2>How sensitive is the change to the inputs?</h2>
    <div class="scroll"><table><thead><tr><th>Change in COPE</th><th>Left</th><th>Right</th>
    <th>Complete bilateral mask</th><th>Fixed effects only</th></tr></thead><tbody>{''.join(sensitivity)}</tbody></table></div>
    <p>The hemisphere columns use the primary sample. Each of the last two checks independently restricts visits,
    then repeats the participant averaging. These are descriptive comparisons.</p>
    <h2>Paired coverage</h2><div class="scroll"><table><thead><tr><th>Measure</th><th>Map N</th>
    <th>Visits</th><th>Below coverage</th><th>Kept visits</th><th>Kept L2</th><th>ROI N</th></tr></thead>
    <tbody>{''.join(counts)}</tbody></table></div>
    <p>Matching requires identical runs, visit, contrast and analysis level. Visits outside the L2 count use
    one matched L1 run. Each participant contributes once per measure, after averaging their qualifying visits.</p>
    <h2>Group mean maps</h2>
    <p>One axial slice through the anatomical masks (white outlines), left on left. At each voxel, the maps
    use paired data from at least 90% of matched participants, before the ROI coverage restriction.
    P0 and P1 share a color scale within a measure. Differences use a separate scale. Blue is negative and
    orange positive. Colors saturate at the 99th percentile of absolute values. No significance threshold is applied.</p>
    {''.join(panels)}
    <h2>Analysis details</h2><p>FSL Harvard–Oxford subcortical maximum-probability atlas, 25% threshold, 1 mm.
    Nearest-neighbor sampling on the RF1 grid yielded {atlas['voxels'][0]} left and {atlas['voxels'][1]} right voxels.
    Each hemisphere must have at least 80% coverage in the common mask. The two hemisphere means receive equal weight.
    All tests use unthresholded contrast estimates.</p>
    <p>Changes are participant means of paired differences. Each 95% interval uses {meta['bootstraps']:,}
    participant bootstrap resamples and is unadjusted. Paired d<sub>z</sub> divides the mean by the sample SD of the differences.
    Two-sided sign flips assume independent, symmetric participant differences under the null.
    We enumerate all signs through 16 participants, then use {meta['flips']:,} random sign assignments with a
    plus-one correction. Holm p adjusts for three bilateral tests. No voxelwise inference was performed.</p>
    </body></html>"""
