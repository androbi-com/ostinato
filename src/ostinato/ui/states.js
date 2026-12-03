// The Sequences tab: save Ostinato's sequence, the saved ones; loading one makes it Ostinato's sequence (the device
// then plays it as far as it fits).
import { api, toast } from "./api.js";
import { $, h } from "./dom.js";
import { act } from "./store.js";

// fetch the saved sequences and build the whole tab
export async function loadStates() {
  const box = $("#states");
  let r;
  try { r = await api("/api/ui/states"); } catch (e) { box.replaceChildren(h("div", { class: "notice", text: e.message })); return; }
  // the form to save Ostinato's sequence now
  const name = h("input", { type: "text", placeholder: "name, e.g. before gig", "aria-label": "Sequence name" });
  const note = h("input", { type: "text", placeholder: "note (optional)", "aria-label": "Note", class: "wide" });
  const exact = h("input", { type: "checkbox", checked: false });
  // save under this name (asks before replacing one)
  const save = async () => {
    const n = name.value.trim();
    if (!n) { toast("Give the sequence a name", true); return; }
    if (r.states.some(x => x.name === n) && !confirm(`Replace the saved sequence "${n}"?`)) return;
    const res = await act("/api/ui/states/save", { name: n, note: note.value, exact: exact.checked, overwrite: true }, "Save");
    if (res) loadStates();
  };
  const saveCard = h("div", { class: "card states-save" },
    h("h3", { text: "Save Ostinato's sequence" }),
    h("div", { class: "row" }, name, note,
      r.exact ? h("label", { class: "check", title: "Also keep the device's own copy of its project (byte for byte)" },
        exact, " with the device's exact copy") : null,
      h("button", { class: "primary", onclick: save }, "Save")));
  const shown = h("div");
  // a saved sequence as a table row, with Load, Show and Delete
  const row = x => h("tr", {},
    h("td", {}, h("strong", { text: x.name }), x.exact ? h("span", { class: "tag", text: "exact" }) : null),
    h("td", { text: x.saved_at || "" }),
    h("td", { class: "small", text: x.tracks.join(" · ") }),
    h("td", { text: x.note }),
    h("td", { class: "actions" },
      h("button", { class: "small", title: "Make it Ostinato's sequence (what is there now is saved as \"before load\")",
        onclick: async () => {
          if (!confirm(`Load "${x.name}"? It replaces Ostinato's sequence (notes, sounds, mix, tempo, keys, grooves).\n`
            + `What Ostinato has now is saved as "before load" first.`)) return;
          const res = await act("/api/ui/states/load", { name: x.name }, "Load");
          if (res) loadStates();
        } }, "Load"),
      h("button", { class: "small ghost", title: "What it holds, against Ostinato's sequence now (nothing is loaded)",
        onclick: async () => {
          try { showCard(shown, await api("/api/ui/states/show", "POST", { name: x.name })); }
          catch (e) { toast(e.message, true); }
        } }, "Show"),
      h("button", { class: "small ghost", onclick: async () => {
        if (confirm(`Delete the saved sequence "${x.name}"? This removes its file.`) &&
            await act("/api/ui/states/delete", { name: x.name }, "Delete")) loadStates(); } }, "Delete")));
  // the table, or a note that there are none
  const list = r.states.length
    ? h("table", { class: "states-list" },
        h("thead", {}, h("tr", {}, ...["Name", "Saved", "Tracks", "Note", ""].map(x => h("th", { text: x })))),
        h("tbody", {}, ...r.states.map(row)))
    : h("div", { class: "empty", text: `No saved sequences yet (they go to ${r.dir}).` });
  box.replaceChildren(saveCard, h("h3", { text: "Saved sequences" }), list, shown,
    r.loaded ? h("p", { class: "hint", text: `Last loaded: ${r.loaded.name}` }) : h("div"));
}

// a saved sequence: what it holds, and how it differs from Ostinato's sequence now
function showCard(box, x) {
  box.replaceChildren(h("div", { class: "card states-loaded" },
    h("h3", { text: x.name }),
    h("pre", { class: "summary", text: x.summary }),
    h("h4", { text: "Compared with Ostinato's sequence now" }),
    h("ul", { class: "compare" }, ...x.compare.map(c => h("li", { class: c.endsWith("as saved") ? "same" : "diff", text: c })))));
}
