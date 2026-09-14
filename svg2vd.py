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
import math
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

# SVG/CSS named colours. Without this table a fill like `white` fell through to
# the "unknown colour" branch and was emitted as black.
NAMED_COLORS = {
    "aliceblue": "F0F8FF", "antiquewhite": "FAEBD7", "aqua": "00FFFF",
    "aquamarine": "7FFFD4", "azure": "F0FFFF", "beige": "F5F5DC", "bisque": "FFE4C4",
    "black": "000000", "blanchedalmond": "FFEBCD", "blue": "0000FF",
    "blueviolet": "8A2BE2", "brown": "A52A2A", "burlywood": "DEB887",
    "cadetblue": "5F9EA0", "chartreuse": "7FFF00", "chocolate": "D2691E",
    "coral": "FF7F50", "cornflowerblue": "6495ED", "cornsilk": "FFF8DC",
    "crimson": "DC143C", "cyan": "00FFFF", "darkblue": "00008B", "darkcyan": "008B8B",
    "darkgoldenrod": "B8860B", "darkgray": "A9A9A9", "darkgreen": "006400",
    "darkgrey": "A9A9A9", "darkkhaki": "BDB76B", "darkmagenta": "8B008B",
    "darkolivegreen": "556B2F", "darkorange": "FF8C00", "darkorchid": "9932CC",
    "darkred": "8B0000", "darksalmon": "E9967A", "darkseagreen": "8FBC8F",
    "darkslateblue": "483D8B", "darkslategray": "2F4F4F", "darkslategrey": "2F4F4F",
    "darkturquoise": "00CED1", "darkviolet": "9400D3", "deeppink": "FF1493",
    "deepskyblue": "00BFFF", "dimgray": "696969", "dimgrey": "696969",
    "dodgerblue": "1E90FF", "firebrick": "B22222", "floralwhite": "FFFAF0",
    "forestgreen": "228B22", "fuchsia": "FF00FF", "gainsboro": "DCDCDC",
    "ghostwhite": "F8F8FF", "gold": "FFD700", "goldenrod": "DAA520", "gray": "808080",
    "green": "008000", "greenyellow": "ADFF2F", "grey": "808080", "honeydew": "F0FFF0",
    "hotpink": "FF69B4", "indianred": "CD5C5C", "indigo": "4B0082", "ivory": "FFFFF0",
    "khaki": "F0E68C", "lavender": "E6E6FA", "lavenderblush": "FFF0F5",
    "lawngreen": "7CFC00", "lemonchiffon": "FFFACD", "lightblue": "ADD8E6",
    "lightcoral": "F08080", "lightcyan": "E0FFFF", "lightgoldenrodyellow": "FAFAD2",
    "lightgray": "D3D3D3", "lightgreen": "90EE90", "lightgrey": "D3D3D3",
    "lightpink": "FFB6C1", "lightsalmon": "FFA07A", "lightseagreen": "20B2AA",
    "lightskyblue": "87CEFA", "lightslategray": "778899", "lightslategrey": "778899",
    "lightsteelblue": "B0C4DE", "lightyellow": "FFFFE0", "lime": "00FF00",
    "limegreen": "32CD32", "linen": "FAF0E6", "magenta": "FF00FF", "maroon": "800000",
    "mediumaquamarine": "66CDAA", "mediumblue": "0000CD", "mediumorchid": "BA55D3",
    "mediumpurple": "9370DB", "mediumseagreen": "3CB371", "mediumslateblue": "7B68EE",
    "mediumspringgreen": "00FA9A", "mediumturquoise": "48D1CC",
    "mediumvioletred": "C71585", "midnightblue": "191970", "mintcream": "F5FFFA",
    "mistyrose": "FFE4E1", "moccasin": "FFE4B5", "navajowhite": "FFDEAD", "navy": "000080",
    "oldlace": "FDF5E6", "olive": "808000", "olivedrab": "6B8E23", "orange": "FFA500",
    "orangered": "FF4500", "orchid": "DA70D6", "palegoldenrod": "EEE8AA",
    "palegreen": "98FB98", "paleturquoise": "AFEEEE", "palevioletred": "DB7093",
    "papayawhip": "FFEFD5", "peachpuff": "FFDAB9", "peru": "CD853F", "pink": "FFC0CB",
    "plum": "DDA0DD", "powderblue": "B0E0E6", "purple": "800080",
    "rebeccapurple": "663399", "red": "FF0000", "rosybrown": "BC8F8F",
    "royalblue": "4169E1", "saddlebrown": "8B4513", "salmon": "FA8072",
    "sandybrown": "F4A460", "seagreen": "2E8B57", "seashell": "FFF5EE", "sienna": "A0522D",
    "silver": "C0C0C0", "skyblue": "87CEEB", "slateblue": "6A5ACD", "slategray": "708090",
    "slategrey": "708090", "snow": "FFFAFA", "springgreen": "00FF7F",
    "steelblue": "4682B4", "tan": "D2B48C", "teal": "008080", "thistle": "D8BFD8",
    "tomato": "FF6347", "turquoise": "40E0D0", "violet": "EE82EE", "wheat": "F5DEB3",
    "white": "FFFFFF", "whitesmoke": "F5F5F5", "yellow": "FFFF00", "yellowgreen": "9ACD32",
}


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


