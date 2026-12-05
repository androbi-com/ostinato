// The Settings tab: a form for every setup, generated from the defaults files and their _ui hints.
import { api, toast } from "./api.js";
import { $, h } from "./dom.js";
import { NOTE_NAMES, clone, fields, showIf } from "./form.js";

// fetch the setups and show them in their groups
export async function loadSetups() {
  const box = $("#setups");
  box.replaceChildren(h("div", { class: "empty", text: "loading…" }));
  let r;
  try { r = await api("/api/ui/setups"); } catch (e) { box.replaceChildren(h("div", { class: "notice", text: e.message })); return; }
  box.replaceChildren();
  // group by group, in the server's order
  const groups = {};
  for (const su of r.setups) (groups[su.group] = groups[su.group] || []).push(su);
  for (const [g, list] of Object.entries(groups)) {
    box.append(h("div", { class: "setup-group" }, h("h2", { text: g }),
      g === "Controllers" ? controllersPanel() : null, ...list.map(setupCard)));
  }
}

// ---------------------------------------------------------------- MIDI controllers
// Each controller: found or not, what it does now; for one that learns, its actions with the control bound to each
// (Learn: the next control touched on it); the last messages that came from the controllers (to see what a control
// sends). Looked at again every second and a half while the Settings tab is shown.
let ctlTimer = 0;
function controllersPanel() {
  const box = h("div", { class: "controllers" }, h("div", { class: "empty", text: "looking…" }));
  const learn = (controller, action, clear) =>
    api("/api/ui/controllers/learn", "POST", clear ? { controller, action, clear: true } : { controller, action })
      .then(r => { if (r.text) toast(r.text); refresh(); }).catch(e => toast(e.message, true));
  let openOne = null;  // (the controller whose bindings are unfolded)
  const draw = r => {
    const recent = r.recent.slice(0, 8);
    box.replaceChildren(
      ...r.controllers.map(c => {
        const learning = r.learning && r.learning[0] === c.name ? r.learning[1] : null;
        const det = h("details", { class: "ctl-bind" },
          h("summary", { text: `Bindings (${Object.values(c.bound).filter(Boolean).length} of ${c.learn.length})` }),
          h("div", { class: "ctl-actions" }, ...c.learn.map(a => h("div", { class: `ctl-action ${learning === a ? "learning" : ""}` },
            h("span", { class: "a", text: (a === "generate" ? "apply" : a).replace(/_/g, " ") }),  // (the action's name as the page says it)
            h("span", { class: "b", text: learning === a ? "touch the control…" : c.bound[a] || "—" }),
            learning === a ? h("button", { class: "ghost small", onclick: () => learn(null, null) }, "Cancel")
              : h("button", { class: "ghost small", onclick: () => learn(c.name, a) }, "Learn"),
            c.bound[a] ? h("button", { class: "ghost small", title: "Unbind", onclick: () => learn(c.name, a, true) }, "×") : null))));
        det.open = openOne === c.name || !!learning;
        det.addEventListener("toggle", () => { openOne = det.open ? c.name : openOne === c.name ? null : openOne; });
        return h("div", { class: `ctl ${c.connected ? "on" : ""}` },
          h("div", { class: "ctl-head" }, h("span", { class: "dot" }), h("b", { text: c.title }),
            h("span", { class: "hint", text: c.state + (c.detail ? ` · ${c.detail}` : "") })),
          ...(c.learn.length ? [det] : []));
      }),
      h("div", { class: "ctl-recent" }, h("span", { class: "hint", text: "Last from the controllers: " }),
        recent.length ? recent.map(x => h("code", { text: `${x.message}${x.did ? ` → ${x.did}` : ""}` }))
          : h("span", { class: "hint", text: "nothing yet" })),
      ...(r.message ? [h("div", { class: "hint", text: `Last: ${r.message}` })] : []));
  };
  const refresh = () => api("/api/ui/controllers").then(draw).catch(e => box.replaceChildren(h("div", { class: "notice", text: e.message })));
  clearInterval(ctlTimer);
  ctlTimer = setInterval(() => { if (box.isConnected && box.offsetParent) refresh(); else if (!box.isConnected) clearInterval(ctlTimer); }, 1500);
  refresh();
  return box;
}

// the same values, whatever the order of their keys
const stable = v => JSON.stringify(v, (k, x) => x && typeof x === "object" && !Array.isArray(x)
  ? Object.fromEntries(Object.keys(x).sort().map(kk => [kk, x[kk]])) : x);

