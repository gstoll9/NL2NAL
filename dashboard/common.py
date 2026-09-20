#!/usr/bin/env python3
"""
Shared front-end kit for the ``artifacts/nars_reasoning_output`` dashboards.

``dashboard/nars_reasoning_dashboard.py`` (translation + reasoning results) and
``dashboard/nars_timing_dashboard.py`` (timings, tokens, cost) render the same kind of page
from different data, so the chrome lives here once: the stylesheet, the generic DOM/SVG
helpers, the tooltip layer, the filter-chip builders, and the page skeleton.

Both are run as scripts (``python dashboard/<name>.py``), which puts this directory on
``sys.path`` — hence the plain ``import common`` rather than a package-relative import.

Each dashboard supplies only its own payload and its own rendering code, via
:func:`render_page`. Colours follow the validated reference palette — categorical slots 1
and 2 for identity, a 13-step blue ramp for magnitude, and the reserved status four for
pass/fail — so the two pages stay visually one system.

**Contract the app JS must satisfy** (the shared helpers below call into these):

- a module-level ``state`` object with a ``views`` map, used by ``cardHeader`` to remember
  each card's chart/table toggle
- a module-level ``render()`` function, called whenever a shared control changes
"""

from __future__ import annotations

import json

# --------------------------------------------------------------------------- stylesheet

