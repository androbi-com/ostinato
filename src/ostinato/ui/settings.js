// The Settings tab: a form for every setup, generated from the defaults files and their _ui hints.
import { api, toast } from "./api.js";
import { $, h } from "./dom.js";
import { state } from "./store.js";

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
    box.append(h("div", { class: "setup-group" }, h("h2", { text: g }), ...list.map(setupCard)));
  }
}

// a deep copy; some_name -> some name
const clone = o => JSON.parse(JSON.stringify(o));
const humanize = k => k.replace(/_/g, " ");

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
      ...fields(su.schema, draft, "", ui),
      h("div", { class: "foot" },
        h("button", { class: "ghost", onclick: reset, title: "Remove your file: the defaults again" }, "Reset to defaults"),
        h("span", { class: "path", text: su.path }),
        h("div", { class: "notes", text: notes && notes.length ? notes.join(" · ") : "" })));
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
  body.addEventListener("change", () => later(150));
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

// a setting's [min, max, step] from the _ui hints, its own or its table's
function rangeFor(ui, path) {
  const r = ui.ranges || {};
  if (r[path]) return r[path];
  const parent = path.split(".").slice(0, -1).join(".");
  return r[parent + ".*"];
}

// a setting's kind of select from the _ui hints, its own or its table's ("channel": 1-16, "note": a MIDI note or off)
function selectFor(ui, path) {
  const s = ui.selects || {};
  return s[path] || s[path.split(".").slice(0, -1).join(".") + ".*"];
}

// a table's layout from the _ui hints: "row" (all in one row), "grid" (8 to a row, the name above its control)
function layoutFor(ui, path) {
  return (ui.layout || {})[path] || "";
}

const NOTE_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"];
// the options of a select kind: [value, text]
function selectOptions(kind) {
  if (kind === "channel") return Array.from({ length: 16 }, (_, i) => [i + 1, String(i + 1)]);
  if (kind === "note") return [[-1, "off"], ...Array.from({ length: 128 }, (_, p) =>
    [p, `${NOTE_NAMES[p % 12]}${Math.floor(p / 12) - 1} (${p})`])];
  return [];
}

// a setting's choices from the _ui hints ("#track": the device's tracks)
function choicesFor(ui, path) {
  const c = (ui.choices || {})[path];
  if (!c) return null;
  const out = [];
  for (const x of c) {
    if (x === "#track") (state.value ? state.value.tracks : []).forEach(t => out.push(t.track));
    else out.push(x);
  }
  return out;
}

// a number field, with a slider next to it when it has a range
function numberControl(get, set, range, isInt) {
  const num = h("input", { type: "number", value: get(), step: range ? range[2] : isInt ? 1 : "any",
    min: range ? range[0] : null, max: range ? range[1] : null, style: "width:6.5em" });
  num.oninput = () => { const v = num.value === "" ? 0 : Number(num.value); set(v); if (rng) rng.value = v; };
  let rng = null;
  if (range) {
    rng = h("input", { type: "range", min: range[0], max: range[1], step: range[2], value: get() });
    rng.oninput = () => { set(Number(rng.value)); num.value = rng.value; };
  }
  return [rng, num].filter(Boolean);
}