// one setup as a foldable card; every change is saved (typing: after a pause)
function setupCard(su) {
  const draft = clone(su.values);
  const ui = su.schema._ui || {};
  const body = h("div", { class: "body" });
  const details = h("details", { class: "setup" },
    h("summary", {}, h("span", { class: "name", text: su.title }),
      h("span", { class: "src", text: su.exists ? "your settings" : "defaults" })),
    body);
  // (re)build the form from these values
  const fill = (values, notes) => {
    Object.assign(draft, clone(values));
    for (const k of Object.keys(draft)) if (!(k in values)) delete draft[k];
    body.replaceChildren(
      su.schema._doc ? h("p", { class: "doc", text: su.schema._doc.replace(/ Copy this file.*$/, "").replace(/ Keys starting with _ are comments\./, "") }) : null,
      ...fields(su.schema, draft, "", ui, { widgets: { "drum-keys": drumKeys }, drag: su.group === "Algorithms" }),
      h("div", { class: "foot" },
        h("button", { class: "ghost", onclick: reset, title: "Remove your file: the defaults again" }, "Reset to defaults"),
        h("span", { class: "path", text: su.path }),
        h("div", { class: "notes", text: notes && notes.length ? notes.join(" · ") : "" })));
    showIf(body, draft, ui);
  };
  const status = text => { details.querySelector(".src").textContent = text; };
  // send the draft; the server checks it and says what it changed (the form is drawn again only then)
  let timer = 0, saving = false, again = false;
  const save = async () => {
    clearTimeout(timer);
    if (saving) { again = true; return; }
    saving = true;
    status("saving…");
    const sent = stable(draft);
    try {
      const res = await api(`/api/ui/setups/${encodeURIComponent(su.id)}`, "PUT", { values: draft });
      su.exists = res.exists;
      status("saved");
      const notesBox = body.querySelector(".foot .notes");
      if (notesBox) notesBox.textContent = res.notes.join(" · ");
      if (stable(res.values) !== sent && stable(draft) === sent) fill(res.values, res.notes);  // (changed by the server)
      if (res.notes.length) toast(`Saved, with notes: ${res.notes.join("; ")}`);
    } catch (e) {
      status("not saved");
      toast("Not saved: " + e.message, true);
    }
    saving = false;
    if (again) { again = false; save(); }
  };
  const later = ms => { clearTimeout(timer); timer = setTimeout(save, ms); };
  // any change in the form: typing waits for a pause, a choice is saved at once
  body.addEventListener("input", e => { if (e.target.matches("input[type=text], input[type=number]")) later(700); });
  body.addEventListener("change", () => { showIf(body, draft, ui); later(150); });
  body.addEventListener("click", e => { if (e.target.closest(".field button")) later(150); });
  // remove the user's file: back to the defaults
  const reset = async () => {
    try {
      const res = await api(`/api/ui/setups/${encodeURIComponent(su.id)}`, "DELETE");
      status("defaults");
      fill(res.values, res.notes);
      toast(`${su.title}: back to the defaults`);
    } catch (e) { toast(e.message, true); }
  };
  fill(su.values, su.notes);
  return details;
}


// ---------------------------------------------------------------- the drum map
// A piano, upright as in a piano roll (high notes on top): beside each key the drum voice it plays, the black keys'
// on the left, the white keys' on the right. A voice is on one key at most. The presets fill it whole; draft[k] is
// {note: voice}, draft.drum_preset the preset it was loaded from (its pad or slot names, its pads' layout).
const BLACK = new Set([1, 3, 6, 8, 10]);
const noteText = p => `${NOTE_NAMES[p % 12]}${Math.floor(p / 12) - 1}`;

