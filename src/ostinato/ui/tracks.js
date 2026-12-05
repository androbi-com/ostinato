// The Tracks tab: a card per track with its sound, mix, notes (piano roll or staff), algorithms and generative mode.
import { useEffect, useLayoutEffect, useRef, useState } from "preact/hooks";
import { signal, useSignal } from "@preact/signals";
import { api, toast } from "./api.js";
import { clone, fields, getPath, setPath, showIf } from "./form.js";
import { NumberField, html } from "./html.js";
import { drawRoll } from "./roll.js";
import {
  act, algoChoice, can, collapsed, controlChoice, isVirtual, keepOptions, lastOptions, notesVersion, optionsOpen, released,
  rememberOptions, setKey, state, toggleTrack, trackData, views,
} from "./store.js";

// the cards, or why there are none
export function Tracks() {
  const st = state.value;
  if (!st) return null;
  if (!st.tracks.length) {
    return html`
      <div class="notice">
        <p>${
          st.status.connected ? "The device is still being read."
          : isVirtual(st) ? "The virtual device stopped. Restart starts it again; its patterns are kept."
          : released(st) ? "The device is released. Reconnect takes it back (e.g. after its own editor)."
          : "No device detected yet. Plug it in by USB; the device server looks for it every few seconds."}</p>
        ${!st.status.connected && !isVirtual(st) && html`
          <p>No device at hand? The virtual device plays any number of tracks (up to 1024 steps each) on this computer with
            General MIDI sounds.</p>
          <button class="primary" onClick=${() => act("/api/ui/virtual", {}, "Virtual device")}>Use the virtual device</button>`}
      </div>`;
  }
  return html`
    ${st.project && html`<${ProjectBar} project=${st.project} />`}
    ${st.keys && st.tracks.some(t => t.kind !== "drums") && html`<${SharedKey} keys=${st.keys} />`}
    ${st.tracks.map(t => html`<${TrackCard} key=${t.track} t=${t} st=${st} />`)}
    <${AddTrack} st=${st} />`;
}

// ---------------------------------------------------------------- adding and removing tracks
const MAX_TRACKS = 256;

function AddTrack({ st }) {
  const full = st.tracks.length >= MAX_TRACKS;
  const add = kind => projectOp("add_track", { kind }, "Add track");
  return html`
    <div class="add-track">
      <button class="ghost" disabled=${full} title="An empty melodic track at the end (a piano to start with)"
        onClick=${() => add("melodic")}>+ Melodic track</button>
      <button class="ghost" disabled=${full} title="An empty drum track at the end (the standard kit)"
        onClick=${() => add("drums")}>+ Drum track</button>
      <span class="hint">${st.tracks.length} of ${MAX_TRACKS} tracks</span>
    </div>`;
}

// what this page keeps per track number (folded, view, algorithm), renumbered: where(old) -> new, or null (gone)
const PER_TRACK = () => [views, algoChoice, controlChoice, collapsed, optionsOpen, lastOptions];
function remap(sig, where) {
  const next = {};
  for (const [k, v] of Object.entries(sig.value)) {
    const n = where(Number(k));
    if (n != null) next[n] = v;
  }
  sig.value = next;
}
function remapAll(where) {
  for (const sig of PER_TRACK()) remap(sig, where);
  try { localStorage.setItem("ostinato.collapsed", JSON.stringify(collapsed.value)); } catch (e) { /* (not kept) */ }
  keepOptions();
}

async function removeTrack(t) {
  if (!confirm(`Remove track ${t.track} (${t.kind})? Its notes, sound and mix go; the tracks after it move up one. ` +
               "Undo does not bring it back.")) return;
  const r = await projectOp("remove_track", { track: t.track }, "Remove track");
  if (r) remapAll(n => n === t.track ? null : n > t.track ? n - 1 : n);
}

// one place up or down: it swaps places with its neighbour, with all that is its own
async function moveTrack(t, to) {
  const r = await projectOp("move_track", { track: t.track, to }, "Move track");
  if (r) {
    remapAll(n => n === t.track ? to : n === to ? t.track : n);
    requestAnimationFrame(() => document.getElementById(`track-${to}`)?.scrollIntoView({ block: "nearest" }));
  }
}

// ---------------------------------------------------------------- the project and its sequence
// A project (a folder) holds sequences; the tracks show and play its current sequence. Switching saves changes.
const projectOp = (op, body, label) => act(`/api/ui/project/${op}`, body, label);

// ask for a name: null when cancelled, "" when left empty
function askName(text, value = "") {
  const n = prompt(text, value);
  return n === null ? null : n.trim();
}

