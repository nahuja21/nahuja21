#!/usr/bin/env python3
"""Polish the generated 3D contribution skyline SVGs into HUD telemetry panels.

Usage: polish_3d_hud.py <dir-with-profile-hud-{dark,light}.svg>

- drops the radar chart, language donut, star/fork counters and floating date
- stretches bar heights slightly (steeper skyline) and adds a crimson glow/pulse on peak towers
- scales and centers the skyline to fill a HUD panel that matches assets/hud-*.svg
- writes the contribution count and day span parsed from the source SVG into the HUD readouts
"""
import math
import re
import sys
import xml.etree.ElementTree as ET
from datetime import date
from pathlib import Path

SVG_NS = "http://www.w3.org/2000/svg"
ET.register_namespace("", SVG_NS)
T = lambda e: e.tag.split("}")[1]

HEIGHT_GAIN = 1.35   # extra bar height on top of the base slab
BASE_H = 2.6         # side height of an empty cell
SIDE_SCALE = 1.15    # vertical scale baked into the generator's side transforms

W = 1200             # output panel size
TOP_BAND = 64
BOTTOM_BAND = 50
SIDE_PAD = 30
ZOOM = 1.0

THEMES = {
    "dark": dict(
        bg0="#090C12", bg1="#111622", grid="#1F2937", grid_op="1", border="#30363D",
        accent="#EF4444", muted="#8B949E", glow_op="0.20", scan_op="0.35",
        peak_top="rgb(255, 92, 92)", peak_left="rgb(226, 66, 66)", peak_right="rgb(190, 52, 52)",
        glow="#FF4D4D",
    ),
    "light": dict(
        bg0="#FFFFFF", bg1="#F6F8FA", grid="#D0D7DE", grid_op="0.6", border="#D0D7DE",
        accent="#DC2626", muted="#57606A", glow_op="0.10", scan_op="0.22",
        peak_top="rgb(200, 26, 26)", peak_left="rgb(160, 20, 20)", peak_right="rgb(128, 16, 16)",
        glow="#DC2626",
    ),
}

MONO = "ui-monospace, SFMono-Regular, Menlo, monospace"


def mat_mul(A, B):
    return (A[0]*B[0]+A[2]*B[1], A[1]*B[0]+A[3]*B[1], A[0]*B[2]+A[2]*B[3], A[1]*B[2]+A[3]*B[3],
            A[0]*B[4]+A[2]*B[5]+A[4], A[1]*B[4]+A[3]*B[5]+A[5])


def parse_tf(s):
    M = (1, 0, 0, 1, 0, 0)
    for name, args in re.findall(r"(\w+)\(([^)]*)\)", s or ""):
        a = [float(x) for x in re.split(r"[\s,]+", args.strip()) if x]
        if name == "translate":
            t = (1, 0, 0, 1, a[0], a[1] if len(a) > 1 else 0)
        elif name == "scale":
            t = (a[0], 0, 0, a[1] if len(a) > 1 else a[0], 0, 0)
        elif name == "skewY":
            t = (1, math.tan(math.radians(a[0])), 0, 1, 0, 0)
        elif name == "skewX":
            t = (1, 0, math.tan(math.radians(a[0])), 1, 0, 0)
        elif name == "matrix":
            t = tuple(a)
        else:
            raise ValueError(f"unsupported transform {name}")
        M = mat_mul(M, t)
    return M


def apply(M, x, y):
    return (M[0]*x + M[2]*y + M[4], M[1]*x + M[3]*y + M[5])


def is_cell(g):
    return T(g) == "g" and any(T(x) == "rect" and (x.get("class") or "").startswith("cont-") for x in g)


def cell_level(g):
    for x in g:
        cl = x.get("class") or ""
        m = re.match(r"cont-top-(\d)", cl)
        if m:
            return int(m.group(1))
    return 0


def steepen(g):
    """Increase the height of a raised bar while keeping its base fixed."""
    sides = [x for x in g if T(x) == "rect" and (x.get("class") or "").startswith(("cont-left", "cont-right"))]
    if not sides:
        return
    h = float(sides[0].get("height"))
    if h <= BASE_H + 1e-6:
        return
    m = re.match(r"translate\(([-\d.]+)[ ,]+([-\d.]+)\)", g.get("transform", ""))
    if not m:
        return
    x, y = float(m.group(1)), float(m.group(2))
    base = y + (h - BASE_H) * SIDE_SCALE
    nh = BASE_H + (h - BASE_H) * HEIGHT_GAIN
    ny = base - (nh - BASE_H) * SIDE_SCALE
    g.set("transform", f"translate({x:g} {ny:.2f})")
    for a in g:
        if T(a) == "animateTransform" and a.get("type") == "translate":
            vals = a.get("values", "").split(";")
            if len(vals) == 2:
                start = vals[0].split()[0]
                a.set("values", f"{start} {base:.2f};{x:g} {ny:.2f}")
    for s in sides:
        s.set("height", f"{nh:.2f}")
        for a in s:
            if T(a) == "animate" and a.get("attributeName") == "height":
                a.set("values", f"{BASE_H};{nh:.2f}")


