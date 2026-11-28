// The Groove tab: the device's one groove and which tracks play it.
//   - the tracks' lengths, drawn to scale and editable here (steps × step length);
//   - "apply to all tracks": switched on by the user only, while every track's length fits the groove; a change of a length switches it off (the server does: the tracks that still fit keep the groove).
//     Off, each track has its own switch, usable only while its length fits the groove;
//   - the groove's steps: one slider per step (as the pan slider: the middle is straight, right is late, left
//     early), in whole 1/64 of a step, shown in % above; a double-click on the % puts it back to 0. They can be
//     moved only while every track has the same step length. A slider is sent when let go;
//   - the swing: a drum machine's swing knob, usable while the groove is a pure swing (every second step equally
//     late, the others on time; straight is one): it delays every second step;
//   - presets: the measured ones and the user's own (saved here: "Save as preset…"; the user's can be deleted);
//   - per-track feel, shown only when chosen ("Per-track feel") or in use: a track's push / lay back, and a groove of
//     its own (edited above the steps: "Edit"), played instead of the shared one.
import { signal, useSignal } from "@preact/signals";
import { html } from "./html.js";
import { act, state, trackData } from "./store.js";

const RES = 64;
const RANGES = [12.5, 25, 50];  // the slider's reach, in % of a step (50: the most, -50 .. +48.4)
const range = signal(readRange());

function readRange() {
  const v = Number(localStorage.getItem("ostinato.grooveRange"));
  return RANGES.includes(v) ? v : 50;
}

function setRange(v) {
  range.value = v;
  try { localStorage.setItem("ostinato.grooveRange", String(v)); } catch (e) { /* (not kept) */ }
}

// 6 -> "+9.4%"
const pct = v => (v === 0 ? "0%" : `${v > 0 ? "+" : "−"}${+(Math.abs(v) * 100 / RES).toFixed(1)}%`);
const same = (a, b) => a.length === b.length && a.every((x, i) => x === b[i]);
// a pure swing: an even number of steps, the odd ones (1st, 3rd ...) at 0, the even ones all equally late (0: straight)
const isSwing = v => v.length % 2 === 0 && v.every((x, i) => (i % 2 === 0 ? x === 0 : x === v[1])) && v[1] >= 0;
// 6/64 of a step late -> "54.7%": where the late step falls in its pair, as a drum machine shows its swing
const swingText = v => `${(50 + (v * 50) / RES).toFixed(1)}%`;
const useGroove = (body, label) => act("/api/ui/groove/use", body, label);
// per-track feel: shown when the user chose it (kept in the browser), or when a track has one
const perTrack = signal(localStorage.getItem("ostinato.grooveFeel") === "1");
function setPerTrack(on) {
  perTrack.value = on;
  try { localStorage.setItem("ostinato.grooveFeel", on ? "1" : "0"); } catch (e) { /* (not kept) */ }
}
const target = signal(null);  // the groove edited: null the shared one, else the track whose own groove it is
const feelOf = (gs, t) => (gs.feels || {})[String(t)] || null;
const feelShown = gs => perTrack.value || Object.keys(gs.feels || {}).length > 0;
const setFeel = (track, body, label) => act("/api/ui/groove/feel", { track, ...body }, label);

export function Groove() {
  const st = state.value;
  if (!st) return null;
  if (!st.tracks.length) return html`<div class="notice"><p>No device yet.</p></div>`;
  if (!st.groove) {
    return html`<div class="notice"><p>This device cannot play timing offsets, so it cannot play a groove.</p></div>`;
  }
  return html`
    <${Bypass} gs=${st.groove} />
    <${Lengths} st=${st} gs=${st.groove} />
    <${GrooveEditor} st=${st} gs=${st.groove} />`;
}

// every groove on, or off for now (all kept): to hear the tracks straight against their grooves
function Bypass({ gs }) {
  const off = !!gs.bypass;
  const set = v => act("/api/ui/groove", { bypass: v }, v ? "Grooves off" : "Grooves on");
  return html`
    <div class="groove-bypass row">
      <div class="seg" role="group" aria-label="Grooves on or off">
        <button aria-pressed=${String(!off)} title="Every track plays its groove and feel" onClick=${() => off && set(false)}>Grooves on</button>
        <button aria-pressed=${String(off)} title="Every track straight for now: the grooves and feels are kept"
          onClick=${() => !off && set(true)}>Straight (all off)</button>
      </div>
      ${off && html`<span class="tag warn">every track plays straight now; the grooves are kept and can still be edited</span>`}
    </div>`;
}

