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

/* One key field, both on arrival and when a visitor first needs chat. */
function chatForm(d, resume) {
  const t = words;
  const welcome = !d.panel;
  const input = node("input");
  input.className = "input sample-key";
  input.type = "password";
  input.autocomplete = "off";
  input.spellcheck = false;
  input.required = true;
  const label = node("label", t("sample.key"));
  input.id = "sample-key";
  label.htmlFor = input.id;
  const link = node("a", t("sample.get_key"));
  link.href = "https://bailian.console.aliyun.com";
  link.target = "_blank";
  link.rel = "noopener noreferrer";
  const row = node("div");
  row.className = "sample-label";
  row.append(label, link);
  const line = node("p", t("sample.chat_line", { model: info.chat_model }));
  line.className = "sample-model";
  d.body.append(row, input, line);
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
    d.panel.addEventListener("close", () => { input.value = ""; });
  }
  async function connect(action) {
    if (input.disabled) { return; }
    if (action === "chat" && !input.value.trim()) {
      d.fail(t("sample.required"));
      input.focus();
      return;
    }
    input.disabled = true;
    d.working(true);
    const job = request(action === "chat" ? { action, key: input.value.trim() } : { action });
    input.value = "";
    try {
      const result = await job;
      if (ended) { return; }
      if (action !== "download" && !result.chat) { throw new Error(); }
      if (!welcome) {
        info = result;
        render();
        d.panel.close();
        refresh();
      }
    } catch (error) {
      input.disabled = false;
      d.fail(t(error.code === "chat_check_failed" ? "sample.chat_error" : "sample.offline"));
      input.focus();
      return;
    }
    resume();
  }
  input.addEventListener("keydown", event => {
    if (event.key === "Enter" && !event.isComposing) { event.preventDefault(); connect("chat"); }
  });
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
  chatForm(d, resume);
  if (info.chat_error) {
    d.fail(words(info.chat_error === "arrears" ? "fault.why.arrears"
      : "settings.test." + info.chat_error));
  }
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
  const page = new Blob([html.outerHTML], {type: "text/html;charset=utf-8"});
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