def alpha_hex(opacity):
    """Clamp an opacity to a two-digit Android alpha byte."""
    try:
        a = int(round(float(opacity) * 255))
    except (TypeError, ValueError):
        a = 255
    return f"{max(0, min(255, a)):02X}"


def resolve_color(color_str):
    """Resolve a named colour or rgb()/rgba() function to ("RRGGBB", alpha).

    Returns None if the value is not one of those forms (hex is handled by the
    caller, which has its own legacy #AARRGGBB rule).
    """
    s = (color_str or "").strip()
    if not s:
        return None
    m = re.match(r"rgba?\(([^)]*)\)\s*$", s, re.IGNORECASE)
    if m:
        parts = [p for p in re.split(r"[,\s/]+", m.group(1).strip()) if p]
        if len(parts) < 3:
            return None

        def channel(v):
            if v.endswith("%"):
                return int(round(float(v[:-1]) * 255 / 100))
            return int(round(float(v)))

        try:
            r, g, b = (max(0, min(255, channel(p))) for p in parts[:3])
            alpha = 1.0
            if len(parts) >= 4:
                a_raw = parts[3]
                alpha = (float(a_raw[:-1]) / 100) if a_raw.endswith("%") else float(a_raw)
        except ValueError:
            return None
        return f"{r:02X}{g:02X}{b:02X}", max(0.0, min(1.0, alpha))
    hex6 = NAMED_COLORS.get(s.lower())
    return (hex6, 1.0) if hex6 else None


def to_android_color(color_str, opacity=1.0):
    """Convert an SVG color + opacity to Android #AARRGGBB.
    Returns None for 'none' or missing color."""
    if not color_str or color_str.strip().lower() in ("none", "transparent"):
        return None
    s = color_str.strip()
    if s.startswith("#"):
        hex_part = s[1:]
        if len(hex_part) == 3:
            hex_part = "".join(c * 2 for c in hex_part)
        if len(hex_part) == 6:
            return f"#{alpha_hex(opacity)}{hex_part.upper()}"
        if len(hex_part) == 8:
            return f"#{hex_part.upper()}"
    resolved = resolve_color(s)
    if resolved is None:
        # Still unknown (currentColor, a typo, …) — black, as before.
        return f"#{alpha_hex(opacity)}000000"
    hex6, own_alpha = resolved
    return f"#{alpha_hex(own_alpha * float(opacity))}{hex6}"


def bake_color(base_hex, opacity):
    """Combine an RGB base color with an alpha from opacity → #AARRGGBB.

    The base may be a hex string or a named/rgb() colour; its own alpha is
    ignored, since the alpha here comes from the gradient stop.
    """
    s = (base_hex or "#000000").strip()
    if not s.startswith("#"):
        resolved = resolve_color(s)
        s = "#" + (resolved[0] if resolved else "000000")
    s = s.lstrip("#")
    if len(s) == 3:
        s = "".join(c * 2 for c in s)
    if len(s) == 8:
        s = s[2:]
    if len(s) != 6:
        s = "000000"
    return f"#{alpha_hex(opacity)}{s.upper()}"


# ──────────────────── path geometry ────────────────────

PATH_CMD_RE = re.compile(r"([MmLlHhVvCcSsQqTtAaZz])([^MmLlHhVvCcSsQqTtAaZz]*)")

# Parameters consumed per path command.
_CMD_ARITY = {"m": 2, "l": 2, "h": 1, "v": 1, "c": 6,
              "s": 4, "q": 4, "t": 2, "a": 7, "z": 0}


# Points sampled along each elliptical arc. An arc's endpoints alone say nothing
# about how far it bulges — the two half-arcs of a circle share one y — so the
# curve has to be walked to get a usable bounding box.
ARC_SAMPLES = 16