// ---------------------------------------------------------------- the tracks' lengths, and which play the groove
function Lengths({ st, gs }) {
  const g = gs.groove, use = gs.use;
  const max = Math.max(...gs.lengths.map(l => l.beats || 0), 1);
  const equal = !gs.blocked;
  return html`
    <div class="card groove-lengths">
      <div class="row">
        <strong>Track lengths</strong>
        <span class="tag ${equal ? "ok" : "warn"}">${equal ? `all ${gs.grid.name}` : "different step lengths"}</span>
        <span class="spacer"></span>
        <label class="check" title="Per track: push or lay back the whole track, or give it a groove of its own">
          <input type="checkbox" checked=${feelShown(gs)} disabled=${Object.keys(gs.feels || {}).length > 0}
            onChange=${e => setPerTrack(e.target.checked)} />
          Per-track feel</label>
        <label class="check" title=${!g ? "There is no groove yet: move a slider below to make one"
            : use.all ? "Every track plays the groove (a change of a track's length switches this off)"
            : gs.fits_all ? "Every track plays the groove" : "Possible only while every track's length fits the groove"}>
          <input type="checkbox" checked=${!!g && use.all} disabled=${!g || (!use.all && !gs.fits_all)}
            onChange=${e => useGroove({ all: e.target.checked }, "Apply to all tracks")} />
          Apply groove to all tracks</label>
      </div>
      ${gs.lengths.map(l => html`<${LengthRow} key=${l.track} l=${l} st=${st} gs=${gs} max=${max} />`)}
      <div class="timing-legend" aria-hidden="true">
        <span><i class="ev on"></i>note on time</span><span><i class="ev early"></i>early</span>
        <span><i class="ev late"></i>late</span><span><i></i>no note</span>
        <span class="hint">(the stronger, the further off: what each track plays now)</span>
      </div>
      ${g && !use.all && html`<p class="hint">Each track plays the groove only where it is switched on; a track can be
        switched on while its length fits the groove (steps of ${stepName(gs, g)}, a multiple of ${g.values.length}).</p>`}
    </div>`;
}

// the name of the groove's step length, as the tracks call it
function stepName(gs, g) {
  const l = gs.lengths.find(x => x.step === g.step);
  return l ? l.name : `${g.step} beats`;
}

