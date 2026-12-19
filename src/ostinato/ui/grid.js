// The grid: the project's tracks as columns, its scenes as rows, 8 × 8 at a time. A cell holds one of its track's
// clips (filled: it has notes; outlined: empty), a clip of its own (no clip is in two cells), or nothing (the scene
// stops the track).
// The column on the right starts a whole scene. A cell's menu (⋯, a right click, or keys on a focused
// cell) clears, copies, pastes, renames... its clip, or opens it in a dialog to run an algorithm on it. Under the
// grid, each track's mix: solo, mute, level, pan.
import { useEffect, useRef, useState } from "preact/hooks";
import { signal } from "@preact/signals";
import { api, toast } from "./api.js";
import { html } from "./html.js";
import { act, applyNotes, can, listening, notesVersion, poll, projectOp, retouched, state } from "./store.js";
import { Sequencer } from "./steps.js";
import { Algorithms, DeviceNotice, KeyFields, MAX_TRACKS, Mix, moveTrack, Pattern, removeTrack, Roll, SoundSelect, Staff } from "./clip.js";

const SIZE = 8;  // (rows and columns shown at a time)
const colPage = signal(0), rowPage = signal(0);
const menu = signal(null);       // the open menu: { kind: "cell" / "row", scene, track?, x, y }
export const clipboard = signal(null);  // a copied clip: { track, name, kind, notes }
// the clip in the Edit view under the grid: one of the active track's (R) clips ({ track, id }); none (or another
// track's): the clip the active track plays
const editing = signal(null);
function editedId(project, st) {
  const pt = st.active_track != null && project.tracks.find(x => x.track === st.active_track);
  if (!pt) return null;
  const e = editing.value;
  if (e && e.track === pt.track && pt.clips.some(c => c.id === e.id)) return e.id;
  return pt.stopped ? null : pt.active_id;
}
// the grid's levels and pans shown (M S R always are)
const mixOpen = signal((() => { try { return localStorage.getItem("ostinato.gridMix") !== "0"; } catch (e) { return true; } })());  // the clip open in the dialog: { track, id, scene }

const trackSeq = (track, action, body, label) => projectOp("track_sequence", { track, action, ...body }, label);
const cellOp = (scene, track, action, body, label) => projectOp("cell", { scene, track, action, ...body }, label);
// the row under the last scene: a clip there makes it a new scene
const newRowOp = (track, action, body, label) => projectOp("cell", { new_row: true, track, action, ...body }, label);

function askName(text, value = "") {
  const n = prompt(text, value);
  return n === null ? null : n.trim();
}

const drumsOf = t => t.kind === "drums";

// what a cell holds: { t (the track), clip (or null: empty, the row stops the track) }
function cellOf(project, sc, t) {
  const id = sc.slots[String(t.track)];
  return { t, clip: id == null ? null : t.clips.find(c => c.id === id) || null };
}

// the Session tab: the grid, or why there is none
export function GridTab() {
  const st = state.value;
  if (!st) return null;
  if (!st.tracks.length) return html`<${DeviceNotice} st=${st} />`;
  if (!st.project) return html`<div class="notice"><p>The project is being read.</p></div>`;
  return html`<${Grid} project=${st.project} st=${st} />`;
}

