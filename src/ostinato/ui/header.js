// The header: the device, play / stop, the tempo, restart / close the device.
import { useEffect, useRef } from "preact/hooks";
import { signal, useSignal } from "@preact/signals";
import { html } from "./html.js";
import { act, isVirtual, projectOp, serverError, state } from "./store.js";
import { MainMenu } from "./mainmenu.js";

// the line next to the dot: which device, or what the server is doing
function deviceText(st) {
  if (serverError.value) return `the device server does not answer (${serverError.value})`;
  if (!st) return "connecting to the device server…";
  const s = st.status || {};
  if (s.connected) return `${st.backend} · ${s.firmware} · ${s.port}`;
  if (isVirtual(st)) return `${st.backend} · ${s.sync}`;
  return s.fresh ? "no device yet: choose one" : "the device is closed";
}

// the whole header; drawn again with every poll
export function Header() {
  const st = state.value;
  const s = (st && st.status) || {};
  const connected = !!s.connected;
  const virtual = !!(st && isVirtual(st));
  // green: connected, amber: starting, grey: closed
  const dot = serverError.value || !st ? "" : connected ? "on" : virtual ? "wait" : "";
  return html`
    <div class="brand"><span class="mark" aria-hidden="true">𝄆</span> Ostinato</div>
    <${MainMenu} />
    <div class="device"><span class="dot ${dot}"></span><span>${deviceText(st)}</span>
      ${st && st.link && st.link.link === "waits" && html`<span class="tag warn link-tag" title=${st.link.why || ""}>not linked</span>`}
      ${st && st.link && st.link.link === "confirm" && html`
        <button class="tag warn link-tag" title=${st.link.why || ""} onClick=${() => (linkHidden.value = "")}>
          not linked: confirm…</button>`}
      ${st && st.project && html`<${OtherDevices} st=${st} />`}</div>
    ${st && st.link && st.link.link === "confirm" && st.link.consent && html`<${LinkDialog} st=${st} />`}
    <div class="top-actions">
      <!-- play / stop -->
      ${st && st.playing != null && html`
        <button class="ghost play ${st.playing ? "on" : ""}" aria-pressed=${!!st.playing}
          title="Start / stop the playback: every track plays its chosen clip, from the first beat (Stop keeps them chosen)"
          onClick=${() => act("/api/ui/transport", { action: st.playing ? "stop" : "play" }, "Play / stop")}>
          ${st.playing ? "■ Stop" : "▶ Play"}</button>`}
      ${!!(st && st.playing && st.project && st.project.tracks.length && st.project.tracks.every(t => t.stopped)) && html`
        <span class="silent-note" title="Every track is stopped: start a clip or a scene (Session tab), or Stop">
          all tracks stopped</span>`}
      <!-- the tempo -->
      ${st && st.tempo && html`<${Tempo} st=${st} editable=${!!st.tempo_range && connected} />`}
      <!-- the device: start it again, or close it -->
      ${st && !s.fresh && (virtual && connected
        ? html`<button class="ghost" title="Close the device (Ostinato's patterns are kept)"
            onClick=${() => act("/api/ui/disconnect", {}, "Close")}>Close</button>`
        : html`<button class="ghost" title="Start the device the settings choose (again)"
            onClick=${() => act("/api/ui/virtual", {}, "Start")}>${virtual ? "Restart" : "Start"}</button>`)}
    </div>`;
}

// the other devices, to switch to (Ableton Live is only written to once the user confirms it: LinkDialog)
function OtherDevices({ st }) {
  const others = (st.devices || []).filter(d => d.title !== st.backend);
  return others.map(d => html`
    <button key=${d.id} class="ghost small" title=${d.id === "virtual"
        ? "Play the project on the virtual device (General MIDI sounds on this computer)"
        : `Connect ${d.title}: nothing is written there before you confirm it`}
      onClick=${() => act("/api/ui/virtual", { device: d.id }, d.title)}>${d.id === "virtual" ? "Use the virtual device" : `Connect ${d.title}…`}</button>`);
}

// the dialog closed with "Not now": for which set (its marker and clips), so another one asks again
const linkHidden = signal("");
const consentKey = c => JSON.stringify([c.relation, c.marker, c.replaced]);

