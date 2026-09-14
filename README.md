# svg2vd

> Convert Figma SVG exports to Android VectorDrawable XML — **with working gradients**.

A small Python script that does what Android Studio's *Vector Asset* importer should have done: preserve `<linearGradient>` fills and mask-based fade effects when converting SVG to `VectorDrawable`.

---

## Try it in your browser

**→ https://abdelmjid-asouab.github.io/svg2vd/**

Drop in an SVG to preview it and read its markup — either the formatted source or the
Android VectorDrawable conversion — then copy or download the result. Everything runs
locally in the browser (no upload). The conversion is a JavaScript port of `svg2vd.py`
(in [`docs/svg2vd.js`](docs/svg2vd.js)) and is tested to produce **byte-identical**
output to the Python CLI below, so the web app and the command line always agree.

---

## The problem

When you export an icon from Figma and import it into Android Studio via **New → Vector Asset → Local file (SVG)**, any SVG `<mask>` is silently dropped. Figma uses masks to create gradient fade effects, so the imported XML ends up with a broken `<group><clip-path>` block and a flat fill color:

```xml
<!-- What Android Studio produces — gradient is gone -->
<group>
  <clip-path android:pathData="..."/>
  <path android:pathData="..." android:fillColor="#009EE0"/>
</group>
```

The fix is to replace that block with an `aapt:attr` gradient — but doing it by hand for dozens of icons gets old fast.

`svg2vd.py` reads the SVG directly, finds the gradients and masks, and emits the correct XML:

```xml
<!-- What svg2vd produces — gradient preserved -->
<path android:pathData="...">
  <aapt:attr name="android:fillColor">
    <gradient
        android:startX="7.218" android:startY="20.874"
        android:endX="21.16"  android:endY="13.452"
        android:type="linear">
      <item android:offset="0" android:color="#00009EE0"/>
      <item android:offset="1" android:color="#FF009EE0"/>
    </gradient>
  </aapt:attr>
</path>
```

---

## Requirements

- Python 3.8+
- No third-party dependencies (standard library only)

---

## Installation

```bash
# Clone or just download the single file
curl -O https://raw.githubusercontent.com/<your-user>/<your-repo>/main/svg2vd.py
chmod +x svg2vd.py
```

Drop it in your project's `tools/` or `scripts/` folder.

---

## Usage

```bash
# Single file — writes input.xml next to the SVG
python svg2vd.py icon.svg

# Custom output path
python svg2vd.py icon.svg ic_my_icon.xml

# Batch convert straight into your drawable folder
python svg2vd.py figma_exports/*.svg --out-dir app/src/main/res/drawable
```

Output filenames keep the SVG stem (`Leading_Icon.svg` → `Leading_Icon.xml`). For Android resource naming, rename to lowercase with underscores afterward, or pass the desired name as the second argument.

---

## What it handles

| SVG construct | VectorDrawable output |
|---|---|
| `<linearGradient>` used as direct fill | `<aapt:attr><gradient>` with stop colors |
| `<mask>` with gradient + `<g mask="...">` | `<aapt:attr><gradient>` — base color from underlying path, alpha from mask stops |
| Figma inner shadow (`<filter>` with `feOffset` + `feGaussianBlur`) | Eight overlapping `<aapt:attr><gradient>` layers, one per direction around the outline |
| Plain `fill="#xxx"` | `android:fillColor="#FFxxxxxx"` |
| Stroke-only paths (`stroke` + no `fill`) | `fillColor="#00000000"` + `strokeColor` + `strokeWidth` |
| `fill-rule="evenodd"` | `android:fillType="evenOdd"` |
| `fill-opacity` / `stop-opacity` | Baked into the `#AARRGGBB` alpha channel |
| 3-digit hex (`#abc`) | Expanded to `#FFAABBCC` |
| Multiple gradient stops with offsets | Preserved with original offset values |
| `viewBox` and `width`/`height` | Mapped to `viewportWidth`/`viewportHeight` + `width`/`height` in `dp` |

---

## Example

**Input** (`Leading_Icon.svg` — exported from Figma):

```xml
<svg viewBox="0 0 40 40" xmlns="http://www.w3.org/2000/svg">
  <path d="..." fill="#E2F5EC"/>
  <mask id="mask0" mask-type="alpha">
    <path d="..." fill="url(#paint0)"/>
  </mask>
  <g mask="url(#mask0)">
    <path d="..." fill="#009EE0"/>
  </g>
  <defs>
    <linearGradient id="paint0" x1="-17.146" y1="25.358" x2="17.138" y2="23.146">
      <stop/>
      <stop offset="1" stop-opacity="0"/>
    </linearGradient>
  </defs>
</svg>
```

**Output** (`Leading_Icon.xml`):

```xml
<vector xmlns:android="http://schemas.android.com/apk/res/android"
    xmlns:aapt="http://schemas.android.com/aapt"
    android:width="40dp" android:height="40dp"
    android:viewportWidth="40" android:viewportHeight="40">

  <path android:pathData="..." android:fillColor="#FFE2F5EC"/>

  <path android:pathData="...">
    <aapt:attr name="android:fillColor">
      <gradient
          android:startX="-17.146" android:startY="25.358"
          android:endX="17.138"   android:endY="23.146"
          android:type="linear">
        <item android:offset="0" android:color="#FF009EE0"/>
        <item android:offset="1" android:color="#00009EE0"/>
      </gradient>
    </aapt:attr>
  </path>
</vector>
```

---

## Important: `minSdk` requirement

`aapt:attr` gradients in `VectorDrawable` require **API 24 (Android 7.0)** or higher.

```groovy
android {
    defaultConfig {
        minSdk 24
    }
}
```

If you need to support lower API levels, rasterize gradient-heavy icons as PNGs (or use a vector library like Coil with SVG support).

---

## Limitations

Currently **not** supported:

- `<radialGradient>` — Android supports `android:type="radial"`, but the script doesn't emit it yet
- `<text>`, `<use>`, `<image>` — these have no clean `VectorDrawable` equivalent
- `<filter>` — only the Figma inner-shadow idiom is handled, and only as an
  approximation. VectorDrawable has no filters, so the rim is decomposed by
  direction: eight copies of the shape, each filled with a linear gradient
  running from transparent (`reach` inside) to the shadow colour at the
  outline's extreme in that direction. How dark each direction goes follows the
  filter itself — an edge is shadowed in proportion to how far the offset copy
  has slid off it, softened by the blur.

  Measured against a numerical render of the real filter, this tracks a convex
  shape to ~6% mean error with neighbouring pixels within ~2 colour levels of
  each other (the real filter's own figure is 1.9), so there is no visible
  banding. Concave shapes with interior holes are looser — ~19% on the test
  icon's key — because directional layers key off the outline's extremes and
  cannot rim an inner hole or a notch.

  Drop shadows (`feDropShadow`, or an offset shadow composited outside the
  shape) are still dropped
- SVG transforms on individual paths (`transform="matrix(...)"`) — wrap in `<g>` in Figma instead

Issues and pull requests welcome.

---

## Why does this exist?

Android Studio's importer hasn't been updated in years. The XML it produces is technically valid but visually wrong — it silently drops the gradient and you only notice when comparing against the Figma design. This script is what should be built into Android Studio.

---

## License

[Apache License 2.0](./LICENSE)
