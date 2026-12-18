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
  refused with `schema_invalid`. Both are only there to repeat older
  benchmarks. For your own memory, keep `agent` and choose the review.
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
| `..._PROVIDER` | `dashscope` (Alibaba Cloud Model Studio, the default) or `custom` (an OpenAI-compatible service with a base URL and model). Embeddings also accept `local` for Qwen3 on this computer |
| `..._MODEL` | A model QuoteMem knows (`deepseek-v4.1-flash`, `qwen3.7-flash`, `qwen3.7-plus`, `qwen3.7-text-embedding`, or an alias such as `ds-flash`), or the provider's own model name |
| `..._BASE_URL` | The service root, `https`, or `http` on loopback; `DASHSCOPE_BASE_URL` moves the Model Studio provider |
| `..._API_KEY` | The key; else the provider's own (`DASHSCOPE_API_KEY`), else the chat key |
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

### Launch from a desktop host

Pass these settings in the child environment of both `quotemem check` and
`quotemem serve`. Start the gateway and the embedding server first.

```text
QUOTEMEM_HOST_BASE_URL=http://127.0.0.1:9000/v1
QUOTEMEM_HOST_MODEL=desktop-alias
QUOTEMEM_EMBED_BASE_URL=http://127.0.0.1:8080/v1
QUOTEMEM_EMBED_MODEL=qwen-local
```

The host may also set `QUOTEMEM_HOST_TOKEN` in memory for this launch.
Keep it out of command lines, files and logs. QuoteMem sends it as a bearer
token only to the chat gateway. Omit it for a gateway without authentication.
The service's own listener token is separate.

Any `QUOTEMEM_HOST_*` setting above selects this mode. Supply both the loopback
URL (`127.0.0.1`, `::1` or `localhost`) and the exact chat alias. The judge uses
the same connection. QuoteMem ignores other chat and judge connection settings,
provider credentials and proxy variables. Change providers by restarting from
the host. The usual structured output and reasoning options apply. If the
gateway reports a different model ID, set `QUOTEMEM_HOST_MODEL_PATTERN` to a
regular expression matching the alias and the reported ID.

For local HTTP embeddings, point `QUOTEMEM_EMBED_BASE_URL` at the root before
`/embeddings` on an OpenAI-compatible server such as llama.cpp. Give the model
a stable name and use a server that returns the store's dimension. Set
`QUOTEMEM_EMBED_SEND_DIMENSIONS=false` if it always returns that size. In host
mode only `QUOTEMEM_EMBED_API_KEY` authenticates embeddings. It is optional
on loopback and required for a remote HTTPS endpoint. With ordinary chat
settings, the key defaults in the table above still apply.

### Run Qwen3 embeddings on this computer

Remote embeddings are the default. Choose **Local** in setup or run
`quotemem setup --preset local` for DeepSeek chat on Model Studio and local
embeddings. To choose your own chat endpoint, run
`quotemem setup --preset custom --local-embeddings` or select the local
checkbox under Custom. Chat and review can still send text to your chat
provider. You still need its key.

In `~/.quotemem/service.env`, replace your existing `QUOTEMEM_EMBED_*`
settings with this one line and restart the service.

```text
QUOTEMEM_EMBED_PROVIDER=local
```

The first check or start downloads about 665 MB. Allow 1 GB of free
disk space. The official llama.cpp b13304 builds
cover Apple silicon, Windows x64 and Linux x64 or arm64 with recent
system libraries. Older Linux distributions such as Ubuntu 22.04 may need
a newer system or a separately installed executable. See `NOTICE` for the
upstream licences.

QuoteMem downloads the server from GitHub. For the weights it starts
with Hugging Face and switches between Hugging Face and ModelScope on
network or HTTP errors. To use only ModelScope for the weights, add
`QUOTEMEM_LOCAL_MODEL_SOURCE=modelscope` to `service.env` and restart.
The default is `huggingface`. Both sites supply the same pinned model
and share one cache and the same 1,024 dimensions.

Both downloads share a 25-minute budget. After an interruption QuoteMem
keeps the bytes it received and retries after 5, 10, 20, then 40 seconds,
then once a minute. Keep the setup window open. If the download times
out, check access to the sites above and run `quotemem check` to resume
with saved settings, or try the check again in the setup window.

QuoteMem checks the size and SHA-256 of both files in `~/.quotemem-models`
before each launch. A complete cache works offline. A damaged file
requires a new download. QuoteMem starts
a temporary server on IPv4 loopback with a fresh key and stops it when the
service exits. Embedding requests stay local even when a download fails.

The store uses `quotemem-qwen3-0.6b-q8-v1` (Qwen3 Embedding 0.6B Q8_0,
1,024 dimensions). Settings in the memory console can select the local
provider for that same model. To change models, stop the service, keep the
source folder and choose a new folder. Set the local option in `service.env`,
run `quotemem rebuild --from <source> --to <new folder>`, then point
`QUOTEMEM_DATA_DIR` at the new folder. Save a copy of the old settings before
starting the rebuild.

### Run a local embedding executable