CSS = r"""
:root {
  color-scheme: light;
  --surface-1: #fcfcfb;
  --plane: #f9f9f7;
  --text-primary: #0b0b0b;
  --text-secondary: #52514e;
  --text-muted: #898781;
  --grid: #e1e0d9;
  --axis: #c3c2b7;
  --border: rgba(11,11,11,0.10);
  --series-1: #2a78d6;
  --series-2: #eb6834;
  --series-3: #1baf7a;
  --series-4: #eda100;
  --status-good: #0ca30c;
  /* One step deeper than --status-good, same hue: for a subset nested inside a "good"
     segment, where the two must read as the same kind of outcome at different strengths
     rather than as two unrelated categories. */
  --status-good-deep: #05620a;
  /* Same hue as --status-good-deep, but for *text*. A fill that large reads fine at 3:1;
     an 11px numeral next to it does not, and lifting the fill instead would collapse the
     contrast with --status-good in the adjacent segment. In light mode the deep green is
     already dark against the surface, so the two are identical here and diverge only in
     the dark blocks below. */
  --status-good-deep-ink: #05620a;
  --status-warning: #fab219;
  --status-serious: #ec835a;
  --status-critical: #d03b3b;
  --seq-0: #cde2fb; --seq-1: #b7d3f6; --seq-2: #9ec5f4; --seq-3: #86b6ef;
  --seq-4: #6da7ec; --seq-5: #5598e7; --seq-6: #3987e5; --seq-7: #2a78d6;
  --seq-8: #256abf; --seq-9: #1c5cab; --seq-10: #184f95; --seq-11: #104281; --seq-12: #0d366b;
  --font: system-ui, -apple-system, "Segoe UI", sans-serif;
  --mono: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
}
@media (prefers-color-scheme: dark) {
  :root:where(:not([data-theme="light"])) {
    color-scheme: dark;
    --surface-1: #1a1a19;
    --plane: #0d0d0d;
    --text-primary: #ffffff;
    --text-secondary: #c3c2b7;
    --text-muted: #898781;
    --grid: #2c2c2a;
    --axis: #383835;
    --border: rgba(255,255,255,0.10);
    --series-1: #3987e5;
    --series-2: #d95926;
    --series-3: #199e70;
    --series-4: #c98500;
    --status-good-deep: #1f7d22;
    --status-good-deep-ink: #4cb551;
    --seq-0: #14263f; --seq-1: #17304f; --seq-2: #1a3a60; --seq-3: #1d4471;
    --seq-4: #204f83; --seq-5: #235a95; --seq-6: #2766a8; --seq-7: #2f74ba;
    --seq-8: #4485c9; --seq-9: #5f97d5; --seq-10: #7fabe0; --seq-11: #a3c3ea; --seq-12: #cde2fb;
  }
}
:root[data-theme="dark"] {
  color-scheme: dark;
  --surface-1: #1a1a19;
  --plane: #0d0d0d;
  --text-primary: #ffffff;
  --text-secondary: #c3c2b7;
  --text-muted: #898781;
  --grid: #2c2c2a;
  --axis: #383835;
  --border: rgba(255,255,255,0.10);
  --series-1: #3987e5;
  --series-2: #d95926;
  --series-3: #199e70;
  --series-4: #c98500;
  --status-good-deep: #1f7d22;
  --status-good-deep-ink: #4cb551;
  --seq-0: #14263f; --seq-1: #17304f; --seq-2: #1a3a60; --seq-3: #1d4471;
  --seq-4: #204f83; --seq-5: #235a95; --seq-6: #2766a8; --seq-7: #2f74ba;
  --seq-8: #4485c9; --seq-9: #5f97d5; --seq-10: #7fabe0; --seq-11: #a3c3ea; --seq-12: #cde2fb;
}

* { box-sizing: border-box; }
body {
  margin: 0;
  background: var(--plane);
  color: var(--text-primary);
  font-family: var(--font);
  font-size: 14px;
  line-height: 1.5;
}
.wrap { max-width: 1240px; margin: 0 auto; padding: 32px 24px 96px; }

header.page { display: flex; align-items: flex-start; justify-content: space-between; gap: 24px; margin-bottom: 8px; }
header.page h1 { font-size: 22px; font-weight: 600; margin: 0 0 4px; letter-spacing: -0.01em; }
header.page p { margin: 0; color: var(--text-secondary); font-size: 13px; }
.theme-toggle {
  flex: none; background: var(--surface-1); color: var(--text-secondary);
  border: 1px solid var(--border); border-radius: 8px; padding: 6px 12px;
  font: inherit; font-size: 13px; cursor: pointer;
}
.theme-toggle:hover { color: var(--text-primary); }

/* ---- one filter row, above everything it scopes ---- */
.controls {
  display: flex; flex-wrap: wrap; gap: 20px 28px; align-items: flex-start;
  background: var(--surface-1); border: 1px solid var(--border); border-radius: 12px;
  padding: 16px 20px; margin: 24px 0 28px; position: sticky; top: 0; z-index: 20;
}
.control { display: flex; flex-direction: column; gap: 7px; }
.control > .label {
  font-size: 11px; text-transform: uppercase; letter-spacing: 0.07em;
  color: var(--text-muted); font-weight: 600;
}
.chips { display: flex; flex-wrap: wrap; gap: 6px; }
.chip {
  display: inline-flex; align-items: center; gap: 6px; cursor: pointer;
  border: 1px solid var(--border); border-radius: 999px; padding: 4px 11px;
  font-size: 13px; color: var(--text-secondary); background: transparent;
  user-select: none; white-space: nowrap;
}
.chip:hover { color: var(--text-primary); background: color-mix(in srgb, var(--text-primary) 5%, transparent); }
.chip input { position: absolute; opacity: 0; width: 0; height: 0; }
.chip.on { color: var(--text-primary); border-color: color-mix(in srgb, var(--text-primary) 35%, transparent); font-weight: 500; }
.chip .tick { width: 13px; opacity: 0; font-weight: 700; }
.chip.on .tick { opacity: 1; }
.chip:focus-within { outline: 2px solid var(--series-1); outline-offset: 2px; }

.summary-line { color: var(--text-secondary); font-size: 13px; margin: -8px 0 24px; }
.summary-line strong { color: var(--text-primary); font-weight: 600; }

/* ---- stat tiles ---- */
.tiles { display: grid; grid-template-columns: repeat(auto-fit, minmax(168px, 1fr)); gap: 12px; margin-bottom: 28px; }
.tile { background: var(--surface-1); border: 1px solid var(--border); border-radius: 12px; padding: 14px 16px 16px; }
.tile .label { font-size: 12px; color: var(--text-secondary); margin-bottom: 6px; }
.tile .value { font-size: 30px; font-weight: 600; letter-spacing: -0.02em; line-height: 1.1; }
.tile .sub { font-size: 12px; color: var(--text-muted); margin-top: 4px; font-variant-numeric: tabular-nums; }

/* ---- chart cards ---- */
.card {
  background: var(--surface-1); border: 1px solid var(--border); border-radius: 12px;
  padding: 20px 22px 22px; margin-bottom: 20px;
}
.card > header { display: flex; align-items: baseline; justify-content: space-between; gap: 16px; margin-bottom: 4px; }
.card h2 { font-size: 15px; font-weight: 600; margin: 0; }
.card .note { color: var(--text-secondary); font-size: 12.5px; margin: 0 0 16px; max-width: 78ch; }
.card .note code { font-family: var(--mono); font-size: 11.5px; }
.viewswitch { display: flex; gap: 2px; flex: none; }
.viewswitch button {
  border: 1px solid var(--border); background: transparent; color: var(--text-muted);
  font: inherit; font-size: 12px; padding: 3px 10px; cursor: pointer;
}
.viewswitch button:first-child { border-radius: 7px 0 0 7px; }
.viewswitch button:last-child { border-radius: 0 7px 7px 0; }
.viewswitch button.on { color: var(--text-primary); background: color-mix(in srgb, var(--text-primary) 7%, transparent); }

.legend { display: flex; flex-wrap: wrap; gap: 6px 18px; margin: 2px 0 14px; align-items: center; }
.legend + .legend { margin-top: -8px; }
.legend .item { display: inline-flex; align-items: center; gap: 7px; font-size: 12.5px; color: var(--text-secondary); }
.legend .swatch { width: 11px; height: 11px; border-radius: 3px; flex: none; }
.legend .icon { font-size: 11px; }
.legend .grouplabel {
  font-size: 11px; text-transform: uppercase; letter-spacing: 0.07em;
  color: var(--text-muted); font-weight: 600; min-width: 88px;
}

/* Charts are sized in absolute px and carry no viewBox, so `max-width:100%` would clip
   them rather than scale them. Below their natural width the plot scrolls instead,
   which keeps axis and label text at a readable size. */
.plot { overflow-x: auto; }
svg { display: block; }
svg text { font-family: var(--font); }
.mark { cursor: default; }
.mark:focus { outline: none; }
.mark:focus-visible rect, .mark:focus-visible path, .mark:focus-visible circle { stroke: var(--text-primary); stroke-width: 2; }

.heatgrid { display: flex; flex-wrap: wrap; gap: 28px; }
.heatblock h3 { font-size: 13px; font-weight: 600; margin: 0 0 10px; color: var(--text-secondary); }
.scalelegend { display: flex; align-items: center; gap: 8px; font-size: 11.5px; color: var(--text-muted); margin-top: 10px; }
.scalelegend + .scalelegend { margin-top: 5px; }
.scalelegend .skipnote { font-style: italic; }
.scalelegend .ramp { display: flex; }
.scalelegend .ramp i { width: 14px; height: 10px; display: block; }

table.data { border-collapse: collapse; width: 100%; font-size: 12.5px; }
table.data th, table.data td { text-align: left; padding: 6px 10px; border-bottom: 1px solid var(--grid); vertical-align: top; }
table.data th { color: var(--text-muted); font-weight: 600; font-size: 11px; text-transform: uppercase; letter-spacing: 0.05em; white-space: nowrap; }
table.data td.num, table.data th.num { text-align: right; font-variant-numeric: tabular-nums; }
table.data tbody tr:hover { background: color-mix(in srgb, var(--text-primary) 4%, transparent); }
table.data code { font-family: var(--mono); font-size: 11.5px; word-break: break-word; }
.tablewrap { overflow-x: auto; max-height: 620px; overflow-y: auto; }

.pill { display: inline-block; padding: 1px 7px; border-radius: 999px; font-size: 11px; font-weight: 600; white-space: nowrap; }
.pill.ok { color: #006300; background: color-mix(in srgb, var(--status-good) 16%, transparent); }
.pill.bad { color: var(--status-critical); background: color-mix(in srgb, var(--status-critical) 15%, transparent); }
.pill.skip { color: var(--text-muted); background: color-mix(in srgb, var(--text-muted) 16%, transparent); }
@media (prefers-color-scheme: dark) { :root:where(:not([data-theme="light"])) .pill.ok { color: var(--status-good); } }
:root[data-theme="dark"] .pill.ok { color: var(--status-good); }

.drillbar {
  display: flex; align-items: center; gap: 12px; font-size: 12.5px;
  color: var(--text-secondary); margin-bottom: 12px;
}
.drillbar button {
  border: 1px solid var(--border); background: transparent; color: var(--text-secondary);
  border-radius: 7px; padding: 3px 10px; font: inherit; font-size: 12px; cursor: pointer;
}
.drillbar button:hover { color: var(--text-primary); }
details.row-detail summary { cursor: pointer; color: var(--text-secondary); font-size: 12px; }
details.row-detail pre {
  font-family: var(--mono); font-size: 11.5px; white-space: pre-wrap; word-break: break-word;
  background: var(--plane); border: 1px solid var(--border); border-radius: 7px;
  padding: 8px 10px; margin: 8px 0 0; color: var(--text-secondary);
}
.empty { color: var(--text-muted); font-size: 13px; padding: 24px 0; }

#tooltip {
  position: fixed; z-index: 60; pointer-events: none; opacity: 0; transition: opacity 90ms ease;
  background: var(--surface-1); border: 1px solid var(--border); border-radius: 9px;
  padding: 8px 11px; font-size: 12px; color: var(--text-secondary);
  box-shadow: 0 6px 22px rgba(0,0,0,0.16); max-width: 320px;
}
#tooltip.on { opacity: 1; }
#tooltip .tt-title { color: var(--text-primary); font-weight: 600; font-size: 12.5px; margin-bottom: 5px; }
#tooltip .tt-row { display: flex; align-items: center; gap: 7px; margin-top: 3px; }
#tooltip .tt-key { width: 12px; height: 2px; border-radius: 2px; flex: none; }
#tooltip .tt-val { color: var(--text-primary); font-weight: 600; font-variant-numeric: tabular-nums; }
footer.page { color: var(--text-muted); font-size: 12px; margin-top: 32px; }
"""

