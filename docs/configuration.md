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

### Models and providers

QuoteMem calls models in three roles:

| Role | Used for | Default |
|---|---|---|
| `chat` | Extraction, source labels, forget and Search calls | `deepseek-v4.1-flash` on `dashscope` |
| `judge` | The review of new memories | the chat role's settings |
| `embed` | Embeddings of memories and queries | `qwen3.7-text-embedding` on `dashscope` |

Each role reads five variables, `QUOTEMEM_CHAT_*`, `QUOTEMEM_JUDGE_*` or
`QUOTEMEM_EMBED_*`:

| Variable | Meaning |
|---|---|
| `..._PROVIDER` | `dashscope` (Alibaba Cloud Model Studio, the default) or `custom` (any OpenAI-compatible service; it needs a base URL and a model). Embeddings also accept [`local`](#local-embeddings) |
| `..._MODEL` | A model QuoteMem knows (`deepseek-v4.1-flash`, `qwen3.7-flash`, `qwen3.7-plus`, `qwen3.7-text-embedding`, or an alias such as `ds-flash`), or the provider's own model name |
| `..._BASE_URL` | The service root, `https`, or `http` on loopback; `DASHSCOPE_BASE_URL` moves the Model Studio provider |
| `..._API_KEY` | The key; else the provider's own (`DASHSCOPE_API_KEY`), else the chat key. Local embeddings use none of these |
| `..._MODEL_PATTERN` | A regular expression that the model id of every reply must fully match; by default the model's own names (for `deepseek-v4.1-flash` also the gateway's dated snapshots), else the model, optionally with a date suffix |

Nothing is guessed for `custom`. A judge or embedding role that names no
provider and no base URL uses the chat role's when chat names one. Changing the
chat or judge model applies to the next call, and the store records which
model wrote each reply. The embedding model is bound to the store: to move a
store to another one, run `quotemem rebuild --from <data dir> --to <new data
dir>` with the new model set. The memory console's Settings shows these
settings (keys only as set or not set) and changes them. A change is checked
with one call to each model. If you set up the service with `quotemem setup`, changes
are saved to `~/.quotemem/service.env` (mode 600). Without a settings file, they apply
while the service runs.

### Local embeddings

