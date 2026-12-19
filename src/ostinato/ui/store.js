// What the page knows, as signals: a component that reads one is drawn again when it changes. The server tells the
// page what changed (listen: Server-Sent Events) and is polled (poll); the notes are loaded when they changed.
import { signal } from "@preact/signals";
import { api, toast } from "./api.js";

export const state = signal(null);       // the last /api/ui/state reply
export const serverError = signal("");   // why the last poll failed ("": it did not)
export const trackData = signal({});     // track number -> its /api/ui/track reply, or { error }
export const notesVersion = signal(0);   // the log version the notes were loaded at (the staff images')
// the last notes retouched (Session.retouch: pitch, velocity, level; the events where they were), as the server's
// event brought them: {track, clip (its id), starts, notes, version}. A clip shown puts them into its notes (applyNotes)
export const retouched = signal(null);

// the user's choices on this page, by track number
export const algoChoice = signal({});
export const lastOptions = signal(readStored("ostinato.options"));  // {algorithm: the options of its last run}

// does the device have this capability ("mixer", "writer"...)?
export function can(cap) { return !!state.value && state.value.capabilities.includes(cap); }

// is the virtual device in use?
export function isVirtual(st) { return !!(st.status.started ?? st.status.virtual); }

// a signal holding an object: change one key
export function setKey(sig, key, value) { sig.value = { ...sig.value, [key]: value }; }

// an object this browser keeps ({} when it has none)
function readStored(name) {
  try { return JSON.parse(localStorage.getItem(name) || "{}") || {}; } catch (e) { return {}; }
}

// the options an algorithm last ran with on a track, remembered in this browser
export function rememberOptions(track, algorithm, options) {
  setKey(lastOptions, track, { ...(lastOptions.value[track] || {}), [algorithm]: options });
  keepOptions();
}
export function keepOptions() {
  try { localStorage.setItem("ostinato.options", JSON.stringify(lastOptions.value)); } catch (e) { /* (not kept) */ }
}

// ---------------------------------------------------------------- events
// The server tells the page at once that something changed (/api/ui/events): a track's mix comes with its values (shown
// at once, no request); anything else, the page asks for its state again. While the stream is open, polling is slow.
export const listening = signal(false);  // the event stream is open
const mixSeen = {};  // track -> { values, at: the polls asked when they came } (a poll asked before: older values)

export function listen() {
  const es = new EventSource("/api/ui/events");
  es.onopen = () => { listening.value = true; poll(); };  // (what changed while it was closed)
  es.onerror = () => { listening.value = false; };        // (the browser opens it again by itself)
  es.onmessage = e => {
    let d;
    try { d = JSON.parse(e.data); } catch (err) { return; }
    if (d.mix) patchMix(d.mix);
    if (d.notes) patchNotes(d.notes, d.version);
    if ("steps" in d) patchState({ steps: d.steps });
    if (d.other) poll();
  };
}

function patchState(part) {
  if (state.value) state.value = { ...state.value, ...part };
}

// a clip's notes put into its data (a track's, as /api/ui/track gives it), when the patch is for its events (the
// same, in time order); null: it is not (the data is to be loaded again)
export function applyNotes(d, p) {
  const same = d && d.events && d.events.length === p.starts.length && d.events.every((e, i) => e.start === p.starts[i]);
  return same ? { ...d, events: d.events.map((e, i) => ({ ...e, notes: p.notes[i] })) } : null;
}

// a clip's notes retouched (their pitch, velocity, level: the events stay where they are): put into the track's
// data (where its events are not those the patch is for: loaded again), and told to the clip shown (retouched)
function patchNotes(notes, version) {
  const td = { ...trackData.value };
  for (const [t, p] of Object.entries(notes)) {
    const d = applyNotes(td[t], p);
    if (d) td[t] = d;
    else api(`/api/ui/track/${t}`).then(r => setKey(trackData, t, r)).catch(() => {});
    retouched.value = { ...p, track: Number(t), version };
  }
  trackData.value = td;
  // (the notes as of this version are here: a poll finding the log there does not load them again)
  if (state.value && version) loadedFor = notesKey({ ...state.value, notes_version: version });
  const st = state.value;  // (the clip's undo: one step more at a gesture's first change)
  if (st && st.project) {
    state.value = { ...st, project: { ...st.project, tracks: st.project.tracks.map(t => {
      const p = notes[t.track];
      return p ? { ...t, clips: t.clips.map(c => (c.id === p.clip ? { ...c, undo: p.undo } : c)) } : t;
    }) } };
  }
}

function patchMix(mix) {
  for (const [t, values] of Object.entries(mix)) mixSeen[t] = { values, at: asked };
  const st = state.value;
  if (!st) return;
  state.value = { ...st, tracks: st.tracks.map(t => (mix[t.track] ? { ...t, ...mix[t.track] } : t)) };
}