function ProjectBar({ project }) {
  const [cur, , commit] = usePending(project.sequence || "", v => projectOp("open_sequence", { name: v }, "Sequence"));
  const seqAt = project.sequences.indexOf(project.sequence);  // (its place: ← / → move it)
  const others = project.projects.filter(n => n !== project.name);
  const newProject = () => {
    const n = askName("Name of the new project (empty: a name is chosen)");
    if (n !== null) projectOp("new", { name: n }, "New project");
  };
  const open = e => {
    const n = e.target.value;
    e.target.value = "";
    if (n) projectOp("open", { name: n }, "Open project");
  };
  // the sequence menu: one choice, then back to its title
  const seqAction = e => {
    const a = e.target.value, name = project.sequence;
    e.target.value = "";
    if (a === "new") {
      const n = askName("Name of the new sequence (empty: a name is chosen)");
      if (n !== null) projectOp("new_sequence", { name: n }, "New sequence");
    } else if (a === "rename") {
      const n = askName(`Rename "${name}" to`, name);
      if (n) projectOp("rename", { name, new: n }, "Rename");
    } else if (a === "duplicate") {
      const n = askName(`Save "${name}" as a new sequence named`, `${name} copy`);
      if (n) projectOp("duplicate", { new: n }, "Duplicate");
    } else if (a === "revert") {
      if (confirm(`Go back to the last saved version of "${name}"? Changes since then are lost (undo per track brings notes back).`))
        projectOp("revert", {}, "Revert");
    } else if (a === "delete") {
      if (confirm(`Delete the sequence "${name}"? Its file is removed; the next sequence opens.`))
        projectOp("delete_sequence", { name }, "Delete");
    }
  };
  return html`
    ${project.offer_folder && html`<${FolderOffer} project=${project} />`}
    <div class="shared-key project-bar">
      <span class="mix-label">Project</span>
      <strong class="project-name" title=${`${project.folder}\\${project.name}`}>${project.name}</strong>
      <button class="small" onClick=${newProject} title="An empty project with one empty sequence">New</button>
      <select class="menu" value="" aria-label="Open a project" title="Open another project of the projects folder"
        disabled=${!others.length} onChange=${open}>
        <option value="">${others.length ? "Open…" : "Open… (no other projects)"}</option>
        ${others.map(n => html`<option key=${n} value=${n}>${n}</option>`)}</select>
    </div>
    <div class="shared-key sequence-bar">
      <span class="mix-label">Sequence</span>
      <select value=${cur} aria-label="Current sequence" title="The project's sequence to edit and play here"
        onChange=${e => commit(e.target.value)}>
        ${project.sequences.map(n => html`<option key=${n} value=${n}>${n}</option>`)}</select>
      <select class="menu" value="" aria-label="Sequence actions" onChange=${seqAction}>
        <option value="">⋯</option>
        <option value="new">New</option>
        <option value="rename">Rename…</option>
        <option value="duplicate">Duplicate…</option>
        <option value="revert">Revert to saved</option>
        <option value="delete" disabled=${project.sequences.length < 2}>Delete</option></select>
      <span class="seg seq-buttons" role="group" aria-label="Start a sequence">
        ${project.sequences.slice(0, 8).map((n, i) => {
          const cued = project.cued && project.cued.name === n;
          return html`<button key=${n} class=${cued ? "cued" : ""} aria-pressed=${n === project.sequence}
            title=${`${n}${cued ? ": starts at the switch" : n === project.sequence ? ": plays" : ""} (while playing, the next sequence starts at the end of the pattern: Settings, Ostinato)`}
            onClick=${() => projectOp("open_sequence", { name: n }, "Sequence")}>${i + 1}</button>`;
        })}</span>
      ${project.sequences.length > 1 && html`<span class="move-track" role="group" aria-label="Move the current sequence">
        <button title=${`Move "${project.sequence}" one place earlier (a lower sequence button)`} aria-label="Move the sequence earlier"
          disabled=${seqAt <= 0} onClick=${() => projectOp("move_sequence", { name: project.sequence, to: seqAt }, "Move sequence")}>←</button>
        <button title=${`Move "${project.sequence}" one place later (a higher sequence button)`} aria-label="Move the sequence later"
          disabled=${seqAt < 0 || seqAt >= project.sequences.length - 1}
          onClick=${() => projectOp("move_sequence", { name: project.sequence, to: seqAt + 2 }, "Move sequence")}>→</button></span>`}
      <span class="hint">${project.cued ? `next: ${project.cued.name} in ${project.cued.in_s.toFixed(1)} s`
        : "switching saves changes"}</span>
    </div>`;
}

// the projects folder does not exist yet: offer to create it (the projects move there)
function FolderOffer({ project }) {
  const hidden = useSignal(sessionStorage.getItem("ostinato.folderOffer") === project.offer_folder);
  if (hidden.value) return null;
  return html`
    <div class="notice folder-offer">
      <span>Keep your projects in <strong>${project.offer_folder}</strong>? An Ostinato folder is created there and
        your projects move into it (now in ${project.folder}).</span>
      <button class="primary small" onClick=${() => projectOp("adopt_folder", {}, "Projects folder")}>Create folder</button>
      <button class="small ghost" onClick=${() => { sessionStorage.setItem("ostinato.folderOffer", project.offer_folder); hidden.value = true; }}>
        Not now</button>
    </div>`;
}

