"""README animation (self-contained: pip install cairocffi; needs ffmpeg).

Regenerate with:  python scripts/render_readme_gif.py docs/assets

README animation for databricks-aws-lakehouse."""

import math
import os
import subprocess
import sys
import tempfile

import cairocffi as cairo

W, H, FPS = 960, 540, 15

# GitHub-dark-ish palette
BG = (0x0D, 0x11, 0x17)
PANEL = (0x16, 0x1B, 0x22)
BORDER = (0x30, 0x36, 0x3D)
TEXT = (0xE6, 0xED, 0xF3)
MUTED = (0x8B, 0x94, 0x9E)
TEAL = (0x2D, 0xD4, 0xBF)
VIOLET = (0xA7, 0x8B, 0xFA)
AMBER = (0xFB, 0xBF, 0x24)
BLUE = (0x58, 0xA6, 0xFF)
GREEN = (0x3F, 0xB9, 0x50)

SANS, MONO = "Inter", "DejaVu Sans Mono"


def rgb(c, a=1.0):
    return (c[0] / 255, c[1] / 255, c[2] / 255, a)


def mix(c1, c2, t):
    return tuple(int(c1[i] + (c2[i] - c1[i]) * t) for i in range(3))


def clamp(x, lo=0.0, hi=1.0):
    return max(lo, min(hi, x))


def ease(t):
    t = clamp(t)
    return t * t * (3 - 2 * t)


def ease_out(t):
    t = clamp(t)
    return 1 - (1 - t) ** 3


def seg(t, a, b):
    """Progress 0..1 of t within [a, b]."""
    return clamp((t - a) / (b - a)) if b > a else float(t >= a)


def rrect(cx, x, y, w, h, r):
    cx.new_path()
    cx.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    cx.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    cx.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    cx.arc(x + r, y + r, r, math.pi, 1.5 * math.pi)
    cx.close_path()


def text(cx, s, x, y, size, color, weight="normal", align="center", font=SANS, alpha=1.0):
    cx.select_font_face(
        font, cairo.FONT_SLANT_NORMAL,
        cairo.FONT_WEIGHT_BOLD if weight == "bold" else cairo.FONT_WEIGHT_NORMAL,
    )
    cx.set_font_size(size)
    xb, _, width, _, _, _ = cx.text_extents(s)
    if align == "center":
        x -= width / 2 + xb
    elif align == "right":
        x -= width + xb
    cx.set_source_rgba(*rgb(color, alpha))
    cx.move_to(x, y)
    cx.show_text(s)
    return width


def background(cx, title, subtitle):
    cx.set_source_rgba(*rgb(BG))
    cx.paint()
    text(cx, title, 32, 44, 22, TEXT, "bold", "left")
    text(cx, subtitle, 32, 68, 13.5, MUTED, align="left")


def node(cx, x, y, w, h, title, sub, act, accent, glow=0.0):
    """act: 0 idle → 1 active. glow: 0..1 pulse when a packet arrives."""
    if glow > 0:
        for i in range(4, 0, -1):
            rrect(cx, x - i * 3, y - i * 3, w + i * 6, h + i * 6, 12 + i * 3)
            cx.set_source_rgba(*rgb(accent, 0.05 * glow))
            cx.fill()
    rrect(cx, x, y, w, h, 10)
    cx.set_source_rgba(*rgb(mix(PANEL, accent, 0.10 * act)))
    cx.fill_preserve()
    cx.set_line_width(1.5 + 0.5 * act)
    cx.set_source_rgba(*rgb(mix(BORDER, accent, act)))
    cx.stroke()
    text(cx, title, x + w / 2, y + h / 2 - (3 if sub else -5), 14.5, mix(MUTED, TEXT, 0.4 + 0.6 * act), "bold")
    if sub:
        text(cx, sub, x + w / 2, y + h / 2 + 15, 11, mix(MUTED, accent, 0.6 * act), font=MONO)


