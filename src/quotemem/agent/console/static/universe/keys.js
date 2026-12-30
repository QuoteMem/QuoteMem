/* The view owns commands. Editors, lists and dialogs keep their own keyboard. */
const fields = "input, textarea, select, iframe, dialog, [role=dialog], [role=textbox]," +
  " [role=searchbox], [role=combobox]";
export function editing(ev) {
  const node = ev.composedPath?.()[0] || ev.target;
  return node?.isContentEditable || node?.closest?.(fields);
}

// An IME may supply only the physical key. Ordinary shortcuts follow the typed layout.
export function shortcut(ev) {
  if (ev.defaultPrevented || ev.metaKey || ev.ctrlKey || ev.altKey || editing(ev)) { return ""; }
  const { key, code } = ev;
  if (key === "Process" || key === "Unidentified" || ev.keyCode === 229 || ev.isComposing) {
    if (/^Key[A-Z]$/.test(code)) { return code.slice(3).toLowerCase(); }
    if (/^Digit[0-9]$/.test(code)) { return code.slice(5); }
    if (code === "Space") { return " "; }
    if (code && code !== "Unidentified") { return code; }
  }
  return key?.length === 1 ? key.normalize("NFKC").toLowerCase() : key;
}

// Movement follows the physical layout, including during composition. Remote
// desktops and on-screen keyboards can supply a typed letter without a code.
export function placeOf(ev) {
  if (ev.key === "Escape" || ev.key === " ") { return ev.key === " " ? "Space" : ev.key; }
  if (ev.code && ev.code !== "Unidentified") { return ev.code; }
  const key = shortcut(ev);
  return /^[a-z]$/.test(key) ? "Key" + key.toUpperCase() : key;
}

// Cancel before the first edit. An IME's later composition updates may be noncancelable.
export function guardText(ev) {
  if (editing(ev)) { return; }
  ev.preventDefault();
  // Blink can still insert at the previous editor's caret after focus has moved.
  window.getSelection()?.removeAllRanges();
}