// ---------------------------------------------------------------- keys
// a root and a scale, as two selects; onChange(root, scale) with the one changed
function KeyFields({ keys, root, scale, label, onChange }) {
  return html`
    <select class="key-root" value=${String(root)} aria-label=${`${label}: root`} title=${`${label}: root note`}
      onChange=${e => onChange(Number(e.target.value), null)}>
      ${keys.roots.map((r, i) => html`<option key=${r} value=${String(i)}>${r}</option>`)}</select>
    <select class="key-scale" value=${scale} aria-label=${`${label}: scale`} title=${`${label}: scale (chromatic: no key)`}
      onChange=${e => onChange(null, e.target.value)}>
      ${keys.scales.map(x => html`<option key=${x} value=${x}>${x}</option>`)}</select>`;
}

// the shared key: every melodic track follows it unless it has its own
function SharedKey({ keys }) {
  const k = keys.shared;
  const [cur, , commit] = usePending(`${k.root}|${k.scale}`, v => {
    const [root, scale] = v.split("|");
    return act("/api/ui/key", { root: Number(root), scale }, "Key");
  });
  const [root, scale] = cur.split("|");
  return html`
    <div class="shared-key">
      <span class="mix-label">Key</span>
      <${KeyFields} keys=${keys} root=${root} scale=${scale} label="Shared key"
        onChange=${(r, s) => commit(`${r ?? root}|${s ?? scale}`)} />
      <span class="hint">the tracks' key, unless a track has its own: the algorithms keep to it, staffs show it</span>
    </div>`;
}

// a melodic track's key: the shared one, or its own (then its root and scale)
function TrackKey({ t, keys }) {
  const own = t.key_own;
  const post = (body, label) => act("/api/ui/key", { track: t.track, ...body }, label);
  const [mode, , commitMode] = usePending(own ? "own" : "shared", v => v === "shared"
    ? post({ shared: true }, "Shared key")
    : post({ root: keys.shared.root, scale: keys.shared.scale }, "Own key"));
  const shared = keys.shared.scale === "chromatic" ? "none" : keys.shared.name;
  const choice = (value, label, title) => html`
    <button aria-pressed=${mode === value} title=${title}
      onClick=${() => mode !== value && commitMode(value)}>${label}</button>`;
  return html`
    <span class="track-key">
      <span class="mix-label">Key</span>
      <span class="seg" role="group" aria-label=${`Key of track ${t.track}`}>
        ${choice("shared", `Shared · ${shared}`, "The shared key, set above the tracks")}
        ${choice("own", "Own", "A key of this track's own")}</span>
      ${own && mode === "own" && html`<${KeyFields} keys=${keys} root=${own.root} scale=${own.scale}
        label=${`Key of track ${t.track}`} onChange=${(r, s) => post(r !== null ? { root: r } : { scale: s }, "Key")} />`}
    </span>`;
}

