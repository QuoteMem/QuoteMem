/* The console and its universe share this strip. All memories and edits go through
   the ordinary console API on the service that served this document. */
let words, request, info, bar, timer, pending, ended, activeDialog, starting, away;
let styled = false, misses = 0, firstMiss;

function node(tag, text) {
  const el = document.createElement(tag);
  if (text) { el.textContent = text; }
  return el;
}
function button(text, click) {
  const el = node("button", text);
  el.type = "button";
  el.addEventListener("click", click);
  return el;
}
function style() {
  if (styled) { return; }
  styled = true;
  const link = node("link");
  link.rel = "stylesheet";
  link.href = new URL("./sample.css", import.meta.url).href;
  document.head.append(link);
}
function controls(frame) {
  const body = node("div"), actions = node("footer"), error = node("p");
  error.setAttribute("role", "alert");
  error.hidden = true;
  function working(busy) {
    for (const control of frame.querySelectorAll("button")) { control.disabled = busy; }
    frame.setAttribute("aria-busy", String(busy));
    error.hidden = true;
  }
  function fail(message) {
    working(false);
    error.textContent = message;
    error.hidden = false;
  }
  return { body, error, actions, working, fail };
}

function dialog(t, title) {
  style();
  const panel = node("dialog");
  panel.className = "sample-help";
  panel.setAttribute("aria-label", title);
  const d = controls(panel);
  const cancel = button(t("sample.cancel"), () => panel.close());
  d.actions.append(cancel);
  panel.append(node("strong", title), d.body, d.error, d.actions);
  panel.addEventListener("close", () => {
    if (activeDialog === panel) { activeDialog = null; }
    panel.remove();
  });
  panel.addEventListener("keydown", event => event.stopPropagation());
  panel.addEventListener("cancel", event => {
    if (cancel.disabled) { event.preventDefault(); }
  });
  document.body.append(panel);
  activeDialog = panel;
  return { ...d, panel, cancel };
}

function notice(t, message) {
  const d = dialog(t, t("sample.name"));
  d.body.append(node("p", message));
  d.cancel.textContent = t("sample.close");
  d.panel.showModal();
}

/* The address comes only from the authenticated request, never from a saved link. */
export async function open(t, call, tab) {
  if (!tab) { notice(t, t("sample.popup")); return; }
  try {
    const reply = await call({ action: "open" });
    const url = new URL(reply.url);
    if (url.protocol !== "http:" || !["127.0.0.1", "[::1]", "localhost"].includes(url.hostname)
        || url.pathname !== "/console/") { throw new Error(); }
    const fields = new URLSearchParams(url.hash.slice(1));
    fields.set("from", "console");
    fields.set("lang", document.documentElement.lang.startsWith("zh") ? "zh" : "en");
    url.hash = fields.toString();
    if (!tab.closed) { tab.location.replace(url.href); }
  } catch (error) {
    tab.close();
    notice(t, t("sample.open_error"));
  }
}

function size(data) {
  return { model: data.model, size: Math.ceil(data.bytes / 1000000) };
}

function render() {
  if (!bar) { return; }
  const t = words;
  bar.name.textContent = t("sample.name");
  bar.exit.textContent = t("sample.exit");
  bar.clear.textContent = t("sample.clear");
  bar.search.hidden = starting || !["loading", "failed"].includes(info?.state);
  bar.search.disabled = info?.state === "loading";
  bar.search.title = "";
  bar.note.textContent = t("sample.isolated");
  if (info) {
    if (info.state === "ready") {
      bar.note.textContent = t("sample.ready", size(info));
    } else if (info.state === "loading") {
      bar.search.textContent = t("sample.loading", { n: Math.floor(info.progress || 0) });
    } else if (info.state === "failed") {
      bar.note.textContent = t("sample.fallback");
      bar.search.textContent = t(info.bytes ? "sample.retry" : "sample.restart", size(info));
      bar.search.title = bar.note.textContent;
    }
  }
  bar.strip.classList.toggle("has-search", !bar.search.hidden);
}

function refresh(chatFailed = false) {
  if (ended) { return Promise.resolve(); }
  if (pending) { return pending; }
  clearTimeout(timer);
  pending = request().then(data => {
    if (ended) { return; }
    misses = 0;
    if (info?.installation && data.installation !== info.installation) {
      finish(undefined, true);
      return;
    }
    const refused = data.chat_error && (chatFailed || info?.chat);
    info = data;
    render();
    if (refused && !document.hidden) { needsChat(() => {}); }
  }).catch(() => {
    if (ended) { return; }
    if (info?.installation) {
      if (!misses++) { firstMiss = Date.now(); }
      if (misses >= 3 && Date.now() - firstMiss >= 4000) { finish(undefined, true); }
      return;
    }
    if (!bar) { return; }
    bar.note.textContent = words("sample.offline");
    bar.search.disabled = false;
    bar.search.hidden = false;
    bar.search.textContent = words("sample.check");
    bar.strip.classList.add("has-search");
    info = null;
  }).finally(() => {
    pending = null;
    // Hidden tabs still tell the local service that the demo is open.
    if (!ended && !away) {
      const delay = document.hidden ? 45000 : info?.state === "loading" ? 1000 : 3000;
      timer = setTimeout(refresh, misses ? 2000 : delay);
    }
  });
  return pending;
}