def bbox(cells):
    """Bounding box of the cells in their final (post-animation) state."""
    xs, ys = [], []
    for g in cells:
        G = parse_tf(g.get("transform"))
        for r in g:
            if T(r) != "rect":
                continue
            M = mat_mul(G, parse_tf(r.get("transform")))
            x, y = float(r.get("x", 0)), float(r.get("y", 0))
            w, h = float(r.get("width")), float(r.get("height"))
            for px, py in [(x, y), (x + w, y), (x, y + h), (x + w, y + h)]:
                px2, py2 = apply(M, px, py)
                xs.append(px2)
                ys.append(py2)
    return min(xs), min(ys), max(xs), max(ys)


def readouts(root):
    count, span = None, None
    for t in root.iter():
        if T(t) != "text":
            continue
        txt = (t.text or "").strip()
        if count is None and "fill-strong" in (t.get("class") or "") and re.fullmatch(r"[\d,]+", txt):
            count = txt
        m = re.fullmatch(r"(\d{4}-\d{2}-\d{2})\s*/\s*(\d{4}-\d{2}-\d{2})", txt)
        if m:
            span = (m.group(1), m.group(2))
    days = None
    if span:
        d0 = date.fromisoformat(span[0]); d1 = date.fromisoformat(span[1])
        days = (d1 - d0).days + 1
    return count or "0", span, days


def frame_defs(th, uid):
    return f'''<defs>
    <linearGradient id="hud-bg-{uid}" x1="0" y1="0" x2="{W}" y2="100%" gradientUnits="userSpaceOnUse">
      <stop offset="0%" stop-color="{th['bg0']}"/>
      <stop offset="50%" stop-color="{th['bg1']}"/>
      <stop offset="100%" stop-color="{th['bg0']}"/>
    </linearGradient>
    <radialGradient id="hud-glow-{uid}" cx="78%" cy="30%" r="55%">
      <stop offset="0%" stop-color="{th['accent']}" stop-opacity="{th['glow_op']}"/>
      <stop offset="60%" stop-color="{th['accent']}" stop-opacity="0.03"/>
      <stop offset="100%" stop-color="{th['bg0']}" stop-opacity="0"/>
    </radialGradient>
    <pattern id="hud-grid-{uid}" width="24" height="24" patternUnits="userSpaceOnUse">
      <path d="M 24 0 L 0 0 0 24" fill="none" stroke="{th['grid']}" stroke-width="0.7" stroke-opacity="{th['grid_op']}"/>
    </pattern>
    <linearGradient id="scan-grad-{uid}" x1="0" y1="0" x2="140" y2="0" gradientUnits="userSpaceOnUse">
      <stop offset="0%" stop-color="{th['accent']}" stop-opacity="0"/>
      <stop offset="50%" stop-color="{th['accent']}" stop-opacity="{th['scan_op']}"/>
      <stop offset="100%" stop-color="{th['accent']}" stop-opacity="0"/>
    </linearGradient>
    <filter id="peak-glow-{uid}" x="-60%" y="-60%" width="220%" height="220%">
      <feDropShadow dx="0" dy="0" stdDeviation="5" flood-color="{th['glow']}" flood-opacity="0.9"/>
    </filter>
    <clipPath id="clip-hud-{uid}"><rect width="{W}" height="HGT" rx="14"/></clipPath>
  </defs>'''