// One track, in levels: its head (always: sound and view; below, its mix), and when unfolded its body: the key and
// the pattern, the algorithm with its area (options, Apply, generative mode), and the notes.
function TrackCard({ t, st }) {
  const folded = !!collapsed.value[t.track];
  const view = views.value[t.track] || "roll";
  const data = trackData.value[t.track];
  const known = data && !data.error;
  const armed = st.armed.find(a => a.track === t.track);
  const mixes = can("mixer");
  // the Steps / Staff buttons (shown on an unfolded track)
  const viewButton = (name, label) => html`
    <button aria-pressed=${view === name} onClick=${() => setKey(views, t.track, name)}>
      ${label}</button>`;
  return html`
    <article class="track ${t.kind} ${folded ? "collapsed" : ""} ${st.active_track === t.track ? "active" : ""}"
      id=${`track-${t.track}`}>
      <!-- the head: fold, number, the sound, (unfolded) the view, remove; below: the mix, key, pattern -->
      <div class="track-head">
        <button class="fold" aria-expanded=${!folded} aria-controls=${`track-body-${t.track}`}
          title=${folded ? "Show this track" : "Hide this track"} onClick=${() => toggleTrack(t.track)}>
          <svg class="tri" viewBox="0 0 12 12" width="12" height="12" aria-hidden="true">
            <path d="M1.5 3.5 L10.5 3.5 L6 9.5 Z" fill="currentColor" /></svg></button>
        <button class="track-num" aria-pressed=${st.active_track === t.track}
          title=${st.active_track === t.track ? "The active track (a MIDI controller's option knobs and buttons work on it): click to make none active"
            : "Make this the active track (a MIDI controller's option knobs and buttons work on it)"}
          onClick=${() => act(`/api/ui/track/${t.track}/active`, { active: st.active_track !== t.track }, "Active track")}>
          ${t.track}</button>
        <div class="head-line">
          ${can("sounds") && !t.sound_fixed ? html`<${SoundSelect} t=${t} />`
            : html`<span class="track-title" title=${t.sound_fixed || null}>${t.instrument || t.name}</span>`}
          <span class="tag">${t.kind}</span>
          ${armed && html`<span class="armed-chip small" title=${`Generative mode: ${spaced(armed.algorithm)} on ${armed.control}`}>
            <span class="pulse"></span>armed</span>`}
          <span class="spacer"></span>
          ${!folded && html`<div class="seg" role="group">${viewButton("roll", "Steps")}${viewButton("staff", "Staff")}</div>`}
          ${st.tracks.length > 1 && html`<span class="move-track" role="group" aria-label=${`Move track ${t.track}`}>
            <button title=${st.armed.length ? "Disarm the generative mode first" : `Move up: becomes track ${t.track - 1}`}
              aria-label=${`Move track ${t.track} up`} disabled=${t.track === 1 || st.armed.length > 0}
              onClick=${() => moveTrack(t, t.track - 1)}>↑</button>
            <button title=${st.armed.length ? "Disarm the generative mode first" : `Move down: becomes track ${t.track + 1}`}
              aria-label=${`Move track ${t.track} down`} disabled=${t.track === st.tracks.length || st.armed.length > 0}
              onClick=${() => moveTrack(t, t.track + 1)}>↓</button></span>`}
          <button class="remove-track" title=${st.tracks.length < 2 ? "A sequence has at least one track"
                : armed ? "Disarm the generative mode first" : "Remove this track"}
              aria-label=${`Remove track ${t.track}`} disabled=${st.tracks.length < 2 || st.armed.length > 0}
              onClick=${() => removeTrack(t)}>×</button>
        </div>
        <div class="head-mix">
          ${mixes && html`<${Mix} t=${t} />`}
          ${html`
            ${mixes && html`<span class="vsep"></span>`}
            ${t.kind !== "drums" && st.keys ? html`<${TrackKey} t=${t} keys=${st.keys} />`
              : t.key && html`<span class="tag key">${t.key}</span>`}
            ${known && html`<span class="track-pattern"><span class="vsep"></span><span class="mix-label">Pattern</span>
              <${Pattern} t=${t} st=${st} data=${data} /></span>`}`}
        </div>
      </div>
      <!-- the body: the algorithm, the notes -->
      <div class="track-body" id=${`track-body-${t.track}`}>
        ${can("writer") ? html`<${Algorithms} t=${t} st=${st} data=${data} armed=${armed} />`
          : !can("mixer") && html`<div class="track-line"><span class="empty">This device cannot be written to.</span></div>`}
        ${!folded && (view === "staff" ? html`<${Staff} track=${t.track} />` : html`<${Roll} data=${data} />`)}
      </div>
    </article>`;
}

// The pattern's length (steps, step length) where the device can be written to, and its time signature.
function Pattern({ t, st, data }) {
  const armed = st.armed.some(a => a.track === t.track);
  const set = (what, body, label) => act(`/api/ui/track/${t.track}/${what}`, body, label);
  const [steps, , commitSteps] = usePending(data.grid ? data.grid.steps : 0, v => set("length", { steps: v }, "Steps"));
  const [div, , commitDiv] = usePending(data.grid ? data.grid.name : "", v => set("length", { div: v }, "Step length"));
  const [sig, , commitSig] = usePending(data.signature, v => set("signature", { signature: v }, "Time signature"));
  const lim = data.limits;
  // a number in the range is sent; anything else is put back
  const onSteps = v => {
    if (!Number.isInteger(v) || v < 1 || (lim.max_steps && v > lim.max_steps)) return false;
    commitSteps(v);
  };
  const divs = lim ? (lim.grids.includes(div) ? lim.grids : [div, ...lim.grids]) : [];
  return html`
    <!-- the length -->
    ${!data.grid ? html`<span class="tag">${data.length} beats</span>`
      : !can("writer") || !lim ? html`<span class="tag">${`${data.grid.steps} × ${data.grid.name}`}</span>`
      : html`<span class="pattern">
          <${NumberField} inputmode="numeric" min="1" max=${lim.max_steps} step="1" value=${steps} disabled=${armed}
            aria-label=${`Steps of track ${t.track}`} title="Steps in the pattern (shorter: the notes past the end go; Undo brings them back)"
            onCommit=${onSteps} />
          <span>×</span>
          <select value=${div} disabled=${armed} aria-label=${`Step length of track ${t.track}`}
            title="Step length (the notes stay on their steps)"
            onChange=${e => commitDiv(e.target.value)}>
            ${divs.map(x => html`<option key=${x} value=${x}>${x}</option>`)}</select></span>`}
    <!-- the time signature -->
    ${data.meter && html`
      <select class="signature" value=${sig} aria-label=${`Time signature of track ${t.track}`}
        title="Time signature: bars of the staff and the steps (the notes do not change). auto: by the length; 6/8 is never guessed"
        onChange=${e => commitSig(e.target.value)}>
        <option value="auto">${sig === "auto" ? `auto (${data.meter.name})` : "auto"}</option>
        ${st.signatures.map(x => html`<option key=${x} value=${x}>${x}</option>`)}</select>`}`;
}