def edge(cx, pts, prog, accent, dim_alpha=1.0):
    """Polyline; dim base always, bright overlay up to prog (0..1)."""
    cx.set_line_width(2)
    cx.set_line_cap(cairo.LINE_CAP_ROUND)
    cx.set_line_join(cairo.LINE_JOIN_ROUND)
    cx.set_source_rgba(*rgb(BORDER, dim_alpha))
    cx.move_to(*pts[0])
    for p in pts[1:]:
        cx.line_to(*p)
    cx.stroke()
    if prog <= 0:
        return
    lens = [math.dist(pts[i], pts[i + 1]) for i in range(len(pts) - 1)]
    target = sum(lens) * clamp(prog)
    cx.set_source_rgba(*rgb(accent))
    cx.move_to(*pts[0])
    acc = 0
    for i, L in enumerate(lens):
        if acc + L >= target:
            f = (target - acc) / L if L else 1
            cx.line_to(pts[i][0] + (pts[i + 1][0] - pts[i][0]) * f, pts[i][1] + (pts[i + 1][1] - pts[i][1]) * f)
            break
        cx.line_to(*pts[i + 1])
        acc += L
    cx.stroke()
    # arrowhead at the end once complete
    if prog >= 1:
        (x0, y0), (x1, y1) = pts[-2], pts[-1]
        ang = math.atan2(y1 - y0, x1 - x0)
        cx.move_to(x1, y1)
        cx.line_to(x1 - 9 * math.cos(ang - 0.45), y1 - 9 * math.sin(ang - 0.45))
        cx.line_to(x1 - 9 * math.cos(ang + 0.45), y1 - 9 * math.sin(ang + 0.45))
        cx.close_path()
        cx.fill()


def point_on(pts, prog):
    lens = [math.dist(pts[i], pts[i + 1]) for i in range(len(pts) - 1)]
    target = sum(lens) * clamp(prog)
    acc = 0
    for i, L in enumerate(lens):
        if acc + L >= target:
            f = (target - acc) / L if L else 1
            return (pts[i][0] + (pts[i + 1][0] - pts[i][0]) * f, pts[i][1] + (pts[i + 1][1] - pts[i][1]) * f)
        acc += L
    return pts[-1]


def packet(cx, p, accent, label=None):
    for r, a in ((11, 0.18), (7, 0.35)):
        cx.arc(p[0], p[1], r, 0, 2 * math.pi)
        cx.set_source_rgba(*rgb(accent, a))
        cx.fill()
    cx.arc(p[0], p[1], 4.5, 0, 2 * math.pi)
    cx.set_source_rgba(*rgb(accent))
    cx.fill()
    if label:
        text(cx, label, p[0], p[1] - 16, 10.5, accent, font=MONO)


def section_label(cx, x, y, num, label, accent, alpha):
    cx.arc(x + 11, y - 5, 11, 0, 2 * math.pi)
    cx.set_source_rgba(*rgb(accent, alpha))
    cx.fill()
    text(cx, num, x + 11, y, 12.5, BG, "bold", alpha=alpha)
    text(cx, label, x + 30, y, 13, accent, "bold", "left", alpha=alpha)


def encode(frames_dir, n, out_path, hold_last=0):
    pal = os.path.join(frames_dir, "pal.png")
    pattern = os.path.join(frames_dir, "f%04d.png")
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-framerate", str(FPS), "-i", pattern,
         "-vf", "palettegen=max_colors=96:stats_mode=full:reserve_transparent=0", pal],
        check=True,
    )
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-framerate", str(FPS), "-i", pattern, "-i", pal,
         "-lavfi", "paletteuse=dither=none:diff_mode=rectangle", "-loop", "0", out_path],
        check=True,
    )


def render(name, dur, draw, out_dir="."):
    n = int(dur * FPS)
    with tempfile.TemporaryDirectory() as td:
        surf = cairo.ImageSurface(cairo.FORMAT_RGB24, W, H)
        for i in range(n):
            cx = cairo.Context(surf)
            cx.set_antialias(cairo.ANTIALIAS_BEST)
            draw(cx, i / FPS)
            surf.write_to_png(os.path.join(td, f"f{i:04d}.png"))
        out = os.path.join(out_dir, name)
        encode(td, n, out)
    print(f"{name}: {n} frames, {os.path.getsize(out) / 1024:.0f} KB")



import sys


BRONZE = (0xD9, 0x8A, 0x4E)
SILVER = (0xB8, 0xC4, 0xD0)
GOLD = AMBER