// the control for a value, by the kind of its default (dv)
function control(dv, getter, setter, path, ui) {
  const choices = choicesFor(ui, path);
  // a list: checkboxes when the choices are known, else text with commas
  if (Array.isArray(dv)) {
    if (choices) {
      return [h("div", { class: "ctl" }, ...choices.map(c => {
        const cb = h("input", { type: "checkbox", checked: (getter() || []).includes(c) });
        cb.onchange = () => {
          const cur = new Set(getter() || []);
          cb.checked ? cur.add(c) : cur.delete(c);
          setter(choices.filter(x => cur.has(x)));
        };
        return h("label", {}, cb, " " + c);
      }))];
    }
    const t = h("input", { type: "text", value: (getter() || []).join(", ") });
    t.oninput = () => setter(t.value.split(",").map(x => x.trim()).filter(Boolean));
    return [t];
  }
  // a number chosen from a list (a MIDI channel, a note)
  const kind = selectFor(ui, path);
  if (kind) {
    const sel = h("select", { class: `pick ${kind}` }, ...selectOptions(kind).map(([v, text]) =>
      h("option", { value: String(v), selected: Number(getter()) === v, text })));
    sel.onchange = () => setter(Number(sel.value));
    return [sel];
  }
  // on / off
  if (typeof dv === "boolean") {
    const cb = h("input", { type: "checkbox", checked: !!getter() });
    cb.onchange = () => setter(cb.checked);
    return [cb];
  }
  // one of several
  if (choices) {
    const shown = (ui.labels || {})[path] || {};  // (how a choice is shown, e.g. "General MIDI")
    const sel = h("select", {}, ...choices.map(c => h("option", { value: String(c), selected: String(getter()) === String(c),
      text: typeof c === "number" ? `track ${c}` : shown[c] || c })));
    sel.onchange = () => { const c = choices.find(x => String(x) === sel.value); setter(c); };
    return [sel];
  }
  if (typeof dv === "number") return numberControl(getter, setter, rangeFor(ui, path), Number.isInteger(dv) && !rangeFor(ui, path));
  // a number that may be left empty
  if (dv === null) {
    const t = h("input", { type: "number", value: getter() ?? "", style: "width:12em",
      placeholder: (ui.placeholders || {})[path] || "empty: random" });
    t.oninput = () => setter(t.value === "" ? null : Number(t.value));
    return [t];
  }
  const t = h("input", { type: "text", value: getter() ?? "" });
  t.oninput = () => setter(t.value);
  return [t];
}

// a row per setting: its name, its control, its help text
function fields(schema, draft, prefix, ui) {
  const out = [];
  for (const [k, dv] of Object.entries(schema)) {
    if (k.startsWith("_")) continue;
    const path = prefix ? `${prefix}.${k}` : k;
    if ((ui.hidden || []).includes(path)) continue;  // (set by another setting's control)
    const help = schema["_" + k];
    let ctl;
    if ((ui.widgets || {})[path] === "drum-keys") {
      ctl = drumKeys(draft, k, path, ui);
    } else if (dv && typeof dv === "object" && !Array.isArray(dv) && dv._open) {
      ctl = openTable(draft, k, path, ui);
    } else if (dv && typeof dv === "object" && !Array.isArray(dv)) {
      ctl = h("fieldset", { class: `sub ${layoutFor(ui, path)}` }, ...subRows(dv, draft, k, path, ui, ""));
    } else {
      ctl = h("div", { class: "ctl" }, ...control(dv, () => draft[k], v => (draft[k] = v), path, ui));
    }
    out.push(h("div", { class: "field" }, h("label", { text: humanize(k) }), ctl,
      help ? h("div", { class: "help", text: help }) : null));
  }
  return out;
}

// rows for a nested table (deeper tables flatten into "approach below", "approach above"...)
function subRows(dv, parent, k, path, ui, label) {
  if (!parent[k] || typeof parent[k] !== "object") parent[k] = clone(dv);
  const sub = parent[k];
  return Object.entries(dv).filter(([kk]) => !kk.startsWith("_")).flatMap(([kk, ddv]) => {
    const name = (label ? label + " " : "") + humanize(kk);
    if (ddv && typeof ddv === "object" && !Array.isArray(ddv)) return subRows(ddv, sub, kk, `${path}.${kk}`, ui, name);
    return [h("div", { class: "row" }, h("span", { class: "k", text: name, title: name }),
      ...control(ddv, () => sub[kk], v => (sub[kk] = v), `${path}.${kk}`, ui))];
  });
}

// a table the user can add rows to and remove rows from
function openTable(draft, k, path, ui) {
  const box = h("fieldset", { class: "sub" });
  const render = () => {
    const tbl = draft[k] || {};
    box.replaceChildren(...Object.keys(tbl).sort((a, b) => Number(a) - Number(b)).map(kk =>
      h("div", { class: "row" }, h("span", { class: "k", text: kk }),
        ...numberControl(() => tbl[kk], v => (tbl[kk] = v), rangeFor(ui, `${path}.${kk}`), false),
        h("button", { class: "small", title: "Remove", onclick: () => { delete tbl[kk]; render(); } }, "×"))),
      h("div", { class: "row" }, h("button", { class: "small", onclick: () => {
        const keys = Object.keys(tbl).map(Number).filter(n => !isNaN(n));
        tbl[String(keys.length ? Math.max(...keys) + 1 : 1)] = 0.1;
        draft[k] = tbl;
        render();
      } }, "+ add")));
  };
  render();
  return box;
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
      const ch = Number((draft.channels || {}).track_4) || 10;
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