# ------------------------------------------------------------------- shared client code

JS = r"""
/* ------------------------------------------------------------------ helpers */
const SEQ_STEPS = 13;
const css = name => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
const pct = (n, d) => (d ? (100 * n / d) : 0);
const fmtPct = (n, d) => d ? pct(n, d).toFixed(1) + "%" : "—";
const fmtInt = n => Math.round(n).toLocaleString("en-US");

function el(tag, attrs, ...kids) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined) continue;
    if (k === "class") node.className = v;
    else if (k === "text") node.textContent = v;         // untrusted data goes here
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else node.setAttribute(k, v);
  }
  for (const kid of kids) if (kid) node.append(kid);
  return node;
}
const SVGNS = "http://www.w3.org/2000/svg";
function svg(tag, attrs, ...kids) {
  const node = document.createElementNS(SVGNS, tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined) continue;
    if (k === "text") node.textContent = v;
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else node.setAttribute(k, v);
  }
  for (const kid of kids) if (kid) node.append(kid);
  return node;
}
function clear(node) { while (node.firstChild) node.removeChild(node.firstChild); }

/** Horizontal bar with a 4px rounded data-end and a square baseline end. */
function barPath(x, y, w, h, r) {
  const rr = Math.max(0, Math.min(r, w, h / 2));
  if (w <= 0.01) return `M${x},${y}`;
  return `M${x},${y} H${x + w - rr} A${rr},${rr} 0 0 1 ${x + w},${y + rr}` +
         ` V${y + h - rr} A${rr},${rr} 0 0 1 ${x + w - rr},${y + h} H${x} Z`;
}
/** Same, but square on both ends — for interior segments of a stack. */
function segPath(x, y, w, h) { return `M${x},${y} H${x + w} V${y + h} H${x} Z`; }

/** Axis title, centred on (x, y) in the recessive tick colour so it never competes with the
 *  marks. Pass rotate for a y axis: -90 reads bottom-to-top, the usual convention, and the
 *  rotation is about the anchor point so (x, y) stays the visual centre either way.
 *  Charts must reserve the room themselves — this only draws. */
function axisTitle(node, x, y, text, rotate) {
  const attrs = { x, y, "text-anchor": "middle", fill: css("--text-muted"),
                  "font-size": 11, text };
  if (rotate) attrs.transform = `rotate(-90 ${x} ${y})`;
  node.append(svg("text", attrs));
  return node;
}

function relLuminance(hex) {
  const m = hex.replace("#", "").match(/.{2}/g);
  if (!m) return 1;
  const [r, g, b] = m.map(h => {
    const c = parseInt(h, 16) / 255;
    return c <= 0.03928 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4);
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}
function isDark() {
  const stamped = document.documentElement.getAttribute("data-theme");
  if (stamped) return stamped === "dark";
  return window.matchMedia("(prefers-color-scheme: dark)").matches;
}
/** Sequential blue, always authored low->high: pale->navy on the light surface, deep
 *  slate->pale on the dark one, so "near zero" recedes toward whichever surface it sits on.
 *  Each theme carries its own 13 values rather than reversing one ramp — reversing put the
 *  dark theme's low end at a near-black navy that vanished against the card behind it. */
function seqColor(t) {
  const clamped = Math.max(0, Math.min(1, t));
  return css(`--seq-${Math.round(clamped * (SEQ_STEPS - 1))}`);
}

/** Linear blend of two #rrggbb colours. Returns hex, so the result can be fed back into
 *  relLuminance() to pick readable ink over it. */
function mixHex(from, to, t) {
  const parse = h => (h.replace("#", "").match(/.{2}/g) || ["0", "0", "0"]).map(v => parseInt(v, 16));
  const [a, b] = [parse(from), parse(to)];
  const k = Math.max(0, Math.min(1, t));
  return "#" + a.map((v, i) => Math.round(v + (b[i] - v) * k).toString(16).padStart(2, "0")).join("");
}

/** Recessive grey ramp, for a column that measures an *absence* rather than a value — it
 *  must still show magnitude, but must not read as part of the coloured scale beside it.
 *  Starts a little above the surface so a low count is still visible as a cell. */
function neutralColor(t) {
  return mixHex(css("--plane"), css("--text-muted"), 0.2 + 0.8 * Math.max(0, Math.min(1, t)));
}

/* ------------------------------------------------------------------ statistics */
const median = xs => {
  if (!xs.length) return 0;
  const s = [...xs].sort((a, b) => a - b), m = s.length >> 1;
  return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2;
};
const quantile = (xs, q) => {
  if (!xs.length) return 0;
  const s = [...xs].sort((a, b) => a - b);
  const pos = (s.length - 1) * q, lo = Math.floor(pos), hi = Math.ceil(pos);
  return lo === hi ? s[lo] : s[lo] + (s[hi] - s[lo]) * (pos - lo);
};

/* ------------------------------------------------------------------ tooltip */
const tooltipNode = document.getElementById("tooltip");
function showTooltip(evt, title, rows) {
  clear(tooltipNode);
  tooltipNode.append(el("div", { class: "tt-title", text: title }));
  for (const row of rows || []) {
    const line = el("div", { class: "tt-row" });
    if (row.color) line.append(el("span", { class: "tt-key", style: `background:${row.color}` }));
    line.append(el("span", { class: "tt-val", text: row.value }));
    line.append(el("span", { text: row.label }));
    tooltipNode.append(line);
  }
  tooltipNode.classList.add("on");
  positionTooltip(evt);
}
function positionTooltip(evt) {
  const target = evt.target.closest ? evt.target.closest(".mark") : null;
  let x = evt.clientX, y = evt.clientY;
  if (evt.type === "focus" && target) {
    const box = target.getBoundingClientRect();
    x = box.right; y = box.top + box.height / 2;
  }
  const box = tooltipNode.getBoundingClientRect();
  const left = Math.min(x + 14, window.innerWidth - box.width - 12);
  const top = Math.max(8, Math.min(y - box.height - 12, window.innerHeight - box.height - 12));
  tooltipNode.style.left = left + "px";
  tooltipNode.style.top = top + "px";
}
function hideTooltip() { tooltipNode.classList.remove("on"); }
/** Attach hover + keyboard-focus readout to a mark; the hit area is the mark's own box. */
function hoverable(node, title, rows) {
  node.classList.add("mark");
  node.setAttribute("tabindex", "0");
  node.addEventListener("pointerenter", e => showTooltip(e, title, rows));
  node.addEventListener("pointermove", positionTooltip);
  node.addEventListener("pointerleave", hideTooltip);
  node.addEventListener("focus", e => showTooltip(e, title, rows));
  node.addEventListener("blur", hideTooltip);
  return node;
}

/* ------------------------------------------------------------------ controls */
// Stable per-control ids: the filter row is rebuilt on every render, so keyboard focus
// has to be re-found by id afterwards or it drops to the body on each toggle.
const controlId = (group, value) =>
  ("ctl-" + group + "-" + value).toLowerCase().replace(/[^a-z0-9]+/g, "-");

/** Multi-select chip group backed by a Set; never lets the last value be turned off. */
function chipGroup(label, values, set, format) {
  const group = el("div", { class: "control" }, el("span", { class: "label", text: label }));
  const chips = el("div", { class: "chips" });
  for (const value of values) {
    const on = set.has(value);
    const input = el("input", { type: "checkbox", id: controlId(label, value) });
    input.checked = on;
    input.addEventListener("change", () => {
      if (input.checked) set.add(value);
      else if (set.size > 1) set.delete(value);
      render();
    });
    chips.append(el("label", { class: "chip" + (on ? " on" : "") },
      el("span", { class: "tick", text: "✓" }), input,
      el("span", { text: format ? format(value) : value })));
  }
  group.append(chips);
  return group;
}

/** Single-select chip group; `onPick` receives the chosen option's value. */
function radioGroup(label, options, current, onPick) {
  const group = el("div", { class: "control" }, el("span", { class: "label", text: label }));
  const chips = el("div", { class: "chips" });
  for (const opt of options) {
    const on = current === opt.value;
    const input = el("input", { type: "radio", name: label.replace(/\s+/g, "-"), id: controlId(label, opt.value) });
    input.checked = on;
    input.addEventListener("change", () => { onPick(opt.value); render(); });
    chips.append(el("label", { class: "chip" + (on ? " on" : "") },
      el("span", { class: "tick", text: "✓" }), input, el("span", { text: opt.name })));
  }
  group.append(chips);
  return group;
}

/** Re-render the filter row, restoring keyboard focus to whichever control had it. */
function withFocusPreserved(rebuild) {
  const focused = document.activeElement && document.activeElement.id;
  rebuild();
  if (focused) {
    const restored = document.getElementById(focused);
    if (restored) restored.focus();
  }
}

/* ------------------------------------------------------------------ card chrome */
function cardHeader(card, id, title, note, hasTable) {
  clear(card);
  const head = el("header", {}, el("h2", { text: title }));
  if (hasTable) {
    const view = state.views[id] || "chart";
    const sw = el("div", { class: "viewswitch" });
    for (const mode of ["chart", "table"]) {
      sw.append(el("button", {
        type: "button",
        class: view === mode ? "on" : "",
        text: mode === "chart" ? "Chart" : "Table",
        onclick: () => { state.views[id] = mode; render(); },
      }));
    }
    head.append(sw);
  }
  card.append(head);
  if (note) card.append(el("p", { class: "note", text: note }));
  return state.views[id] || "chart";
}

/** `label` prefixes the row with a small caption — for a chart whose stack mixes two
 *  different kinds of outcome, where the swatches alone do not say which is which. */
function legendRow(items, label) {
  const box = el("div", { class: "legend" });
  if (label) box.append(el("span", { class: "grouplabel", text: label }));
  for (const item of items) {
    box.append(el("span", { class: "item" },
      el("span", { class: "swatch", style: `background:${item.color}` }),
      item.icon ? el("span", { class: "icon", text: item.icon }) : null,
      el("span", { text: item.name })));
  }
  return box;
}

function statTile(label, value, sub) {
  return el("div", { class: "tile" },
    el("div", { class: "label", text: label }),
    el("div", { class: "value", text: value }),
    el("div", { class: "sub", text: sub }));
}

function dataTable(columns, rows) {
  const table = el("table", { class: "data" });
  const head = el("tr");
  for (const c of columns) head.append(el("th", { class: c.num ? "num" : "", text: c.name }));
  table.append(el("thead", {}, head));
  const body = el("tbody");
  for (const row of rows) {
    const tr = el("tr");
    row.forEach((cell, i) => {
      const td = el("td", { class: columns[i].num ? "num" : "" });
      if (cell instanceof Node) td.append(cell); else td.textContent = cell;
      tr.append(td);
    });
    body.append(tr);
  }
  table.append(body);
  return el("div", { class: "tablewrap" }, table);
}

/* ------------------------------------------------------------------ boot */
/** Wire the theme toggle and a debounced resize re-render; charts are sized in px, so a
 *  resize has to re-run render() rather than relying on CSS. */
function bootChrome(emptyMessage, hasData) {
  const themeToggle = document.getElementById("theme-toggle");
  const syncThemeLabel = () => { themeToggle.textContent = isDark() ? "Light mode" : "Dark mode"; };
  themeToggle.addEventListener("click", () => {
    document.documentElement.setAttribute("data-theme", isDark() ? "light" : "dark");
    syncThemeLabel();
    render();
  });
  window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => {
    if (!document.documentElement.getAttribute("data-theme")) { syncThemeLabel(); render(); }
  });
  let resizeTimer;
  window.addEventListener("resize", () => { clearTimeout(resizeTimer); resizeTimer = setTimeout(render, 150); });

  syncThemeLabel();
  if (!hasData) {
    document.querySelector(".wrap").append(el("p", { class: "empty", text: emptyMessage }));
  } else {
    render();
  }
}
"""

