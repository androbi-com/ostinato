// The Groove tab. Two modes (chosen above the tracks; each keeps its own setup):
//   - one groove for all: one groove, each track playing it or not ("apply"; all at first);
//   - per-track grooves: each track plays a measured preset as it is (those that go onto it), a groove of the pool
//     (the user's: empty ones, copies of presets; shown as tags, the one picked edited below), or none (straight).
//     A pool's groove changed changes on every track that plays it.
// In both: the tracks' lengths, drawn to scale and editable here (steps × step length), each track's push / lay back,
// and below the groove edited (the one, or the pool's chosen): one slider per step (the middle is straight, right is
// late, left early), in whole 1/64 of a step, shown in % above (a double-click on the % puts it back to 0); a slider is
// sent when let go. The swing: a drum machine's swing knob, usable while the groove is a pure swing (every second step
// equally late, the others on time; straight is one). Presets: the measured ones and the user's own ("Save as
// preset…"; the user's can be deleted). Above all: grooves on, or every track straight for now (all kept); Reset.
import { signal, useSignal } from "@preact/signals";
import { NumberField, html } from "./html.js";
import { act, state, trackData } from "./store.js";
import { toast } from "./api.js";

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
// a step's exact percent where known (-10.4 -> "−10.4%"), else its slider value's
const pctExact = (p, v) => (p == null ? pct(v) : Math.abs(p) < 0.005 ? "0%"
  : `${p > 0 ? "+" : "−"}${+Math.abs(p).toFixed(2)}%`);
// a timing's colour, p in % of a step: green on time, through yellow to deep red at -50% (early, hot), through cyan
// to deep blue at +50% (late, cold)
export function timeColor(p) {
  const t = Math.max(-1, Math.min(1, p / 50)), a = Math.abs(t);
  const h = t < 0 ? 145 + (145 - 29) * t : 145 + (264 - 145) * t;
  return `oklch(${(0.66 - 0.14 * a).toFixed(3)} ${(0.16 + 0.03 * a).toFixed(3)} ${h.toFixed(1)})`;
}
const stepColor = v => timeColor((v * 100) / RES);  // (v in 1/64 of a step)
const same = (a, b) => a.length === b.length && a.every((x, i) => x === b[i]);
// a pure swing: an even number of steps, the odd ones (1st, 3rd ...) at 0, the even ones all equally late (0: straight)
const isSwing = v => v.length % 2 === 0 && v.every((x, i) => (i % 2 === 0 ? x === 0 : x === v[1])) && v[1] >= 0;
// 6/64 of a step late -> "54.7%": where the late step falls in its pair, as a drum machine shows its swing
const swingText = v => `${(50 + (v * 50) / RES).toFixed(1)}%`;
const useGroove = (body, label) => act("/api/ui/groove/use", body, label);
const poolSel = signal(null);  // per-track grooves: the pool's groove edited (its id)
// the one groove's preset, by its label (null: a custom groove, or none)
function oneLabel(gs) {
  const p = gs.preset && gs.presets.find(x => x.name === gs.preset);
  return p ? p.label : null;
}
const feelOf = (gs, t) => (gs.feels || {})[String(t)] || null;
const setFeel = (track, body, label) => act("/api/ui/groove/feel", { track, ...body }, label);
const pooled = gs => gs.mode === "pool";
const NEUTRAL = "All groove elements are neutral, no groove perceptible. Move sliders to generate groove.";
// a preset's label without what it says in brackets: "Samba: low band (surdo)" -> "Samba: low band"
const short = label => label.split(" (")[0].trim() || label;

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

