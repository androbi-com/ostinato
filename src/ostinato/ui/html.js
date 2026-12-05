// Preact's JSX-like templates without a build step: html`<${Component} prop=${value}>...<//>`
import { h } from "preact";
import { useEffect, useRef, useState } from "preact/hooks";
import htm from "htm";

export const html = htm.bind(h);

// A number field that keeps what is typed: the page's polls draw it again with the device's value, which must not
// replace the text being typed. Tab, Enter, leaving it or its arrows commit it: onCommit(number) says whether it was
// taken (false: the device's value comes back). Escape puts the device's value back. Other props go to the <input>.
export function NumberField({ value, onCommit, ...rest }) {
  const [draft, setDraft] = useState(null);  // (the text typed, until it is committed and the value follows)
  const shown = useRef(value);
  const timer = useRef(0);
  useEffect(() => {  // (the device's value changed: show it)
    if (value !== shown.current) { shown.current = value; setDraft(null); }
  }, [value]);
  useEffect(() => () => clearTimeout(timer.current), []);
  const commit = e => {
    const text = e.target.value;
    if (draft === null) return;
    const v = Number(text);
    const ok = text !== "" && Number.isFinite(v) && v !== value && onCommit(v) !== false;
    clearTimeout(timer.current);
    if (!ok) { setDraft(null); e.target.value = String(value ?? ""); return; }
    timer.current = setTimeout(() => setDraft(null), 3000);  // (the value did not follow: the device's again)
  };
  const onKeyDown = e => {
    if (e.key === "Escape") { setDraft(null); e.target.value = String(value ?? ""); e.target.select(); }
  };
  return html`<input type="number" ...${rest} value=${draft ?? value}
    onInput=${e => setDraft(e.target.value)} onChange=${commit} onKeyDown=${onKeyDown} />`;
}