# ------------------------------------------------------------------------ page assembly

_PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<style>{css}</style>
</head>
<body>
<div class="wrap">
  <header class="page">
    <div>
      <h1>{heading}</h1>
      <p id="subtitle"></p>
    </div>
    <button class="theme-toggle" id="theme-toggle" type="button">Dark mode</button>
  </header>

  <div class="controls" id="controls"></div>
  <p class="summary-line" id="summary-line"></p>

  <div class="tiles" id="tiles"></div>

{cards}

  <footer class="page" id="footer"></footer>
</div>
<div id="tooltip" role="status" aria-live="polite"></div>

<script id="viz-data" type="application/json">{data}</script>
<script>
(() => {{
"use strict";
{common_js}
{app_js}
}})();
</script>
</body>
</html>
"""


def render_page(*, title: str, heading: str, cards: list[str], payload: dict,
                app_js: str, extra_css: str = "") -> str:
    """Assemble a complete self-contained dashboard page.

    ``cards`` are element id suffixes, rendered as ``<section class="card" id="card-{name}">``
    in the order given; the app JS fills them in. ``payload`` is embedded as JSON — ``</`` is
    escaped so no string inside it can close the script tag early.
    """
    data = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")
    card_html = "\n".join(f'  <section class="card" id="card-{name}"></section>' for name in cards)
    return _PAGE.format(
        title=title,
        heading=heading,
        css=CSS + extra_css,
        cards=card_html,
        data=data,
        common_js=JS,
        app_js=app_js,
    )
