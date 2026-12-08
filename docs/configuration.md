# Configuration

## Review

The review decides whether a new memory repeats, updates or corrects a stored
one. Set `QUOTEMEM_REVIEW` (or pass `--review`) to choose it for a new store:

| Review | What decides | Judge calls for fact review |
|---|---|---|
| `fast` | Local rules only. A change of state that the user says outright ("Hangzhou, not Beijing") retires the old memory. | none |
| `standard` (default) | The judge model reviews a new memory that may change a stored one ([which](architecture.md#review)); local rules review the rest. | usually one per review round, plus votes |
| `full` | The judge model reviews every new memory. | about one per four new memories, plus votes |

- A judge verdict that would end a current memory, or deny a new memory as
  a forgotten fact, is confirmed by votes: that memory is sent alone again,
  up to two more times, and the verdict that two answers share decides.
- Whatever the review, an Add whose extraction gives a stored person, animal
  or thing a name close to one of theirs, or writes one of their names
  another way, also sends the judge model a name check, twice as two votes.
  A name the model gives and a spelling the statement writes are compared by
  different rules; [Extraction](architecture.md#extraction) gives both.
- Every review keeps the other rules of the `agent` Add mode: forgetting,
  history and status work the same.
- Only the `agent` Add mode lets you choose. The `lean-local` Add mode always
  reviews `fast`, and the `full` Add mode always reviews `full`. In those
  modes, a new store given any other `--review` or `QUOTEMEM_REVIEW` value is
  refused with `schema_invalid`.
- The review is fixed per store. Starting an existing store, in any Add mode,
  with another review is refused with `workspace_binding_mismatch`, which
  names the store's review.
  Leave `QUOTEMEM_REVIEW` unset (or set it to the store's review) to keep it.
- To switch, stop the service and rebuild the store into a new data
  directory:
  `quotemem rebuild --from <old data dir> --to <new data dir> --review full`.
  The rebuild takes `--review`, else `QUOTEMEM_REVIEW`, else `standard`; it
  never copies the old store's review.
- `GET /agent/status` and `quotemem check` report the store's review as
  `store.review`.

Secrets are read only from environment variables. Command-line flags, and the
optional `--provider-config` JSON file of `quotemem bench serve`, hold
non-secret settings only.

## `quotemem serve`

| Variable | Meaning | Default |
|---|---|---|
| `QUOTEMEM_CHAT_BASE_URL` | Chat service root (`https`, or `http` on loopback) | `OPENAI_BASE_URL` |
| `QUOTEMEM_CHAT_MODEL` | Chat model name | `OPENAI_MODEL` |
| `QUOTEMEM_CHAT_API_KEY` | Chat key | `OPENAI_API_KEY` |
| `QUOTEMEM_CHAT_STRUCTURED_OUTPUT` | `json_schema` (strict schemas) or `json_object` (JSON mode) | `json_schema` |
| `QUOTEMEM_CHAT_REASONING` | `off` asks every call for no extended thinking; `high` asks every call for thinking (see below); `none` sends no reasoning parameters, so the provider's default applies; `effort` sends only `reasoning_effort`; `passthrough` sends the service's own reasoning parameters | `off` |
| `QUOTEMEM_CHAT_REASONING_TOKENS` | Under `high`: the reasoning tokens added to every call's output bound (1024 to 131072) | `24576` |
| `QUOTEMEM_CHAT_REASONING_SECONDS` | Under `high`: the longest wait for one reasoning reply, in seconds (10 to 900) | `120` |
| `QUOTEMEM_CHAT_MODEL_PATTERN` | A regular expression that the model id of every chat reply must fully match | the model, optionally with a date suffix |
| `QUOTEMEM_EMBED_BASE_URL` | Embedding service root; local servers such as Ollama work on loopback `http` | the chat URL |
| `QUOTEMEM_EMBED_MODEL` | Embedding model name; bound to the store on first start | required |
| `QUOTEMEM_EMBED_API_KEY` | Embedding key | `DASHSCOPE_API_KEY`, then the chat key |
| `QUOTEMEM_EMBED_SEND_DIMENSIONS` | Set `false` for embedding models without a `dimensions` parameter | `true` |
| `QUOTEMEM_EMBED_MODEL_PATTERN` | A regular expression that the model id of every embedding reply must fully match | the model, optionally with a date suffix |
| `QUOTEMEM_TOKEN` | HTTP bearer token (`QUOTEMEM_HTTP_AUTH_SECRET` also works) | generated into `<data-dir>/token` |
| `QUOTEMEM_DATA_DIR` | Data directory | `$XDG_DATA_HOME/quotemem` or `~/.local/share/quotemem` |
| `QUOTEMEM_DAILY_BUDGET_USD` | Most one UTC day may spend on provider calls; needs `QUOTEMEM_CHAT_PRICE_INPUT_PER_MTOK`, `QUOTEMEM_CHAT_PRICE_OUTPUT_PER_MTOK` and `QUOTEMEM_EMBED_PRICE_PER_MTOK` (US dollars per million tokens) | uncapped |
| `QUOTEMEM_DAILY_CHAT_CALLS`, `QUOTEMEM_DAILY_EMBED_CALLS` | Most calls one role may make in one UTC day | uncapped |
| `QUOTEMEM_SCRUB_PII` | `1` replaces email addresses and phone numbers in every text sent to a provider | off |
| `QUOTEMEM_AUTO_REPAIR` | `resume` or `skip`: repair quarantined users automatically | off |
| `QUOTEMEM_KEEP_SECRETS` | `on` stores the passwords, keys, tokens, ID and card numbers you write, and Search finds them ([Secrets](#secrets)); saved in the data directory; `--keep-secrets on\|off` overrides it | `off`, or the setting saved in the data directory |
| `QUOTEMEM_REVIEW` | The review of a new store: `fast`, `standard` or `full` ([Review](#review)); fixed per store; `--review` overrides it | `standard` |
| `QUOTEMEM_EARLY_SEARCH` | `0` shows a saved message only once it is stored (after the user's earlier Adds are read into memory); by default Search usually finds what the user said about a second after it is saved, marked `Status: not_reviewed`; for a user who has forgotten something, only after a short check by the chat model ([service](service.md)), and otherwise once read into memory | on |

The check that shows a recent message early for a user who has forgotten
something counts toward `QUOTEMEM_DAILY_CHAT_CALLS` and
`QUOTEMEM_DAILY_BUDGET_USD`. It uses at most a tenth of either and stops while
less than a quarter of either is left. A batch with one user message costs at
most four calls. With a dozen forgotten statements, each call sends about 800
tokens and gets about 50 back.

Thinking (`QUOTEMEM_CHAT_REASONING`):

- `off` sends `thinking: {"type": "disabled"}` on every call.
- `high` sends `thinking: {"type": "enabled"}` and
  `reasoning_effort: "high"` on every call. Thinking counts toward the output
  bound, so `QUOTEMEM_CHAT_REASONING_TOKENS` is added to it.
- Under `off` and `high`, once the provider answers 400 naming `thinking`,
  later calls leave it out and that call is sent again without it. Under
  `high`, `reasoning_effort` is still sent.
- Under `high`, a reasoning reply that its bound cuts off, or that takes longer
  than `QUOTEMEM_CHAT_REASONING_SECONDS`, is asked again without thinking.
  A cut-off or slow reasoning reply is never used.
- A reasoning attempt also waits at most half of the call's remaining time,
  and leaves at least 30 seconds for the resend. A call with too little time
  for that goes without thinking.

Flags: `--data-dir`, `--host`, `--port` (28765; 0 picks a free port and prints it),
`--allow-remote`, `--user-id` (the user of requests that name none,
`default`), `--default-top-k` (10), `--request-timeout-seconds` (the budget
of one Add or Search, 600), `--search-deadline-seconds` (2.5),
`--search-profile {interactive,bench}` (`interactive`), `--concurrency
{interactive,bench}` (`interactive`: Search never waits for an Add) and, for a
new store only, `--embedding-dimensions {1024,2048}`,
`--add-mode {agent,lean-local,full}` (`agent`) and
`--review {fast,standard,full}` (`QUOTEMEM_REVIEW`, else `standard`).
Starting an existing store with another embedding model is refused; use a new
data directory or `quotemem rebuild`.

Address: the service listens on `127.0.0.1:28765` by default (releases up to
0.3.5 used 8765). Once its store is open it records its address in
`<data-dir>/service.json`. This private file holds the URL, which process
wrote it, the release and a random value for this instance. On Windows,
clients check that the listener proves it holds that value before using the
recorded address. The service replaces the file in one step and removes it
when it stops.

Clients choose the address this way:

- `--url`, where a command takes it, comes first, then `QUOTEMEM_URL`, except
  for the earlier default address below.
- Without `QUOTEMEM_URL`, the plugins and the `quotemem` commands use the
  service that `service.json` names when it runs on port 28765 or 8765. The
  plugins and the `npx quotemem` commands also use a service the plugins
  started on one of those ports. Otherwise they use `http://127.0.0.1:28765`.
- `QUOTEMEM_URL=http://127.0.0.1:8765` (or `localhost` or `[::1]` on 8765),
  the earlier default address, names the service on this computer. The
  clients use that service where it runs. The plugins start it on 8765 when
  none runs.

A port the service cannot bind stops it with `port_in_use`, naming the program
that holds the port when the system tells, or Windows's reserved port ranges;
start it with `--port <port>` and set `QUOTEMEM_URL=http://127.0.0.1:<port>`
where the agents start.

## Secrets

By default the plugins and the service replace what they recognize as a secret in the
messages of an Add with a marker before the Add stores them: API keys and tokens
(GitHub, OpenAI-style `sk-`, Stripe, Hugging Face, npm, Slack, Google, AWS, JWT,
`Bearer` and `Basic` values, long random tokens), private key blocks, user names and
passwords in URLs, a value written after a label such as `password:`, `passwd`, `pwd=`,
`secret`, `api key` or `token` (or the same label in Chinese or another supported
language), US social security numbers, Chinese ID numbers and card numbers.
The Add stores the marker in their place.

`QUOTEMEM_KEEP_SECRETS=on` (or `quotemem serve --keep-secrets on`) keeps them instead:

- They are stored as written, in the data directory, and Search, recall, the console,
  history and `quotemem memories` show them. Search finds one by what it is for ("my
  GitHub token") and by the value itself.
- The setting is saved in the data directory (`kept-secrets.json`). A start with the
  variable or the flag changes it; a start without either keeps the saved one, so
  removing the variable from `service.env` does not turn it off: start once with
  `QUOTEMEM_KEEP_SECRETS=off` or `--keep-secrets off`.
- The plugins follow the service from their next search or save. The MCP server
  follows it when it starts if a service on this computer runs then, and otherwise
  from its next save, search, forget or health check; they then send what they
  capture unredacted. For a service on another computer they always redact.
- QuoteMem sends no recognized value to its chat or embedding provider. Before it sends
  text to them, each recognized value, and each value said earlier with a recognized
  label (also once it is forgotten), is replaced by a placeholder such as `[secret-1]`
  wherever its characters stand as a word of their own, between quotes, brackets or
  Markdown marks, or in a URL's path or query; the placeholders in a chat reply are put
  back on this computer, each only where the reply may take it from (what the model
  writes about the messages being saved gets back only the values those messages hold).
  The models therefore never read the values; Search finds a
  value by its words on this computer. A secret written in a form QuoteMem does not
  recognize (a password with no label, or a value said earlier but written another way,
  such as in other letter case) is sent and stored like any other text.
- Recall puts kept secrets into the agent's context, and the agent sends its context to
  its own model.
- `quotemem export` writes them into the journal; keep the journal private.
- A forget of a kept secret through the forget routes also forgets every other memory
  of the user that holds the same value, which its prepare lists, and hides the value
  everywhere else in what the user said; its answers never show a whole value. A forget said
  inside a conversation forgets only what it matches ([Forgetting](forgetting.md)).
- Turning the setting off hides the secrets kept earlier: every answer, and
  `quotemem memories` on a stopped store, shows `[redacted credential]` in their place,
  and a Search by such a value finds nothing.
  They stay stored, are still replaced by placeholders toward the providers, and show
  again when the setting is turned on. While they are hidden, a short kept value (a
  four-digit code) also hides the same word elsewhere in that user's answers. To remove
  them, forget them, or rebuild with the setting off:
  `quotemem rebuild --from <old> --to <new>` hides each value said with a recognized
  label in every message it replays, also where the value is said again without its
  label (`--keep-secrets on` keeps them instead).
- `GET /agent/status` and `quotemem check` report it as `controls.keep_secrets` and
  `controls.secrets_hidden`; `quotemem doctor` prints one `secrets:` line.

The risk: anyone who can read the data directory, the plugins' state folder (their
queue and session files), an export or the agent's transcripts can read the secrets
kept there.

## Tray icon

In a desktop session, `quotemem serve` shows an icon in the taskbar (Windows),
the menu bar (macOS) or the system tray (Linux). Double-click it on Windows,
click it on macOS and Linux, or choose "Open QuoteMem" from its menu, to open
the memory console. Its menu
also opens the data folder, stops the service, and hides the icon. Hiding the
icon leaves the service running; `quotemem open` or the next start of the
service shows it again. The first start in a data folder shows one
notification.

The menu also shows the [cloud copy](service.md#cloud-copy): while it is on,
a line with its state ("Cloud copy: 5 min ago", "copying 42%", "paused",
"needs attention"), "Sync now", which starts a copy at once, and "Cloud copy
settings…", which opens its page in the console; while it is off, "Set up
cloud copy…". While a copy is being made the icon shows a ring in its corner
(a hollow ring in the macOS menu bar), and the tooltip says how far it is.
When the copy needs attention, or another computer has taken it over, the
icon shows the amber dot and one notification.

| Variable | Meaning | Default |
|---|---|---|
| `QUOTEMEM_TRAY` | `auto` shows the icon in a desktop session; `off` (or `0`) never shows it; `on` (or `1`) tries even when no desktop session is detected | `auto` |
| `QUOTEMEM_LANG` | The language of the icon's menu and notices: `en` or `zh` | the system's language, else `en` |

- A desktop session is a signed-in Windows session (not a service or an SSH
  session), a macOS desktop session (`launchctl managername` is
  `Aqua`), or on Linux a set `DISPLAY` or `WAYLAND_DISPLAY`.
  Containers, CI systems and SSH sessions with a forwarded display get no
  icon.
- Windows and macOS need nothing more: the icon is drawn by Windows
  PowerShell and by `osascript`, both part of the system. Windows may put a
  new icon among the hidden icons under the ^ arrow of the taskbar; drag it
  onto the taskbar to keep it in view. Clicking the first-start notification
  also opens the console.
- On Linux the icon needs the `tray` extra (pystray, Pillow and jeepney; no
  system packages). The service the plugins start in a desktop session
  includes it. A service you start yourself needs
  `pip install "quotemem[tray]"` or
  `uvx --from "quotemem[tray]" quotemem serve`; without it the service runs
  as before, without an icon.
- On Linux the icon is a StatusNotifierItem on the session D-Bus, which KDE
  Plasma, Cinnamon, MATE, XFCE, LXQt and Wayland panels such as Waybar show.
  GNOME shows it only with the AppIndicator extension: Ubuntu turns it on by
  default; elsewhere install "AppIndicator and KStatusNotifierItem Support"
  (often the package `gnome-shell-extension-appindicator`) and turn it on in
  Extensions. The icon then appears without a restart of the service. An X11
  desktop with only an older system tray (XEmbed) gets the icon from
  pystray. Where no tray runs, the console's Settings say why there is no
  icon.
- The console opens in a window of its own when Microsoft Edge, Google Chrome,
  Chromium or Brave is installed, and in the default browser otherwise.

## `quotemem bench serve`

| Variable | Needed for | Notes |
|---|---|---|
| `DASHSCOPE_API_KEY` | Embeddings | Model `qwen3.7-text-embedding` through the Model Studio OpenAI-compatible endpoint |
| `OPENAI_API_KEY` | Extraction and review | Chat model `deepseek-v4.1-flash`, the gateway's alias for its current dated snapshot (now `deepseek-v4-1-flash-261017`, the model DashScope names `deepseek-v4.1-flash-1017`). A reply must name a dated `deepseek-v4-1-flash-YYMMDD` snapshot or `deepseek-v4.1-flash-1017`. |
| `OPENAI_BASE_URL` | Extraction and review | HTTPS root of an OpenAI-compatible gateway that serves that model. `api.openai.com` is refused for it. |
| `QUOTEMEM_HTTP_AUTH_SECRET` | The service | Non-empty printable ASCII |
| `QUOTEMEM_HTTP_AUTH_MODE` | The service | `bearer` (default), `token` or `x-api-key` |
| `QUOTEMEM_JOB_ID` | The service | Non-empty identifier |

Useful flags:

- `--add-mode {lean-local,full,agent}` sets the Add mode of a new
  workspace (default `lean-local`; `agent` is the default of
  `quotemem serve`). The mode is frozen when the workspace is created;
  reopening it with a different mode is refused.
- `--embedding-dimensions {1024,2048}` sets the vector size of a new workspace.
