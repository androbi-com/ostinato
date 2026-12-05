// Forms built from a setup's defaults (also its schema) and their _ui hints: the Settings tab's cards and an
// algorithm's options before a run. A form edits a draft (a copy of the values); saving it is the caller's.
import { h } from "./dom.js";
import { state } from "./store.js";

// a deep copy; some_name -> some name
export const clone = o => JSON.parse(JSON.stringify(o));
export const humanize = k => k.replace(/_/g, " ");

// a value in a nested object by its path ("note_range.low"), and setting one
export const getPath = (o, path) => path.split(".").reduce((x, k) => (x == null ? undefined : x[k]), o);
export function setPath(o, path, v) {
  const ks = path.split(".");
  let x = o;
  for (const k of ks.slice(0, -1)) x = x[k] && typeof x[k] === "object" ? x[k] : (x[k] = {});
  x[ks[ks.length - 1]] = v;
}

// show the settings that only matter with another's value, hide the others: _ui "show_if": {path: {other path: a
// value or a list of them}} (e.g. a custom text only when "custom" is chosen). Call after drawing and on changes.
export function showIf(container, draft, ui) {
  for (const [path, cond] of Object.entries(ui.show_if || {})) {
    const el = [...container.querySelectorAll(".field")].find(f => f.dataset.path === path);
    if (el) el.hidden = !Object.entries(cond).every(([p, v]) => (Array.isArray(v) ? v : [v]).includes(getPath(draft, p)));
  }
}