async function download() {
  if (!info) { refresh(); return; }
  if (activeDialog || info.state !== "failed") { return; }
  bar.search.disabled = true;
  try { await request({ action: "download" }); }
  catch (error) { notice(words, words("sample.offline")); }
  await refresh();
}

/* Suggestions only. The form starts empty and takes any service that speaks the OpenAI API. */
const SERVICES = [
  ["DeepSeek", "https://api.deepseek.com/v1"], ["OpenAI", "https://api.openai.com/v1"],
  ["OpenRouter", "https://openrouter.ai/api/v1"], ["Ollama", "http://127.0.0.1:11434/v1"],
  ["Alibaba Cloud Model Studio", "https://dashscope.aliyuncs.com/compatible-mode/v1"],
];
const HERE = /^http:\/\/(localhost|127\.0\.0\.1|\[::1\])([:/]|$)/i;

function refusal(t, reason) {
  if (reason === "arrears") { return t("fault.why.arrears"); }
  const known = { address: "sample.address_error", missing: "sample.required",
    unreached: "sample.unreached",
    http_401: "settings.test.http_401", http_403: "settings.test.http_403",
    http_404: "settings.test.http_404", http_429: "settings.test.http_429" };
  return t(known[reason] || "sample.chat_error");
}

/* The same steps on arrival and when a visitor first needs chat: the address and key first.
   Once the service takes them, its own list of models opens. */
