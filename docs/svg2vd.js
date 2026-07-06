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
  var SKIP_TAGS = ["mask", "defs", "clipPath", "linearGradient",
                   "radialGradient", "stop", "title", "desc", "metadata"];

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

  function toAndroidColor(colorStr, opacity) {
    if (opacity === undefined) opacity = 1.0;
    if (colorStr === null || colorStr === undefined) return null;
    if (String(colorStr).trim().toLowerCase() === "none" || String(colorStr).trim() === "") {
      if (String(colorStr).trim() === "") return null;
    }
    if (!colorStr || String(colorStr).trim().toLowerCase() === "none") return null;
    var s = String(colorStr).trim();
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
    // Named colors / rgb() — fallback to black with opacity
    return "#" + pad2Hex(clampAlpha(opacity)) + "000000";
  }

  function bakeColor(baseHex, opacity) {
    var s = (baseHex || "#000000").replace(/^#/, "");
    if (s.length === 3) {
      s = s.split("").map(function (c) { return c + c; }).join("");
    }
    if (s.length === 8) s = s.slice(2);
    if (s.length !== 6) s = "000000";
    return "#" + pad2Hex(clampAlpha(opacity)) + s.toUpperCase();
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

  function emitPath(el, gradients, maskCtx, dOverride) {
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
      var base = (fill && fill.charAt(0) === "#") ? fill : "#000000";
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

    // Case C: plain fill / stroke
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

  function walk(el, gradients, masks, outPaths) {
    var tag = localName(el);

    if (SKIP_TAGS.indexOf(tag) !== -1) return;

    if (tag === "path") {
      var sp = emitPath(el, gradients);
      if (sp) outPaths.push(sp);
      return;
    }

    if (SHAPE_TAGS.indexOf(tag) !== -1) {
      var pd = shapeToPathData(el, tag);
      if (pd) {
        var ss = emitPath(el, gradients, null, pd);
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
            walk(child, gradients, masks, inner);
          });
          if (inner.length) outPaths.push(emitClipGroup(mctx.clip, inner));
        }
        return;
      }
      elementChildren(el).forEach(function (child) {
        walk(child, gradients, masks, outPaths);
      });
      return;
    }

    // svg root or other container — recurse
    elementChildren(el).forEach(function (child) {
      walk(child, gradients, masks, outPaths);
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
    var gradients = parseGradients(root);
    var masks = parseMasks(root, gradients);
    var dims = getDimensions(root);

    var outPaths = [];
    walk(root, gradients, masks, outPaths);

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
    },
  };

  if (typeof module !== "undefined" && module.exports) {
    module.exports = api;
  }
  root.svgToVd = svgToVd;
  root.SVG2VD = api;
})(typeof window !== "undefined" ? window : this);