// What the user just set, shown until the server's answer is in: a poll meanwhile must not put the old value back.
// -> [the value to show, show this value, send it]
function usePending(value, send) {
  const pending = useSignal(undefined);
  const show = v => (pending.value = v);
  // show it now, send it, then follow the device again
  const commit = async v => {
    pending.value = v;
    await send(v);
    if (pending.value === v) pending.value = undefined;  // (else: changed again meanwhile)
  };
  return [pending.value === undefined ? value : pending.value, show, commit];
}

// ---------------------------------------------------------------- the notes
// the piano roll, drawn again only when the notes or the width change
function Roll({ data }) {
  const box = useRef(null);
  const [width, setWidth] = useState(0);
  useLayoutEffect(() => {  // (the roll fits the card's width)
    const measure = () => box.current && setWidth(Math.round(box.current.clientWidth));
    const ob = new ResizeObserver(measure);
    ob.observe(box.current);
    measure();
    return () => ob.disconnect();
  }, []);
  // draw it, or clear it when there is nothing to draw
  const drawn = !!(data && !data.error && data.events.length);
  useLayoutEffect(() => {
    if (!drawn) box.current.replaceChildren();
    else if (width) box.current.replaceChildren(drawRoll(data, width - 32));  // (the padding)
  }, [data, width, drawn]);
  // what to say instead of a roll
  const text = !data ? "" : data.error ? data.error : drawn ? "" : "No notes in the pattern.";
  return html`<div class="roll" ref=${box}></div>${text && html`<div class="empty">${text}</div>`}`;
}

// The staff, an image drawn by the server; the old one stays until the new one is there.
function Staff({ track }) {
  const box = useRef(null);
  const [note, setNote] = useState("drawing…");
  const src = `/api/ui/track/${track}/staff.svg?v=${notesVersion.value}`;
  useEffect(() => {
    let current = true;
    const img = new Image();
    img.alt = `Track ${track} as notation`;
    img.onload = () => { if (current) { box.current.replaceChildren(img); setNote(""); } };
    img.onerror = () => { if (current) { box.current.replaceChildren(); setNote("Could not draw the staff."); } };
    img.src = src;
    return () => { current = false; };
  }, [src]);
  return html`<div class="staff"><div ref=${box}></div>${note && html`<div class="loading">${note}</div>`}</div>`;
}

// ---------------------------------------------------------------- the sound
// The sounds a track can take (presets grouped by engine; kits on the drum track): fetched once per device and kind
// of track.
const sounds = signal({});
const asked = {};

// the sounds for this kind of track ([] until they are there; asked for once)
function loadSounds(t) {
  const kind = `${state.value.status.backend} ${t.kind === "drums" ? "drums" : "synth"}`;
  asked[kind] ||= api(`/api/ui/track/${t.track}/sounds`)
    .then(r => setKey(sounds, kind, r.sounds)).catch(() => { delete asked[kind]; });
  return sounds.value[kind] || [];
}

// the sound menu, grouped, with the track's sound chosen
function SoundSelect({ t }) {
  const [shown, , commit] = usePending(null, v => {
    const [group, name] = JSON.parse(v);
    return act(`/api/ui/track/${t.track}/sound`, { name, group }, "Sound");
  });
  const cur = t.instrument || "";
  // sort the sounds into their groups, and find the one the track has
  const groups = {};
  let found = "";
  for (const x of loadSounds(t)) {
    const value = JSON.stringify([x.group, x.name]);
    (groups[x.group] ||= []).push({ value, name: x.name });
    if (!found && (cur === `${x.group} ${x.name}` || cur === x.name || (x.group === "KIT" && cur.endsWith(` ${x.name}`)))) found = value;
  }
  return html`
    <select class="track-title sound" aria-label=${`Sound of track ${t.track}`} title="Choose this track's sound"
      value=${shown ?? found} onChange=${e => e.target.value && commit(e.target.value)}>
      ${!found && html`<option value="">${cur || t.name}</option>`}
      ${Object.entries(groups).map(([g, list]) => html`
        <optgroup key=${g} label=${g}>${list.map(x => html`<option key=${x.value} value=${x.value}>${x.name}</option>`)}</optgroup>`)}
    </select>`;
}

// ---------------------------------------------------------------- the mixer
// a level as text: dB where the device has a dB scale, else the number
function levelText(m, v) {
  if (m.db_zero == null || !m.db_step) return String(v);
  return v <= m.min ? "OFF" : `${((v - m.db_zero) * m.db_step).toFixed(1)}dB`;
}

// a pan as text: C, L30, R50
function panText(m, v) {
  const pct = Math.round((v * 100) / Math.max(Math.abs(m.min), Math.abs(m.max)));
  return pct === 0 ? "C" : pct < 0 ? `L${-pct}` : `R${pct}`;
}

