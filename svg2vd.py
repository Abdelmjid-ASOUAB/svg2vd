#!/usr/bin/env python3
"""
svg2vd.py — Convert a Figma-exported SVG to an Android VectorDrawable XML,
preserving gradients (including mask-based fade effects) via aapt:attr.

Android Studio's built-in Vector Asset importer silently drops <mask> elements,
producing broken <group><clip-path> blocks with no gradient. This script reads
the SVG's <linearGradient> and <mask> definitions directly and emits the
correct <aapt:attr><gradient> blocks Android needs.

VectorDrawable only supports <path>, so basic shapes (<circle>, <ellipse>,
<rect>, <line>, <polygon>, <polyline>) are converted to equivalent path data
instead of being silently dropped.

Note: element-level transforms are not applied — coordinates are taken as-is,
matching how <path> elements are already handled.

Usage:
    python svg2vd.py input.svg                 # writes input.xml next to it
    python svg2vd.py input.svg output.xml
    python svg2vd.py *.svg --out-dir res/drawable

Requires Python 3.8+. Standard library only.
"""

import argparse
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

SVG_NS = "http://www.w3.org/2000/svg"
NS = {"svg": SVG_NS}

NUM_RE = re.compile(r"-?\d*\.?\d+(?:[eE][+-]?\d+)?")

# Basic SVG shapes that VectorDrawable can't render directly; we convert
# each to <path> data so they survive the conversion.
SHAPE_TAGS = ("circle", "ellipse", "rect", "line", "polygon", "polyline")


# ───────────────────────── helpers ──────────────────────────

def round_num(value, decimals=3):
    """Return a clean numeric string (no trailing zeros, no trailing dot)."""
    try:
        f = float(value)
    except (ValueError, TypeError):
        return str(value)
    if f == int(f):
        return str(int(f))
    return f"{f:.{decimals}f}".rstrip("0").rstrip(".")


def round_path_data(d, decimals=3):
    """Round every numeric token in an SVG path data string."""
    if not d:
        return ""
    return NUM_RE.sub(lambda m: round_num(m.group(0), decimals), d).strip()


def parse_style(style_str):
    if not style_str:
        return {}
    out = {}
    for part in style_str.split(";"):
        if ":" in part:
            k, v = part.split(":", 1)
            out[k.strip()] = v.strip()
    return out


def get_attr_or_style(elem, name):
    """Return an attribute, falling back to its style:* entry."""
    v = elem.get(name)
    if v is not None:
        return v
    return parse_style(elem.get("style", "")).get(name)


def url_id(value):
    """Extract the id from a 'url(#xxx)' reference."""
    if not value:
        return None
    m = re.match(r"url\(#([^)]+)\)", value.strip())
    return m.group(1) if m else None


def to_android_color(color_str, opacity=1.0):
    """Convert an SVG color + opacity to Android #AARRGGBB.
    Returns None for 'none' or missing color."""
    if not color_str or color_str.strip().lower() == "none":
        return None
    s = color_str.strip()
    if s.startswith("#"):
        hex_part = s[1:]
        if len(hex_part) == 3:
            hex_part = "".join(c * 2 for c in hex_part)
        if len(hex_part) == 6:
            alpha = max(0, min(255, int(round(float(opacity) * 255))))
            return f"#{alpha:02X}{hex_part.upper()}"
        if len(hex_part) == 8:
            return f"#{hex_part.upper()}"
    # Named colors / rgb() — fallback to black with opacity
    alpha = max(0, min(255, int(round(float(opacity) * 255))))
    return f"#{alpha:02X}000000"


def bake_color(base_hex, opacity):
    """Combine an RGB base color with an alpha from opacity → #AARRGGBB."""
    s = (base_hex or "#000000").lstrip("#")
    if len(s) == 3:
        s = "".join(c * 2 for c in s)
    if len(s) == 8:
        s = s[2:]
    if len(s) != 6:
        s = "000000"
    alpha = max(0, min(255, int(round(float(opacity) * 255))))
    return f"#{alpha:02X}{s.upper()}"


