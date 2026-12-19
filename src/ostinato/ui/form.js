// Forms built from a setup's defaults (also its schema) and their _ui hints: the Settings tab's cards and an
// algorithm's options before a run. A form edits a draft (a copy of the values); saving it is the caller's.
import { h, s } from "./dom.js";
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

// the same for an algorithm's options before a run, whose places stay put (a controller's knobs are numbered by them):
// a setting that does not matter now is shown out of use, saying when it would, instead of hidden
export function offIf(container, draft, ui) {
  for (const [path, cond] of Object.entries(ui.show_if || {})) {
    const el = [...container.querySelectorAll(".field")].find(f => f.dataset.path === path);
    if (!el) continue;
    const on = Object.entries(cond).every(([p, v]) => (Array.isArray(v) ? v : [v]).includes(getPath(draft, p)));
    if (el.dataset.title === undefined) el.dataset.title = el.title || "";
    el.classList.toggle("off", !on);
    for (const c of el.children) if (c.tagName !== "LABEL") c.inert = !on;
    const when = Object.entries(cond).map(([p, v]) => `${humanize(p)} ${(Array.isArray(v) ? v : [v]).join(" / ")}`);
    el.title = on ? el.dataset.title : `Only with ${when.join(" and ")}` + (el.dataset.title ? `. ${el.dataset.title}` : "");
  }
}

// a choice changed elsewhere (a controller's knob): its list shown open under it, the choice marked among its
// neighbours, until `ms` pass without another change or another option changes (one list at a time; a field that is
// not a list of choices: none shown, the last one closed)
let peeked = null;
export function peekChoice(container, path, ms = 3000) {
  closePeek();
  const field = [...container.querySelectorAll(".field")].find(f => f.dataset.path === path);
  const knob = field && field.querySelector(".choice-knob");
  if (knob) {  // (an endless knob shows its neighbours anyway: it lights up for a moment instead)
    knob.classList.add("peeked");
    peeked = { list: { remove: () => knob.classList.remove("peeked") }, timer: setTimeout(closePeek, ms) };
    return;
  }
  const sel = field && field.querySelector("select");
  if (!sel) return;
  const list = h("div", { class: "peek", role: "listbox", "aria-label": `${humanize(path)}, changed on a controller` },
    ...[...sel.options].map(o => h("div", { class: "peek-item" + (o.selected ? " on" : ""), role: "option",
      "aria-selected": o.selected ? "true" : "false", text: o.textContent })));
  sel.after(list);
  const on = list.querySelector(".on");
  if (on) list.scrollTop = on.offsetTop - (list.clientHeight - on.offsetHeight) / 2;  // (the choice in the middle)
  peeked = { list, timer: setTimeout(closePeek, ms) };
}
export function closePeek() {
  if (!peeked) return;
  clearTimeout(peeked.timer);
  peeked.list.remove();
  peeked = null;
}

