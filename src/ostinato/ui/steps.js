// The sequencer: the active track's clip as an analog sequencer, as the Launch Control 3 has it (surfaces/steps.py),
// on the page too: 8 steps at a time (the page arrows: the 8 before, after), for each a knob for the note's pitch (in
// the key's scale, an octave either side of the root), one for its level, and a button: a note <-> a pause; with
// Shift (the Shift button, or the Shift key held) a continuation of the step before. The step sounding now is lit.
// A drum track: a sound at a time (kick, snare... its layout's rows), chosen with the first upper knob; the second
// turns all its hits louder or quieter together; the other upper knobs have nothing to do there.
// Its state is the server's (shared with the controllers): state.steps. What an action changed comes back with its
// reply and, for every page, with the server's event ("steps", and "notes" for a knob: the notes it retouched);
// nothing is read again (only while the event stream is closed).
import { useEffect, useLayoutEffect, useRef, useState } from "preact/hooks";
import { api, toast } from "./api.js";
import { html } from "./html.js";
import { listening, poll } from "./store.js";
import { beatNow } from "./playhead.js";

// a note's colour by its level, quiet to loud (as the controller's lights)
export const levelClass = v => v <= 40 ? "lv1" : v <= 70 ? "lv2" : v <= 100 ? "lv3" : v <= 115 ? "lv4" : "lv5";

let refresh = 0;
// (no event stream: the state and the notes read again, once the actions stop for a moment)
const later = () => { clearTimeout(refresh); refresh = setTimeout(() => poll(true), 150); };

async function send(op, body, setSteps) {
  try {
    const r = await api(`/api/ui/steps/${op}`, "POST", body);
    if (r.steps !== undefined) setSteps(r.steps);
    if (!listening.value) later();
    return r;
  } catch (e) {
    toast(`Sequencer: ${e.message}`, true);
  }
}

// the step of the track's clip sounding now (null: not playing)
function playingStep(track, data) {
  const now = beatNow();
  if (!now || !now.sounds(track) || !data || !data.grid || !data.length) return null;
  const pos = (((now.beat - now.originOf(track)) % data.length) + data.length) % data.length;
  return Math.floor(pos / data.grid.step + 1e-9) % data.grid.steps;
}

// a knob turned by dragging (up: more), the wheel or the arrow keys. One change on the way at a time: the ticks
// that come meanwhile are gathered and sent as one when it is back. A knob with a number (`value`, 1-127: a level)
// shows where it is turned to at once; the server's value is shown once nothing is on its way.
function StepKnob({ label, text, frac, off, onTurn, kind, value }) {
  const q = useRef({ pending: 0, busy: false });
  const [ahead, setAhead] = useState(0);  // (the ticks not yet in the server's value)
  const drag = useRef(null);
  const flush = async () => {
    const s = q.current;
    if (s.busy || !s.pending) return;
    const d = s.pending;
    s.pending = 0; s.busy = true;
    try { await onTurn(d); } finally {
      s.busy = false;
      setAhead(a => (s.pending ? a - d : 0));  // (the reply's value has these ticks)
      flush();
    }
  };
  const turn = d => {
    if (off || !d) return;
    q.current.pending += d;
    if (value != null) setAhead(a => a + d);
    flush();
  };
  if (value != null && ahead) {
    const v = Math.max(1, Math.min(127, value + ahead));
    text = String(v); frac = v / 127;
  }
  const a = -135 + 270 * Math.max(0, Math.min(1, frac ?? 0));
  const pt = (r, deg) => [20 + r * Math.sin(deg * Math.PI / 180), 20 - r * Math.cos(deg * Math.PI / 180)];
  const arc = (r, a0, a1) => {
    const [x0, y0] = pt(r, a0), [x1, y1] = pt(r, a1);
    return `M${x0} ${y0} A${r} ${r} 0 ${a1 - a0 > 180 ? 1 : 0} 1 ${x1} ${y1}`;
  };
  const [px, py] = pt(9, a);
  return html`
    <div class="sq-knob ${kind} ${off ? "off" : ""}" tabindex=${off ? -1 : 0} role="slider" aria-label=${label}
      aria-valuetext=${text} aria-disabled=${off ? "true" : null} title=${label}
      onPointerDown=${e => { if (off || e.button !== 0) return; drag.current = { y: e.clientY, done: 0 };
        try { e.currentTarget.setPointerCapture(e.pointerId); } catch { /* (not a real pointer) */ }
        e.currentTarget.focus(); e.preventDefault(); }}
      onPointerMove=${e => { const d = drag.current; if (!d) return;
        const want = Math.trunc((d.y - e.clientY) / (kind === "level" ? 4 : 12)); turn(want - d.done); d.done = want; }}
      onPointerUp=${() => { drag.current = null; }} onPointerCancel=${() => { drag.current = null; }}
      onWheel=${e => { if (off) return; e.preventDefault(); turn(e.deltaY < 0 ? 1 : -1); }}
      onKeyDown=${e => { const d = { ArrowUp: 1, ArrowRight: 1, ArrowDown: -1, ArrowLeft: -1, PageUp: 5, PageDown: -5 }[e.key];
        if (d) { e.preventDefault(); turn(d); } }}>
      <svg viewBox="0 0 40 40" width="40" height="40" aria-hidden="true">
        <path class="sq-track" d=${arc(16, -135, 135)} />
        ${!off && a > -134.5 && html`<path class="sq-fill" d=${arc(16, -135, a)} />`}
        <circle class="sq-cap" cx="20" cy="20" r="11" />
        ${!off && html`<line class="sq-ptr" x1="20" y1="20" x2=${px} y2=${py} />`}
      </svg>
      <span class="sq-val">${text}</span>
    </div>`;
}