NW, NH = 168, 50
COLS = {"src": 24, "bronze": 214, "silver": 404, "gold": 594, "out": 800}
ROWS = [112, 178, 244, 310]
OUT_W = 136

SOURCES = [("S3 landing", "JSON events"), ("AWS DMS", "CDC parquet"), ("CRM export", "CSV"), ("Kinesis", "optional")]
BRONZE_T = [("raw_events", "Auto Loader"), ("raw_cdc_orders", "Op I/U/D mapped"), ("raw_customers", "raw PII kept here"), ("raw_kinesis_stream", "if configured")]
SILVER_T = [("silver_events", "dedup · watermark"), ("silver_orders", "SCD Type 2"), ("silver_customers", "PII masked"), ("silver_stream_events", "parsed JSON")]
GOLD_T = [("daily_revenue", "KPIs"), ("customer_360", "segments · churn"), ("product_perf", "monthly rank"), ("ml_features", "no label leakage")]
OUTS = [("BI / SQL", "dashboards", 145), ("Churn model", "MLflow · UC alias", 277)]

WAVES = {"src": 0.4, "bronze": 1.6, "silver": 3.0, "gold": 4.4, "out": 5.8}
HOP = 0.9
DUR = 11.5


def mid(col, row, w=NW):
    return (COLS[col], ROWS[row] + NH / 2), (COLS[col] + w, ROWS[row] + NH / 2)


def straight(c1, c2, row):
    a = mid(c1, row)[1]
    b = mid(c2, row)[0]
    return [a, b]


def bus(c1, r1, c2, r2, x_bus, w2=NW, y2=None):
    a = mid(c1, r1)[1]
    by = (ROWS[r2] + NH / 2) if y2 is None else y2
    return [a, (x_bus, a[1]), (x_bus, by), (COLS[c2], by)]


SILVER_TO_GOLD = [
    bus("silver", 1, "gold", 0, 586),  # orders -> daily revenue
    bus("silver", 1, "gold", 2, 586),  # orders -> product perf
    bus("silver", 1, "gold", 1, 586),  # orders -> c360
    bus("silver", 0, "gold", 1, 580),  # events -> c360
    bus("silver", 2, "gold", 1, 580),  # customers -> c360
]
C360_TO_ML = [(COLS["gold"] + NW, ROWS[1] + NH / 2 + 8), (COLS["gold"] + NW + 10, ROWS[1] + NH / 2 + 8),
              (COLS["gold"] + NW + 10, ROWS[3] + NH / 2), (COLS["gold"] + NW, ROWS[3] + NH / 2)]
GOLD_TO_OUT = [
    bus("gold", 0, "out", 0, 788, y2=OUTS[0][2] + NH / 2),
    bus("gold", 2, "out", 0, 788, y2=OUTS[0][2] + NH / 2),
    bus("gold", 3, "out", 0, 794, y2=OUTS[1][2] + NH / 2),
]


def column_header(cx, col, label, color, t_on, w=NW):
    a = ease(seg(t, t_on - 0.3, t_on)) if (t := cx._t) else 0
    text(cx, label, COLS[col] + w / 2, 98, 12.5, color, "bold", alpha=max(0.35, a))


