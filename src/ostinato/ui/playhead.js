// The notes sounding now, lit in the piano rolls while the device plays. The server's state says where it plays
// (state.playhead: the beat, the origin the patterns loop from and each track's own, the tempo, a switch's beat and
// its tracks) about once a
// second; in between the page counts the beats on by the clock. Each frame, the notes of the shown rolls get the class
// "sounding" or lose it (only where it changes): no drawing, a few class changes a step.
import { effect } from "@preact/signals";
import { state } from "./store.js";

const notesOf = new WeakMap();  // svg -> [{ g, a, n, on }] (read once per drawn roll)

function notes(svg) {
  let list = notesOf.get(svg);
  if (!list) {
    list = [...svg.querySelectorAll("g[data-a]")].map(g => ({ g, a: Number(g.dataset.a), n: Number(g.dataset.n), on: false }));
    notesOf.set(svg, list);
  }
  return list;
}

// the beat now, from the last state (null: not playing)
export function beatNow() {
  const st = state.value;
  const p = st && st.playing && st.playhead;
  if (!p) return null;
  const beat = p.beat + ((performance.now() - p.recv) / 1000) * (p.tempo / 60);
  const switched = p.switch_at != null && beat >= p.switch_at;
  // a track's origin: where its sequence was started (from a switch on its way, once its beat is past)
  const originOf = track => {
    if (switched && (p.switch_tracks == null || p.switch_tracks.includes(track))) return p.switch_at;
    const o = p.origins && p.origins[track];
    return o != null ? o : (switched ? p.switch_at : p.origin);
  };
  // a stopped track sounds nothing (one stopped while playing: until its switch)
  const stopped = new Set(((st.project && st.project.tracks) || []).filter(t => t.stopped).map(t => t.track));
  const sounds = track => track > 0 && !stopped.has(track)
    || (p.switch_at != null && beat < p.switch_at && (p.switch_tracks == null || p.switch_tracks.includes(track)));
  return { beat, originOf, sounds };
}

export function light(now) {
  for (const svg of document.querySelectorAll(".roll svg[data-loop]")) {
    if (!svg.isConnected || svg.closest("[hidden]")) continue;  // (another tab: nothing to do)
    const L = Number(svg.dataset.loop);
    const origin = now ? now.originOf(Number(svg.dataset.track)) : 0;
    const pos = now && L > 0 && now.sounds(Number(svg.dataset.track)) ? (((now.beat - origin) % L) + L) % L : null;
    for (const x of notes(svg)) {
      // (a note running past the loop's end sounds on at its start)
      const on = pos != null && (((pos - x.a) % L) + L) % L < x.n;
      if (on !== x.on) { x.on = on; x.g.classList.toggle("sounding", on); }
    }
  }
}

let running = false;
function frame() {
  const now = beatNow();
  light(now);
  if (now) requestAnimationFrame(frame);
  else running = false;  // (stopped: the notes are put out above, and the loop rests until it plays again)
}

export function followPlayhead() {
  effect(() => {
    const st = state.value;
    if (st && st.playing && st.playhead && !running) { running = true; requestAnimationFrame(frame); }
  });
}