// Ableton Live is connected and waits for the user: what its set has, and what confirming does
function LinkDialog({ st }) {
  const c = st.link.consent;
  const box = useRef(null);
  const key = consentKey(c);
  const hidden = linkHidden.value === key;
  const busy = useSignal(false);
  useEffect(() => { if (!hidden && box.current && !box.current.open) box.current.showModal(); }, [hidden]);
  if (hidden) return null;
  const project = st.project.name;
  const run = async f => { busy.value = true; await f(); busy.value = false; };
  const later = () => { linkHidden.value = key; };
  const title = { same: "Connect this Live set?", other: "This Live set belongs to another project",
                  unmarked: "Replace clips in this Live set?", empty: "Write the project into Live?" }[c.relation];
  return html`
    <dialog class="save-as link-dialog" ref=${box} onCancel=${later} onClose=${later}>
      <h3>${title || "Confirm Ableton Live"}</h3>
      <p>${c.text}</p>
      ${c.replaced.length > 0 && html`
        <ul class="hint">${c.tracks.filter(t => c.replaced.includes(t.track)).map(t => html`
          <li key=${t.track}>MIDI track ${t.track} (${t.name}): ${t.clip.name || "a clip"}${
            t.clip.notes != null ? `, ${t.clip.notes} notes` : ""}</li>`)}</ul>`}
      <p class="hint">In Live, open the set you saved for "${project}", or start an empty one (File, New Live Set);
        Ostinato asks again when Live connects.</p>
      <div class="dialog-buttons">
        <button type="button" class="ghost" disabled=${busy.value}
          title="Leave Live alone: the project plays on the virtual device"
          onClick=${() => run(() => act("/api/ui/virtual", { device: "virtual" }, "Virtual device"))}>Use the virtual device</button>
        <button type="button" class="ghost" onClick=${later} title="Leave Live connected, not written to">Not now</button>
        ${c.open && html`
          <button type="button" class="ghost" disabled=${busy.value}
            title=${`Open the project "${c.open}" in Ostinato; Live is written to once you confirm again`}
            onClick=${() => run(() => projectOp("open", { name: c.open }, "Open project"))}>Open "${c.open}"</button>`}
        <button type="button" class=${c.relation === "same" || c.relation === "empty" ? "primary" : "danger"}
          disabled=${busy.value} onClick=${() => run(() => act("/api/ui/link/confirm", {}, "Connect Live"))}>
          ${c.relation === "same" || c.relation === "empty" ? "Connect" : `Write "${project}" into Live`}</button>
      </div>
    </dialog>`;
}

// a tempo as text, at most two decimals
const bpmText = v => String(Math.round(v * 100) / 100);

// A number field where the device lets us set the tempo, else only shown. It follows the device, except while it
// holds a number typed here that is not sent yet (the draft).
function Tempo({ st, editable }) {
  const draft = useSignal(null);
  const timer = useRef(0);
  const sending = useRef(false);

  // send after a short pause: the arrows and spin buttons change at every step
  const later = () => { clearTimeout(timer.current); timer.current = setTimeout(send, 250); };
  // send the draft, unless it is empty or the tempo already
  const send = async () => {
    clearTimeout(timer.current);
    const sent = draft.value;
    if (sent === null || sending.current) return;
    if (sent === "" || Number(sent) === state.value.tempo) { draft.value = null; return; }
    sending.current = true;
    await act("/api/ui/tempo", { bpm: Number(sent) }, "Tempo");
    sending.current = false;
    if (draft.value === sent) draft.value = null;
    else if (draft.value !== null) later();  // (changed meanwhile)
  };
  // Enter sends now, Escape puts the device's tempo back
  const onKeyDown = e => {
    if (e.key === "Enter") send();
    else if (e.key === "Escape") {
      clearTimeout(timer.current);
      draft.value = null;
      e.target.value = bpmText(st.tempo);
      e.target.select();
    }
  };

  const note = st.tempo_note || "";
  const r = st.tempo_range;
  return html`
    <label class="tempo ${note ? "noted" : ""}" title=${note}><span>♩ =</span>
      ${editable
        ? html`<input type="number" inputmode="numeric" aria-label="Tempo in BPM"
            min=${r.min} max=${r.max} step=${r.step}
            title=${`Tempo in BPM (${r.min} to ${r.max})` + (note ? ` · ${note}` : "")}
            value=${draft.value ?? bpmText(st.tempo)}
            onInput=${e => (draft.value = e.target.value)} onChange=${later} onBlur=${send} onKeyDown=${onKeyDown} />`
        : html`<span>${bpmText(st.tempo)}</span>`}
    </label>`;
}
