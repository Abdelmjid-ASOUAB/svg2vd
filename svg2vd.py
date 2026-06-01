#!/usr/bin/env python3
"""
svg2vd.py — Convert a Figma-exported SVG to an Android VectorDrawable XML,
preserving gradients (including mask-based fade effects) via aapt:attr.

Android Studio's built-in Vector Asset importer silently drops <mask> elements,
producing broken <group><clip-path> blocks with no gradient. This script reads
the SVG's <linearGradient> and <mask> definitions directly and emits the
correct <aapt:attr><gradient> blocks Android needs.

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
    """Return {mask_id: {gradient_id}} for masks whose content uses a gradient fill."""
    masks = {}
    for m in root.iter(f"{{{SVG_NS}}}mask"):
        mid = m.get("id")
        if not mid:
            continue
        for p in m.iter(f"{{{SVG_NS}}}path"):
            fill = get_attr_or_style(p, "fill")
            gid = url_id(fill)
            if gid and gid in gradients:
                masks[mid] = {"gradient_id": gid}
                break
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


def emit_path(elem, gradients, mask_ctx=None):
    """Convert a single SVG <path> to a VectorDrawable <path> string."""
    d = elem.get("d")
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

    if tag == "g":
        mid = url_id(elem.get("mask"))
        if mid and mid in masks:
            # Group is a mask renderer — emit each child path with the gradient baked in
            for child in elem:
                if child.tag.split("}")[-1] == "path":
                    s = emit_path(child, gradients, mask_ctx=masks[mid])
                    if s:
                        out_paths.append(s)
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


def convert(svg_path: Path, xml_path: Path):
    try:
        tree = ET.parse(svg_path)
    except ET.ParseError as e:
        print(f"✗ {svg_path}: parse error — {e}", file=sys.stderr)
        return False
    root = tree.getroot()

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

    xml_path.parent.mkdir(parents=True, exist_ok=True)
    xml_path.write_text(output, encoding="utf-8")
    print(
        f"✓ {svg_path.name} → {xml_path}  "
        f"(gradients: {len(gradients)}, masks: {len(masks)}, paths: {len(out_paths)})"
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
