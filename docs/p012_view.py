"""Offline group display. Its only inputs are aggregate statistics and group images."""
import json
import numpy as np
import p01_group as group
from p01_report import number, slice_png


def interactive(ages, counts, images, rois):
    rows, options, datasets = [], [], []
    both = rois.any(axis=0)
    for task, name in group.TASKS.items():
        r = ages[task]
        slope = number(r.get("slope"), True)
        interval = f"[{number(r.get('low'))}, {number(r.get('high'))}]"
        rows.append(f"<tr><th>{name}</th><td>{r['n']}</td><td>{r['visits']}</td><td>{r['missing']}</td>"
                    f"<td><b>{slope}</b></td><td>{interval}</td><td>{number(r.get('holm'))}</td>"
                    f"<td>{number(r['baseline'].get('slope'), True)}</td><td>{number(r['fixed'].get('slope'), True)}</td></tr>")
        if images[task] is None:
            continue
        volumes, mask = images[task]
        if not mask.any():
            continue
        def limit(seq):
            return float(np.percentile(abs(np.concatenate([v[mask] for v in seq])), 99)) or 1.
        limits = [limit(volumes[:3]), limit(volumes[3:])]
        options.append(f"<option>{name}</option>")
        stacks = [[slice_png(data[:, :, z], limits[i // 3], mask[:, :, z], both[:, :, z])
                   for z in range(mask.shape[-1])] for i, data in enumerate(volumes)]
        datasets.append(dict(n=counts[task][0], visits=counts[task][1],
                             limits=[number(x) for x in limits], panels=stacks))
    panels = "".join(f'<figure><figcaption>{label}</figcaption><img alt="{label}"></figure>'
                     for label in ("P0", "P1", "P2", "P1 − P0", "P2 − P0", "P2 − P1"))
    z = (np.arange(both.shape[2]) * group.AFFINE[2, 2] + group.AFFINE[2, 3]).round(1).tolist()
    middle = int(np.rint(np.argwhere(both)[:, 2].mean()))
    return f"""<!doctype html><html lang="en"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>RF1 | Age and matched group maps</title><style>
    body{{color:#14374c;margin:0 auto;max-width:1080px;padding:32px 4%;font:16px/1.45 system-ui,sans-serif;
    border-top:6px solid #00695c}}h1,h2{{font:normal 2.1rem Georgia,serif;margin:.7em 0 .4em}}
    h2{{font-size:1.65rem}}b,header{{color:#00695c}}header{{font-weight:700;letter-spacing:.1em}}
    p{{max-width:96ch}}table{{border-collapse:collapse;width:100%;font-size:14px;white-space:nowrap}}
    td,th{{padding:12px 9px;text-align:right;border-bottom:1px solid #c5d6db;font-variant-numeric:tabular-nums}}
    th:first-child{{text-align:left}}thead{{background:#15374d;color:white}}.scroll{{overflow:auto}}
    .bar{{display:flex;align-items:center;gap:18px;background:#e5f2ee;padding:12px;flex-wrap:wrap}}
    select,input{{font:inherit;accent-color:#00695c}}input{{flex:1}}
    main{{display:grid;grid-template-columns:1fr 1fr 1fr;background:#0b1825;color:white;text-align:center}}
    figure{{margin:12px 0}}img{{display:block;width:90%;max-width:220px;margin:auto}}
    .scale{{height:6px;width:200px;max-width:35%;background:linear-gradient(90deg,#3db4fb,#2f374b,#ff9d3b)}}
    small{{font-size:.9rem;display:block;margin:12px 0}}
    </style><body><header>RF1-SRA &nbsp; / &nbsp; PRIVATE GROUP REPORT</header>
    <h1>Does the effect of aCompCor vary with age?</h1>
    <p>Each slope estimates the change in bilateral accumbens P1 − P0 per ten years of age.
    A negative slope means the signed shift becomes more negative at older ages.
    This comparison is cross-sectional. It cannot establish change as a person ages.</p>
    <div class="scroll"><table><thead><tr><th>Measure</th><th>N</th><th>Visits</th><th>No age</th>
    <th>Slope</th><th>95% CI</th><th>Holm p</th><th>Baseline slope</th><th>L2 slope</th></tr></thead>
    <tbody>{''.join(rows)}</tbody></table></div>
    <small>Each participant contributes the mean age and mean COPE change across the same visits.
    The linear models use HC3 robust standard errors, normal-reference intervals and two-sided tests.
    Holm adjustment covers the three primary slopes. The last two columns independently restrict visits
    to baseline or fixed effects. Missing age counts refer to visits with adequate accumbens coverage.</small>
    <h2>Matched group means and paired differences</h2>
    <p>P0 uses common nuisance terms. P1 adds six aCompCor regressors. P2 adds mean white matter and CSF signals
    to P0. All three use the same constituent runs. No whole-brain significance test was run.</p>
    <div class="bar"><select aria-label="Measure">{''.join(options)}</select>
    <input aria-label="Axial slice" type="range" min="0" max="{len(z)-1}" value="{middle}">
    <output></output></div><div class="bar"><span id="n"></span><span class="scale"></span><span id="limits"></span></div>
    <main>{panels}</main><small>Left on left. White outlines mark the accumbens. Blue is negative and orange positive.
    All three panels within a row share the same limits, set by the 99th percentile of absolute group values.
    Each voxel needs paired data from at least 90% of matched participants. Age does not filter these maps.</small>
    <script>
    const data={json.dumps(datasets, separators=(',', ':'))}, z={json.dumps(z)}
    const measure=document.querySelector('select'), slider=document.querySelector('input')
    function refresh(){{
        const i=Number(slider.value), sample=data[measure.selectedIndex]
        if (!sample) {{document.querySelector('main').textContent='No three-way maps with sufficient coverage';return}}
        document.querySelector('output').textContent='z = '+z[i].toFixed(1)+' mm'
        document.getElementById('n').textContent=sample.n+' participants · '+sample.visits+' visits'
        document.getElementById('limits').textContent='Means ±'+sample.limits[0]+'    /    Differences ±'+sample.limits[1]
        document.querySelectorAll('img').forEach((el,k)=>el.src='data:image/png;base64,'+sample.panels[k][i])
    }}
    measure.onchange=slider.oninput=refresh
    refresh()
    </script></body></html>"""
