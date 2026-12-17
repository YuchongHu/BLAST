"""Generate provenance-tagged SVG figures from BLAST AE CSV evidence.

Uses Python 3 standard library only (no matplotlib dependency required).
Strictly separates fresh-simulation, fresh-microbench, fresh-cloud, and
archive-http-single-round inputs; reports missing inputs without fabricating data.
"""
import argparse
import csv
import hashlib
import html
import json
import math
from pathlib import Path
import statistics
import sys


PALETTE = [
    "#1f4e79",  # deep blue
    "#c0392b",  # crimson
    "#2e8b57",  # sea green
    "#d97706",  # amber
    "#6b4c9a",  # purple
    "#0f766e",  # teal
]


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fp:
        for chunk in iter(lambda: fp.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def read_csv(path: Path):
    with path.open(newline="", encoding="utf-8") as fp:
        return list(csv.DictReader(fp))


def esc(text) -> str:
    return html.escape(str(text), quote=True)


def nice_max(val: float) -> float:
    if val <= 0:
        return 1.0
    exp = math.floor(math.log10(val))
    base = 10 ** exp
    for mult in (1.0, 1.2, 1.5, 2.0, 2.5, 3.0, 4.0, 5.0, 6.0, 8.0, 10.0):
        if mult * base >= val * 1.08:
            return mult * base
    return 10.0 * base


def svg_header(width: int, height: int, title: str, subtitle: str) -> list:
    return [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}">',
        "<style>",
        "  text { font-family: 'DejaVu Sans', Arial, sans-serif; fill: #1f2937; }",
        "  .title { font-size: 16px; font-weight: 700; }",
        "  .subtitle { font-size: 11px; fill: #4b5563; }",
        "  .axis { stroke: #374151; stroke-width: 1.2; }",
        "  .grid { stroke: #e5e7eb; stroke-width: 1; stroke-dasharray: 3,3; }",
        "  .tick { font-size: 11px; fill: #374151; }",
        "  .label { font-size: 12px; font-weight: 600; }",
        "  .val { font-size: 10px; fill: #111827; }",
        "  .legend { font-size: 11px; }",
        "</style>",
        f'<rect width="{width}" height="{height}" fill="#ffffff" rx="4"/>',
        f'<text x="20" y="26" class="title">{esc(title)}</text>',
        f'<text x="20" y="44" class="subtitle">{esc(subtitle)}</text>',
    ]