export function Sequencer({ steps: shared, data }) {
  const [steps, setSteps] = useState(shared);
  const [shift, setShift] = useState(false);
  const [held, setHeld] = useState(false);  // (the Shift key)
  const [now, setNow] = useState(null);
  const box = useRef(null);
  const [at, setAt] = useState(null);  // (where the page's steps are in the roll: {left, cell}; null: a plain row)
  useLayoutEffect(() => {  // (the columns over their steps in the piano roll, whenever it is drawn again or resized)
    const el = box.current;
    const host = el && el.parentElement;
    if (!host) return;
    const measure = () => {
      const svg = host.querySelector(".clip-dialog-notes .roll svg[data-cell-w]");
      const st = steps && !steps.why ? steps : null;
      const cell = svg ? Number(svg.dataset.cellW) : 0;
      if (!svg || !st || cell < 30) { setAt(null); return; }
      const per = Number(svg.dataset.perLine) || st.steps;
      const pad = parseFloat(getComputedStyle(el).paddingLeft) || 0;
      const left = Math.round(svg.getBoundingClientRect().left - el.getBoundingClientRect().left - pad
        + Number(svg.dataset.labelW) + (st.first % per) * cell);
      setAt(a => (a && a.left === left && a.cell === cell ? a : { left, cell }));
    };
    const mo = new MutationObserver(measure);
    mo.observe(host, { childList: true, subtree: true });
    const ro = new ResizeObserver(measure);
    ro.observe(host);
    measure();
    return () => { mo.disconnect(); ro.disconnect(); };
  }, [steps && steps.first, steps && steps.why]);
  useEffect(() => setSteps(shared), [JSON.stringify(shared)]);
  useEffect(() => {  // (the Shift key held: as the Shift button)
    const k = e => e.key === "Shift" && setHeld(e.type === "keydown");
    addEventListener("keydown", k); addEventListener("keyup", k);
    return () => { removeEventListener("keydown", k); removeEventListener("keyup", k); };
  }, []);
  const track = steps && steps.track;
  useEffect(() => {  // (the step sounding now, each frame)
    let raf = 0;
    const f = () => { setNow(playingStep(track, data)); raf = requestAnimationFrame(f); };
    raf = requestAnimationFrame(f);
    return () => cancelAnimationFrame(raf);
  }, [track, data]);
  if (!steps) return null;
  const off = () => send("mode", { on: false }, setSteps);
  // a drum track's sound: the first upper knob (its list: the 909's, then the clip's others)
  const sounds = steps.drums ? steps.sounds : null;
  const soundAt = sounds ? Math.max(0, sounds.findIndex(x => x.pitch === steps.sound)) : 0;
  const soundKnob = () => html`<${StepKnob} key="sound" kind="sound" label="Drum sound"
    text=${steps.sound_short} frac=${sounds.length > 1 ? soundAt / (sounds.length - 1) : 0}
    onTurn=${d => send("sound", { delta: d }, setSteps)} />`;
  // ... and the second: the level of all its hits in the clip, together (the loudest shown)
  const volumeKnob = () => html`<${StepKnob} key="volume" kind="level" label=${`Level of all ${steps.sound_short} hits`}
    off=${steps.sound_level == null} text=${steps.sound_level == null ? "–" : `${steps.sound_level}`}
    frac=${(steps.sound_level || 0) / 127} value=${steps.sound_level}
    onTurn=${d => send("turn", { i: 1, what: "volume", delta: d }, setSteps)} />`;
  if (steps.why) return html`
    <div class="sq" role="group" aria-label="Sequencer">
      <div class="sq-head"><strong>Sequencer</strong>
        ${sounds && soundKnob()}
        <span class="sq-why">${track ? `Track ${track} cannot be shown as steps: ${steps.why}` : "No track active"}</span>
        <span class="spacer"></span><button class="ghost small" onClick=${off}>Close</button></div>
    </div>`;
  const shifted = shift || held;
  const els = steps.elements;
  const range = steps.high - steps.low || 1;
  const cols = Array.from({ length: 8 }, (_, i) => i);
  return html`
    <div class="sq" ref=${box} role="group" aria-label=${`Sequencer: track ${track}, steps ${steps.first + 1} to ${steps.first + els.length}`}>
      <div class="sq-head">
        <strong>Sequencer</strong>
        <span class="sq-pos">steps ${steps.first + 1}–${steps.first + els.length} of ${steps.steps}</span>
        <button class="sq-page" disabled=${steps.page <= 0} title="The 8 steps before (Page up on the controller)"
          aria-label="The 8 steps before" onClick=${() => send("mode", { page_delta: -1 }, setSteps)}>◀</button>
        <button class="sq-page" disabled=${steps.page >= steps.pages - 1} title="The 8 steps after (Page down on the controller)"
          aria-label="The 8 steps after" onClick=${() => send("mode", { page_delta: 1 }, setSteps)}>▶</button>
        ${sounds ? html`<span class="sq-root" title="The sound the steps are for: the first upper knob chooses it">
          ${steps.sound_name}</span>`
          : html`<span class="sq-root" title="The pitch knobs turn in the key's scale, an octave either side of this root; a new note is the root">
          root ${steps.root_name}</span>`}
        <span class="spacer"></span>
        <button class="sq-shift ${shifted ? "on" : ""}" aria-pressed=${shifted}
          title="Shift: a button makes its step a continuation of the step before (or holding the Shift key)"
          onClick=${() => setShift(!shift)}>Shift</button>
        <button class="ghost small" onClick=${off} title="Leave the sequencer (the controller too)">Close</button>
      </div>
      <div class=${"sq-grid" + (at ? " aligned" : "")}
        style=${at ? `--cell:${at.cell}px;margin-left:${at.left}px` : ""}>
        ${cols.map(i => {
          if (sounds) return i === 0 ? soundKnob() : i === 1 ? volumeKnob()
            : html`<div class="sq-knob blank" key=${"p" + i}></div>`;
          const e = els[i];
          const k = steps.first + i + 1;
          const note = e && e.kind === "note";
          return html`<${StepKnob} key=${"p" + i} kind="pitch" label=${`Step ${k} pitch`} off=${!note}
            text=${note ? e.name : e ? "–" : ""} frac=${note ? (e.pitch - steps.low) / range : 0}
            onTurn=${d => send("turn", { i, what: "pitch", delta: d }, setSteps)} />`;
        })}
        ${cols.map(i => {
          const e = els[i];
          const k = steps.first + i + 1;
          const note = e && e.kind === "note";
          return html`<${StepKnob} key=${"v" + i} kind="level" label=${`Step ${k} level`} off=${!note}
            text=${note ? String(e.velocity) : e ? "–" : ""} frac=${note ? e.velocity / 127 : 0}
            value=${note ? e.velocity : null}
            onTurn=${d => send("turn", { i, what: "velocity", delta: d }, setSteps)} />`;
        })}
        ${cols.map(i => {
          const e = els[i];
          const k = steps.first + i + 1;
          const lit = e && e.kind !== "rest" ? `${levelClass(e.velocity)} ${e.kind}` : "";
          const playing = now === steps.first + i;
          const say = !e ? "" : e.kind === "note" ? e.name : e.kind === "hold" ? `continues ${e.name}` : "pause";
          return html`<div class="sq-cell" key=${"b" + i}>
            <button class="sq-pad ${lit} ${playing ? "now" : ""}" disabled=${!e}
              aria-label=${`Step ${k}: ${say}. ${shifted ? "Make it a continuation" : e && e.kind === "rest" ? "Make it a note" : "Make it a pause"}`}
              title=${`Step ${k}: ${say}`}
              onClick=${ev => send("press", { i, shift: shifted || ev.shiftKey }, setSteps)}></button>
            <span class="sq-n">${e ? k : ""}</span></div>`;
        })}
      </div>
    </div>`;
}
