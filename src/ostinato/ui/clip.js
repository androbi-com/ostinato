// The clip parts of the page: the Session tab's (grid.js) and the main menu's: a clip's pattern, notes (piano roll,
// staff), algorithms; a track's sound and mix; adding, moving and removing tracks; the
// project's Save as and folder offer; key fields.
import { useEffect, useLayoutEffect, useRef, useState } from "preact/hooks";
import { signal, useSignal } from "@preact/signals";
import { api, toast } from "./api.js";
import { clone, closePeek, fields, getPath, knobGrid, offIf, peekChoice, setPath } from "./form.js";
import { NumberField, html } from "./html.js";
import { drawRoll } from "./roll.js";
import {
  act, algoChoice, can, isVirtual, keepOptions, lastOptions, notesVersion, poll, projectOp, rememberOptions,
  retouched, setKey, state,
} from "./store.js";


// no tracks (yet): why, and what to do (the Session tab's): while the device is not there, the devices to choose
// from (the one of the last time may not be there now, e.g. Live not running)
export function DeviceNotice({ st }) {
  const started = isVirtual(st), devices = st.devices || [];
  const use = d => act("/api/ui/virtual", { device: d.id }, d.title);
  if (st.status.fresh) return html`
      <div class="notice">
        <p>No device is connected yet. Choose the one that plays the project (an empty one: the main menu opens
          another once a device is connected).</p>
        <div class="device-choice">
          ${devices.map(d => html`
            <button key=${d.id} class=${d.current ? "primary" : "ghost"} onClick=${() => use(d)}
              title=${d.id === "virtual" ? "General MIDI sounds on this computer, or the notes sent to an instrument of yours"
                : `${d.title} plays the project with its own tracks and instruments; nothing is written there before you confirm it`}>
              ${d.id === "virtual" ? "Use the virtual device" : `Connect ${d.title}…`}</button>`)}
        </div>
      </div>`;
  return html`
      <div class="notice">
        <p>${
          st.status.connected ? "The device is still being read."
          : started ? `${st.backend || "The device"} is not ready (${st.status.sync || "stopped"}). The patterns are kept.`
          : "The device is closed; its patterns are kept."}</p>
        ${!st.status.connected && html`
          <p>The device plays the project: the virtual device (General MIDI sounds on this computer, or the notes sent
            to an instrument of yours), or Ableton Live (its tracks and instruments). Choose one; it stays chosen
            (Settings, General: device).</p>
          <div class="device-choice">
            ${devices.map(d => html`
              <button class=${d.current ? "primary" : "ghost"} onClick=${() => use(d)}
                title=${d.current ? (started ? "Try again" : "Start it") : `Play on ${d.title} from now on`}>${
                d.current ? (started ? `Try ${d.title} again` : `Start ${d.title}`) : `Use ${d.title}`}</button>`)}
            ${!devices.length && html`
              <button class="primary" onClick=${() => act("/api/ui/virtual", {}, "Device")}>Start the device</button>`}
          </div>`}
      </div>`;
}


// ---------------------------------------------------------------- adding and removing tracks
export const MAX_TRACKS = 256;

// what this page keeps per track number (algorithm, options), renumbered: where(old) -> new, or null (gone)
const PER_TRACK = () => [algoChoice, lastOptions];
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
  keepOptions();
}

export async function removeTrack(t) {
  if (!confirm(`Remove track ${t.track} (${t.kind})? Its notes, sound and mix go; the tracks after it move up one. ` +
               "Undo does not bring it back.")) return;
  const r = await projectOp("remove_track", { track: t.track }, "Remove track");
  if (r) remapAll(n => n === t.track ? null : n > t.track ? n - 1 : n);
}

// one place up or down: it swaps places with its neighbour, with all that is its own
export async function moveTrack(t, to) {
  const r = await projectOp("move_track", { track: t.track, to }, "Move track");
  if (r) {
    remapAll(n => n === t.track ? to : n === to ? t.track : n);
    requestAnimationFrame(() => document.getElementById(`track-${to}`)?.scrollIntoView({ block: "nearest" }));
  }
}