// a slider on the device's own scale; it is sent when let go (not while dragging)
// (inactive: not used now, e.g. left to an external instrument's mixer: shown, not changeable)
function MixSlider({ t, what, label, text }) {
  const m = t[what];
  const [value, show, commit] = usePending(m.value, v => act(`/api/ui/track/${t.track}/mix`, { [what]: v }, label));
  const letGo = e => { if (+e.target.value === m.value) show(undefined); };  // (back where it was: nothing is sent)
  if (m.inactive) return html`
    <label class="mix ${what} inactive" title=${`${label}: ${m.inactive}`}><span class="mix-label">${label}</span>
      <input type="range" min=${m.min} max=${m.max} step="1" value=${m.value} disabled
        aria-label=${`${label} of track ${t.track} (${m.inactive})`} />
      <span class="mix-value">—</span></label>`;
  return html`
    <label class="mix ${what}"><span class="mix-label">${label}</span>
      <input type="range" min=${m.min} max=${m.max} step="1" value=${value}
        aria-label=${`${label} of track ${t.track}`}
        title=${`${label}: ${m.text}` + (what === "pan" ? " (double-click: center)" : "")}
        onInput=${e => show(+e.target.value)} onChange=${e => commit(+e.target.value)}
        onPointerUp=${letGo} onBlur=${letGo}
        onDblClick=${() => what === "pan" && commit(0)} />
      <span class="mix-value">${text(m, value)}</span></label>`;
}

// ---------------------------------------------------------------- the actions
// melodic_swapper -> melodic swapper
const spaced = name => name.replace(/_/g, " ");

// the mix, under the sound: solo (S, where the device has it; only the soloed tracks sound, the others' mutes stay),
// mute (M, orange while muted), level, pan
function Mix({ t }) {
  const post = (body, label) => act(`/api/ui/track/${t.track}/mute`, body, label);
  return html`
    ${t.solo != null && html`<button class="mute solo ${t.solo ? "on" : ""}" aria-pressed=${!!t.solo}
      aria-label=${`${t.solo ? "Unsolo" : "Solo"} track ${t.track}`}
      title=${t.solo ? "Take the solo back" : "Solo: only this track (and other soloed ones) sounds; unmutes it if muted"}
      onClick=${() => act(`/api/ui/track/${t.track}/solo`, { solo: !t.solo }, t.solo ? "Unsolo" : "Solo")}>S</button>`}
    <button class="mute ${t.muted ? "on" : ""}" aria-pressed=${!!t.muted}
      aria-label=${`${t.muted ? "Unmute" : "Mute"} track ${t.track}`} title=${`${t.muted ? "Unmute" : "Mute"} this track`}
      onClick=${() => post({ muted: !t.muted }, t.muted ? "Unmute" : "Mute")}>M</button>
    ${t.level && html`<${MixSlider} t=${t} what="level" label="Level" text=${levelText} />`}
    ${t.pan && html`<${MixSlider} t=${t} what="pan" label="Pan" text=${panText} />`}`;
}

// the algorithm chosen for a track: kept on the server (a controller changes it too); one chosen here just now
// (algoChoice) until the server has it
function chosenAlgo(t, st) {
  const algos = st.algorithms.filter(a => a.kinds.includes(t.kind));
  const server = t.selection && t.selection.algorithm;
  const pending = algoChoice.value[t.track];
  return algos.find(a => a.name === (pending || server)) || algos[0];
}
function chooseAlgo(t, name) {
  setKey(algoChoice, t.track, name);
  setKey(optionsOpen, t.track, true);
  api(`/api/ui/track/${t.track}/selection`, "POST", { algorithm: name })
    .catch(e => toast(e.message, true))
    .finally(() => setTimeout(() => setKey(algoChoice, t.track, undefined), 1500));  // (the poll has it by then)
}