function chatForm(d, resume) {
  const t = words;
  const welcome = !d.panel;
  function field(name, label, input) {
    const title = node("label", t(label));
    title.className = "sample-label";
    title.htmlFor = "sample-" + name;
    return [title, dress(name, input)];
  }
  function dress(name, input) {
    input.className = "input sample-" + name;
    input.id = "sample-" + name;
    input.autocomplete = "off";
    input.spellcheck = false;
    return input;
  }
  const address = node("input"), key = node("input"), slot = node("div"), list = node("datalist");
  let model = node("select"), checked = "", failed = false, turn = 0;
  address.value = info.chat_base_url || "";
  address.placeholder = "https://…/v1";
  address.inputMode = "url";
  list.id = "sample-services";
  for (const [label, url] of SERVICES) {
    const option = node("option");
    option.value = url;
    option.label = label;
    list.append(option);
  }
  address.setAttribute("list", list.id);
  key.type = "password";
  const line = node("p", t("sample.chat_line"));
  line.className = "sample-line";
  const [label] = field("model", "sample.model", model);
  d.body.append(...field("address", "sample.address", address), list,
    ...field("key", "sample.key", key), label, slot, line);
  if (info.can_share) {
    const share = button(t("sample.share"), () => connect("share"));
    share.className = "link-btn sample-share";
    d.body.append(share);
  }
  const start = button(t(welcome ? "sample.start" : "sample.connect"), () => connect("chat"));
  start.className = "btn btn-primary sample-start";
  d.actions.append(start);
  if (welcome) {
    const skip = button(t("sample.skip"), () => connect("download"));
    skip.className = "link-btn sample-skip";
    d.actions.append(skip);
  } else {
    d.panel.addEventListener("close", () => { key.value = ""; turn++; });
  }

  function ready() { start.disabled = !model.value.trim(); }
  /* names: null keeps the field grey, and an empty list lets the visitor type a name. */
  function offer(names, hint, chosen = "") {
    model = dress("model", node(names && !names.length ? "input" : "select"));
    model.disabled = !names;
    if (names && !names.length) {
      model.placeholder = t(hint);
      model.addEventListener("input", ready);
    } else {
      const first = node("option", t(hint));
      first.value = "";
      first.disabled = true;
      model.append(first);
      for (const name of names || []) {
        const option = node("option", name);
        option.value = name;
        model.append(option);
      }
      model.addEventListener("change", ready);
    }
    model.value = chosen;
    model.addEventListener("keydown", event => {
      if (event.key === "Enter" && !event.isComposing && model.value.trim()) {
        event.preventDefault();
        connect("chat");
      }
    });
    slot.textContent = "";
    slot.append(model);
    ready();
  }
  const typed = () => JSON.stringify([address.value.trim(), key.value.trim()]);
  function changed() {
    if (typed() === checked) { return; }
    checked = "";
    failed = false;
    turn++;
    offer(null, "sample.model_waits");
  }
  async function check(again = false) {
    if (key.disabled || (typed() === checked && !(again && failed))) { return; }
    checked = "";
    changed();
    const chat_base_url = address.value.trim(), chat_api_key = key.value.trim();
    // A model on this computer may ask for no key.
    if (!chat_base_url || !(chat_api_key || HERE.test(chat_base_url))) { return; }
    checked = typed();
    const mine = ++turn;
    d.error.hidden = true;
    offer(null, "sample.model_checking");
    try {
      const found = await request({ action: "models", chat_base_url, chat_api_key });
      if (ended || mine !== turn) { return; }
      address.value = found.chat_base_url;
      checked = typed();
      const last = info.chat_model;
      offer(found.models, found.models.length ? "sample.model_choose" : "sample.model_type",
        !found.models.length || found.models.includes(last) ? last : found.chat_model);
    } catch (error) {
      if (ended || mine !== turn) { return; }
      failed = true;
      offer(null, "sample.model_waits");
      fail(error);
    }
  }
  function fail(error) {
    const { reason } = error.body || error;
    d.fail(error.code === "chat_check_failed" ? refusal(t, reason) : t("sample.offline"));
    ready();
    return reason;
  }
  async function connect(action) {
    if (key.disabled) { return; }
    const [chat_base_url, chat_model, chat_api_key] =
      [address, model, key].map(input => input.value.trim());
    if (action === "chat" && !chat_model) { return; }
    const inputs = [address, key, model].filter(input => !input.disabled);
    for (const input of inputs) { input.disabled = true; }
    turn++;
    d.working(true);
    try {
      const result = await request(action === "chat"
        ? { action, chat_base_url, chat_model, chat_api_key } : { action });
      if (ended) { return; }
      if (action !== "download" && !result.chat) { throw new Error(); }
      key.value = "";
      if (!welcome) {
        info = result;
        render();
        d.panel.close();
        refresh();
      }
    } catch (error) {
      for (const input of inputs) { input.disabled = false; }
      if (model.disabled) { checked = ""; offer(null, "sample.model_waits"); }
      const reason = fail(error);
      if (action !== "chat") { return; }
      if (reason === "http_401") { key.value = ""; changed(); }
      ({ http_401: key, address, unreached: address }[reason] || model).focus();
      return;
    }
    resume();
  }
  for (const input of [address, key]) {
    input.addEventListener("input", event => {
      changed();
      // Half a typed key goes nowhere: only a pasted one is tried before the field is left.
      if (event.inputType === "insertFromPaste") { check(); }
    });
    input.addEventListener("change", () => check());
    input.addEventListener("keydown", async event => {
      if (event.key !== "Enter" || event.isComposing) { return; }
      event.preventDefault();
      await check(true);
      (address.value.trim() ? model.disabled ? key : model : address).focus();
    });
  }
  offer(null, "sample.model_waits");
  check();
  return ready;
}

export function welcome(card, enter) {
  const t = words;
  if (!info) {
    card.append(node("p", t("sample.offline")), button(t("sample.check"), () => location.reload()));
    return;
  }
  if (info.chat || info.state === "loading" || info.state === "ready") { enter(); return; }
  const logo = node("span");
  logo.className = "screen-mark";
  logo.setAttribute("aria-hidden", "true");
  const title = node("h1", t("sample.welcome"));
  title.className = "screen-title";
  const d = controls(card);
  d.body.className = "sample-welcome";
  d.actions.className = "sample-actions";
  const key = info.bytes ? "sample.download_line" : "sample.installed";
  const download = node("p", t(key, size(info)));
  download.className = "screen-line";
  card.append(logo, title, d.body, download, d.error, d.actions);
  chatForm(d, enter);
}

export function withoutChat() { return !info?.chat; }

export async function chatFailed() {
  if (pending) { await pending; }
  await refresh(true);
}

export function needsChat(resume) {
  if (!withoutChat()) { return false; }
  if (activeDialog) { return true; }
  if (!info) {
    refresh().then(() => {
      if (!info) { notice(words, words("sample.offline")); return; }
      if (!needsChat(resume)) { resume(); }
    });
    return true;
  }
  const d = dialog(words, words("sample.chat"));
  const ready = chatForm(d, resume);
  if (info.chat_error) { d.fail(refusal(words, info.chat_error)); }
  ready();
  d.panel.showModal();
  return true;
}

