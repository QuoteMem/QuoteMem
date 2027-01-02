# Run the memory service

This page covers installing the Python package, running `quotemem serve` and its HTTP routes.

## Start fresh

**Updating? Keep your data folder.** [Update by hand once more](agents.md#update-quotemem)
if you have 0.6.9 or earlier. QuoteMem 0.7.0 opens folders from every published
release from 0.6.1 through 0.6.9 (0.6.1, 0.6.2, 0.6.4, 0.6.5, 0.6.6, 0.6.7
and 0.6.9). Leave the folder in place. Start the new version there before
moving it or running offline commands. You do not need to import chats again.

To check a stopped folder first, run `quotemem format --data-dir DIR --json`
with the new Python package. It reads the format and estimates the space
needed (`needs_bytes`) and available (`free_bytes`). A result of `older`
means startup can upgrade the folder. Free space if needed and let startup
finish. QuoteMem checks a working copy before replacing the database.
Once the new service is serving, use the new version with this folder.

For `newer` or `unknown`, leave the folder intact. Check the path and
the release that last used it. Use that release to open it. A journal
is separate and [needs its own release](cli.md#export-and-rebuild).

**To start over by choice**, quit connected apps and stop the service.
Select a new, empty folder outside the original. For plugins or the app,
put its absolute path in `QUOTEMEM_DATA_DIR` in `~/.quotemem/service.env`.
For Python, pass `--data-dir` to both `serve` and `import`. Check the
[service address](cli.md#reaching-the-service), models, caps and privacy
settings. Review [chats before importing them](#import-past-conversations).
Original chat files can still contain messages you asked QuoteMem to forget.
The empty folder has no record of those requests.

## Move a data folder

1. Quit connected agents. Run `npx quotemem stop` if the plugins started
   the service, or press Ctrl-C in the terminal running `quotemem serve`.
2. Move the **whole data folder**, including `workspace/` and `console/`,
   to a private folder on a local disk. See [Configuration](configuration.md)
   for the default location.
3. For plugins, set `QUOTEMEM_DATA_DIR` in `~/.quotemem/service.env` to
   the new absolute path, then run `npx quotemem start`. If you run the
   service yourself, use `quotemem serve --data-dir "NEW"` with the new
   path in place of `NEW`.
4. Let the checks finish before reopening the agents. QuoteMem checks the
   databases and stored rows, shows progress and records the new location.
   Use the same release before and after the move.

Use the store on one computer only. A new computer cannot tell if you left a
copy running elsewhere. The two copies would drift apart. Keep the live folder
out of sync programs. QuoteMem warns you when it recognizes a store coming
back from another computer. If it finds the original at a previous location
on this computer or cannot verify that location, it stops with
`workspace_moved`. To make an independent store from a stopped copy, use
[rebuild](architecture.md#export-rebuild-and-deleting-a-user) with
`quotemem rebuild --from <copy> --to <empty folder>`.
Rebuilding uses your models and may cost money.

To restore a backup, stop the service and put the whole folder back at its
original path. Start the service there. It warns you if it detects an older copy.
What you saved or forgot after it was made is not in it, so forgotten things
can be back. Waiting plugin saves for this store and user can still arrive,
including saves made after the backup. Each keeps its original request id.

Keep the folder private. It can hold the service token, local keys and pairings,
photos and place models. Sign in again in any open browser tab. Check phone
access in Settings and pair again if needed. Supply any provider keys that
were set outside the folder. Update absolute paths, including any custom
model file and server program. QuoteMem can download its default local model
again. On this account, waiting saves follow a move that QuoteMem can
verify from a previous opening. Without that record, waiting saves stay
with the old location. Plugin queues stay on the computer that
made them. Check `npx quotemem doctor` there before changing computers.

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
pip install quotemem     # or install it, then run `quotemem serve`
```

On a Linux desktop the tray icon also needs the `tray` extra:
`uvx --from "quotemem[tray]" quotemem serve` or `pip install "quotemem[tray]"`
([Tray icon](configuration.md#tray-icon)).

Or install from a clone:

```bash
git clone https://github.com/QuoteMem/QuoteMem.git
cd QuoteMem
uv sync                  # core service
uv sync --extra bench    # also the benchmark tools (pyarrow, tiktoken)
```

From a clone, run Python commands as `uv run quotemem ...`. Commands that
start with `npx` use the [npm package](cli.md).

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

The service uses OpenAI-compatible chat and embedding endpoints. Supply
keys through environment variables or [the console](#console-settings-and-routes).
Keep them off the command line. `DASHSCOPE_API_KEY` is an Alibaba Cloud
Model Studio key from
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

quotemem check   # checks the settings and probes the configured models
quotemem serve   # http://127.0.0.1:28765; the bearer token goes to <data-dir>/token
```

- `quotemem check` leaves the store untouched. It checks embeddings, chat
  and any separate judge in that order, stopping at the first failure.
  It can download a local model to its cache or make extra calls to
  calibrate embeddings. It prints one JSON line. When a probe fails it names the
  `role`, the `code` (such as `http_401`), the
  provider's own `provider_code` when its reply gives one (such as
  `Arrearage` or `invalid_api_key`) and a `hint`.
- To check the folder before contacting any provider, run
  `quotemem check --store-only --data-dir <folder>`. For `schema_mismatch`,
  [check the format](#start-fresh) before trying again. Waiting plugin
  messages stay with the original store.
  If startup fails without a reason, the npm commands `start` and `open`
  can check the folder offline with the installed service, as `doctor` does.
- `QUOTEMEM_CHAT_REASONING=off` (the default) asks for no thinking from the
  first call. With `none`, QuoteMem leaves out the parameter until a reply
  shows thinking. The startup probe and memory calls learn which parameter
  works for each model. If none works, `/agent/status` shows
  `thinking_unavailable: true` under `providers.chat` or `providers.judge`.
  Saving continues without the parameter and may take longer.
- The service URL is `http://127.0.0.1:28765` by default; `--port` changes
  the port. Once the store is open, the service records its address in
  `<data-dir>/service.json` and removes it when it stops; the plugins and
  commands on this computer read it ([Configuration](configuration.md#quotemem-serve)).
- A port that is in use stops `quotemem serve` with exit code 1 and one JSON
  line with the code `port_in_use`. It names the program that holds the port
  when the system tells (on Windows, a port in a reserved range is named as
  such) and how to choose another port.
- The main service listens on loopback only, unless `--allow-remote` is given.
- If the system refuses a connection because the service has too many files
  open, the main listener gives unfinished request headers at most 10 more
  seconds. This does not shorten the time for uploads or responses.
- A proxy on this computer that serves other computers must add their address
  (`X-Forwarded-For`). Without it the service knows only the address a request
  names (`Host`), and the caller writes that: a holder of the token who names
  this computer there can change its settings from another one.
- Data lives in `QUOTEMEM_DATA_DIR` or `--data-dir` (default
  `$XDG_DATA_HOME/quotemem` or `~/.local/share/quotemem`). By default every
  request uses the service's one main user, whatever `user_id` it names,
  unless it names a [dataset](#datasets); in multi-user mode one store serves
  every `user_id`, each in its own scope ([Which user](#which-user)).
- QuoteMem checks [who can open the data folder](#who-can-open-the-data-folder),
  even when another program made it.
- To delete a whole data folder, stop the service first. The store keeps
  some of its folders read-only, so a plain `rm -rf` stops with "Permission
  denied"; make them writable first:
  `chmod -R u+w <data-dir> && rm -rf <data-dir>`. On Windows,
  `Remove-Item -Recurse -Force <data-dir>` removes it as it is. To remove one
  user's memories, use `quotemem delete-user --user-id ID` instead.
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
- Stop it with Ctrl-C. The port closes and the running service cancels its
  waits for model replies, including searches and forgets. It waits for the
  connections to close and for writes in progress to finish. An interrupted
  Add may get 503 `service_stopping` with `Retry-After`. Send interrupted
  requests again after the next start, as the plugins do. The service
  resumes work on saved messages even without a retry.
- A memory request can return 503 with `Retry-After` and `storage_full`
  for a full disk or `storage_failed` for an I/O error. Free space or
  repair the disk and retry the same request. The service can recover
  from these errors without a restart. For access errors, check
  [the folder permissions](#who-can-open-the-data-folder).
  A start on such a disk ends and says so; start the service again once the
  disk works.
- A request that needs a model can get 429 while none answers. In that
  reply, `status: deferred` means the wait may be long. A daily cap is reached
  (`spend_cap_reached`), or the provider said for how long it refuses
  (`provider_unavailable`). `reset_after_seconds` is the time until that ends by
  itself. The tools tell the user at once instead of trying again.
- When the computer's clock is set back, the service goes on from the time it
  had reached at half speed until the clock catches up. New memories carry that time.
  A new console note keeps the computer's date. It can still refer to a fact
  you saved or tell a forgotten fact again if the page has seen a later
  write. Refresh the page after the change. A local chat hook can do the
  same for a save with one user prompt if an earlier hook in that chat saw
  the write. A reply may accompany the prompt. A batch with several prompts,
  a transcript, a diary entry or an import uses its own dates.
- When the memory file is damaged or replaced while the service runs, the
  service writes nothing more to it and answers 503 `service_unhealthy`.
  Stop it, put the right file back and start it again.
- Startup checks the memory files and their indexes, even in an apparently
  empty database left by an interrupted first start. If it finds damage,
  QuoteMem stops before serving memories or discarding the database. It
  names the file and suggests what to do. Put a
  sound copy of the whole data folder in its place. Without one, copy the folder
  and use the `quotemem compact --data-dir` command in the message. SQLite
  cannot always tell a damaged row from a damaged index. Compact makes the
  indexes anew from the rows without a model call. It cannot mend a row.
  If the next start ends too,
  `quotemem rebuild --from OLD --to NEW` stores the messages that can still be
  read.

Write a conversation turn, then search it. The token file is `token` in the
data directory; with `--data-dir`, use that directory instead. If
`QUOTEMEM_TOKEN` or `QUOTEMEM_HTTP_AUTH_SECRET` is set, the service uses that
token and writes no file; send that value instead.

```bash
TOKEN_FILE="${QUOTEMEM_DATA_DIR:-${XDG_DATA_HOME:-$HOME/.local/share}/quotemem}/token"

curl -s http://127.0.0.1:28765/memory/add \
  -H "Authorization: Bearer $(cat "$TOKEN_FILE")" \
  -H "Content-Type: application/json" \
  -H "x-quotemem-client: my-tool" \
  -d '{"user_id": "u1", "session_id": "s1", "request_id": "r1",
       "messages": [{"role": "user", "content": "I moved to Lisbon last spring."}]}'

curl -s http://127.0.0.1:28765/memory/search \
  -H "Authorization: Bearer $(cat "$TOKEN_FILE")" \
  -H "Content-Type: application/json" \
  -H "x-quotemem-client: my-tool" \
  -d '{"user_id": "u1", "query": "Where do I live?"}'
```

- Write your program's name in place of `my-tool`: the header tells the service
  which tool sends the request, and the console shows it by that name
  ([Name your tool](#name-your-tool)).
- By default, `/memory/add` waits for a result. Check `agent.status` for
  a partial save.
  With the header `Prefer: respond-async` it answers `202` as soon as the
  turns are durably saved; send the same request again to read the result.
- On a 429, the service can send `X-QuoteMem-Accepted-Messages` when it
  confirmed admission. The count covers nonblank messages in this request,
  including any already saved by another tool. A retry keeps this record.
  It says nothing about how many memories are ready or still kept. Without
  the header, progress is unknown. In either case, wait for `Retry-After`
  and send the same request again with the same request id.
- While the model provider is down or refuses its key, a saved Add waits: it
  answers `202` (`429` without `Prefer: respond-async`), asks the provider again every 15
  to 60 seconds, also after a restart, and finishes by itself when the
  provider answers. When the provider answers other requests but not the
  message's own, the Add ends `partial` with `agent.waiting`, the user's next
  message goes on, and the message is read again later
  ([Messages that wait](#messages-that-wait)).
- Up to 128 Adds per user can be in the service's queue. When it fills,
  a new Add gets 429 `delivery_busy`. Retry with the same request id.
  Erasing the user ends the waiting messages without waiting for a model.
- If a forget overtakes a saved message, the service keeps the original
  request sealed while it retries. A restart during the retry keeps its place
  and the privacy setting in effect when the message first arrived.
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
    by a date, such as `deepseek-v4.1-flash-1017`, or the provider rejects
    or ignores every request to turn thinking off;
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
  and `top_k` may be omitted. Each hit of `/memory/search` has its `kind`: a
  `memory`, or a `message` of a conversation. The answer has
  `"keyword_only": true` when only words were compared, because the embedding
  model refused or was late; it can then have no hit although a memory
  answers the question. (The Search profile `bench` sends neither field.)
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
  other than 0 needs a `timestamp`; any other value makes the Add invalid, as
  does a time outside the years 1 to 9999.
  With an offset, such dates count from the sender's own day, month and year,
  a time in hours ("3 hours ago") is the moment it names, and Search shows
  the message's date as the sender's day. Without one, they count in UTC. The
  plugins send a timestamp with each timed message they save, and its offset
  with it (none when the computer is on UTC). The MCP tool `quotemem_add` dates
  its messages with the time of the call.
- In the `agent` Add mode (the default), a `user` message with a named
  `speaker` and `"source_metadata_version": 1` keeps that speaker. Otherwise
  the service drops the speaker and participant labels. A message sent with
  either label cannot request or confirm a forget, even after a rebuild. An
  `assistant` message keeps its `speaker` when the Add says
  `"source_metadata_version": 1`; without that field no speaker is read. To
  save a conversation between the user and another person, send that field
  and that person's turns as `assistant` messages with their name as
  `speaker`; what they say about themselves is then saved under them. Without
  a `speaker`, two people who address each other by name are read the same
  way. To save a chat with an AI, begin the `session_id` with `qm-ai-chat:`
  ([Datasets](#datasets)). With the field, the `lean-local` and `full` Add
  modes keep the `speaker` of every message. `quotemem rebuild` applies the
  rule of the new store's Add mode. The MCP tool `quotemem_add` sends a
  `speaker` only on `assistant` messages, in every Add mode.
- A successful Add also carries an `agent` object: `status` (`stored`,
  `partial` when a fact was rejected or left unresolved or messages wait to
  be read again (`waiting`, as in [Messages that wait](#messages-that-wait)),
  or `deleted` when the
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
  `withheld_spans` counts the sentences in which words are hidden, those the
  forgotten memories quote included and the request's own not; where one
  message tells the fact and asks to forget it, the fact's sentence there is
  not counted either; a request whose forget could not run is
  `not_done`, with a `message`: nothing was forgotten, and asking again
  retries it; so is a sentence that may ask to forget something and could not
  be read for sure: say plainly what to forget; a `which_one` with
  `part_only: true` asked for only a part of what a memory says: ask which
  words to forget; `null` when the report could not be read: send the same Add
  again). `/memory/forget/prepare` marks such a `which_one` the same
  way. In a folder that keeps secrets, a forget confirmation that cannot
  first record which kept values it hides answers 503 `service_unhealthy`
  (retryable) and forgets nothing.
- With the default Search profile (`interactive`), Search makes no model call
  besides the query embedding and keeps to a 2.5-second deadline. Each memory
  hit carries a `Status:` line (`current`, `past` or `possibly_outdated`).
  If Search needs to ask for a query embedding, saves get a short turn
  while it waits. Continuous searches and saves take turns.
- When a question asks for several details, Interactive Search can combine
  answers from different people in one imported exchange. It uses participant
  IDs when present, so two people can share a name or one can change names.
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
| `POST /memory/graph`, `POST /memory/graph/mark` | [Memory graph](#memory-graph) for Memory universe, Memory web and Transit map, and a mark that changes with each forget |
| `POST /memory/sessions`, `POST /memory/messages` | The console's reads for the Original text: a user's conversations; one conversation's messages in their own words, with what a forget withheld left out ([Original text](#original-text)) |
| `POST /memory/forget/prepare` | Preview a forget by `statement`, `memory_id` with `expected_revision_id`, `memory_ids`, `conversation`, or `delete_sources` |
| `POST /memory/forget/confirm` | Send back the preview’s `confirmation` unchanged ([Forget replies](#forget-replies)) |
| `POST /memory/forget/read` | For a plugin: whether a message of the user asks to forget something, and what |
| `POST /memory/neighbourhood` | The console's read of what surrounds one memory ([Original text](#original-text)) |
| `POST /memory/add-held`, `POST /memory/add-review` | What an Add held back, and your decision about it ([Review held items](#review-held-items)) |
| `POST /memory/system/stats`, `tables`, `rows` | The console's reads for **System data** |
| `POST /agent/history` | For a plugin on this computer: `{"user_id", "texts"}` in, the ranges to mask in each text and the user's history `generation` out ([History check](#history-check)) |
| `GET /agent/ready` | 200 once serving (no token) |
| `GET /agent/listener` | With `x-quotemem-challenge`: proof that this service holds the token, for the address and port it listens on (no token sent; only to a client on this computer that asks at that port by that address or `localhost`); the plugins and the `quotemem` commands check it before they send the token (a `localhost` URL is checked and used as 127.0.0.1) |
| `GET /agent/status` | Phase, store binding, provider health and counters, without content |
| `POST /agent/settings` | Change a setting while the service runs, on this computer only ([Changing a setting](configuration.md#changing-a-setting-while-the-service-runs)) |
| `POST /agent/remove-kept/<action>` | Count the privacy data that is stored but hidden, or remove it for good, on this computer only ([Remove for good what was kept](configuration.md#remove-for-good-what-was-kept)) |
| `POST /agent/admin/delete-user` | Erase one user |
| `POST /agent/admin/repair` | Send `user_id` and `action` to inspect (`inspect`, the default) or resume (`resume`) a stopped Add, including one in quarantine |
| `GET /health` | 200 once the store is open and accepts traffic, 503 before |

### Forget replies

**Prepare.** Send `schema_version: 1`, `user_id`, `client_session_id` and `request_id`
to `POST /memory/forget/prepare`. Choose one target. A missing or ambiguous
target gives `422 invalid_request`.

| Target | What to send |
|---|---|
| A fact | `statement` with the request in words |
| One memory | `memory_id` and `expected_revision_id` |
| A selection | `memory_ids` with 1 to 100 distinct memories, each with both IDs |
| [Source deletion](#delete-memories-and-conversations) | `conversation` or `delete_sources` |

For a statement, set `shows_preview: true` only if the client shows all changes
and waits for approval. By default (`false`), the service checks whether the
request covers each change. For one memory, see
[the local check](forgetting.md#forget-one-memory-by-id).

- `confirmation_required` gives a plan. Send the entire `confirmation` unchanged
  to `POST /memory/forget/confirm`, including `admission` when present. After
  `expires_at`, prepare again and review the new plan.
- `choose` and `which_one` ask for a reply. See below.
- `nothing_matched` gives no plan. Read `account` to see why.
- `completed` gives the `receipt` for an earlier request with the same `request_key`.

**Previous message.** When a local plugin sends `previous` with marked values
to `POST /memory/forget/read`, send its original `turn_key` in `previous_turn_key`.
Send an empty string if that message had no read. This prevents a queued
request from using a later value with the same wording. If the field is
omitted, the service checks the last marked message in that chat.

**Questions.** A `choose` reply from `POST /memory/forget/prepare` or
`POST /memory/forget/read` carries `choices` and a `choose_ref`.
An Add can also report a question in `agent.forgets[]`. Show each
choice's number (`n`, 1 to 5), `statement` and action. Keep the numbers
even when two entries share a `memory_id`. Show the sentence and date
when supplied.

| `choices[].takes` | What choosing this number does |
|---|---|
| `part` | Remove a detail. The statement shows what stays. |
| `nothing` | Keep this memory unchanged. |
| `whole` | Remove the memory, or the words shown from a message if `memory_id` is null. |

For a direct preview, prepare again for the same user and session.
Send the latest `choose_ref`, the reply as `statement` and a new `request_id`.
See [how to answer](forgetting.md#answer-a-question-in-chat). If the reply
picks two alternatives for one memory, or “all” includes alternatives,
the list comes back with `reason` set to `unclear`. A new list keeps the
original deadline. For `which_one` with `part_only: true`, ask which
detail to remove.

**Nobody there.** A prepare assumes a person can answer by default. An Add can ask a
question only for one live user turn. It must have exactly one user message,
with no `forget_turn_key`, `speaker` or `source_participant`. It must not
have `attributed` or `undated_import` set to true. Its date, if given, must be within 30
days of receipt.
The Add must omit `source_metadata_version`. Otherwise what stays unclear
is left and named. Send `"unattended": true` with an Add or a prepare, or set
[`QUOTEMEM_UNATTENDED=1`](configuration.md#settings) for the service,
if nobody reads the answers. `quotemem bench serve` starts that way; `0` turns
it off.

**What remains.** A confirmation by ID can return schema version 2 or 3.
Version 3 can report `incomplete` with `remains`. Each entry has `surface`,
`row_ref`, `kind` and `count`. The kinds are `unchecked`, `restated`, `readable`,
`protected`, `bundled`, `changed` and `tied`. See
[Prepare and confirm](forgetting.md#prepare-and-confirm) for retries.

Look for `still_mentions` on the confirm response, on each Add result in
`agent.forgets[]`, or inside `receipt` when prepare returns the result
for an existing `request_key`.

- `still_mentions` lists one to five other memories the user can still read.
  Each entry has two strings, `memory_id` and `statement`. The statement
  is the current text of the surviving memory. What is still there of the
  memories the request itself named is in `account` alone.
- `still_mentions_more` is the positive integer count of the others: those
  beyond five, and those marked sensitive, whose text only a question shows.
  Each field is omitted when its count is zero. Other reasons for an
  incomplete result can still appear in `remains`.

**The account.** Every reply to a request to forget carries `account`:
the confirm response, each Add result in `agent.forgets[]`, the `receipt`
of a repeated `request_key`, a prepare that issues no confirmation, and every
reply with `choices`, including a read. The service writes `message` from
the user's current list at delivery.

| Field | Meaning |
|---|---|
| `state` | `asks` while a question waits, even if part is done. Otherwise `nothing` if nothing changed, `forgotten` if the change is complete, `partly` if something changed but something remains or could not be checked. |
| `reason` | Why nothing, or not everything, happened: `nothing_matched`, `refused` (what looked close was read as something else), `held` (it was read as meant, and a rule kept it because more could go with it), `undecided` (the readings did not agree), `unfinished` (a step could not be completed; ask again), `unclear` (beside `choices`: the answer did not say for sure which lines it picks), `declined` (the message after the question picked no line that takes anything) or `expired` (the question was no longer open, so its answer took nothing). A place that nobody read for want of room is no `unfinished` step: it is in `left` as `unchecked` |
| `gone`, `reworded` | The memory ids no read shows any more, and those that now read otherwise |
| `sentences` | How many sentences have words hidden, without the request's own |
| `messages` | How many messages those sentences are in. When only words of messages went, `message` says that no memory was forgotten and names this number |
| `left` | What can still be read, or was not checked, in the form of `remains`. Beside `choices`: what may be meant too and no line takes, `protected` where a line would take words that stay |
| `kept` | What shows the asked words and stays, because it was read as something else, the user did not pick it, or it only gives the date of what went as the date of another fact |
| `unread` | How many places are still open beyond those listed in `left` |
| `unplaced` | The command may remain visible, or some words had no decision |
| `search` | How far the review got when it left places unchecked |
| `message` | The account in English, with the current text of the memories it names. A memory marked sensitive is counted and not quoted |

Removing an earlier version leaves the current wording intact. If that
wording may still answer the request, the reply lists it in `left`.
This includes a case where all readers agree the current memory states
the requested fact but decline to remove the whole memory.
Choosing just the earlier version settles the request for that memory.

In `left` and `kept`, `count` includes separate passages of the same message
under the same reason. Overlapping or adjacent passages count once. A gap
between them or a different reason keeps the counts separate. An unchecked
passage can share words with a memory without repeating its fact.

In `search`, `checked` and `remaining` count places in the reported search.
When `near` is true, `state` cannot be `forgotten`. Use the same words in a new
request in the same chat within 24 hours. Replaying the original request ID
returns its receipt. A new preview needs its own confirmation.
The search can stop after two pages with no match (`quiet`), when time or calls run
out (`budget`), or when no reader answers (`unavailable`). With `filtered`, the
counts cover sentences no memory quotes. The remaining sentences fell outside
the review. A paraphrase can still be readable there.

Empty fields are omitted. Check `state` even when the reply also gives a `status`.
A read with `choose_ref` says in `pick` how the question ended when the message
took nothing of it. The answer is `no` when the reply picked nothing (`none`) or
its list was over (`expired`). A message about something else ends the question
(`other`), and the rest of the answer is what the message itself asks. A message
that comes when the list is over and is no reply to it has no `pick`. The status
`unread` says that the list is over and no model answers about the message now:
its Add reads it later. While no model can read what an answer in words means, a
read or a prepare with `choose_ref` fails with `provider_unavailable`. The question
stays open until its time is up. The same message sent again, or the next one,
answers it. A number needs no model.

**After an error.** An error can come between a forget and its answer: the
disk is full, the provider is gone, or the service stops. The answer to an Add
or to a confirmation is then 503, with `maybe_done: true` and a `message` that
says part of the request may be done. A confirmation that must wait is answered
429 with both. Send the same request again, after a restart if the service
keeps failing. The answer then comes from what is stored: `gone` names each
memory that went, once, and `left` what is still there. A forget that ended on
its way is not started again: ask for what is left with a new request.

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
Read each result in `agent.forgets[]`. For two or more results,
`agent.forget_status` is `verified` if every result is `forgotten` and
`incomplete` otherwise. A save is `partial` if any fact was
rejected or left unresolved, or if a saved message waits to be read again.
For a waiting message, `agent.waiting` says since when and why
([Messages that wait](#messages-that-wait)).

`agent.reasons` counts facts by reason. For example,
`{"identity_unresolved": 2}` means two facts could not be assigned to a
person. A message held before extraction can report `possible_restatement`.
The counts can be `{}` even on a partial save if only a message waits.
Unknown counts are `null`. In Activity, `events[].reasons`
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

- A successful `/memory/search` answer carries the header
  `x-quotemem-forgets`: `none` when the user has no forget on record, `some`
  when they have one, of any age and made in any way. In the agent Add mode,
  a forget the service prepared a plan for counts, even if it is never
  confirmed. The header is left out when the store cannot say. The plugins add the user's
  recent messages, which the service has not received yet, only on `none`.
- Settings ([Changing a setting](configuration.md#changing-a-setting-while-the-service-runs)).
  `GET /agent/status` and `quotemem check` report `settings`: a `revision`, which is another
  number after every change and every start, whether the settings are `locked`, the `items`,
  and the same items in words as `lines`. The items are the switches and every other setting
  that is not at its default. An item has its `name`, `value`, `kind` and
  `source` (`default`, `chosen`, `last_run`, or the variable or flag that set it), with
  `chosen_at_ms` for a choice, `start_value`, and `note: kept_earlier_hidden` when `keep` was
  in force in this data directory before, so that recognized values kept then are hidden now.
  `replaced` is the choice this start's value replaced, and `set_aside` the choice that does
  not count because the settings were locked at the start.
  `acts` says when a change acts (`now`, `next_call`, `next_message`, `next_start` or
  `new_folder`) and
  `earlier` what it does to messages and memories that are there: nothing (`later`, `none`),
  it also acts on waiting messages (`waiting`), or it hides or shows what is stored (`shown`).
  A setting that can be changed while the service runs has `takes`, the values it accepts,
  `confirm`, the one a change must confirm, and `locked_by`, what locked the settings; any
  other has `given_with`, the variable or flag that gave it at this start, or that can give it.
- `POST /agent/settings` `{"name": "privacy_data", "value": "off"}` changes a setting (service
  token, only on the computer the service runs on; any other computer gets 404). It answers
  the item with the new `revision`. `value: null` drops the choice. Turning `privacy_data` to
  `keep` needs `"confirm": "keep"` too, else 400 `confirm_needed`; other refusals are 400
  `invalid_value` and `price_needed` (a budget without the price of a model in use), 409
  `not_a_switch` and `settings_locked`, and 500 `settings_not_saved` when
  the data directory could not be written, in which case nothing changed. `follow_up: failed`
  in the answer says that the change holds, but the service could not flush the data directory
  to the disk or could not empty one of its caches: restart it.
  `models` takes an object of the parts to change (`chat_model`, `chat_base_url`, `chat_api_key`,
  …) and `since`, the `revision` it was made from. Use `null` to clear a choice.
  If the model connections change, QuoteMem checks embeddings, chat and
  any separate review model in order. It stops at the first failure.
  Embedding calibration can require several calls. A change can be refused
  with 400 `key_required` (an address without the key it needs,
  [Models](configuration.md#models)) and
  `provider_unavailable` (a model that did not answer), and with 409 `settings_changed` when the
  models were changed after `since`. No answer holds a key.
- `POST /agent/remove-kept/<action>` takes a JSON object, `{}` where nothing is named. `look`
  counts, `list` `{"look", "start"}` shows 50 memories as they will read, `confirm` `{"look"}`
  starts permanent removal, and `stop`, `resume` and `end` steer it. Check
  `look.waits` for `why: "forget"`. A preview leaves a pending forget alone.
  Confirming can resume it and delete the memories it names. Each action
  except `list` returns the fields of `status`, including
  `state` (`idle`, `looking`, `looked`, `removing`,
  `stopped`, `failed`, `incomplete` or `done`), `off`, `held`, `look`, `job`, `error`, `result`
  and `blocked`. In a `result`, `files` counts the files read and `logs` names the log files
  deleted. `inside` counts values whose characters remain in ordinary words, numbers, names
  or another user's text. `short` counts matches verified without a rewrite when space
  was tight. An unexplained match prevents completion. A look holds for ten minutes.
  When the store changed since and the counts differ, `confirm` answers with a new look to
  confirm. It can be refused with 409 `look_expired`, `removal_state` (the setting is `keep`,
  or there is nothing to stop or go on with), `removal_blocked` (an import or a rebuild lies
  unfinished) and `settings_locked`. While a removal is not finished, turning the setting to
  `keep` is 409 `removal_unfinished`.
- Privacy data ([Privacy data](configuration.md#privacy-data)). A change of the setting is
  applied at once: an answer still being prepared leaves under the new setting. When the
  setting or a forget keeps changing it, it is 429 `delivery_busy`, and an answer on its way
  whose rest would now be hidden ends with the connection closed: ask again in both cases.
  An Add keeps the setting its words were first saved under, also when it is sent again,
  finished after a restart or rebuilt into another folder.
  With it off, every answer that carries stored text hides email addresses, phone numbers and
  the secrets kept earlier.
  With the setting on or off, every request to a model provider carries placeholders in
  place of the email addresses, phone numbers and secrets the service recognizes in it and
  of the secrets the data directory keeps. A secret recognized beside its label is
  replaced everywhere in that request; an ordinary word only beside the label. Each
  provider role's record counts `scrubbed_secrets` (secret values replaced) and
  `secret_binding_refused` (facts refused because a reply moved a placeholder to a fact
  whose quotes do not hold it).
  - With the setting on, every successful answer of `/memory/add`, `/memory/search`, the
    forget routes and `/agent/status` carries the header `x-quotemem-secrets: kept`, by the
    setting its body was shown under.
  - A client that sends content it did not redact says so with the request header
    `x-quotemem-secrets: kept`; with the setting off, the service rejects such a
    request with 413 `invalid_request` if it is too large to read. A client may
    also send `x-quotemem-value-salt` (64 hex digits).
  - With privacy data off, `/memory/search` hides recognized secrets in `query`
    and `options` before searching. It refuses an oversized body with 413
    `invalid_request`. In either setting, stored Search queries hide secrets.
    A forget by statement can still
    [match a value saved earlier](forgetting.md#forget-an-address-a-number-or-a-key).
  - See [The sweep report](forgetting.md#the-sweep-report) for `secrets` in
    a preview, confirmation or Add.
  - If the request supplies `x-quotemem-value-salt`, a sweep can return
    `forgotten_value_digests` and `forgotten_value_windows` for local masking.
    The digests use HMAC-SHA256. Each window gives the length, rolling fingerprint,
    and digest of a long value in composed Unicode.
  - With the setting off in such a data directory, every answer that carries stored text
    shows `[redacted credential]` in place of each value kept for the user it is about, or
    for any user when it is about none, and a Search query has its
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
- Every answer has the header `x-quotemem-request`: ten letters that name the
  request in the log of the service. Show them with an error.
- The bench route names (`/add`, `/search`, `/memory/why`,
  `/memory/add-items`, `/memory/forget`, `/memory/forget/statement/prepare`
  and `/memory/forget/statement`) answer 422 `invalid_request` here; there
  are no aliases. `quotemem bench serve` keeps them.

See [Commands](cli.md) for the npm and Python commands, their options and
[how they find the service](cli.md#reaching-the-service).

### Messages that wait

While one reader waits, the service can save a finished extraction together
with the answers it already has about names. After a restart it uses those
answers for the same input. A call whose answer was never saved may be charged
again.

A saved message can wait for another reading in two cases.

- **The model provider is out,** or your daily spending cap is reached. Every
  Add of the user waits in its order. QuoteMem asks the provider again by
  itself and goes on when it answers.
- **One message could not be read.** The provider answers, but not for this
  message, or not in a form QuoteMem can use. The message is set aside with
  its words, and the messages after it go on. It is read again at the next
  start of the service, when you change the models, when a new message can be
  read after several could not, and after 15 minutes, then 30, up to once a
  day. If a saved message waits behind a call that times out without a
  result, it can go first after one full call window. When the provider
  answers a check but repeatedly rate-limits that extraction, the first
  retry after it is set aside is due within a minute. Once the service sees
  a waiting save, a clock correction no longer stretches its retry delay.
  A message set aside keeps its place in time. A forget or a correction said after it still applies.
  As with imports, a forgotten fact can still slip through in other words.

When a saved forget is waiting for that message, new memories from its
unread passages wait for the first check before they appear. A memory
that is still waiting cannot bring back a hidden reply. Memories and
replies you could already see stay available. If the check fails, the new
memories can appear while QuoteMem retries. This can include a fact you
asked to forget.

Usually you only need to act when the reason names a setting such as the
key. The Overview page of the console, `npx quotemem status`, `npx quotemem doctor` and
the tool `quotemem_health` say how many saves wait, since when and why.
`GET /agent/status` counts them in `adds.waiting`, and lists the reasons in
`store.waiting` (`saves`, `since_ms`, `why`, `held`, `later_stored`, and `line`,
one sentence for a person). `held` is true while every later save waits too.
`later_stored` is true once a save sent after the waiting ones was stored.

For a stopped Add that cannot resume by itself, run
`quotemem repair --user-id ID --inspect` with the service running. After
you fix the cause, omit `--inspect` to resume the Add.

The plugins keep unsent turns on this computer for up to 30 days. While
the service is stopped, the queue for these turns holds up to 64 MiB.
`npx quotemem status` says when some wait there.

## Chat through a desktop host

A desktop program with an OpenAI-compatible chat gateway of its own can start
`quotemem serve` on that gateway:
[Launch from a desktop host](configuration.md#launch-from-a-desktop-host).

## Who can open the data folder

Memories are readable on disk. QuoteMem uses file permissions to restrict
access to your account. On Windows the system and administrators may also
have access. On macOS QuoteMem checks the standard permissions only. If
you share files through extended access lists, check them separately.

- It makes the folder when there is none.
- If other accounts can open an empty data folder or one with QuoteMem's own
  files, the start closes it to them. Before the first store exists, it checks
  the contents of `workspace`, `log` and `rebuild` too. A link to a store does
  not count as a store. No file is moved or deleted. The start reports
  `closed_to_others` once in a JSON line.
- When another program lets an account in while the service runs, QuoteMem
  tries to close the folder again. That can take half a minute. If it
  cannot restore private access, it stops using the folder.

An account with previous access may have read the files and can keep an
open file. To replace a generated service token, stop the service, delete
`token` in the folder and start it again. If you set the token in the
environment, change it there and restart.

**For a program that brings QuoteMem along** there is nothing to do: name a
folder that does not exist yet, or make it in the ordinary way. Both work. Three
things help:

- Give QuoteMem a folder of its own. Once memories are in a folder, all that is
  in it is closed to other accounts, including unrelated files. QuoteMem never
  closes your home folder, any of its parents or a disk root, even if empty.
  Use a private subfolder. An empty folder starts a new store and does
  not move your memories.
- Start the service as the person who uses it, not as an administrator.
- Do not give a sandbox account rights to the folder. QuoteMem takes them away.
  Let the sandbox reach the memories through the service's address.

### When the start refuses the folder

The start then ends with exit code 1 and one JSON line on standard error, with
the code `workspace_unsafe`. `message` says it in words, with the command that
helps. `path` names the file or folder, and `reason` is one of these:

| `reason` | What is wrong | What to do |
|---|---|---|
| `shared` | The message names a protected folder or unrelated files. | Use a private folder. |
| `no_access` | Your account lacks rights to it, or an entry on Windows denies some. | Give them back, as below. If the start still refuses a folder with a denial, name another one. |
| `other_owner` | It belongs to another account. | Take it over, as below, or name another folder. |
| `link` | It is a link, or a file with a second name. | Put the folder or a copy of the file in its place. For the data folder itself, you can name the folder behind the link with `--data-dir`. |
| `no_rights` | Its disk keeps no access rights, as with FAT and exFAT. | Name a folder on another disk. |
| `network_drive` | It is on a network drive. | Name a folder on a disk of this computer. |
| `elevated` | The service runs as administrator, and its files would not belong to you. | Start it from an ordinary terminal. |
| `sandboxed` | The service runs in the sandbox of another program (on Windows an AppContainer), which may not open what only your account can open. | Start it outside the sandbox. |
| `path_too_long` | Windows takes no path of this length. | Name a folder with a shorter path. |

**On Windows**, copy the command from the message into a terminal that you opened
as administrator. It looks like this:

```powershell
icacls "C:\Users\you\.local\share\quotemem" /grant "*S-1-5-21-...:F" "*S-1-5-21-...:(OI)(CI)F" /T /C
```

It gives your account its rights and takes nobody's away; the next start closes
the folder to the others. The number stands for your account: `whoami /user`
shows it. Do not write the account's name instead, for a name can lead to
another account. And do not begin with `/inheritance:r`: when the grant after it
fails, nobody can open the folder any more.

**On macOS and Linux**, give your account its rights back, or make it the owner:

```bash
chmod 700 ~/.local/share/quotemem
sudo chown -R "$USER" ~/.local/share/quotemem   # only for a folder of another account
```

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
name or a name an app made up all reach the same memories. The one exception is
a [dataset](#datasets), a name that begins with `dataset:`. This holds for
saving, Search, the memory list, forgetting, an import and every other memory
route. Each answer to a request with the token names the user it used in the
`x-quotemem-user` header (percent-encoded), and `GET /agent/status` names the
main user as `default_user_id`.

The main user is the memory name `npx quotemem setup` asks for last. Enter
keeps the saved name, or on a first setup your OS user name. Use the same name
on every device that shares one memory, for example through the cloud copy.
`--user NAME` gives it without the question. Setup saves it as
`QUOTEMEM_USER_ID` in `~/.quotemem/service.env`, for the service, and in
`~/.quotemem/env`, for the agents; a plugin passes it on to the service it
starts. A service started with no name (`--user-id`, else `QUOTEMEM_USER_ID`)
keeps the one its first start chose, your OS account name, in
`<data-dir>/main-user`.

### Datasets

A dataset is a store of memories beside yours, for conversations that should not
mix with your own: old chats with another AI, the talk of one project, a test.
Its name is `dataset:` and any words, `dataset:Work`, and it stands in place of
the `user_id`. The first Add that names a dataset creates it. You can use any
script after `dataset:`. On a one-user service, the API and the import page
check the full user ID. Setup and MCP search recognize the same dataset prefix.
The 1,024-character limit counts Unicode code points. Case and spaces around
the prefix make no difference.
A mixed-script or percent-encoded prefix, a disguised colon or an empty dataset
name returns 400 `invalid_request`. This includes escapes written with full-width
digits or interrupted by invisible characters. A prefix entirely in another script
can still mean your personal memory. In multi-user mode each spelling is a
separate user ID, including `Dataset: Work` and `dataset:Work`.

- Your memories and each dataset are apart. Saving, Search, the list, the graph,
  History, forgetting, photos, **Export JSON** and erasing act on the one
  selected. The offline `quotemem export` command covers the whole store.
- A request reaches a dataset only when it names it. The plugins and the MCP
  server name your memory name, so no agent reads a dataset or writes to it by
  itself. A name that nobody filled is empty; it never shows your memories.
- If the plugins detect privacy data in a dataset name, they keep it on this
  computer. They refuse remote requests and keep queued saves for the
  original user and service, subject to the usual queue limits. Run
  `quotemem doctor` to see why a save is waiting. For future saves use a
  local service or a name without private details.
- The main user cannot be a dataset. `quotemem serve` does not start with such a
  `QUOTEMEM_USER_ID` or `--user-id`, and setup does not save one: every agent
  would save into it.
- The daily caps, the privacy-data setting and the cloud copy are the store's, so
  they cover the datasets too.

This script saves one turn of a chat with an AI in the dataset `Work` and
searches it (`TOKEN_FILE` as in the [Quickstart](#quickstart-quotemem-serve)):

```bash
curl -s http://127.0.0.1:28765/memory/add \
  -H "Authorization: Bearer $(cat "$TOKEN_FILE")" \
  -H "Content-Type: application/json" \
  -H "x-quotemem-client: my-script" \
  -d '{"user_id": "dataset:Work", "session_id": "qm-ai-chat:42", "request_id": "42:1",
       "messages": [
         {"role": "user", "content": "Our office moves to Porto in March.",
          "timestamp": "2026-10-05T09:30:00+01:00"},
         {"role": "assistant", "content": "Porto is lovely in spring!",
          "timestamp": "2026-10-05T09:30:04+01:00"}]}'

curl -s http://127.0.0.1:28765/memory/search \
  -H "Authorization: Bearer $(cat "$TOKEN_FILE")" \
  -H "Content-Type: application/json" \
  -H "x-quotemem-client: my-script" \
  -d '{"user_id": "dataset:Work", "query": "Where is the office?"}'
```

- A session id that begins with `qm-ai-chat:` says that the other voice is an AI.
  What the AI says is kept as the conversation's text and makes no memory; only a
  question of its own counts, together with your answer. Without it, the other
  voice may be a person's.
- Send the turns in the order they were said, each with its own `request_id`. A
  request sent again with the same `session_id` and `request_id` saves nothing
  twice.
- `quotemem memories --user "dataset:Work"` lists a dataset, and
  `quotemem delete-user --user-id "dataset:Work"`, spelled just so, erases it. The
  console lists the datasets in the user list.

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
**Erase all memories** in Settings or `quotemem delete-user --user-id ID`.

## Console

`quotemem serve` also serves the memory console, a page for the person whose
memories these are. It shows:

- the service: its state, Add mode, review, models and provider hosts (never
  a key), the store's health and the day's spend;
- the tools that use the memory, each under its own name
  ([Name your tool](#name-your-tool)): whether it is using
  memory now, connected in the last 15 minutes or idle, its version, users,
  sessions, counts for today and in all, and its latest requests;
- each user's memories in four views. The Memory list shows a sortable
  table (or cards), with the tool that saved each
  ([Which tool saved a memory](#which-tool-saved-a-memory)), their quotes,
  history and provenance, a search, and buttons to add, correct or forget
  a memory, to import chats
  ([Import past conversations](#import-past-conversations)), or erase a
  user. The table's columns come in the order people
  read them: status, the memory, its subjects (the one it is about first,
  you among the others, and a count of those that do not fit, each in the
  colour the Memory web and Memory universe give it, with an icon for its
  type and how it is tied to the user, and a link to the Memory web), its
  quote, when it holds (the whole range, short), the
  tool that saved it, its type, when it changed and was said, what its
  quotes quote and its links. A Columns menu hides any but the first two,
  or adds every other stored field: importance, sensitivity and why,
  keywords, versions, support groups,
  when it was remembered and its id; the browser remembers the choice.
  While a forget request is in progress, `/memory/list` sets `pending_forget`
  to true, even on an empty page. The list, Memory web and Memory universe
  then warn that extra memories may be hidden temporarily. The notice names
  nothing and clears when the flag is false or absent.
  The cards and a phone's rows show a memory's subjects right under it.
  A memory's panel has a section for each field (its subjects with the
  main one first, all of them), its quotes by support group and every quote
  of every version.
  It shows the main user
  ([Which user](#which-user)). **Datasets** lists [datasets](#datasets)
  that hold memories or original chats. A dataset with only chats appears
  without a memory count. **Other users, not written by your apps** lists
  users who hold memories under other names, each with a count.
  The console checks datasets when you return to the page and about every
  30 seconds while it stays visible. On the computer it also checks when
  it sees a save or a change in the number of users or datasets. It asks
  for new counts only for datasets that changed or need another check.
  In single-user mode, you choose when to open one of these entries.
  With neither group, there is no user list. Add names the user it saves for,
  and for another user that is no dataset it asks you to press Remember
  again. In multi-user mode the list shows every user, then the datasets.
  [Memory universe and Memory web](#memory-universe-and-memory-web) draw
  the same memories in 3D. Open a person's card to [merge two cards or
  split one](cli.md#correct-who-a-memory-is-about). In Parallel City, walk,
  jump onto a car or drive with a keyboard or touch controls. Cars can
  push each other and knock over street trees. The [Transit map](#transit-map)
  shows memories as stops on a line.

`quotemem open` ([Open the memory console](cli.md#open-the-memory-console))
opens it with a fresh sign-in, and so does the tray icon the service shows in
a desktop session ([Tray icon](configuration.md#tray-icon)). Look for two
quotation corners holding a short amber line. On the Mac menu bar, the
whole mark takes the menu text colour.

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
- Reading or changing your data requires the session cookie and the page
  key in the header `x-quotemem-console`. A browser sends the cookie to any
  program on this computer's loopback address, whatever its port. The key
  stays in the page. The cookie is named after the port (`qm_console_<port>`), so two
  services on one computer each keep their own sign-in. A change also needs a
  JSON body, which a form on another site cannot send. The usual limit is
  64 KiB per request body. An Add allows 256 KiB, a photo or attachment
  upload 6 MiB. Imports and place models have separate limits.
- Every answer carries a strict `Content-Security-Policy` (no inline script,
  no other origin), `nosniff`, `no-referrer` and an `X-Frame-Options` that keeps
  other pages from showing it in a frame. The
  page's files are a fixed list read when the service starts: at most
  48 MiB together. A file past that is not served, and the service writes
  a JSON line `{"event": "console_file_skipped", "file", "bytes", "limit"}`
  to its output naming it.
- Memory reads such as Search use the same routes and checks as a tool's.
  The request log omits their content. They are listed
  as the client `console`, which no other request can claim.

### Sample memories

Choose **Open demo** in setup, **Demo mode** in Memories or
[`quotemem sample`](cli.md#try-sample-memories). The import page, empty
views and the city picker also offer a way in. The demo opens in its own
window or tab. The strip at the top stays visible in Free walk.

If you opened the demo from setup, setup stays open while you explore.
Using the close button in setup also ends its demo. If you close the demo
tab, the demo stops after three minutes without a status request and
setup then waits 15 minutes for activity.

Choose **Look around without a key** to enter Parallel City. The first
visit downloads about 667 MB for local search. You can walk, open quotes
and search by word while Qwen3 Embedding 0.6B loads. If the download
stops, use **Retry download**. The model runs on your computer.

Alex's fictional story runs from July 2024 through July 5, 2026. Move
back along the timeline to see how friends met. In the Memory list, ask
**What luggage did I bring to France?** Open a result and follow **Open
in original text** to read Alex's own words. Try **door code** to see a
withheld detail. A selected memory can be forgotten locally. Checking
other mentions, forgetting by description, adding chats and using the
assistant need a chat model.

For chat, paste the address and API key of your service at the welcome
screen or when prompted later. Any service that speaks the OpenAI API
works, and no address is filled in for you. The address field suggests a
few common services. Use an `https` address that ends before
`/chat/completions`. A model on this computer, such as one in Ollama, may
use `http://127.0.0.1:11434/v1` and needs no key.

Once the service accepts the key, **Model** opens with the models it
offers. A DeepSeek model is selected if there is one. If the service keeps
no list, type the model name instead.

You can also choose the chat model you have already set up for your own
memories. QuoteMem checks the model with one or two short requests and asks
for no thinking. If the service has no strict JSON schemas, the demo uses
JSON mode. Chat requests go to the service you named and may cost money.
The demo keeps the checked address, model and key in its own settings,
including a copy if you chose your existing model. Next time it opens
directly in Parallel City without another check. If the service refuses
the key or the balance runs out, you can enter a key again or keep
exploring without chat.

**Exit demo** returns to the previous tab. Edits, photos, figures and
new memories stay in the demo folder. New entries use the actual date.
**Clear sample data** removes that folder, including its key and local model.
You can also clear it from Memories or Settings. Opening it again starts
the story afresh. Keep demo folders apart from personal stores and service
settings. Clear checks for unrelated files and waits for map downloads to
stop before moving the folder aside. If interrupted, the next open or
Clear finishes removing that same demo. Open demo tabs discard their
contents if a different demo answers or the service stays offline through
several retries. A brief interruption keeps your page open.
The memory list’s **Export JSON** saves only the loaded rows. Cloud copy
is unavailable in demo mode.
To keep your edits and photos, [export the demo](cli.md#try-sample-memories)
before clearing. Store the export and its passphrase outside the demo folder.

The second service accepts only local console visits with the usual
sign-in. Your own tab, connected apps, MCP tools, search, exports and
backups keep using your personal store. A paired phone keeps its usual
limited pages. The demo never changes your normal model settings.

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
   You can leave held items out. The links above the list open the 3D views,
   the Transit map and [Parallel City](#memory-universe-and-memory-web), with the places
   this computer already has. Use the computer to add or remove a place, for
   photos and models, merging or splitting people, saving a held item,
   imports, export, erasing, cloud copy and restore, and settings.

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
its usual provider checks. Whatever you forgot after the item was held
stays out of them and is held again. The dialog reports the outcome. If the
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

### Delete memories and conversations

In **Memories**, select up to 100 memories to delete them with the messages they
came from. The rest of the conversation stays. **Original text** can delete a whole
conversation with the memories made from it. Both first show what goes and what
stays: a memory that another message supports is kept. A message goes whole, so
save the parts you want to keep first and enter them again. Neither an import nor
a rebuild brings a deleted message back.

Use [the terminal command](cli.md#review-and-confirm-a-forget) or send
the handle from `/memory/sessions` in `conversation` when you
[prepare](#forget-replies). The preview's
`conversation` object counts `messages`, `memories_forgotten` and `memories_kept`.
A memory in `affected` with `effect` set to `requoted` keeps its statement and
its independent support elsewhere. The preview includes no message text.
The same words in another conversation stay, because you did not ask to delete them:
`said_elsewhere` in the answer counts those conversations, and the message says so.
An import skips that user's forgotten conversation and counts its turns under
`skipped.forgotten_conversation` in the preview and the job totals.

To delete only the messages behind some memories, send `delete_sources` in place
of `conversation`. Use the same list format and limit as for `memory_ids`. An import
still brings in the conversation's new turns.

If the service stops while it deletes a conversation or messages, the next start
finishes the work and hides what is left until then. Sending the same
`confirmation` again also finishes it, and returns the answer.

### Ask the memory assistant

**Assistant** opens the memory assistant. It answers from your memories and shows
the ones it used. Ask it to forget something, and it shows the plan first: only
your confirmation changes anything.

Drag the assistant button to either edge of the page. It moves aside for
controls as you scroll and returns when there is room. The browser remembers
where you left it.

It uses the service's chat model, so a question counts toward the
[caps](configuration.md#caps-and-prices) of the day. The model's provider gets your
question and the memories that were read for it, with placeholders for the privacy
data QuoteMem recognizes. The conversation stays in the browser, and is cleared when
something is forgotten or the privacy-data switch changes.

### System data

**System data** in **Memories** shows what else the store keeps for you, such as
quotes, names, versions and the search log, by the same rules as the memory list: what
was forgotten is never shown. When the store changes while it is read, it is read
again, up to three times in all. Then the page asks you to reload it.

### Console settings and routes

The visible desktop console checks the service every five seconds. If a
request reports a full disk or a read or write failure, the console can
check again right away. The status shows whether the problem persists.

Under **Settings**, open **Models and providers**. Set the provider, model, address, key and
prices for Chat, Judge or Embeddings. The Judge can follow **Same as chat**. **Test and save**
checks the models and saves the change only if the checks pass. The next call uses
them, and they stay after a restart. For a new address, type its key. QuoteMem does
not send a saved key there.
**Undo my choice** goes back to the models the service was started with. The embedding model
belongs to the data directory. See [Models](configuration.md#models).

The records of the tools (names, versions, counts, times and user ids; no
memory, quote or query) are kept in `<data-dir>/console/clients.json`
(mode 600). A name that holds words a user forgot is taken out of it
([Name your tool](#name-your-tool)), and so is the id of an erased user.

| Route | Purpose |
|---|---|
| `POST /agent/console/code` | A one-time sign-in code and the console URL (token required); `{"show_tray": true}` also shows the tray icon again |
| `GET /console/` | The console page and its files |
| `GET /console/universe/` | Memory universe, Memory web and Transit map. The page uses `no-store`. `GET /console/universe` redirects there (302) |
| `POST /console/api/session`, `POST /console/api/logout` | Trade a code for the session cookie and page key; end the session |
| `GET /console/api/overview`, `clients`, `activity`, `users` | The service, the tools, the latest requests, the users |
| `GET`, `POST /console/api/demo` | Check or control [demo mode](#sample-memories) from the signed-in desktop console |
| `POST /console/api/memories`, `history`, `provenance`, `search` | The memory reads (`/memory/list`, `/memory/history`, `/memory/provenance`, `/memory/search`) |
| `POST /console/api/graph`, `graph_mark` | [Memory graph](#memory-graph) and its forget mark (`/memory/graph`, `/memory/graph/mark`) |
| `POST /console/api/shop` | The pieces of [the shop](#the-shop), and those a user's memories speak for |
| `POST /console/api/people` | Merge or split people, or undo a change on a [person's card](cli.md#correct-who-a-memory-is-about) |
| `GET /console/api/providers`, `POST /console/api/settings` | List providers or change a setting |
| `POST /console/api/sessions`, `messages` | The reads of the Original text (`/memory/sessions`, `/memory/messages`; [Original text](#original-text)) |
| `POST /console/api/neighbourhood`, `add-held`, `add-review` | What surrounds a memory; what an Add held back, and your decision ([Review held items](#review-held-items)) |
| `POST /console/api/add`, `forget/prepare`, `forget/confirm`, `delete-user` | Add a memory in the user's words; forget; erase a user. An `add` with a `request_id` answers 202 once its words are saved, and the same call again reads its result. `erased` is the user's number in `users`, how often the user was erased: an `add` that names an older number is answered `deleted` and stores nothing |
| `POST /console/api/remove-kept/<action>` | The same as `/agent/remove-kept/<action>`, for the page |
| `POST /console/api/tray` | Show or hide the tray icon |
| `GET /console/api/report` | The report file: its name and its text ([Report a problem](#report-a-problem)) |
| `GET /console/api/faults` | [Recent faults](#report-a-problem), newest first |

Until the service answers that it holds a message written in the console, the
page sends the same message again. Desktop tabs share a queue in this browser.
Each user's messages go in queue order even if the clock goes back. Forget
waits for that user's messages here. If you wrote in another browser, let it
finish sending before you ask to forget. A desktop browser resumes sending when
you reopen the console. A phone keeps the message only while the page is open.
**End session** gives up what is not saved yet, after asking.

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
- A memory stands at the time it happened when it says so, and its card also
  shows when you said it. What is still to come stands where you told it.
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
  when the forget mark (`POST /console/api/graph_mark`, asked every 5
  seconds while the page is visible, as on the console's other pages) shows
  a forget made anywhere. A graph read while a forget runs already leaves
  out what that forget takes; the page loads again once more when that forget
  has ended, or after 25 seconds at most. The console's lists and the memory
  that is open follow the same rule; what an agent adds shows when the page
  comes back into view or its section is opened. While forgets keep the
  service from delivering the graph, the memory list or the original text
  (`429 delivery_busy` or `index_rebuilding`), the page says that a forget is
  in progress, watches the mark, and asks again when the forget has ended, or
  every 25 seconds while it runs. A forget confirmed in the assistant's panel keeps the panel
  open over the emptied page until its result is there, or until you close
  an error or a changed plan. The page is answered `no-store`,
  so going back to it loads it again rather than showing a copy that may
  hold a memory forgotten since.
- The console's Activity lists a tool's `/memory/graph` reads as "Memory
  universe" and counts them as reads; `/memory/graph/mark` reads are not
  listed.
- In any look of **Memory web**, right-click a figure or name to see its
  memories. Right-click open ground or sky for everyone. You can still drag
  with the right button to pan. A two-finger click or Control-click on a Mac
  works too. On touch, press and hold. Or choose **Memories**, press R, or
  use the menu key or Shift+F10 with the view in focus.
- Choose several names under **With whom** for memories they share. Search
  by name in a long list. **When** counts back from the date shown on the
  time bar. Drag either end of the range or use the arrow keys to choose
  the first and last day. The newest matches come first. **Source** opens
  the memory in the console. Close the panel to keep the matches bright.
  Choose **Clear filters** or the × beside the count to start over.
- In Parallel City, choosing a memory brings its deck into view. During
  **Free walk**, opening the panel pauses the walk. Choose a memory for
  directions to someone in it, or press Esc to return to the walk.
- Five looks draw the same views. In the switch they come in this order:
  Cloud Isles, Parallel City, Pixel, Cosmos and Comic; Cosmos is the default.
  On a phone, close the card to reach the view controls again.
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
  - Parallel City: the Memory web in a town square. Every subject is a person, a pet or
    a thing standing at its place. The memories two of them share are a
    golden arc of light between them with a holographic deck of cards at its
    top that the wheel, a swipe or the arrow keys flip through; a person's
    own memories are a rose deck beside the shoulder. The closer someone
    stands to you, the more, the stronger and the more recent the memories
    you share. Past the farthest zoom the town falls away into the Cosmos
    look's home planet and the page changes to that look. The Memory
    universe keeps the Cosmos look. Its scene files (the people, the clips,
    the props, the surfaces and the sky) ship with the package.

    **Free walk** starts behind you as people and pets gather around you.
    A few seconds later they go their own ways. They stroll nearby, stop,
    and talk with each other. Someone you walk up to waits a moment, and
    stays while you talk. With reduced motion they stay around you.
    While you talk to somebody, a person or a pet, choose **Come along**.
    They walk beside you, run when you run, wait at the kerb and stop when
    you stop. Ask as many as you like: the first four stay beside you, the others
    follow close behind. While you drive or ride they wait for you. Talk to
    somebody again and choose **That's all for now** to part.
    Press V or tap **First person** to see through your own eyes. Use the
    same control to switch back. You can also zoom all the way in with the
    wheel or spread two fingers, then zoom out one step to return.
    The browser remembers your choice for the next walk.
    Drag to look around. In first person, W walks where you look and A
    and D step sideways. Look down to see your feet. On a bicycle you
    look over the handlebars. In a car you sit behind the wheel. After
    a glance to the side while driving, the view returns to the road.
    Press Esc or turn off **Free walk**. People and pets head back
    together as the web opens where you stopped. They
    walk briskly or run from farther away and wait for passing cars.
    Beside a wall or under an awning, the camera moves closer to keep
    you in view. It eases back as the street opens up.
    The small area map in the top right shows the streets, the people
    and where you look. A dashed line marks the city limit. Look for painted
    panels where the paving ends and yellow markings where traffic continues.
    Press M or click the map to enlarge it.
    Cars follow the streets and park along the kerbs. People walk on
    pavements and cross roads and squares. Places with more open ground
    have more walkers. Watch them move on the larger map.
    Walk with WASD or the arrow keys. Hold Shift to run. Press Space to
    jump onto a bench or a low wall. Jump onto a car and it carries you
    along. Step off to drop back to the street. If the car goes beyond the
    city limit, you step off before it leaves.
    Press C to crouch or Z to lie down and crawl. Press the same key
    again to stand, or C while lying down to come up to a crouch.
    In the desktop app's window you can also hold Ctrl to crouch. In a
    browser tab, Ctrl+W would close the page, so use C there.
    Space or Shift also gets you up. If there's something overhead,
    keep moving and you'll stand as soon as there's room.
    Press E near a bench, the coffee stand, the library or a person
    to interact, and F beside a car or a bicycle. Either key does both.
    You stand up before getting into a car or onto a bicycle.
    With a Chinese input method on, use the same keys. Click in the city
    to steer again after typing in a field or asking the assistant.
    Press H or tap **Bring car** to call your car. The map marks it in gold.
    Use H again to bring the same car back. If there's no room, move onto
    open ground and try again. Press F or tap **Get in** beside a stopped
    car to walk to the door and get in. If somebody drives it, you open the
    door and ask first. They get out and walk off, then you take the seat.
    Use W and S to drive and reverse,
    A and D to steer, Shift to speed up to 100 km/h and Space to brake.
    The low two-tone car near your starting point reaches 150 km/h.
    With sound on you hear the engine, the tyres and the cars near you.
    The Effects slider sets how loud they are.
    The faster you go, the wider the car turns.
    Press F to stop and get out. If one door is blocked, you can use the
    other. If both are blocked, move the car and try again. Press F again
    or steer to finish getting in or out sooner. Reduced motion skips the
    door movement.
    Choose **Bicycle** in the guide or on the enlarged map. Follow the
    arrows to a bicycle or press H or tap **Bring bike** to call one.
    Press F to get on. W pedals at about 15 km/h. Hold Shift for about
    25 km/h. Steer with A and D, brake with S or Space and press F to
    get off. At a dead end, stop pedalling and steer with one foot down
    to turn the bicycle around. It stays where you leave it. Kerbs slow you down
    and high steps stop you. After a hard hit you may tip over and get
    back up. Like cars, bicycles stop for your memories.
    Walk, ride or drive around posts, benches and railings. You can pass
    under a high arch. A hard hit on a fixed object jolts the car to
    a stop. Your car can push another car along. A parked car stays where it
    stops for the rest of the walk. Traffic steers back into its lane.
    In Lyon the traffic uses the streets round the square, in several lanes,
    the narrow one-way streets as well, and stays off the square itself.
    Cars turn at junctions, wait for each other, go round one that blocks the
    lane, back out of a narrow street that is blocked, and leave the district
    or come in from outside. Now and then a driver parks and walks on, and a
    passer-by takes a parked car or a bicycle.
    From the north-west corner of Place Bellecour a road of about 2 km leads
    across the Saône, through the old town and up to the basilica of
    Fourvière, 126 m above. Walk, ride or drive it. The map shows the way.
    Go in on foot: the middle door opens as you come near. Inside you can walk
    round the nave and the aisles, up the steps to the altar and round behind
    it, or press **E** to sit down on a pew or in a choir stall.
    Other cars drive up and down it too. Where it is narrow, the nearer one
    goes first.
    A cable car goes straight from the square to the basilica and back. Walk
    up to the edge of its platform and press F. The next cabin takes you and
    the people who are with you. Look around with the mouse or the arrow
    keys, switch the view with V, or press F again to arrive at once. Its line
    and stations are on the map. The real Lyon has no such cable car.
    On the way up, behind a gilded gate on the last bend, stands the Palace of
    Stars. Go in on foot, through the court with the orange trees. Behind the
    house lies a French garden with lawns, a fountain, rose arches and beds of
    flowers in every colour, with a view over the city. On the ground floor are
    the entrance hall, the salon, a music room, a boudoir, a bedroom, a tea
    room, a cabinet and a gallery of mirrors. Stairs lead from the hall to the
    upper floor with the fitting room, a studio, a bath, a dressing room, a
    breakfast room and a room of stars. By day the curtains of a room open as
    you come in, in the evening they close. Press **F** in a room to open or
    close them yourself. Once they are closed, small warm stars come out on the
    ceiling and in the silk.
    A dome rises over the salon; from the gallery around it you see its
    painting from near by. The other rooms have painted vaults. Press **V** and
    look up. The credits of all paintings are in `real-palace-credits.txt`.
    In the fitting room, walk up to one of the 24 medieval gowns and press
    **F** to put it on. On the round stage before the mirrors, **F** puts on
    the next one each time. The view turns to where the whole gown can be seen,
    and goes behind you again when you walk. The gown stays on when you walk,
    drive or leave the palace. Press **F** at its place to give it back.
    At the harpsichord in the salon, press **F** to sit down. The letter keys
    play; **Z** and **X** move an octave down and up, and the space bar holds
    the notes. You can also click or touch the keys on the picture, or press
    the music button to hear one of three pieces. Hold **F** or press
    **Escape** to get up. The real Lyon has no
    such palace; the houses and gardens of that place are not shown.
    A passer-by knocked over gets up and walks on. Your car always stops
    for the people, pets and things in your memories. From about 10 km/h,
    forward or in reverse, it breaks a street tree. Photographed trees
    stay fixed. Start a new walk to restore the street. With reduced
    motion, you step up onto a car and anything you hit moves aside
    without flying through the air.

    A walker plants each foot from heel to toe. In a mapped place, each
    shoe tilts with the street and lands at the height of its own step.

    On a phone, Free walk plays like a phone game held sideways. Where the
    browser allows it, the page fills the screen and turns by itself. Where it
    does not, the picture turns, so hold the phone sideways. Tap **Upright** at
    the top if you prefer that, and **Sideways** to go back. **Full screen**
    appears at the top whenever the browser's bars are in the way. Browsers on
    an iPhone keep their bars on every page: choose **Add to Home Screen** in
    the Share menu and open QuoteMem from there, and it fills the screen.

    Put your left thumb down anywhere on the left side to walk. The further
    you push, the faster you go, up to a run at the edge. Push on upwards to the
    lock and let go to keep running, and touch the stick to stop. Your right thumb
    looks around. At the lower right, tap **Jump** or **Crouch**. Hold
    **Crouch** for half a second to lie down. When you come close to something,
    **Talk**, **Get in** or the other action appears beside them.
    In a car or on a bicycle, the left thumb does all the driving: push up to go,
    pull down to brake and then reverse, and lean sideways to steer. Your right
    thumb is free. Hold **Faster**, or tap it to stay fast until you let go of the
    stick, and hold **Brake** to stop. Tap **Get out** to walk again. The
    browser's back button or the **Free walk** switch returns to the web. Tap the map to open it and pinch
    to zoom. Turning the phone lets go of every button.

    Your first visit opens **Lyon, Place Bellecour**.
    The map comes with QuoteMem and works offline. It uses open data from
    Métropole de Lyon and IGN, 2018 to 2026. Under **Light**, choose Morning,
    Noon, Sunset, Dusk or Lyon's time now. This browser remembers your place
    and light when you update.

    **Place → Christmas edition** adds a decorated fir, lights and snow.
    It turns on from 1 December through 1 February by your computer's date.
    Switch it on or off yourself and this browser keeps that choice year-round.
    The square opens at dusk on 24 December, or in morning light outside the
    edition. Your own light choice takes priority. In the edition, **Lyon's
    time now** uses the current local hour on 24 December. Reduced motion
    keeps the snow on the ground and stops the falling flakes.

    In **Free walk**, Lyon has a fashion shop on the square, **Maison
    Souvenir**. Choose **Fashion shop** in the guide or on the enlarged map
    and follow the arrow to its door. Press E to go in, and E at the door
    or Esc to come out again.
    The first time you go in alone, a small card asks. Press E once more to
    go straight in, or choose **With a friend** and tick any number of the
    people and pets your memories know. Whoever already walks with you comes
    along without a question. Four friends are in the shop at a time and the
    others wait beside the door.
    Walk up to a piece and press E to look at it. If your memories speak for
    it, its card says for whom and shows the memory and its date. **Open
    memory** ends the walk and opens it. **Not for me** puts the piece aside
    for that person. What you forget is gone from the shop at once.
    **Try it on** puts a piece on you, or on a friend who came along, and the
    view turns so that you see the whole figure. One piece for each part of the
    body goes together: a coat, a scarf, gloves, shoes, a watch and a bag. Go
    to the mirror by the armchairs to see yourself. **Put it back** on the
    piece's card takes it off, and the assistant can put everything back. What
    you do not put back you keep on: in the street, in a car, and the next time
    you open Lyon. A bag is put down in the car while you drive. If you forget
    the memory behind a piece, it goes back by itself. This browser remembers
    who has what on. Nothing of it is written to memory.
    Stand still for a moment and the shop's assistant comes up to you: to
    welcome you with a first idea, to say something about the piece you are
    looking at, and when somebody has put a piece on. An idea from your
    memories is said together with the memory behind it. Press E beside the
    assistant to see who there are ideas for, or choose **Just looking, thank
    you** and they stay at the counter until your next visit.
    **Who is it for?** lays the table for one person, also for one who is not
    there. Birthdays within 30 days come first. When too little is known of
    somebody, the assistant says so. **Friends** shows who is inside and who
    waits outside, and lets them change places. That choice ends with the
    visit. Switch off **Use my memories** and the shop shows its pieces only.
    When a chat model is configured, a line under **Use my memories** names it:
    once you step inside, that model looks over the ideas with a few automatic
    memory statements before they are shown, and switching **Use my memories**
    off turns that check off too. The browser keeps that switch and what you put
    aside. The pieces are invented. They have no price and nothing can be
    ordered.

    Choose **Place → Waterfront** to visit the town by the water. Choose
    **Open offline** for a walk now, or **Download** for the coffee cart,
    tables and other street furniture (1.1 MB from GitHub, 2.1 MB on disk).
    You can close the page while it downloads. **Remove** frees that space
    and keeps your memories and models.

    Phones and tablets show Lyon with smaller pictures, fewer people close
    by and a lighter street, which takes about a quarter of the graphics
    memory. It needs a newer phone and uses more battery. If the browser
    closes the page while Lyon is opening, the next visit shows the
    waterfront and says so. Lyon stays your choice for the visit after it.
    Devices without the graphics support for the map show the basic
    waterfront. Devices reporting 4 GB of memory or less start there too,
    and you can choose Lyon in **Place**.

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

    [Manage Parallel City places](cli.md#manage-parallel-city-places) has the
    commands, also for a computer that cannot reach GitHub. You can also
    [build a 3D model from your photos](cli.md#build-3d-models-of-places-from-your-photos).
    QuoteMem encrypts each photo's GPS data but keeps the chosen position
    readable. To remove the photos with a model, select **Also delete the
    uploaded photos**.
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

  Parallel City shows a child when your words give an age still under
  thirteen. It counts from the date you gave, so "Kim turned seven on
  May 5, 1999" describes an adult today. For a current age it counts
  from the day you said it. A past age without a clear date, such as
  "when he was seven", gives no age for today. "My daughter"
  alone gives no age. You can choose a girl or a boy on a person's
  card even without an age. Children appear only as people in memories,
  safe from traffic. **You**, passing pedestrians and drivers are adults.

  In Cloud Isles, Pixel and Parallel City, pick a picture or use the **Figure**
  arrows on a person's card. Parallel City has fourteen adults and four children.
  It gives each adult a different face while a suitable one is free.
  Passers-by favour faces you don't see among the people nearby. **Automatic** clears that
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
  screen 1160 px wide or narrower, on its own row above them, except on a
  wide phone held sideways). It remembers
  the choice in this browser and reloads the page. `#skin=isles`, `#skin=real`,
  `#skin=comic`, `#skin=pixel` or `#skin=cosmos` in the address picks one
  for that load and remembers it too; `#twos=0` keeps the Comic and Pixel
  looks' motion smooth (Cloud Isles always moves smoothly). When the system
  asks for reduced motion, no look steps, the islands' life holds still and
  Comic does not shift its print. The files of the Cloud Isles, Parallel City,
  Comic and Pixel looks are loaded only while they are on.

  The 3D views aim to stay cool and quiet. They draw up to 60 frames a
  second while you move and about 30 when only the scene or the clock
  moves. In Free walk, automatic quality can settle at 40 or 48 frames
  a second on fast displays while you hold a control steady. Steering or
  dragging brings the rate back up. With reduced motion, a still scene
  refreshes about once a second.
  A hidden tab stops drawing. After four seconds out of focus or about
  half a minute without input or playback, the view holds its last picture.
  Return to the window, move the pointer, tap or press a key to wake it.

  Parallel City uses fewer pixels while you move on a dense screen. It
  restores detail when you stop. The cards stay sharp. Automatic quality
  (`#q=auto`) adjusts to your computer. For a fixed level of detail use
  `#q=low`, `#q=medium` or `#q=high` in the address. All levels pause
  the same way.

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
- **At 760 px wide or narrower**, one pane shows at a time:
  the Line · System map tabs switch them (← and → on the tabs too), and
  the magnifier holds two stops.
- **Its own look.** The Transit map is always flat, has no look switch
  and follows the console's light or dark theme.

### Name your tool

Any program can use the service, and the console shows it under its own name.
Nothing has to be registered. Send the name, and the version if you like, in the
header `x-quotemem-client` with every request:

```bash
curl -s http://127.0.0.1:28765/memory/add \
  -H "Authorization: Bearer $(cat "$TOKEN_FILE")" \
  -H "Content-Type: application/json" \
  -H "x-quotemem-client: my-harness/1.4.0" \
  -d '{"user_id": "u1", "session_id": "my-harness:chat-7", "request_id": "r1",
       "messages": [{"role": "user", "content": "I moved to Lisbon last spring."}]}'
```

The **Agents** and **Activity** pages then show `my-harness`, a memory this Add
saved reads "Saved by my-harness 1.4.0", and `quotemem memories` prints
`saved by my-harness 1.4.0`.

- A name has 1 to 48 characters: lower-case letters and digits of any script,
  and `. _ : -`. It begins and ends with a letter or a digit. A name written
  otherwise is made plain: `My Harness` is shown as `my-harness`. A longer name
  ends before the word that would cross the limit.
- A header holds plain ASCII text. Percent-encode a name with other letters, as
  `encodeURIComponent` does: `Caf%C3%A9%20Helper` is shown as `café-helper`.
- A version has 1 to 32 letters, digits and `. _ + -`; any other is left out.
- A program that connects through the QuoteMem MCP server needs no header. The
  server sends the name its client gives in `initialize`, shown as
  `my-harness · MCP`.
- A plugin built on `integrations/core` gives its name to `resolveSettings`
  ([README](../integrations/core/README.md#settings)).
- Without the header, the service takes the first product of the `User-Agent`,
  so a script may show as `python-httpx` or `curl`, and a Node program that calls
  `fetch` as `node`. Node's `http.request` sends no `User-Agent`. A browser's
  `Mozilla/5.0` names no tool, and neither does the `session_id`. A request with
  nothing else is an **Unknown tool**.
- `console`, `quotemem-diary` and names that begin with `import:` belong to the
  service. From outside they count as no name.

A tool chooses its name, and the service does not verify it. A name can hold
words that a user forgot, or privacy data that a user wrote while the service
kept it and that it now hides. Such a tool is shown as **Another tool**.

- After a forget, the name is also taken out of the service's own files. The
  Agents and Activity pages show the tools of all users, so there a word that one
  user forgot hides the name for everyone.
- With the privacy setting off, a memory's tool is hidden as the memories are:
  the record of who saved it stays in the data folder until a forget
  ([Privacy data](configuration.md#privacy-data)).
- While the service cannot check a name, for example while a forget runs, it
  also shows **Another tool**.

A name in which the service recognizes a secret, an email address or a phone
number ([what it recognizes](configuration.md#off-recognized-privacy-data-is-not-stored-the-default))
is never read as a name. A bare run of digits, as in `bot-5551234567`, is not a
phone number.

### Which tool saved a memory

Each memory in the console, in `POST /memory/list` and in `quotemem memories`
carries a `source` field. When the source is known, it names the tool whose Add
saved it, for example
`{"client": "claude-code", "version": "<version>", "at_ms": 1764600000000,
"action": "added"}`.

- `client` and `version` name the tool the Add came from (`claude-code`,
  `mcp:cursor`, `quotemem-cli`, `console`, `my-harness`, ...;
  [Name your tool](#name-your-tool)). An Add that says nothing of its tool is
  `"client": "unknown"`, which `quotemem memories` shows as "an unknown tool".
  A tool whose name is hidden is `"client": "other"`, "another tool".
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
the tool's name and version, the time and the action, and, for an Add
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
console and `npx quotemem doctor` show the path and the command to delete the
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

On the computer running QuoteMem, you can also open **You**, a person or a
pet in **Memory web** and choose **Upload** beside **Photo**. Check the
preview and the permission boxes, or choose **Cancel**. The same photo
appears in the table and on the card. Open a card to show its portrait
beside that figure's name for this visit. **Replace** and **Remove** update
both places. The **Figure** arrows still choose the drawn character.
For a place, use [place models](cli.md#build-3d-models-of-places-from-your-photos).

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

The cloud copy carries only photos checked against the copied store's
forgets and changes. QuoteMem keeps the version checked just before it
copies the album so that a later save can proceed. If the links change
again before the copy has a matching version, a photo may have to wait
for the next copy. Removing or replacing a photo, or a
photo deleted after a forget, counts as a deletion: the next copy replaces the
copy in the folder, as after a forget, and older copies are purged.

### The shop

A shop in Parallel City lays out 24 pieces. `POST /console/api/shop` with
`user_id` answers `pieces`, `picks`, `people`, `ready`, and, when a chat model
is configured, `model`. Three fields are optional: `for`, an entity id or
`user`, asks for that one person alone, at most 4 picks held to the same
standard; `picks: false` asks for the pieces only; `check: true` asks the
configured chat model to look over the candidate picks. A paired phone may ask
it too.

- `pieces`: the `id`, `form`, `wearer`, `name` and `line` of each piece, in
  English and Chinese.
- `picks`: at most 12, best first, often none. Each names a `piece`, whom it is
  `for` (an entity of the [memory graph](#memory-graph), `user` for the user), at
  most three `memories` by id, a `score`, and near a birthday or an anniversary
  `occasion` with its `memory` and the `days` until it.
- `people`: the `id` of each person and pet the memories know, and the `days`
  until a birthday they tell of. The nearest birthday comes first.
- `ready`: `checked` when the chat model looked over the picks, `meaning` for
  the local vector match alone, or `off` when `picks` is `false` or the memories
  could not be read. When `ready` is `off`, the shop shows its pieces and claims
  nothing.
- `model`: the label of the configured chat model when one is available (omitted
  when no chat provider is set up, such as demo mode without a chat key).

The answer holds no word of a memory. The page finds the memories by id among
those it already shows.

A pick needs a current memory that wants or needs something close to a piece. A
memory that refuses it (a dislike, an allergy, "already has one") takes the
piece from everybody it is about. Something several people did together is only a
further reason for a piece that one of them has a reason of their own for.
Sensitive, forgotten and withheld memories are never named. The strict local
match uses the stored vectors and the relevance of Search, with no list of
words. When in doubt the shop stays silent.

With a chat model set up, the page recommends nothing before that model has
looked. It sends `check: true` only when the visitor steps inside the shop —
never when walking past, looking through the window, opening the page, or when
**Use my memories** is off. When the check fails, the strict match is shown. With `check: true`
and a configured chat model, `shop.candidates` attaches up to 12 other automatic
memories per person nearest to the piece or to a cancelling fact. Only projected
automatic memory statements leave (never quotes, and never memories that are not
automatic, which still silence locally), through the memory assistant's routed
client, spend cap, secret and PII placeholders, provider egress guard,
`provider_read` projection, and forget-mark check before and after the call (one
send, no retry, no fallback model, within 20 s). The model can only drop
candidates; any timeout, error, unreadable JSON, or changed forget mark falls
back to the strict local answer without error. Verdicts stay in memory only
while the service runs, bounded and cleared when the privacy epoch advances.

Only the shop's own texts go to the embedding provider, once while the service
runs. The release holds their vectors for the default local model, so demo mode
and a store that uses this model ask nothing for embeddings.

### Memory graph

`POST /memory/graph` and `POST /memory/graph/mark` are the console's reads
for Memory universe, Memory web and Transit map. They are documented because any
holder of the service token can call them, as with `/memory/list`, but their
shape serves the console: it is schema 1 and may change.

- `/memory/graph` takes `{"schema_version": 1, "user_id"}`, with optional
  `limit` (1 to 5,000, the default) and `before_ms` (only memories told
  before that time, in Unix milliseconds). It reads the user's
  memories at one moment, with the same status and forget rules as
  `/memory/list`, and answers `now_ms`, `forget_mark`, `pending_forget`,
  `truncated`, `scope_seq`, the `counts` of each status, `forgotten`, `memories` and
  `entities`. Its text is masked as the list's is: kept secrets while they
  are hidden, and a forgotten value whose sweep has not finished, show as
  `[redacted credential]`.
- Each memory carries its `statement`, `status`, `kind`, its delivered
  `quotes` (who said each, when, its text and which message it quotes), when
  it was told (`told_at_ms`, the earliest said time of those quotes, else
  when the first of them was received, with `told_basis`), whom it is about in
  the order `/memory/list` gives its `subjects` (`entity_id`, then
  `about_entity_ids`), its `supersedes` links, and, for a memory that is no
  longer current, when its status began as far as the store can tell
  (`status_since_ms`, with `status_basis` `ended`, `replaced` or `unknown`). It
  carries no `source`.
- Each entity carries its `entity_type` (`user`, `person`, `pet`, `project`,
  `place`, `organization`, `group`, `activity`, `object`, `event`, or
  `other`) and the `names` the returned memories give it, so a name leaves
  with the memory that gave it. Each name has a `kind`: `name`, `alias`,
  `former` or `descriptive`. A descriptive name labels a subject no naming
  fact names, with the phrase its memories use ("the boys"); "the user's X" is
  sent as "my X". So every subject an Add makes has a name to show.
- To [merge or split people](cli.md#correct-who-a-memory-is-about), the
  console needs a complete graph at the present time with no pending forget.
  It sends `user_id`, a new `request_id`, the card's `entity_id`, the graph's
  `scope_seq` and `op` to `POST /console/api/people`. Reload a stale graph
  before trying again.
  - `merge` takes the other person's `other_id`.
  - `part` takes `memory_ids` and a `name_span` with `memory_id`, `start`
    and `end`. Count Unicode code points in the selected statement from
    zero, excluding `end`. The name must also appear in its quote.
  - `undo` takes no selection. The card's `undo` field identifies the last
    merge or split it can offer to reverse. The Writer checks again when
    you confirm.
- The graph keeps the newest memories, by when they were told, up to `limit` and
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
  `{"schema_version": 1, "mark", "pending_forget"}`. `mark` is a short digest
  that every forget of the user changes when it is accepted (before it runs),
  released, expired or committed, and so does every erasure, turning the
  switch that hides kept secrets and restarting the service (null when the
  store has no scope for the user). The graph carries the same value in
  `forget_mark`, so a page that holds a graph, or an assistant transcript
  made under it, can tell when to drop it. `pending_forget` says, as in
  `/memory/list`, whether an accepted forget is still running; in the graph's
  answer, whether one was when the graph was built. The mark's answer says so
  while the user is being deleted too.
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
  pieces like a message's), the time of its first and last shown message (with
  `time_basis` `said`, or `received` when no shown message says when it was said),
  how many messages it holds, the memories quoting it (`memory_ids`, the same memories
  `/memory/list` shows) and the `tools` that saved those memories or that it was
  imported from, by the names
  they are shown under ([Name your tool](#name-your-tool)). Newest first; a
  conversation that shows no message is not listed. While a forget of the user is
  accepted and not yet erased, every message is withheld and the answer says so
  (`pending_forget` true), so the console does not present the history as empty.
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
  the rest shows again. A message still being indexed has `state` `processing`
  and no text (while a forget holds any part of it, `withheld`, without its role
  or times); one with nothing left to show is `withheld`. A deleted message, or
  one erased with its user, is not listed at all.
- The text can be searchable before the service has read it for memories. A shown
  user message can carry `add_state` — `reading`, `waiting` (with a `waiting_reason`,
  retried automatically), `held` (an open decision in **Memories**) or `completed`.
  Only after completion does an empty list of quotes mean **No memory**. A masked
  message gives no progress details. A link to a decision only appears where the
  list of held items already identifies that message.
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
  two quotes, also after `quotemem rebuild`.
- A change of the [privacy setting](configuration.md#privacy-data) between the
  two copies does not make them two when their turn ids match, or when the
  second one arrives while the setting is `off`. While it is `keep`, copies
  without turn ids must have the same words, so two passwords told by two tools
  are both saved.

A message already saved is left out of the Add. If another request is still
saving a matching message, the service answers 429 `delivery_busy`. Retry
the whole Add with the same request id. When every message was saved
before, the Add answers 200 with all counts 0 and stores nothing. The `agent`
object of the answer counts the messages left out in `already_saved`. A resend
with the same request id reads the result of the original Add. Later
forgets, erasure and privacy settings can change what you see.

The service records this in `<data-dir>/console/utterances.sqlite3` (mode 600).
It holds user ids, times and keyed hashes, never a message, a session id, a turn
id or a tool's name. Erasing a user drops that user's rows, and nothing saved before
an erasure counts as saved after it.

## Report a problem

The service keeps a log of what it did and what failed in `<data-dir>/log/`,
for 30 days and at most 20 MiB. It holds times, tools, numbers, error codes and
places in the program. The program cannot write a text into it, so it holds no
memory, message, question, name, address, key or path. A tool or a model that
QuoteMem does not know is `other` with a number.

1. In the console, open **Settings** and click **Save a report file**, or run
   `npx quotemem report`. The command works when the service does not start,
   too. It writes `quotemem-report-<date>.txt`, readable by you alone, into the
   current folder; `--out` names another file, and `--data-dir` another data folder.
   When a turn of a chat was not saved, use the command: its file also has the
   lines of the plugins' own logs. When a log is busy, the plugin can hold
   up to 16 lines in memory and retry on the next write to that log or at
   exit. Further lines can be lost, as can lines still waiting at exit.
   If the service cannot write its logs, as on a full disk, use the page
   of the running service. It keeps the first 200
   entries in memory for each log, with room for 50 more faults. The report
   tells you if entries were lost. Save it before stopping the service.
2. Read the file. QuoteMem sends nothing by itself.
3. Attach it to an [issue](https://github.com/QuoteMem/QuoteMem/issues) and
   say what you did and what you saw. An issue on GitHub is public.

An error message in the console or from a tool has a code of ten
letters, such as `kqmzrtpwxb`. The line of that request in the log has the same
code, so copy it into the issue. When a background task fails, the report
also includes the request that started it if the log still has it and it fits.
For repeated faults grouped into one line, this is the request on that line.

An empty log can mean that the first start failed before logging began.
Check the terminal or the launcher's message and make sure `--data-dir`
names the folder you started with. Keep private details out of public issues.

When the service does not start because of a setting, `npx quotemem doctor` and
`npx quotemem status` name the setting, what it takes and the file to correct
([Settings](configuration.md#settings)).

In the console, **Activity** lists the last 50 faults of the log under **Recent
faults**. Each row gives the time, task, tool, reason and code. **Report it**
leads to the button that saves the report file. The list includes earlier
starts that failed or had to wait for a model provider. The page tells you
if it cannot read the log. A repeated fault has ten rows and one more that
counts earlier occurrences. A caller giving up alone does not count as a fault.

The row keeps the fault and notes if the provider checks later passed
during the same start. It can also tell you if the same model later answered
the same kind of call in that request. A model answer alone does not mean
the whole request succeeded.

`GET /console/api/faults` returns `faults` as `null` if the log cannot be read.
Otherwise each entry has `id`, `at_ms`, `times`, `work`, `tool` and `reasons`.
When the log confirms a later success, a single fault can also have `later`
set to `providers_ready` or `model_answered`.

If the command does not start either, attach the newest file in the log folder
whose name is a date, such as `2026-12-23.jsonl`. Do not send a `crash-….txt`
from there, nor `service.log` or `launch.log`: they can hold paths with your
account name.

Report a security problem in private, as
[SECURITY.md](https://github.com/QuoteMem/QuoteMem/blob/main/SECURITY.md) says.

## Import past conversations

The plugins save the turns that happen after QuoteMem is installed. To bring in the
conversations a tool kept before, import them:

```bash
quotemem import claude-code            # the last 30 days, with a preview
quotemem import codex --range 90d      # the last 90 days
quotemem import cursor --since 2026-09-01 --until 2026-10-31
quotemem import claude-code --range all --dry-run    # the preview only
quotemem import claude-code --range new              # check for new turns
quotemem import status                 # every tool's imports and jobs
quotemem import pause JOB_ID
quotemem import resume JOB_ID
quotemem import cancel JOB_ID
```

For pause, resume or cancel, replace `JOB_ID` with the id from `quotemem import status`.

If you started the Python service with `--data-dir`, use that same
option and path for these commands. For example, after
`quotemem serve --data-dir "NEW"`, run
`quotemem import claude-code --data-dir "NEW"` in a second terminal.
Replace `NEW` with the full path in both commands.

For tool history, the service reads Claude Code (`~/.claude/projects`, or
`$CLAUDE_CONFIG_DIR/projects`), Codex
(`~/.codex/sessions`, or `$CODEX_HOME/sessions`) and Cursor
(`~/.cursor/projects/*/agent-transcripts`). The service reads only these folders of the user it
runs as. Compressed Codex sessions (`.jsonl.zst`) are read when the `zstandard` package is
installed, or on Python 3.14; otherwise the preview counts them as not read.

For [a chat file of your own](chat-file.md), choose **Import chats** on
the Memories page or run `quotemem import chats.json`. The command defaults
to 30 days back from the newest message. If any conversation is undated and
you give no `--day` or range, it defaults to the whole file. Chats between
people go only into a dataset, in groups of up to 30 messages or 12,000
characters per Add, with `source_metadata_version` set to 1. Other people
speak as `assistant` with a name and a
participant ID. Your messages are attributed so a request to a friend cannot erase a memory.

- **Preview first.** The preview lists the sessions and turns the import would send, the turns
  it skips and why (commands, acknowledgements, turns the plugin already saved, turns imported
  before, a turn still in progress), the projects, how many messages had secrets redacted, and an
  estimate of the model calls, tokens, cost and time. The estimate counts about three chat calls
  per Add. Once the service has measurements for at least 20 imported Adds
  with this chat model, it uses those averages. The cost uses the
  [prices](configuration.md#caps-and-prices) of the models in use; without them no cost is
  shown. The service sends no chats to the models until you confirm in the
  console, answer `y` or give `--yes`. A preview expires after 30 minutes.
- **Choose what goes in.** `--project PATH` imports only that project folder (for Cursor, the
  folder name under `~/.cursor/projects`), and
  `--exclude-project PATH` and `--exclude-session ID` leave some out.
  In the console, tool history goes to the main user even if you are looking
  at a dataset. Check the destination in the preview. In the terminal,
  `--user` names a dataset, or with several users another user
  ([Which user](#which-user)). The preview names the user, and the import
  reaches that user or nobody: should the service come back with another main user before it
  ends, it stops, the console and `quotemem import status` say why, and that user can preview
  an import of their own. The project is kept only to choose what to import.
- **Tool history.** Each turn is sent as the plugins send a live one: the same skipped
  commands and acknowledgements, secrets redacted unless the service keeps them, long messages
  cut at 12,000 characters, the original dates and your UTC offset. Turns go in Adds of up to
  three, through extraction and review like any other Add, named `import:<tool>` among the tools
  that saved a memory.
- **In the background.** Closing the terminal or console leaves the import
  running. `--follow` prints progress and exits with code 1 if the job is
  cancelled, fails or has failed Adds. While an import is running or paused,
  another for the same source and user gets `import_busy`. The service sends
  one Add at a time. During live saves it checks every half second and
  counts five seconds of idle samples across the gaps between saves.
  If saves keep arriving, the import gets a chance to send one Add after
  a minute. With a daily cap set, it stops once
  half of the day's chat calls or budget is used, until the next day or a higher cap. It resumes
  after a restart, and pause and resume take effect after the Add in flight. A cancelled import
  still reads back the Add it had sent, so its turns are known stored.
  Once the service confirms a save, the import counts the memories still
  visible in its result. If the service is busy or a forget temporarily
  hides the counts, the import checks the result for up to a minute.
  It never resends messages to get that count. If the result stays
  unavailable, the totals show only the turns.
- **Repeated imports of tool history.** Each Add's request id comes from the
  tool's own session and turn ids. The service checks which turns were
  imported and which the store holds, even after a rebuild. It skips
  matching turns, including those in resumed or forked sessions.
  Turns a plugin saved are left to it: in a session the store already
  holds, the turns from its first saved message on, and anywhere, the turns from the time that
  tool's plugin first saved something for the same user. What it saves for you is no reason to
  leave a turn out of a [dataset](#datasets). `--range new` starts a day before the
  last completed import's end, or 30 days back on the first import. It only
  applies to tool history. Changing the privacy setting after a preview
  requires a new preview.
- **The agent's replies.** They are saved beside your words. The console's preview has a tick to
  leave them out; the command follows the plugins' `QUOTEMEM_CAPTURE_ASSISTANT`.
- **After a forget.** Imported messages keep their original dates. QuoteMem
  usually blocks repeats of forgotten facts in the same store. A fact can
  still come back in other words, especially in another language. Exclude
  sessions you do not want to import and check Search after import.
- **After a user was erased.** Erasing a user ends their imports and what the service kept
  about them. The same conversations can then be imported again, with the turns the plugin had
  saved before; nothing comes back until you confirm an import. While the user is being erased
  a preview is refused, and one made before has to be made again. What that user had forgotten
  one by one before is no longer known, so such an import can bring it back too.
- **When a tool is connected.** For Claude Code, Codex and Cursor,
  `npx quotemem install <tool> --write` asks once how much history to
  import. Choose the last 30 days (the default), the last 90 days, a date range,
  everything or none. For a chosen range, review the preview and confirm.
  Without a terminal or with `--yes`, use `--import-history` for 30 days,
  `--import-history=3m`, `=all` or `=2026-09-01..2026-10-31` for another
  range. Omitting the flag skips the import in these cases.
- **In the console.** Press **Import chats** on the Memories page, next to **Add memory**. An
  empty Memories page and the dialog **Add memory** lead there too, and the Overview and Settings
  show the same. First stands **From a file**: choose the files or drop them, or read
  [In the console](chat-file.md#in-the-console). Then comes each tool found on this computer with
  its own range (for a tool imported before, "only what is new since then" first). Each has the
  preview, an import button, the progress with pause, resume and cancel, and the report at the
  end: turns stored and skipped, memories created, and the model calls made. The page of a
  paired phone has no import.

## Cloud copy

The service can keep an end-to-end encrypted copy of its store in a folder you
choose: an external disk, a network drive, or a folder a cloud drive syncs
(iCloud Drive, OneDrive, Dropbox). The store on this computer stays the only
one that writes and the only one that calls your models. The folder holds
encrypted data and metadata. Keep your 24 recovery words to open the copy
on a new computer. Set it up with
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
`--no-continue`, the server removes the old device when it accepts the
takeover. It cannot remove files that device already saved. If the reply is
lost, QuoteMem checks that the new device can read the same copy. If the
server stays out of reach, the old device may already have lost access.
Run the restore again once the connection returns.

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
even while paused. The browser view hides recognized privacy data even
when the service keeps it. The list must fit in 6 MiB. You can search
memories and quotes, see dates, the source
client and version counts. The view stays fixed for up to one hour. Sign out
when done. A new encryption epoch or device takeover ends access on the next
check. Anyone with the open page can save what it shows. Only approve a
server you trust to deliver the reader code.

What a copy holds: the two store databases (`memory.db`, `hb-system.db`), when
present the secrets registry (`secret-values.sqlite`), the memory sources
(`sources.sqlite3`) and the portraits and memory photos (`photos.sqlite3`), the
small files the store needs to open (`workspace.json`, `tenant.key`,
`agent.json`, and when present `journal.key`, `kept-secrets.json`,
`compacted.json` and `calibration.json`), and the main user of a one-user
service. It never
holds the service token, the spend record, the caps and models chosen in the
console with their keys (`settings.json`), the address record, the console's
client records, the list of past imports, the phones, the places and their 3D
models, the cloud copy's own keys and settings, lock files, boot
proofs, write-ahead logs, or files HeavenBase recreates. On the computer a copy
is restored to, the models, the caps and the icon follow what the service is
started with there.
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
the console language. Stop QuoteMem, run `npx quotemem doctor --compact` (or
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

**Forgetting reaches the copy.** A forget, an erase, a user's deletion or
[a removal of kept privacy data](configuration.md#remove-for-good-what-was-kept)
replaces the copy at once, in every frequency, manual included: a new copy
under a new key, then every older copy is deleted from the folder, with its
key. The console and `quotemem cloud status` keep a receipt of each
replacement. It lists the users and the times of replacement and deletion.
Erasing a user removes their name from past and pending receipts.
While the folder is unavailable (a disk unplugged), the replacement waits and the
status says that the folder still holds what you forgot; it runs first when the
folder returns. While copying is paused, a forget deletes the copy and nothing
is uploaded; resuming makes a new copy. A forget whose cleanup has not
finished after an hour deletes the older copy first and makes the new one
once it is finished. No copy is begun while a removal writes. A forget
leaves in place the model records that a memory still waiting for review
needs; when a later Add settles that memory, the cleanup deletes them and
the copy is replaced again in the same way.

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
`--no-continue`. The restore names the main user of the copy and keeps it in
`<data-dir>/main-user`: give the same name when setup asks for one. For a copy
of a service that keeps [several users](#several-users) apart, it says to start
the new service in multi-user mode too. A restore that was cut off leaves a
folder that no service opens; run the same command again. While one restore
still runs, a second one into the same folder is refused.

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
  at once. The certificates and counters limit the damage. A QuoteMem server
  takes one change at a time, so it has no such gap.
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

Web sign-in needs a console session. The console sends
`POST /console/api/cloud/web/pending` to list requests and uses
`POST /console/api/cloud/web/approve` to approve one.

Request approval with `{"action": "<action>", "request": { ... }}`. Setup
takes a folder `path` or a server `invite` and optional `mode`. For
`web/approve`, the console supplies the pending request's `session` and
`public` fields and the selected `user_id`. Turn-off takes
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