// a poll's reply asked before a mix event came has the older mix: the event's values stay
function overlayMix(st, n) {
  for (const [t, m] of Object.entries(mixSeen)) {
    if (n > m.at) { delete mixSeen[t]; continue; }
    const i = st.tracks.findIndex(x => String(x.track) === t);
    if (i >= 0) st.tracks[i] = { ...st.tracks[i], ...m.values };
  }
}

// ---------------------------------------------------------------- polling
let asked = 0, shown = 0;  // (replies can arrive out of order: an older one than the one shown is dropped)
let loadedFor = "";        // what the notes were last loaded for

// ask the server for its state; load the notes when something happened (or force)
export async function poll(force = false) {
  const n = ++asked;
  let st;
  try {
    st = await api("/api/ui/state");
  } catch (e) {
    if (n > shown) { shown = n; serverError.value = e.message; }
    return;
  }
  // an older reply than the one on the page: drop it
  if (n < shown) return;
  shown = n;
  overlayMix(st, n);
  serverError.value = "";
  if (st.playhead) st.playhead.recv = performance.now();  // (the page counts the beats on from here: playhead.js)
  if (holdForSwitch(st, force)) return;
  show(st, force);
}

// show a state, and load the notes again when the log moved on or the tracks are others
function show(st, force) {
  state.value = st;
  const key = notesKey(st);
  if (key !== loadedFor || force) {
    loadedFor = key;
    loadNotes(st);  // (not waited for)
  }
}

const notesKey = st => JSON.stringify([st.notes_version, st.tracks.map(t => [t.track, t.kind, t.instrument, t.key])]);

// A sequence switch on its way (it waits for the end of the pattern): the server has the next sequence already, but
// the old one plays until the switch. The page goes on showing what plays (the last state before the switch was
// asked for, with the transport and the cue as they are now) and loads the next one's notes meanwhile; at the switch
// both come in at once. -> whether the state was held.
let playing = null;      // the last state with no switch on its way (what plays)
let held = null;         // the newest state while it is held: { st, at (performance.now() of the switch) }
let staged = null;       // the next sequence's notes, loaded while held: { key, replies }
let shownCue = null;     // the switch already shown (its polls until the server calls it done: not held again)
let switchTimer = 0;
function holdForSwitch(st, force) {
  const cue = st.project && st.playing ? st.project.cued : null;
  if (!cue) { playing = st; shownCue = null; held = null; clearTimeout(switchTimer); return false; }
  if (!playing || cue.name === shownCue) return false;  // (the page opened meanwhile, or the switch is shown)
  const at = performance.now() + (cue.in_s || 0) * 1000;
  held = { st, at };
  state.value = { ...playing, playing: st.playing, playhead: st.playhead, status: st.status,
                  project: { ...playing.project, cued: cue } };
  const key = notesKey(st);
  if (!staged || staged.key !== key || force) stage(st, key);
  clearTimeout(switchTimer);
  switchTimer = setTimeout(switchNow, Math.max(0, at - performance.now()));
  return true;
}

// load the next sequence's notes (not shown yet)
async function stage(st, key) {
  staged = { key, replies: null };
  const replies = await fetchNotes(st);
  if (staged && staged.key === key) staged.replies = replies;
}

// the switch: the next sequence comes in (its notes too, when they are loaded)
function switchNow() {
  if (!held) return;
  const st = held.st;
  shownCue = st.project.cued.name;
  held = null;
  const key = notesKey(st);
  if (staged && staged.key === key && staged.replies) {
    state.value = st;
    loadedFor = key;
    putNotes(st, staged.replies);
  } else show(st, true);
  staged = null;
}

let loads = 0;
// load every track's notes at once
async function loadNotes(st) {
  const n = ++loads;
  const replies = await fetchNotes(st);
  if (n !== loads) return;  // (a newer load is on its way)
  putNotes(st, replies);
}

function fetchNotes(st) {
  return Promise.all(st.tracks.map(t => api(`/api/ui/track/${t.track}`).catch(e => ({ error: e.message }))));
}

function putNotes(st, replies) {
  loads++;  // (a load still on its way is older: dropped)
  const old = trackData.value, next = {};
  st.tracks.forEach((t, i) => {  // (unchanged notes stay the same object: not drawn again)
    const was = old[t.track];
    next[t.track] = was && JSON.stringify(was) === JSON.stringify(replies[i]) ? was : replies[i];
  });
  trackData.value = next;
  notesVersion.value = st.notes_version;
}

// ---------------------------------------------------------------- actions
// Send an action, say what came of it, and wait until the page shows the new state. -> the reply, or undefined.
// an operation on the project (save as, open, tracks, cells...): act on /api/ui/project/<op>
export const projectOp = (op, body, label) => act(`/api/ui/project/${op}`, body, label);

export async function act(path, body, label) {
  try {
    const r = await api(path, "POST", body);
    if (r.text) toast(r.text);
    for (const w of r.warnings || []) toast(w);
    await poll(true);
    return r;
  } catch (e) {
    toast(`${label || "Failed"}: ${e.message}`, true);
  }
}
