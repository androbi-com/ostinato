// What the page knows, as signals: a component that reads one is drawn again when it changes. The server is polled
// (poll), the notes are loaded when its log moves on or the tracks change.
import { signal } from "@preact/signals";
import { api, toast } from "./api.js";

export const state = signal(null);       // the last /api/ui/state reply
export const serverError = signal("");   // why the last poll failed ("": it did not)
export const trackData = signal({});     // track number -> its /api/ui/track reply, or { error }
export const notesVersion = signal(0);   // the log version the notes were loaded at (the staff images')

// the user's choices on this page, by track number
export const views = signal({});         // "roll" (default) / "staff"
export const algoChoice = signal({});
export const controlChoice = signal({});
export const collapsed = signal(readCollapsed());  // (remembered in this browser)
export const optionsOpen = signal({});   // the algorithm whose options are shown (before a run)
export const lastOptions = signal(readStored("ostinato.options"));  // {algorithm: the options of its last run}

// does the device have this capability ("mixer", "writer"...)?
export function can(cap) { return !!state.value && state.value.capabilities.includes(cap); }

// was the device given away on purpose (Release)? Else it is being looked for.
export function released(st) {
  return st.backend ? st.status.sync === "disconnected" : !!st.status.released;
}

// is the virtual device (no hardware) in use?
export function isVirtual(st) { return !!st.status.virtual; }

// a signal holding an object: change one key
export function setKey(sig, key, value) { sig.value = { ...sig.value, [key]: value }; }

// the folded tracks, as this browser remembers them
function readCollapsed() { return readStored("ostinato.collapsed"); }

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

// fold / unfold a track, and remember it
export function toggleTrack(track) {
  const next = { ...collapsed.value };
  if (next[track]) delete next[track]; else next[track] = true;
  collapsed.value = next;
  try { localStorage.setItem("ostinato.collapsed", JSON.stringify(next)); } catch (e) { /* (not kept) */ }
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

const notesKey = st => JSON.stringify([st.log_version, st.tracks.map(t => [t.track, t.kind, t.instrument, t.key])]);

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
  notesVersion.value = st.log_version;
}

// ---------------------------------------------------------------- actions
// Send an action, say what came of it, and wait until the page shows the new state. -> the reply, or undefined.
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