function LengthRow({ l, st, gs, max }) {
  const t = st.tracks.find(x => x.track === l.track) || {};
  const data = trackData.value[l.track];
  const lim = data && data.limits;
  const g = gs.groove, use = gs.use;
  const plays = gs.playing.includes(l.track);
  const set = (body, label) => act(`/api/ui/track/${l.track}/length`, body, label);
  const onSteps = e => {
    const v = Number(e.target.value);
    if (Number.isInteger(v) && v >= 1 && (!lim || !lim.max_steps || v <= lim.max_steps)) { if (v !== l.steps) set({ steps: v }, "Steps"); }
    else e.target.value = l.steps;
  };
  const divs = lim ? (lim.grids.includes(l.name) ? lim.grids : [l.name, ...lim.grids]) : [l.name];
  // the bar: as long as the pattern (to scale), one cell per step, the beats marked
  const perBeat = data && data.meter ? Math.max(1, Math.round(data.meter.beat / l.step)) : 4;
  // a step: empty, or a note played on time (green), early (amber) or late (red), stronger the further off
  const timing = l.timing || [];
  const cell = i => {
    const x = timing[i];
    const kind = x == null ? "" : Math.abs(x) < 0.5 ? "on" : x < 0 ? "early" : "late";
    const strength = x == null ? 0 : Math.min(1, Math.abs(x) / 25);
    return html`<span key=${i} class=${`${i % perBeat === 0 ? "b" : ""} ${kind ? `ev ${kind}` : ""}`}
      style=${kind && kind !== "on" ? `--off:${Math.round(35 + 65 * strength)}%` : ""}
      title=${x == null ? `step ${i + 1}: no note` : `step ${i + 1}: ${kind === "on" ? "on time" : `${x > 0 ? "+" : ""}${x}% of a step ${kind}`}`}></span>`;
  };
  // where the groove fits, the steps are grouped by its length: each group, underlined, is one turn of the groove
  const n = g && l.fits ? g.values.length : 0;
  let bar;
  if (n) {
    bar = [];
    for (let k = 0; k * n < l.steps; k++) {
      const cs = [];
      for (let i = k * n; i < Math.min((k + 1) * n, l.steps); i++) cs.push(cell(i));
      bar.push(html`<span key=${k} class="cycle ${k % 2 ? "odd" : ""}" style=${`flex:${cs.length}`}
        title=${`steps ${k * n + 1}–${k * n + cs.length}: the groove's turn ${k + 1} of ${l.steps / n}`}>${cs}</span>`);
    }
  } else {
    bar = Array.from({ length: l.steps || 0 }, (_, i) => cell(i));
  }
  return html`
    <div class="len-row ${plays ? "plays" : ""} ${feelShown(gs) ? "feel" : ""}">
      <span class="track-num ${t.kind === "drums" ? "drums" : ""}">${l.track}</span>
      <span class="len-name" title=${t.instrument || ""}>${t.instrument || t.name}</span>
      <div class="len-bar-box">
        <div class="len-bar ${n ? "cycles" : ""}" style=${`width:${(100 * (l.beats || 0)) / max}%`}>${bar}</div>
      </div>
      <span class="pattern">
        <input type="number" min="1" max=${lim ? lim.max_steps : 64} step="1" value=${l.steps}
          aria-label=${`Steps of track ${l.track}`} onChange=${onSteps} disabled=${!lim} />
        <span>×</span>
        <select value=${l.name} aria-label=${`Step length of track ${l.track}`} disabled=${!lim}
          onChange=${e => set({ div: e.target.value }, "Step length")}>
          ${divs.map(x => html`<option key=${x} value=${x}>${x}</option>`)}</select></span>
      <span class="len-groove">
        ${feelOf(gs, l.track) && feelOf(gs, l.track).groove ? null  // (its own groove: the feel says so)
          : !g ? null : use.all
          ? html`<span class="tag ${plays ? "ok" : ""}">${plays ? "groove" : "straight"}</span>`
          : html`<label class="check" title=${l.fits ? "Play the groove on this track"
              : "Its length does not fit the groove (its step length, a multiple of its steps)"}>
              <input type="checkbox" checked=${use.tracks.includes(l.track)} disabled=${!l.fits && !use.tracks.includes(l.track)}
                onChange=${e => useGroove({ track: l.track, on: e.target.checked }, "Apply to track")} />
              apply groove</label>`}
      </span>
      ${feelShown(gs) && html`<${FeelCell} l=${l} gs=${gs} st=${st} />`}
    </div>`;
}

// a track's feel: the shared groove or one of its own, and the whole track pushed (left) or laid back (right)
function FeelCell({ l, gs, st }) {
  const f = feelOf(gs, l.track);
  const off = f ? f.offset : 0;
  const own = !!(f && f.groove);
  const draft = useSignal(null);
  const v = draft.value ?? off;
  const ms = st.tempo ? Math.round((v / RES) * (15000 / st.tempo)) : null;  // (1/64 of a sixteenth)
  const text = v === 0 ? "on time"
    : `${v < 0 ? "push" : "lay back"} ${pct(Math.abs(v))}${ms !== null ? ` · ${Math.abs(ms)} ms` : ""}`;
  return html`
    <span class="len-feel">
      <select value=${own ? "own" : "shared"} aria-label=${`Groove of track ${l.track}`}
        title="The shared groove, or a groove of its own (it starts as a copy of the shared one; edit it below)"
        onChange=${e => setFeel(l.track, { own: e.target.value === "own" }, "Feel")}>
        <option value="shared">shared groove</option>
        <option value="own">own groove</option></select>
      <input type="range" min="-32" max="31" step="1" value=${v} aria-label=${`Push or lay back track ${l.track}`}
        title="The whole track early (left: pushed) or late (right: laid back), in 1/64 of a sixteenth; double-click: on time"
        onInput=${e => (draft.value = +e.target.value)}
        onChange=${async e => { await setFeel(l.track, { offset: +e.target.value }, "Push / lay back"); draft.value = null; }}
        onDblClick=${() => v !== 0 && setFeel(l.track, { offset: 0 }, "On time")} />
      <span class="feel-val">${text}</span>
    </span>`;
}

// ---------------------------------------------------------------- the groove's steps
function GrooveEditor({ st, gs }) {
  // the groove edited: the shared one, or a track's own (only while per-track feel is shown and it has one)
  const owners = Object.entries(gs.feels || {}).filter(([, f]) => f.groove).map(([t]) => Number(t));
  if (target.value !== null && (!feelShown(gs) || !owners.includes(target.value))) target.value = null;
  const tgt = target.value;
  const T = tgt === null ? {} : { track: tgt };
  const row = tgt === null ? null : gs.lengths.find(x => x.track === tgt);
  const g = tgt === null ? gs.groove : feelOf(gs, tgt).groove;
  const grid = tgt === null ? gs.grid : row && row.steps ? { steps: row.steps, step: row.step, name: row.name } : null;
  const editable = tgt === null ? !gs.blocked : !!grid;
  const presetName = tgt === null ? gs.preset : g && gs.presets.some(p => p.name === g.name) ? g.name : null;
  const steps = grid ? grid.steps : g ? g.values.length : 16;
  const server = g ? g.values : new Array(steps).fill(0);
  const draft = useSignal(null);  // what is set here and not yet on the device
  if (draft.value && same(draft.value, server)) draft.value = null;  // (the device has it now)
  const values = draft.value || server;
  const n = values.length;
  const reach = Math.round(range.value * RES / 100);
  const lo = -reach, hi = Math.min(reach, RES / 2 - 1);
  const divisors = Array.from({ length: Math.min(steps, 64) }, (_, i) => i + 1).filter(k => k >= 2 && steps % k === 0);

  const send = async next => {
    draft.value = next;
    await act("/api/ui/groove", { values: next, res: RES, ...T }, "Groove");
    if (draft.value === next) draft.value = null;  // (the device's answer is shown from now on)
  };
  const setStep = (i, v) => send(values.map((x, k) => (k === i ? v : x)));
  const show = (i, v) => (draft.value = values.map((x, k) => (k === i ? v : x)));
  const setLength = len => len !== n && send(Array.from({ length: len }, (_, i) => values[i % n]));  // (longer: repeats)

  // the steps where some track has notes (folded onto the groove's length)
  const notes = new Set();
  for (const t of st.tracks) {
    if (tgt !== null && t.track !== tgt) continue;
    const d = trackData.value[t.track];
    for (const e of (d && d.events) || []) if (e.step != null && e.notes.length && !e.muted) notes.add(e.step % n);
  }
  const d1 = trackData.value[st.tracks[0].track];
  const perBeat = d1 && d1.meter && grid ? Math.max(1, Math.round(d1.meter.beat / grid.step)) : 4;
  const off = g && g.step && grid && g.step !== grid.step;
  const mine = gs.presets.find(p => p.user && p.name === presetName);  // (a preset of the user's: can be deleted)
  const shipped = gs.presets.filter(p => !p.user), yours = gs.presets.filter(p => p.user);
  const option = p => html`<option key=${p.name} value=${p.name} disabled=${tgt === null && !p.fits}
    title=${`${p.description}. ${p.source}`}>${`${p.label} (${p.compat})`}</option>`;

  return html`
    <div class="card groove ${editable ? "" : "locked"}">
      <div class="row">
        <strong>Groove</strong>
        ${feelShown(gs) && owners.length > 0 && html`<label class="mix">Edit
          <select value=${tgt === null ? "" : String(tgt)} title="The shared groove, or a track's own"
            onChange=${e => (target.value = e.target.value === "" ? null : Number(e.target.value))}>
            <option value="">shared groove</option>
            ${owners.map(t => html`<option key=${t} value=${String(t)}>${`track ${t}: its own`}</option>`)}
          </select></label>`}
        <span class="tag">${g ? `${g.values.length} steps` : "straight"}</span>
        <label class="mix">Preset
          <select value=${presetName || ""} disabled=${!editable}
            title="A feel measured in recordings (GROOVES.md); greyed out: it does not go onto the tracks' steps"
            onChange=${e => act("/api/ui/groove", e.target.value ? { preset: e.target.value, ...T } : { custom: true, ...T },
              e.target.value ? "Preset" : "Custom")}>
            <option value="" disabled=${!g}>${g ? "Custom" : "Choose…"}</option>
            <optgroup label="Measured">${shipped.map(option)}</optgroup>
            ${yours.length > 0 && html`<optgroup label="Yours">${yours.map(option)}</optgroup>`}
          </select></label>
        <label class="mix">Steps
          <select value=${n} disabled=${!editable} onChange=${e => setLength(Number(e.target.value))}
            title=${`The groove's length: it divides every track's length (up to ${steps} steps), so it repeats evenly on each`}>
            ${(divisors.includes(n) ? divisors : [n, ...divisors]).map(k => html`<option key=${k} value=${k}>${k}</option>`)}
          </select></label>
        <label class="mix">Range
          <select value=${range.value} onChange=${e => setRange(Number(e.target.value))}
            title="How far a slider reaches either way, in % of a step">
            ${RANGES.map(r => html`<option key=${r} value=${r}>±${r}%</option>`)}</select></label>
        <span class="spacer"></span>
        <button class="ghost" disabled=${!g || !values.some(v => v !== 0)}
          title="Every step to 0% (as a double-click on each percentage); the groove's length and its tracks stay"
          onClick=${() => { draft.value = null; act("/api/ui/groove", { straight: true, ...T }, "Straight"); }}>Straight</button>
        <button class="ghost" disabled=${!g} title="Keep this groove as a preset of yours (listed with the others)"
          onClick=${() => {
            const name = window.prompt("Save the groove as a preset named:", "");
            if (name && name.trim()) act("/api/ui/groove", { save_as: name.trim(), ...T }, "Save preset");
          }}>Save as preset…</button>
        ${mine && html`<button class="ghost" title=${`Delete your preset ${mine.label} (the groove stays, as a custom one)`}
          onClick=${() => window.confirm(`Delete your preset "${mine.label}"?`)
            && act("/api/ui/groove", { delete_preset: mine.name }, "Delete preset")}>Delete preset</button>`}
      </div>
      <${Swing} values=${values} editable=${editable} onShow=${v => (draft.value = values.map((x, i) => (i % 2 ? v : 0)))}
        onSet=${async v => {
          const next = values.map((x, i) => (i % 2 ? v : 0));
          draft.value = next;
          await act("/api/ui/groove", { swing: (v * 100) / RES, ...T }, "Swing");
          if (draft.value === next) draft.value = null;
        }} />
      ${(() => {
        const p = gs.presets.find(x => x.name === presetName);
        return p && html`<p class="preset-note"><strong>${p.label}</strong>: ${p.description}. <em>${p.source}</em>.</p>`;
      })()}
      ${tgt !== null && html`<p class="notes">Track ${tgt}'s own groove, on its steps
        (${grid ? `${grid.steps} × ${grid.name}` : "none"}): it plays this instead of the shared groove, with its push /
        lay back added.</p>`}
      ${!editable && html`<p class="notes">The steps can be changed while every track has the same step length: make
        them equal above.</p>`}
      ${editable && off && html`<p class="notes">This groove was made for steps of ${g.step} beats; the tracks now have
        ${grid.name} steps. Moving a slider makes it a groove for ${grid.name}.</p>`}
      <div class="groove-grid">
        ${values.map((v, i) => html`
          <div key=${i} class="groove-step ${i % perBeat === 0 ? "beat" : ""} ${notes.has(i) ? "has" : ""}">
            <span class="groove-pct ${v > 0 ? "late" : v < 0 ? "early" : ""}" title=${editable ? "Double-click: 0" : ""}
              onDblClick=${() => editable && v !== 0 && setStep(i, 0)}>${pct(v)}</span>
            <input type="range" min=${lo} max=${hi} step="1" value=${Math.max(lo, Math.min(hi, v))} disabled=${!editable}
              aria-label=${`Groove step ${i + 1}: ${pct(v)}`}
              onInput=${e => show(i, +e.target.value)} onChange=${e => setStep(i, +e.target.value)} />
            <span class="groove-num">${i + 1}</span>
          </div>`)}
      </div>
    </div>`;
}

// ---------------------------------------------------------------- the swing
// A drum machine's swing: every second step of the groove late, by as much as the slider says (0: straight). Only
// while the groove is a pure swing; else "Straight" makes it one again.
function Swing({ values, editable, onShow, onSet }) {
  const pure = isSwing(values);
  const v = pure ? values[1] || 0 : 0;
  const why = !editable ? "The groove can be changed while every track has the same step length"
    : !pure ? "The groove is not a pure swing (every second step equally late, the others on time): Straight makes it one"
    : "Every second step late: 0% straight; 50% a step's half (a drum machine's 50% to 75%)";
  return html`
    <div class="row groove-swing ${pure && editable ? "" : "off"}" title=${why}>
      <strong>Swing</strong>
      <input type="range" min="0" max=${RES / 2 - 1} step="1" value=${v} disabled=${!pure || !editable}
        aria-label=${`Swing: every second step ${pct(v)} late`}
        onInput=${e => onShow(+e.target.value)} onChange=${e => onSet(+e.target.value)} />
      <span class="mix-value">${pure ? `${pct(v)} · ${swingText(v)}` : "—"}</span>
      <span class="hint">${pure ? "every second step late (drum machine swing in %)" : why}</span>
    </div>`;
}