def polish(path: Path, theme: str):
    th = THEMES[theme]
    tree = ET.parse(path)
    root = tree.getroot()
    count, span, days = readouts(root)

    groups = [c for c in root if T(c) == "g"]
    main = max(groups, key=lambda g: sum(is_cell(k) for k in g))
    cells = [k for k in main if is_cell(k)]
    if not cells:
        raise SystemExit(f"no contribution cells found in {path}")

    for g in cells:
        steepen(g)
        if cell_level(g) >= 4:
            g.set("filter", f"url(#peak-glow-{theme})")
            pulse = ET.Element(f"{{{SVG_NS}}}animate")
            pulse.set("attributeName", "opacity")
            pulse.set("values", "1;0.7;1")
            pulse.set("dur", "2.6s")
            pulse.set("repeatCount", "indefinite")
            g.insert(0, pulse)

    x0, y0, x1, y1 = bbox(cells)
    bw, bh = x1 - x0, y1 - y0
    avail_w = W - 2 * SIDE_PAD
    s = avail_w / bw
    # Isometric band: the bbox corners off the diagonal are empty, so over-zoom slightly and
    # let only empty corner space run toward the panel edges (bars stay fully inside).
    s *= ZOOM
    content_h = bh * s
    H = int(round(TOP_BAND + content_h + BOTTOM_BAND))
    tx = SIDE_PAD - x0 * s
    ty = TOP_BAND - y0 * s

    # serialize cells
    cells_xml = "".join(ET.tostring(g, encoding="unicode") for g in cells)

    style = f'''<style>
    @keyframes sweep {{ 0% {{ transform: translateX(-180px); opacity: 0; }} 20% {{ opacity: 0.25; }} 80% {{ opacity: 0.25; }} 100% {{ transform: translateX({W + 20}px); opacity: 0; }} }}
    .scan {{ animation: sweep 6s ease-in-out infinite; }}
  </style>'''
    defs = frame_defs(th, theme).replace('height="HGT"', f'height="{H}"')
    right_label = f"{count} CONTRIBUTIONS" + (f" // {days}D" if days else "")
    span_label = f"{span[0]} &#8594; {span[1]}" if span else ""
    by = H - 24
    frame_top = f'''<g clip-path="url(#clip-hud-{theme})">
    <rect width="{W}" height="{H}" rx="14" fill="url(#hud-bg-{theme})"/>
    <rect width="{W}" height="{H}" fill="url(#hud-grid-{theme})"/>
    <rect width="{W}" height="{H}" fill="url(#hud-glow-{theme})"/>
    <rect class="scan" x="0" y="0" width="140" height="{H}" fill="url(#scan-grad-{theme})"/>
  </g>'''
    overlay = f'''<rect x="0.75" y="0.75" width="{W - 1.5}" height="{H - 1.5}" rx="13.25" fill="none" stroke="{th['border']}" stroke-width="1.5"/>
  <path d="M20 36 V20 H36 M{W - 36} 20 H{W - 20} V36 M20 {H - 36} V{H - 20} H36 M{W - 36} {H - 20} H{W - 20} V{H - 36}" fill="none" stroke="{th['accent']}" stroke-width="2"/>
  <g font-family="{MONO}" font-size="12" letter-spacing="2">
    <text x="48" y="42" fill="{th['accent']}">02 // CONTRIBUTION SKYLINE</text>
    <text x="{W - 48}" y="42" text-anchor="end" fill="{th['muted']}">{right_label}</text>
  </g>
  <g font-family="{MONO}" font-size="11" letter-spacing="1.5">
    <text x="48" y="{by}" fill="{th['muted']}">{span_label}</text>
    <text x="{W - 48}" y="{by}" text-anchor="end" fill="{th['muted']}">NAHUJA21 // 3D CONTRIB</text>
  </g>'''
    out = (f'<svg xmlns="{SVG_NS}" width="{W}" height="{H}" viewBox="0 0 {W} {H}" fill="none">\n  {style}\n  {defs}\n'
           f'  {frame_top}\n  <g transform="translate({tx:.2f} {ty:.2f}) scale({s:.4f})">\n{cells_xml}\n  </g>\n  {overlay}\n</svg>\n')
    # carry over contribution colour classes from the generator
    src_style = next((c for c in root if T(c) == "style"), None)
    if src_style is not None and src_style.text:
        css = re.sub(r"\*\s*\{[^}]*\}", "", src_style.text)
        out = out.replace("</style>", css.strip() + "\n  </style>", 1)
    path.write_text(out)
    print(f"{path.name}: {count} contributions, span {span}, {days} days, cells {len(cells)}, "
          f"bbox {[round(v,1) for v in (x0,y0,x1,y1)]}, scale {s:.3f}, panel {W}x{H}")


if __name__ == "__main__":
    d = Path(sys.argv[1] if len(sys.argv) > 1 else "profile-3d-contrib")
    for theme in ("dark", "light"):
        polish(d / f"profile-hud-{theme}.svg", theme)