def render_grouped_bar(
    title: str,
    subtitle: str,
    groups: list,
    series: list,
    y_label: str,
    width: int = 760,
    height: int = 420,
    y_fmt: str = "{:.1f}",
) -> str:
    """series: list of (label, color, [values per group], optional [err per group])."""
    ml, mr, mt, mb = 74, 30, 74, 68
    pw, ph = width - ml - mr, height - mt - mb
    max_val = 0.0
    for s in series:
        vals = s[2]
        errs = s[3] if len(s) > 3 and s[3] else [0.0] * len(vals)
        for v, e in zip(vals, errs):
            if v is not None:
                max_val = max(max_val, v + (e or 0.0))
    ymax = nice_max(max_val)

    out = svg_header(width, height, title, subtitle)
    # Legend
    lx = ml
    for label, color, *_ in series:
        out.append(f'<rect x="{lx}" y="53" width="12" height="10" fill="{color}" rx="1"/>')
        out.append(f'<text x="{lx + 16}" y="62" class="legend">{esc(label)}</text>')
        lx += max(95, 16 + len(label) * 7 + 16)

    # Grid and Y ticks
    ticks = 5
    for i in range(ticks + 1):
        val = ymax * i / ticks
        y = mt + ph - ph * (val / ymax)
        out.append(f'<line x1="{ml}" y1="{y:.1f}" x2="{ml + pw}" y2="{y:.1f}" class="grid"/>')
        out.append(f'<text x="{ml - 8}" y="{y + 4:.1f}" text-anchor="end" class="tick">{y_fmt.format(val)}</text>')

    # Axes
    out.append(f'<line x1="{ml}" y1="{mt}" x2="{ml}" y2="{mt + ph}" class="axis"/>')
    out.append(f'<line x1="{ml}" y1="{mt + ph}" x2="{ml + pw}" y2="{mt + ph}" class="axis"/>')
    out.append(
        f'<text x="18" y="{mt + ph / 2:.1f}" transform="rotate(-90 18 {mt + ph / 2:.1f})" '
        f'text-anchor="middle" class="label">{esc(y_label)}</text>'
    )

    n_groups = len(groups)
    n_series = len(series)
    group_w = pw / max(1, n_groups)
    pad = group_w * 0.16
    bar_w = min(46.0, (group_w - 2 * pad) / max(1, n_series))
    cluster_w = bar_w * n_series

    for gi, gname in enumerate(groups):
        gx_center = ml + (gi + 0.5) * group_w
        start_x = gx_center - cluster_w / 2.0
        for si, s in enumerate(series):
            color = s[1]
            val = s[2][gi]
            err = s[3][gi] if len(s) > 3 and s[3] else None
            if val is None:
                continue
            bx = start_x + si * bar_w
            bh = ph * (val / ymax)
            by = mt + ph - bh
            out.append(
                f'<rect x="{bx + 1:.1f}" y="{by:.1f}" width="{max(2.0, bar_w - 2):.1f}" '
                f'height="{bh:.1f}" fill="{color}" rx="1"/>'
            )
            if err and err > 0:
                cx = bx + bar_w / 2.0
                y_hi = mt + ph - ph * ((val + err) / ymax)
                y_lo = mt + ph - ph * (max(0.0, val - err) / ymax)
                out.append(f'<line x1="{cx:.1f}" y1="{y_hi:.1f}" x2="{cx:.1f}" y2="{y_lo:.1f}" stroke="#111827" stroke-width="1.3"/>')
                out.append(f'<line x1="{cx - 4:.1f}" y1="{y_hi:.1f}" x2="{cx + 4:.1f}" y2="{y_hi:.1f}" stroke="#111827" stroke-width="1.3"/>')
                out.append(f'<line x1="{cx - 4:.1f}" y1="{y_lo:.1f}" x2="{cx + 4:.1f}" y2="{y_lo:.1f}" stroke="#111827" stroke-width="1.3"/>')
                label_y = y_hi - 4
            else:
                label_y = by - 4
            out.append(
                f'<text x="{bx + bar_w / 2.0:.1f}" y="{max(mt + 10, label_y):.1f}" '
                f'text-anchor="middle" class="val">{y_fmt.format(val)}</text>'
            )
        out.append(
            f'<text x="{gx_center:.1f}" y="{mt + ph + 18}" text-anchor="middle" class="tick">{esc(gname)}</text>'
        )

    out.append("</svg>")
    return "\n".join(out)