// The algorithm line: its triangle opens the one area below it, the list (those that create a sequence, those that
// vary it) chooses what the area shows; then Undo and Clear. Choosing another algorithm opens the area too.
function Algorithms({ t, st, data, armed }) {
  const post = (what, body, label) => act(`/api/ui/track/${t.track}/${what}`, body, label);
  const algos = st.algorithms.filter(a => a.kinds.includes(t.kind));
  const algo = chosenAlgo(t, st);
  const open = !!algo && !!optionsOpen.value[t.track];
  const group = (label, list) => list.length > 0 && html`
    <optgroup label=${label}>${list.map(x => html`<option key=${x.name} value=${x.name} title=${x.description}>
      ${spaced(x.name)}</option>`)}</optgroup>`;
  const edits = html`
    <button class="ghost small" disabled=${!t.undo} title="Undo the last write to this track"
      onClick=${() => post("undo", {}, "Undo")}>${t.undo ? `Undo (${t.undo})` : "Undo"}</button>
    <button class="ghost small" disabled=${!!armed} title="Remove all notes of this track (Undo brings them back)"
      onClick=${() => confirm(`Clear all notes of track ${t.track}?`) && post("clear", {}, "Clear")}>Clear</button>`;
  if (!algo) return html`<div class="track-line"><span class="spacer"></span>${edits}</div>`;
  return html`
    <div class="track-line algo-line">
      <button class="fold" aria-expanded=${open} aria-controls=${`algo-area-${t.track}`}
        title=${open ? "Hide the algorithm" : "Show the algorithm: its options, Apply"}
        onClick=${() => setKey(optionsOpen, t.track, !open)}>
        <svg class="tri" viewBox="0 0 12 12" width="12" height="12" aria-hidden="true">
          <path d="M1.5 3.5 L10.5 3.5 L6 9.5 Z" fill="currentColor" /></svg></button>
      <select class="algo" aria-label=${`Algorithm of track ${t.track}`} value=${algo.name}
        onChange=${e => chooseAlgo(t, e.target.value)}>
        ${group("Create (replaces the notes)", algos.filter(a => a.initializes))}
        ${group("Vary (changes the notes)", algos.filter(a => !a.initializes))}
      </select>
      <span class="algo-desc" title=${algo.description}>${algo.description}</span>
      ${edits}
    </div>
    ${open && html`<${GenOptions} key=${algo.name} t=${t} st=${st} algo=${algo} data=${data} armed=${armed} post=${post} />`}`;
}

// The algorithm's area: the few options it asks for (the rest are in the Settings tab), as it last ran on this
// track, else as set in the Settings tab. Apply runs it (the area stays: change, apply again); Save as default
// puts them in the Settings tab. An algorithm with a plan says what a run would do as the options change, and when
// the pattern's length does not suit it, offers the lengths that would (the length and the notes: one undo). Last,
// generative mode where the device has controls: a control drives this algorithm (or what is armed, and its state).
function GenOptions({ t, st, algo, data, armed, post }) {
  const box = useRef(null);
  const draft = useRef(null);
  const [setup, setSetup] = useState(null);
  const [error, setError] = useState("");
  const [plan, setPlan] = useState(null);
  const [edits, setEdits] = useState(0);  // (the form changed: ask for the plan again)
  const [rev, setRev] = useState(0);  // (the options changed elsewhere, e.g. a controller's knob: the form again)
  const touched = useRef(0);  // (when the form was last changed here)
  const sel = t.selection && t.selection.algorithm === algo.name ? t.selection.options || {} : null;
  const sid = encodeURIComponent(`generators:${algo.name}`);
  useEffect(() => {
    let live = true;
    api(`/api/ui/setups/${sid}`).then(su => live && setSetup(su)).catch(e => live && setError(e.message));
    return () => { live = false; };
  }, [sid]);
  // the form, with the last options on this track over the setup's values
  useLayoutEffect(() => {
    if (!setup) return;
    const d = clone(setup.values);
    const last = sel && Object.keys(sel).length ? sel : (lastOptions.value[t.track] || {})[algo.name] || {};
    for (const p of algo.asks) if (getPath(last, p) !== undefined) setPath(d, p, clone(getPath(last, p)));
    draft.current = d;
    if (!algo.asks.length || !box.current) { setEdits(n => n + 1); return; }  // (no options: only the plan)
    const ui = { ...(setup.schema._ui || {}), ownTrack: t.track };  // (its own track: not a choice of "#track")
    const el = box.current;
    el.replaceChildren(...fields(setup.schema, d, "", ui, { only: algo.asks, help: false, drag: true }));
    showIf(el, d, ui);
    // a change: the fields that depend on it, and the plan again (typing: after a pause)
    let timer = 0;
    const changed = e => {
      showIf(el, d, ui);
      touched.current = Date.now();
      clearTimeout(timer);
      timer = setTimeout(() => {
        setEdits(n => n + 1);
        api(`/api/ui/track/${t.track}/selection`, "POST", { algorithm: algo.name, options: chosen() })
          .catch(e => toast(e.message, true));  // (kept on the server: a controller turns from there)
      }, e.type === "input" ? 400 : 0);
    };
    el.addEventListener("change", changed);
    el.addEventListener("input", changed);
    setEdits(n => n + 1);
    return () => { clearTimeout(timer); el.removeEventListener("change", changed); el.removeEventListener("input", changed); };
  }, [setup, rev]);
  // options changed elsewhere (a controller): the form again, unless it is being changed here
  useEffect(() => {
    if (!sel || !draft.current || Date.now() - touched.current < 2500) return;
    const differs = algo.asks.some(p => getPath(sel, p) !== undefined
      && JSON.stringify(getPath(sel, p)) !== JSON.stringify(getPath(draft.current, p)));
    if (differs) setRev(n => n + 1);
  }, [JSON.stringify(sel)]);
  // the plan for these options, on the pattern as it is now
  const steps = data && data.grid ? data.grid.steps : null;
  useEffect(() => {
    if (!edits || !draft.current) return;
    let live = true;
    api(`/api/ui/track/${t.track}/preview`, "POST", { algorithm: algo.name, options: chosen() })
      .then(p => live && setPlan(p)).catch(e => live && setPlan({ error: e.message }));
    return () => { live = false; };
  }, [edits, steps, t.key]);
  const chosen = () => {
    const o = {};
    for (const p of algo.asks) setPath(o, p, clone(getPath(draft.current, p)));
    return o;
  };
  const asks = algo.asks.length > 0;
  const generate = steps => {
    const o = chosen();
    if (asks) rememberOptions(t.track, algo.name, o);
    act(`/api/ui/track/${t.track}/generate`, { algorithm: algo.name, options: o, ...(steps ? { steps } : {}) },
      "Apply");
  };
  const save = async () => {
    try {
      const r = await api(`/api/ui/setups/${sid}`, "PUT", { values: draft.current });
      toast(`${spaced(algo.name)}: saved as the default` + (r.notes.length ? ` (notes: ${r.notes.join("; ")})` : ""));
    } catch (e) { toast(`Not saved: ${e.message}`, true); }
  };
  const blocked = !!(plan && plan.error);
  const misfit = plan && plan.fits === false;
  return html`
    <div class="gen-options" id=${`algo-area-${t.track}`} role="group" aria-label=${`Options of ${spaced(algo.name)}`}>
      ${error ? html`<div class="notice">${error}</div>`
        : asks ? html`<div class="gen-fields" ref=${box}>${!setup && "loading…"}</div>`
        : html`<div class="gen-none hint">No options before a run.</div>`}
      ${plan && (plan.error ? html`<div class="gen-plan error" role="alert">${plan.error}</div>`
        : plan.text && html`<div class="gen-plan ${misfit ? "misfit" : ""}">${plan.text}</div>`)}
      ${misfit && plan.lengths && plan.lengths.length > 0 && html`
        <div class="gen-lengths"><span class="hint">Change the length and apply:</span>
          ${plan.lengths.map(x => html`<button key=${x.steps} class="ghost" onClick=${() => generate(x.steps)}
            title=${`Make the pattern ${x.steps} steps long, then apply (one Undo reverts both)`}>${x.text}</button>`)}
        </div>`}
      <div class="gen-foot">
        <button class="primary" disabled=${!setup || blocked || !!armed} onClick=${() => generate()}
          title=${armed ? "Disarm the generative mode first"
            : algo.initializes ? "Replace the notes with generated ones" : "Run the algorithm once on the notes"}>
          ${misfit ? `Apply at ${steps} steps` : "Apply"}</button>
        ${asks && html`<button class="ghost" disabled=${!setup} onClick=${save}
          title="Keep these choices in the Settings tab (also for generative mode)">Save as default</button>`}
        <span class="hint">more settings: Settings tab → Algorithms</span>
        ${can("controls") && html`<span class="spacer"></span>
          ${armed ? html`<${Armed} armed=${armed} post=${post} />`
                  : html`<${Arm} t=${t} st=${st} algo=${algo.name} post=${post} />`}`}
      </div>
    </div>`;
}