# ──────────────────── shape → path conversion ────────────────────

def _num(elem, name, default=0.0):
    """Read a numeric attribute, tolerating units/garbage; default on failure."""
    raw = elem.get(name)
    if raw is None:
        return None if default is None else float(default)
    try:
        return float(raw)
    except (TypeError, ValueError):
        m = NUM_RE.search(str(raw))
        return float(m.group(0)) if m else (None if default is None else float(default))


def _ellipse_path(cx, cy, rx, ry):
    """Path data for an ellipse, drawn as two half-arcs (matches SVG exactly)."""
    return (f"M{cx - rx} {cy}"
            f"a{rx} {ry} 0 1 0 {2 * rx} 0"
            f"a{rx} {ry} 0 1 0 {-2 * rx} 0Z")


def _points_to_path(points_str, close):
    """Path data for a polyline/polygon 'points' string."""
    nums = NUM_RE.findall(points_str or "")
    if len(nums) < 4:
        return None
    pairs = [(nums[i], nums[i + 1]) for i in range(0, len(nums) - 1, 2)]
    d = f"M{pairs[0][0]} {pairs[0][1]}"
    d += "".join(f"L{x} {y}" for x, y in pairs[1:])
    if close:
        d += "Z"
    return d


def shape_to_path_data(elem, tag):
    """Convert a basic SVG shape element to equivalent path data, or None."""
    if tag == "circle":
        r = _num(elem, "r")
        if not r or r <= 0:
            return None
        return _ellipse_path(_num(elem, "cx"), _num(elem, "cy"), r, r)

    if tag == "ellipse":
        rx, ry = _num(elem, "rx"), _num(elem, "ry")
        if not rx or not ry or rx <= 0 or ry <= 0:
            return None
        return _ellipse_path(_num(elem, "cx"), _num(elem, "cy"), rx, ry)

    if tag == "rect":
        x, y = _num(elem, "x"), _num(elem, "y")
        w, h = _num(elem, "width"), _num(elem, "height")
        if w <= 0 or h <= 0:
            return None
        rx, ry = _num(elem, "rx", None), _num(elem, "ry", None)
        if rx is None and ry is None:
            rx = ry = 0.0
        elif rx is None:
            rx = ry
        elif ry is None:
            ry = rx
        rx = max(0.0, min(rx, w / 2))
        ry = max(0.0, min(ry, h / 2))
        if rx == 0 and ry == 0:
            return f"M{x} {y}h{w}v{h}h{-w}Z"
        # Rounded rectangle, clockwise from the top-left straight edge.
        return (f"M{x + rx} {y}"
                f"h{w - 2 * rx}"
                f"a{rx} {ry} 0 0 1 {rx} {ry}"
                f"v{h - 2 * ry}"
                f"a{rx} {ry} 0 0 1 {-rx} {ry}"
                f"h{-(w - 2 * rx)}"
                f"a{rx} {ry} 0 0 1 {-rx} {-ry}"
                f"v{-(h - 2 * ry)}"
                f"a{rx} {ry} 0 0 1 {rx} {-ry}"
                f"Z")

    if tag == "line":
        return (f"M{_num(elem, 'x1')} {_num(elem, 'y1')}"
                f"L{_num(elem, 'x2')} {_num(elem, 'y2')}")

    if tag in ("polygon", "polyline"):
        return _points_to_path(elem.get("points"), close=(tag == "polygon"))

    return None


# ───────────────────────── parsing ──────────────────────────

