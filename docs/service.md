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

```bash
export QUOTEMEM_CHAT_BASE_URL=https://api.deepseek.com/v1   # any OpenAI-compatible chat API
export QUOTEMEM_CHAT_MODEL=deepseek-chat
export QUOTEMEM_CHAT_API_KEY=...
export QUOTEMEM_CHAT_STRUCTURED_OUTPUT=json_object          # for providers without strict JSON schemas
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
  `$XDG_DATA_HOME/quotemem` or `~/.local/share/quotemem`). One store serves
  every `user_id`, each in its own scope.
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
- A missing or malformed setting, such as no `QUOTEMEM_CHAT_BASE_URL`, stops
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
  - In a data directory that kept secrets, the answers of the forget routes never show a
    whole value: a prepare with the setting on shows each value's kind and, for a value of 16 or
    more characters, its last four characters. A prepare lists in
    `secrets.also_forgotten` the user's other memories that hold a value it would remove
    (`memory_id`, `statement`, `via: value`). A confirmed forget also forgets those
    memories and hides that value everywhere else in what the user said; its answer
    reports this in `secrets` (`swept`, `memories`, `sentences`) and, when the request
    carried `x-quotemem-value-salt`, lists `forgotten_value_digests`: the HMAC-SHA256
    under that salt of each removed value, so the client can find it in its own files.
  - With the setting off in such a data directory, every answer that carries stored text
    shows `[redacted credential]` in place of each kept value, and a Search query has its
    kept values hidden before the Search. Such an answer too large to read whole (over 16
    MiB) answers 500 `response_too_large`.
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
- Forget bodies also carry `schema_version: 1`, `user_id`,
  `client_session_id` and `request_id`. Send the confirm before the
  prepare's `expires_at`.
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
- `quotemem repair --user-id X` inspects (`--inspect`), resumes or skips
  (`--skip`) a quarantined user. A forget that could not finish holds its user
  until it does; the service log names its scope and `/agent/status` lists the
  user under `forget_attention_users`. `repair` (with or without `--skip`) runs
  that forget again first; it is never skipped.
- `delete-user` and `repair` call the running service
  ([Reaching the service](cli.md#reaching-the-service)).
- `quotemem memories` lists one user's memories ([List the memories](cli.md#list-the-memories)).
- Each command exits 0 on success, 1 on a failure and 2 on a usage error.
- `install`, `mcp`, `hook`, `doctor`, `setup`, `status` and `stop` are commands
  of the npm package `quotemem`. The Python command answers them with
  ``that is a plugin command: run `npx quotemem <command>` `` on stderr and
  exits 2.

## Console

`quotemem serve` also serves the memory console, a page for the person whose
memories these are. It shows:

- the service: its state, Add mode, review, models and provider hosts (never
  a key), the store's health and the day's spend;
- the tools that use the memory, each named by the `x-quotemem-client`
  header its requests carry (`claude-code/0.4.0`, `mcp:cursor`; the plugins,
  the MCP server and the `quotemem` commands send one): whether it is using
  memory now, connected in the last 15 minutes or idle, its version, users,
  sessions, counts for today and in all, and its latest requests;
- each user's memories in a table you can sort (or as cards), with the tool
  that saved each ([Which tool saved a memory](#which-tool-saved-a-memory)),
  their quotes, history and provenance, a search, and buttons to add,
  correct or forget a memory, or erase a user. Until you pick a user, it opens on
  the default user, or on the first user with memories when the default
  user has none.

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
  page's files are a fixed list read when the service starts.
- The console's own reads and changes run through the same routes as any
  tool's, with every check and the content-free request log. They are listed
  as the client `console`, which no other request can claim.

The records of the tools (ids, versions, counts, times and user ids; no
memory, quote or query) are kept in `<data-dir>/console/clients.json`
(mode 600).

| Route | Purpose |
|---|---|
| `POST /agent/console/code` | A one-time sign-in code and the console URL (token required); `{"show_tray": true}` also shows the tray icon again |
| `GET /console/` | The console page and its files |
| `POST /console/api/session`, `POST /console/api/logout` | Trade a code for the session cookie and page key; end the session |
| `GET /console/api/overview`, `clients`, `activity`, `users` | The service, the tools, the latest requests, the users |
| `POST /console/api/memories`, `history`, `provenance`, `search` | The memory reads (`/memory/list`, `/memory/history`, `/memory/provenance`, `/memory/search`) |
| `POST /console/api/add`, `forget/prepare`, `forget/confirm`, `delete-user` | Add a memory in the user's words; forget; erase a user |
| `POST /console/api/tray` | Show or hide the tray icon |

### Which tool saved a memory

Each memory in the console, in `POST /memory/list` and in `quotemem memories`
carries a `source` field. When the source is known, it names the tool whose Add
saved it, for example
`{"client": "claude-code", "version": "0.4.0", "at_ms": 1764600000000,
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