// generative mode: not armed
function Arm({ t, st, algo, post }) {
  const ctrls = st.controls;
  // the control chosen here, else the first knob
  const preferred = ctrls.find(c => c.name === controlChoice.value[t.track]) || ctrls.find(c => c.kind === "encoder") || ctrls[0];
  const control = (preferred || {}).name;
  return html`
    <div class="group">
      <span class="hint">Drive from</span>
      <select aria-label="Control" value=${control} onChange=${e => setKey(controlChoice, t.track, e.target.value)}>
        ${ctrls.map(c => html`<option key=${c.name} value=${c.name} title=${c.description}>${`${c.name} (${c.kind})`}</option>`)}
      </select>
      <button class="ghost" title="Generative mode: the control drives the algorithm on the device"
        onClick=${() => post("arm", { algorithm: algo, control }, "Arm")}>Arm</button>
    </div>`;
}

// generative mode: armed
function Armed({ armed, post }) {
  // how to use the control, and what the last run changed
  const how = armed.kind === "encoder" ? "turn it clockwise to vary, back to undo" : "each press runs once";
  const last = armed.last && armed.last.length ? ` · last: ${armed.last.join("; ")}` : "";
  return html`
    <span class="armed-chip"><span class="pulse"></span>${`${spaced(armed.algorithm)} on ${armed.control}`}</span>
    <button class="small" title="Stop; keep the pattern as it is" onClick=${() => post("disarm", {}, "Disarm")}>Disarm</button>
    <button class="small" title="Stop and bring back the pattern from before arming"
      onClick=${() => post("disarm", { restore: true }, "Restore")}>Restore</button>
    <div class="armed-info">${`${armed.runs} run(s), ${armed.depth} undoable · ${how}${last}`}</div>`;
}
