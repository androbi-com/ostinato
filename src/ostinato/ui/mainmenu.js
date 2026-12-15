// The main menu, in the header: the project (its name; new, open, save as) and the project's key. The projects
// folder's offer shows under the header while it is due.
import { useEffect, useRef } from "preact/hooks";
import { signal } from "@preact/signals";
import { html } from "./html.js";
import { act, projectOp, state } from "./store.js";
import { FolderOffer, KeyFields, SaveAsDialog, saveAsOpen } from "./clip.js";

const open = signal(false);

export function MainMenu() {
  const st = state.value;
  const project = st && st.project;
  if (!project) return null;
  return html`
    <div class="main-menu">
      <button class="main-menu-button" aria-haspopup="menu" aria-expanded=${open.value}
        title="The project: new, open, save as; its key" onClick=${() => (open.value = !open.value)}>
        <span class="burger" aria-hidden="true">☰</span>
        <span class="project-name" title=${`${project.folder}\\${project.name}`}>${project.name}</span></button>
      ${open.value && html`<${MenuPanel} project=${project} keys=${st.keys} />`}
      ${saveAsOpen.value && html`<${SaveAsDialog} project=${project} />`}
    </div>`;
}

// the projects folder's offer: under the header, whatever the tab
export function MenuNotices() {
  const st = state.value;
  const project = st && st.project;
  return project && project.offer_folder ? html`<${FolderOffer} project=${project} />` : null;
}

function MenuPanel({ project, keys }) {
  const box = useRef(null);
  useEffect(() => {
    const close = e => { if (!box.current || !box.current.contains(e.target)) open.value = false; };
    const esc = e => { if (e.key === "Escape") open.value = false; };
    setTimeout(() => document.addEventListener("pointerdown", close), 0);
    document.addEventListener("keydown", esc);
    box.current && box.current.querySelector("button")?.focus();
    return () => { document.removeEventListener("pointerdown", close); document.removeEventListener("keydown", esc); };
  }, []);
  const done = f => () => { open.value = false; f(); };
  const others = project.projects.filter(n => n !== project.name);
  const newProject = () => {
    const n = prompt("Name of the new project (empty: a name is chosen)");
    if (n !== null) projectOp("new", { name: n.trim() }, "New project");
  };
  const k = keys && keys.shared;
  return html`
    <div class="main-menu-panel" role="menu" ref=${box}>
      <div class="mm-section">Project <strong>${project.name}</strong>${project.unsaved && html`
        <span class="hint" title="Kept as a project once you change it"> (empty, not kept yet)</span>`}</div>
      ${project.last && html`
        <button role="menuitem" onClick=${done(() => projectOp("open", { name: project.last }, "Open project"))}
          title="The project used last time">Reopen "${project.last}"</button>`}
      <button role="menuitem" onClick=${done(newProject)} title="An empty project with one track and one empty clip">New project…</button>
      <button role="menuitem" onClick=${done(() => (saveAsOpen.value = true))}
        title="This project, or only some of its scenes, as a new project (this one stays as it is)">Save as…</button>
      <div class="mm-section">Open</div>
      ${others.length ? html`<div class="mm-list">${others.map(n => html`
          <button key=${n} role="menuitem" onClick=${done(() => projectOp("open", { name: n }, "Open project"))}>${n}</button>`)}</div>`
        : html`<div class="hint mm-none">No other projects in ${project.folder}</div>`}
      ${k && html`
        <div class="mm-section">Key</div>
        <div class="mm-key" title="The project's key: every clip has it unless it has its own (Edit view); the algorithms keep to it, staffs show it">
          <${KeyFields} keys=${keys} root=${k.root} scale=${k.scale} label="The project's key"
            onChange=${(r, s) => act("/api/ui/key", r !== null ? { root: r } : { scale: s }, "Key")} /></div>`}
    </div>`;
}