def frame(cx, t):
    cx._t = t
    background(
        cx,
        "How databricks-aws-lakehouse works",
        "One Lakeflow (DLT) pipeline: raw files and CDC → bronze → silver → gold → BI and an MLflow churn model",
    )
    for col, label, color in (("src", "SOURCES · AWS", TEAL), ("bronze", "BRONZE", BRONZE), ("silver", "SILVER", SILVER), ("gold", "GOLD", GOLD)):
        column_header(cx, col, label, color, WAVES[col])
    column_header(cx, "out", "CONSUMERS", GREEN, WAVES["out"], w=OUT_W)

    # edges (dim base, lit as the wave passes)
    p_sb = ease(seg(t, WAVES["src"] + 0.4, WAVES["bronze"]))
    p_bs = ease(seg(t, WAVES["bronze"] + 0.4, WAVES["silver"]))
    p_sg = ease(seg(t, WAVES["silver"] + 0.4, WAVES["gold"]))
    p_go = ease(seg(t, WAVES["gold"] + 0.4, WAVES["out"]))
    for r in range(4):
        dim = 0.45 if r == 3 else 1.0
        edge(cx, straight("src", "bronze", r), p_sb, BRONZE, dim)
        edge(cx, straight("bronze", "silver", r), p_bs, SILVER, dim)
    for path in SILVER_TO_GOLD:
        edge(cx, path, p_sg, GOLD)
    edge(cx, C360_TO_ML, ease(seg(t, WAVES["gold"] + 0.2, WAVES["gold"] + 0.8)), GOLD)
    for path in GOLD_TO_OUT:
        edge(cx, path, p_go, GREEN)

    # nodes
    def act_for(col):
        on = WAVES[col]
        return ease(seg(t, on - 0.2, on + 0.2)), max(0.0, 1 - abs(t - on) / 0.5)

    for col, items, color in (("src", SOURCES, TEAL), ("bronze", BRONZE_T, BRONZE), ("silver", SILVER_T, SILVER), ("gold", GOLD_T, GOLD)):
        a, g = act_for(col)
        for r, (title, sub) in enumerate(items):
            optional = r == 3 and col != "gold"  # the Kinesis path is optional
            ar = a * (0.55 if optional else 1.0)
            node(cx, COLS[col], ROWS[r], NW, NH, title, sub, ar, color, g * (0.5 if optional else 1))
    a, g = act_for("out")
    for title, sub, y in OUTS:
        node(cx, COLS["out"], y, OUT_W, NH, title, sub, a, GREEN, g)

    # moving packets for the current hop
    if WAVES["src"] + 0.4 <= t < WAVES["bronze"]:
        p = ease(seg(t, WAVES["src"] + 0.4, WAVES["bronze"]))
        for r in range(3):
            packet(cx, point_on(straight("src", "bronze", r), p), BRONZE)
    if WAVES["bronze"] + 0.4 <= t < WAVES["silver"]:
        p = ease(seg(t, WAVES["bronze"] + 0.4, WAVES["silver"]))
        for r in range(3):
            packet(cx, point_on(straight("bronze", "silver", r), p), SILVER)
    if WAVES["silver"] + 0.4 <= t < WAVES["gold"]:
        p = ease(seg(t, WAVES["silver"] + 0.4, WAVES["gold"]))
        for path in SILVER_TO_GOLD[:4]:
            packet(cx, point_on(path, p), GOLD)
    if WAVES["gold"] + 0.4 <= t < WAVES["out"]:
        p = ease(seg(t, WAVES["gold"] + 0.4, WAVES["out"]))
        for path in GOLD_TO_OUT:
            packet(cx, point_on(path, p), GREEN)

    # governance strip
    ga = ease(seg(t, 6.8, 7.4))
    strip = [
        ("Unity Catalog", "bronze · silver · gold catalogs", VIOLET),
        ("Terraform", "VPC · IAM · S3/KMS · workspace", BLUE),
        ("Asset Bundle + CI", "1 pipeline · daily job · tests", TEAL),
    ]
    xs = [24, 334, 644]
    for (title, sub, col), x in zip(strip, xs, strict=True):
        stagger = ease(seg(t, 6.8 + 0.25 * xs.index(x), 7.3 + 0.25 * xs.index(x)))
        if stagger > 0:
            node(cx, x, 396, 292, 56, title, sub, stagger * ga, col)
    text(cx, "GOVERNANCE & DEPLOYMENT", 24, 386, 11, MUTED, "bold", "left", alpha=ga)

    fa = ease(seg(t, 8.3, 8.8))
    text(
        cx,
        "Transform logic lives in src/lakehouse and is unit-tested with local PySpark; the DLT files are thin wrappers.",
        W / 2, H - 24, 12.5, MUTED, alpha=fa,
    )

    fo = seg(t, DUR - 0.6, DUR)
    if fo > 0:
        cx.set_source_rgba(*rgb(BG, ease(fo)))
        cx.paint()


if __name__ == "__main__":
    render("how-it-works.gif", DUR, frame, sys.argv[1] if len(sys.argv) > 1 else ".")