Choose **local** in `quotemem setup` or pick a local model on the
`quotemem setup --ui` page. The default is still remote. Selecting a local
model starts a download from the pinned
[Haidass_rs release](https://github.com/Haidass/Haidass_rs/releases/tag/embedding-v1.0.1).
It fetches one Rust executable for this machine and the selected INT8 model.
Supported systems are macOS on Apple Silicon, Linux x64 and Windows x64.

| `QUOTEMEM_EMBED_MODEL` | Download | Native dimensions |
|---|---:|---:|
| `Qwen3-Embedding-0.6B` (local default) | 636 MB | 1024 |
| `bge-small-zh-v1.5` | 26 MB | 512 |
| `Youtu-Embedding-2B` | 2.56 GB | 2048 |
| `Qwen3-Embedding-4B` | 4.26 GB | 2560 |

Reserve space for both the archive and its extracted files. Each bundle
includes the original license. Read [Tencent's terms](https://huggingface.co/tencent/Youtu-Embedding/blob/main/LICENSE)
before choosing Youtu. It is not intended for use in the EU.

For an unattended install, put the chat key in the environment and run:

```sh
quotemem setup --yes --preset fast --embed-provider local --embed-model bge-small-zh-v1.5
```

For the service, keep your chat and review settings. Replace the embedding
settings in `~/.quotemem/service.env` with the following two lines, or export
them in the environment of the Python service:

```dotenv
QUOTEMEM_EMBED_PROVIDER=local
QUOTEMEM_EMBED_MODEL=Qwen3-Embedding-0.6B
```

No embedding URL or key is required. The engine only accepts authenticated
requests on loopback and stays loaded until the service exits. Chat and
review may still send text to their configured providers. Local inference
truncates long inputs at 2048 tokens (512 for BGE). BGE vectors are padded
with zeros to the store width. Qwen supports reduced dimensions, and Youtu
uses a 2048-dimensional store.

With a configuration file or environment variables, the first check or
start installs the files. QuoteMem verifies the executable, parts, joined ZIP
and extracted files against packaged SHA-256 hashes. A verified cache under
`~/.quotemem/embeddings/` works offline for embeddings. Retry setup after an
interrupted transfer. Installation failure never switches to remote embeddings.

To return to remote embeddings, choose the remote option in setup or run
`quotemem setup --embed-provider remote` and enter the endpoint settings.
The console can switch providers for the **same model**. To change models,
stop the service, set the new model and provider for the rebuild process,
run `quotemem rebuild --from OLD --to NEW` into an empty directory, then
point the service at NEW. Keep OLD until you verify the rebuilt store.

### Other settings

| Variable | Meaning | Default |
|---|---|---|
| `QUOTEMEM_CHAT_STRUCTURED_OUTPUT` | `json_schema` (strict schemas) or `json_object` (JSON mode) | `json_schema` |
| `QUOTEMEM_CHAT_REASONING` | `off` asks every call for no extended thinking; `high` asks every call for thinking (see below); `none` sends no reasoning parameters, so the provider's default applies; `effort` sends only `reasoning_effort`; `passthrough` sends the service's own reasoning parameters | `off` |
| `QUOTEMEM_CHAT_REASONING_TOKENS` | Under `high`: the reasoning tokens added to every call's output bound (1024 to 131072) | `24576` |
| `QUOTEMEM_CHAT_REASONING_SECONDS` | Under `high`: the longest wait for one reasoning reply, in seconds (10 to 900) | `120` |
| `QUOTEMEM_EMBED_SEND_DIMENSIONS` | Set `false` for embedding models without a `dimensions` parameter | `true` |
| `QUOTEMEM_TOKEN` | HTTP bearer token (`QUOTEMEM_HTTP_AUTH_SECRET` also works) | generated into `<data-dir>/token` |
| `QUOTEMEM_DATA_DIR` | Data directory | `$XDG_DATA_HOME/quotemem` or `~/.local/share/quotemem` |
| `QUOTEMEM_USER_ID` | The main user: every request uses it, whatever user it names, and the console shows it ([Which user](service.md#which-user)); in multi-user mode, the user of requests that name none. `--user-id` overrides it | the memory name `quotemem setup` saved, else your OS account name, else `default` |
| `QUOTEMEM_MULTI_USER` | `1` keeps every `user_id` a user of its own (multi-user mode, needed by OpenClaw's `userScope: sender`); `--multi-user` turns it on too | off: one main user |
| `QUOTEMEM_DAILY_BUDGET_USD` | Most one UTC day may spend on provider calls; needs `QUOTEMEM_CHAT_PRICE_INPUT_PER_MTOK`, `QUOTEMEM_CHAT_PRICE_OUTPUT_PER_MTOK` and `QUOTEMEM_EMBED_PRICE_PER_MTOK` (US dollars per million tokens) | uncapped |
| `QUOTEMEM_DAILY_CHAT_CALLS`, `QUOTEMEM_DAILY_EMBED_CALLS` | Most calls one role may make in one UTC day | uncapped |
| `QUOTEMEM_AUTO_REPAIR` | `resume` or `skip`: repair quarantined users automatically | off |
| `QUOTEMEM_PRIVACY_DATA` | `keep` stores the passwords, keys, tokens, ID and card numbers, email addresses and phone numbers you write, and Search finds them; `off` redacts them before they are stored and hides what was kept ([Privacy data](#privacy-data)); saved in the data directory; `--privacy-data keep\|off` overrides it; either pins the console's switch | `off`, or the setting saved in the data directory |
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
`--allow-remote`, `--user-id` (the main user, which every request uses;
`QUOTEMEM_USER_ID`, else the one the first start chose, your OS account name),
`--multi-user` (keep every `user_id` its own user; `QUOTEMEM_MULTI_USER`),
`--default-top-k` (10), `--request-timeout-seconds` (the budget of one Add or
Search, 600), `--search-deadline-seconds` (2.5),
`--search-profile {interactive,bench}` (`interactive`), `--concurrency
{interactive,bench}` (`interactive`: Search never waits for an Add) and, for a
new store only, `--embedding-dimensions {1024,2048}`,
`--add-mode {agent,lean-local,full}` (`agent`) and
`--review {fast,standard,full}` (`QUOTEMEM_REVIEW`, else `standard`).
Starting an existing store with another embedding model is refused; use a new
data directory or `quotemem rebuild`.

The service listens on `127.0.0.1:28765` by default. It records its address in
`<data-dir>/service.json` while it runs. Clients check the listener on this computer
before they send the service token.

Use `--url` where a command takes it, or set `QUOTEMEM_URL`, to choose the client
address. With the default settings, clients discover a running local service or use
`http://127.0.0.1:28765`.

A port the service cannot bind stops it with `port_in_use`, naming the program
that holds the port when the system tells, or Windows's reserved port ranges;
start it with `--port <port>` and set `QUOTEMEM_URL=http://127.0.0.1:<port>`
where the agents start.

## Privacy data

Privacy data is the passwords, keys, tokens, ID and card numbers (secrets) and the email
addresses and phone numbers people write. One setting decides whether QuoteMem keeps it:
`QUOTEMEM_PRIVACY_DATA=keep|off`, `quotemem serve --privacy-data keep|off`, or the
**Privacy data** switch in the console's Settings, under Privacy.

### Off: privacy data is not stored (the default)

The plugins and the service replace what they recognize as a secret in the
messages of an Add with a marker before the Add stores them: API keys and tokens
(GitHub, OpenAI-style `sk-`, Stripe, Hugging Face, npm, Slack, Google, AWS, JWT,
`Bearer` and `Basic` values, long random tokens), private key blocks, user names and
passwords in URLs, a value written after a label such as `password:`, `passwd`, `pwd=`,
`secret`, `api key` or `token` (or the same label in Chinese or another supported
language), US social security numbers, Chinese ID numbers and card numbers.
The Add stores the marker in their place.

The service also replaces each email address and phone number of an Add, in its text and
in a speaker's name, with `[redacted email]` or `[redacted phone]` before it stores it. A
phone number is an international number (`+` and at least eight digits), a local number of
at least eight digits in three groups (spaces, dots, hyphens or an area code in
parentheses), a landline with a leading-zero area code (`010-12345678`), a North American
number with its leading 1 (`1-800-555-0199`), or an 11-digit mainland China mobile number;
a bare run of digits, or a group of a longer run of groups such as a card number, is not one.
A Search query and a forget's statement have their secrets, email addresses and phone
numbers hidden before the service runs them or stores them, so nothing stored holds privacy
data.

Identifiers are kept as sent and are not covered by the setting: the user id, session id and
request id of a request and a source's participant ids address memories, so a tool that names
users by their phone number (OpenClaw's per-sender mode) stores those numbers in ids. The
console shows user ids with their email addresses and phone numbers redacted while the
setting is off.

Whatever was kept earlier, while the setting was `keep` or by a release that stored email
addresses and phone numbers as written, is hidden in every answer: the memory list and
graph, Search and recall (the plugins' and the MCP server's too), history, provenance, the
console, `quotemem memories` on a stopped store and `quotemem export`. Each such value
shows as its marker, and a Search by it finds nothing. It stays stored, is still replaced
by placeholders toward the providers, and shows again when the setting is turned on. While
secrets are hidden, a short kept value (a four-digit code) also hides the same word
elsewhere in that user's answers. To remove what was kept, forget it, or rebuild with the
setting off: `quotemem rebuild --from <old> --to <new>` hides each secret said with a
recognized label in every message it replays, also where the value is said again without
its label, and redacts every email address and phone number (`--privacy-data keep` keeps
them instead).

The plugins look for text patterns on your computer before saving a turn or
sending it to the service. They match known key and token formats, credential
labels and URLs with credentials. They check card numbers and Chinese ID
numbers by checksum, and look for long tokens with a mix of letters, digits
and high character variation. A match becomes `[REDACTED:<kind>]`. Keep
secrets out of chats you want to save, especially values with a custom format.

### Keep: privacy data is recorded

`QUOTEMEM_PRIVACY_DATA=keep`, `quotemem serve --privacy-data keep`, or turning the console's
switch on (it asks first) keeps privacy data instead:

- Secrets, email addresses and phone numbers are stored as written, in the data directory,
  and Search, recall, the console, history and `quotemem memories` show them. Search finds
  one by what it is for ("my GitHub token") and by the value itself.
- The setting is saved in the data directory (`kept-secrets.json`) and applies to the next
  request, without a restart. A start with the variable or the flag changes it and pins
  it: the console then shows the switch as set by the environment and leaves it alone, and
  `POST /agent/privacy` answers 409. That route turns keeping on only with
  `{"privacy_data": "keep", "confirm": "keep"}`, which the console sends once its dialog was
  accepted. A start without either keeps the saved one, so
  removing the variable from `service.env` does not turn it off: turn the switch off, or
  start once with `QUOTEMEM_PRIVACY_DATA=off` or `--privacy-data off`.
- The plugins follow the service from their next search or save. The MCP server
  follows it when it starts if a service on this computer runs then, and otherwise
  from its next save, search, forget or health check; they then send what they
  capture unredacted. For a service on another computer they always redact.
- QuoteMem masks recognized secrets, email addresses and phone numbers before it sends
  text to model providers, whatever the setting. It can match long values inside other
  text and across supported encodings. Short matches use word boundaries. QuoteMem
  restores placeholders locally when the reply is grounded in the source that supplied the
  value. Search can match a value on this computer. QuoteMem also masks recognized secrets
  in Search queries and forget statements before provider calls. Stored Search queries hide
  those values.
- Recall puts kept privacy data into the agent's context, and the agent sends its context
  to its own model.
- `quotemem export` writes it into the journal; keep the journal private.
- A forget in chat or through the API can remove the kept values it takes from other
  memories and from messages said before the forget. See [Kept secrets](forgetting.md#kept-secrets).
- Turning the setting off hides everything kept earlier, as described above.
- `GET /agent/status` and `quotemem check` report it as `controls.privacy_data` (`keep` or
  `off`), with `privacy_data_source`, `privacy_data_pinned` and `privacy_data_hidden`
  (kept earlier, hidden now); `quotemem doctor` prints one `privacy data:` line.

`QUOTEMEM_PRIVACY_DATA` replaced `QUOTEMEM_KEEP_SECRETS` and `QUOTEMEM_SCRUB_PII`: a start
with either of them set prints one line naming `QUOTEMEM_PRIVACY_DATA` and does nothing else
with it.

The risk: anyone who can read the data directory, the plugins' state folder (their
queue and session files), an export or the agent's transcripts can read the privacy
data kept there.

## Past-history import

`quotemem import` and the console read the tools' own folders: `$CLAUDE_CONFIG_DIR/projects`
(default `~/.claude/projects`), `$CODEX_HOME/sessions` (default `~/.codex/sessions`) and
`~/.cursor/projects`. The import keeps its jobs in `<data-dir>/console/imports.sqlite3` (mode
600): the files, turn ids, request ids and times of each import, never a word of the
conversations. The preview's cost uses `QUOTEMEM_CHAT_PRICE_INPUT_PER_MTOK`,
`QUOTEMEM_CHAT_PRICE_OUTPUT_PER_MTOK` and `QUOTEMEM_EMBED_PRICE_PER_MTOK` (US dollars per million
tokens); with a daily cap (`QUOTEMEM_DAILY_BUDGET_USD`, `QUOTEMEM_DAILY_CHAT_CALLS`) an import
uses at most half of a day. See [Import past conversations](service.md#import-past-conversations).

## Tray icon

In a desktop session, `quotemem serve` shows an icon in the taskbar (Windows),
the menu bar (macOS) or the system tray (Linux). Click it to open the memory
console; on Windows a double-click opens it too. Right-click it (or
Control-click it on macOS) to show its menu, whose first item, "Open
QuoteMem", also opens the console. On macOS, a menu bar icon reached with the
keyboard or VoiceOver shows the menu. The menu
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
