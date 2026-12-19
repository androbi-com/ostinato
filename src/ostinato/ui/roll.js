// The piano roll / drum grid of a track, drawn as SVG.
import { s } from "./dom.js";

// note names, the black keys among them, and how opaque a note is by its level
const NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"];
const BLACK = [1, 3, 6, 8, 10];
const LEVEL_OPACITY = { ghost: 0.38, soft: 0.65, normal: 0.88, hard: 1 };

// a track's reply (d) -> an <svg> that fits the width
// band: {from, to} (steps), row (a drum sound): marked behind the notes (the sequencer's 8 steps); a drum track in the
// sequencer shows all the rows of its layout (d.layout), and a row's label can be clicked (data-pitch: its sound)
export function drawRoll(d, width, band = null) {
  const drums = d.kind === "drums";
  if (drums && band && d.layout) d = { ...d, voices: d.layout };
  // the grid: how long a step is, how many there are, how many make a beat
  const stepBeats = d.grid ? d.grid.step : 0.25;
  const steps = d.grid ? d.grid.steps : Math.max(1, Math.round(d.length / stepBeats));
  // steps in a beat and in a bar of the track's time signature (a beat of 6/8 is a dotted quarter)
  const meter = d.meter || { bar: 4, beat: 1 };
  const whole = (x, other) => (x > 0.999 && Math.abs(x - Math.round(x)) < 1e-6 ? Math.round(x) : other);
  const perBeat = whole(meter.beat / stepBeats, whole(1 / stepBeats, meter.beat < stepBeats ? 1 : 4));
  const perBar = whole(meter.bar / stepBeats, perBeat * 4);
  // a drum row's label: the sound, the key's pad or slot name (a drum map), or that it is on no key
  const rowText = v => v.played === false ? `${v.name} (not played)` : v.label ? `${v.name} · ${v.label}` : v.name;
  const labelW = drums ? Math.max(96, ...d.voices.map(v => rowText(v).length * 6.6 + 10)) : 48;
  // the steps fill the card; a long pattern wraps into lines of whole bars (each a band with its labels)
  const avail = Math.max(200, (width || 1000) - labelW - 4);
  const MIN_CELL = band ? 48 : 14;  // (the sequencer: wide enough for its knobs and buttons over the steps)
  let perLine = steps;
  if (avail / steps < MIN_CELL) {
    const most = Math.max(1, Math.floor(avail / (perBar * MIN_CELL)));  // (bars a line can hold)
    const total = Math.ceil(steps / perBar);
    const bars = Math.ceil(total / Math.ceil(total / most));  // (spread evenly over the lines: 12 bars, 6 + 6)
    perLine = Math.min(steps, bars * perBar);
  }
  const cellW = Math.max(6, Math.floor(avail / perLine));
  const lines = Math.ceil(steps / perLine);
  // the pitches that occur, with their names
  const named = Object.fromEntries(d.voices.map(v => [v.pitch, drums ? rowText(v) : v.name]));
  const silent = new Set(d.voices.filter(v => v.played === false).map(v => v.pitch));
  // the rows, top to bottom: drum sounds, or every pitch around the notes (an octave at least)
  let rows;
  // (the server's order, lowest note or key first, drawn upwards: the kick the bottom line, as a Drum Rack has it)
  if (drums) rows = d.voices.map(v => v.pitch).reverse();
  else {
    const ps = d.voices.map(v => v.pitch);
    let lo = Math.min(...ps) - 2, hi = Math.max(...ps) + 2;
    while (hi - lo < 12) { lo--; hi++; }
    rows = [];
    for (let p = hi; p >= lo; p--) rows.push(p);
  }
  const rowH = drums ? 20 : 13;
  const bandH = rows.length * rowH + 18, GAP = 12;
  // the picture itself
  const W = labelW + perLine * cellW + 2, H = lines * bandH + (lines - 1) * GAP;
  // (data-loop: the pattern's length in beats, data-track: its track (0: never lit), for the notes sounding while it plays:
  // playhead.js)
  // (data-label-w, data-cell-w, data-per-line: where the steps are, for the sequencer's columns over them: steps.js)
  const svg = s("svg", { width: W, height: H, viewBox: `0 0 ${W} ${H}`, role: "img", "data-loop": d.length, "data-track": d.unlit ? 0 : d.track,
    "data-label-w": labelW, "data-cell-w": cellW, "data-per-line": perLine,
    "aria-label": `Track ${d.track}: ${d.events.length} notes` + (lines > 1 ? `, in ${lines} lines` : "") });
  const rowOf = Object.fromEntries(rows.map((p, i) => [p, i]));
  // the theme's colours (SVG attributes cannot use CSS variables)
  const css = getComputedStyle(document.documentElement);
  const col = n => css.getPropertyValue(n).trim();
  for (let L = 0; L < lines; L++) {
    const top = L * (bandH + GAP), first = L * perLine, n = Math.min(perLine, steps - first);
    // rows and labels
    rows.forEach((p, i) => {
      const y = top + 18 + i * rowH;
      if (!drums && BLACK.includes(((p % 12) + 12) % 12))
        svg.append(s("rect", { x: labelW, y, width: n * cellW, height: rowH, fill: col("--black-key") }));
      const label = drums ? (named[p] || String(p)) : (named[p] || (p % 12 === 0 ? NAMES[p % 12] + (Math.floor(p / 12) - 1) : ""));
      if (label) {
        const pick = drums && band;  // (the sequencer: a click on a row's label makes it the sound shown)
        const t = s("text", { x: labelW - 6, y: y + rowH * 0.72, "text-anchor": "end",
          "font-size": drums ? 11 : 10, fill: band && band.row === p ? col("--accent")
            : named[p] && !silent.has(p) ? col("--ink") : col("--muted"),
          ...(pick ? { "data-pitch": p, class: "roll-row", role: "button" } : {}) },
          document.createTextNode(label));
        if (pick) t.append(s("title", {}, document.createTextNode(`${label}: the sequencer's sound`)));
        svg.append(t);
      }
      svg.append(s("line", { x1: labelW, x2: labelW + n * cellW, y1: y + rowH, y2: y + rowH, stroke: col("--grid") }));
    });
    // steps, beats, bars
    for (let j = 0; j <= n; j++) {
      const i = first + j, x = labelW + j * cellW;
      const bar = i % perBar === 0, beat = bar || (i % perBar) % perBeat === 0;
      svg.append(s("line", { x1: x, x2: x, y1: top + 18, y2: top + bandH, stroke: bar ? col("--muted") : beat ? col("--beat") : col("--grid"),
        "stroke-width": bar ? 1.2 : 1 }));
      if (beat && j < n) svg.append(s("text", { x: x + 3, y: top + 12, "font-size": 10, fill: col("--muted") },
        document.createTextNode(String(i + 1))));
    }
  }
  // the sequencer's steps: a band behind the notes, in each line it crosses
  if (band) for (let L = 0; L < lines; L++) {
    const first = L * perLine, a = Math.max(band.from, first), b = Math.min(band.to, first + perLine, steps);
    if (a >= b) continue;
    svg.append(s("rect", { x: labelW + (a - first) * cellW, y: L * (bandH + GAP) + 14, width: (b - a) * cellW,
      height: bandH - 14, rx: 4, fill: col("--accent"), "fill-opacity": 0.1, stroke: col("--accent"), "stroke-opacity": 0.55 }));
    if (band.row != null && rowOf[band.row] != null)  // (a drum track: the row of the sound the sequencer shows)
      svg.append(s("rect", { x: labelW + (a - first) * cellW, y: L * (bandH + GAP) + 18 + rowOf[band.row] * rowH,
        width: (b - a) * cellW, height: rowH, fill: col("--accent"), "fill-opacity": 0.22 }));
  }
  // notes (a note across a line's end goes on in the next line)
  const fillCol = drums ? col("--drum") : col("--note");
  for (const e of d.events) {
    const st = e.step != null ? e.step : e.start / stepBeats;
    const len = drums ? 1 : Math.max(1, e.steps != null ? e.steps : e.length / stepBeats);
    // a rectangle per note and line; accents outlined, muted ones dashed
    for (const n of e.notes) {
      if (!(n.pitch in rowOf)) continue;
      const bits = [n.name, `step ${st + 1}`, !drums && len !== 1 ? `${len} steps` : null, n.level !== "normal" ? n.level : null,
        n.ratchet > 1 ? `×${n.ratchet}` : null, e.accent ? "accent" : null, e.slide ? "slide" : null, e.muted ? "muted" : null,
        n.velocity ? `vel ${n.velocity}` : null,
        ...Object.entries(e.extras || {}).map(([k, v]) => `${k} ${Array.isArray(v) ? v.join(", ") : v}`)];
      let from = st;
      const end = Math.min(steps, st + len);
      while (from < end) {
        const L = Math.floor(from / perLine), lineEnd = (L + 1) * perLine, to = Math.min(end, lineEnd);
        const last = to >= end;
        const x = labelW + (from - L * perLine) * cellW + 1.5, y = L * (bandH + GAP) + 18 + rowOf[n.pitch] * rowH + 1.5;
        const w = Math.max(4, (to - from) * cellW - (last ? 3 : 1.5)), hh = rowH - 3;
        // (when it sounds, in beats within the loop: from data-a, data-n long; a drum hit at least a step)
        const g = s("g", e.muted ? {} : { "data-a": e.start + (e.offset || 0),
          "data-n": drums ? Math.max(e.length, stepBeats) : e.length });
        g.append(s("rect", { x, y, width: w, height: hh, rx: 3,
          fill: e.muted ? "none" : fillCol, "fill-opacity": LEVEL_OPACITY[n.level] || 0.88,
          stroke: e.accent && from === st ? col("--accent") : e.muted ? fillCol : "none",
          "stroke-width": e.accent ? 2 : 1, "stroke-dasharray": e.muted ? "3 2" : null }));
        // ratchets: lines that split the note (on its first line)
        if (from === st) for (let k = 1; k < (n.ratchet || 1); k++)
          g.append(s("line", { x1: x + (w * k) / n.ratchet, x2: x + (w * k) / n.ratchet, y1: y + 2, y2: y + hh - 2,
            stroke: col("--panel"), "stroke-width": 1.5 }));
        // slides: a stroke at the note's end
        if (e.slide && last) g.append(s("path", { d: `M${x + w - 6},${y + hh} L${x + w},${y + 1}`, stroke: col("--accent"),
          "stroke-width": 1.6, fill: "none" }));
        // the tooltip: everything known about the note
        g.append(s("title", {}, document.createTextNode(bits.filter(Boolean).join(" · "))));
        svg.append(g);
        from = to;
      }
    }
  }
  return svg;
}

