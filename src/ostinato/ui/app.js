// Ostinato's browser UI: the start of the page. Talks only to the device server's /api/ui/* (the same session as
// Claude's tools). ES modules, no build step; Preact and htm are in vendor/ (index.html maps their names).
//   store.js   what the page knows (signals), polling, actions      api.js   the HTTP API, toasts
//   header.js, mainmenu.js, grid.js (the Session tab), clip.js (its parts), groove.js (Preact components), roll.js
//   (the piano roll as SVG)
//   settings.js, transfer.js, activity.js (build their DOM with dom.js)
import { render } from "preact";
import { computed, effect } from "@preact/signals";
import { loadLog } from "./activity.js";
import { $ } from "./dom.js";
import { GridTab } from "./grid.js";
import { MenuNotices } from "./mainmenu.js";
import { Groove } from "./groove.js";
import { Header } from "./header.js";
import { html } from "./html.js";
import { loadSetups } from "./settings.js";
import { loadTransfer, refreshTransfer } from "./transfer.js";
import { poll, state } from "./store.js";
import { followPlayhead } from "./playhead.js";

// the Preact parts of the page
render(html`<${Header} />`, $("#header"));
render(html`<${MenuNotices} />`, $("#notices"));
render(html`<${GridTab} />`, $("#tab-session"));
render(html`<${Groove} />`, $("#tab-groove"));

// the activity log follows the server's log
const logVersion = computed(() => (state.value ? state.value.log_version : 0));
effect(() => { if (logVersion.value) loadLog(); });

// the tabs; settings load once (again for another device: it has others), the transfer every time
let setupsShown = null;
document.querySelectorAll(".tabs button").forEach(b => b.addEventListener("click", () => {
  document.querySelectorAll(".tabs button").forEach(x => x.setAttribute("aria-selected", x === b));
  document.querySelectorAll(".tab").forEach(t => (t.hidden = t.id !== "tab-" + b.dataset.tab));
  const device = state.value ? state.value.status.backend || "none" : "unknown";
  if (b.dataset.tab === "settings" && setupsShown !== device) { setupsShown = device; loadSetups(); }
  if (b.dataset.tab === "transfer") loadTransfer();
}));

// the notes sounding, lit in the piano rolls while it plays
followPlayhead();

// start, then keep asking
poll(true);
setInterval(poll, 900);
setInterval(refreshTransfer, 3000);  // (the Transfer tab, while shown: the link may change)