export function confirmClear(t, call, done) {
  if (activeDialog) { return; }
  const d = dialog(t, t("sample.clear_title"));
  const count = node("p", t("sample.checking"));
  count.setAttribute("role", "status");
  d.body.append(node("p", t("sample.clear_line")), count);
  let installation;
  const confirm = button(t("sample.clear"), async () => {
    d.working(true);
    count.textContent = t("sample.clearing");
    try {
      const result = await call({ action: "clear", installation });
      d.panel.close();
      const { before, after } = result;
      done(Number.isInteger(before) && Number.isInteger(after)
        ? t("sample.counts", { before, after }) : "");
    } catch (error) {
      count.hidden = true;
      if (error.code === "demo_other") {
        d.fail(t("sample.other", { item: (error.body || error).item }));
      } else if (error.code === "demo_changed") {
        d.fail(t("sample.changed"));
        confirm.disabled = true;
      } else { d.fail(t("sample.clear_error")); }
    }
  });
  confirm.className = "sample-remove";
  confirm.disabled = true;
  d.actions.append(confirm);
  d.panel.showModal();
  call({ action: "confirm" }).then(status => {
    count.textContent = Number.isInteger(status.personal_count)
      ? t("sample.untouched", { n: status.personal_count }) : "";
    installation = status.installation;
    confirm.disabled = !status.installed || !installation;
    if (!status.installed) { count.textContent = t("sample.cleared"); }
  }).catch(() => { count.textContent = t("sample.offline"); });
}

function finish(counts, lost = false) {
  if (ended || !QMPrefs.sample) { return; }
  ended = true;
  clearTimeout(timer);
  const fromTab = QMPrefs.tab.getItem("fromTab");
  QMPrefs.resetSample();
  document.body.textContent = "";
  // Navigation discards the graph, animation loop and handlers even after the server stops.
  const title = words(!lost && counts !== undefined ? "sample.cleared" : "sample.closed");
  if (fromTab === "setup") {
    window.close();
    if (window.closed) { return; }
  }
  const html = node("html"), head = node("head"), body = node("body");
  html.setAttribute("lang", document.documentElement.lang || "en");
  html.append(head, body);
  function meta(name, content) {
    const tag = node("meta");
    tag.setAttribute("name", name);
    tag.setAttribute("content", content);
    head.append(tag);
  }
  meta("viewport", "width=device-width, initial-scale=1");
  meta("color-scheme", "dark light");
  head.append(node("title", title + " · QuoteMem"));

  // The console policy disables inline styles, including in a document it creates.
  const table = node("table"), row = node("tr"), cell = node("td"), type = node("font");
  table.setAttribute("role", "presentation");
  table.setAttribute("width", "100%");
  table.setAttribute("height", "90%");
  cell.setAttribute("align", "center");
  type.setAttribute("face", "system-ui, sans-serif");
  type.append(node("strong", "QuoteMem"), node("h1", title));
  if (counts) { type.append(node("p", counts)); }
  type.append(node("p", words("sample.setup")), node("code", "quotemem sample"));
  if (fromTab) { type.append(node("p", words("sample.return"))); }
  cell.append(type);
  row.append(cell);
  table.append(row);
  body.append(table);
  const page = new Blob([new XMLSerializer().serializeToString(html)],
    {type: "text/html;charset=utf-8"});
  window.location.replace(URL.createObjectURL(page));
}

export function mount(t, onLang, call, welcome = false) {
  starting = welcome;
  request = call;
  words = t;
  style();
  if (window.parent === window) {
    const strip = node("div"), heading = node("div");
    strip.className = "sample-strip";
    bar = {
      strip, name: node("strong"), note: node("span"),
      search: button("", download),
      clear: button("", () => confirmClear(t, call, finish)),
      exit: button("", async () => {
        bar.exit.disabled = true;
        try { await call({ action: "exit" }); finish(); }
        catch (err) { bar.exit.disabled = false; notice(t, t("sample.offline")); }
      }),
    };
    bar.clear.className = "sample-remove";
    bar.search.className = "sample-download";
    bar.search.setAttribute("aria-live", "polite");
    bar.clear.setAttribute("aria-haspopup", "dialog");
    heading.append(bar.name, bar.note);
    strip.append(heading, bar.search, bar.clear, bar.exit);
    document.body.prepend(strip);
    document.body.classList.add("has-sample");
    render();
    onLang(render);
  }
  document.addEventListener("visibilitychange", () => { if (!document.hidden) { refresh(); } });
  window.addEventListener("pageshow", event => {
    away = false;
    if (event.persisted) { refresh(); }
  });
  window.addEventListener("pagehide", () => { away = true; clearTimeout(timer); });
  return refresh();
}
