/*
 * svg2vd.js — Browser port of svg2vd.py.
 *
 * Converts an SVG document (string) to Android VectorDrawable XML (string),
 * preserving gradients (including mask-based fade effects via aapt:attr) and
 * converting basic shapes (circle/ellipse/rect/line/polygon/polyline) to paths.
 *
 * This is a faithful, byte-for-byte port of the Python engine in svg2vd.py —
 * the Python CLI stays the reference oracle, and this file is tested to produce
 * identical output on the sample SVGs.
 *
 * Exposes `svgToVd(svgText) -> string`. Works in the browser (uses the global
 * DOMParser) and is require()-able in Node for testing.
 */
(function (root) {
  "use strict";

  var SVG_NS = "http://www.w3.org/2000/svg";

  // -?\d*\.?\d+(?:[eE][+-]?\d+)?   (mirror of NUM_RE in svg2vd.py)
  var NUM_RE_G = /-?\d*\.?\d+(?:[eE][+-]?\d+)?/g;
  var NUM_RE = /-?\d*\.?\d+(?:[eE][+-]?\d+)?/;

  var SHAPE_TAGS = ["circle", "ellipse", "rect", "line", "polygon", "polyline"];

  // SVG/CSS named colours. Without this table a fill like `white` fell through
  // to the "unknown colour" branch and was emitted as black.
  var NAMED_COLORS = {
    aliceblue: "F0F8FF", antiquewhite: "FAEBD7", aqua: "00FFFF", aquamarine: "7FFFD4",
    azure: "F0FFFF", beige: "F5F5DC", bisque: "FFE4C4", black: "000000",
    blanchedalmond: "FFEBCD", blue: "0000FF", blueviolet: "8A2BE2", brown: "A52A2A",
    burlywood: "DEB887", cadetblue: "5F9EA0", chartreuse: "7FFF00", chocolate: "D2691E",
    coral: "FF7F50", cornflowerblue: "6495ED", cornsilk: "FFF8DC", crimson: "DC143C",
    cyan: "00FFFF", darkblue: "00008B", darkcyan: "008B8B", darkgoldenrod: "B8860B",
    darkgray: "A9A9A9", darkgreen: "006400", darkgrey: "A9A9A9", darkkhaki: "BDB76B",
    darkmagenta: "8B008B", darkolivegreen: "556B2F", darkorange: "FF8C00",
    darkorchid: "9932CC", darkred: "8B0000", darksalmon: "E9967A", darkseagreen: "8FBC8F",
    darkslateblue: "483D8B", darkslategray: "2F4F4F", darkslategrey: "2F4F4F",
    darkturquoise: "00CED1", darkviolet: "9400D3", deeppink: "FF1493",
    deepskyblue: "00BFFF", dimgray: "696969", dimgrey: "696969", dodgerblue: "1E90FF",
    firebrick: "B22222", floralwhite: "FFFAF0", forestgreen: "228B22", fuchsia: "FF00FF",
    gainsboro: "DCDCDC", ghostwhite: "F8F8FF", gold: "FFD700", goldenrod: "DAA520",
    gray: "808080", green: "008000", greenyellow: "ADFF2F", grey: "808080",
    honeydew: "F0FFF0", hotpink: "FF69B4", indianred: "CD5C5C", indigo: "4B0082",
    ivory: "FFFFF0", khaki: "F0E68C", lavender: "E6E6FA", lavenderblush: "FFF0F5",
    lawngreen: "7CFC00", lemonchiffon: "FFFACD", lightblue: "ADD8E6", lightcoral: "F08080",
    lightcyan: "E0FFFF", lightgoldenrodyellow: "FAFAD2", lightgray: "D3D3D3",
    lightgreen: "90EE90", lightgrey: "D3D3D3", lightpink: "FFB6C1", lightsalmon: "FFA07A",
    lightseagreen: "20B2AA", lightskyblue: "87CEFA", lightslategray: "778899",
    lightslategrey: "778899", lightsteelblue: "B0C4DE", lightyellow: "FFFFE0",
    lime: "00FF00", limegreen: "32CD32", linen: "FAF0E6", magenta: "FF00FF",
    maroon: "800000", mediumaquamarine: "66CDAA", mediumblue: "0000CD",
    mediumorchid: "BA55D3", mediumpurple: "9370DB", mediumseagreen: "3CB371",
    mediumslateblue: "7B68EE", mediumspringgreen: "00FA9A", mediumturquoise: "48D1CC",
    mediumvioletred: "C71585", midnightblue: "191970", mintcream: "F5FFFA",
    mistyrose: "FFE4E1", moccasin: "FFE4B5", navajowhite: "FFDEAD", navy: "000080",
    oldlace: "FDF5E6", olive: "808000", olivedrab: "6B8E23", orange: "FFA500",
    orangered: "FF4500", orchid: "DA70D6", palegoldenrod: "EEE8AA", palegreen: "98FB98",
    paleturquoise: "AFEEEE", palevioletred: "DB7093", papayawhip: "FFEFD5",
    peachpuff: "FFDAB9", peru: "CD853F", pink: "FFC0CB", plum: "DDA0DD",
    powderblue: "B0E0E6", purple: "800080", rebeccapurple: "663399", red: "FF0000",
    rosybrown: "BC8F8F", royalblue: "4169E1", saddlebrown: "8B4513", salmon: "FA8072",
    sandybrown: "F4A460", seagreen: "2E8B57", seashell: "FFF5EE", sienna: "A0522D",
    silver: "C0C0C0", skyblue: "87CEEB", slateblue: "6A5ACD", slategray: "708090",
    slategrey: "708090", snow: "FFFAFA", springgreen: "00FF7F", steelblue: "4682B4",
    tan: "D2B48C", teal: "008080", thistle: "D8BFD8", tomato: "FF6347",
    turquoise: "40E0D0", violet: "EE82EE", wheat: "F5DEB3", white: "FFFFFF",
    whitesmoke: "F5F5F5", yellow: "FFFF00", yellowgreen: "9ACD32",
  };
  var SKIP_TAGS = ["mask", "defs", "clipPath", "linearGradient", "radialGradient",
                   "stop", "filter", "title", "desc", "metadata"];

  // ───────────────────────── rounding (Python parity) ─────────────────────────

  // Python's round() and "%.Nf" formatting use round-half-to-EVEN. JS Math.round
  // and toFixed round half away/up, which diverges on exact ties. These helpers
  // reproduce the Python behaviour so colour alpha and coordinates match exactly.

  function roundHalfEvenInt(x) {
    var f = Math.floor(x);
    var diff = x - f;
    if (diff < 0.5) return f;
    if (diff > 0.5) return f + 1;
    // exact .5 → round to even
    return (f % 2 === 0) ? f : f + 1;
  }

  // Format a number to `decimals` places with half-even rounding, matching
  // Python's f"{f:.{decimals}f}". Works on the decimal expansion to avoid the
  // float-scaling error that a naive x*10^d would introduce.
  function toFixedHalfEven(value, decimals) {
    if (!isFinite(value)) return String(value);
    var neg = value < 0;
    var abs = Math.abs(value);
    // Full exact decimal expansion of the double, then round the digit string
    // half-even. Using the maximum precision (100 places) avoids pre-rounding the
    // value at a guard position, which would manufacture false ties and diverge
    // from Python's round-half-even on the true double.
    var s = abs.toFixed(100);
    var dot = s.indexOf(".");
    var intPart = s.slice(0, dot);
    var fracPart = s.slice(dot + 1);
    if (fracPart.length <= decimals) {
      // pad (shouldn't happen given +6 guard digits)
      while (fracPart.length < decimals) fracPart += "0";
      return (neg ? "-" : "") + intPart + (decimals ? "." + fracPart : "");
    }
    var keep = fracPart.slice(0, decimals);
    var rest = fracPart.slice(decimals);
    var digits = (intPart + keep).split("");
    var roundUp = false;
    var firstRest = rest.charCodeAt(0) - 48;
    if (firstRest > 5) {
      roundUp = true;
    } else if (firstRest < 5) {
      roundUp = false;
    } else {
      // first dropped digit is 5 — tie only if nothing nonzero follows
      var hasMore = /[1-9]/.test(rest.slice(1));
      if (hasMore) {
        roundUp = true;
      } else {
        var lastKept = digits[digits.length - 1].charCodeAt(0) - 48;
        roundUp = (lastKept % 2 === 1); // round to even
      }
    }
    if (roundUp) {
      var i = digits.length - 1;
      while (i >= 0) {
        if (digits[i] === "9") { digits[i] = "0"; i--; }
        else { digits[i] = String.fromCharCode(digits[i].charCodeAt(0) + 1); break; }
      }
      if (i < 0) digits.unshift("1");
    }
    var joined = digits.join("");
    var newFrac = decimals ? joined.slice(joined.length - decimals) : "";
    var newInt = decimals ? joined.slice(0, joined.length - decimals) : joined;
    if (newInt === "") newInt = "0";
    var out = newInt + (decimals ? "." + newFrac : "");
    return (neg ? "-" : "") + out;
  }

  function roundNum(value, decimals) {
    if (decimals === undefined) decimals = 3;
    var f = Number(value);
    if (typeof value === "string" && value.trim() === "") return String(value);
    if (Number.isNaN(f)) return String(value);            // float() would raise
    if (f === Math.trunc(f) && isFinite(f)) {
      var i = Math.trunc(f);
      if (Object.is(i, -0)) i = 0;
      return String(i);
    }
    var s = toFixedHalfEven(f, decimals);
    // .rstrip("0").rstrip(".")
    if (s.indexOf(".") !== -1) {
      s = s.replace(/0+$/, "").replace(/\.$/, "");
    }
    return s;
  }

  function roundPathData(d, decimals) {
    if (!d) return "";
    return d.replace(NUM_RE_G, function (m) { return roundNum(m, decimals); }).trim();
  }

  // ───────────────────────── helpers ─────────────────────────

  function parseStyle(styleStr) {
    var out = {};
    if (!styleStr) return out;
    styleStr.split(";").forEach(function (part) {
      var idx = part.indexOf(":");
      if (idx !== -1) {
        out[part.slice(0, idx).trim()] = part.slice(idx + 1).trim();
      }
    });
    return out;
  }

  function getAttrOrStyle(el, name) {
    var v = el.getAttribute(name);
    if (v !== null) return v;
    var sv = parseStyle(el.getAttribute("style") || "")[name];
    return sv === undefined ? null : sv;
  }

  function urlId(value) {
    if (!value) return null;
    var m = String(value).trim().match(/^url\(#([^)]+)\)/);
    return m ? m[1] : null;
  }

  function pad2Hex(n) {
    var h = n.toString(16).toUpperCase();
    return h.length < 2 ? "0" + h : h;
  }

  function clampAlpha(opacity) {
    var a = roundHalfEvenInt(Number(opacity) * 255);
    return Math.max(0, Math.min(255, a));
  }

  // Resolve a named colour or rgb()/rgba() function to ["RRGGBB", alpha].
  // Returns null if the value is not one of those forms (hex is handled by the
  // caller, which has its own legacy #AARRGGBB rule).
  function resolveColor(colorStr) {
    var s = String(colorStr === null || colorStr === undefined ? "" : colorStr).trim();
    if (!s) return null;
    var m = s.match(/^rgba?\(([^)]*)\)\s*$/i);
    if (m) {
      var parts = m[1].trim().split(/[,\s/]+/).filter(function (x) { return x !== ""; });
      if (parts.length < 3) return null;
      var rgb = [];
      for (var i = 0; i < 3; i++) {
        var v = parts[i];
        var n = v.slice(-1) === "%"
          ? roundHalfEvenInt(parseFloat(v.slice(0, -1)) * 255 / 100)
          : roundHalfEvenInt(parseFloat(v));
        if (Number.isNaN(n)) return null;
        rgb.push(Math.max(0, Math.min(255, n)));
      }
      var alpha = 1.0;
      if (parts.length >= 4) {
        var a = parts[3];
        alpha = a.slice(-1) === "%" ? parseFloat(a.slice(0, -1)) / 100 : parseFloat(a);
        if (Number.isNaN(alpha)) return null;
        alpha = Math.max(0, Math.min(1, alpha));
      }
      return [rgb.map(pad2Hex).join(""), alpha];
    }
    var hex6 = Object.prototype.hasOwnProperty.call(NAMED_COLORS, s.toLowerCase())
      ? NAMED_COLORS[s.toLowerCase()]
      : null;
    return hex6 ? [hex6, 1.0] : null;
  }

  function toAndroidColor(colorStr, opacity) {
    if (opacity === undefined) opacity = 1.0;
    if (colorStr === null || colorStr === undefined) return null;
    var s = String(colorStr).trim();
    if (s === "" || s.toLowerCase() === "none" || s.toLowerCase() === "transparent") {
      return null;
    }
    if (s.charAt(0) === "#") {
      var hex = s.slice(1);
      if (hex.length === 3) {
        hex = hex.split("").map(function (c) { return c + c; }).join("");
      }
      if (hex.length === 6) {
        return "#" + pad2Hex(clampAlpha(opacity)) + hex.toUpperCase();
      }
      if (hex.length === 8) {
        return "#" + hex.toUpperCase();
      }
    }
    var resolved = resolveColor(s);
    if (resolved === null) {
      // Still unknown (currentColor, a typo, …) — black, as before.
      return "#" + pad2Hex(clampAlpha(opacity)) + "000000";
    }
    return "#" + pad2Hex(clampAlpha(resolved[1] * Number(opacity))) + resolved[0];
  }

  // The base may be a hex string or a named/rgb() colour; its own alpha is
  // ignored, since the alpha here comes from the gradient stop.
  function bakeColor(baseHex, opacity) {
    var s = String(baseHex === null || baseHex === undefined ? "#000000" : baseHex).trim();
    if (!s) s = "#000000";
    if (s.charAt(0) !== "#") {
      var named = resolveColor(s);
      s = "#" + (named ? named[0] : "000000");
    }
    s = s.replace(/^#/, "");
    if (s.length === 3) {
      s = s.split("").map(function (c) { return c + c; }).join("");
    }
    if (s.length === 8) s = s.slice(2);
    if (s.length !== 6) s = "000000";
    return "#" + pad2Hex(clampAlpha(opacity)) + s.toUpperCase();
  }

  // ──────────────────── path geometry ────────────────────

  var PATH_CMD_RE = /([MmLlHhVvCcSsQqTtAaZz])([^MmLlHhVvCcSsQqTtAaZz]*)/g;

  // Parameters consumed per path command.
  var CMD_ARITY = { m: 2, l: 2, h: 1, v: 1, c: 6, s: 4, q: 4, t: 2, a: 7, z: 0 };

  // Points sampled along each elliptical arc. An arc's endpoints alone say
  // nothing about how far it bulges — the two half-arcs of a circle share one y
  // — so the curve has to be walked to get a usable bounding box.
  var ARC_SAMPLES = 16;

  // Sample an SVG elliptical arc, endpoint parameterisation (F.6.1).
  function arcPoints(x0, y0, rx, ry, phiDeg, largeArc, sweep, x1, y1) {
    rx = Math.abs(rx);
    ry = Math.abs(ry);
    if (rx === 0 || ry === 0 || (x0 === x1 && y0 === y1)) return [[x1, y1]];
    var phi = phiDeg * Math.PI / 180;
    var cosP = Math.cos(phi), sinP = Math.sin(phi);

    var dx2 = (x0 - x1) / 2, dy2 = (y0 - y1) / 2;
    var x1p = cosP * dx2 + sinP * dy2;
    var y1p = -sinP * dx2 + cosP * dy2;

    // Scale up radii that are too small to span the endpoints (F.6.6).
    var lam = (x1p * x1p) / (rx * rx) + (y1p * y1p) / (ry * ry);
    if (lam > 1) {
      var scale = Math.sqrt(lam);
      rx *= scale;
      ry *= scale;
    }

    var den = rx * rx * y1p * y1p + ry * ry * x1p * x1p;
    var num = rx * rx * ry * ry - den;
    var coef = den ? Math.sqrt(Math.max(0, num / den)) : 0;
    if (!!largeArc === !!sweep) coef = -coef;
    var cxp = coef * rx * y1p / ry;
    var cyp = -coef * ry * x1p / rx;
    var cx = cosP * cxp - sinP * cyp + (x0 + x1) / 2;
    var cy = sinP * cxp + cosP * cyp + (y0 + y1) / 2;

    var theta0 = Math.atan2((y1p - cyp) / ry, (x1p - cxp) / rx);
    var theta1 = Math.atan2((-y1p - cyp) / ry, (-x1p - cxp) / rx);
    var sweepAngle = theta1 - theta0;
    if (sweep && sweepAngle < 0) sweepAngle += 2 * Math.PI;
    else if (!sweep && sweepAngle > 0) sweepAngle -= 2 * Math.PI;

    var pts = [];
    for (var i = 1; i <= ARC_SAMPLES; i++) {
      var t = theta0 + sweepAngle * i / ARC_SAMPLES;
      var ct = Math.cos(t), st = Math.sin(t);
      pts.push([cx + rx * ct * cosP - ry * st * sinP,
                cy + rx * ct * sinP + ry * st * cosP]);
    }
    return pts;
  }

  // On-path coordinates of a path, in user units. Bézier control points are
  // ignored — for the rounded rectangles and circles Figma emits, the endpoints
  // already give the true bounding box — but arcs are sampled, since their
  // endpoints do not bound them.
  function pathPoints(d) {
    var pts = [];
    var cx = 0, cy = 0, sx = 0, sy = 0;
    var m;
    PATH_CMD_RE.lastIndex = 0;
    while ((m = PATH_CMD_RE.exec(d || "")) !== null) {
      var cmd = m[1];
      var low = cmd.toLowerCase();
      var rel = cmd !== cmd.toUpperCase();
      if (low === "z") { cx = sx; cy = sy; continue; }
      var arity = CMD_ARITY[low];
      var nums = (m[2].match(NUM_RE_G) || []).map(Number);
      var i = 0, first = true;
      while (i + arity <= nums.length) {
        var seg = nums.slice(i, i + arity);
        i += arity;
        if (low === "h") {
          cx = rel ? cx + seg[0] : seg[0];
        } else if (low === "v") {
          cy = rel ? cy + seg[0] : seg[0];
        } else if (low === "a") {
          var px = cx, py = cy;
          cx = rel ? cx + seg[5] : seg[5];
          cy = rel ? cy + seg[6] : seg[6];
          arcPoints(px, py, seg[0], seg[1], seg[2], seg[3], seg[4], cx, cy)
            .forEach(function (pt) { pts.push(pt); });
          first = false;
          continue;
        } else {
          // The endpoint is always the last coordinate pair.
          var nx = seg[seg.length - 2], ny = seg[seg.length - 1];
          cx = rel ? cx + nx : nx;
          cy = rel ? cy + ny : ny;
        }
        if (low === "m" && first) { sx = cx; sy = cy; }
        pts.push([cx, cy]);
        first = false;
      }
    }
    return pts;
  }

  // [minX, minY, maxX, maxY] of a path, or null if it has no points.
  function pathBbox(d) {
    var pts = pathPoints(d);
    if (!pts.length) return null;
    var xs = pts.map(function (p) { return p[0]; });
    var ys = pts.map(function (p) { return p[1]; });
    return [Math.min.apply(null, xs), Math.min.apply(null, ys),
            Math.max.apply(null, xs), Math.max.apply(null, ys)];
  }

  // Composite overHex6 onto baseHex6 at `alpha` → "RRGGBB".
  function blendHex(baseHex6, overHex6, alpha) {
    var out = "";
    [0, 2, 4].forEach(function (i) {
      var b = parseInt(baseHex6.substr(i, 2), 16);
      var o = parseInt(overHex6.substr(i, 2), 16);
      var v = roundHalfEvenInt(o * alpha + b * (1 - alpha));
      out += pad2Hex(Math.max(0, Math.min(255, v)));
    });
    return out;
  }

  // ──────────────────── shape → path conversion ────────────────────

  function _num(el, name, dflt) {
    if (dflt === undefined) dflt = 0.0;
    var raw = el.getAttribute(name);
    if (raw === null) return dflt === null ? null : Number(dflt);
    var n = raw.trim() === "" ? NaN : Number(raw);
    if (!Number.isNaN(n)) return n;
    var m = String(raw).match(NUM_RE);
    return m ? Number(m[0]) : (dflt === null ? null : Number(dflt));
  }

  // Format a JS number the way a Python f-string would (e.g. 5 → "5", 5.5 → "5.5").
  // round_path_data normalises these afterward, so only the digits matter.
  function numStr(n) {
    return String(n);
  }

  function _ellipsePath(cx, cy, rx, ry) {
    return "M" + numStr(cx - rx) + " " + numStr(cy) +
           "a" + numStr(rx) + " " + numStr(ry) + " 0 1 0 " + numStr(2 * rx) + " 0" +
           "a" + numStr(rx) + " " + numStr(ry) + " 0 1 0 " + numStr(-2 * rx) + " 0Z";
  }

  function _pointsToPath(pointsStr, close) {
    var nums = (pointsStr || "").match(NUM_RE_G) || [];
    if (nums.length < 4) return null;
    var pairs = [];
    for (var i = 0; i < nums.length - 1; i += 2) pairs.push([nums[i], nums[i + 1]]);
    var d = "M" + pairs[0][0] + " " + pairs[0][1];
    for (var j = 1; j < pairs.length; j++) d += "L" + pairs[j][0] + " " + pairs[j][1];
    if (close) d += "Z";
    return d;
  }

  function shapeToPathData(el, tag) {
    if (tag === "circle") {
      var r = _num(el, "r");
      if (!r || r <= 0) return null;
      return _ellipsePath(_num(el, "cx"), _num(el, "cy"), r, r);
    }
    if (tag === "ellipse") {
      var rx = _num(el, "rx"), ry = _num(el, "ry");
      if (!rx || !ry || rx <= 0 || ry <= 0) return null;
      return _ellipsePath(_num(el, "cx"), _num(el, "cy"), rx, ry);
    }
    if (tag === "rect") {
      var x = _num(el, "x"), y = _num(el, "y");
      var w = _num(el, "width"), h = _num(el, "height");
      if (w <= 0 || h <= 0) return null;
      var rrx = _num(el, "rx", null), rry = _num(el, "ry", null);
      if (rrx === null && rry === null) { rrx = 0.0; rry = 0.0; }
      else if (rrx === null) { rrx = rry; }
      else if (rry === null) { rry = rrx; }
      rrx = Math.max(0.0, Math.min(rrx, w / 2));
      rry = Math.max(0.0, Math.min(rry, h / 2));
      if (rrx === 0 && rry === 0) {
        return "M" + numStr(x) + " " + numStr(y) + "h" + numStr(w) +
               "v" + numStr(h) + "h" + numStr(-w) + "Z";
      }
      return "M" + numStr(x + rrx) + " " + numStr(y) +
             "h" + numStr(w - 2 * rrx) +
             "a" + numStr(rrx) + " " + numStr(rry) + " 0 0 1 " + numStr(rrx) + " " + numStr(rry) +
             "v" + numStr(h - 2 * rry) +
             "a" + numStr(rrx) + " " + numStr(rry) + " 0 0 1 " + numStr(-rrx) + " " + numStr(rry) +
             "h" + numStr(-(w - 2 * rrx)) +
             "a" + numStr(rrx) + " " + numStr(rry) + " 0 0 1 " + numStr(-rrx) + " " + numStr(-rry) +
             "v" + numStr(-(h - 2 * rry)) +
             "a" + numStr(rrx) + " " + numStr(rry) + " 0 0 1 " + numStr(rrx) + " " + numStr(-rry) +
             "Z";
    }
    if (tag === "line") {
      return "M" + numStr(_num(el, "x1")) + " " + numStr(_num(el, "y1")) +
             "L" + numStr(_num(el, "x2")) + " " + numStr(_num(el, "y2"));
    }
    if (tag === "polygon" || tag === "polyline") {
      return _pointsToPath(el.getAttribute("points"), tag === "polygon");
    }
    return null;
  }

  // ───────────────────────── DOM traversal helpers ─────────────────────────

  function localName(el) {
    return el.localName || (el.tagName && el.tagName.split(":").pop());
  }

  function elementChildren(el) {
    var out = [];
    var nodes = el.childNodes;
    for (var i = 0; i < nodes.length; i++) {
      if (nodes[i].nodeType === 1) out.push(nodes[i]);
    }
    return out;
  }

  function childrenByLocalName(el, name) {
    return elementChildren(el).filter(function (c) { return localName(c) === name; });
  }

  function descendantsByTagNS(el, name) {
    var list = el.getElementsByTagNameNS(SVG_NS, name);
    var out = [];
    for (var i = 0; i < list.length; i++) out.push(list[i]);
    return out;
  }

  // ───────────────────────── parsing ─────────────────────────

  function parseGradients(root) {
    var gradients = {};
    descendantsByTagNS(root, "linearGradient").forEach(function (g) {
      var gid = g.getAttribute("id");
      if (!gid) return;
      var stops = [];
      childrenByLocalName(g, "stop").forEach(function (s) {
        var offset = parseFloat(s.getAttribute("offset") || "0");
        if (Number.isNaN(offset)) offset = 0;
        var style = parseStyle(s.getAttribute("style") || "");
        var color = s.getAttribute("stop-color") || style["stop-color"] || "#000000";
        var opRaw = s.getAttribute("stop-opacity") || style["stop-opacity"] || "1";
        var opacity = parseFloat(opRaw);
        if (Number.isNaN(opacity)) opacity = 1.0;
        stops.push({ offset: offset, color: color, opacity: opacity });
      });
      gradients[gid] = {
        x1: g.getAttribute("x1") !== null ? g.getAttribute("x1") : "0",
        y1: g.getAttribute("y1") !== null ? g.getAttribute("y1") : "0",
        x2: g.getAttribute("x2") !== null ? g.getAttribute("x2") : "0",
        y2: g.getAttribute("y2") !== null ? g.getAttribute("y2") : "0",
        stops: stops,
      };
    });
    return gradients;
  }

  // Return {filter_id: {dx, dy, std, color, alpha}} for inner-shadow filters.
  // Figma writes an inner shadow as feOffset + feGaussianBlur + an arithmetic
  // feComposite (k2=-1, k3=1) that subtracts the offset copy from the shape,
  // coloured by a trailing feColorMatrix. Filters we do not recognise are left
  // out, and the shape keeps its flat fill.
  function parseFilters(root) {
    var filters = {};
    descendantsByTagNS(root, "filter").forEach(function (f) {
      var fid = f.getAttribute("id");
      if (!fid) return;
      var dx = 0, dy = 0, std = 0, color = null, alpha = 1.0, isInner = false;
      elementChildren(f).forEach(function (child) {
        var ctag = localName(child);
        if (ctag === "feOffset") {
          dx = _num(child, "dx");
          dy = _num(child, "dy");
        } else if (ctag === "feGaussianBlur") {
          var raw = (child.getAttribute("stdDeviation") || "0").trim().split(/\s+/);
          var s = parseFloat(raw[0]);
          std = Number.isNaN(s) ? 0 : s;
        } else if (ctag === "feComposite") {
          isInner = isInner || (
            child.getAttribute("operator") === "arithmetic"
            && parseFloat(child.getAttribute("k2") || "0") === -1
            && parseFloat(child.getAttribute("k3") || "0") === 1
          );
        } else if (ctag === "feColorMatrix") {
          // The first matrix just isolates SourceAlpha; the later one carries
          // the shadow colour in its constant column.
          if (child.getAttribute("in") === "SourceAlpha") return;
          var vals = ((child.getAttribute("values") || "").match(NUM_RE_G) || []).map(Number);
          if (vals.length >= 20) {
            color = [4, 9, 14].map(function (i) {
              return pad2Hex(Math.max(0, Math.min(255, roundHalfEvenInt(vals[i] * 255))));
            }).join("");
            alpha = Math.max(0, Math.min(1, vals[18]));
          }
        }
      });
      if (isInner && color && std > 0) {
        filters[fid] = { dx: dx, dy: dy, std: std, color: color, alpha: alpha };
      }
    });
    return filters;
  }

  // Return {mask_id: descriptor} describing how each mask maps to VectorDrawable.
  //   * fade mask → {gradient_id} — content is a gradient fill; baked into the
  //     masked path as a soft alpha ramp (emitPath Case A).
  //   * clip mask → {clip: pathData} — content is one or more solid shapes;
  //     masked children are hard-clipped to their union via <group><clip-path>.
  // A gradient fill anywhere in the mask wins (fade takes priority).
  function parseMasks(root, gradients) {
    var masks = {};
    descendantsByTagNS(root, "mask").forEach(function (m) {
      var mid = m.getAttribute("id");
      if (!mid) return;
      var clipParts = [];
      var gradientId = null;
      var kids = m.getElementsByTagName("*");
      for (var i = 0; i < kids.length; i++) {
        var child = kids[i];
        var ctag = localName(child);
        var d = null;
        if (ctag === "path") {
          d = child.getAttribute("d");
        } else if (SHAPE_TAGS.indexOf(ctag) !== -1) {
          d = shapeToPathData(child, ctag);
        } else {
          continue;
        }
        var gid = urlId(getAttrOrStyle(child, "fill"));
        if (gid && Object.prototype.hasOwnProperty.call(gradients, gid)) {
          gradientId = gid;
          break;
        }
        if (d) clipParts.push(roundPathData(d));
      }
      if (gradientId) {
        masks[mid] = { gradient_id: gradientId };
      } else if (clipParts.length) {
        masks[mid] = { clip: clipParts.join("") };
      }
    });
    return masks;
  }

  // ───────────────────────── emission ─────────────────────────

  function emitGradientBlock(grad, baseColorHex, indent) {
    if (indent === undefined) indent = "    ";
    var x1 = roundNum(grad.x1), y1 = roundNum(grad.y1);
    var x2 = roundNum(grad.x2), y2 = roundNum(grad.y2);
    var lines = [
      indent + '<aapt:attr name="android:fillColor">',
      indent + '  <gradient',
      indent + '      android:startX="' + x1 + '"',
      indent + '      android:startY="' + y1 + '"',
      indent + '      android:endX="' + x2 + '"',
      indent + '      android:endY="' + y2 + '"',
      indent + '      android:type="linear">',
    ];
    grad.stops.forEach(function (s) {
      var offset = roundNum(s.offset);
      var color = (baseColorHex !== null && baseColorHex !== undefined)
        ? bakeColor(baseColorHex, s.opacity)
        : toAndroidColor(s.color, s.opacity);
      lines.push(indent + '    <item android:offset="' + offset + '" android:color="' + color + '"/>');
    });
    lines.push(indent + '  </gradient>');
    lines.push(indent + '</aapt:attr>');
    return lines.join("\n");
  }

  // Directions sampled around the outline. Eight is the sweet spot: it tracks the
  // real shadow to ~6% while keeping neighbouring pixels within ~2 colour levels
  // of each other, which is what the true filter itself does.
  var INNER_SHADOW_DIRECTIONS = 8;

  // Below this the layer is invisible and only costs XML.
  var MIN_SHADOW_STRENGTH = 0.02;

  function smoothstep(x) {
    x = Math.max(0, Math.min(1, x));
    return x * x * (3 - 2 * x);
  }

  // Approximate a Figma inner shadow as overlapping gradient layers.
  //
  // VectorDrawable has no filters, and the two obvious stand-ins both fail: one
  // linear gradient can only darken one side of the shape, and stroked bands
  // hugging the outline step visibly between bands.
  //
  // So the rim is decomposed by direction instead. For each of a few directions
  // around the circle we emit one copy of the shape filled with a linear
  // gradient that runs from transparent, `reach` inside, to the shadow colour at
  // the outline's far extreme in that direction. Each layer is a smooth
  // gradient, and together they cover every edge, corner and diagonal.
  //
  // How dark each direction goes follows the filter itself: an edge is shadowed
  // in proportion to how far the offset copy of the shape has slid off it, which
  // the blur then softens — hence smoothstep over ±2σ of that exposure.
  // Returns null when the shape is too small to carry the effect.
  function emitInnerShadow(d, baseColor, filt, indent) {
    if (indent === undefined) indent = "  ";
    var pts = pathPoints(d);
    if (!pts.length) return null;
    var xs = pts.map(function (q) { return q[0]; });
    var ys = pts.map(function (q) { return q[1]; });
    var spanX = Math.max.apply(null, xs) - Math.min.apply(null, xs);
    var spanY = Math.max.apply(null, ys) - Math.min.apply(null, ys);
    if (Math.min(spanX, spanY) <= 0) return null;

    var dx = filt.dx, dy = filt.dy, sigma = filt.std;
    var rgb = filt.color;

    var layers = [
      indent + "<path",
      indent + '    android:pathData="' + d + '"',
      indent + '    android:fillColor="' + baseColor + '"/>',
    ];

    var n = INNER_SHADOW_DIRECTIONS;
    for (var k = 0; k < n; k++) {
      var theta = 2 * Math.PI * k / n;
      var nx = Math.cos(theta), ny = Math.sin(theta);
      // How far the offset copy has slid off this edge: positive exposes it to
      // the shadow, negative tucks it under the copy.
      var exposure = -(dx * nx + dy * ny);
      var strength = sigma ? filt.alpha * smoothstep(0.5 + exposure / (4 * sigma)) : 0;
      if (strength < MIN_SHADOW_STRENGTH) continue;
      var projections = pts.map(function (q) { return q[0] * nx + q[1] * ny; });
      var pFar = Math.max.apply(null, projections);
      var pNear = Math.min.apply(null, projections);
      var reach = Math.min(Math.max(0, exposure) + 2 * sigma, pFar - pNear);
      if (reach <= 0) continue;
      var start = pFar - reach;
      layers.push(
        indent + "<path",
        indent + '    android:pathData="' + d + '">',
        indent + '  <aapt:attr name="android:fillColor">',
        indent + "    <gradient",
        indent + '        android:startX="' + roundNum(start * nx) + '"',
        indent + '        android:startY="' + roundNum(start * ny) + '"',
        indent + '        android:endX="' + roundNum(pFar * nx) + '"',
        indent + '        android:endY="' + roundNum(pFar * ny) + '"',
        indent + '        android:type="linear">',
        // The transparent stop keeps the shadow's own RGB, or the ramp would
        // interpolate through black on its way to clear.
        indent + '      <item android:offset="0" android:color="#00' + rgb + '"/>',
        indent + '      <item android:offset="1" android:color="#' + pad2Hex(clampAlpha(strength)) + rgb + '"/>',
        indent + "    </gradient>",
        indent + "  </aapt:attr>",
        indent + "</path>"
      );
    }
    return layers.join("\n");
  }

  function emitPath(el, gradients, maskCtx, dOverride, filterCtx) {
    var d = (dOverride !== undefined && dOverride !== null) ? dOverride : el.getAttribute("d");
    if (!d) return null;
    d = roundPathData(d);

    var fill = getAttrOrStyle(el, "fill");
    var fillOpacityRaw = getAttrOrStyle(el, "fill-opacity");
    var fillOpacity = (fillOpacityRaw === null || fillOpacityRaw === undefined) ? "1" : fillOpacityRaw;
    var fillRule = getAttrOrStyle(el, "fill-rule");
    var stroke = getAttrOrStyle(el, "stroke");
    var strokeWidth = getAttrOrStyle(el, "stroke-width");

    var fo = parseFloat(fillOpacity);
    if (Number.isNaN(fo)) fo = 1.0;

    // Case A: path inside a <g mask="..."> whose mask is a gradient
    if (maskCtx !== undefined && maskCtx !== null) {
      var gradA = gradients[maskCtx.gradient_id];
      var base = (fill && fill.trim().toLowerCase() !== "none") ? fill : "#000000";
      var blockA = emitGradientBlock(gradA, base);
      return '  <path\n      android:pathData="' + d + '">\n' + blockA + '\n  </path>';
    }

    // Case B: direct gradient fill
    var gid = urlId(fill);
    if (gid && Object.prototype.hasOwnProperty.call(gradients, gid)) {
      var gradB = gradients[gid];
      var blockB = emitGradientBlock(gradB, null);
      return '  <path\n      android:pathData="' + d + '">\n' + blockB + '\n  </path>';
    }

    // Case C: solid fill inside a <g filter="..."> that is an inner shadow —
    // approximate the shadow instead of dropping it.
    if (filterCtx !== undefined && filterCtx !== null
        && fill && fill.trim().toLowerCase() !== "none") {
      var baseColor = toAndroidColor(fill, fo);
      if (baseColor) {
        var blockC = emitInnerShadow(d, baseColor, filterCtx);
        if (blockC) return blockC;
      }
    }

    // Case D: plain fill / stroke
    var attrs = ['      android:pathData="' + d + '"'];
    if (fill && fill.trim().toLowerCase() !== "none") {
      var col = toAndroidColor(fill, fo);
      if (col) attrs.push('      android:fillColor="' + col + '"');
    } else if (stroke && stroke.trim().toLowerCase() !== "none") {
      attrs.push('      android:fillColor="#00000000"');
    }

    if (stroke && stroke.trim().toLowerCase() !== "none") {
      attrs.push('      android:strokeColor="' + toAndroidColor(stroke) + '"');
      if (strokeWidth) {
        attrs.push('      android:strokeWidth="' + roundNum(strokeWidth) + '"');
      }
    }

    if (fillRule === "evenodd") {
      attrs.push('      android:fillType="evenOdd"');
    }

    return "  <path\n" + attrs.join("\n") + "/>";
  }

  // Wrap already-emitted <path> strings in a <group> that hard-clips them to
  // `clipD` — the VectorDrawable stand-in for a solid SVG clip mask. Without it
  // masked children render past the mask boundary.
  function emitClipGroup(clipD, innerPaths) {
    var lines = [
      "  <group>",
      '    <clip-path android:pathData="' + clipD + '"/>',
    ];
    innerPaths.forEach(function (s) {
      // Nest each emitted path by indenting two more spaces.
      lines.push(s.split("\n").map(function (ln) { return "  " + ln; }).join("\n"));
    });
    lines.push("  </group>");
    return lines.join("\n");
  }

  // ───────────────────────── walk ─────────────────────────

  function walk(el, gradients, masks, filters, outPaths, filterCtx) {
    var tag = localName(el);

    if (SKIP_TAGS.indexOf(tag) !== -1) return;
    if (filterCtx === undefined) filterCtx = null;

    // An inner-shadow filter on the element itself applies to it and its subtree.
    var ownFilterId = urlId(el.getAttribute("filter")) || "";
    if (Object.prototype.hasOwnProperty.call(filters, ownFilterId)) {
      filterCtx = filters[ownFilterId];
    }

    if (tag === "path") {
      var sp = emitPath(el, gradients, null, null, filterCtx);
      if (sp) outPaths.push(sp);
      return;
    }

    if (SHAPE_TAGS.indexOf(tag) !== -1) {
      var pd = shapeToPathData(el, tag);
      if (pd) {
        var ss = emitPath(el, gradients, null, pd, filterCtx);
        if (ss) outPaths.push(ss);
      }
      return;
    }

    if (tag === "g") {
      var mid = urlId(el.getAttribute("mask"));
      if (mid && Object.prototype.hasOwnProperty.call(masks, mid)) {
        var mctx = masks[mid];
        if (Object.prototype.hasOwnProperty.call(mctx, "gradient_id")) {
          // Fade mask — bake the gradient into each masked child.
          elementChildren(el).forEach(function (child) {
            var ctag = localName(child);
            var s = null;
            if (ctag === "path") {
              s = emitPath(child, gradients, mctx);
            } else if (SHAPE_TAGS.indexOf(ctag) !== -1) {
              var cpd = shapeToPathData(child, ctag);
              s = cpd ? emitPath(child, gradients, mctx, cpd) : null;
            }
            if (s) outPaths.push(s);
          });
        } else {
          // Clip mask — hard-clip the masked subtree via <group><clip-path>.
          // Recurse so nested groups/shapes are preserved.
          var inner = [];
          elementChildren(el).forEach(function (child) {
            walk(child, gradients, masks, filters, inner, filterCtx);
          });
          if (inner.length) outPaths.push(emitClipGroup(mctx.clip, inner));
        }
        return;
      }
      elementChildren(el).forEach(function (child) {
        walk(child, gradients, masks, filters, outPaths, filterCtx);
      });
      return;
    }

    // svg root or other container — recurse
    elementChildren(el).forEach(function (child) {
      walk(child, gradients, masks, filters, outPaths, filterCtx);
    });
  }

  // ───────────────────────── top-level ─────────────────────────

  function getDimensions(root) {
    var vbRaw = root.getAttribute("viewBox") || "0 0 24 24";
    var vb = vbRaw.trim().split(/\s+/);
    if (vb.length < 4) vb = ["0", "0", "24", "24"];
    var wAttr = root.getAttribute("width");
    var hAttr = root.getAttribute("height");
    var widthSrc = wAttr !== null ? wAttr : vb[2];
    var heightSrc = hAttr !== null ? hAttr : vb[3];
    var width = String(widthSrc).replace(/[^0-9.]/g, "") || vb[2];
    var height = String(heightSrc).replace(/[^0-9.]/g, "") || vb[3];
    return {
      width: roundNum(width),
      height: roundNum(height),
      vbW: roundNum(vb[2]),
      vbH: roundNum(vb[3]),
    };
  }

  function buildVectorXml(root) {
    var rootTag = (root.tagName || "").split(":").pop().toLowerCase();
    if (rootTag !== "svg") {
      throw new Error(
        "root element is <" + rootTag + ">, not <svg> — this file is not an SVG"
      );
    }

    var gradients = parseGradients(root);
    var masks = parseMasks(root, gradients);
    var filters = parseFilters(root);
    var dims = getDimensions(root);

    var outPaths = [];
    walk(root, gradients, masks, filters, outPaths);

    var needsAapt = outPaths.some(function (p) { return p.indexOf("aapt:attr") !== -1; });
    var aaptNs = needsAapt ? '\n    xmlns:aapt="http://schemas.android.com/aapt"' : "";

    var body = outPaths.join("\n");
    return (
      '<vector xmlns:android="http://schemas.android.com/apk/res/android"' + aaptNs + "\n" +
      '    android:width="' + dims.width + 'dp"\n' +
      '    android:height="' + dims.height + 'dp"\n' +
      '    android:viewportWidth="' + dims.vbW + '"\n' +
      '    android:viewportHeight="' + dims.vbH + '">\n\n' +
      body + "\n\n" +
      "</vector>\n"
    );
  }

  // Convert an SVG document string to VectorDrawable XML string.
  // Throws on malformed SVG (mirrors the Python ParseError path).
  function svgToVd(svgText) {
    var doc = new DOMParser().parseFromString(svgText, "image/svg+xml");
    var perr = doc.getElementsByTagName("parsererror");
    if (perr && perr.length) {
      throw new Error("Could not parse SVG");
    }
    var rootEl = doc.documentElement;
    if (!rootEl) throw new Error("Could not parse SVG");
    return buildVectorXml(rootEl);
  }

  var api = {
    svgToVd: svgToVd,
    buildVectorXml: buildVectorXml,
    // exported for testing
    _internals: {
      roundNum: roundNum, roundPathData: roundPathData,
      toAndroidColor: toAndroidColor, bakeColor: bakeColor,
      shapeToPathData: shapeToPathData,
      pathBbox: pathBbox, blendHex: blendHex, parseFilters: parseFilters,
    },
  };

  if (typeof module !== "undefined" && module.exports) {
    module.exports = api;
  }
  root.svgToVd = svgToVd;
  root.SVG2VD = api;
})(typeof window !== "undefined" ? window : this);