// a setting's [min, max, step] from the _ui hints, its own or its table's
export function rangeFor(ui, path) {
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

export const NOTE_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"];
// the options of a select kind: [value, text]
function selectOptions(kind) {
  if (kind === "channel") return Array.from({ length: 16 }, (_, i) => [i + 1, String(i + 1)]);
  const pitches = () => Array.from({ length: 128 }, (_, p) => [p, `${NOTE_NAMES[p % 12]}${Math.floor(p / 12) - 1} (${p})`]);
  if (kind === "note") return [[-1, "off"], ...pitches()];
  if (kind === "pitch") return pitches();  // (a note that must be one)
  return [];
}

// a setting's choices from the _ui hints ("#track": the device's tracks, but `ui.ownTrack` (a run's options on that
// track); "@name": the names in the table `name`)
function choicesFor(ui, path, root) {
  const c = (ui.choices || {})[path];
  if (!c) return null;
  const out = [];
  for (const x of c) {
    if (x === "#track") (state.value ? state.value.tracks : []).forEach(t => t.track !== ui.ownTrack && out.push(t.track));
    else if (typeof x === "string" && x.startsWith("@")) Object.keys((root || {})[x.slice(1)] || {}).forEach(n => out.push(n));
    else out.push(x);
  }
  return out;
}

// a number field, with a slider next to it when it has a range
export function numberControl(get, set, range, isInt) {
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

// the control for a value, by the kind of its default (dv); root: the whole draft (for choices from its tables)
export function control(dv, getter, setter, path, ui, root) {
  const choices = choicesFor(ui, path, root);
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
    // (a value that is not one of them, e.g. from a file: shown too)
    const cur = getter();
    const list = cur == null || choices.some(x => String(x) === String(cur)) ? choices : [cur, ...choices];
    const sel = h("select", {}, ...list.map(c => h("option", { value: String(c), selected: String(cur) === String(c),
      text: shown[c] ?? (typeof c === "number" && Number.isInteger(c) ? `track ${c}` : String(c)) })));
    sel.onchange = () => { const c = list.find(x => String(x) === sel.value); setter(c); };
    return [sel];
  }
  if (typeof dv === "number") return numberControl(getter, setter, rangeFor(ui, path), Number.isInteger(dv) && !rangeFor(ui, path));
  // a number in a range that may be left empty: a slider whose first notch (below the range) is "empty"
  if (dv === null && rangeFor(ui, path)) {
    const [lo, hi, step] = rangeFor(ui, path);
    const empty = String((ui.placeholders || {})[path] || "empty").replace(/^empty: /, "");
    const below = lo - step;
    const rng = h("input", { type: "range", min: below, max: hi, step, value: getter() ?? below });
    const out = h("span", { class: "range-value" });
    const show = () => { const v = getter(); out.textContent = v == null ? empty : String(v); out.classList.toggle("empty", v == null); };
    rng.oninput = () => { const v = Number(rng.value); setter(v <= below + step / 2 ? null : v); show(); };
    rng.onchange = rng.oninput;
    show();
    return [rng, out];
  }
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

// a row per setting: its name, its control, its help text.
// opts.only: the settings to show (paths; a table's shows it all), opts.widgets: kind -> (draft, k, path, ui) -> element
// for the _ui "widgets" hints, opts.help: false leaves the help texts out
export function fields(schema, draft, prefix, ui, opts = {}) {
  const out = [];
  const root = opts.root || draft;
  const only = opts.only ? opts.only.map(String) : null;
  for (const [k, dv] of Object.entries(schema)) {
    if (k.startsWith("_")) continue;
    const path = prefix ? `${prefix}.${k}` : k;
    if ((ui.hidden || []).includes(path)) continue;  // (set by another setting's control)
    if (only && !only.some(p => p === path || p.startsWith(path + "."))) continue;
    const help = opts.help === false ? null : schema["_" + k];
    let ctl;
    const widget = (opts.widgets || {})[(ui.widgets || {})[path]];
    if (widget) {
      ctl = widget(draft, k, path, ui);
    } else if (dv && typeof dv === "object" && !Array.isArray(dv) && dv._open) {
      ctl = openTable(draft, k, path, ui, dv);
    } else if (dv && typeof dv === "object" && !Array.isArray(dv)) {
      ctl = h("fieldset", { class: `sub ${layoutFor(ui, path)}` }, ...subRows(dv, draft, k, path, ui, "", root));
    } else {
      ctl = h("div", { class: "ctl" }, ...control(dv, () => draft[k], v => (draft[k] = v), path, ui, root));
    }
    const first = ctl.querySelector("select, input");  // (named for screen readers)
    if (first && !first.getAttribute("aria-label")) first.setAttribute("aria-label", humanize(k));
    out.push(h("div", { class: "field", "data-path": path }, h("label", { text: humanize(k), title: opts.help === false ? schema["_" + k] : null }), ctl,
      help ? h("div", { class: "help", text: help }) : null));
  }
  return out;
}

// rows for a nested table (deeper tables flatten into "approach below", "approach above"...)
function subRows(dv, parent, k, path, ui, label, root) {
  if (!parent[k] || typeof parent[k] !== "object") parent[k] = clone(dv);
  const sub = parent[k];
  return Object.entries(dv).filter(([kk]) => !kk.startsWith("_")).flatMap(([kk, ddv]) => {
    const name = (label ? label + " " : "") + humanize(kk);
    if (ddv && typeof ddv === "object" && !Array.isArray(ddv)) return subRows(ddv, sub, kk, `${path}.${kk}`, ui, name, root);
    return [h("div", { class: "row" }, h("span", { class: "k", text: name, title: name }),
      ...control(ddv, () => sub[kk], v => (sub[kk] = v), `${path}.${kk}`, ui, root))];
  });
}

// a table the user can add rows to and remove rows from: numbers by number (e.g. probabilities by count), or texts by
// name (e.g. progressions by name: the name and the text both editable)
function openTable(draft, k, path, ui, dv) {
  const box = h("fieldset", { class: "sub" });
  const proto = Object.entries(dv || {}).find(([kk]) => !kk.startsWith("_"));
  const texts = proto ? typeof proto[1] === "string" : Object.values(draft[k] || {}).some(v => typeof v === "string");
  const changed = () => box.dispatchEvent(new Event("change", { bubbles: true }));
  const render = () => {
    const tbl = draft[k] || {};
    if (texts) {
      const rename = (from, input) => {
        const to = input.value.trim();
        if (!to || to === from || to in tbl) { input.value = from; return; }
        draft[k] = Object.fromEntries(Object.entries(tbl).map(([n, v]) => [n === from ? to : n, v]));
        changed();
        render();
      };
      const name = h("input", { type: "text", placeholder: "name", style: "width:12em" });
      box.replaceChildren(...Object.keys(tbl).map(kk => {
        const n = h("input", { type: "text", value: kk, class: "k-edit", style: "width:12em", "aria-label": "Name" });
        n.onchange = e => { e.stopPropagation(); rename(kk, n); };
        const v = h("input", { type: "text", value: tbl[kk], style: "flex:1", "aria-label": `${kk}` });
        v.oninput = () => (tbl[kk] = v.value);
        return h("div", { class: "row" }, n, v,
          h("button", { class: "small", type: "button", title: "Remove", onclick: () => { delete tbl[kk]; changed(); render(); } }, "×"));
      }), h("div", { class: "row" }, name, h("button", { class: "small", type: "button", onclick: () => {
        const n = name.value.trim();
        if (!n || n in tbl) return;
        tbl[n] = "";
        draft[k] = tbl;
        changed();
        render();
      } }, "+ add")));
      return;
    }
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