// an algorithm's options (fields' elements) at their knobs: groups of 4 numbered places (a controller's two rows of
// 8), each option always at its place (knobs: the option at each, null: none); the options no knob turns (a text...)
// after them, unnumbered
export function knobGrid(els, knobs) {
  const byPath = new Map(els.map(e => [e.dataset.path, e]));
  const last = knobs.reduce((m, p, i) => (p && byPath.has(p) ? i : m), -1);
  const placed = new Set();
  const groups = [];
  for (let g = 0; g * 4 <= last; g++) {
    const cells = [];
    for (let i = g * 4; i < g * 4 + 4; i++) {
      const n = h("span", { class: "knob-n", text: String(i + 1), title: `Knob ${i + 1} on a controller` });
      const el = knobs[i] && byPath.get(knobs[i]);
      if (el) {
        placed.add(el);
        el.classList.add("knob");
        el.querySelector("label").prepend(n, " ");
        cells.push(el);
      } else {
        cells.push(h("div", { class: "field knob empty", "aria-hidden": "true" }, h("label", {}, n, " —")));
      }
    }
    groups.push(h("div", { class: "knob-group", role: "group", "aria-label": `Knobs ${g * 4 + 1} to ${g * 4 + 4}` }, ...cells));
  }
  const rest = els.filter(e => !placed.has(e));
  return [...groups, ...(rest.length ? [h("div", { class: "knob-extra" }, ...rest)] : [])];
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

// A number in a range as a value box you drag (up: more), scroll, or step with the arrow keys; double-click to type.
// A fill behind the number shows where it is in its range. Changes send "input" (as it moves) and "change" (when done).
// empty (a text): the value may be left empty (null), one step below the range, shown as that text.
export function dragBox(get0, set0, range, isInt, empty = null) {
  const [lo0, hi, step] = range.map(Number);
  const lo = empty == null ? lo0 : lo0 - step;  // (the "empty" notch)
  const get = empty == null ? get0 : () => get0() ?? lo;
  const set = empty == null ? set0 : v => set0(v <= lo + step / 2 ? null : v);
  const digits = isInt ? 0 : Math.max(0, -Math.floor(Math.log10(step) + 1e-9));
  const clamp = v => Math.min(hi, Math.max(lo, Math.round((v - lo) / step) * step + lo));
  const text = v => (v == null ? "" : empty != null && v <= lo + step / 2 ? empty : Number(v).toFixed(digits));
  // (no title of its own: the field's, what the value does, shows on it)
  const box = h("div", { class: "drag-box", tabindex: "0", role: "spinbutton", "aria-valuemin": lo,
    "aria-valuemax": hi });
  const fill = h("span", { class: "fill" });
  const shown = h("span", { class: "v" });
  box.append(fill, shown);
  const draw = () => {
    const v = get();
    shown.textContent = text(v);
    box.classList.toggle("empty", empty != null && v <= lo + step / 2);
    fill.style.width = `${v == null ? 0 : ((v - lo) / ((hi - lo) || 1)) * 100}%`;
    box.setAttribute("aria-valuenow", v ?? "");
  };
  const put = (v, done) => {
    v = clamp(v);
    if (isInt) v = Math.round(v); else v = Number(v.toFixed(digits));
    if (v !== get()) { set(v); draw(); box.dispatchEvent(new Event("input", { bubbles: true })); }
    if (done) box.dispatchEvent(new Event("change", { bubbles: true }));
  };
  const cur = () => Number(get() ?? lo);
  // drag: a step every 8 px (Shift: every 24), from where it started
  let y0 = null, v0 = 0, moved = false;
  box.addEventListener("pointerdown", e => {
    if (e.button !== 0 || box.querySelector("input")) return;
    y0 = e.clientY; v0 = cur(); moved = false;
    box.setPointerCapture(e.pointerId);
    box.classList.add("dragging");
    e.preventDefault();
    box.focus();
  });
  box.addEventListener("pointermove", e => {
    if (y0 === null) return;
    const n = Math.trunc((y0 - e.clientY) / (e.shiftKey ? 24 : 8));
    if (n) moved = true;
    put(v0 + n * step, false);
  });
  const end = () => {
    if (y0 === null) return;
    y0 = null;
    box.classList.remove("dragging");
    if (moved) box.dispatchEvent(new Event("change", { bubbles: true }));
  };
  box.addEventListener("pointerup", end);
  box.addEventListener("pointercancel", end);
  // scroll: a step a notch (while the pointer is on it)
  box.addEventListener("wheel", e => {
    e.preventDefault();
    put(cur() + (e.deltaY < 0 ? step : -step), true);
  }, { passive: false });
  box.addEventListener("keydown", e => {
    const k = { ArrowUp: 1, ArrowRight: 1, ArrowDown: -1, ArrowLeft: -1, PageUp: 10, PageDown: -10 }[e.key];
    if (k) { e.preventDefault(); put(cur() + k * step, true); }
    else if (e.key === "Home") { e.preventDefault(); put(lo, true); }
    else if (e.key === "End") { e.preventDefault(); put(hi, true); }
    else if (e.key === "Enter") { e.preventDefault(); type(); }
  });
  // type a value: Enter or leaving keeps it, Escape does not
  const type = () => {
    const t = h("input", { type: "number", min: lo0, max: hi, step, value: get0() == null ? "" : text(get()),
      placeholder: empty ?? "" });
    let gone = false;
    const close = keep => {
      if (gone) return;
      gone = true;
      if (keep && t.value === "" && empty != null) put(lo, true);
      else if (keep && t.value !== "" && Number.isFinite(Number(t.value))) put(Number(t.value), true);
      t.remove();
      shown.hidden = false;
      box.focus();
    };
    t.addEventListener("keydown", e => {
      e.stopPropagation();
      if (e.key === "Enter") close(true); else if (e.key === "Escape") close(false);
    });
    t.addEventListener("blur", () => close(true));
    t.addEventListener("pointerdown", e => e.stopPropagation());
    t.addEventListener("input", e => e.stopPropagation());  // (the form hears it when it is kept)
    t.addEventListener("change", e => e.stopPropagation());
    shown.hidden = true;
    box.append(t);
    t.focus();
    t.select();
  };
  box.addEventListener("dblclick", type);
  draw();
  return box;
}

// One of several choices as an endless knob: a tick for each choice round the whole knob, the pointer at the one
// chosen, and after the last comes the first again. Under it the names in a row that slides along (the choice in the
// middle, its neighbours either side, round and round); a click on a name chooses it. Drag up (the next) or down, scroll,
// or step with the arrow keys. Changes send "input" (as a drag moves) and "change" (when done).
// texts: how each choice is shown
export function choiceKnob(choices, texts, get, set) {
  const n = choices.length;
  const idx = () => Math.max(0, choices.findIndex(c => String(c) === String(get())));
  const at = a => polar(20, 20, 18, a);
  const ticks = choices.map((_, i) => { const [x, y] = at(360 * i / n); return s("circle", { class: "ck-tick", cx: x, cy: y, r: 1.4 }); });
  const rot = s("g", { class: "ck-rot" }, s("circle", { class: "ck-cap", cx: 20, cy: 20, r: 13 }),
    s("line", { class: "ck-ptr", x1: 20, y1: 9.5, x2: 20, y2: 15 }));
  const svg = s("svg", { viewBox: "0 0 40 40", width: 40, height: 40, "aria-hidden": "true" }, ...ticks, rot);
  // the row: enough copies of the names that it never runs out either side; it slides to the next copy, then is put
  // back in the middle copy unseen
  const copies = 2 * Math.ceil(6 / n) + 1, mid = Math.floor(copies / 2);
  const names = Array.from({ length: copies * n }, (_, j) => h("span", { text: texts[j % n] }));
  const strip = h("div", { class: "ck-strip" }, ...names);
  const rail = h("div", { class: "ck-rail" }, strip);
  const knob = h("div", { class: "ck-knob", tabindex: "0", role: "slider", "aria-valuemin": 1, "aria-valuemax": n }, svg);
  const box = h("div", { class: "choice-knob" }, knob, rail);
  let i = idx(), turned = 360 * i / n, pos = mid * n + i;
  const place = animate => {
    strip.classList.toggle("still", !animate);
    const sp = names[pos];
    strip.style.transform = `translateX(${rail.clientWidth / 2 - sp.offsetLeft - sp.offsetWidth / 2}px)`;
  };
  strip.addEventListener("transitionend", e => {
    if (e.target !== strip || pos >= mid * n && pos < (mid + 1) * n) return;
    pos = mid * n + i;
    place(false);
  });
  const draw = animate => {
    rot.style.transform = `rotate(${turned}deg)`;
    ticks.forEach((t, k) => t.classList.toggle("on", k === i));
    names.forEach((sp, j) => sp.classList.toggle("on", j % n === i));
    knob.setAttribute("aria-valuenow", i + 1);
    knob.setAttribute("aria-valuetext", texts[i]);
    if (rail.isConnected) place(animate);
    else requestAnimationFrame(() => place(false));  // (not laid out yet: once it is)
  };
  // by d steps (round and round): the knob turns that way, the row slides as far
  const step = (d, ev) => {
    if (!d) return;
    i = ((i + d) % n + n) % n;
    turned += 360 * d / n;
    pos += d;
    set(choices[i]);
    draw(true);
    box.dispatchEvent(new Event(ev, { bubbles: true }));
  };
  names.forEach((sp, j) => sp.addEventListener("click", () => step(j - pos, "change")));
  // drag: a step every 14 px, from where it started
  let y0 = null, done = 0;
  knob.addEventListener("pointerdown", e => {
    if (e.button !== 0) return;
    y0 = e.clientY; done = 0;
    try { knob.setPointerCapture(e.pointerId); } catch { /* (not a real pointer) */ }
    knob.classList.add("turning");
    knob.focus();
    e.preventDefault();
  });
  knob.addEventListener("pointermove", e => {
    if (y0 === null) return;
    const want = Math.trunc((y0 - e.clientY) / 14);
    step(want - done, "input");
    done = want;
  });
  const end = () => {
    if (y0 === null) return;
    y0 = null;
    knob.classList.remove("turning");
    if (done) box.dispatchEvent(new Event("change", { bubbles: true }));
  };
  knob.addEventListener("pointerup", end);
  knob.addEventListener("pointercancel", end);
  // scroll: a step a notch (a touchpad's small ones added up)
  let wheel = 0;
  box.addEventListener("wheel", e => {
    e.preventDefault();
    wheel += e.deltaY;
    if (Math.abs(wheel) >= 40 || e.deltaMode) { step(wheel < 0 ? 1 : -1, "change"); wheel = 0; }
  }, { passive: false });
  knob.addEventListener("keydown", e => {
    const d = { ArrowUp: 1, ArrowRight: 1, ArrowDown: -1, ArrowLeft: -1 }[e.key];
    if (d) { e.preventDefault(); step(d, "change"); }
  });
  draw(false);
  return box;
}
// a point at an angle (degrees, 0 up, clockwise) and a distance from a centre
const polar = (cx, cy, r, a) => [cx + r * Math.sin(a * Math.PI / 180), cy - r * Math.cos(a * Math.PI / 180)];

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
    const text = c => shown[c] ?? (typeof c === "number" && Number.isInteger(c) ? `track ${c}` : String(c));
    // (an algorithm's options: an endless knob)
    if (ui.drag && list.length > 1) return [choiceKnob(list, list.map(text), getter, setter)];
    const sel = h("select", {}, ...list.map(c => h("option", { value: String(c), selected: String(cur) === String(c),
      text: shown[c] ?? (typeof c === "number" && Number.isInteger(c) ? `track ${c}` : String(c)) })));
    sel.onchange = () => { const c = list.find(x => String(x) === sel.value); setter(c); };
    return [sel];
  }
  // a number in a range: a drag box (ui.drag: all of them, e.g. an algorithm's options; or the "drag" widget hint)
  const drag = rangeFor(ui, path) && (ui.drag || (ui.widgets || {})[path] === "drag");
  // (whole numbers by the range's steps: a default of 0 may be a fraction's)
  const whole = r => Number.isInteger(Number(r[0])) && Number.isInteger(Number(r[2]));
  if (typeof dv === "number" && drag) return [dragBox(getter, setter, rangeFor(ui, path), whole(rangeFor(ui, path)))];
  if (dv === null && drag) {
    return [dragBox(getter, setter, rangeFor(ui, path), whole(rangeFor(ui, path)),
      String((ui.placeholders || {})[path] || "empty").replace(/^empty: /, ""))];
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
// for the _ui "widgets" hints, opts.help: false leaves the help texts out, opts.drag: numbers in a range as drag boxes
export function fields(schema, draft, prefix, ui, opts = {}) {
  if (opts.drag) ui = { ...ui, drag: true };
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
    const first = ctl.querySelector("select, input, [role=spinbutton], [role=slider]");  // (named for screen readers)
    if (first && !first.getAttribute("aria-label")) first.setAttribute("aria-label", humanize(k));
    // (without the help below it: what the value does shows over the whole field, its control included)
    out.push(h("div", { class: "field", "data-path": path, title: opts.help === false ? schema["_" + k] : null },
      h("label", { text: humanize(k) }), ctl,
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
    return [h("div", { class: "row", title: dv["_" + kk] || null }, h("span", { class: "k", text: name, title: dv["_" + kk] || name }),
      ...control(ddv, () => sub[kk], v => (sub[kk] = v), `${path}.${kk}`, ui, root))];
  });
}

// a table the user can add rows to and remove rows from: numbers by number (e.g. probabilities by count), or texts by
// name (e.g. progressions by name: the name and the text both editable)
function openTable(draft, k, path, ui, dv) {
  const box = h("fieldset", { class: "sub" });
  const proto = Object.entries(dv || {}).find(([kk]) => !kk.startsWith("_"));
  const texts = proto ? typeof proto[1] === "string"
    : !!dv._texts || Object.values(draft[k] || {}).some(v => typeof v === "string");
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
        // (an entry may be an object, e.g. the instrument guide's with aliases: edited as its JSON)
        const v = h("input", { type: "text", value: typeof tbl[kk] === "string" ? tbl[kk] : JSON.stringify(tbl[kk]),
          style: "flex:1", "aria-label": `${kk}` });
        v.oninput = () => {
          let x = v.value;
          if (x.trim().startsWith("{")) { try { x = JSON.parse(x); } catch { /* (a text, until it parses) */ } }
          tbl[kk] = x;
        };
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
        ...(ui.drag && rangeFor(ui, `${path}.${kk}`)
          ? [dragBox(() => tbl[kk], v => (tbl[kk] = v), rangeFor(ui, `${path}.${kk}`), false)]
          : numberControl(() => tbl[kk], v => (tbl[kk] = v), rangeFor(ui, `${path}.${kk}`), false)),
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