// every groove on, or off for now (all kept): to hear the tracks straight against their grooves; Reset: every
// groove away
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
      <button class="ghost" disabled=${!gs.groove && !Object.keys(gs.feels || {}).length && !gs.bypass
          && !(gs.pool || []).length}
        title="Remove every groove: the one for all, the pool's, and every push / lay back; all tracks straight"
        onClick=${() => {
          if (!window.confirm("Remove every groove (the one for all and the pool's) and every push / lay back?")) return;
          poolSel.value = null;
          act("/api/ui/groove", { reset: true }, "Reset");
        }}>Reset</button>
      ${off && html`<span class="tag warn">every track plays straight now; the grooves are kept and can still be edited</span>`}
    </div>`;
}

// ---------------------------------------------------------------- the tracks' lengths, and which play the groove
function Lengths({ st, gs }) {
  const g = gs.groove, use = gs.use;
  const max = Math.max(...gs.lengths.map(l => l.beats || 0), 1);
  const equal = !gs.blocked;
  const mode = m => m !== gs.mode && act("/api/ui/groove", { mode: m }, m === "pool" ? "Per-track grooves" : "One groove for all");
  return html`
    <div class="card groove-lengths">
      <div class="row">
        <strong>Track lengths</strong>
        <span class="tag ${equal ? "ok" : "warn"}" title=${gs.blocked || "The step length of every track that plays a clip"}>${
          equal ? `all ${gs.grid.name}` : gs.blocked === "no track plays a clip" ? "nothing plays" : "different step lengths"}</span>
        <span class="spacer"></span>
        <div class="seg" role="group" aria-label="Groove mode">
          <button aria-pressed=${String(!pooled(gs))} title="One groove; each track plays it or not"
            onClick=${() => mode("one")}>One groove for all</button>
          <button aria-pressed=${String(pooled(gs))} title="A pool of grooves; each track plays one of them, or none"
            onClick=${() => mode("pool")}>Per-track grooves</button>
        </div>
        ${!pooled(gs) && html`<span class="tag groove-name" title="The groove every track can play">${
          g ? oneLabel(gs) || "Custom" : "no groove yet"}</span>`}
      </div>
      ${gs.lengths.map(l => html`<${LengthRow} key=${l.track} l=${l} st=${st} gs=${gs} max=${max} />`)}
      <div class="timing-legend" aria-hidden="true">
        <span>early −50%<i class="scale"></i>late +50%</span><span><i class="on"></i>on time</span>
        <span><i></i><i class="b"></i>no note</span>
        <span class="hint">(what each track plays now)</span>
      </div>
      ${!pooled(gs) && g && !use.all && html`<p class="hint">${
        `A track can play the groove while its length fits it (steps of ${stepName(gs, g)}, a multiple of ${g.values.length}).`}</p>`}
    </div>`;
}

// One groove for all, a track's "apply". With no groove yet, a straight one is made first (as the editor shows it:
// 2 steps where they fit; a new groove is on every track). A groove of only 0% steps is not heard: a note says so.
async function applyTrack(gs, track, on) {
  let g = gs.groove, r = true;
  if (!g) {
    const n = gs.grid ? (gs.grid.steps % 2 === 0 ? 2 : gs.grid.steps) : 2;
    r = await act("/api/ui/groove", { values: new Array(n).fill(0), res: RES }, "Groove");
    g = { values: [0] };
  }
  if (r && !(on && !gs.groove)) r = await useGroove({ track, on }, "Apply to track");
  if (r && on && !g.values.some(v => v !== 0)) toast(NEUTRAL);
}

// a track that plays no clip (an empty cell of the grid stopped it)
function stoppedTrack(st, track) {
  const pt = st.project && st.project.tracks.find(x => x.track === track);
  return !!(pt && pt.stopped);
}

// the name of the groove's step length, as the tracks call it
function stepName(gs, g) {
  const l = gs.lengths.find(x => x.step === g.step);
  return l ? l.name : `${g.step} beats`;
}

function LengthRow({ l, st, gs, max }) {
  const t = st.tracks.find(x => x.track === l.track) || {};
  // a stopped track plays no clip: no notes, no length to show (its groove and feel stay its own)
  const stopped = l.stopped ?? stoppedTrack(st, l.track);
  const data = trackData.value[l.track];
  const lim = data && data.limits;
  const pool = gs.pool || [];
  const mine = pooled(gs) ? pool.find(e => e.id === (gs.assign || {})[String(l.track)]) : null;
  const measured = pooled(gs) ? (gs.assign_preset || {})[String(l.track)] || null : null;  // (a preset, as it is)
  const g = pooled(gs) ? mine && mine.groove : gs.groove, use = gs.use;
  const plays = gs.playing.includes(l.track);
  const fits = pooled(gs) ? !!mine && mine.fits.includes(l.track) : l.fits;
  // a groove meant for this track that does not go onto what it plays now: it plays straight
  const misfit = !stopped && (pooled(gs) ? (mine && !fits) || (measured && !(l.measured || []).includes(measured))
    : !!gs.groove && !l.fits);
  const misfitText = misfit && (pooled(gs) && measured
    ? `The measured groove does not go onto ${l.steps} × ${l.name}: this track plays straight`
    : `The groove (${(g || gs.groove).values.length} steps of ${stepName(gs, g || gs.groove)}) does not fit ${l.steps} × ${l.name} `
      + "(it needs that step length and a multiple of its steps): this track plays straight");
  const set = (body, label) => act(`/api/ui/track/${l.track}/length`, body, label);
  const onSteps = v => {
    if (!Number.isInteger(v) || v < 1 || (lim && lim.max_steps && v > lim.max_steps)) return false;
    set({ steps: v }, "Steps");
  };
  const divs = lim ? (lim.grids.includes(l.name) ? lim.grids : [l.name, ...lim.grids]) : [l.name];
  // the bar: as long as the pattern (to scale), one cell per step, the beats marked
  const perBeat = data && data.meter ? Math.max(1, Math.round(data.meter.beat / l.step)) : 4;
  // a step: empty (grey, the beats darker), or a note coloured by its timing (timeColor)
  const timing = l.timing || [];
  const cell = i => {
    const x = timing[i];
    const kind = x == null ? "" : Math.abs(x) < 0.5 ? "on" : x < 0 ? "early" : "late";
    return html`<span key=${i} class=${`${i % perBeat === 0 ? "b" : ""} ${kind ? "ev" : ""}`}
      style=${kind ? `background:${timeColor(x)}` : ""}
      title=${x == null ? `step ${i + 1}: no note` : `step ${i + 1}: ${kind === "on" ? "on time" : `${x > 0 ? "+" : ""}${x}% of a step ${kind}`}`}></span>`;
  };
  // where the groove fits, the steps are grouped by its length: each group, underlined, is one turn of the groove
  const n = g && fits ? g.values.length : 0;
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
    <div class="len-row ${plays ? "plays" : ""} ${stopped ? "stopped" : ""}">
      <span class="track-num ${t.kind === "drums" ? "drums" : ""}">${l.track}</span>
      <span class="len-name" title=${t.instrument || ""}>${t.instrument || t.name}</span>
      <div class="len-bar-box">
        ${stopped ? html`<span class="len-none" title="The track is stopped: start one of its clips (Session tab)">no clip playing</span>`
          : html`<div class="len-bar ${n ? "cycles" : ""}" style=${`width:${(100 * (l.beats || 0)) / max}%`}>${bar}</div>`}
      </div>
      ${stopped ? html`<span class="pattern"></span>` : html`<span class="pattern">
        <${NumberField} min="1" max=${lim ? lim.max_steps : 64} step="1" value=${l.steps}
          aria-label=${`Steps of track ${l.track}`} onCommit=${onSteps} disabled=${!lim} />
        <span>×</span>
        <select value=${l.name} aria-label=${`Step length of track ${l.track}`} disabled=${!lim}
          onChange=${e => set({ div: e.target.value }, "Step length")}>
          ${divs.map(x => html`<option key=${x} value=${x}>${x}</option>`)}</select></span>`}
      <span class="len-groove">
        ${pooled(gs)
          ? html`<select value=${measured ? `p:${measured}` : mine ? String(mine.id) : ""} aria-label=${`Groove of track ${l.track}`}
              title=${measured ? (gs.presets.find(p => p.name === measured) || {}).label || measured
                : mine ? `${mine.title} (yours)` : "Plays straight: choose a measured groove, or one of yours"}
              onChange=${e => {
                const v = e.target.value;
                setFeel(l.track, v.startsWith("p:") ? { assign_preset: v.slice(2) } : { assign: v ? Number(v) : null }, "Groove");
              }}>
              <option value="">straight</option>
              ${(l.measured || []).length > 0 && html`<optgroup label="Measured">${l.measured.map(n => {
                const p = gs.presets.find(x => x.name === n);
                return html`<option key=${n} value=${`p:${n}`} title=${p ? p.label : n}>${p ? short(p.label) : n}</option>`;
              })}</optgroup>`}
              ${pool.length > 0 && html`<optgroup label="Yours">${pool.map(e => html`<option key=${e.id} value=${String(e.id)}
                disabled=${!e.fits.includes(l.track)}>${e.title}</option>`)}</optgroup>`}</select>`
          : html`<label class="check" title=${!gs.groove ? "Play the groove on this track (there is none yet: a straight one is made)"
              : l.fits ? "Play the groove on this track" : "Its length does not fit the groove (its step length, a multiple of its steps)"}>
              <input type="checkbox" checked=${!gs.groove || (use.all ? l.fits : use.tracks.includes(l.track))}
                disabled=${!!gs.groove && !l.fits && !use.tracks.includes(l.track) || (!gs.groove && !!gs.blocked)}
                onChange=${e => applyTrack(gs, l.track, e.target.checked)} />
              apply</label>`}
        ${misfit && html`<span class="tag warn misfit" title=${misfitText}>doesn't fit</span>`}
      </span>
      <${FeelCell} l=${l} gs=${gs} st=${st} />
    </div>`;
}

// a track's feel: the whole track pushed (left) or laid back (right), whatever groove it plays
function FeelCell({ l, gs, st }) {
  const f = feelOf(gs, l.track);
  const off = f ? f.offset : 0;
  const draft = useSignal(null);
  const v = draft.value ?? off;
  const ms = st.tempo ? Math.round((v / RES) * (15000 / st.tempo)) : null;  // (1/64 of a sixteenth)
  const text = v === 0 ? "on time"
    : `${v < 0 ? "push" : "lay back"} ${pct(Math.abs(v))}${ms !== null ? ` · ${Math.abs(ms)} ms` : ""}`;
  return html`
    <span class="len-feel">
      <input type="range" min="-32" max="31" step="1" value=${v} style=${`accent-color:${stepColor(v)}`} aria-label=${`Push or lay back track ${l.track}`}
        title="The whole track early (left: pushed) or late (right: laid back), in 1/64 of a sixteenth; double-click: on time"
        onInput=${e => (draft.value = +e.target.value)}
        onChange=${async e => { await setFeel(l.track, { offset: +e.target.value }, "Push / lay back"); draft.value = null; }}
        onDblClick=${() => v !== 0 && setFeel(l.track, { offset: 0 }, "On time")} />
      <span class="feel-val" title="Double-click: on time"
        onDblClick=${() => v !== 0 && setFeel(l.track, { offset: 0 }, "On time")}>${text}</span>
    </span>`;
}

// ---------------------------------------------------------------- the groove's steps
function GrooveEditor({ st, gs }) {
  const pool = gs.pool || [];
  if (pooled(gs) && !pool.some(e => e.id === poolSel.value)) poolSel.value = pool.length ? pool[0].id : null;
  const entry = pooled(gs) ? pool.find(e => e.id === poolSel.value) || null : null;
  const tgt = entry ? entry.id : null;
  const T = tgt === null ? {} : { pool: tgt };
  const g = pooled(gs) ? entry && entry.groove : gs.groove;
  const grid = pooled(gs) ? entry && entry.grid : gs.grid;
  const editable = pooled(gs) ? !!entry : !gs.blocked;
  const presetName = pooled(gs) ? entry && entry.preset : gs.preset;
  const users = entry ? Object.entries(gs.assign || {}).filter(([, i]) => i === entry.id).map(([t]) => Number(t)) : [];
  const select = id => { draft.value = null; poolSel.value = id; };
  const steps = grid ? grid.steps : g ? g.values.length : 16;
  // no groove yet (or after Reset): an empty one of 2 steps (it fits every even length; "Steps" makes it longer)
  const server = g ? g.values : new Array(steps % 2 === 0 ? 2 : steps).fill(0);
  const draft = useSignal(null);  // what is set here and not yet on the device
  if (draft.value && (same(draft.value, server) || draft.value.length === 0)) draft.value = null;  // (the device has it now)
  const values = draft.value || server;
  const n = values.length;
  const reach = Math.round(range.value * RES / 100);
  const lo = -reach, hi = Math.min(reach, RES / 2 - 1);
  const divisors = Array.from({ length: Math.min(steps, 64) }, (_, i) => i + 1).filter(k => k >= 2 && steps % k === 0);

  // the exact value of a step that was not moved here (Ostinato keeps grooves exactly; the sliders are a 1/64 grid)
  const exact = g && g.percents ? g.percents : null;
  const exactAt = (i, v) => (exact && server.length && v === server[i % server.length] ? exact[i % server.length] : null);
  const send = async next => {
    draft.value = next;
    const percents = next.map((v, i) => exactAt(i, v) ?? (v * 100) / RES);
    await act("/api/ui/groove", { percents, ...T }, "Groove");
    if (draft.value === next) draft.value = null;  // (the device's answer is shown from now on)
  };
  const setStep = (i, v) => send(values.map((x, k) => (k === i ? v : x)));
  const show = (i, v) => (draft.value = values.map((x, k) => (k === i ? v : x)));
  const setLength = len => len !== n && send(Array.from({ length: len }, (_, i) => values[i % n]));  // (longer: repeats)

  // the steps where some track has notes (folded onto the groove's length; a pool's groove: the tracks that play it)
  const notes = new Set();
  for (const t of st.tracks) {
    if (pooled(gs) && !users.includes(t.track) || stoppedTrack(st, t.track)) continue;
    const d = trackData.value[t.track];
    for (const e of (d && d.events) || []) if (e.step != null && e.notes.length && !e.muted) notes.add(e.step % n);
  }
  const d1 = trackData.value[st.tracks[0].track];
  const perBeat = d1 && d1.meter && grid ? Math.max(1, Math.round(d1.meter.beat / grid.step)) : 4;
  const off = !pooled(gs) && g && g.step && grid && g.step !== grid.step;
  const mine = gs.presets.find(p => p.user && p.name === presetName);  // (a preset of the user's: can be deleted)
  const shipped = gs.presets.filter(p => !p.user), yours = gs.presets.filter(p => p.user);
  const option = p => html`<option key=${p.name} value=${p.name} disabled=${!pooled(gs) && !p.fits}
    title=${`${p.description}. ${p.source}`}>${`${p.label} (${p.compat})`}</option>`;

  const add = async name => {
    const r = await act("/api/ui/groove", { pool_add: name }, name ? "Add preset" : "Add groove");
    if (r && r.pool != null) poolSel.value = r.pool;
  };

  if (pooled(gs) && !entry) {
    return html`
      <div class="card groove">
        <div class="row"><strong>Your grooves</strong>
          <${PoolAdd} gs=${gs} option=${option} shipped=${shipped} yours=${yours} add=${add} /></div>
        <p class="notes">Each track above can play a measured groove as it is. For one of your own, add an empty groove
          (or a copy of a preset) and shape it with the sliders; the tracks then find it under "Yours".</p>
      </div>`;
  }
  return html`
    <div class="card groove ${editable ? "" : "locked"}">
      ${pooled(gs) && html`<div class="row pool-row">
        <strong>Your grooves</strong>
        <div class="pool-tags" role="group" aria-label="Your grooves">
          ${pool.map(e => html`<button key=${e.id} class="pool-tag" aria-pressed=${String(e.id === tgt)}
            title=${`${e.title}: edit it below (every track that plays it changes with it)`}
            onClick=${() => select(e.id)}>${e.title}</button>`)}
        </div>
        <${PoolAdd} gs=${gs} option=${option} shipped=${shipped} yours=${yours} add=${add} />
      </div>`}
      <div class="row">
        <strong>${pooled(gs) ? entry.title : "Groove"}</strong>
        <span class="tag">${g ? `${g.values.length} steps` : "straight"}</span>
        ${!pooled(gs) && html`<label class="mix">Preset
          <select value=${presetName || ""} disabled=${!editable}
            title="A feel measured in recordings (GROOVES.md); greyed out: it does not go onto the tracks' steps"
            onChange=${e => act("/api/ui/groove", e.target.value ? { preset: e.target.value } : { custom: true },
              e.target.value ? "Preset" : "Custom")}>
            <option value="" disabled=${!g}>${g ? "Custom" : "Choose…"}</option>
            <optgroup label="Measured">${shipped.map(option)}</optgroup>
            ${yours.length > 0 && html`<optgroup label="Yours">${yours.map(option)}</optgroup>`}
          </select></label>`}

        <label class="mix">Steps
          <select value=${n} disabled=${!editable} onChange=${e => setLength(Number(e.target.value))}
            title=${pooled(gs) ? `The groove's length: it divides the length of every track that plays it (up to ${steps} steps)`
              : `The groove's length: it divides every track's length (up to ${steps} steps), so it repeats evenly on each`}>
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
        ${pooled(gs) && html`<button class="ghost" title=${`Remove ${entry.title} from your grooves (its tracks play straight)`}
          onClick=${() => window.confirm(`Remove "${entry.title}"?`)
            && act("/api/ui/groove", { pool_remove: entry.id }, "Remove groove")}>Remove</button>`}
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
      ${!editable && html`<p class="notes">The steps can be changed while every track has the same step length: make
        them equal above.</p>`}
      ${editable && off && html`<p class="notes">This groove was made for steps of ${g.step} beats; the tracks now have
        ${grid.name} steps. Moving a slider makes it a groove for ${grid.name}.</p>`}
      <div class="groove-grid">
        ${values.map((v, i) => html`
          <div key=${i} class="groove-step ${i % perBeat === 0 ? "beat" : ""} ${notes.has(i) ? "has" : ""}">
            <span class="groove-pct" style=${v ? `color:${stepColor(v)}` : ""} title=${editable ? "Double-click: 0" : ""}
              onDblClick=${() => editable && v !== 0 && setStep(i, 0)}>${pctExact(exactAt(i, v), v)}</span>
            <input type="range" min=${lo} max=${hi} step="1" value=${Math.max(lo, Math.min(hi, v))} disabled=${!editable}
              style=${`accent-color:${stepColor(v)}`}
              aria-label=${`Groove step ${i + 1}: ${pct(v)}`}
              onInput=${e => show(i, +e.target.value)} onChange=${e => setStep(i, +e.target.value)} />
            <span class="groove-num">${i + 1}</span>
          </div>`)}
      </div>
    </div>`;
}

// per-track grooves: a preset (measured or the user's) or an empty groove into the pool
function PoolAdd({ option, shipped, yours, add }) {
  return html`<label class="mix">Add
    <select value="" title="A groove of yours: an empty one (straight, 2 steps), or a copy of a preset to change"
      onChange=${e => { const v = e.target.value; e.target.value = ""; if (v !== "") add(v === "-" ? "" : v); }}>
      <option value="" disabled>Choose…</option>
      <option value="-">Empty groove</option>
      ${yours.length > 0 && html`<optgroup label="Your presets">${yours.map(option)}</optgroup>`}
      <optgroup label="Copy of a measured one">${shipped.map(option)}</optgroup>
    </select></label>`;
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
    </div>`;
}