def arc_points(x0, y0, rx, ry, phi_deg, large_arc, sweep, x1, y1):
    """Sample an SVG elliptical arc, endpoint parameterisation (F.6.1)."""
    rx, ry = abs(rx), abs(ry)
    if rx == 0 or ry == 0 or (x0 == x1 and y0 == y1):
        return [(x1, y1)]
    phi = math.radians(phi_deg)
    cos_p, sin_p = math.cos(phi), math.sin(phi)

    dx2, dy2 = (x0 - x1) / 2.0, (y0 - y1) / 2.0
    x1p = cos_p * dx2 + sin_p * dy2
    y1p = -sin_p * dx2 + cos_p * dy2

    # Scale up radii that are too small to span the endpoints (F.6.6).
    lam = (x1p * x1p) / (rx * rx) + (y1p * y1p) / (ry * ry)
    if lam > 1:
        scale = math.sqrt(lam)
        rx, ry = rx * scale, ry * scale

    den = rx * rx * y1p * y1p + ry * ry * x1p * x1p
    num = rx * rx * ry * ry - den
    coef = math.sqrt(max(0.0, num / den)) if den else 0.0
    if bool(large_arc) == bool(sweep):
        coef = -coef
    cxp = coef * rx * y1p / ry
    cyp = -coef * ry * x1p / rx
    cx = cos_p * cxp - sin_p * cyp + (x0 + x1) / 2.0
    cy = sin_p * cxp + cos_p * cyp + (y0 + y1) / 2.0

    theta0 = math.atan2((y1p - cyp) / ry, (x1p - cxp) / rx)
    theta1 = math.atan2((-y1p - cyp) / ry, (-x1p - cxp) / rx)
    sweep_angle = theta1 - theta0
    if sweep and sweep_angle < 0:
        sweep_angle += 2 * math.pi
    elif not sweep and sweep_angle > 0:
        sweep_angle -= 2 * math.pi

    pts = []
    for i in range(1, ARC_SAMPLES + 1):
        t = theta0 + sweep_angle * i / ARC_SAMPLES
        ct, st = math.cos(t), math.sin(t)
        pts.append((cx + rx * ct * cos_p - ry * st * sin_p,
                    cy + rx * ct * sin_p + ry * st * cos_p))
    return pts


def path_points(d):
    """On-path coordinates of a path, in user units.

    Bézier control points are ignored — for the rounded rectangles and circles
    Figma emits, the endpoints already give the true bounding box — but arcs are
    sampled, since their endpoints do not bound them.
    """
    pts = []
    cx = cy = sx = sy = 0.0
    for m in PATH_CMD_RE.finditer(d or ""):
        cmd = m.group(1)
        low, rel = cmd.lower(), cmd.islower()
        if low == "z":
            cx, cy = sx, sy
            continue
        arity = _CMD_ARITY[low]
        nums = [float(n) for n in NUM_RE.findall(m.group(2))]
        i, first = 0, True
        while i + arity <= len(nums):
            seg = nums[i:i + arity]
            i += arity
            if low == "h":
                cx = cx + seg[0] if rel else seg[0]
            elif low == "v":
                cy = cy + seg[0] if rel else seg[0]
            elif low == "a":
                px, py = cx, cy
                nx, ny = seg[5], seg[6]
                cx, cy = (cx + nx, cy + ny) if rel else (nx, ny)
                pts.extend(arc_points(px, py, seg[0], seg[1], seg[2],
                                      seg[3], seg[4], cx, cy))
                first = False
                continue
            else:
                # The endpoint is always the last coordinate pair.
                nx, ny = seg[-2], seg[-1]
                cx, cy = (cx + nx, cy + ny) if rel else (nx, ny)
            if low == "m" and first:
                sx, sy = cx, cy
            pts.append((cx, cy))
            first = False
    return pts


def path_bbox(d):
    """(min_x, min_y, max_x, max_y) of a path, or None if it has no points."""
    pts = path_points(d)
    if not pts:
        return None
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return min(xs), min(ys), max(xs), max(ys)


def blend_hex(base_hex6, over_hex6, alpha):
    """Composite over_hex6 onto base_hex6 at `alpha` → "RRGGBB"."""
    out = []
    for i in (0, 2, 4):
        b = int(base_hex6[i:i + 2], 16)
        o = int(over_hex6[i:i + 2], 16)
        out.append(max(0, min(255, int(round(o * alpha + b * (1 - alpha))))))
    return "%02X%02X%02X" % tuple(out)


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