With either chat configuration, set `QUOTEMEM_EMBED_COMMAND` instead of
`QUOTEMEM_EMBED_BASE_URL`. Use a JSON array of strings starting with the
absolute path of a trusted executable. QuoteMem runs it directly without a
shell. Install the program and weights separately. For example, with
[Haidass](https://github.com/Haidass/Haidass_rs#text-embeddings) INT8, pass
these two environment values on launch.

```text
QUOTEMEM_EMBED_MODEL=qwen3-embedding-4b-int8
QUOTEMEM_EMBED_COMMAND=["/opt/haidass-embed","embed","--model-dir","/models/qwen","--precision","int8","--int8-file","/models/qwen/model.himg"]
```

For BF16, use `qwen3-embedding-4b-bf16`, change `int8` to `bf16` and omit
`--int8-file` and its path. Use a separate store for each precision. Choose
`--embedding-dimensions 1024` (default) or `2048` when creating a store.
Both the embedding model and the dimension stay fixed. A different model
or dimension needs a new store.

Each process reads one UTF-8 JSON object from stdin through EOF.
It contains `model`, an `input` array of texts, `dimensions` and
`encoding_format` set to `float`. Write one OpenAI-compatible JSON object to
stdout and exit with code zero. Return the exact requested `model` and one
`data` entry per input, with its zero-based `index` and a finite, nonzero
`embedding` of the requested length. Optional `usage` gives `prompt_tokens`
and `total_tokens`. QuoteMem discards stderr and keeps provider credentials
out of the child environment.

`QUOTEMEM_EMBED_TIMEOUT_SECONDS` sets the time allowed for a batch, including
model loading (0.01 to 900 seconds, default 30). The service limits each
runtime attempt to 300 seconds. Shorter request deadlines still apply.
Interactive Search waits up to 1.5 seconds for the query vector. If it
takes longer, Search uses keywords while the vector finishes in the
background. Repeating the same query can then use the cached vector.

If one text fits the deadline but a batch takes too long, set
`QUOTEMEM_EMBED_WORKERS` (1 to 20, default 1). QuoteMem divides each batch
of up to 20 texts among at most that many processes. All share one deadline.
Each process loads the model, so allow enough RAM and limit threads per
process. For example, on a large CPU server running Haidass BF16, use
`--threads 1` in the command with 20 workers and a 300-second timeout.
On a smaller computer, try INT8 or a local server that keeps the model loaded.

Run `quotemem check` with the same data directory and dimension as `serve`.
Look for `"ok": true`. The check embeds one text. The service also embeds
32 reference texts before `/agent/ready` returns HTTP 200. If a probe fails,
check the executable path, arguments, weights and output.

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
| `QUOTEMEM_UNATTENDED` | `1` says that nobody reads this service's answers (an experiment, a benchmark, a batch): a forget request is decided and what was decided is named, it never ends in a question. One Add or one `/memory/forget/prepare` can say it with `"unattended": true`. A conversation sent whole, an import and a message dated more than 30 days from its receipt are taken that way without it. `quotemem bench serve` starts with `1`; set `0` to be asked there | off |
| `QUOTEMEM_FORGET_INDEX` | `on` lets a forget skip saved rows that cannot hold the words it looks for, and compares the result with a full scan now and then; `off` scans every row each time; `shadow` scans every row and logs where the two differ | `on` |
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

## Phone access

Phone access starts off. [Pair from the computer](service.md#use-quotemem-on-your-phone)
or use `quotemem phone on`. The main service keeps its own bind address.
Phone uses a separate HTTPS socket on one selected address in the private IPv4
ranges (`10/8`, `172.16/12`, `192.168/16`) or `fd00::/8`. The OS assigns the port on
activation. Restarting preserves the setting, port and unexpired pairings.

The service checks local interface information and rejects known public,
hotspot or portal signals. Detection depends on the OS and cannot establish
that a network is safe. Turn Phone off before leaving a trusted network.
The network identity combines the interface, its subnet, the gateway's hardware
address and the network name where the OS gives one. macOS does not give the
Wi-Fi name, so name-based public or guest detection does not apply there. If the
address or identity changes, or the identity cannot be read, access pauses. It
resumes on its own only on the same known network. **Turn on** in Settings or
`quotemem phone on` resumes it by hand on the current network and keeps the
paired phones. Only phones on the selected address's own subnet can connect. No
other adapter takes over.

The private `phone/` folder inside the data directory holds the P-256 key
(`key.pem`), self-signed certificate (`cert.pem`) and `settings.json`.
Settings contain the selected endpoint, a network identifier digest and up
to 32 device records including credential digests and timestamps. New devices
displace the oldest when full. Pairing codes are never saved. Off clears
the device records and keeps the installation key. A new address or expiring
certificate changes the fingerprint. Keep this folder private.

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
| `QUOTEMEM_UNATTENDED` | Nothing to set | Nobody reads the answers of a benchmark run, so this service starts with `1`: no forget request ends in a question. `0` lets it ask |

Useful flags:

- `--add-mode {lean-local,full,agent}` sets the Add mode of a new
  workspace (default `lean-local`; `agent` is the default of
  `quotemem serve`). The mode is frozen when the workspace is created;
  reopening it with a different mode is refused.
- `--embedding-dimensions {1024,2048}` sets the vector size of a new workspace.