def parse_gradients(root):
    """Return {gradient_id: {x1,y1,x2,y2, stops:[{offset, color, opacity}, ...]}}."""
    gradients = {}
    for g in root.iter(f"{{{SVG_NS}}}linearGradient"):
        gid = g.get("id")
        if not gid:
            continue
        stops = []
        for s in g.findall(f"{{{SVG_NS}}}stop"):
            offset = float(s.get("offset", "0"))
            color = s.get("stop-color") or parse_style(s.get("style", "")).get(
                "stop-color"
            ) or "#000000"
            op_raw = s.get("stop-opacity") or parse_style(s.get("style", "")).get(
                "stop-opacity"
            ) or "1"
            try:
                opacity = float(op_raw)
            except ValueError:
                opacity = 1.0
            stops.append({"offset": offset, "color": color, "opacity": opacity})
        gradients[gid] = {
            "x1": g.get("x1", "0"),
            "y1": g.get("y1", "0"),
            "x2": g.get("x2", "0"),
            "y2": g.get("y2", "0"),
            "stops": stops,
        }
    return gradients


def parse_masks(root, gradients):
    """Return {mask_id: descriptor} describing how each mask maps to VectorDrawable.

    Two kinds are recognised:
      * fade mask → {"gradient_id": gid} — content is a gradient fill; the fill is
        baked into the masked path as a soft alpha ramp (see emit_path Case A).
      * clip mask → {"clip": path_data} — content is one or more solid shapes.
        Android has no soft mask, so the masked children are hard-clipped to the
        union of those shapes via <group><clip-path> (see emit_clip_group).

    A gradient fill anywhere in the mask wins (fade takes priority), matching the
    Figma export idiom where fade masks hold a single gradient path.
    """
    masks = {}
    for m in root.iter(f"{{{SVG_NS}}}mask"):
        mid = m.get("id")
        if not mid:
            continue
        clip_parts = []
        gradient_id = None
        for child in m.iter():
            ctag = child.tag.split("}")[-1] if "}" in child.tag else child.tag
            if ctag == "path":
                d = child.get("d")
            elif ctag in SHAPE_TAGS:
                d = shape_to_path_data(child, ctag)
            else:
                continue
            gid = url_id(get_attr_or_style(child, "fill"))
            if gid and gid in gradients:
                gradient_id = gid
                break
            if d:
                clip_parts.append(round_path_data(d))
        if gradient_id:
            masks[mid] = {"gradient_id": gradient_id}
        elif clip_parts:
            masks[mid] = {"clip": "".join(clip_parts)}
    return masks


# ───────────────────────── emission ──────────────────────────

def emit_gradient_block(grad, base_color_hex=None, indent="    "):
    """Emit an <aapt:attr><gradient>...</gradient></aapt:attr> block.
    If base_color_hex is given, alpha is taken from each stop's opacity
    (mask mode). Otherwise the stop's own color+opacity is used.
    """
    x1, y1 = round_num(grad["x1"]), round_num(grad["y1"])
    x2, y2 = round_num(grad["x2"]), round_num(grad["y2"])
    lines = [
        f'{indent}<aapt:attr name="android:fillColor">',
        f'{indent}  <gradient',
        f'{indent}      android:startX="{x1}"',
        f'{indent}      android:startY="{y1}"',
        f'{indent}      android:endX="{x2}"',
        f'{indent}      android:endY="{y2}"',
        f'{indent}      android:type="linear">',
    ]
    for s in grad["stops"]:
        offset = round_num(s["offset"])
        if base_color_hex is not None:
            color = bake_color(base_color_hex, s["opacity"])
        else:
            color = to_android_color(s["color"], s["opacity"])
        lines.append(
            f'{indent}    <item android:offset="{offset}" android:color="{color}"/>'
        )
    lines.append(f'{indent}  </gradient>')
    lines.append(f'{indent}</aapt:attr>')
    return "\n".join(lines)