def parse_filters(root):
    """Return {filter_id: {dx, dy, std, color, alpha}} for inner-shadow filters.

    Figma writes an inner shadow as feOffset + feGaussianBlur + an arithmetic
    feComposite (k2=-1, k3=1) that subtracts the offset copy from the shape,
    coloured by a trailing feColorMatrix. Filters we do not recognise are left
    out, and the shape keeps its flat fill.
    """
    filters = {}
    for f in root.iter(f"{{{SVG_NS}}}filter"):
        fid = f.get("id")
        if not fid:
            continue
        dx = dy = std = 0.0
        color, alpha, is_inner = None, 1.0, False
        for child in f:
            ctag = child.tag.split("}")[-1]
            if ctag == "feOffset":
                dx = _num(child, "dx")
                dy = _num(child, "dy")
            elif ctag == "feGaussianBlur":
                raw = (child.get("stdDeviation") or "0").split()
                try:
                    std = float(raw[0])
                except (ValueError, IndexError):
                    std = 0.0
            elif ctag == "feComposite":
                try:
                    is_inner = is_inner or (
                        child.get("operator") == "arithmetic"
                        and float(child.get("k2", "0")) == -1
                        and float(child.get("k3", "0")) == 1
                    )
                except ValueError:
                    pass
            elif ctag == "feColorMatrix":
                # The first matrix just isolates SourceAlpha; the later one
                # carries the shadow colour in its constant column.
                if child.get("in") == "SourceAlpha":
                    continue
                vals = [float(v) for v in NUM_RE.findall(child.get("values", ""))]
                if len(vals) >= 20:
                    color = "%02X%02X%02X" % tuple(
                        max(0, min(255, int(round(vals[i] * 255)))) for i in (4, 9, 14)
                    )
                    alpha = max(0.0, min(1.0, vals[18]))
        if is_inner and color and std > 0:
            filters[fid] = {"dx": dx, "dy": dy, "std": std,
                            "color": color, "alpha": alpha}
    return filters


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


# Directions sampled around the outline. Eight is the sweet spot: it tracks the
# real shadow to ~6% while keeping neighbouring pixels within ~2 colour levels of
# each other, which is what the true filter itself does.
INNER_SHADOW_DIRECTIONS = 8

# Below this the layer is invisible and only costs XML.
MIN_SHADOW_STRENGTH = 0.02


def _smoothstep(x):
    x = max(0.0, min(1.0, x))
    return x * x * (3 - 2 * x)


def emit_inner_shadow(d, base_color, filt, indent="  "):
    """Approximate a Figma inner shadow as overlapping gradient layers.

    VectorDrawable has no filters, and the two obvious stand-ins both fail: one
    linear gradient can only darken one side of the shape, and stroked bands
    hugging the outline step visibly between bands.

    So the rim is decomposed by direction instead. For each of a few directions
    around the circle we emit one copy of the shape filled with a linear
    gradient that runs from transparent, `reach` inside, to the shadow colour at
    the outline's far extreme in that direction. Each layer is a smooth gradient,
    and together they cover every edge, corner and diagonal.

    How dark each direction goes follows the filter itself: an edge is shadowed
    in proportion to how far the offset copy of the shape has slid off it, which
    the blur then softens — hence smoothstep over ±2σ of that exposure.

    Returns None when the shape is too small to carry the effect.
    """
    pts = path_points(d)
    if not pts:
        return None
    xs = [q[0] for q in pts]
    ys = [q[1] for q in pts]
    if min(max(xs) - min(xs), max(ys) - min(ys)) <= 0:
        return None

    dx, dy, sigma = filt["dx"], filt["dy"], filt["std"]
    rgb = filt["color"]

    layers = [
        f'{indent}<path',
        f'{indent}    android:pathData="{d}"',
        f'{indent}    android:fillColor="{base_color}"/>',
    ]

    n = INNER_SHADOW_DIRECTIONS
    for k in range(n):
        theta = 2 * math.pi * k / n
        nx, ny = math.cos(theta), math.sin(theta)
        # How far the offset copy has slid off this edge: positive exposes it to
        # the shadow, negative tucks it under the copy.
        exposure = -(dx * nx + dy * ny)
        strength = filt["alpha"] * _smoothstep(0.5 + exposure / (4 * sigma)) if sigma else 0.0
        if strength < MIN_SHADOW_STRENGTH:
            continue
        projections = [x * nx + y * ny for x, y in pts]
        p_far, p_near = max(projections), min(projections)
        reach = min(max(0.0, exposure) + 2 * sigma, p_far - p_near)
        if reach <= 0:
            continue
        start = p_far - reach
        layers.extend([
            f'{indent}<path',
            f'{indent}    android:pathData="{d}">',
            f'{indent}  <aapt:attr name="android:fillColor">',
            f'{indent}    <gradient',
            f'{indent}        android:startX="{round_num(start * nx)}"',
            f'{indent}        android:startY="{round_num(start * ny)}"',
            f'{indent}        android:endX="{round_num(p_far * nx)}"',
            f'{indent}        android:endY="{round_num(p_far * ny)}"',
            f'{indent}        android:type="linear">',
            # The transparent stop keeps the shadow's own RGB, or the ramp would
            # interpolate through black on its way to clear.
            f'{indent}      <item android:offset="0" android:color="#00{rgb}"/>',
            f'{indent}      <item android:offset="1" android:color="#{alpha_hex(strength)}{rgb}"/>',
            f'{indent}    </gradient>',
            f'{indent}  </aapt:attr>',
            f'{indent}</path>',
        ])
    return "\n".join(layers)


