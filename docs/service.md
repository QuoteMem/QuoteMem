# Run the memory service

This page covers installing the Python package, running `quotemem serve` and its HTTP routes.

## Start fresh

**From 0.6.1, 0.6.2 or 0.6.4, keep your folder.** 0.6.5 opens their data folder as
it is. Stop the service, update QuoteMem and start it again.

**From 0.6.0 or an earlier release, start with an empty folder. Import your
conversations.** Before you start the new release, quit connected agents and
stop the old service. Keep the old data folder
separate. If you use the default location, move the folder aside while the
service is stopped. If you set `QUOTEMEM_DATA_DIR` or pass `--data-dir`,
choose a new, empty directory. See [Configuration](configuration.md)
for the default location.

If QuoteMem finds a store from 0.6.0 or earlier, it stops with a message and
leaves your memories as they are. `export`, `rebuild` and `compact` refuse it
too. The release that made the store can still open it.

After setup, [import past conversations](#import-past-conversations) from
Claude Code, Codex or Cursor. Import reads the original chat files. It
does not carry over your old store's forget decisions. Review the sessions
and date range before you confirm.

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
- The main service listens on loopback only, unless `--allow-remote` is given.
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
  Once it is stopping, it answers every request except a `GET` with 503
  `service_stopping` and `Retry-After`, so a plugin keeps the turn and sends
  it again after the next start. An Add it already accepted is completed
  after that start.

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
  - both a forgotten statement and a message read with the batch hold an
    email address or a phone number (placeholders replace them toward the
    provider, so the check could not compare them);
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
- Session IDs can be conversation titles. After a forget, QuoteMem checks
  them locally against the user's forgotten values. A matching title is
  null in import previews and System data, including filters and statistics.
  Add and Add results omit hidden IDs, including request IDs derived from
  a title. Keep the IDs you sent for any later lookup. Export seals these
  identifiers with the journal key so rebuild can restore the same requests.
- For external observations such as a weather lookup, set
  `"include_tool_output": true` on `/memory/add` and send a message with
  `"role": "tool"`. Search labels the result as tool output and returns
  `"trust_tier": "untrusted"`. The service keeps it out of fact extraction.
  Send `"exclude_untrusted": true` to `/memory/search` to leave untrusted
  sources out before ranking. By default Add drops tool messages.
  A tool cannot restore a forgotten value. When a later result matches a
  strict value from a forgotten fact, the store withholds that whole tool
  message, including from export. Other messages are checked separately.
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
  `assistant` message keeps its `speaker`. To save a conversation between
  the user and another person, send that person's turns as `assistant`
  messages with their name as `speaker`; what they say about themselves is
  then saved under them. Without a `speaker`, two people who address each
  other by name are read the same way. The `lean-local` and `full` Add
  modes keep the `speaker` of every message. `quotemem rebuild` applies the
  rule of the new store's Add mode. The MCP tool `quotemem_add` sends a
  `speaker` only on `assistant` messages, in every Add mode.
- A successful Add also carries an `agent` object: `status` (`stored`,
  `partial` when a fact was rejected or left unresolved, or `deleted` when the
  Add is a resend of one said before its user was deleted: nothing is stored
  again and every count is 0), `reasons` (the
  reason codes of those facts, with counts), `items` (each fact's category,
  reason code, `memory_ids` (the memories it wrote, or the one already stating
  it) and `target_memory_ids` (the memories it ended or contradicted): ids of
  memories a read still shows, never text; and `item_ref` for a fact not
  stored or left unresolved, which `/memory/provenance` with the target
  `{"kind": "item", "session_id", "request_id", "item_ref"}` names by its cited
  words, null otherwise; once a forget withholds any of those words, or denied
  the fact, that read answers 404 `memory_not_found` exactly as for an item that
  does not exist, with no reference, id or time of it, and `/memory/add-results`
  leaves the item out), `added` (how many new memories a read still shows) and
  `forgets` (what each forget request in the chat did:
  `withheld_spans` counts the sentences restating the fact withheld besides
  the forgotten memories' own quotes; a request whose forget could not run is
  `not_done`, with a `message`: nothing was forgotten, and asking again
  retries it; so is a sentence that may ask to forget something and could not
  be read for sure: say plainly what to forget; a `which_one` with
  `part_only: true` asked for only a part of what a memory says: ask which
  words to forget). `/memory/forget/prepare` marks such a `which_one` the same
  way. In a folder that keeps secrets, a forget confirmation that cannot
  first record which kept values it hides answers 503 `service_unhealthy`
  (retryable) and forgets nothing.
- With the default Search profile (`interactive`), Search makes no model call
  besides the query embedding and keeps to a 2.5-second deadline. Each memory
  hit carries a `Status:` line (`current`, `past` or `possibly_outdated`).
- Interactive Search automatically rejoins adjacent cited parts from the
  same message and speaker. Each memory hit shows up to two passages. The
  newest complete readable group can cite up to 32 parts of 1,000 bytes
  each. That bounds quoted source text at 32,000 UTF-8 bytes per hit,
  320,000 at the service default of 10 hits and 640,000 at the maximum of 20.
  The encoded response also includes statements, labels, escaping and JSON.
  Uncited text stays out, unless the question matched that message itself:
  the memory then shows the message, cut at 600 characters, in place of its
  quote. Standalone message excerpts keep their 600-character limit.
  Redaction still applies.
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
| `POST /memory/sessions`, `POST /memory/messages` | The console's reads for the Original text: a user's conversations; one conversation's messages in their own words, with what a forget withheld left out ([Original text](#original-text)) |
| `POST /memory/forget/prepare` | Preview a forget by `statement`, `memory_id` with `expected_revision_id`, `memory_ids`, or `conversation` |
| `POST /memory/forget/confirm` | Send back the preview’s `confirmation` unchanged ([Forget replies](#forget-replies)) |
| `POST /agent/history` | For a plugin on this computer: `{"user_id", "texts"}` in, the ranges to mask in each text and the user's history `generation` out ([History check](#history-check)) |
| `GET /agent/ready` | 200 once serving (no token) |
| `GET /agent/listener` | With `x-quotemem-challenge`: proof that this service holds the token, for the address and port it listens on (no token sent; only on a loopback address, to a client on this computer); the plugins and the `quotemem` commands check it before they send the token (a `localhost` URL is checked and used as 127.0.0.1) |
| `GET /agent/status` | Phase, store binding, provider health and counters, without content |
| `POST /agent/admin/delete-user` | Erase one user |
| `POST /agent/admin/repair` | Inspect, resume or skip a quarantined user |
| `GET /health` | 200 once the store is open and accepts traffic, 503 before |

### Forget replies

**Preview and consent.** For a statement, set `shows_preview: true`
only if the client shows the complete proposed changes and waits for
the user to approve them. The default is `false`. In that case the
service checks whether the request covers each change and can ask a
question before issuing a plan. Send the entire `confirmation` back
unchanged, including `admission` when present. If it expires, prepare
again and show the new plan.

**Questions.** A `choose` reply from `POST /memory/forget/prepare` or
`POST /memory/forget/read` carries `choices` and a `choose_ref`.
An Add can also report a question in `agent.forgets[]`. Show each
choice’s number (`n`, 1 to 5) with its `statement`. Preserve the numbering even
when two entries have the same `memory_id`.

| Optional `choices[].takes` | What choosing this number does |
|---|---|
| `part` | Remove a detail. The statement shows what stays. |
| `nothing` | Keep this memory unchanged. |
| `whole` | Remove the whole memory shown. |
| Absent | An ordinary numbered match. |

For a direct preview, send the latest `choose_ref` and the reply as
`statement` to prepare again for the same user and session. Use one
explicit number for alternatives on the same memory. Separate matches
can be chosen together by number. If another list comes back, show it
and use its reference. A new list keeps the original ten-minute deadline.
For `which_one` with `part_only: true`, ask which detail to remove.

**Nobody there.** A request in an import, in an Add that holds more than one
user message or in a message dated more than 30 days from its receipt never
ends in a question. What stays unclear is left and named. A prepare counts as
sent by a person. Send `"unattended": true` with an Add or a prepare, or set
[`QUOTEMEM_UNATTENDED=1`](configuration.md#quotemem-serve) for the service,
if nobody reads the answers. `quotemem bench serve` starts that way; `0` turns
it off.

**What remains.** Read `status` even when there is a receipt. Look for
`still_mentions` on the confirm response, on each Add result in
`agent.forgets[]`, or inside `receipt` when prepare returns the result
for an existing `request_key`.

- `still_mentions` lists one to five memories the user can still read.
  Each entry has two strings, `memory_id` and `statement`. The statement
  is the current text of the surviving memory.
- `still_mentions_more` is the positive integer count beyond those shown.
  Each field is omitted when its count is zero. Other reasons for an
  incomplete result can still appear in `remains`.

The service looks up readable memory matches in the user's current list
when it delivers the reply. A replay can therefore show different text
for the same receipt. If the list changes during lookup, the service
omits the extra fields. Their absence alone never means success.

**Removed source.** A List or Graph memory or a History version can
carry `source_removed: true` with an empty `quotes` array. Show the
statement and explain that its original words were removed at the
user's request. The flag is absent otherwise. Search can supply the
statement alone to a model.

**Partial Add.** `agent.status` describes saving the message.
`agent.forget_status` summarizes its forget requests. Read each result
in `agent.forgets[]` independently. For a partial save, `agent.reasons`
maps reason codes to counts. For example, `{"identity_unresolved": 2}`
means two facts could not be assigned to a person. A message held before
extraction can report `possible_restatement`. A stored result has `{}`,
and unknown item counts give `null`. In Activity, `events[].reasons`
appears only for a partial Add with known reasons. It contains positive
counts without message text or IDs.

### History check

When you resume a chat, a plugin sends the text of its earlier messages to
`POST /agent/history`. The answer is
`{"ranges": [...], "generation": "...", "complete": true}`: for each text, in
order, the `[start, end)` ranges in Unicode code points that hold something the
user asked to forget. Nothing is stored and no model is called. The check of
translated and reworded forms has a time budget and skips a text over 8,192
characters; `complete` is `false` when it stopped or skipped a text, and a later
check can then mask more. `generation` is an opaque id of 43 characters from
`A-Z`, `a-z`, `0-9`,
`_` and `-`. It stays the same until a forget, an erase or a deletion changes
what the check can mask for that user, and an id is never used again after such
a change. A restart keeps it; a rebuilt store answers a new one. It contains no
text. A plugin can keep the ranges it was given with the generation and use
them while the service cannot answer.

A `200` answer of `/memory/forget/confirm`, and of `/memory/add` when its
`agent.forgets` reports an in-chat forget, carries the header
`x-quotemem-history-generation` with the generation after that forget.

To forget one conversation, copy its opaque `conversation` handle from
`/memory/sessions` and run `quotemem forget --conversation HANDLE --user USER`.
Review the counts and memory list, then type `yes` to confirm. Over HTTP, send
the handle in `conversation` alongside `schema_version: 1`, `user_id`,
`client_session_id` and `request_id` to `/memory/forget/prepare`. The preview's
`conversation` object counts `messages`, `memories_forgotten` and `memories_kept`.
A memory in `affected` with `effect` set to `requoted` keeps its statement and
its independent support elsewhere. The preview includes no message text.
Send the returned `confirmation` unchanged to `/memory/forget/confirm`.
An import skips that user's forgotten conversation and counts its turns under
`skipped.forgotten_conversation` in the preview and the job totals.

- A successful `/memory/search` answer carries the header
  `x-quotemem-forgets`: `none` when the user has no forget on record, `some`
  when they have one, of any age and made in any way. In the agent Add mode,
  a forget the service prepared a plan for counts, even if it is never
  confirmed. The header is left out when the store cannot say. The plugins add the user's
  recent messages, which the service has not received yet, only on `none`.
- Privacy data ([Privacy data](configuration.md#privacy-data)). `GET /agent/status` and
  `quotemem check` always report `controls.privacy_data` (`keep` or `off`, from
  `QUOTEMEM_PRIVACY_DATA`, `--privacy-data`, the data directory or the console's switch),
  `controls.privacy_data_source`, `controls.privacy_data_pinned` (the variable or the flag
  set it, so the console cannot change it) and `controls.privacy_data_hidden` (it is off in
  a data directory that kept privacy data). `POST /agent/privacy`
  `{"privacy_data": "off"}`, or `{"privacy_data": "keep", "confirm": "keep"}` (service token),
  changes it, saved in the data directory
  and applied to the next request; 409 `operation_conflict` while it is pinned. With it
  off, every answer that carries stored text hides email addresses, phone numbers and the
  secrets kept earlier. A forget statement's own email addresses and phone numbers are
  redacted too, so with it off an email address or phone number stored while it was `keep`
  can be forgotten only by what it is ("forget my work email"), not by writing it out. In a
  data directory that keeps or kept privacy data, each provider
  role's record also counts `scrubbed_secrets` (values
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
- For one memory ID, add `"local_only": true` to the prepare body to
  check stored text and vectors without a model call. Send the returned
  confirmation unchanged. Read the [receipt](forgetting.md#forget-one-memory-by-id)
  for possible repeats. The default check can ask a model about related facts.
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
  Export and rebuild work within the same release only: a journal or store of
  another release is refused. Rebuild writes only into the new data folder.
- `quotemem compact` rewrites the stopped store's database files with only
  their live rows; `quotemem doctor --compact` runs it
  ([What stays in the store's files](forgetting.md)). A store of another release
  is refused and left as it is.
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

## Chat through a desktop host

If your desktop host runs an OpenAI-compatible chat gateway, have it start
`quotemem serve` with these settings in the service's environment:

- Set `QUOTEMEM_CHAT_PROVIDER=custom`, `QUOTEMEM_CHAT_BASE_URL` to the
  gateway's API root (for example `http://127.0.0.1:<port>/v1`), and
  `QUOTEMEM_CHAT_MODEL` to the host's model alias. Plain HTTP is allowed
  on loopback. The QuoteMem settings take precedence over `OPENAI_*`.
- Put the host's scoped token in `QUOTEMEM_CHAT_API_KEY`. QuoteMem sends
  it as a bearer token, so the host can keep its upstream credentials.
- If the gateway replies with a different model id, set
  `QUOTEMEM_CHAT_MODEL_PATTERN` to match that id in full. Use
  `QUOTEMEM_CHAT_REASONING=none` to omit reasoning parameters.
- If the service inherits a proxy, include the loopback address in
  `NO_PROXY` (or `no_proxy`).

Set the embedding endpoint separately if the chat gateway serves only chat.
For a host that exposes local embeddings over an OpenAI-compatible API, set
`QUOTEMEM_EMBED_PROVIDER=custom`, `QUOTEMEM_EMBED_BASE_URL`,
`QUOTEMEM_EMBED_MODEL` and `QUOTEMEM_EMBED_API_KEY` for that endpoint. Use its
own key so the chat key is kept with the chat gateway. The embedding model
and dimensions are bound to the store. Run `quotemem check` with the same
environment to probe both endpoints before starting the service.

## Storage on a network share

Keep the live data directory on the service host's local disk or on a
storage LUN formatted as ext4 or XFS. Put the encrypted [cloud copy](#cloud-copy)
on the share for backup and restore.

If you put the live data directory on NFS or a parallel file system, run
one QuoteMem service on one host for that directory. The store uses SQLite
in WAL mode, which needs all connections to share the same host's memory.
Limit access to that host and the service account. On NFS, authenticate
the export (for example with Kerberos) and enable root squashing.

To check a mount, use a throwaway data directory (`--data-dir`). Replay the
same [benchmark](benchmarks.md#benchmark-service-quotemem-bench-serve)
on local disk and on the mount. On the test store, stop the service with
`kill -9` during Adds and check that it restarts cleanly. Test a restore to
a new directory with `quotemem cloud restore --folder PATH --data-dir NEW
--no-continue`.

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
  a memory, or erase a user. The table's columns come in the order people
  read them: status, the memory, its subjects (who or what it is about,
  each in the colour the Memory web and Memory universe give it, with an
  icon for its type and how it is tied to the user, and a link to the
  Memory web), its quote, when it holds (the whole range, short), the
  tool that saved it, its type, when it changed and was said, what its
  quotes quote and its links. A Columns menu hides any but the first two,
  or adds every other stored field: importance, sensitivity and why,
  keywords, the values its statement states, versions, support groups,
  when it was remembered and its id; the browser remembers the choice.
  While a forget request is in progress, `/memory/list` sets `pending_forget`
  to true, even on an empty page. The list, Memory web and Memory universe
  then warn that extra memories may be hidden temporarily. The notice names
  nothing and clears when the flag is false or absent.
  The cards and a phone's rows show a memory's subjects right under it.
  A memory's panel has a section for each field (its subjects with the
  main one first), its quotes by support group and every quote of every
  version.
  It shows the main user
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

A browser that starts slowly can reach the page after the minute. The page then
says the link expired and, when the tray icon shows, offers a button that opens
a new console window. The page sends its expired code to
`POST /console/api/reopen`; the tray icon, which the service itself started as
your user, opens the new window with a fresh code, as a click on the icon does,
on the same console page the old link opened.
The answer carries no code, so the page never gets one it did not come with.
Each code can ask for this once, within 10 minutes of being made, and the
service opens at most one such window every 5 seconds. The same-user check
applies, and the route answers only on loopback. Without a tray icon, the page
says to run `quotemem open`. The code still lasts one minute from when it was
made. The browser sends the code only when it trades it, so the service cannot
start the minute later without giving a leaked, unused link more time.

The desktop console on the main service has the following protections.

- Each desktop console route answers only on a loopback address, to a client on this
  computer; elsewhere it answers 404.
- Each request must name the service in `Host` (`127.0.0.1`, `localhost` or
  `[::1]` with its port), so a web page whose name is pointed at this computer
  cannot read it. A browser's `Origin`, when sent, must be that same address.
- Every request needs both the session cookie and the page key, in the
  header `x-quotemem-console`. A browser sends the cookie to any program on
  this computer's loopback address, whatever its port; the key stays in the
  page. The cookie is named after the port (`qm_console_<port>`), so two
  services on one computer each keep their own sign-in. A change also needs a
  JSON body, which a form on another site cannot send. Bodies are limited to
  64 KiB (an Add to 256 KiB).
- Every answer carries a strict `Content-Security-Policy` (no inline script,
  no other origin), `X-Frame-Options: DENY`, `nosniff` and `no-referrer`. The
  page's files are a fixed list read when the service starts: at most
  16 MiB together. A file past that is not served, and the service writes
  a JSON line `{"event": "console_file_skipped", "file", "bytes", "limit"}`
  to its output naming it.
- The console's own reads and changes run through the same routes as any
  tool's, with every check and the content-free request log. They are listed
  as the client `console`, which no other request can claim.

### Use QuoteMem on your phone

1. Connect the computer and phone to the same private network you trust. Keep
   the computer awake and `quotemem serve` running. Open the console on the
   computer, then **Settings → Phone**. Choose the computer's Wi-Fi address
   if it has several. Select **Turn on**. If Windows asks, allow access on
   private networks only. On macOS, allow incoming connections for QuoteMem
   or its Python process only if you recognize it.
2. Scan the QR with your phone's camera within two minutes. The link under
   it also signs in once. Keep both private. **New QR code** replaces the
   previous one. A wrong, used or expired code gets the same message.
3. Your browser will likely warn about the self-signed certificate. HTTPS
   encrypts the connection, but the browser cannot verify the computer's
   identity. Check the address and port against the computer. Compare the
   SHA-256 fingerprint in the browser's certificate details if available.
   Stop on a mismatch, on unfamiliar Wi-Fi or if you are unsure. On iPhone
   Safari, look under **Show Details** for **visit this website** and confirm.
   Android Chrome may offer **Advanced → Proceed**. Some browsers block the
   connection. The warning may return later.
4. The phone opens **Memories** without typing. Bookmark the console after
   sign-in. Read, search, add memories or ask up to 15 questions per minute
   on each phone. Forgetting has the same confirmation as on the computer.
   You can leave held items out. Saving a held item, configuring models, cloud
   copy and restore, imports, export, erasing and other settings require the
   computer.

Pairing uses a separate local HTTPS port. It needs no account, relay, outside
QR service or `--allow-remote`. The agent and plugin endpoints stay off that
port. Existing features such as Ask and Add still use the configured models
and may send data to them. Use local models for fully local processing.

On the computer, **Settings → Phone** shows the browser, system and first
and last use. **Remove** signs that browser out and cancels any outstanding
QR code. **Turn off and remove all phones** closes the port and ends all
phone sign-ins. A phone signs out after 30 days. Clearing browser data also
requires a new QR.

For a computer without a desktop session, run `quotemem phone status` in
a private terminal. Use `quotemem phone on` (optionally with `--address` and
one listed IP), `quotemem phone pair` for another QR and `quotemem phone off`
to disconnect everyone. Only an interactive terminal displays the QR.

If no QR appears, leave public or guest Wi-Fi, hotspots and networks that
require a sign-in page. Check the private network, firewall and whether the
router isolates devices. After sleep, reconnect to the original network. If Phone shows paused on a
network you trust, choose **Turn on**.
If the address changed, turn Phone off, turn it back on and pair again.
See [Phone access](configuration.md#phone-access) for storage and restart
behavior.

### Review held items

If an Add may repeat something you asked QuoteMem to forget, the result
dialog offers **Leave it out** or **Save it anyway**. Closing without a
choice leaves the item on hold. The row shows the tool, time when
known and message number. The service uses an opaque conversation
handle because a tool's title can contain forgotten words. The row
shows no text or quotes and makes no provenance request. **Show where it was said** opens the surrounding
conversation in **Original text** to help you decide while the held
sentence stays hidden.

Open the list of held items from **Memories** or a completed import in
**Overview** or **Settings**. The import report counts the items held at
the time of that import. The list shows what still needs a decision for
the selected user across all imports and Adds. **Leave all out** applies
to the remaining items in the list. Saving always takes one decision per
item.

**Save it anyway** submits the original words to Add again, including
its usual provider checks. The dialog reports the outcome. If the
connection fails, check Memories and the held list before trying again.
A used or expired choice is no longer available.

The console relays two JSON requests through the same session and origin
checks, with the usual 64 KiB limit.

- `POST /console/api/add-held` reads `/memory/add-held` with `user_id`,
  optional `limit` (1 to 100) and optional `offset` (starting at zero).
  The response has `total`, `items`, `limit` and `next_offset`.
  Each item has `item_ref`, `said_at_ms` (nullable), `conversation`
  (nullable handle), zero-based `position`, `tool`, `reason_code` and
  `reason`. Held rows in an Add use the same locators. Both omit
  `session_id`, as does the receipt of an Add with a held item.
- `POST /console/api/add-review` sends `user_id`, `item_ref` and
  `action` (`confirm` or `drop`) to `/memory/add-review`. Only `drop`
  accepts `item_refs` in place of `item_ref`, with up to 100 distinct
  references. The response counts how many were dropped and how many
  were already unavailable.

### Console settings and routes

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
| `POST /console/api/sessions`, `messages` | The reads of the Original text (`/memory/sessions`, `/memory/messages`; [Original text](#original-text)) |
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
- Five looks draw the same views. In the switch they come in this order:
  Cloud Isles, Parallel City, Pixel, Cosmos and Comic; Cosmos is the default.
  - Cloud Isles: a calm daylight diorama of low-poly floating islands over a
    sea of clouds, under a light cream interface. Every subject is a small
    figure on its own island, built round its kind (a bench for a person, a
    kennel for a pet, a building for an organisation, a workbench for a
    project), and you are the figure in amber on the largest island in the
    middle. Every island keeps its own place at every date, in 2D and 3D,
    clear of the others and nearer to you the more you share. The memories
    two subjects share are the planks of one straight bridge
    between their islands, one plank per memory and the oldest on the left
    as you look at it; each pair's bridge keeps one kind for good (a hanging
    rope bridge, a level timber bridge or a stone arch), and the more the two
    share the wider and stronger it grows, with lanterns on the busiest, while
    a busy bridge stacks the memories of one day, week, month or year with
    a small plate giving their number. A memory about three or more subjects
    is a tile of a small stone plaza near their islands, whose walkways show
    while you point at it or at one of them (in a very crowded store, two
    subjects with no clear way for a bridge share such a plaza too), and a
    subject's own memories are coins near its island's rim. Your own words
    are amber planks that glow and gold coins; past memories are weathered
    grey-green; possibly outdated ones are cracked planks and chipped coins.
    Every name plate there starts with a small icon for the subject's kind.
    In the Memory universe the subject's time is one wooden road on a chain
    of small islands, and every partner has one straight path beside it in
    their own colour: a ring at its start, the first shared memory, and
    their figure and name at its end, just after the last one. Every memory
    is the same small plank, in the colours above. A dashed rope runs on to
    now while a tie holds; a signpost ends one whose memories are all past.
    Pixel has the same layout, in 2D and 3D. Point at a person, a path or a
    name and the others go quiet. The sky and the clouds are always behind.
    The sun casts soft shadows; where frames run slow the console steps
    down to sharper, simpler shadows and then to none, with a soft dark
    patch under each figure instead, and it starts there on a computer
    that draws without a graphics card.
  - Parallel City: the Memory web as a waterfront plaza at golden hour
    inside a town that runs to the haze. Every subject is a person, a pet or
    a thing standing at its place. The memories two of them share are a
    golden arc of light between them with a holographic deck of cards at its
    top that the wheel, a swipe or the arrow keys flip through; a person's
    own memories are a rose deck beside the shoulder. The closer someone
    stands to you, the more, the stronger and the more recent the memories
    you share. Past the farthest zoom the town falls away into the Cosmos
    look's home planet and the page changes to that look. The Memory
    universe keeps the Cosmos look. Its scene files (the people, the clips,
    the props, the surfaces and the sky) ship with the package.

    Open **Place** beside the look switch to move from the built-in
    **Waterfront** to **Lyon, Place Bellecour**, a real square rebuilt from
    open data from Métropole de Lyon and IGN, 2018 to 2026. The download is
    50 MB and uses 97 MB on disk. Check both sizes before choosing **Download**. The files
    come from GitHub and stay in QuoteMem's local data on this computer.
    You can close the page while the download runs. To free the space,
    choose **Remove** and confirm. This leaves your memories intact.

    If you have an earlier map, the waterfront stays in view. Choose
    **New version, 50 MB** in **Place** to replace the old map, or
    **Remove** to free the space without downloading the new version.

    Lyon opens in morning light. Under **Light**, choose Morning, Noon,
    Sunset, Dusk or Lyon's time now. This browser remembers the place
    and light. On narrow screens and devices without the required graphics
    support, the waterfront stays in view.

    On a wide screen, choose **Place → Build your own square** or use
    [the command line](cli.md#build-your-own-place). Paste the latitude
    and longitude of an open spot, choose a size and direction, and check
    the time zone for **Light**. **Automatic** faces a mapped landmark
    within sight, or north. The dialog starts with Geofabrik in Germany,
    or VK Maps in Russia if the computer uses a mainland China time zone.
    You can also choose Private.coffee in Austria.

    **Send and build** sends a rounded area to the selected operator,
    who sees the area and your IP address and may log both. Map requests
    follow the usual provider proxy settings. If an operator fails, the
    dialog asks before another one receives the area, and **Not now** is
    the default. If none of them answers, nothing is saved. Try again
    later, or use a proxy or VPN if your network blocks services abroad.
    QuoteMem reuses a saved Geofabrik reply for the same rounded area.
    Removing a square clears the saved replies.
    You can keep using the page and cancel in **Place**. When the square
    is ready, choose its name to open it at eye level.

    Your choice of a local square and its light lasts only in this tab
    until you reload. Its name and coordinates stay in the local files,
    separate from your memories. If a square can’t open, the waterfront
    returns. Use **Place → Remove** to clear damaged files.

    To install without GitHub, replace `<zip>` with the path to your copy
    of the ZIP file in `quotemem place install lyon-bellecour --file <zip>`.
    Run `quotemem place list` to check the installation. To free the space
    later, run `quotemem place remove lyon-bellecour`.
  - Cosmos: space, light and glow.
  - Comic: ink outlines, flat colours and halftone dots, with the scene's
    motion stepped at 12 frames a second. The memory card is a comic panel
    too: your own words sit in speech balloons and the assistant's in square
    narration boxes.
  - Pixel shows a bright daytime world. Each subject is a small character on
    an island over a meadow. In the Memory web, coins show a subject's own
    memories, with gold for your own words. Shared memories are the planks of
    a rope bridge, ordered from left to right. A busy bridge stacks planks by
    day, week, month or year, and clicking a stack opens its memories. In the
    Memory universe, the subject walks a road of small islands from the past
    to now. Partners join by a side path at the first shared memory and walk
    alongside in their own lanes, with a plank for each shared memory. A tie
    whose memories have all become past ends at a signpost. Every lane is a
    straight line along time. Pixel uses
    a fixed palette, steps its motion like Comic and frames the controls and
    cards in cream panels. With sound on,
    Pixel uses chip voices for its arpeggios, blips and chimes.

  Parallel City, Cloud Isles and Pixel draw a person as a woman or a man
  where your own words say so: a relation or title beside the name ("my
  sister Lily", "Ms Chen"), or "she" or "he" in memories about that person
  alone, in English or Chinese. Words of somebody else ("my sister's friend
  Tom"), a name by itself or a job never count, and where you said nothing,
  contradicted yourself or said "they", the figure is a free pick that stays
  the same for that person. With sound on, the person greets you in a voice
  that fits the figure; in the other looks the voice follows your words. The
  figure is worked out from the memories the page shows each time it loads
  and stored nowhere.

  In Cloud Isles, Pixel and Parallel City, use the **Figure** arrows on a
  person's card to change their appearance. **Automatic** clears that
  person's choices across looks. Your choices are saved with your memories
  and cached in this browser until you forget the person.

  To choose your own figure, open **You** in the Memory web. In Parallel City
  you stay in the middle and keep the amber scarf. In Cloud Isles and Pixel
  you keep the amber outfit. **Automatic** on your card restores just the
  current look's original figure, the denim jacket in Parallel City.

  The console sends your choice to the same `figures` endpoint with
  `"entity_id": "user"`. If the service returns 404 for your figure, the
  browser keeps your latest choice for each look and retries when it syncs.
  Until the service accepts it, your choice is available only in this browser.

  The switch sits with the view's own controls at the bottom right of the
  Memory web and the Memory universe, beside 2D / 3D and Best view (on a
  screen 840 px wide or narrower, on its own row above them). It remembers
  the choice in this browser and reloads the page. `#skin=isles`, `#skin=real`,
  `#skin=comic`, `#skin=pixel` or `#skin=cosmos` in the address picks one
  for that load and remembers it too; `#twos=0` keeps the Comic and Pixel
  looks' motion smooth (Cloud Isles always moves smoothly). When the system
  asks for reduced motion, no look steps, the islands' life holds still and
  Comic does not shift its print. The files of the Cloud Isles, Parallel City,
  Comic and Pixel looks are loaded only while they are on.

  "How to read it" (the button at the left of the time bar) opens a short
  guide to the page you are on in the look you chose: only what that page
  shows, each line with a drawn key. It changes with the view. In Parallel
  City the Memory universe shows the Cosmos guide and says so.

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
  to be checked and "⊣" a retraction. A short guide below the panes explains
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
- **Its own look.** The Transit map is drawn flat in every look, Cloud Isles,
  Pixel, Cosmos or Comic (it has no look switch; the other two views have
  it), and follows the console's light or dark theme.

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

### Photos on memories

Open a memory in the console and choose a photo. Confirm the suggested
subjects or change the selection. You can tag any kind of subject, including
places and organizations. Confirm permission for people in the picture.
The photo appears on the memories you chose and under the subjects you
tagged. Other memories from the same message stay separate. You can change
the tags later or remove the picture everywhere. Tool results cannot
carry photos.

The console loads thumbnails when you open a panel. The original picture
stays on your device. QuoteMem removes location and camera details from
the metadata. The service stores a cleaned copy and thumbnail in
the same encrypted file as subject portraits. A folder holds up to 2,000
attachments, each up to 4 MiB, with up to 20 per memory. You can add photos
with privacy data turned off. The service keeps the images out of model
requests.

- Before you confirm a forget, the console lists the photos it will delete
  first, then those that need a look from you. Each row shows the upload
  date, pixel dimensions and either the subject's name for a portrait or
  the attachment ID for a memory photo. Expand "and N more" to see the
  rest. If the console cannot check the list, Forget is disabled. If a
  new photo would be deleted or a review changes to a deletion, the console
  shows a fresh preview and asks you to confirm again.
- A pending forget hides affected pictures until the result is known.
- Forgetting any tagged subject deletes the whole photo and its encryption
  key, even if other people are tagged or the picture has other links.
  Completing a forget also removes photos with no readable memory left.
  If an identity changes without a forget, the service tries to match the
  tag again. It asks you to review pictures with unmatched tags.
- If a picture loses a memory link but no tagged subject and still has
  a readable memory, review it to decide whether to keep or delete it.
  A correction moves the picture to the corrected memory. Deleting the
  user removes all their pictures.

The console uses POST requests to `attachments/index` for counts, tags and
suggestions and `attachments/thumbs` for batches of up to 24 thumbnails.
The actions under `attachment/` are `put`, `get`, `tag`, `untag`, `remove`
and `keep`. Only the upload accepts a body up to 6 MiB. Each read checks
the current forget state, including requests for a known photo id.
When a write returns `503 photos_settling`, the console waits for the
specified retry interval and tries up to three more times. It keeps the
selection and uses the same `request_id` for upload retries. If the
previous upload has been deleted, the service returns `410 photo_gone`.
Choose Upload again to send a new request with a new ID.

If an album cannot be opened, the service sets it aside in a private
`console/photos-set-aside-*` directory and starts an empty album. The
console and `quotemem doctor` show the path and the command to delete the
saved copy. Later forgets cannot reach it. Keep the copy private and
recover any photos you need before running the command. A temporary
database lock asks the caller to retry and leaves the album in place.

The console's `POST /console/api/forget/prepare` includes `photo_fates`
beside the confirmation. Each entry has an `item_id`, pixel dimensions
`w` and `h`, upload time `added_ms` in epoch milliseconds, `fate` and
`removed_tags`. A forget can report `deleted` or `review`. Review includes
uncertain outcomes. Only identity changes without a forget can remove
tags alone (`untagged`). Unaffected photos are omitted. Send only the
unchanged confirmation to confirm the plan.

### Diary entries

In Add, select Save as a diary entry, choose the date and put the title on
the first line. Leave a blank line between paragraphs. Each paragraph goes
as your own message in one Add, dated at local noon using the
offset for that day. The title is part of the text a forget can remove.
Look for Diary on the resulting memories and their dated quotes. There is
no separate copy of the entry to open.

The console sends any pictures you chose only after Add returns memory
ids. When it creates no memories, the console discards the selection and
tells you. If Add is still pending, you can attach the pictures from the
memories once they appear.

### Subject photos

In the console's System data, the Subjects store has a Photo column: you can
attach one photo to yourself, a person or a pet; other subjects show a dash.
The photo is yours, not a memory: it never enters the store, a Search, a chat
provider or the memory provider.

- **Upload.** The browser decodes the picture, draws it again at most 2048
  pixels a side and sends that copy with a thumbnail, so the location and
  camera details of the file are not sent. The service checks the bytes
  again (JPEG, PNG or WebP, at most 4 MiB, 256 to 4096 pixels a side) and
  rebuilds the file from the parts that draw the picture: EXIF, XMP, ICC
  profiles, comments, text chunks, a second picture after the first (a gain
  or depth map, a motion photo) and any part it does not know are dropped,
  and a file it cannot read this way is refused. Your first photo shows a
  notice once. A photo of a person who is not you needs "I have this
  person's permission" on every upload, and that answer is kept with the
  photo, with its time.
- **Storage.** `<data-dir>/console/photos.sqlite3` (mode 600) holds each photo
  encrypted (AES-256-GCM) under its own random key. That key is stored only
  encrypted, under a key derived from the store's `tenant.key`. Removing a photo
  zeroes its encrypted key and links in a recoverable transaction. After the
  private rollback journal is gone, the service clears the encrypted pictures
  in small batches. An interrupted write rolls back when the album opens.
  Before forgetting a memory, the service records the photo work it owes.
  It resumes that work at startup and retries it automatically if the album
  is busy. While that work is pending, confirmation returns `incomplete` with
  `photos_pending` and `retryable` set to true. Sending the same confirmation
  again after cleanup returns the receipt and the original removal count.
  Each folder holds up to 500 portraits
  in addition to the memory attachments.
- **Routes.** `subject-photos` lists the photos of your live subjects with
  their thumbnails; `subject-photo/put`, `subject-photo/remove`,
  `subject-photo/get`, `subject-photo/keep` and `subject-photo/permit` change
  or show one. Only `put` may send more than 64 KiB (up to 6 MiB). Log lines
  carry the action, the revision and the size, never a picture, a name or a
  subject id.

A photo belongs to a subject only while some memory that no forget took names
it:

- Once it has answered a forget confirmation, a repair or an Add whose in-chat
  forget removed something, and every 30 seconds, the service checks each user
  whose forget counters or store changed since the last check, and deletes the
  photo of every subject that is no longer in a memory: after a forget, or
  after an Add that replaced the last memory about it.
- Every route that shows or uploads a photo reads your subjects first and
  deletes, in the same call, any photo it would not show. These routes serve
  nothing until that check has caught up with the latest forget. While a
  forget is accepted but not yet applied, a photo whose subject it holds back
  is hidden, not deleted: it is deleted once the forget is applied, and shown
  again if the forget fails.
- If you forget a memory about a subject that other memories still name,
  the console asks once whether to remove that subject's portrait too.
- Erasing a user (`delete-user`) deletes all of that user's photos and reports
  `photos_removed` and `models_removed`.

`quotemem export` writes the photos to `<journal>.photos` beside the journal,
encrypted under the journal's key and bound to that journal: a photos file
left from another export does not open with it, and an export refuses to
start when `<journal>.photos` already exists. Only photos checked against the
store's latest forget and latest change are written; the export reports
`photos_left_out` for the others (start the service once, then export again).
A portrait is named there by its subject's type and by digests of the messages
its memories quote, not by an id or a name, and without its permission.
`quotemem rebuild` brings the file along and attaches a photo only to a
subject of the new store, whose ids are new, that shares at least two of
those messages and most of them with it, when no other photo or subject
matches as well. A person's photo also needs every one of those messages to
be about that person in the new store. Any other photo is dropped
and counted as `photos_unmatched`, so a subject told about in a single message
gets no photo back. One case remains: when a person is missing from the new
store and every message about them also told of one other person, that
person can receive the photo. The new folder asks again for the notice and
for each person's permission, so such a photo waits for your confirmation.

Memory attachments travel in the same encrypted file beside the journal.
Rebuild matches each selected memory by the exact passages it quotes from
the original messages. When several memories quote the same passages,
a matching statement distinguishes the selected fact. A single message
can identify a tag if the type and message match uniquely. Rebuild drops
ambiguous matches and pictures with a tag it cannot match. It reports `attachments_attached` and
`attachments_unmatched`. Confirm permission again for a picture tagged
with a person. Both export and cloud copies leave out hidden attachments.

The cloud copy carries the photos file with only the photos checked against
the copied store's forgets and changes. Removing or replacing a photo, or a
photo deleted after a forget, counts as a deletion: the next copy replaces the
copy in the folder, as after a forget, and older copies are purged.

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
  `counts` of each status, `forgotten`, `memories` and `entities`. Its text
  is masked as the list's is: kept secrets while they are hidden, and a
  forgotten value whose sweep has not finished, show as
  `[redacted credential]`.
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
  with the memory that gave it. Each name has a `kind`: `name`, `alias`,
  `former` or `descriptive`. A descriptive name labels a subject no naming
  fact names, with the phrase its memories use ("the boys"); "the user's X" is
  sent as "my X". So every subject an Add makes has a name to show.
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
  `{"schema_version": 1, "mark"}`: a short digest that every forget of the user
  changes when it is accepted (before it runs), released, expired or
  committed, and so does every erasure, turning the switch that hides kept
  secrets and restarting the service (null when the store has no scope for
  the user). The graph carries the same value in `forget_mark`, so a page
  that holds a graph, or an assistant transcript made under it, can tell when
  to drop it.
- A body either route does not accept answers 422 `invalid_request`. The
  service keeps the last graph it built for up to a minute while the store
  is unchanged; every forget and user deletion drops it.
- A graph is delivered only when the forget mark and the forgets waiting to
  run are what they were when it was built; a forget that changes them
  meanwhile makes it build again. After a few builds it answers 429
  `delivery_busy`, and the console asks again a moment later.

### Original text

`POST /memory/sessions` and `POST /memory/messages` are the console's reads
for the Original text section: the user's conversations and their messages
in the words they were sent. Like the memory graph they need the service
token and are schema 1, shaped for the console.

- `/memory/sessions` takes `{"schema_version": 1, "user_id"}`, with optional
  `limit` (1 to 200, default 50), `cursor` and `query` (1 to 200 characters:
  only the conversations whose shown text holds it, ignoring case and width;
  a withheld or masked word never matches). Each conversation carries an
  opaque `conversation` handle that opens and pages it (the session id a tool
  sent is a label that may hold forgotten words, and is never returned or
  matched), a `preview` (the first words of its first shown user message, as
  pieces like a message's), the time of its first and last shown message, how
  many messages it holds, the memories quoting it (`memory_ids`, the same memories
  `/memory/list` shows) and the `tools` that saved those memories (a known
  agent by its id; any other label a tool chose, which may hold forgotten
  words, as `other`). Newest first; a conversation that shows no message is not listed. While a forget of
  the user is accepted and not yet erased, every message is withheld and the
  answer says so (`pending_forget` true), so the console does not present the
  history as empty.
  The service keeps the last conversation list it rendered for up to a minute
  while the store and what a Search hides are unchanged (never while a forget is
  pending or a message shows that only the quick check has read, and never past
  the time a message it shows expires), so the next page and each query render
  nothing again; every forget and user deletion drops it.
- `/memory/messages` takes `{"schema_version": 1, "user_id"}` and exactly one
  of `conversation` (a listed conversation's handle; the session id a tool sent
  opens nothing), `memory_id` (opens the conversation of the memory's first
  shown quote) or `evidence_id` (the `id` of a Search hit that is a message),
  with optional `limit` (1 to 500, default 100), `cursor` (later messages) or `before`
  (earlier messages); a cursor names a message by a keyed token, never by its
  time or id. The answer carries the conversation's handle.
  Each message has its `position`, `role`, `speaker`, times, a `state` and
  its text as `pieces`: runs of text, each naming the memories that quote
  it, and withheld runs that carry no text.
  `focus` names the message a memory or a message opened.
- A message is rendered with the store's masking, as a quote is: words a
  forget withheld are a withheld run, never their bytes. What a Search hides is
  hidden here too, by the same rules, and then the whole part is withheld: one
  that still holds a marked sentence, a forget request or a forgotten name; one
  an accepted forget is still erasing; and, for a user who forgot something, a
  new message until it has been checked, since it may say the forgotten fact
  again (it shows once the check lets it through). When a later message restates
  a forgotten fact and adds something else, the whole message is hidden; a Search
  hides all of it too. So is a part a Search cannot check, such as one a forget
  took words from whose rest could not be embedded; a later forget embeds it, and
  the rest shows again. A message still being processed has `state` `processing`
  and no text (while a forget holds any part of it, `withheld`, without its role
  or times); one erased with its user, or with nothing left to show, is
  `withheld`.
- Both routes build every field of an answer at one moment of the store, so a
  forget that commits while an answer is built fails the read instead of
  showing what it removes. Each answer carries the view mark it was read under
  (`view_mark`, the digest `/memory/graph/mark` answers); it is delivered only
  while that mark, the switch that hides kept secrets and the values it or a
  forget hides are unchanged and no message it shows has expired, and is read
  again otherwise. With that switch off, kept secrets, email addresses and
  phone numbers are hidden here as in every other answer, and the filter never
  matches them. The console keeps
  only answers of one mark and reads everything again when one differs. A body
  either route does not accept, or a conversation, memory or message the user
  does not have, answers 422 `invalid_request`.

`POST /memory/neighbourhood` (in the console, `POST /console/api/neighbourhood` with
`{"user_id", "memory_id"}`; a phone may read it too) takes `{"schema_version": 1, "user_id",
"memory_id"}` and answers one memory's surroundings for the memory drawer and the Memory
universe: its `statement` and `subjects` (`subject_id`, `name`, `kind`); `same_message`, the other
memories quoting a message it quotes, in the order they show in that message (the memories the
Original text names under the message); `changes`, the links the memory list gives it, each with
its `relation` (`supersedes`, `superseded_by`, `contradicts`, `contradicted_by`,
`corrects_history`, `corrected_by`, `possible_match`); `same_subject`, the other memories sharing
one of its subjects (`subject_ids`), newest first and without those of the other two lists; and
`conversation`, the `handle` of the conversation of its first quoted message, as
`/memory/sessions` names it, with that conversation's first words as `title` (null when it shows
no original text). Each list holds at most 12 memories. It is read at one moment of the store with
the Original text's rules, so a memory forgotten, held by a forget not yet erased, withheld or
hidden by a Search is in no list, and every text is masked as there. A body it does not accept
answers 400 `invalid_request`; an id that names no listed memory of the user, 404
`memory_not_found`.

### One message, saved once

The same message can reach the service twice: the plugin saves a turn as it
happens, and an import (`quotemem import`, or a script an agent writes against
`/memory/add`) reads it again later from the tool's files. The service keeps
each message once, in either order, also across a restart:

- Two copies are one message when they have the same user, conversation, role,
  speaker and words, and come from two different tools. The conversation is
  the `session_id` after its first `<tool>:` prefix, so `codex:<id>` and
  `codex-history-import:<id>` are one conversation.
- A request can name the host's turn of each message in the header
  `x-quotemem-turns`: a JSON array with one turn id (a string) or `null` per
  message. Two copies with turn ids are one message only when the ids match.
  `quotemem import` sends it.
- Without turn ids, two copies are one message when their `timestamp` values
  (or, without one, the times the service received them) are at most 10 minutes
  apart. Copies sent by the same tool are always kept, so words said twice stay
  two quotes.

A message already saved is left out of the Add. When every message was saved
before, the Add answers 200 with all counts 0 and stores nothing. The `agent`
object of the answer counts the messages left out in `already_saved`. A resend
of the same request id sends exactly what its first sending sent.

The service records this in `<data-dir>/console/utterances.sqlite3` (mode 600).
It holds user ids, tool ids, times and keyed hashes, never a message, a session
id or a turn id. Erasing a user drops that user's rows.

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
- **After a forget.** Imported messages keep their original dates. QuoteMem
  usually blocks repeats of forgotten facts in the same store. A fact can
  still come back in other words, especially in another language. Exclude
  sessions you do not want to import and check Search after import.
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

**Use a QuoteMem server.** With an invitation, choose **Use a QuoteMem server**
in Cloud copy or run `quotemem cloud setup --invite -`. Verify the destination
on the service terminal or tray. Keep the restore locator with your words.
It includes the address, certificate pin and a random account name. The server
receives a digest of the name, encrypted objects and signed metadata. Sizes,
timing, public verification keys and release numbers are visible. Sync and
forget use the same schedule and rotation rules as a folder. On a new computer,
run `quotemem cloud restore --server 'LOCATOR' --data-dir NEW` with the same
release. Enter the words locally. Check the displayed copy number against
your records. A clean computer cannot prove freshness. Unless you use
`--no-continue`, the server removes the old device when restore completes.
It cannot remove files that device already saved.

**What forget removes.** The home retires its old encryption key and removes
the old objects from the live server. Your 24 words stay valid. Forget leaves
copies kept outside QuoteMem (such as a folder backup or a server disk image)
readable with these words, so protect those copies as carefully as the words
themselves.
To change the recovery words, choose **Replace recovery key** or run
`quotemem cloud recovery`. Confirm the new words, wait for the new copy to
finish and run `quotemem cloud verify`. The old words can still open an old
archive.

**Read in a browser.** Open the trusted server address and enter only the
account name. Never enter recovery words on a website. On the home computer
select your user, open **Cloud copy → Approve web sign-in** and match the
browser and six digits within five minutes. Confirm in the tray or terminal.
Approval shares that user's current local list, including unsynced changes
even while paused. You can search memories and quotes, see dates, the source
client and version counts. The view stays fixed for up to one hour. Sign out
when done. A new encryption epoch or device takeover ends access on the next
check. Anyone with the open page can save what it shows. Only approve a
server you trust to deliver the reader code.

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
