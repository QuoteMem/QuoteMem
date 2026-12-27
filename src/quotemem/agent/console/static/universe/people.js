/* Decisions on a present-day person card. Only the selection and its version leave the page. */
import { changePerson } from "./data.js";
import { t, memoryDate } from "./i18n.js";

function spelling(memories, name) {
  if (!name) { return null; }
  for (const m of memories) {
    if (m.status === "past") { continue; }
    const offset = m.statement.indexOf(name);
    if (offset < 0 || !m.quotes.some((q) => q.text.includes(name))) { continue; }
    const start = Array.from(m.statement.slice(0, offset)).length;
    return { memory_id: m.id, start, end: start + Array.from(name).length };
  }
  return null;
}

function failure(error, op) {
  if (error.code === "photo_changed") { return "person.photos"; }
  if (error.code === "scope_denied" && op === "undo") { return "person.gone"; }
  if (error.status === 409) { return "person.stale"; }
  if (error.status === 400) { return "person.invalid"; }
  return error.status === 503 ? "person.busy" : "person.error";
}

export function personActions(panel, data, person, user, el, button) {
  if (data.raw.truncated || data.raw.pending_forget) {
    panel.append(el("p", "card-note", t("person.limited")));
    return;
  }
  const mine = data.memoriesOf(person.id);
  const others = data.entities.filter((e) => e.type === "person" && e.id !== person.id
    && e.id !== "user" && data.memoriesOf(e.id).some((m) => m.status !== "past"));
  const name = data.fullName(person.id);
  const example = (e) => {
    const facts = data.memoriesOf(e.id);
    const own = facts.find((m) => m.status !== "past" && m.about_entity_ids.length === 0);
    const fact = own || facts.find((m) => m.status !== "past" && !mine.includes(m))
      || facts.at(-1);
    return memoryDate(fact) + " · " + fact.statement;
  };
  if (others.some((e) => data.primaryText(e) === data.primaryText(person))) {
    panel.append(el("p", "card-note", example(person)));
  }
  const actions = el("div", "person-actions");
  function offer(op, key) {
    actions.append(button(t(key), () => open(op, key), "person-link", op));
  }
  if (person.undo) { offer("undo", "person.undo." + person.undo); }
  if (others.length) { offer("merge", "person.merge"); }
  if (mine.filter((m) => m.status !== "past").length > 1) { offer("part", "person.part"); }
  if (actions.childElementCount) { panel.append(actions); }

  function open(op, title) {
    const dialog = el("dialog", "person-dialog");
    dialog.setAttribute("aria-labelledby", "person-title");
    dialog.addEventListener("keydown", (event) => event.stopPropagation());
    dialog.addEventListener("close", () => dialog.remove());
    const heading = el("h2", "", t(title));
    heading.id = "person-title";
    const body = el("div", "person-body");
    const footer = el("div", "person-footer");
    const note = el("p", "person-error");
    note.setAttribute("role", "alert");
    const cancel = button(t("person.cancel"), () => dialog.close(), "btn ghost");
    const picks = el("div", "person-list");
    const input = el("input", "person-name");
    input.autocomplete = "off";
    input.spellcheck = false;
    const selected = new Set();
    let other = null;
    const review = button(t("person.review"), preview, "btn");
    const change = { op, entity_id: person.id, scope_seq: data.raw.scope_seq };
    const picked = () => mine.filter((m) => selected.has(m.id));
    function update() {
      const moved = picked();
      const active = (m) => m.status !== "past";
      review.disabled = op === "merge" ? !other
        : !moved.some(active) || !mine.some((m) => active(m) && !selected.has(m.id))
          || !spelling(moved, input.value.trim());
    }
    function pick(value, top, text, onChange) {
      const label = el("label", "person-choice");
      const box = el("input");
      box.type = op === "merge" ? "radio" : "checkbox";
      box.name = "person-choice";
      box.value = value;
      box.onchange = () => { onChange(box.checked); update(); };
      const lines = el("span");
      lines.append(el("strong", "", top), el("span", "", text));
      label.append(box, lines);
      picks.append(label);
    }
    if (op === "merge") {
      for (const e of others) {
        pick(e.id, data.fullName(e.id), example(e), () => { other = e; });
      }
    } else if (op === "part") {
      for (const m of mine) {
        pick(m.id, memoryDate(m), m.statement, (yes) => {
          if (yes) { selected.add(m.id); } else { selected.delete(m.id); }
        });
      }
      input.oninput = update;
    }
    function choose() {
      heading.textContent = t(title);
      note.textContent = "";
      body.replaceChildren(el("p", "", t(op === "merge" ? "person.choose" : "person.move",
        { name })), picks);
      if (op === "part") {
        const field = el("div", "person-field");
        const label = el("label", "", t("person.name"));
        label.htmlFor = input.id = "person-name";
        const hint = el("span", "", t("person.hint"));
        hint.id = "person-hint";
        input.setAttribute("aria-describedby", hint.id);
        field.append(label, input, hint);
        body.append(field);
      }
      footer.replaceChildren(cancel, review);
      update();
      if (dialog.open) { picks.querySelector("input")?.focus(); }
    }
    function group(label, memories) {
      body.append(el("h3", "", label));
      const list = el("ul", "person-facts");
      for (const m of memories) { list.append(el("li", "", m.statement)); }
      body.append(list);
    }
    function preview() {
      heading.textContent = t(op === "undo" ? title : "person.preview");
      note.textContent = "";
      body.replaceChildren();
      if (op === "merge") {
        change.other_id = other.id;
        body.append(el("p", "", t("person.together", { name })));
        group(name, mine);
        group(data.fullName(other.id), data.memoriesOf(other.id));
      } else if (op === "part") {
        const next = input.value.trim();
        change.name_span = spelling(picked(), next);
        change.memory_ids = [...selected];
        body.append(el("p", "", t("person.separate")));
        group(t("person.keep", { name }), mine.filter((m) => !selected.has(m.id)));
        group(t("person.send", { name: next }), picked());
      } else {
        body.append(el("p", "", t("person.undo", { name })));
      }
      if (op !== "undo") { body.append(el("p", "person-hint", t("person.quote"))); }
      const back = op === "undo" ? cancel : button(t("person.back"), choose, "btn ghost");
      const confirm = button(t("person.apply." + op), save, "btn");
      const request_id = crypto.randomUUID();
      async function save() {
        back.disabled = confirm.disabled = true;
        dialog.oncancel = (e) => e.preventDefault();
        note.textContent = t("person.wait");
        try {
          await changePerson(user, { ...change, request_id });
          window.location.reload();
        } catch (error) {
          dialog.oncancel = null;
          note.textContent = t(failure(error, op));
          back.disabled = confirm.disabled = false;
        }
      }
      footer.replaceChildren(back, confirm);
      body.scrollTop = 0;
      if (dialog.open) { back.focus(); }
    }
    dialog.append(heading, body, note, footer);
    panel.append(dialog);
    if (op === "undo") { preview(); } else { choose(); }
    dialog.showModal();
  }
}
