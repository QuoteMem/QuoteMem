# Run the memory service

This page covers installing the Python package, running `quotemem serve` and its HTTP routes.

## Install

Requirements:

- Python 3.12 or newer. Tested on Python 3.12, 3.13 and 3.14.
- [uv](https://docs.astral.sh/uv/) 0.11.21 or later for `uvx` or a clone.
- HeavenBase (MIT), which stores the data, is included (the published 0.1.2.3
  release, in `src/quotemem/_vendor`); you do not install it yourself. Do not
  import another HeavenBase in the same Python process. The store is two
  SQLite files in the `workspace/` folder of the data directory;
  [How QuoteMem works](architecture.md) describes them.

Run the service without installing it, or install the `quotemem` command:

```bash
uvx quotemem serve       # run it straight from PyPI
pip install "quotemem>=0.3"   # or install it, then run `quotemem serve`
```

On a Linux desktop the tray icon also needs the `tray` extra:
`uvx --from "quotemem[tray]" quotemem serve` or `pip install "quotemem[tray]>=0.4"`
([Tray icon](configuration.md#tray-icon)).

Or install from a clone:

```bash
git clone https://github.com/QuoteMem/QuoteMem.git
cd QuoteMem
uv sync                  # core service
uv sync --extra bench    # also the benchmark tools (pyarrow, tiktoken)
```

From a clone, run each `quotemem` command below as `uv run quotemem ...`.

`pyproject.toml` pins only the direct
dependencies, so `uv sync` resolves the newest allowed versions of the
transitive ones. CI also pins those, with
[`.github/ci/constraints.txt`](../.github/ci/constraints.txt); to install that
exact set, run `uv venv` and then
`uv pip install --constraints .github/ci/constraints.txt -e ".[bench]"`.

## Run the HTTP service

There are two ways to run the service:

- `quotemem serve` is the long-lived memory service for agents and the
  plugins below. Start here.
- `quotemem bench serve` is the benchmark service with the Agent Memory
  Leaderboard (AMLB) `/add` and `/search` routes (see
  [Benchmark service](benchmarks.md#benchmark-service-quotemem-bench-serve)).

## Quickstart: `quotemem serve`

The service works with any OpenAI-compatible chat and embedding endpoints.
Keys are read only from environment variables; never put them on the command
line. `DASHSCOPE_API_KEY` is an Alibaba Cloud Model Studio key, from
[bailian.console.aliyun.com](https://bailian.console.aliyun.com) (China region).
With only that key set, the defaults apply: DeepSeek v4.1 flash for chat and
`qwen3.7-text-embedding` for embeddings, both on Model Studio. Another service:

```bash
export QUOTEMEM_CHAT_PROVIDER=custom                        # not Model Studio
export QUOTEMEM_CHAT_BASE_URL=https://api.deepseek.com/v1   # any OpenAI-compatible chat API
export QUOTEMEM_CHAT_MODEL=deepseek-chat
export QUOTEMEM_CHAT_API_KEY=...
export QUOTEMEM_CHAT_STRUCTURED_OUTPUT=json_object  # for JSON mode
export QUOTEMEM_EMBED_PROVIDER=custom
export QUOTEMEM_EMBED_BASE_URL=https://api.openai.com/v1    # defaults to the chat URL
export QUOTEMEM_EMBED_MODEL=text-embedding-3-small          # bound to the store on first start
export QUOTEMEM_EMBED_API_KEY=...                           # else DASHSCOPE_API_KEY, else the chat key

quotemem check   # read-only: checks the settings and probes both providers
quotemem serve   # http://127.0.0.1:28765; the bearer token goes to <data-dir>/token
```

- `quotemem check` prints one JSON line. When a probe fails it names the
  `role` (`chat` or `embedding`), the `code` (such as `http_401`), the
  provider's own `provider_code` when its reply gives one (such as
  `Arrearage` or `invalid_api_key`) and a `hint`.
- The service URL is `http://127.0.0.1:28765` by default; `--port` changes
  the port. Once the store is open, the service records its address in
  `<data-dir>/service.json` and removes it when it stops; the plugins and
  commands on this computer read it ([Configuration](configuration.md#quotemem-serve)).
- A port that is in use stops `quotemem serve` with exit code 1 and one JSON
  line with the code `port_in_use`. It names the program that holds the port
  when the system tells (on Windows, a port in a reserved range is named as
  such) and how to choose another port.
- The service listens on loopback only, unless `--allow-remote` is given.
- Data lives in `QUOTEMEM_DATA_DIR` or `--data-dir` (default
  `$XDG_DATA_HOME/quotemem` or `~/.local/share/quotemem`). By default every
  request uses the service's one main user, whatever `user_id` it names; in
  multi-user mode one store serves every `user_id`, each in its own scope
  ([Which user](#which-user)).
- To delete a whole data folder, stop the service first. The store keeps
  some of its folders read-only, so a plain `rm -rf` stops with "Permission
  denied"; make them writable first:
  `chmod -R u+w <data-dir> && rm -rf <data-dir>`. On Windows,
  `Remove-Item -Recurse -Force <data-dir>` removes it as it is. To remove one
  user's memories, use `quotemem delete-user` instead.
- Without a token in the environment, one is generated into
  `<data-dir>/token` (mode 0600) on the first start. Clients and the commands
  below read it from there. Do not export the token in the shell that starts
  an agent: the agent's own shell tool would inherit it.
- A missing or malformed setting, such as no chat key, stops
  `quotemem serve` at once with exit code 1 and one JSON line that names the
  variable to set. Nothing is written and no port is bound. A store that
  another process is using stops it the same way.
- With the settings in place, the port is bound before the providers are
  probed. Until the store is open, for example while a provider is
  unreachable, the memory routes and `GET /health` answer 503 with
  `Retry-After`, and `GET /agent/status` says what is failing and how to fix
  it.
- Stop it with Ctrl-C; it drains in-flight requests before it exits.

Write a conversation turn, then search it. The token file is `token` in the
data directory; with `--data-dir`, use that directory instead. If
`QUOTEMEM_TOKEN` or `QUOTEMEM_HTTP_AUTH_SECRET` is set, the service uses that
token and writes no file; send that value instead.

```bash
TOKEN_FILE="${QUOTEMEM_DATA_DIR:-${XDG_DATA_HOME:-$HOME/.local/share}/quotemem}/token"

curl -s http://127.0.0.1:28765/memory/add \
  -H "Authorization: Bearer $(cat "$TOKEN_FILE")" \
  -H "Content-Type: application/json" \
  -d '{"user_id": "u1", "session_id": "s1", "request_id": "r1",
       "messages": [{"role": "user", "content": "I moved to Lisbon last spring."}]}'

curl -s http://127.0.0.1:28765/memory/search \
  -H "Authorization: Bearer $(cat "$TOKEN_FILE")" \
  -H "Content-Type: application/json" \
  -d '{"user_id": "u1", "query": "Where do I live?"}'
```

- `/memory/add` returns after the new memories are stored and searchable.
  With the header `Prefer: respond-async` it answers `202` as soon as the
  turns are durably saved; send the same request again to read the result.
- What the user said in a saved message is usually searchable as a message hit
  within about a second, before its memories are made, even while the user's
  earlier messages are still being read into memory. Such a hit ends with the
  line `Status: not_reviewed`: the user said it, and it is newer than the
  memories made before it, but it is not yet checked. Its `id` is the one the
  part is stored with, unless a forget of the user's or a failed attempt to
  prepare or store it comes first; then it is stored under a new id. None is
  shown while a forget of the user's is running, or planned and not yet
  carried out (at most until its plan expires), or while one of the user's
  saved messages asks to forget something and that request has not been
  carried out yet. Once the user has forgotten something, a message of
  theirs is searchable only once it has been read into memory and checked
  against what was forgotten, whether it is saved or already stored. It is
  shown sooner only when it is still waiting 1.5 seconds after it was saved,
  because an earlier batch of the same user is still being read, and a check
  then passes. For each user message of the batch, three chat calls each
  read the message, the session's batch before it (withheld text masked),
  the batch's other messages and the user's forgotten statements. They must
  find that the model knows every word and that the message does not state,
  restate, translate, romanize or hint at a forgotten statement. One more
  call reads the batch's unusual words (words outside common English,
  French, Spanish and German words, capitalized words inside a sentence,
  words with other letters or tone digits, hashtag pieces and words in
  another script), out of their sentences, and must find that none of them
  could stand for a forgotten statement. Every call also carries a made-up
  statement and a message or word that stands for it. The answers are
  numbers and true or false values, and nothing of the check is stored. The
  message waits for its reading when any of these holds:

  - a call finds such a message or word, or a word the model does not
    know, or its answer misses the made-up statement or cannot be read; the
    batches of its session from half an hour before or after it wait as
    well;
  - a call gets a provider error or no answer within eight seconds; that
    user's checks then pause for 5 seconds, doubling with each failure in a
    row up to 5 minutes (when the checks of two users fail in a row, every
    user's checks pause), the batch is checked again when the pause ends,
    and the later batches of its session wait until it is checked;
  - the user has forgotten more than 16 statements, or more than 3,000
    characters of them;
  - the batch has more than two user messages, a system message, a message
    from another participant, a user message over 4,000 characters, more
    than 24 unusual words, or one over 64 characters;
  - the batch before it and the batch's other messages are over 6,000
    characters, or the session's order cannot be confirmed (another
    conversation's messages, a batch that arrived after a later one, or
    times that do not follow the order in which the batches were stored);
  - the batch before it had words withheld by a forget less than half an
    hour ago;
  - scrubbing is on and both a forgotten statement and a message read with
    the batch hold an email address or a phone number;
  - the chat model is neither `deepseek-v4.1-flash` nor that name followed
    by a date, such as `deepseek-v4.1-flash-1017`, or the provider refuses
    to turn reasoning off;
  - checks have used a tenth of the day's chat calls or budget, or less
    than a quarter of either is left;
  - a check would bring the user's check calls of the last hour over 240,
    or the service's over 2,400;
  - within half an hour after the service starts;
  - for a day, also across restarts, once a part this check showed is
    withheld as a restatement when it is read; once three users are
    stopped this way, for every user.

  The assistant's messages of such a user always wait for their reading. After
  the service restarts, it prepares the saved messages again, a few users at a
  time, for up to 512 users found among the 32,768 oldest messages waiting to
  be stored; another user's are prepared when that user saves a message. A
  message saved more than 30 minutes earlier is not shown this way. When the
  embedding of a saved message fails, none of the user's saved messages is
  shown this way until it is embedded: the service tries again when the user
  saves a message, or when any message is stored or dropped or an embedding
  succeeds, at least 5 seconds after the last failed embedding (the wait
  doubles with each failure in a row, up to 5 minutes, but not for an
  embedding that started during it), and never on a timer. A message another
  user saves during the wait is held back too: it is shown only once, after
  the wait, that user saves another message or any message is stored or
  dropped, or once an embedding succeeds. Only the default Search profile
  (`interactive`) shows them; `QUOTEMEM_EARLY_SEARCH=0` turns this off.
- `/memory/add` and `/memory/search` take the AMLB `/add` and `/search`
  bodies, relaxed for ordinary chat: `user_id`, `session_id`, `request_id`
  and `top_k` may be omitted.
- A message's `timestamp` is when it was said: Unix milliseconds or seconds,
  or an ISO 8601 string. Dates in the message such as "tomorrow" or "last
  month" are counted from it. `utc_offset_minutes` is the sender's UTC offset
  at that time (480 for UTC+8, -300 for UTC-5); an ISO 8601 timestamp with an
  offset (`2026-11-28T07:30:00+08:00`) gives it too. It is a whole number of
  minutes from -1080 to 1080 (18 hours either side of UTC), and an offset
  other than 0 needs a `timestamp`; any other value makes the Add invalid.
  With an offset, such dates count from the sender's own day, month and year,
  a time in hours ("3 hours ago") is the moment it names, and Search shows
  the message's date as the sender's day. Without one, they count in UTC. The
  plugins send a timestamp with each timed message they save, and its offset
  with it (none when the computer is on UTC); the MCP tool `quotemem_add`
  sends neither.
- In the `agent` Add mode (the default), a `user` message is the user's own
  words. A `speaker` or `source_participant` set on it is ignored, so
  first-person facts and updates always bind to the user. Put another person's
  words in the content with a line label (`Alice: I moved to Lisbon.`). An
  `assistant` message keeps its `speaker`. The `lean-local` and `full` Add
  modes keep the `speaker` of every message. `quotemem rebuild` applies the
  rule of the new store's Add mode. The MCP tool `quotemem_add` sends a
  `speaker` only on `assistant` messages, in every Add mode.
- A successful Add also carries an `agent` object: `status` (`stored`, or
  `partial` when a fact was rejected or left unresolved), `reasons` (the
  reason codes of those facts, with counts), `items` (each fact's category,
  reason code, `memory_ids` (the memories it wrote, or the one already stating
  it) and `target_memory_ids` (the memories it ended or contradicted): ids of
  memories a read still shows, never text), `added` (how many new memories a
  read still shows) and `forgets` (what each forget request in the chat did:
  `withheld_spans` counts the sentences restating the fact withheld besides
  the forgotten memories' own quotes).
- With the default Search profile (`interactive`), Search makes no model call
  besides the query embedding and keeps to a 2.5-second deadline. Each memory
  hit carries a `Status:` line (`current`, `past` or `possibly_outdated`).
- With the default Search profile, a Search body may add `as_of` to search the
  past:
  `{"mode": "world", "at": <epoch ms>}` or `{"mode": "knowledge", "at": <epoch ms>}`.
  - `world` answers what held at that time, by the dates the store holds: the
    memories valid then, and as hits only the message parts said by then.
  - `knowledge` answers what the store knew at that time: each memory as it was
    recorded by then. It returns no message parts, and `at` must not be in the
    future.
  - Each memory's `Status:` line is read at that time, from what the read shows.

Routes:

| Route | Purpose |
|---|---|
| `POST /memory/add`, `POST /memory/search` | Write turns; search memories (AMLB `/add` and `/search` bodies) |
| `POST /memory/history` | Version history of a memory |
| `POST /memory/provenance` | The quotes and the review verdict behind one version |
| `POST /memory/add-results` | Each fact of one Add, with its reason code and memories |
| `POST /memory/list` | One page of a user's memories, with their status and quotes ([List the memories](cli.md#list-the-memories)) |
| `POST /memory/graph`, `POST /memory/graph/mark` | The console's reads for the Memory universe and the Memory web: all of a user's memories with their entities; a mark that changes with each forget ([Memory graph](#memory-graph)) |
| `POST /memory/forget/prepare` | Step 1 of a forget: the body names exactly one of `statement` (the user's words) or `memory_id` with `expected_revision_id` |
| `POST /memory/forget/confirm` | Step 2: send back the prepare's `confirmation` unchanged |
| `GET /agent/ready` | 200 once serving (no token) |
| `GET /agent/listener` | With `x-quotemem-challenge`: proof that this service holds the token, for the address and port it listens on (no token sent; only on a loopback address, to a client on this computer); the plugins and the `quotemem` commands check it before they send the token (a `localhost` URL is checked and used as 127.0.0.1) |
| `GET /agent/status` | Phase, store binding, provider health and counters, without content |
| `POST /agent/admin/delete-user` | Erase one user |
| `POST /agent/admin/repair` | Inspect, resume or skip a quarantined user |
| `GET /health` | 200 once the store is open and accepts traffic, 503 before |

- A successful `/memory/search` answer carries the header
  `x-quotemem-forgets`: `none` when the user has no forget on record, `some`
  when they have one, of any age and made in any way. In the agent Add mode,
  a forget the service prepared a plan for counts, even if it is never
  confirmed. The header is left out when the store cannot say. The plugins add the user's
  recent messages, which the service has not received yet, only on `none`.
- Secrets ([Secrets](configuration.md#secrets)). `GET /agent/status` and
  `quotemem check` always report `controls.keep_secrets` (`QUOTEMEM_KEEP_SECRETS` is on)
  and `controls.secrets_hidden` (it is off in a data directory that kept secrets). In such
  a data directory, each provider role's record also counts `scrubbed_secrets` (values
  replaced by placeholders) and `secret_binding_refused` (facts refused because a reply
  moved a placeholder to a fact whose quotes do not hold it).
  - With the setting on, every successful answer of `/memory/add`, `/memory/search`, the
    forget routes and `/agent/status` carries the header `x-quotemem-secrets: kept`.
  - A client that sends content it did not redact says so with the request header
    `x-quotemem-secrets: kept`; a service with the setting off then hides every secret it
    recognizes in that request before anything else, and refuses such a request too large
    to read with 413 `invalid_request`. A client may also send `x-quotemem-value-salt` (64
    hex digits).
  - With the setting off, `/memory/search` replaces each secret the service recognizes
    in `query` (a string or text parts) and `options`, and a forget prepare in its
    `statement`, with `[redacted credential]` before it searches, from every client, and
    `/memory/search` refuses a body too large to read with 413 `invalid_request`.
    In either position, the store's record of each Search holds its query with the
    secrets hidden.
  - A prepare can show a kept secret's kind and the last four characters of a value
    of at least 16 characters. It can list other matching memories in
    `secrets.also_forgotten` with a memory ID, a masked statement, and `via: value`.
    A confirmed forget or an Add that sweeps a kept value can return a `secrets` report.
    See [The sweep report](forgetting.md#the-sweep-report).
  - If the request supplies `x-quotemem-value-salt`, a sweep can return
    `forgotten_value_digests` and `forgotten_value_windows` for local masking.
    The digests use HMAC-SHA256. Each window gives the length, rolling fingerprint,
    and digest of a long value in composed Unicode.
  - With the setting off in such a data directory, every answer that carries stored text
    shows `[redacted credential]` in place of each kept value, and a Search query has its
    kept values and the credentials it holds hidden before the Search. Such an answer too
    large to read whole (over 16 MiB) answers 500 `response_too_large`.
- The bodies of three read routes:
  - history: `{"schema_version": 3, "user_id", "memory_id"}`;
  - provenance:
    `{"schema_version": 2, "user_id", "target": {"kind": "memory", "memory_id"}}`;
  - add-results: `{"schema_version": 1, "user_id", "session_id", "request_id"}`.
- History and provenance answer 404 `memory_not_found` for an id that names
  no memory of the user: an unknown id, a forgotten memory, or the id of a
  message hit from Search.
- A forget prepare that names both `statement` and `memory_id`, or neither,
  answers 422 `invalid_request`. A prepare by statement that matches no
  memory returns `"status": "nothing_matched"` and `"confirmation": null`.
- Forget bodies also carry `schema_version: 1`, `user_id`, `client_session_id` and
  `request_id`. Send the confirmation before the prepare's `expires_at`.
- A forget by ID can return a schema version 2 or 3 response. The HTTP client reads
  both. Version 3 can return `incomplete` with `remains`. An entry gives `surface`,
  `row_ref`, `kind` and `count`. The response type allows `unchecked`, `restated`,
  `readable`, `protected`, `bundled` and `changed` as kinds.
- Treat `incomplete` with `remains` as final. If a confirmation is still in progress,
  resend the same confirmation. A repeat for a completed request gives the same verdict.
- The bench route names (`/add`, `/search`, `/memory/why`,
  `/memory/add-items`, `/memory/forget`, `/memory/forget/statement/prepare`
  and `/memory/forget/statement`) answer 422 `invalid_request` here; there
  are no aliases. `quotemem bench serve` keeps them.

Other commands, all with `--help`:

- `quotemem export` writes a backup of the store's source messages and
  forgets; `quotemem rebuild --from OLD --to NEW` replays one into a new store.
  The rebuild writes only into the new data folder.
- `quotemem compact` rewrites the stopped store's database files with only
  their live rows; `quotemem doctor --compact` runs it
  ([What stays in the store's files](forgetting.md)).
- `quotemem delete-user --user-id X` erases one user.
- Run `quotemem repair --user-id <id>` to resume a user's stopped Adds in `agent` mode.
  After repair, the client sends the refused Add again. Use `--inspect` to see the
  current state or `--skip` to release a stopped Add without resuming it. Repair runs
  any pending forget for the user first.
- `delete-user` and `repair` call the running service
  ([Reaching the service](cli.md#reaching-the-service)).
- `quotemem memories` lists one user's memories ([List the memories](cli.md#list-the-memories)).
- Each command exits 0 on success, 1 on a failure and 2 on a usage error.
- `install`, `mcp`, `hook`, `doctor`, `setup`, `status` and `stop` are commands
  of the npm package `quotemem`. The Python command answers them with
  ``that is a plugin command: run `npx quotemem <command>` `` on stderr and
  exits 2.

## Which user

One person is one user. `quotemem serve` keeps one main user, and every
request uses it, whatever `user_id` it names: `default`, `admin`, an OS account
name or a name an app made up all reach the same memories. This holds for
saving, Search, the memory list, forgetting and every other memory route. Each
answer names the user it used in the `x-quotemem-user` header (percent-encoded),
and `GET /agent/status` names it as `default_user_id`.

The main user is the memory name `npx quotemem setup` asks for last. Enter
keeps the saved name, or on a first setup your OS user name. Use the same name
on every device that shares one memory, for example through the cloud copy.
`--user NAME` gives it without the question. Setup saves it as
`QUOTEMEM_USER_ID` in `~/.quotemem/service.env`, for the service, and in
`~/.quotemem/env`, for the agents; a plugin passes it on to the service it
starts. A service started with no name (`--user-id`, else `QUOTEMEM_USER_ID`)
keeps the one its first start chose, your OS account name, in
`<data-dir>/main-user`.

### Several users

To keep every `user_id` a user of its own, start the service in multi-user
mode: set `QUOTEMEM_MULTI_USER=1` (in `~/.quotemem/service.env` for the service
the plugins start), or run `quotemem serve --multi-user`. Then each request
uses the user it names, and a request that names none uses `--user-id`.

OpenClaw's `userScope: sender` gives each sender of a chat a memory of its own,
so it needs multi-user mode. A one-user service refuses those requests with
403 `multi_user_required`. The plugin then warns, says how to turn multi-user
mode on, and keeps the chats on its computer until the service takes them.

### Memories under other names

Memories that an earlier release saved under another name stay under that
name; nothing moves them. The console lists such users apart from yours and
shows a one-line note while any holds memories. To keep a user's memories, pick
the user and use **Export JSON** in Memories. To remove a user, use
**Erase all memories** in Settings or `quotemem delete-user`.

## Console

`quotemem serve` also serves the memory console, a page for the person whose
memories these are. It shows:

- the service: its state, Add mode, review, models and provider hosts (never
  a key), the store's health and the day's spend;
- the tools that use the memory, each named by the `x-quotemem-client`
  header its requests carry (`claude-code/<version>`, `mcp:cursor`; the plugins,
  the MCP server and the `quotemem` commands send one): whether it is using
  memory now, connected in the last 15 minutes or idle, its version, users,
  sessions, counts for today and in all, and its latest requests;
- each user's memories in three views: the Memory list, a table you can
  sort (or cards), with the tool that saved each
  ([Which tool saved a memory](#which-tool-saved-a-memory)), their quotes,
  history and provenance, a search, and buttons to add, correct or forget
  a memory, or erase a user. It shows the main user
  ([Which user](#which-user)). Users that hold memories under other names
  are listed apart, as **Other users, not written by your apps**, with their
  counts, and the console never opens on one by itself; with none, there is
  no user list. Add names the user it saves for, and for another user it asks
  you to press Remember again. In multi-user mode the list shows every user. The Memory universe and the Memory web draw the same
  memories in 3D ([Memory universe and Memory web](#memory-universe-and-memory-web)).

`quotemem open` ([Open the memory console](cli.md#open-the-memory-console))
opens it with a fresh sign-in, and so does the tray icon the service shows in
a desktop session ([Tray icon](configuration.md#tray-icon)).

The console signs in without the token reaching the page. `POST
/agent/console/code` (with the token) returns a one-time code, valid for 60
seconds, and the URL `http://127.0.0.1:<port>/console/#code=<code>`; the page
trades the code once for a session: a cookie (`HttpOnly`, `SameSite=Strict`)
and a page key, valid 12 hours and kept in memory only (a restart signs every
page out). A code presented a second time within its minute ends the session
it gave. On Linux every user can read a program's command line, so another
user can see the link that `quotemem open` or the tray icon gives the
browser. There the service trades a code only over a connection of its own
user, as `/proc/net/tcp` names the owner of each socket: a request from
another user's connection is refused with 403 `console_other_user`, and the
code stays valid for your own page.

It is protected so that only you, on this computer, can use it:

- Every console route answers only on a loopback address, to a client on this
  computer; elsewhere it answers 404.
- Each request must name the service in `Host` (`127.0.0.1`, `localhost` or
  `[::1]` with its port), so a web page whose name is pointed at this computer
  cannot read it. A browser's `Origin`, when sent, must be that same address.
- Every request needs both the session cookie and the page key, in the
  header `x-quotemem-console`. A browser sends the cookie to any program on
  this computer's loopback address, whatever its port; the key stays in the
  page. A change also needs a JSON body, which a form on another site cannot
  send. Bodies are limited to 64 KiB (an Add to 256 KiB).
- Every answer carries a strict `Content-Security-Policy` (no inline script,
  no other origin), `X-Frame-Options: DENY`, `nosniff` and `no-referrer`. The
  page's files are a fixed list read when the service starts: at most
  16 MiB together. A file past that is not served, and the service writes
  a JSON line `{"event": "console_file_skipped", "file", "bytes", "limit"}`
  to its output naming it.
- The console's own reads and changes run through the same routes as any
  tool's, with every check and the content-free request log. They are listed
  as the client `console`, which no other request can claim.

Under **Settings**, open **Models and providers**. Set the provider, model and base URL
for Chat, Judge or Embeddings. The Judge can follow **Same as chat**. **Check and save**
applies settings after the provider checks pass. The embedding model must match the model
bound to the store. See [Models and providers](configuration.md#models-and-providers).

The records of the tools (ids, versions, counts, times and user ids; no
memory, quote or query) are kept in `<data-dir>/console/clients.json`
(mode 600).

| Route | Purpose |
|---|---|
| `POST /agent/console/code` | A one-time sign-in code and the console URL (token required); `{"show_tray": true}` also shows the tray icon again |
| `GET /console/` | The console page and its files |
| `GET /console/universe/` | The Memory universe and Memory web page, answered `no-store`; `GET /console/universe` redirects there (302) |
| `POST /console/api/session`, `POST /console/api/logout` | Trade a code for the session cookie and page key; end the session |
| `GET /console/api/overview`, `clients`, `activity`, `users` | The service, the tools, the latest requests, the users |
| `POST /console/api/memories`, `history`, `provenance`, `search` | The memory reads (`/memory/list`, `/memory/history`, `/memory/provenance`, `/memory/search`) |
| `POST /console/api/graph`, `graph_mark` | The reads of the Memory universe and the Memory web (`/memory/graph`, `/memory/graph/mark`; [Memory graph](#memory-graph)) |
| `POST /console/api/add`, `forget/prepare`, `forget/confirm`, `delete-user` | Add a memory in the user's words; forget; erase a user |
| `POST /console/api/tray` | Show or hide the tray icon |

### Memory universe and Memory web

The switch above the memories, Memory list · Memory web · Memory universe ·
Transit map, opens the other three views on a page of their own,
`/console/universe/`, in the same tab and with the same sign-in; its own
switch leads back to the Memory list. The views run from wide to close, and
the keys `1`, `2` and `3` open the Memory web, the Memory universe and the
Transit map. A memory's details in the list link to it ("Show in the Memory
universe"), and a memory's card there opens it in the list ("Open in the
table").

- The Memory universe is the timeline of one person or thing you talked
  about: each one it shares memories with has a lane along the time axis,
  and you can play time or move through it.
- The Memory web shows one moment: who is connected to whom, each shared
  memory a filament of light between them.
- The page shows the user the console tab shows. It reads the graph once
  per load (`POST /console/api/graph`) and keeps memory text and names in
  the page only, never in the browser's storage or the address. When its
  session has ended it asks you to sign in again from the console.
- For a large store, a load holds the newest 5,000 memories within 8 MiB,
  and the page says so in a quiet notice. The Memory web draws at most 60
  planets at once (first you, the one in focus, your picks and the selected
  one, then those with the most remembered at that moment); the Memory
  universe draws at most 48 lanes and names at most 40 of them at once, the
  rest on hover.
- The page loads again when what it shows may be stale: after an Add, a
  forget or an erasure in another console tab of the same browser, when it
  comes back into view or from the browser's back and forward cache, and
  when the forget mark (`POST /console/api/graph_mark`, asked every 30
  seconds while the page is visible) shows a forget made anywhere. The page
  is answered `no-store`, so going back to it loads it again rather than
  showing a copy that may hold a memory forgotten since.
- The console's Activity lists a tool's `/memory/graph` reads as "Memory
  universe" and counts them as reads; `/memory/graph/mark` reads are not
  listed.
- Two looks draw the same views: Cosmos (the default: space, light and
  glow) and Comic (ink outlines, flat colours and halftone dots, with the
  scene's motion stepped at 12 frames a second). In Comic the memory card
  is a comic panel too: your own words sit in speech balloons and the
  assistant's in square narration boxes. The Cosmos · Comic switch sits
  with the view's own controls at the bottom right of the Memory web and
  the Memory universe, beside 2D / 3D and Best view (on a screen 840 px
  wide or narrower, on its own row above them). It remembers the choice in
  this browser and reloads the page. `#skin=comic` or `#skin=cosmos` in the
  address picks one for that load and remembers it too; `#twos=0` keeps the
  Comic look's motion smooth. When the system asks for reduced motion, the
  Comic look neither steps nor shifts its print. The Comic look's files are
  loaded only while it is on.

### Transit map

The fourth view, Transit map, lays the same memories out as a transit map,
on the same page (`/console/universe/#view=transit`; the switch above the
memories and the `3` key open it too). It uses the page's one load of the
graph: nothing more is requested or kept. The entity picker chooses the
subject, and the time bar (and Play) sets the moment both panes show.

- **The line (left pane).** The chosen subject's memories up to the
  time bar's moment, as stops on its line: each stop is one memory, named
  by its sentence. Beside it run your lane and one partner's lane (your two
  closest partners when the subject is you); a memory about several
  subjects at once is an interchange, reached from the lane by a short
  notch. "+N lines" lists the subject's other partners, and picking
  one makes it the lane. A seal says who a memory is about; amber dashes
  mark your own words (one for each time you said it), a grey box marked
  Assistant a memory only the assistant said, a slashed stop one that is no
  longer true (a dashed arrow leads to the stop that replaced it), "?" one
  to be checked and "⊣" a retraction. The legend below the panes explains
  the marks ("How to read it" on narrow screens and beside an open card).
- **The magnifier.** A window of a few consecutive stops (three; two on a
  phone or a tablet, or when three names would not each fit whole on two
  lines), every one named in full. Outside it the line is time over a
  12-month page, compressed on either side: a stop named there is a short
  grey bar, and every other stop on one side folds into a capsule, "⋯N
  stops". Activating a fold moves the magnifier to the stops beside it.
  Drag the magnifier with a mouse or a finger; with it focused, ← and →
  move it by its own width, Shift+← and Shift+→ by ten times that, Home
  goes to the oldest stops, End back to the newest, and Enter centres it on
  the selected memory.
- **The system map (right pane).** The chosen subject is the hub. With you
  chosen, every subject with memories by the moment is a line from it,
  thicker for more remembered: at most seven, which keep their places while
  time moves, and the top lines name their newest stop. With another subject
  chosen, its lines are the subjects it shares memories with (you among
  them), at most seven, strongest first, and each holds the chosen subject's
  memories about that partner (its label counts those). The strongest line
  names up to two of its stops, newest nearest the hub, with folds between
  them that move the magnifier on the left; the newest memory about the hub
  and its two strongest partners is named too, and the other lines are
  faded. A line whose newest memory is a retraction ends in a buffer stop.
  The hub selects its subject, and a line moves the hub to its own subject.
  The bottom-right corner shows how many of the user's memories have been
  forgotten: the number only, never what they were.
- **Selecting.** Click a stop, a name, a grey bar or a dot, or press Enter
  or Space on it, to open the memory's card (the same card as in the other
  views); the selected stop is ringed in amber. Click a line, an arm or a
  seal to make that subject the line. Tab moves through the panes in
  order, and Esc closes an open list, then the selection.
- **On a phone** (760 px wide or narrower), one pane shows at a time:
  the Line · System map tabs switch them (← and → on the tabs too), and
  the magnifier holds two stops.
- **Its own look.** The Transit map is drawn flat in either look, Cosmos
  or Comic (it has no look switch; the other two views have it), and
  follows the console's light or dark theme.

### Which tool saved a memory

Each memory in the console, in `POST /memory/list` and in `quotemem memories`
carries a `source` field. When the source is known, it names the tool whose Add
saved it, for example
`{"client": "claude-code", "version": "<version>", "at_ms": 1764600000000,
"action": "added"}`.

- `client` and `version` are what the Add's `x-quotemem-client` header said
  (`claude-code`, `codex`, `mcp:cursor`, `quotemem-cli`, `console`, ...). A
  tool names itself; the service does not verify it. An Add without a valid
  header is `"client": "unknown"`, which `quotemem memories` shows as "an
  unknown tool".
- `at_ms` is when the service received the Add.
- `action` is what that Add did: `added` (it created the memory),
  `corrected` (it wrote the memory as a correction or update of another, or
  revised it in place), `supplemented` or `unchanged` (it supported a memory,
  or found it already stated).
- A memory keeps the newest Add that wrote it (`added` or `corrected`), whose
  statement is the current one. A memory no recorded Add wrote keeps the
  oldest Add that supported or restated it. The service orders Adds by when
  it received them, the order the store runs a user's Adds in, so a tool that
  reads its result later (`Prefer: respond-async`) still gets the right
  source.
- `source` is `null` for a memory saved before the service kept sources, by
  a rebuild's replay, or whose record was dropped. A rejected or unresolved
  fact saves no memory and no source.

The History and Provenance reads of the console carry the same `source` on
the memory and on each version. The service keeps one row per memory in
`<data-dir>/console/sources.sqlite3` (mode 600): the user id, the memory id,
the tool's id and version, the time and the action, and, for an Add
acknowledged early, its session and request ids until its result is read
(at most 7 days). It never holds a memory, quote or query. Every write is one
transaction, and deleted rows are zeroed in the database file.

Forgetting covers it. A row lives only as long as its memory:

- Once it has answered a forget confirmation, a repair, a list read or an Add
  whose in-chat forget removed something, the service checks the user's
  forget counters in the store. When they moved, it asks the store which of
  the user's recorded memories still exist and drops the row of every memory
  a forget took. A list read only names memories the store still holds.
- A console History or Provenance read first checks the memories it names.
- Every 30 seconds while it serves, the service checks every user, so a
  forget that finished in the background or before a restart is covered too.
- Erasing a user (`delete-user`) drops all of that user's rows at once.

### Memory graph

`POST /memory/graph` and `POST /memory/graph/mark` are the console's reads
for the Memory universe and the Memory web. They are documented because any
holder of the service token can call them, as with `/memory/list`, but their
shape serves the console: it is schema 1 and may change.

- `/memory/graph` takes `{"schema_version": 1, "user_id"}`, with optional
  `limit` (1 to 5,000, the default) and `before_ms` (only memories told
  before that time, in Unix milliseconds). It reads the user's
  memories at one moment, with the same status and forget rules as
  `/memory/list`, and answers `now_ms`, `forget_mark`, `truncated`, the
  `counts` of each status, `forgotten`, `memories` and `entities`.
- Each memory carries its `statement`, `status`, `kind`, its delivered
  `quotes` (who said each, when, its text and which message it quotes), when
  it was told (`told_at_ms`, the earliest said time of those quotes, else
  when it was recorded, with `told_basis`), its anchors and `supersedes`
  links, and, for a memory that is no longer current, when its status began
  as far as the store can tell (`status_since_ms`, with `status_basis`
  `ended`, `replaced` or `unknown`). It carries no `source`.
- Each entity carries its `entity_type` (`user`, `person`, `pet`, `project`,
  `place`, `organization`, `group`, `activity`, `object`, `event`, or
  `other`) and the `names` the returned memories give it, so a name leaves
  with the memory that gave it.
- It keeps the newest memories, by when they were told, up to `limit` and
  within 8 MiB of encoded memories; `truncated` says whether any were left
  out. A user the store has never seen gets a graph with only the user.
- `forgotten` is how many of the user's memories completed forgets have
  removed. It is only that number: it names no memory, time or entity, it is
  the same for any `limit` or `before_ms`, and another user's forgets never
  count. A forget of sentences no memory stated, an erasure and an ended
  memory are not counted; a forget counts once it has completed. Besides
  the user's own forgets, it counts the memories removed when a kept secret
  is forgotten (every memory holding its value), by the check that forgets a
  forgotten fact told again in an Add, and by the safety pass of
  `quotemem rebuild`. Deleting the user starts the count at 0 again, also
  when the same user id is used again later. A store made with
  `quotemem rebuild` counts only the forgets it ran itself, so the number
  there is usually lower.
- `/memory/graph/mark` takes `{"schema_version": 1, "user_id"}` and answers
  `{"schema_version": 1, "mark"}`: a short digest that every committed forget
  or erasure of the user changes (null when the store has no scope for the
  user). The graph carries the same value in `forget_mark`, so a page that
  holds a graph can tell when to load it again.
- A body either route does not accept answers 422 `invalid_request`. The
  service keeps the last graph it built for up to a minute while the store
  is unchanged; every forget and user deletion drops it.

## Import past conversations

The plugins save the turns that happen after QuoteMem is installed. To bring in the
conversations a tool kept before, import them:

```bash
quotemem import claude-code            # the last month: a preview, then a question
quotemem import codex --range 90d      # the last 3 months
quotemem import cursor --since 2026-09-01 --until 2026-10-31
quotemem import claude-code --range all --dry-run    # the preview only
quotemem import claude-code --range new              # what came after the last import
quotemem import status                 # every tool's imports and jobs
quotemem import pause|resume|cancel <job id>
```

The tools read are Claude Code (`~/.claude/projects`, or `$CLAUDE_CONFIG_DIR/projects`), Codex
(`~/.codex/sessions`, or `$CODEX_HOME/sessions`) and Cursor
(`~/.cursor/projects/*/agent-transcripts`). The service reads only these folders of the user it
runs as. Compressed Codex sessions (`.jsonl.zst`) are read when the `zstandard` package is
installed, or on Python 3.14; otherwise the preview counts them as not read.

- **Preview first.** The preview lists the sessions and turns the import would send, the turns
  it skips and why (commands, acknowledgements, turns the plugin already saved, turns imported
  before, a turn still in progress), the projects, how many messages had secrets redacted, and an
  estimate of the model calls, tokens, cost and time. The estimate counts about three chat calls
  for each Add of up to three turns. The cost uses the prices in
  `QUOTEMEM_CHAT_PRICE_INPUT_PER_MTOK`, `QUOTEMEM_CHAT_PRICE_OUTPUT_PER_MTOK` and
  `QUOTEMEM_EMBED_PRICE_PER_MTOK`; without them no cost is shown. Nothing is sent until you
  answer `y`, or give `--yes`. A preview waits 30 minutes for its confirmation.
- **Choose what goes in.** `--project PATH` imports only that project folder (for Cursor, the
  folder name under `~/.cursor/projects`), and
  `--exclude-project PATH` and `--exclude-session ID` leave some out. Imported turns go to the
  memory your live turns use (`QUOTEMEM_USER_ID`, else your OS user name); `--user` names
  another. The project is kept only to choose what to import.
- **The same write path.** Each turn is sent as the plugins send a live one: the same skipped
  commands and acknowledgements, secrets redacted unless the service keeps them, long messages
  cut at 12,000 characters, the original dates and your UTC offset. Turns go in Adds of up to
  three, through extraction and review like any other Add, named `import:<tool>` among the tools
  that saved a memory.
- **In the background.** The service runs the import; closing the terminal or the console does
  not stop it, and `--follow` prints its progress. One import runs per tool at a time, and a
  new preview of that tool waits until it ends. It sends
  one Add at a time, only while no live Add is being read and none arrived in the last 5
  seconds, with a pause of at least one second between Adds. With a daily cap set, it stops for
  the day once half of the day's chat calls or budget is used. It resumes after a restart, and
  pause and resume take effect after the Add in flight. A cancelled import still reads back the
  Add it had sent, so its turns are known stored.
- **Never twice.** Each Add's request id comes from the tool's own session and turn ids, and the
  service keeps which turns were imported: importing the same range again sends nothing, and a
  wider range sends only the turns not imported yet; a turn found in two files (a resumed or
  forked session) goes once. Turns a plugin saved are left to it: in a session the store already
  holds, the turns from its first saved message on, and anywhere, the turns from the time the
  service first saw that tool's plugin. `--range new` starts a day before the last import
  ended, so a turn then still in progress is not missed. The import follows the plugins'
  `QUOTEMEM_CAPTURE_ASSISTANT` and `QUOTEMEM_MAX_MESSAGE_CHARS`. A change of the secrets setting
  after a preview needs a new preview.
- **Forgotten facts stay forgotten.** Imported messages keep their original dates, so they count
  as said before any later forget: a forgotten fact or value in old conversations is not learned
  again.
- **When a tool is connected.** `quotemem install <tool> --write` asks once how much of that
  tool's past history to import: the last month (the default), the last 3 months, a date range,
  everything, or none. Any choice shows the same preview and asks again; declining it imports
  nothing. Without a terminal, or with `--yes`, nothing is imported unless
  `--import-history` is given: `--import-history` imports the last month,
  `--import-history=3m`, `=all` or `=2026-09-01..2026-10-31` another range.
- **In the console.** The Overview and Settings show each tool found on this computer with its
  own range (for a tool imported before, "only what is new since then" first), the preview, an
  import button, the progress with pause, resume and cancel, and the report at the end: turns
  stored and skipped, memories created, and the model calls made.

## Cloud copy

The service can keep an end-to-end encrypted copy of its store in a folder you
choose: an external disk, a network drive, or a folder a cloud drive syncs
(iCloud Drive, OneDrive, Dropbox). The store on this computer stays the only
one that writes and the only one that calls your models; the folder only ever
holds ciphertext, and only your recovery key opens it. Set it up with
`quotemem cloud enable --folder PATH` ([Keep a cloud copy](cli.md#keep-a-cloud-copy))
or on the console's Cloud copy page.

What a copy holds: the two store databases (`memory.db`, `hb-system.db`), the
secrets registry and the memory sources when present, and the small files the
store needs to open (`workspace.json`, `tenant.key`, `agent.json`, and when
present `journal.key`, `kept-secrets.json` and `compacted.json`). It never
holds the service token, the spend record, the address record, the console's
client records, the cloud copy's own keys and settings, lock files, boot
proofs, write-ahead logs, files HeavenBase recreates, or your provider keys.
A copy is taken while the service serves, at a moment when no forget, cleanup
or Add is under way, and it reads the store without writing to it. In the
staged copy, QuoteMem zeros the usable bytes on free leaf pages, the unused space in free-list
trunks, and unused space on live pages. This includes gaps, fragments and
freeblock bodies on table and index pages, and the unused tail of a live
overflow chain. SQLite's page metadata, reserved bytes and live data stay
intact.

A damaged free list still lets a forget replace the copy and purge older
copies. QuoteMem zeros the pages and byte ranges it can identify safely and
leaves the damaged metadata and any ambiguous bytes in the encrypted copy.
The Cloud copy page names the affected databases and shows the repair steps in
the console language. Stop QuoteMem, run `quotemem doctor --compact` (or
`quotemem compact` with the Python CLI) if a main database needs repair, and run
the listed SQLite command from the data folder for each affected side database.
Start QuoteMem again and make a new copy. If a database fails SQLite's integrity
check during restore, the terminal shows the repair steps to run on the
computer that made the copy.

**Recovery key.** Setting up shows 24 words once (the BIP-39 English list).
Write them on paper; QuoteMem never keeps them, and nobody can recover them
for you. You type two of them back to finish the setup. `quotemem cloud
verify` (or "Test recovery key" in the console) checks that your words open
the copy, on this computer, without keeping them. `quotemem cloud recovery`
replaces the key: the copy is made again under a new key, and the old words
stop opening it once that copy is finished (until then, keep the old words).

**How often.** `manual`, every 15 minutes, every hour (the default) or every
day (`quotemem cloud frequency`); a timed copy runs only when the store
changed. "Sync now" (`quotemem cloud sync`, the console, the tray menu) copies
at once. A full copy packs the database pages into a few large encrypted
files of equal size; a sync writes only the page groups that changed, packed
into a small encrypted file, and folds small and mostly superseded files
together from time to time. `quotemem cloud pause` stops copying, and
`resume` starts again.

**Forgetting reaches the copy.** A forget, an erase or a user's deletion
replaces the copy at once, in every frequency, manual included: a new copy
under a new key, then every older copy is deleted from the folder, with its
key. The console and `quotemem cloud status` keep a receipt of each
replacement: when, which users, and when the older copies were deleted. While
the folder is unavailable (a disk unplugged), the replacement waits and the
status says that the folder still holds what you forgot; it runs first when the
folder returns. While copying is paused, a forget deletes the copy and nothing
is uploaded; resuming makes a new copy. A forget whose cleanup has not
finished after an hour deletes the older copy first and makes the new one
once it is finished. A forget leaves in place the model records that a memory
still waiting for review needs; when a later Add settles that memory, the
cleanup deletes them and the copy is replaced again in the same way.

**Restore on another computer.** Install the same release of QuoteMem,
connect the folder, and run `quotemem cloud restore --folder PATH [--data-dir
NEW]` with the service stopped; it asks for your 24 words. The restore makes
no model call and gives back the exact store: the same memories, ids, history
and provenance. Restore hashes a fresh full copy as it writes the databases.
After incremental syncs, restore may read back page groups that arrived ahead
of their place in those databases. A copy made by another release is refused
before the words are asked for, with the command that runs that release. The
new computer takes the copy over when its service first starts, and the old
computer then stops copying ("Another computer restored this copy"). Your
words certify the new computer: the old one stops only for a computer restored
with them, and a restore refuses a copy that no computer your words set up has
written. To test a restore without moving the copy to the test computer, add
`--no-continue`.

**Limits.**

- Forgotten words that the store keeps sealed are in the copy too, encrypted.
- Between two replacements, the copy's files may still hold earlier versions
  of changed database pages until they are folded together. A forget, an
  erase, a user's deletion or a compaction replaces the whole copy, and so does
  the later cleanup of what a forget had to leave in place, so none of them
  keeps what was forgotten.
- A cloud drive's trash and version history, a network drive's recycle bin or
  snapshots, and backups of the disk (Time Machine, File History) may keep
  deleted copy files, including copies from before a forget. Only the recovery
  key opens them, and a restore from such an old copy brings back what was
  forgotten since. Keep the copy's folder out of other backups and snapshots
  where you can, and keep a cloud drive's folder downloaded on this computer.
- Someone who kept an old copy and later gets your recovery key can open that
  old copy.
- One computer keeps a copy up to date; a second one is refused unless it
  restores the copy (and takes it over).
- Anyone who can write the folder can damage or replace its files. A forget
  still deletes this computer's own copy from the folder, turning off still
  deletes it, and a damaged copy can be made again here ("Make a new copy
  here"). Only a computer restored with your words takes the copy over.
- A folder shared over a network without file locks must be written by only
  one computer at a time: two computers could both replace the copy's pointer
  at once. The certificates and counters limit the damage, and the planned
  server will close the gap.
- A store rebuilt with `quotemem rebuild` starts with the cloud copy off: turn
  the old copy off and set up a new one.

The service keeps its cloud keys, settings and progress in
`<data-dir>/cloud/` (private files; never part of a copy). `quotemem cloud
disable` turns the copy off. It normally deletes the copy from the folder.

| Route | Purpose |
|---|---|
| `GET /agent/cloud/status` | The copy's state, folder, frequency, last copy, next copy, key version, progress, attention and receipts |
| `GET /agent/cloud/places` | Folders offered for the copy (removable disks, network folders, cloud drives, home) |
| `POST /agent/cloud/check-folder` | Whether a folder can hold the copy, with its warnings |
| `POST /agent/cloud/approval` | Request a one-time approval for an exact cloud action |
| `POST /agent/cloud/setup`, `setup/confirm`, `setup/cancel` | Set up: the 24 words, then two of them typed back |
| `POST /agent/cloud/frequency`, `pause`, `resume`, `sync` | The frequency; pause and resume; copy now |
| `POST /agent/cloud/recovery`, `recovery/confirm`, `recovery/verify` | Replace the recovery key; test it |
| `POST /agent/cloud/disable`, `reupload` | Turn off the copy or make a new copy after loss or damage |

These routes need the service token and answer only on a loopback address to
a client on this computer; their bodies and answers are never logged. The
console calls the same actions as `/console/api/cloud/<action>` using its
session. Setting up, replacing a recovery key, turning off, pausing, resuming,
and making a new copy after damage or loss all require a separate approval.
To change folders, turn off and set up in the new folder. Each step requires
its own approval. Frequency sets the schedule for an existing copy. A forget
still applies to the copy even in manual mode.

Request approval with `{"action": "<action>", "request": { ... }}`. Setup
takes the chosen `path` and optional `mode`. Turn-off takes
`{"confirm": "turn off", "keep_copy": false}`. Use `keep_copy: true` when
the folder is unavailable, another computer keeps the copy, or the service
cannot delete it. The other protected actions take an empty request object. The response contains a reference and an opaque
`approval_id`. The service shows the code, action and folder in its tray
notification or foreground terminal. Check the reference and the details,
then enter the code in the dialog or CLI you started. Cancel or let the code
expire to decline. The next request posts only `approval_id` and
`approval_code` to the action route. A code expires after two minutes and is
consumed on the first attempt for its action and session.

A console sign-in obtained with the service token gives the usual read and
Add access. Cloud approvals still require the code from the service. This
boundary covers clients restricted to the HTTP routes. A program running as
your user that can read service memory or local files, inspect or control
your desktop or terminals, or replace the installed software can bypass it.
Such a program can also delete copy files that your user can write.

`/agent/status` and the console overview carry a short `cloud` summary with
the state, frequency, last copy, progress and attention.