function drumKeys(draft, k, path, ui) {
  const presets = ((ui.presets || {})[path]) || {};
  const voices = ((ui.voices || {})[path]) || [];
  const box = h("div", { class: "drumkeys" });
  draft[k] = draft[k] || {};
  // the preset the keys come from (its pads' names and layout), or the one most like them
  const likeness = p => Object.entries(p.keys).filter(([n, v]) => draft[k][n] === v).length;
  let labelsOf = presets[draft.drum_preset] ? draft.drum_preset
    : Object.keys(presets).sort((a, b) => likeness(presets[b]) - likeness(presets[a]))[0];
  draft.drum_preset = labelsOf;
  // the keys shown: from the lowest to the highest key in use (a black one at an end: its white neighbour too);
  // the octave buttons move it
  let range = null;
  // a preset of a pad controller (an MPC): its 4 x 4 pads; else, or when chosen, the piano
  let view = null;
  const padsOf = name => ((presets[name] || {}).pads) || [];
  const fit = () => {
    const used = [...Object.keys(draft[k]).map(Number), ...padsOf(labelsOf)];  // (and the preset's pads or slots)
    let lo = used.length ? Math.min(...used) : 36, hi = used.length ? Math.max(...used) : 47;
    if (BLACK.has(lo % 12)) lo--;
    if (BLACK.has(hi % 12)) hi++;
    range = [lo, hi];
  };
  const render = () => {
    const keys = draft[k];
    if (!range) fit();
    const [lo, hi] = range;
    const labels = (presets[labelsOf] || {}).labels || {};
    const isPreset = name => {
      const p = presets[name].keys, a = Object.keys(p), b = Object.keys(keys);
      return a.length === b.length && a.every(n => keys[n] === p[n]);
    };
    const changed = presets[labelsOf] && !isPreset(labelsOf);
    // choose a preset: it is loaded into the map (again: the button)
    const load = name => {
      draft[k] = clone(presets[name].keys);
      box.dispatchEvent(new Event("change", { bubbles: true }));  // (saved: as any change)
      labelsOf = draft.drum_preset = name;
      range = null;
      view = null;
      render();
    };
    const pick = h("select", { class: "drum-preset", "aria-label": "Drum map preset" },
      ...Object.keys(presets).map(name => h("option", { value: name, selected: name === labelsOf,
        text: name + (name === labelsOf && changed ? " (changed)" : "") })));
    pick.onchange = () => presets[pick.value] && load(pick.value);
    const reload = changed ? h("button", { class: "small", type: "button", title: "Load the preset again (your changes go)",
      onclick: () => load(labelsOf) }, "Reload") : null;
    // one voice to a key: it leaves the key it was on
    const assign = (note, voice) => {
      for (const [n, v] of Object.entries(draft[k])) if (v === voice || n === String(note)) delete draft[k][n];
      if (voice) draft[k][String(note)] = voice;
      render();
    };
    const voiceSelect = note => {
      const sel = h("select", { class: "drum-voice", "aria-label": `Drum voice of note ${noteText(note)} (${note})` },
        h("option", { value: "", text: "—" }),
        ...voices.map(v => h("option", { value: v, selected: keys[note] === v, text: v.toLowerCase() })));
      sel.onchange = () => assign(note, sel.value);
      return sel;
    };
    // a click on a key or a pad: its note, to hear which sound the instrument has there (the drum track's channel)
    const hear = (note, el) => {
      el.classList.add("hit");
      setTimeout(() => el.classList.remove("hit"), 180);
      const ch = Number(draft.drum_channel) || 10;
      api("/api/ui/audition", "POST", { note, channel: ch }).catch(e => toast(`Not played: ${e.message}`, true));
    };
    const pads = padsOf(labelsOf);
    if (!view) view = pads.length ? "pads" : "piano";
    const views = pads.length ? h("span", { class: "seg dk-view", role: "group" },
      ...[["pads", "Pads"], ["piano", "Keys"]].map(([v, text]) => h("button", { type: "button", "aria-pressed": String(view === v),
        onclick: () => { view = v; render(); } }, text))) : null;
    const head = h("div", { class: "dk-head" }, h("span", { class: "mix-label", text: "Preset" }), pick, reload, views,
      h("span", { class: "hint", text: `${Object.keys(keys).length} of ${voices.length} voices on keys` }));
    if (view === "pads" && pads.length) {
      // the pads as on the device, the first row at the bottom (an MPC: A01-A04; Impulse: its 8 slots in a row)
      const cols = (presets[labelsOf] || {}).cols || 4, nrows = Math.ceil(pads.length / cols);
      const cells = [];
      for (let r = nrows - 1; r >= 0; r--) for (let c = 0; c < cols; c++) {
        const i = r * cols + c, note = pads[i];
        if (note == null) { cells.push(h("div", { class: "dk-pad-cell empty" })); continue; }
        cells.push(h("div", { class: `dk-pad-cell ${keys[note] ? "on" : ""}`,
          title: `${labels[note] || ""}: MIDI note ${note} (${noteText(note)}); click to hear it`,
          onpointerdown: e => { if (e.target.tagName !== "SELECT" && e.target.tagName !== "OPTION") hear(note, e.currentTarget); } },
          h("div", { class: "dk-pad-top" }, h("span", { class: "dk-pad-name", text: labels[note] || `pad ${i + 1}` }),
            h("span", { class: "dk-pad-note", text: `${noteText(note)} · ${note}` })),
          voiceSelect(note)));
      }
      box.replaceChildren(head, h("div", { class: "dk-pads",
        style: `grid-template-columns: repeat(${cols}, minmax(0, 1fr)); width: min(100%, ${cols * 158}px); box-sizing: border-box` }, ...cells));
      return;
    }
    const shift = d => { if (lo + d >= 0 && hi + d <= 127) { range = [lo + d, hi + d]; render(); } };
    const more = (d, text) => h("button", { class: "small", type: "button", disabled: lo + d < 0 || hi + d > 127,
      onclick: () => shift(d) }, text);
    const rows = [];
    for (let p = hi; p >= lo; p--) {
      const black = BLACK.has(p % 12);
      const pad = labels[p];
      rows.push(h("div", { class: `dk-row ${black ? "black" : "white"} ${keys[p] ? "on" : ""}` },
        h("div", { class: "dk-left" }, black ? voiceSelect(p) : null),
        h("div", { class: "dk-key", title: `${noteText(p)} = MIDI note ${p}${pad ? `, pad ${pad}` : ""}; click to hear it`,
          onpointerdown: e => hear(p, e.currentTarget) },
          h("span", { class: "dk-name", text: black ? "" : (p % 12 === 0 ? `${noteText(p)} · ${p}` : String(p)) }),
          pad ? h("span", { class: "dk-pad", text: pad }) : null,
          black ? h("span", { class: "dk-num", text: String(p) }) : null),
        h("div", { class: "dk-right" }, black ? null : voiceSelect(p))));
    }
    box.replaceChildren(head,
      h("div", { class: "dk-more" }, more(12, "▲ an octave up")),
      h("div", { class: "dk-piano" }, ...rows),
      h("div", { class: "dk-more" }, more(-12, "▼ an octave down")));
  };
  render();
  return box;
}