def render_line_chart(
    title: str,
    subtitle: str,
    x_labels: list,
    series: list,
    x_label: str,
    y_label: str,
    log_y: bool = False,
    width: int = 760,
    height: int = 420,
    y_fmt: str = "{:.1f}",
) -> str:
    """series: list of (label, color, [y values aligned with x_labels])."""
    ml, mr, mt, mb = 78, 30, 74, 72
    pw, ph = width - ml - mr, height - mt - mb

    ys = [v for s in series for v in s[2] if v is not None and (not log_y or v > 0)]
    if not ys:
        raise ValueError("no plottable points")

    if log_y:
        ymin_exp = math.floor(math.log10(min(ys)))
        ymax_exp = math.ceil(math.log10(max(ys)))
        if ymax_exp == ymin_exp:
            ymax_exp += 1
        def y_pos(v):
            return mt + ph - ph * ((math.log10(v) - ymin_exp) / (ymax_exp - ymin_exp))
        y_ticks = [(10 ** e, f"10^{e}" if e < -1 or e > 3 else f"{10**e:g}")
                   for e in range(ymin_exp, ymax_exp + 1)]
    else:
        ymax = nice_max(max(ys))
        def y_pos(v):
            return mt + ph - ph * (v / ymax)
        y_ticks = [(ymax * i / 5, y_fmt.format(ymax * i / 5)) for i in range(6)]

    out = svg_header(width, height, title, subtitle)
    lx = ml
    for label, color, _ in series:
        out.append(f'<line x1="{lx}" y1="58" x2="{lx + 16}" y2="58" stroke="{color}" stroke-width="2.4"/>')
        out.append(f'<circle cx="{lx + 8}" cy="58" r="3" fill="{color}"/>')
        out.append(f'<text x="{lx + 21}" y="62" class="legend">{esc(label)}</text>')
        lx += max(95, 22 + len(label) * 7 + 16)

    for v, txt in y_ticks:
        y = y_pos(v)
        out.append(f'<line x1="{ml}" y1="{y:.1f}" x2="{ml + pw}" y2="{y:.1f}" class="grid"/>')
        out.append(f'<text x="{ml - 8}" y="{y + 4:.1f}" text-anchor="end" class="tick">{esc(txt)}</text>')

    out.append(f'<line x1="{ml}" y1="{mt}" x2="{ml}" y2="{mt + ph}" class="axis"/>')
    out.append(f'<line x1="{ml}" y1="{mt + ph}" x2="{ml + pw}" y2="{mt + ph}" class="axis"/>')
    out.append(
        f'<text x="18" y="{mt + ph / 2:.1f}" transform="rotate(-90 18 {mt + ph / 2:.1f})" '
        f'text-anchor="middle" class="label">{esc(y_label)}</text>'
    )
    out.append(f'<text x="{ml + pw / 2:.1f}" y="{height - 14}" text-anchor="middle" class="label">{esc(x_label)}</text>')

    n = len(x_labels)
    def x_pos(i):
        return ml + (pw * i / max(1, n - 1)) if n > 1 else ml + pw / 2.0

    for i, xl in enumerate(x_labels):
        x = x_pos(i)
        out.append(f'<line x1="{x:.1f}" y1="{mt + ph}" x2="{x:.1f}" y2="{mt + ph + 5}" class="axis"/>')
        out.append(f'<text x="{x:.1f}" y="{mt + ph + 20}" text-anchor="middle" class="tick">{esc(xl)}</text>')

    for label, color, vals in series:
        pts = []
        for i, v in enumerate(vals):
            if v is None or (log_y and v <= 0):
                continue
            pts.append((x_pos(i), y_pos(v), v))
        if len(pts) >= 2:
            poly = " ".join(f"{x:.1f},{y:.1f}" for x, y, _ in pts)
            out.append(f'<polyline fill="none" stroke="{color}" stroke-width="2.2" points="{poly}"/>')
        for x, y, v in pts:
            out.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="3.6" fill="{color}"/>')
            if len(series) <= 2 or len(pts) <= 6:
                out.append(f'<text x="{x:.1f}" y="{y - 7:.1f}" text-anchor="middle" class="val">{y_fmt.format(v)}</text>')

    out.append("</svg>")
    return "\n".join(out)