def emit_path(elem, gradients, mask_ctx=None, d_override=None):
    """Convert a single SVG <path> (or shape-derived path data) to a
    VectorDrawable <path> string."""
    d = d_override if d_override is not None else elem.get("d")
    if not d:
        return None
    d = round_path_data(d)

    fill = get_attr_or_style(elem, "fill")
    fill_opacity = get_attr_or_style(elem, "fill-opacity") or "1"
    fill_rule = get_attr_or_style(elem, "fill-rule")
    stroke = get_attr_or_style(elem, "stroke")
    stroke_width = get_attr_or_style(elem, "stroke-width")

    try:
        fill_opacity = float(fill_opacity)
    except ValueError:
        fill_opacity = 1.0

    # Case A: this path is inside a <g mask="..."> whose mask is a gradient
    if mask_ctx is not None:
        grad = gradients[mask_ctx["gradient_id"]]
        base = fill if fill and fill.startswith("#") else "#000000"
        block = emit_gradient_block(grad, base_color_hex=base)
        return f'  <path\n      android:pathData="{d}">\n{block}\n  </path>'

    # Case B: direct gradient fill
    gid = url_id(fill)
    if gid and gid in gradients:
        grad = gradients[gid]
        block = emit_gradient_block(grad, base_color_hex=None)
        return f'  <path\n      android:pathData="{d}">\n{block}\n  </path>'

    # Case C: plain fill / stroke
    attrs = [f'      android:pathData="{d}"']
    if fill and fill.strip().lower() != "none":
        col = to_android_color(fill, fill_opacity)
        if col:
            attrs.append(f'      android:fillColor="{col}"')
    elif stroke and stroke.strip().lower() != "none":
        # Stroke-only paths need an explicit transparent fill in VectorDrawable
        attrs.append(f'      android:fillColor="#00000000"')

    if stroke and stroke.strip().lower() != "none":
        attrs.append(f'      android:strokeColor="{to_android_color(stroke)}"')
        if stroke_width:
            attrs.append(f'      android:strokeWidth="{round_num(stroke_width)}"')

    if fill_rule == "evenodd":
        attrs.append(f'      android:fillType="evenOdd"')

    return "  <path\n" + "\n".join(attrs) + "/>"


def emit_clip_group(clip_d, inner_paths):
    """Wrap already-emitted <path> strings in a <group> that hard-clips them to
    `clip_d`. This is the VectorDrawable stand-in for a solid SVG clip mask —
    without it the masked children (e.g. streaks that overrun their container)
    render past the mask boundary."""
    lines = [
        "  <group>",
        f'    <clip-path android:pathData="{clip_d}"/>',
    ]
    for s in inner_paths:
        # Nest each emitted path under the group by indenting two more spaces.
        lines.append("\n".join("  " + ln for ln in s.split("\n")))
    lines.append("  </group>")
    return "\n".join(lines)


# ───────────────────────── walk ──────────────────────────

def walk(elem, gradients, masks, out_paths):
    tag = elem.tag.split("}")[-1] if "}" in elem.tag else elem.tag

    if tag in ("mask", "defs", "clipPath", "linearGradient",
               "radialGradient", "stop", "title", "desc", "metadata"):
        return

    if tag == "path":
        s = emit_path(elem, gradients)
        if s:
            out_paths.append(s)
        return

    if tag in SHAPE_TAGS:
        pd = shape_to_path_data(elem, tag)
        if pd:
            s = emit_path(elem, gradients, d_override=pd)
            if s:
                out_paths.append(s)
        return

    if tag == "g":
        mid = url_id(elem.get("mask"))
        if mid and mid in masks:
            mctx = masks[mid]
            if "gradient_id" in mctx:
                # Fade mask — emit each child (path or shape) with the gradient
                # baked into it as a soft alpha ramp.
                for child in elem:
                    ctag = child.tag.split("}")[-1]
                    if ctag == "path":
                        s = emit_path(child, gradients, mask_ctx=mctx)
                    elif ctag in SHAPE_TAGS:
                        pd = shape_to_path_data(child, ctag)
                        s = emit_path(child, gradients, mask_ctx=mctx,
                                      d_override=pd) if pd else None
                    else:
                        s = None
                    if s:
                        out_paths.append(s)
            else:
                # Clip mask — hard-clip the masked subtree to the mask shape via
                # a <group><clip-path>. Recurse so nested groups/shapes are kept.
                inner = []
                for child in elem:
                    walk(child, gradients, masks, inner)
                if inner:
                    out_paths.append(emit_clip_group(mctx["clip"], inner))
            return
        for child in elem:
            walk(child, gradients, masks, out_paths)
        return

    # svg root or other container — recurse
    for child in elem:
        walk(child, gradients, masks, out_paths)