export function Grid({ project, st }) {
  const tracks = project.tracks, scenes = project.scenes || [];
  if (!tracks.length || !tracks[0].clips) return null;
  const canAdd = tracks.length < MAX_TRACKS;  // (the column after the last track adds one)
  const cols = Math.max(1, Math.ceil((tracks.length + (canAdd ? 1 : 0)) / SIZE)), rows = Math.max(1, Math.ceil((scenes.length + 1) / SIZE));
  const cp = Math.min(colPage.value, cols - 1), rp = Math.min(rowPage.value, rows - 1);
  const shownTracks = Array.from({ length: SIZE }, (_, i) => tracks[cp * SIZE + i] || null);
  const shownRows = Array.from({ length: SIZE }, (_, i) => rp * SIZE + i);
  const cued = project.cued;
  const sound = n => (st.tracks.find(x => x.track === n) || {}).instrument || "";
  const sel = t => (t && t.track === st.active_track ? " sel" : "");
  const edited = editedId(project, st);  // (the active track's (R) column, as in Ableton)

  return html`
    <section class="grid-card" aria-label="Scenes and the tracks' clips">
      ${(cols > 1 || rows > 1) && html`<div class="grid-top">
        <span class="spacer"></span>
        ${cols > 1 && html`<span class="move-track" role="group" aria-label="Tracks shown">
          <button disabled=${cp === 0} onClick=${() => (colPage.value = cp - 1)} title="The tracks before">◀</button>
          <span class="hint">tracks ${cp * SIZE + 1}–${Math.min(tracks.length, cp * SIZE + SIZE)}</span>
          <button disabled=${cp >= cols - 1} onClick=${() => (colPage.value = cp + 1)} title="The tracks after">▶</button></span>`}
        ${rows > 1 && html`<span class="move-track" role="group" aria-label="Scenes shown">
          <button disabled=${rp === 0} onClick=${() => (rowPage.value = rp - 1)} title="The scenes above">▲</button>
          <span class="hint">scenes ${rp * SIZE + 1}–${rp * SIZE + SIZE}</span>
          <button disabled=${rp >= rows - 1} onClick=${() => (rowPage.value = rp + 1)} title="The scenes below">▼</button></span>`}
      </div>`}
      <div class="grid" role="grid">
        <div class="grid-row grid-head" role="row">
          ${shownTracks.map((t, i) => t ? html`
            <div key=${"h" + i} class="grid-col-head ${t.kind}${sel(t)}" role="columnheader" title=${`Track ${t.track}: ${sound(t.track)}`}>
              <span class="num">${t.track}</span>
              ${(() => {
                const info = st.tracks.find(x => x.track === t.track);
                return info && can("sounds") && !info.sound_fixed ? html`<${SoundSelect} t=${info} />`
                  : html`<span class="snd">${sound(t.track)}</span>`;
              })()}
              <button class="track-menu" aria-label=${`Menu of track ${t.track}`} aria-haspopup="menu"
                title=${`Track ${t.track}: delete, move left or right`}
                onClick=${e => openMenu(e, { kind: "track", track: t.track })}
                onContextMenu=${e => openMenu(e, { kind: "track", track: t.track })}>⋯</button>
            </div>` : canAdd && cp * SIZE + i === tracks.length ? html`<${AddTrackHead} key=${"h" + i} />`
              : html`<div key=${"h" + i} class="grid-col-head blank"></div>`)}
          <div class="grid-col-head scene-head">Scene</div>
        </div>
        ${shownRows.map(r => {
          const sc = scenes[r];
          if (!sc) return html`
            <div key=${"r" + r} class="grid-row blank-row" role="row">
              ${shownTracks.map((t, i) => t && r === scenes.length ? html`<${NextRowCell} key=${i} t=${t} sel=${sel(t)} />`
                : t ? html`<${StopSlot} key=${i} t=${t} sel=${sel(t)} />` : html`<div key=${i} class="cell blank"></div>`)}
              ${r === scenes.length ? html`<button class="scene-start add" title="A new scene that starts nothing yet: fill its cells"
                  onClick=${() => { const n = askName("Name of the new scene (empty: a name is chosen)"); if (n !== null) projectOp("empty_sequence", { name: n }, "New scene"); }}>+ Scene</button>`
                : html`<div class="scene-start blank"></div>`}
            </div>`;
          const isCued = cued && cued.tracks == null && cued.name === sc.name;
          const mark = project.sequence !== sc.name || project.mixed ? "" : st.playing ? "current" : "ready";  // (stopped: chosen, silent)
          return html`
            <div key=${"r" + sc.name} class="grid-row ${mark}" role="row">
              ${shownTracks.map((t, i) => t ? html`<${Cell} key=${i} project=${project} sc=${sc} c=${cellOf(project, sc, t)} cued=${cued} playing=${!!st.playing} sel=${sel(t)}
                  edited=${!!sel(t) && edited != null && sc.slots[String(t.track)] === edited} />`
                : html`<div key=${i} class="cell blank"></div>`)}
              <div class="scene-start ${isCued ? "cued" : ""} ${mark}" role="rowheader">
                <button class="scene-go" aria-pressed=${project.sequence === sc.name}
                  title=${`Start the scene "${sc.name}"${r < 8 ? ` (a controller's scene button ${r + 1})` : ""}${isCued ? ": starts at the switch" : mark === "ready" ? ": chosen; Play (or ▶) starts it" : ""}${st.playing ? "" : " (starts the playback)"}; right click: its menu`}
                  onClick=${() => projectOp("open_sequence", { name: sc.name, launch: true }, "Scene")}
                  onContextMenu=${e => openMenu(e, { kind: "row", scene: sc.name })}>
                  <span class="play">▶</span><span class="name">${sc.name}</span></button>
                <button class="more" aria-label=${`Menu of the scene ${sc.name}`}
                  onClick=${e => openMenu(e, { kind: "row", scene: sc.name })}>⋯</button>
              </div>
            </div>`;
        })}
        ${can("mixer") && html`
          <div class="grid-row grid-mix-row" role="row">
            ${shownTracks.map((t, i) => {
              const info = t && st.tracks.find(x => x.track === t.track);
              return info ? html`<div key=${"m" + i} class="grid-mix ${info.muted ? "muted" : ""}${sel(t)}"
                  role="group" aria-label=${`Mix of track ${t.track}`}><${Mix} t=${info} sliders=${mixOpen.value} /></div>`
                : html`<div key=${"m" + i} class="grid-mix blank"></div>`;
            })}
            <div class="grid-mix scene-mix">
              <button class="fold-mix" aria-expanded=${mixOpen.value} title=${mixOpen.value ? "Hide the levels and pans" : "Show the levels and pans"}
                onClick=${() => { mixOpen.value = !mixOpen.value; try { localStorage.setItem("ostinato.gridMix", mixOpen.value ? "1" : "0"); } catch (e) { /* (not kept) */ } }}>
                ${mixOpen.value ? "▾" : "▸"} Level, pan</button></div>
          </div>`}
      </div>
      ${clipboard.value && html`<div class="hint clip-note">Copied: ${clipboard.value.name} (track ${clipboard.value.track},
        ${clipboard.value.notes} notes) — Paste in a cell's menu, or Ctrl+V on a cell</div>`}
      ${menu.value && html`<${Menu} project=${project} m=${menu.value} />`}
    </section>
    <${EditView} project=${project} st=${st} />`;
}

function openMenu(e, m) {
  e.preventDefault();
  const r = (e.currentTarget || e.target).getBoundingClientRect();
  menu.value = { ...m, x: Math.min(r.left, window.innerWidth - 240), y: r.bottom + 4 };
}

// one cell: click plays it in its track (an empty cell stops the track)
function Cell({ project, sc, c, cued, playing, sel = "", edited = false }) {
  const { t, clip } = c;
  const chosen = clip && !t.stopped && t.active_id === clip.id;  // (its track's clip: it sounds while playing)
  const plays = chosen && playing;
  const isCued = cued && cued.tracks && cued.tracks.includes(t.track)
    && (clip ? cued.name === `track ${t.track}: ${clip.name}` : cued.name === `track ${t.track}: stop`);
  const cls = ["cell", t.kind, clip ? (clip.notes ? "filled" : "empty-seq") : "none", plays ? "plays" : chosen ? "ready" : "",
               isCued ? "cued" : "", edited ? "edited" : ""].join(" ") + sel;
  const title = clip
    ? `${clip.name}: ${clip.notes ? `${clip.notes} notes` : "empty"}${clip.steps ? `, ${clip.steps} steps` : ""}`
      + (plays ? " — plays" : chosen ? " — chosen: plays when the playback starts" : "")
      + "\nClick: play it in track " + t.track + (playing ? "" : " (starts the playback)") + ". Shift-click: edit it. ⋯ / right click: its menu"
    : "Empty: the scene stops this track. Click: stop track " + t.track + ". ⋯ / right click: new, paste…";
  // Shift-click: edit the clip (its track becomes the active one), without playing it
  const click = e => {
    if (e && e.shiftKey && clip && can("writer")) {
      editing.value = { track: t.track, id: clip.id };
      if (!state.value || state.value.active_track !== t.track) act(`/api/ui/track/${t.track}/active`, { active: true }, "Active track");
      return;
    }
    if (!clip) return stopTrack(t);
    // (a clip of the active track: it goes into the Edit view too, as in Ableton's clip view)
    if (state.value && state.value.active_track === t.track) editing.value = { track: t.track, id: clip.id };
    trackSeq(t.track, "play", { name: clip.name, launch: true }, "Play");
  };
  const keys = e => {
    const ctrl = e.ctrlKey || e.metaKey;
    if (ctrl && e.key === "c" && clip) { e.preventDefault(); copy(t, clip); }
    else if (ctrl && e.key === "v") { e.preventDefault(); paste(sc, t); }
    else if ((e.key === "Delete" || e.key === "Backspace") && clip) { e.preventDefault(); clear(sc, t, clip); }
    else if (e.key === "ContextMenu" || (e.shiftKey && e.key === "F10")) openMenu(e, { kind: "cell", scene: sc.name, track: t.track });
  };
  return html`
    <div class="${cls}" role="gridcell">
      <button class="cell-play" title=${title} onClick=${click} onKeyDown=${keys}
        onContextMenu=${e => openMenu(e, { kind: "cell", scene: sc.name, track: t.track })}>
        ${clip ? html`<span class="cell-name">${plays ? "▶ " : ""}${clip.name}</span>`
          : html`<span class="cell-name stop-mark">■</span>`}
      </button>
      <button class="more" aria-label=${`Menu of the cell ${sc.name}, track ${t.track}`}
        onClick=${e => openMenu(e, { kind: "cell", scene: sc.name, track: t.track })}>⋯</button>
    </div>`;
}

// any empty slot of a track's column stops the track (as in Ableton)
const stopTrack = t => trackSeq(t.track, "stop", {}, "Stop track");

// a slot below the grid's rows (no scene there yet): a click stops its track
function StopSlot({ t, sel = "" }) {
  return html`
    <div class="cell none ${t.kind}${sel}" role="gridcell">
      <button class="cell-play" title=${`Click: stop track ${t.track}`} onClick=${() => stopTrack(t)}>
        <span class="cell-name stop-mark">■</span></button>
    </div>`;
}

// the header of the column after the last track: adds a track there
function AddTrackHead() {
  return html`
    <div class="grid-col-head add-track-head" role="columnheader">
      <button class="add" aria-label="Add a track" title="Add a track at the end: melodic or drums"
        onClick=${e => openMenu(e, { kind: "addtrack" })} onContextMenu=${e => openMenu(e, { kind: "addtrack" })}>+ Track</button>
    </div>`;
}

// a cell of the row under the last scene: empty; a clip put there (new, paste) makes the row a new scene
function NextRowCell({ t, sel = "" }) {
  const open = e => openMenu(e, { kind: "next", track: t.track });
  const keys = e => {
    if ((e.ctrlKey || e.metaKey) && e.key === "v") { e.preventDefault(); pasteNext(t); }
    else if (e.key === "ContextMenu" || (e.shiftKey && e.key === "F10")) open(e);
  };
  return html`
    <div class="cell next ${t.kind}${sel}" role="gridcell">
      <button class="cell-play" title=${`Click: stop track ${t.track}. A new scene starts here: ⋯ / right click to put a clip of track ${t.track} in it (new, paste); Ctrl+V pastes`}
        onClick=${() => stopTrack(t)} onKeyDown=${keys} onContextMenu=${open}><span class="cell-name stop-mark">■</span></button>
      <button class="more" aria-label=${`Menu of the new row, track ${t.track}`} onClick=${open}>⋯</button>
    </div>`;
}

function pasteNext(t) {
  const cb = clipboard.value;
  if (!cb) return toast("nothing copied", true);
  if ((cb.kind === "drums") !== drumsOf(t)) return toast(`a ${cb.kind} track's clip cannot go into a ${t.kind} track`, true);
  newRowOp(t.track, "paste", { src_track: cb.track, src: cb.name }, "Paste");
}

function copy(t, clip) {
  clipboard.value = { track: t.track, name: clip.name, kind: t.kind, notes: clip.notes };
  toast(`copied ${clip.name} (track ${t.track})`);
}

function paste(sc, t) {
  const cb = clipboard.value;
  if (!cb) return toast("nothing copied", true);
  if ((cb.kind === "drums") !== drumsOf(t)) return toast(`a ${cb.kind} track's clip cannot go into a ${t.kind} track`, true);
  cellOp(sc.name, t.track, "paste", { src_track: cb.track, src: cb.name }, "Paste");
}

function clear(sc, t, clip) {
  if (clip.notes && !confirm(`Clear "${clip.name}" (${clip.notes} notes) in track ${t.track}? Undo brings the notes back.`))
    return;
  cellOp(sc.name, t.track, "clear", {}, "Clear");
}

// the menu of a cell or a row; closes on a choice, Escape or a click elsewhere
function Menu({ project, m }) {
  const box = useRef(null);
  useEffect(() => {
    const close = e => { if (!box.current || !box.current.contains(e.target)) menu.value = null; };
    const esc = e => { if (e.key === "Escape") menu.value = null; };
    setTimeout(() => document.addEventListener("pointerdown", close), 0);
    document.addEventListener("keydown", esc);
    box.current && box.current.querySelector("button:not([disabled])")?.focus();
    return () => { document.removeEventListener("pointerdown", close); document.removeEventListener("keydown", esc); };
  }, [m]);
  const done = f => () => { menu.value = null; f(); };
  const sc = (project.scenes || []).find(x => x.name === m.scene);
  let items;
  if (m.kind === "track") {
    const t = project.tracks.find(x => x.track === m.track);
    if (!t) return null;
    const st = state.value, n = project.tracks.length;
    // the clip in the Edit view goes with its track
    const move = async to => {
      const e = editing.value;
      await moveTrack(t, to);
      if (e && (e.track === t.track || e.track === to)) editing.value = { ...e, track: e.track === t.track ? to : t.track };
    };
    items = [
      ["Delete", () => removeTrack(t), n < 2],
      ["Move left", () => move(t.track - 1), t.track === 1],
      ["Move right", () => move(t.track + 1), t.track === n],
    ];
  } else if (m.kind === "addtrack") {
    const add = kind => projectOp("add_track", { kind }, "Add track");
    items = [
      ["Melodic track (a piano to start with)", () => add("melodic")],
      ["Drum track (the standard kit)", () => add("drums")],
    ];
  } else if (m.kind === "next") {  // (a cell of the row under the last scene: a clip there makes the row a scene)
    const t = project.tracks.find(x => x.track === m.track);
    if (!t) return null;
    const cb = clipboard.value;
    items = [
      ["New empty clip (a new scene)", () => newRowOp(t.track, "new", {}, "New clip")],
      [cb ? `Paste "${cb.name}" (a new scene)` : "Paste", () => pasteNext(t), !(cb && (cb.kind === "drums") === drumsOf(t))],
    ];
  } else if (!sc) return null;
  else if (m.kind === "row") {
    const at = project.scenes.indexOf(sc);
    items = [
      ["Start", () => projectOp("open_sequence", { name: sc.name, launch: true }, "Scene")],
      ["Rename…", () => { const n = askName(`Rename the scene "${sc.name}" to`, sc.name); if (n) projectOp("rename", { name: sc.name, new: n }, "Rename"); }],
      ["Duplicate", () => projectOp("duplicate_scene", { name: sc.name }, "Duplicate")],
      ["Move up", () => projectOp("move_sequence", { name: sc.name, to: at }, "Move"), at === 0],
      ["Move down", () => projectOp("move_sequence", { name: sc.name, to: at + 2 }, "Move"), at >= project.scenes.length - 1],
      ["Delete scene", () => { if (confirm(`Delete the scene "${sc.name}"? Its clips go with it (a track's only clip stays, in another row).`)) projectOp("delete_sequence", { name: sc.name }, "Delete"); },
        project.scenes.length < 2],
    ];
  } else {
    const t = project.tracks.find(x => x.track === m.track);
    if (!t) return null;
    const { clip } = cellOf(project, sc, t);
    const cb = clipboard.value;
    const canPaste = cb && (cb.kind === "drums") === drumsOf(t);
    items = clip ? [
      ["Play", () => trackSeq(t.track, "play", { name: clip.name, launch: true }, "Play")],
      ["Copy", () => copy(t, clip)],
      [cb ? `Paste "${cb.name}" into it` : "Paste", () => paste(sc, t), !canPaste],
      ["Edit", () => (editing.value = { track: t.track, id: clip.id }),
        !can("writer") || (state.value && state.value.active_track) !== t.track],
      ["Clear clip", () => clear(sc, t, clip), !clip.notes],
      ["Rename…", () => { const n = askName(`Rename "${clip.name}" (track ${t.track}) to`, clip.name); if (n) trackSeq(t.track, "rename", { name: clip.name, new: n }, "Rename"); }],
      ["Delete clip", () => { if (confirm(`Delete "${clip.name}" from track ${t.track}? The cell is empty then (the scene stops the track).`)) cellOp(sc.name, t.track, "delete", {}, "Delete"); },
        t.clips.length < 2],
    ] : [
      ["New empty clip", () => cellOp(sc.name, t.track, "new", {}, "New clip")],
      [cb ? `Paste "${cb.name}"` : "Paste", () => paste(sc, t), !canPaste],
    ];
  }
  return html`
    <div class="grid-menu" role="menu" ref=${box} style=${`left:${m.x}px;top:${m.y}px`}>
      ${items.map(([label, f, off], i) => label === "sep" ? html`<hr key=${i} />`
        : html`<button key=${i} role="menuitem" disabled=${!!off} onClick=${done(f)}>${label}</button>`)}
    </div>`;
}

// a clip, with its length and time signature, its key (the track's, or its own), the algorithms and its notes
// (steps or staff), whether or not its track plays it (what plays goes on as it is)
function ClipPanel({ project, st, track, id }) {
  const [data, setData] = useState(null);
  const [view, setView] = useState("roll");
  const pt = project.tracks.find(x => x.track === track);
  const clip = pt && pt.clips.find(c => c.id === id);
  const t = st.tracks.find(x => x.track === track);
  // its notes, again whenever something was written
  const v = notesVersion.value;
  useEffect(() => {
    let live = true;
    api(`/api/ui/track/${track}?clip=${id}`).then(r => live && setData(r)).catch(e => live && setData({ error: e.message }));
    return () => { live = false; };
  }, [track, id, v]);
  // ... and its notes retouched (a sequencer's knob): put in as the server's event brought them
  const r = retouched.value;
  useEffect(() => {
    if (!r || r.track !== track || r.clip !== id) return;
    const d = applyNotes(data, r);  // (its events not those of the patch: loaded again)
    if (d) setData(d);
    else api(`/api/ui/track/${track}?clip=${id}`).then(setData).catch(() => {});
  }, [r]);
  if (!clip || !t) return null;
  const plays = !pt.stopped && pt.active_id === clip.id;
  const known = data && !data.error;
  // the sequencer: the active track's active clip as steps (shared with a controller); its 8 steps marked in the roll
  const sq = st.steps;
  const mine = pt.active_id === clip.id;
  // (a clip it cannot show, e.g. with chords: says why, the algorithms stay; a drum track: a sound at a time)
  const seqHere = !!sq && sq.track === t.track && mine;
  const stepping = seqHere && !sq.why;
  const band = stepping ? { from: sq.first, to: sq.first + sq.elements.length, row: sq.drums ? sq.sound : null } : null;
  // (a drum row's label clicked: the sequencer's sound; the event brings it, nothing is read again)
  const pickSound = pitch => api("/api/ui/steps/sound", "POST", { pitch })
    .then(() => { if (!listening.value) poll(); }).catch(e => toast(`Sound: ${e.message}`, true));
  const seqToggle = () => act("/api/ui/steps/mode", seqHere ? { on: false } : { on: true, track: t.track }, "Sequencer");
  return html`
      <div class="clip-dialog-pattern">
        <strong class="clip-title" title=${`Track ${t.track}: ${t.instrument || t.name}`}>${clip.name}</strong>
        ${!plays && html`<span class="tag" title="The track plays another clip (or none): changes here are not heard until it plays this one">not playing</span>`}
        <span class="vsep"></span>
        ${known && html`<span class="mix-label">Pattern</span><${Pattern} t=${t} st=${st} data=${data} clip=${clip} />
          ${t.kind !== "drums" && st.keys && html`<span class="vsep"></span><${ClipKey} t=${t} pt=${pt} clip=${clip} keys=${st.keys} />`}`}
        <span class="spacer"></span>
        <div class="seg" role="group" aria-label=${`The notes of ${clip.name} as`}>
          <button aria-pressed=${view === "roll"} onClick=${() => setView("roll")}>Steps</button>
          <button aria-pressed=${view === "staff"} onClick=${() => setView("staff")}>Staff</button></div>
        ${html`<button class="ghost small seq-toggle" aria-pressed=${seqHere} disabled=${!mine}
          title=${!mine ? "The sequencer works on the clip the track has active"
            : seqHere ? "Leave the sequencer"
            : t.kind === "drums" ? "The clip as a drum machine's steps, a sound at a time: a knob for the sound, one for each step's level, a button for a hit, a pause or a continuation (also on the Launch Control 3). Makes the track active"
            : "The clip as an analog sequencer: a knob for each step's pitch and level, a button for a note, a pause or a continuation (also on the Launch Control 3). Makes the track active"}
          onClick=${seqToggle}>Sequencer</button>`}
      </div>
      ${seqHere && html`<${Sequencer} steps=${sq} data=${data} />`}
      ${known && !stepping && html`<${Algorithms} t=${t} st=${st} data=${data} clip=${clip} />`}
      <div class="clip-dialog-notes">
        ${view === "staff" ? html`<${Staff} track=${t.track} clip=${clip.id} />` : html`<${Roll} band=${band} onRow=${stepping && sq.drums ? pickSound : null} data=${plays || !data || data.error ? data : { ...data, unlit: true }} />`}
      </div>`;
}

// under the grid, the Edit view: a clip of the active track (R): the one chosen with Edit in a cell's menu, else the
// one the track plays
function EditView({ project, st }) {
  const n = st.active_track;
  const pt = n != null && project.tracks.find(x => x.track === n);
  if (!pt || !can("writer")) return null;
  const id = editedId(project, st);
  return html`
    <section class="grid-card clip-panel" aria-label=${`Edit: a clip of track ${n}`}>
      ${id == null ? html`<p class="hint">Track ${n} (R) is stopped: play one of its clips, or choose Edit in a cell's menu.</p>`
        : html`<${ClipPanel} key=${`${n}:${id}`} project=${project} st=${st} track=${n} id=${id} />`}
    </section>`;
}

// a melodic clip's key: the project's, or one of its own (then its root and scale)
function ClipKey({ t, pt, clip, keys }) {
  const own = clip.key;
  const post = (body, label) => act(`/api/ui/track/${t.track}/clip_key`, { clip: clip.id, ...body }, label);
  const trackKey = keys.shared;
  const choice = (on, label, title, f) => html`
    <button aria-pressed=${on} title=${title} onClick=${() => !on && f()}>${label}</button>`;
  return html`
    <span class="track-key">
      <span class="mix-label">Key</span>
      <span class="seg" role="group" aria-label=${`Key of the clip ${clip.name}`}>
        ${choice(!own, `Project · ${trackKey.scale === "chromatic" ? "none" : trackKey.name}`,
          "The project's key",
          () => post({ own: false }, "Project's key"))}
        ${choice(!!own, "Own", "A key of this clip's own: the algorithms keep to it, the staff shows it; while the track plays this clip, it is the key in force",
          () => post({ root: trackKey.root, scale: trackKey.scale }, "Own key"))}</span>
      ${own && html`<${KeyFields} keys=${keys} root=${own.root} scale=${own.scale} label=${`Key of the clip ${clip.name}`}
        onChange=${(r, sc) => post(r !== null ? { root: r } : { scale: sc }, "Key")} />`}
    </span>`;
}