def generate_all(in_dir: Path, out_dir: Path, solver_csv: Path = None,
                 ambry_csv: Path = None, cloud_csv: Path = None):
    out_dir.mkdir(parents=True, exist_ok=True)
    produced = []
    missing = []

    def record(name, svg_text, source_files, provenance, paper_ref):
        target = out_dir / name
        target.write_text(svg_text, encoding="utf-8")
        produced.append(dict(
            figure=name,
            paper_ref=paper_ref,
            provenance=provenance,
            sha256=sha256_file(target),
            inputs={str(p): sha256_file(p) for p in source_files},
        ))

    # 1. Fig 2 & Fig 3: sweep.csv
    sweep_path = in_dir / "sweep.csv"
    if sweep_path.is_file():
        rows = read_csv(sweep_path)
        osd_rows = [r for r in rows if r["axis"] == "osds"]
        if osd_rows:
            svg = render_line_chart(
                "Fig. 2 (Simulation): Native Ceph Imbalance vs. OSD Scale",
                "[fresh-simulation] RF3, 32 GiB modeled OSDs, 100% peak stop, single deterministic trial per point",
                [r["osds"] for r in osd_rows],
                [("Native Ceph (Jenkins)", PALETTE[0], [float(r["imbalance_pct"]) for r in osd_rows])],
                "Number of OSDs",
                "Imbalance (%)",
            )
            record("fig02_osd_sweep.svg", svg, [sweep_path], "fresh-simulation", "Fig. 2")

        pg_rows = [r for r in rows if r["axis"] == "pgs"]
        if pg_rows:
            pgs = sorted({int(r["pgs"]) for r in pg_rows})
            osds_list = sorted({int(r["osds"]) for r in pg_rows})
            by_key = {(int(r["osds"]), int(r["pgs"])): float(r["imbalance_pct"]) for r in pg_rows}
            series = [
                (f"{o} OSDs", PALETTE[i % len(PALETTE)], [by_key.get((o, p)) for p in pgs])
                for i, o in enumerate(osds_list)
            ]
            svg = render_line_chart(
                "Fig. 3 (Subset Simulation): Native Ceph Imbalance vs. PG Count",
                "[fresh-simulation] RF3, 80/160/320 OSDs x 2^12..2^16 PGs (subset; does not cover 2^22..2^26 plateau)",
                [str(p) for p in pgs],
                series,
                "Number of PGs",
                "Imbalance (%)",
            )
            record("fig03_pg_sweep.svg", svg, [sweep_path], "fresh-simulation", "Fig. 3 (subset)")
    else:
        missing.append(dict(figure="fig02/fig03", expected_input=str(sweep_path)))

    # 1b. Fig 4 (offline proxy): upmap.csv
    upmap_path = in_dir / "upmap.csv"
    if upmap_path.is_file():
        rows = read_csv(upmap_path)
        scales = sorted({int(r["osds"]) for r in rows})
        by_ds = {(int(r["deviation"]), int(r["osds"])): r for r in rows}
        init_vals = [float(by_ds[(5, s)]["initial_pg_imbalance_pct"]) for s in scales]
        dev5_vals = [float(by_ds[(5, s)]["final_pg_imbalance_pct"]) for s in scales]
        dev1_vals = [float(by_ds[(1, s)]["final_pg_imbalance_pct"]) if (1, s) in by_ds else None for s in scales]
        svg = render_grouped_bar(
            "Fig. 4 (Offline Proxy): mgr-balancer upmap Residual PG Imbalance",
            "[fresh-simulation] osdmaptool --upmap-active (RF3, 32 PGs/OSD); PG-count residual only, no live migration I/O",
            [f"{s} OSDs" for s in scales],
            [
                ("Before upmap", PALETTE[1], init_vals),
                ("upmap dev=5 (default)", PALETTE[3], dev5_vals),
                ("upmap dev=1", PALETTE[0], dev1_vals),
            ],
            "PG-Copy Imbalance (%)",
        )
        record("fig04_upmap_convergence.svg", svg, [upmap_path],
               "fresh-simulation", "Fig. 4 (offline proxy)")
    else:
        missing.append(dict(figure="fig04_upmap_convergence.svg", expected_input=str(upmap_path)))

    # 2. Fig 6(a)/(d) simulation tier: paired.csv + cern.csv
    paired_path = in_dir / "paired.csv"
    cern_path = in_dir / "cern.csv"
    if paired_path.is_file():
        prows = {r["method"]: float(r["imbalance_pct"]) for r in read_csv(paired_path)}
        groups = ["32 OSDs / 1024 PGs (85% peak)"]
        ceph_v = [prows.get("ceph")]
        full_v = [prows.get("full")]
        d_v = [prows.get("d")]
        srcs = [paired_path]
        if cern_path.is_file():
            crows = {r["method"]: float(r["imbalance_pct"]) for r in read_csv(cern_path)}
            groups.append("7200 OSDs / 262144 PGs (100% peak)")
            ceph_v.append(crows.get("ceph"))
            full_v.append(None)
            d_v.append(crows.get("d"))
            srcs.append(cern_path)
        svg = render_grouped_bar(
            "Fig. 6(a)/(d) (Simulation): Storage Imbalance Comparison",
            "[fresh-simulation] Native Jenkins vs. WRH-full vs. WRH-d (d=7 at 32 OSDs, d=15 at 7200 OSDs; no mgr-balancer)",
            groups,
            [
                ("Ceph (off)", PALETTE[1], ceph_v),
                ("BLAST WRH-full", PALETTE[0], full_v),
                ("BLAST WRH-d", PALETTE[2], d_v),
            ],
            "Storage Imbalance (%)",
        )
        record("fig06_placement_balance.svg", svg, srcs, "fresh-simulation", "Fig. 6(a),(d) sim")
    else:
        missing.append(dict(figure="fig06_placement_balance.svg", expected_input=str(paired_path)))

    # 2b. Fig 6(a)-(c) EC(4,2) simulation tier: ec42.csv
    ec_path = in_dir / "ec42.csv"
    if ec_path.is_file():
        rows = read_csv(ec_path)
        scales = sorted({int(r["osds"]) for r in rows})
        by_sm = {(int(r["osds"]), r["method"]): float(r["imbalance_pct"]) for r in rows}
        svg = render_grouped_bar(
            "Fig. 6(a)-(c) (EC 4+2 Simulation): Storage Imbalance Comparison",
            "[fresh-simulation] EC(4,2) host failure domain, 85% peak stop: Native Jenkins vs. WRH-full vs. WRH-d (d=7)",
            [f"{s} OSDs" for s in scales],
            [
                ("Ceph (off)", PALETTE[1], [by_sm.get((s, "ceph")) for s in scales]),
                ("BLAST WRH-full", PALETTE[0], [by_sm.get((s, "full")) for s in scales]),
                ("BLAST WRH-d (d=7)", PALETTE[2], [by_sm.get((s, "d")) for s in scales]),
            ],
            "Storage Imbalance (%)",
        )
        record("fig06_ec42_balance.svg", svg, [ec_path], "fresh-simulation", "Fig. 6(a)-(c) EC42 sim")
    else:
        missing.append(dict(figure="fig06_ec42_balance.svg", expected_input=str(ec_path)))

    # 3. Fig 11 microbench tier: mapping/default.csv + mapping/paper-scale.csv
    map_def = in_dir / "mapping/default.csv"
    map_big = in_dir / "mapping/paper-scale.csv"
    if map_def.is_file():
        rows = read_csv(map_def)
        srcs = [map_def]
        if map_big.is_file():
            rows.extend(read_csv(map_big))
            srcs.append(map_big)
        by_scale_mode = {}
        for r in rows:
            osds = int(r["osds"])
            mode = r["mode"]
            d = int(r["d"])
            # For 32 OSDs, default.csv also sweeps d=1,4,50,100,250,500; pick standard d=10 (or d=15 for 7200)
            if mode == "wrh-d" and d not in (10, 15):
                continue
            by_scale_mode.setdefault((osds, mode), []).append(float(r["us_per_mapping"]))
        scales = sorted({k[0] for k in by_scale_mode})
        series = [
            ("Native Jenkins", PALETTE[1], [statistics.median(by_scale_mode[(s, "native")]) if (s, "native") in by_scale_mode else None for s in scales]),
            ("BLAST WRH-full", PALETTE[0], [statistics.median(by_scale_mode[(s, "wrh-full")]) if (s, "wrh-full") in by_scale_mode else None for s in scales]),
            ("BLAST WRH-d (d=10 / 15)", PALETTE[2], [statistics.median(by_scale_mode[(s, "wrh-d")]) if (s, "wrh-d") in by_scale_mode else None for s in scales]),
        ]
        svg = render_line_chart(
            "Fig. 11 (Microbenchmark): Per-Object Mapping Latency (log scale)",
            "[fresh-microbench] Pinned-CPU bench_pg_sample median us/mapping (standalone CPU cost, not end-to-end I/O ratio)",
            [str(s) for s in scales],
            series,
            "OSD Scale (PGs = 32*OSDs; 262,144 at 7200)",
            "Latency (us / mapping)",
            log_y=True,
            y_fmt="{:.2f}",
        )
        record("fig11_mapping_overhead.svg", svg, srcs, "fresh-microbench", "Fig. 11 microbench")
    else:
        missing.append(dict(figure="fig11_mapping_overhead.svg", expected_input=str(map_def)))

    # 4. Fig 12: d.csv (imbalance vs d) + CPU cost vs d
    d_path = in_dir / "d.csv"
    if d_path.is_file():
        rows = sorted(read_csv(d_path), key=lambda r: int(r["d"]))
        xs = [r["d"] for r in rows]
        svg_imbal = render_line_chart(
            "Fig. 12(a) (Simulation): Imbalance vs. Sampling Depth d",
            "[fresh-simulation] 32 OSDs / 1024 PGs, 85% peak stop, single deterministic trial per d",
            xs,
            [("BLAST WRH-d Imbalance (%)", PALETTE[0], [float(r["imbalance_pct"]) for r in rows])],
            "Candidate Count d",
            "Storage Imbalance (%)",
        )
        record("fig12_d_imbalance.svg", svg_imbal, [d_path], "fresh-simulation", "Fig. 12 (imbalance)")

        svg_cpu = render_line_chart(
            "Fig. 12(b) (Simulation): In-Memory Placement Time vs. d (log scale)",
            "[fresh-simulation] 32 OSDs / 1024 PGs fill loop ns/new object (CPU placement cost only)",
            xs,
            [("Fill loop (ns / object)", PALETTE[3], [float(r["ns_per_object"]) for r in rows])],
            "Candidate Count d",
            "Placement Time (ns / object)",
            log_y=True,
            y_fmt="{:.0f}",
        )
        record("fig12_d_cpu.svg", svg_cpu, [d_path], "fresh-simulation", "Fig. 12 (cost)")
    else:
        missing.append(dict(figure="fig12_d_*.svg", expected_input=str(d_path)))

    # 5. Fig 13 & Fig 14 simulation tier: failure.csv + dynamic.csv
    fail_path = in_dir / "failure.csv"
    dyn_path = in_dir / "dynamic.csv"
    if fail_path.is_file() and dyn_path.is_file():
        frows = read_csv(fail_path)
        drows = read_csv(dyn_path)
        groups = ["Fail 1 (64->63)", "Fail 2 (64->62)", "Expand (32->36)", "Expand (32->64)"]
        def pick(rows, osds, method):
            return next(float(r["imbalance_pct"]) for r in rows if int(r["osds"]) == osds and r["method"] == method)
        static_v = [pick(frows, 63, "static"), pick(frows, 62, "static"),
                    pick(drows, 36, "static"), pick(drows, 64, "static")]
        comp_v = [pick(frows, 63, "compensated"), pick(frows, 62, "compensated"),
                  pick(drows, 36, "compensated"), pick(drows, 64, "compensated")]
        svg = render_grouped_bar(
            "Fig. 13–14 (Simulation): Active Compensation Under Failure & Expansion",
            "[fresh-simulation] Prefill 50% peak (d=7), freeze old PGs, fill to 85% peak: static vs. compensated weights",
            groups,
            [
                ("Static re-solve (no history)", PALETTE[1], static_v),
                ("BLAST Compensated", PALETTE[2], comp_v),
            ],
            "Final Storage Imbalance (%)",
        )
        record("fig13_14_dynamic_compensation.svg", svg, [fail_path, dyn_path],
               "fresh-simulation", "Fig. 13–14 sim")
    else:
        missing.append(dict(figure="fig13_14_dynamic_compensation.svg",
                            expected_input=f"{fail_path} + {dyn_path}"))

    # 6. Fig 15 simulation tier: heterogeneous.csv
    het_path = in_dir / "heterogeneous.csv"
    if het_path.is_file():
        rows = read_csv(het_path)
        scales = sorted({int(r["osds"]) for r in rows})
        by_sm = {(int(r["osds"]), r["method"]): float(r["imbalance_pct"]) for r in rows}
        svg = render_grouped_bar(
            "Fig. 15 (Simulation): Heterogeneous 1:2:3:4 OSD Capacity Imbalance",
            "[fresh-simulation] RF3, proportional solver target (note: native MON path still uses uniform target)",
            [f"{s} OSDs" for s in scales],
            [
                ("Ceph (Jenkins)", PALETTE[1], [by_sm.get((s, "ceph")) for s in scales]),
                ("BLAST WRH-full", PALETTE[0], [by_sm.get((s, "full")) for s in scales]),
                ("BLAST WRH-d (d=7)", PALETTE[2], [by_sm.get((s, "d")) for s in scales]),
            ],
            "Storage Imbalance (%)",
        )
        record("fig15_heterogeneous_sim.svg", svg, [het_path], "fresh-simulation", "Fig. 15 sim")
    else:
        missing.append(dict(figure="fig15_heterogeneous_sim.svg", expected_input=str(het_path)))

    # 6b. Fig 16 variable-sized objects simulation tier: variable.csv
    var_path = in_dir / "variable.csv"
    if var_path.is_file():
        rows = read_csv(var_path)
        scales = sorted({int(r["osds"]) for r in rows})
        by_sm = {(int(r["osds"]), r["method"]): float(r["imbalance_pct"]) for r in rows}
        src_note = rows[0].get("size_source", "variable-sized") if rows else "variable-sized"
        svg = render_grouped_bar(
            "Fig. 16 (Simulation): Variable-Sized Objects (IBM Docker Registry)",
            f"[fresh-simulation] RF3, 85% peak stop, sizes={src_note}: Native Jenkins vs. WRH-full vs. WRH-d (d=7)",
            [f"{s} OSDs" for s in scales],
            [
                ("Ceph (off)", PALETTE[1], [by_sm.get((s, "ceph")) for s in scales]),
                ("BLAST WRH-full", PALETTE[0], [by_sm.get((s, "full")) for s in scales]),
                ("BLAST WRH-d (d=7)", PALETTE[2], [by_sm.get((s, "d")) for s in scales]),
            ],
            "Storage Imbalance (%)",
        )
        record("fig16_variable_sim.svg", svg, [var_path], "fresh-simulation", "Fig. 16 sim")
    else:
        missing.append(dict(figure="fig16_variable_sim.svg", expected_input=str(var_path)))

    # 7. Table 2: solver.csv (optional path or in_dir/solver.csv)
    sp = solver_csv if solver_csv else (in_dir / "solver.csv")
    if sp.is_file():
        rows = read_csv(sp)
        by_osd = {}
        for r in rows:
            by_osd.setdefault(int(r["osds"]), []).append(float(r["solve_ms"]))
        scales = sorted(by_osd)
        meds = [statistics.median(by_osd[s]) for s in scales]
        svg = render_line_chart(
            "Table 2 (Microbenchmark): LSQR Solver Runtime vs. Cluster Scale",
            "[fresh-microbench] Median solve_ms over repeats using unmodified src/osd/pg_weight_lsqr.h (log scale)",
            [f"{s} OSDs" for s in scales],
            [("LSQR solve time (ms)", PALETTE[4], meds)],
            "Cluster Scale",
            "Solve Time (ms)",
            log_y=True,
            y_fmt="{:.2f}",
        )
        record("table02_solver_time.svg", svg, [sp], "fresh-microbench", "Table 2")
    else:
        missing.append(dict(figure="table02_solver_time.svg", expected_input=str(sp)))

    # 8. Archived Ambry HTTP single-round summary (strictly separated from Fig. 17 fio)
    ap = ambry_csv if ambry_csv else (in_dir / "ambry-http.csv")
    if ap.is_file():
        rows = read_csv(ap)
        disks = sorted({int(r["disks"]) for r in rows})
        by_dm = {(int(r["disks"]), r["mode"]): r for r in rows}
        modes = [("native", "Native", PALETTE[1]), ("blast-full", "BLAST-Full", PALETTE[0]),
                 ("blast-d7", "BLAST-D7", PALETTE[2]), ("blast-d20", "BLAST-D20 (sep. batch)", PALETTE[3])]
        svg_lam = render_grouped_bar(
            "Archived Ambry HTTP Summary: Disk Imbalance (NOT Fig. 17 fio)",
            "[archive-http-single-round] Single HTTP POST/GET round per cell; D20 collected in separate batch",
            [f"{d} disks" for d in disks],
            [(lbl, col, [float(by_dm[(d, m)]["lambda_percent"]) for d in disks]) for m, lbl, col in modes],
            "Disk Imbalance (%)",
        )
        record("archive_ambry_http_imbalance.svg", svg_lam, [ap],
               "archive-http-single-round", "Archive HTTP (separate from Fig. 17)")
    else:
        missing.append(dict(figure="archive_ambry_http_imbalance.svg", expected_input=str(ap)))

    # 9. Optional real cloud rounds CSV (from ae/analysis/stats.py)
    if cloud_csv:
        if cloud_csv.is_file():
            rows = read_csv(cloud_csv)
            by_key = {}
            for r in rows:
                k = f"{r['mode']}/{r['direction']}/{r['phase']}"
                by_key.setdefault(k, []).append(r)
            groups = sorted(by_key)
            def agg(col):
                means, errs = [], []
                for g in groups:
                    vals = [float(r[col]) for r in by_key[g]]
                    means.append(statistics.mean(vals))
                    if len(vals) == 10:
                        errs.append(2.262157 * statistics.stdev(vals) / math.sqrt(10))
                    elif len(vals) > 1:
                        errs.append((max(vals) - min(vals)) / 2.0)
                    else:
                        errs.append(0.0)
                return means, errs
            iops_m, iops_e = agg("wall_iops")
            p99_m, p99_e = agg("pooled_clat_p99_ms")
            n_desc = "/".join(str(len(by_key[g])) for g in groups)
            svg_iops = render_grouped_bar(
                "Cloud Ceph Evaluation: Wall IOPS",
                f"[fresh-cloud] rounds per arm: {n_desc} (95% t-CI iff n=10; half-range otherwise)",
                groups,
                [("Wall IOPS", PALETTE[0], iops_m, iops_e)],
                "Aggregate IOPS",
            )
            record("cloud_iops.svg", svg_iops, [cloud_csv], "fresh-cloud", "Fig. 7 / 9 (cloud)")
            svg_p99 = render_grouped_bar(
                "Cloud Ceph Evaluation: Pooled p99 Completion Latency",
                f"[fresh-cloud] rounds per arm: {n_desc} (histogram-pooled across clients)",
                groups,
                [("Pooled clat p99 (ms)", PALETTE[1], p99_m, p99_e)],
                "p99 Latency (ms)",
            )
            record("cloud_p99.svg", svg_p99, [cloud_csv], "fresh-cloud", "Fig. 8 / 9 (cloud)")
        else:
            missing.append(dict(figure="cloud_*.svg", expected_input=str(cloud_csv)))

    # Write gallery index.html and provenance manifest.json
    cards = []
    for item in produced:
        cards.append(
            f"<section><h3>{esc(item['figure'])} — {esc(item['paper_ref'])} "
            f"[{esc(item['provenance'])}]</h3>"
            f"<img src='{esc(item['figure'])}' alt='{esc(item['figure'])}'/></section>"
        )
    miss_html = ""
    if missing:
        items = "".join(
            f"<li><code>{esc(m['figure'])}</code>: missing <code>{esc(m['expected_input'])}</code></li>"
            for m in missing
        )
        miss_html = f"<h2>Not Generated (Missing Inputs)</h2><ul>{items}</ul>"
    index_html = (
        "<!doctype html><html><head><meta charset='utf-8'><title>BLAST AE Figures</title>"
        "<style>body{font-family:system-ui,sans-serif;max-width:960px;margin:2rem auto;padding:0 1rem}"
        "section{margin:2rem 0;border:1px solid #e5e7eb;padding:1rem;border-radius:6px}"
        "img{max-width:100%;height:auto}</style></head><body>"
        "<h1>BLAST Artifact Evaluation Figures</h1>"
        "<p>Every figure carries its provenance tag in the subtitle. "
        "Simulation and microbenchmark figures do not replace real-cluster I/O measurements.</p>"
        + "\n".join(cards)
        + miss_html
        + "</body></html>\n"
    )
    (out_dir / "index.html").write_text(index_html, encoding="utf-8")
    manifest = dict(
        kind="blast-ae-plot-manifest",
        produced=produced,
        missing=missing,
    )
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"Generated {len(produced)} SVG figure(s) in {out_dir}; {len(missing)} skipped due to missing inputs.")
    return manifest


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--in", dest="in_dir", type=Path,
                     default=Path(__file__).resolve().parents[1] / "evidence",
                     help="Directory containing AE CSV evidence (default: ae/evidence)")
    cli.add_argument("--out", type=Path, required=True, help="New output directory for SVG figures")
    cli.add_argument("--solver", type=Path, help="Optional solver.csv path (overrides IN/solver.csv)")
    cli.add_argument("--ambry", type=Path, help="Optional ambry-http.csv path (overrides IN/ambry-http.csv)")
    cli.add_argument("--cloud-rounds", type=Path, help="Optional rounds.csv produced by ae/analysis/stats.py")
    args = cli.parse_args()
    if args.out.exists():
        cli.error(f"output directory already exists: {args.out}")
    generate_all(args.in_dir, args.out, solver_csv=args.solver,
                 ambry_csv=args.ambry, cloud_csv=args.cloud_rounds)


if __name__ == "__main__":
    main()