def emit_path(elem, gradients, mask_ctx=None, d_override=None, filter_ctx=None):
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
        base = fill if fill and fill.strip().lower() != "none" else "#000000"
        block = emit_gradient_block(grad, base_color_hex=base)
        return f'  <path\n      android:pathData="{d}">\n{block}\n  </path>'

    # Case B: direct gradient fill
    gid = url_id(fill)
    if gid and gid in gradients:
        grad = gradients[gid]
        block = emit_gradient_block(grad, base_color_hex=None)
        return f'  <path\n      android:pathData="{d}">\n{block}\n  </path>'

    # Case C: solid fill inside a <g filter="..."> that is an inner shadow —
    # approximate the shadow instead of dropping it.
    if filter_ctx is not None and fill and fill.strip().lower() != "none":
        base_color = to_android_color(fill, fill_opacity)
        if base_color:
            block = emit_inner_shadow(d, base_color, filter_ctx)
            if block:
                return block

    # Case D: plain fill / stroke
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

def walk(elem, gradients, masks, filters, out_paths, filter_ctx=None):
    tag = elem.tag.split("}")[-1] if "}" in elem.tag else elem.tag

    if tag in ("mask", "defs", "clipPath", "linearGradient", "radialGradient",
               "stop", "filter", "title", "desc", "metadata"):
        return

    # An inner-shadow filter on the element itself applies to it and its subtree.
    own_filter = filters.get(url_id(elem.get("filter")) or "")
    if own_filter:
        filter_ctx = own_filter

    if tag == "path":
        s = emit_path(elem, gradients, filter_ctx=filter_ctx)
        if s:
            out_paths.append(s)
        return

    if tag in SHAPE_TAGS:
        pd = shape_to_path_data(elem, tag)
        if pd:
            s = emit_path(elem, gradients, d_override=pd, filter_ctx=filter_ctx)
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
                    walk(child, gradients, masks, filters, inner, filter_ctx)
                if inner:
                    out_paths.append(emit_clip_group(mctx["clip"], inner))
            return
        for child in elem:
            walk(child, gradients, masks, filters, out_paths, filter_ctx)
        return

    # svg root or other container — recurse
    for child in elem:
        walk(child, gradients, masks, filters, out_paths, filter_ctx)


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
    tag = root.tag.split("}")[-1] if "}" in root.tag else root.tag
    if tag != "svg":
        raise ValueError(
            f"root element is <{tag}>, not <svg> — this file is not an SVG"
        )

    gradients = parse_gradients(root)
    masks = parse_masks(root, gradients)
    filters = parse_filters(root)
    width, height, vb_w, vb_h = get_dimensions(root)

    out_paths = []
    walk(root, gradients, masks, filters, out_paths)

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
        "shadows": len(filters),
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

    try:
        output, stats = build_vector_xml(root)
    except ValueError as e:
        print(f"✗ {svg_path}: {e}", file=sys.stderr)
        return False

    xml_path.parent.mkdir(parents=True, exist_ok=True)
    xml_path.write_text(output, encoding="utf-8")
    print(
        f"✓ {svg_path.name} → {xml_path}  "
        f"(gradients: {stats['gradients']}, masks: {stats['masks']}, "
        f"shadows: {stats['shadows']}, paths: {stats['paths']})"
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

    inputs = list(args.inputs)
    out_file = None
    if (len(inputs) == 2 and not args.out_dir
            and inputs[0].lower().endswith(".svg")
            and inputs[1].lower().endswith(".xml")):
        inputs, out_file = [inputs[0]], Path(inputs[1])

    failures = 0
    for inp in inputs:
        p = Path(inp)
        if not p.exists():
            print(f"✗ Not found: {p}", file=sys.stderr)
            failures += 1
            continue
        if out_file is not None:
            out = out_file
        elif args.out_dir:
            out = Path(args.out_dir) / (p.stem + ".xml")
        else:
            out = p.with_suffix(".xml")
        if not convert(p, out):
            failures += 1
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