# ───────────────────────── top-level ──────────────────────────

def get_dimensions(root):
    vb = (root.get("viewBox") or "0 0 24 24").split()
    if len(vb) < 4:
        vb = ["0", "0", "24", "24"]
    width = re.sub(r"[^0-9.]", "", str(root.get("width", vb[2]))) or vb[2]
    height = re.sub(r"[^0-9.]", "", str(root.get("height", vb[3]))) or vb[3]
    return round_num(width), round_num(height), round_num(vb[2]), round_num(vb[3])


def build_vector_xml(root):
    """Core conversion: an SVG ElementTree root → (VectorDrawable XML string, stats).

    Shared by both the CLI (file in/out) and the web app (string in/out) so the
    exact same engine — gradients, masks, shape→path — drives every output.
    """
    gradients = parse_gradients(root)
    masks = parse_masks(root, gradients)
    width, height, vb_w, vb_h = get_dimensions(root)

    out_paths = []
    walk(root, gradients, masks, out_paths)

    needs_aapt = any("aapt:attr" in p for p in out_paths)
    aapt_ns = '\n    xmlns:aapt="http://schemas.android.com/aapt"' if needs_aapt else ""

    body = "\n".join(out_paths)
    output = (
        f'<vector xmlns:android="http://schemas.android.com/apk/res/android"{aapt_ns}\n'
        f'    android:width="{width}dp"\n'
        f'    android:height="{height}dp"\n'
        f'    android:viewportWidth="{vb_w}"\n'
        f'    android:viewportHeight="{vb_h}">\n\n'
        f'{body}\n\n'
        f'</vector>\n'
    )
    stats = {
        "gradients": len(gradients),
        "masks": len(masks),
        "paths": len(out_paths),
    }
    return output, stats


def svg_to_vd(svg_text: str) -> str:
    """Convert an SVG document (as a string) to VectorDrawable XML (as a string).

    Raises xml.etree.ElementTree.ParseError if the SVG is not well-formed.
    """
    root = ET.fromstring(svg_text)
    output, _ = build_vector_xml(root)
    return output


def convert(svg_path: Path, xml_path: Path):
    try:
        tree = ET.parse(svg_path)
    except ET.ParseError as e:
        print(f"✗ {svg_path}: parse error — {e}", file=sys.stderr)
        return False
    root = tree.getroot()

    output, stats = build_vector_xml(root)

    xml_path.parent.mkdir(parents=True, exist_ok=True)
    xml_path.write_text(output, encoding="utf-8")
    print(
        f"✓ {svg_path.name} → {xml_path}  "
        f"(gradients: {stats['gradients']}, masks: {stats['masks']}, "
        f"paths: {stats['paths']})"
    )
    return True


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    ap.add_argument("inputs", nargs="+", help="One or more SVG files")
    ap.add_argument(
        "-o", "--out-dir",
        help="Output directory (default: same as input)",
    )
    args = ap.parse_args()

    failures = 0
    for inp in args.inputs:
        p = Path(inp)
        if not p.exists():
            print(f"✗ Not found: {p}", file=sys.stderr)
            failures += 1
            continue
        if args.out_dir:
            out = Path(args.out_dir) / (p.stem + ".xml")
        else:
            out = p.with_suffix(".xml")
        if not convert(p, out):
            failures += 1
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