// ---------------------------------------------------------------- the project and its scenes
// A project (a folder) holds tracks with clips of their own, and scenes: the grid's rows, a cell per track holding
// one of its clips or none (a clip is in one cell). Kept as it changes.



// Save as: a name, and the scenes to keep (all, to start with). The new project becomes the one in use.
export const saveAsOpen = signal(false);
export function SaveAsDialog({ project }) {
  const box = useRef(null);
  const [name, setName] = useState(`${project.name} copy`);
  const [keep, setKeep] = useState(() => new Set(project.sequences));
  const [busy, setBusy] = useState(false);
  useEffect(() => { box.current.showModal(); box.current.querySelector("input").select(); }, []);
  const close = () => { saveAsOpen.value = false; };
  const all = keep.size === project.sequences.length;
  const toggle = n => setKeep(k => { const x = new Set(k); x.has(n) ? x.delete(n) : x.add(n); return x; });
  const taken = project.projects.some(n => n.toLowerCase() === name.trim().toLowerCase());
  const save = async e => {
    e.preventDefault();
    if (!keep.size || !name.trim() || taken) return;
    setBusy(true);
    const r = await projectOp("save_as", { name: name.trim(), scenes: all ? null : project.sequences.filter(n => keep.has(n)) }, "Save as");
    setBusy(false);
    if (r) close();
  };
  return html`
    <dialog class="save-as" ref=${box} onClose=${close} onCancel=${close}>
      <form onSubmit=${save}>
        <h3>Save the project as…</h3>
        <label class="field">Name of the new project
          <input type="text" value=${name} onInput=${e => setName(e.target.value)} required /></label>
        ${taken && html`<p class="hint warn">A project of that name exists.</p>`}
        <div class="scene-pick">
          <div class="scene-pick-head"><span>Scenes to keep</span>
            <button type="button" class="small ghost" onClick=${() => setKeep(new Set(all ? [] : project.sequences))}>
              ${all ? "None" : "All"}</button></div>
          ${project.sequences.map(n => html`<label key=${n} class="check">
            <input type="checkbox" checked=${keep.has(n)} onChange=${() => toggle(n)} /> ${n}</label>`)}
        </div>
        <p class="hint">${(all ? "A copy of the whole project. " : "Only the scenes kept, with their clips; tracks with no clip in them are left out. ")
          + `The new project becomes the one in use; "${project.name}" stays as it is.`}</p>
        <div class="dialog-buttons">
          <button type="button" class="ghost" onClick=${close}>Cancel</button>
          <button type="submit" class="primary" disabled=${busy || !keep.size || !name.trim() || taken}>
            ${busy ? "Saving…" : "Save as"}</button></div>
      </form>
    </dialog>`;
}

