// The Transfer tab: Ostinato's project and the device that plays it. Ostinato holds the project; while linked,
// every change is written to the device at once. Here: the device and what it gives back, the link (and why it
// waits), per track whether Ostinato's pattern fits the device and how far the device rounds the timing; send
// what the tracks play to the device, take the device's, or put back a device's exact copy kept in an export.
import { api, toast } from "./api.js";
import { $, h } from "./dom.js";
import { act } from "./store.js";

export async function loadTransfer() {
  const box = $("#transfer");
  let r;
  try { r = await api("/api/ui/transfer"); } catch (e) { box.replaceChildren(h("div", { class: "notice", text: e.message })); return; }
  const dv = r.device;
  const redo = async (path, body, label, ask) => {
    if (ask && !confirm(ask)) return;
    if (await act(path, body, label)) loadTransfer();
  };
  // the device, and what it gives back
  const device = h("div", { class: "card transfer-device" },
    h("h3", { text: `${dv.title}${dv.firmware ? ` · ${dv.firmware}` : ""}` }),
    h("p", { class: "hint", text: !dv.writes ? "This device cannot be written to: it cannot play Ostinato's tracks."
      : dv.feedback ? "It keeps what it is given, and its own edits (steps, knobs) come back into Ostinato while linked."
      : "It plays what it is given and gives nothing back (no memory of its own: it gets the clips the tracks play when it connects)." }),
    !dv.ready ? h("p", { class: "notes", text: `Not ready: ${dv.why_not}` }) : null);
  // the link
  const linkText = { on: "Linked: every change is written to the device at once.", waits: `Waiting: ${r.why}`,
    off: `Off: ${r.why || "no device"}` }[r.link] || r.link;
  const link = h("div", { class: `card transfer-link ${r.link}` },
    h("div", { class: "row" },
      h("span", { class: `tag ${r.link === "on" ? "ok" : "warn"}`, text: r.link === "on" ? "linked" : r.link }),
      h("span", { text: linkText })),
    h("div", { class: "row" },
      h("button", { class: "primary", disabled: !r.can_send,
        title: r.can_send ? "The clips the tracks play onto the device (what it holds is replaced); linked"
          : "Possible when the device is ready and every track fits it",
        onclick: () => redo("/api/ui/transfer/send", {}, "Send",
          dv.reads ? "Send the clips the tracks play to the device? What the device holds now is replaced." : null) },
        "Send to device"),
      dv.reads ? h("button", { class: "ghost", disabled: !r.can_take,
        title: "The device's patterns into the clips the tracks play (what they hold is replaced; undo per track); linked",
        onclick: () => redo("/api/ui/transfer/take", {}, "Take",
          "Take the device's patterns into the clips the tracks play? What they hold is replaced (undo per track brings the notes back).") },
        "Take from device") : null));
  // a device with tracks of its own (the FM-1): which tracks of the project it plays, at most as many of each kind
  const ch = r.choice;
  const chosen = new Set(ch ? ch.chosen : []);
  const kindOf = t => (t.kind === "drums" ? "drums" : "melodic");
  const count = kind => r.tracks.filter(t => chosen.has(t.track) && kindOf(t) === kind).length;
  const choose = (t, on) => {
    on ? chosen.add(t.track) : chosen.delete(t.track);
    redo("/api/ui/transfer/tracks", { tracks: [...chosen].sort((a, b) => a - b) }, "Tracks");
  };
  const pick = t => {
    const on = chosen.has(t.track), full = count(kindOf(t)) >= ch.max[kindOf(t)];
    const cb = h("input", { type: "checkbox", checked: on, disabled: !on && full,
      title: on ? `Played on the device's track ${t.device_track}` : full
        ? `The device has ${ch.max[kindOf(t)]} ${kindOf(t) === "drums" ? "drum" : "melodic"} track(s): untick another first`
        : "Play this track on the device",
      "aria-label": `Track ${t.track} on the device` });
    cb.onchange = () => choose(t, cb.checked);
    return h("td", {}, cb, on && t.device_track ? h("span", { class: "small", text: ` → ${t.device_track}` }) : null);
  };
  const choice = ch ? h("div", { class: "card transfer-choice" },
    h("h3", { text: "Tracks the device plays" }),
    h("p", { class: "hint", text: `The device has ${ch.max.melodic} melodic and ${ch.max.drums} drum track(s): tick up to `
      + `${ch.max.melodic} melodic and ${ch.max.drums} drum track(s) of the project (Plays, below). `
      + (ch.default ? "Now: the first ones of each kind (the default)." : "Now: as chosen.") }),
    ch.default ? null : h("div", { class: "row" }, h("button", { class: "small ghost",
      onclick: () => redo("/api/ui/transfer/tracks", { tracks: null }, "Tracks") }, "Back to the default"))) : null;
  // per track: does it fit, and how far is the timing rounded
  const row = t => {
    const lim = t.limits;
    return h("tr", { class: t.fits ? "nofit" : "" },
      ch ? pick(t) : null,
      h("td", {}, h("strong", { text: String(t.track) }), ` ${t.sound || ""}`),
      h("td", { text: `${t.steps ?? "?"} × ${t.grid ?? "?"}` + (t.notes_max > 1 ? ` · up to ${t.notes_max} notes` : "") }),
      h("td", { class: "small", text: !lim ? "—" : `${lim.max_steps ?? "any"} steps · ${lim.grids.join(" ")} · ${lim.max_notes} notes` }),
      h("td", { class: t.fits ? "diff" : "same", text: !t.on_device ? "not played on this device" : t.fits ? t.fits : "fits" }),
      h("td", { class: "small", text: !lim ? "—" : lim.offset_unit == null ? "exact"
        : t.timing ? `rounded to ${+lim.offset_unit.toFixed(3)}% steps: up to ${t.timing}% off` : `${+lim.offset_unit.toFixed(3)}% steps: as is` }));
  };
  const tracks = h("table", { class: "states-list transfer-tracks" },
    h("thead", {}, h("tr", {}, ...[...(ch ? ["Plays"] : []), "Track", "Ostinato's pattern", "The device takes", "Fits", "Timing"]
      .map(x => h("th", { text: x })))),
    h("tbody", {}, ...r.tracks.map(row)));
  // a device's exact copy, kept in an export of the project (a file)
  const ask = text => { const p = prompt(text); return p && p.trim() ? p.trim() : null; };
  const backups = dv.exact ? h("div", { class: "card" },
    h("h3", { text: "The device's own copy" }),
    h("p", { class: "hint", text: "An export of the project (a file) can keep the device's own copy of its project, "
      + "byte for byte: it holds what Ostinato does not model. Putting it back replaces everything on the device (the "
      + "song must be stopped); Ostinato then takes it." }),
    h("div", { class: "row" },
      h("button", { onclick: () => { const p = ask("Export the project, with the device's exact copy, to (a .json file path)");
        if (p) redo("/api/ui/states/save", { name: p, exact: true, overwrite: true }, "Export"); },
        title: "Export the project to a file, with the device's exact copy of its project" },
        "Export with the device's exact copy…"),
      h("button", { class: "small ghost", onclick: () => { const p = ask("The file with the exact copy (a .json file path)");
        if (p) redo("/api/ui/transfer/restore", { name: p }, "Restore",
          `Put the device's exact copy kept in "${p}" back onto the device? Everything on it is replaced.`); } },
        "Put an exact copy back…"))) : null;
  box.replaceChildren(device, link, ...(choice ? [choice] : []), h("h3", { text: "Tracks" }), tracks, backups || h("div"));
}

// (kept fresh while the tab is shown)
export function refreshTransfer() {
  const tab = document.getElementById("tab-transfer");
  if (tab && !tab.hidden) loadTransfer().catch(e => toast(e.message, true));
}