// the projects folder does not exist yet: offer to create it (the projects move there)
export function FolderOffer({ project }) {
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
export function KeyFields({ keys, root, scale, label, onChange }) {
  return html`
    <select class="key-root" value=${String(root)} aria-label=${`${label}: root`} title=${`${label}: root note`}
      onChange=${e => onChange(Number(e.target.value), null)}>
      ${keys.roots.map((r, i) => html`<option key=${r} value=${String(i)}>${r}</option>`)}</select>
    <select class="key-scale" value=${scale} aria-label=${`${label}: scale`} title=${`${label}: scale (chromatic: no key)`}
      onChange=${e => onChange(null, e.target.value)}>
      ${keys.scales.map(x => html`<option key=${x} value=${x}>${x}</option>`)}</select>`;
}


// The pattern's length (steps, step length) where the device can be written to, and its time signature.
// clip (the grid's dialog): those of this clip ({id}), which the track need not play
export function Pattern({ t, st, data, clip }) {
  const set = (what, body, label) => act(`/api/ui/track/${t.track}/${what}`, clip ? { ...body, clip: clip.id } : body, label);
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
          <${NumberField} inputmode="numeric" min="1" max=${lim.max_steps} step="1" value=${steps}
            aria-label=${`Steps of track ${t.track}`} title="Steps in the pattern (shorter: the notes past the end go; Undo brings them back)"
            onCommit=${onSteps} />
          <span>×</span>
          <select value=${div} aria-label=${`Step length of track ${t.track}`}
            title="Step length (the notes stay on their steps)"
            onChange=${e => commitDiv(e.target.value)}>
            ${divs.map(x => html`<option key=${x} value=${x}>${x}</option>`)}</select></span>`}
    <!-- the time signature -->
    ${data.meter && html`
      <select class="signature" value=${sig} aria-label=${`Time signature of track ${t.track}`}
        title="Time signature: bars of the staff and the steps (the notes do not change). auto: by the length; 6/8 is never guessed"
        onChange=${e => commitSig(e.target.value)}>
        <option value="auto">${sig === "auto" ? `auto (${data.meter.name})` : "auto"}</option>
        ${st.signatures.map(x => html`<option key=${x} value=${x}>${x}</option>`)}</select>`}
    <!-- a drum track: its layout (which sounds, in which order) and its map (which key each sound is sent as) -->
    ${data.kind === "drums" && data.drum_layout && st.drums && html`
      <span class="vsep"></span>
      <span class="mix-label">Layout</span>
      <select class="drum-layout" value=${data.drum_layout} aria-label=${`Drum layout of track ${t.track}`}
        title="Which drum sounds the track shows and in which order (the first row at the bottom; the sequencer's sound knob goes up them)"
        onChange=${e => act(`/api/ui/track/${t.track}/drums`, { layout: e.target.value }, "Drum layout")}>
        ${st.drums.layouts.map(x => html`<option key=${x} value=${x}>${x}</option>`)}</select>
      <span class="mix-label">Map</span>
      <select class="drum-map" value=${data.drum_map} aria-label=${`Drum map of track ${t.track}`}
        title="Which key (MIDI note) of the instrument each sound is sent as: General MIDI for a General MIDI synth or Live's kits; a pad controller's; My map (Settings → Drums)"
        onChange=${e => act(`/api/ui/track/${t.track}/drums`, { map: e.target.value }, "Drum map")}>
        ${st.drums.maps.map(x => html`<option key=${x} value=${x}>${x}</option>`)}</select>`}`;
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
export function Roll({ data, band = null, onRow = null }) {
  const box = useRef(null);
  const pick = useRef(onRow);
  pick.current = onRow;
  useEffect(() => {  // (a drum row's label clicked: its sound, see roll.js)
    const el = box.current;
    const click = e => { const r = e.target.closest && e.target.closest("[data-pitch]"); if (r && pick.current) pick.current(Number(r.dataset.pitch)); };
    el.addEventListener("click", click);
    return () => el.removeEventListener("click", click);
  }, []);
  const [width, setWidth] = useState(0);
  useLayoutEffect(() => {  // (the roll fits the card's width)
    const measure = () => box.current && setWidth(Math.round(box.current.clientWidth));
    const ob = new ResizeObserver(measure);
    ob.observe(box.current);
    measure();
    return () => ob.disconnect();
  }, []);
  // draw it, or clear it when there is nothing to draw
  // (a drum track in the sequencer: its rows, even with no hits yet)
  const drawn = !!(data && !data.error && data.events && (data.events.length || (band && data.kind === "drums" && data.layout)));
  useLayoutEffect(() => {
    if (!drawn) box.current.replaceChildren();
    else if (width) box.current.replaceChildren(drawRoll(data, width - 32, band));  // (the padding)
  }, [data, width, drawn, band && band.from, band && band.to, band && band.row]);
  // what to say instead of a roll
  const text = !data ? "" : data.error ? data.error : drawn ? "" : "No notes in the pattern.";
  return html`<div class="roll" ref=${box}></div>${text && html`<div class="empty">${text}</div>`}`;
}

// The staff, an image drawn by the server; the old one stays until the new one is there.
export function Staff({ track, clip }) {
  const box = useRef(null);
  const [note, setNote] = useState("drawing…");
  const r = retouched.value;  // (its notes retouched since: drawn again)
  const again = r && r.track === track && r.clip === clip ? `.${r.version}` : "";
  const src = `/api/ui/track/${track}/staff.svg?v=${notesVersion.value}${again}${clip != null ? `&clip=${clip}` : ""}`;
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

// A long menu (e.g. Ableton Live's instruments and their presets, "Instruments / Operator / Bass") is shown a folder
// at a time: that folder's sounds, its folders (each opens it), and a way back up; a small folder is shown whole.
const LONG_MENU = 60, SMALL_GROUP = 3, SEP = " / ";

// the folders one level below a folder ("" = the top) -> how many sounds each holds, in all
function subFolders(names, sizes, at) {
  const out = new Map();
  for (const g of names) {
    if (g === at || (at && !g.startsWith(at + SEP))) continue;
    const key = (at ? at + SEP : "") + (at ? g.slice(at.length + SEP.length) : g).split(SEP)[0];
    out.set(key, (out.get(key) || 0) + sizes[g]);
  }
  return out;
}

// the sound menu, grouped, with the track's sound chosen
export function SoundSelect({ t }) {
  const [shown, , commit] = usePending(null, v => {
    const [group, name] = JSON.parse(v);
    return act(`/api/ui/track/${t.track}/sound`, { name, group }, "Sound");
  });
  const [opened, setOpened] = useState(null);  // (the folder opened from the menu; null: the track's sound's)
  const sel = useRef(null);
  const cur = t.instrument || "";
  // sort the sounds into their groups, and find the one the track has
  const groups = {};
  let found = "", foundGroup = null, count = 0;
  for (const x of loadSounds(t)) {
    const value = JSON.stringify([x.group, x.name]);
    (groups[x.group] ||= []).push({ value, name: x.name });
    count++;
    if (!found && (cur === `${x.group} ${x.name}` || cur === x.name || (x.group === "KIT" && cur.endsWith(` ${x.name}`)))) {
      found = value;
      foundGroup = x.group;
    }
  }
  const optgroup = (g, label) => html`
    <optgroup key=${g} label=${label}>${groups[g].map(x => html`<option key=${x.value} value=${x.value}>${x.name}</option>`)}</optgroup>`;
  const change = e => {
    const v = e.target.value;
    if (v.startsWith("folder:")) {  // (a folder: the menu shows it, and opens again)
      setOpened(v.slice(7));
      e.target.value = shown ?? found;
      requestAnimationFrame(() => { try { sel.current && sel.current.showPicker && sel.current.showPicker(); } catch (_) { /* (not allowed: a click opens it) */ } });
      return;
    }
    if (v) commit(v);
  };
  const names = Object.keys(groups);
  let body;
  let listed = !found;  // (the track's sound is in the menu)
  if (count <= LONG_MENU) {
    body = names.map(g => optgroup(g, g));
    listed = true;
  } else {
    const sizes = Object.fromEntries(names.map(g => [g, groups[g].length]));
    const has = f => !f || names.some(g => g === f || g.startsWith(f + SEP));
    const at = opened != null && has(opened) ? opened : (foundGroup ?? "");
    const up = at.includes(SEP) ? at.slice(0, at.lastIndexOf(SEP)) : "";
    const whole = [], folders = [];
    if (groups[at]) whole.push(at);
    for (const [f, n] of subFolders(names, sizes, at)) {
      const leaf = !names.some(g => g.startsWith(f + SEP));
      (leaf && groups[f] && n <= SMALL_GROUP ? whole : folders).push([f, n]);
    }
    const wholeNames = whole.map(x => (Array.isArray(x) ? x[0] : x));
    listed = listed || wholeNames.includes(foundGroup);
    body = html`
      ${at && html`<option value=${"folder:" + up}>◂ ${up || "All folders"}</option>`}
      ${wholeNames.map(g => optgroup(g, g))}
      ${folders.length > 0 && html`<optgroup label=${at ? `Folders in ${at}` : "Folders"}>${folders.map(([f, n]) => html`
        <option key=${"folder:" + f} value=${"folder:" + f}>${at ? f.slice(at.length + SEP.length) : f} (${n}) …</option>`)}</optgroup>`}`;
  }
  return html`
    <select ref=${sel} class="track-title sound" aria-label=${`Sound of track ${t.track}`} title="Choose this track's sound"
      value=${shown ?? found} onChange=${change}>
      ${!found && html`<option value="">${cur || t.name}</option>`}
      ${found && !listed && html`<option value=${found}>${cur}</option>`}
      ${body}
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
export function Mix({ t, sliders = true }) {  // (sliders: the level and pan, else only M S R)
  const post = (body, label) => act(`/api/ui/track/${t.track}/mute`, body, label);
  const active = state.value && state.value.active_track === t.track;
  // solo: this track only (the others' solo goes); Shift / Ctrl-click: together with the soloed ones
  const solo = e => act(`/api/ui/track/${t.track}/solo`, { solo: !t.solo, exclusive: !(e.shiftKey || e.ctrlKey || e.metaKey) },
                        t.solo ? "Unsolo" : "Solo");
  return html`
    <button class="mute ${t.muted ? "on" : ""}" aria-pressed=${!!t.muted}
      aria-label=${`${t.muted ? "Unmute" : "Mute"} track ${t.track}`} title=${`${t.muted ? "Unmute" : "Mute"} this track`}
      onClick=${() => post({ muted: !t.muted }, t.muted ? "Unmute" : "Mute")}>M</button>
    ${t.solo != null && html`<button class="mute solo ${t.solo ? "on" : ""}" aria-pressed=${!!t.solo}
      aria-label=${`${t.solo ? "Unsolo" : "Solo"} track ${t.track}`}
      title=${t.solo ? "Take the solo back" : "Solo: only this track sounds (the other solos go; Shift-click: together with them); unmutes it if muted"}
      onClick=${solo}>S</button>`}
    <button class="mute ready ${active ? "on" : ""}" aria-pressed=${active}
      aria-label=${`${active ? "Make no track active instead of" : "Make active:"} track ${t.track}`}
      title=${active ? "The active track (a controller's option knobs and actions work on it): click to make none active"
        : "Make this the active track (a controller's option knobs and actions work on it)"}
      onClick=${() => act(`/api/ui/track/${t.track}/active`, { active: !active }, "Active track")}>R</button>
    ${sliders && t.level && html`<${MixSlider} t=${t} what="level" label="Level" text=${levelText} />`}
    ${sliders && t.pan && html`<${MixSlider} t=${t} what="pan" label="Pan" text=${panText} />`}`;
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
  api(`/api/ui/track/${t.track}/selection`, "POST", { algorithm: name })
    .catch(e => toast(e.message, true))
    .finally(() => setTimeout(() => setKey(algoChoice, t.track, undefined), 1500));  // (the poll has it by then)
}

// The algorithms of the Edit view, on a clip ({id, name, undo}) the track need not play: one line with Apply, the
// algorithm (those that create a sequence, those that vary it), its options, Undo, Clear, Save as default; under it
// what a run would do
export function Algorithms({ t, st, data, clip }) {
  const post = (what, body, label) => act(`/api/ui/track/${t.track}/${what}`, { ...body, clip: clip.id }, label);
  const algos = st.algorithms.filter(a => a.kinds.includes(t.kind));
  const algo = chosenAlgo(t, st);
  const undo = clip.undo;
  const group = (label, list) => list.length > 0 && html`
    <optgroup label=${label}>${list.map(x => html`<option key=${x.name} value=${x.name} title=${x.description}>
      ${spaced(x.name)}</option>`)}</optgroup>`;
  const edits = html`
    <button class="ghost small" disabled=${!undo} title="Undo the last change to this clip"
      onClick=${() => post("undo", {}, "Undo")}>${undo ? `Undo (${undo})` : "Undo"}</button>
    <button class="ghost small" title="Remove all notes of this clip (Undo brings them back)"
      onClick=${() => confirm(`Clear all notes of ${clip.name}?`) && post("clear", {}, "Clear")}>Clear</button>`;
  if (!algo) return html`<div class="track-line"><span class="spacer"></span>${edits}</div>`;
  const selector = html`
      <select class="algo" aria-label=${`Algorithm of track ${t.track}`} value=${algo.name} title=${algo.description}
        onChange=${e => chooseAlgo(t, e.target.value)}>
        ${group("Create (replaces the notes)", algos.filter(a => a.initializes))}
        ${group("Vary (changes the notes)", algos.filter(a => !a.initializes))}
      </select>`;
  return html`<${GenOptions} key=${algo.name} t=${t} st=${st} algo=${algo} data=${data}
      post=${post} clip=${clip} selector=${selector} edits=${edits} />`;
}

// The algorithm's options: the few it asks for (the rest are in the Settings tab), as it last ran on this track,
// else as set in the Settings tab. Apply runs it (change, apply again); Save as default puts them in the Settings
// tab. An algorithm with a plan says what a run would do as the options change, and when
// the pattern's length does not suit it, offers the lengths that would (the length and the notes: one undo).
function GenOptions({ t, st, algo, data, post, clip, selector = null, edits: editButtons = null }) {
  const box = useRef(null);
  const draft = useRef(null);
  const [setup, setSetup] = useState(null);
  const [error, setError] = useState("");
  const [plan, setPlan] = useState(null);
  const [edits, setEdits] = useState(0);  // (the form changed: ask for the plan again)
  const [rev, setRev] = useState(0);  // (the options changed elsewhere, e.g. a controller's knob: the form again)
  const touched = useRef(0);  // (when the form was last changed here)
  const changedElsewhere = useRef([]);  // (the options a controller changed: the next form shows the choice's list)
  const sel = t.selection && t.selection.algorithm === algo.name ? t.selection.options || {} : null;
  const sid = encodeURIComponent(`generators:${algo.name}`);
  const [setupRev, setSetupRev] = useState(0);  // (the setup changed here, e.g. a drum preset saved: again)
  useEffect(() => {
    let live = true;
    api(`/api/ui/setups/${sid}`).then(su => live && setSetup(su)).catch(e => live && setError(e.message));
    return () => { live = false; };
  }, [sid, setupRev]);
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
    // (each option at its knob's numbered place, whatever the values: one that does not matter now is out of use)
    el.replaceChildren(...knobGrid(fields(setup.schema, d, "", ui, { only: algo.asks, help: false, drag: true }),
      algo.knobs || []));
    offIf(el, d, ui);
    // a choice changed on a controller: its list open for a moment (another option changed: that one's, or none)
    if (changedElsewhere.current.length) peekChoice(el, changedElsewhere.current[changedElsewhere.current.length - 1]);
    changedElsewhere.current = [];
    // a change: the fields that depend on it, and the plan again (typing: after a pause)
    let timer = 0;
    const changed = e => {
      closePeek();
      offIf(el, d, ui);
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
    return () => { clearTimeout(timer); closePeek(); el.removeEventListener("change", changed); el.removeEventListener("input", changed); };
  }, [setup, rev]);
  // options changed elsewhere (a controller): the form again, unless it is being changed here
  useEffect(() => {
    if (!sel || !draft.current || Date.now() - touched.current < 2500) return;
    const differs = algo.asks.filter(p => getPath(sel, p) !== undefined
      && JSON.stringify(getPath(sel, p)) !== JSON.stringify(getPath(draft.current, p)));
    if (differs.length) {
      changedElsewhere.current = differs;
      setRev(n => n + 1);
    }
  }, [JSON.stringify(sel)]);
  // the plan for these options, on the pattern as it is now
  const steps = data && data.grid ? data.grid.steps : null;
  useEffect(() => {
    if (!edits || !draft.current) return;
    let live = true;
    api(`/api/ui/track/${t.track}/preview`, "POST", { algorithm: algo.name, options: chosen(), ...(clip ? { clip: clip.id } : {}) })
      .then(p => live && setPlan(p)).catch(e => live && setPlan({ error: e.message }));
    return () => { live = false; };
  }, [edits, steps, t.key, clip && clip.id, data]);
  const chosen = () => {
    const o = {};
    for (const p of algo.asks) setPath(o, p, clone(getPath(draft.current, p)));
    return o;
  };
  const asks = algo.asks.length > 0;
  const generate = steps => {
    const o = chosen();
    if (asks) rememberOptions(t.track, algo.name, o);
    act(`/api/ui/track/${t.track}/generate`, { algorithm: algo.name, options: o, ...(steps ? { steps } : {}),
      ...(clip ? { clip: clip.id } : {}) }, "Apply");
  };
  const save = async () => {
    try {
      const r = await api(`/api/ui/setups/${sid}`, "PUT", { values: draft.current });
      toast(`${spaced(algo.name)}: saved as the default` + (r.notes.length ? ` (notes: ${r.notes.join("; ")})` : ""));
    } catch (e) { toast(`Not saved: ${e.message}`, true); }
  };
  // drum beat's presets: the clip's beat kept as one (a name taken: replace it, once confirmed), or the one chosen
  // deleted; then the form again, on the preset saved (after a delete: the default)
  const presets = algo.name === "drum_beat" && setup ? Object.keys(setup.values.presets || {}) : null;
  const presetOp = async body => {
    try {
      const r = await api(`/api/ui/track/${t.track}/drum_preset`, "POST", { ...body, ...(clip ? { clip: clip.id } : {}) });
      toast(r.text);
      await api(`/api/ui/track/${t.track}/selection`, "POST", { algorithm: algo.name, options: { preset: r.preset } });
      rememberOptions(t.track, algo.name, { preset: r.preset });
      await poll(true);
      setSetupRev(n => n + 1);
    } catch (e) { toast(`Preset: ${e.message}`, true); }
  };
  const savePreset = () => {
    const name = (prompt("Keep this clip's beat as a preset, named:", "") || "").trim();
    if (!name) return;
    const taken = presets.includes(name);
    if (taken && !confirm(`Replace the preset "${name}" with this clip's beat?`)) return;
    presetOp({ op: "save", name, replace: taken });
  };
  const deletePreset = () => {
    const name = draft.current && draft.current.preset;
    if (!name || !presets.includes(name)) return;
    if (!confirm(`Delete the preset "${name}"? (Settings → Algorithms → drum beat has the presets)`)) return;
    presetOp({ op: "delete", name });
  };
  const blocked = !!(plan && plan.error);
  const misfit = plan && plan.fits === false;
  const apply = html`
        <button class="primary" disabled=${!setup || blocked} onClick=${() => generate()}
          title=${algo.initializes ? "Replace the notes with generated ones" : "Run the algorithm once on the notes"}>
          ${misfit ? `Apply at ${steps} steps` : "Apply"}</button>`;
    const text = plan && !plan.error && plan.text;
    return html`
    <div class="track-line algo-line gen-compact" role="group" aria-label=${`${spaced(algo.name)} and its options`}>
      ${apply}${selector}
      ${error ? html`<span class="gen-plan error">${error}</span>`
        : asks && html`<div class="gen-fields" ref=${box}>${!setup && "loading…"}</div>`}
      ${misfit && plan.lengths && plan.lengths.map(x => html`<button key=${x.steps} class="ghost small" onClick=${() => generate(x.steps)}
        title=${`Make the pattern ${x.steps} steps long, then apply (one Undo reverts both)`}>${x.text}</button>`)}
      <span class="gen-edits">${editButtons}
        ${presets && html`<button class="ghost small" onClick=${savePreset}
            title="Keep this clip's beat as a preset (a name taken: replaces that preset)">Save as preset…</button>
          <button class="ghost small" disabled=${presets.length < 2} onClick=${deletePreset}
            title="Delete the preset chosen (Settings → Algorithms → drum beat: all of them, to edit)">Delete preset</button>`}
        ${asks && html`<button class="ghost small" disabled=${!setup} onClick=${save}
          title="Keep these choices as the algorithm's defaults (Settings tab → Algorithms)">Save as default</button>`}</span>
    </div>
    ${blocked ? html`
      <div class="track-line gen-compact-foot">
        <span class="gen-plan error" role="alert">${plan.error}</span>
      </div>` : text && html`
      <div class="track-line gen-compact-foot">
        <span class="gen-plan ${misfit ? "misfit" : ""}" title=${text || ""}>${text || ""}</span>
      </div>`}`;
}
