# QuoteMem adapter core

Shared code for every QuoteMem host adapter: DeepSeek Harness (DSH) today,
and hook-based agents such as Claude Code and Codex. It makes memory work
without the user noticing:

- **Silent capture.** The conversation is saved every few user turns.
- **Silent recall.** When the user asks about the past or about themselves,
  the relevant memories are inserted into the model's context. For a user
  with no forget on record, so is what they said in the last minutes that
  the service cannot search yet.
- **Silent forget.** The service reads the request. The model gets a note
  with the result or a question for the user.

These are zero-dependency ES modules for Node 20.3 or later. Nothing here
throws into the host: when something fails, the turn goes on without memory
and one warning is logged.

This folder is the source of truth. The npm package imports it as
`quotemem/core`, and the DSH plugin imports it directly. Some hosts install
only one adapter folder (a Claude Code or Codex plugin cache, a Gemini CLI
extension, an OpenClaw or OpenCode plugin folder), so those adapters ship a
byte-identical copy in their own `core/` folder. The hook runner in
`integrations/hooks` has one too, because it is copied into the Gemini CLI
and OpenClaw bundles.

```console
node integrations/core/sync.mjs           # write the copies (targets in sync.mjs)
node integrations/core/sync.mjs --check   # fail when a copy differs
node --test integrations/core/test/*.test.mjs   # the core tests (the shell expands the glob)
npm test                                       # every adapter's tests, from the package root
```

Edit only `integrations/core/`, then sync. `node integrations/check_package.mjs`
checks every copy, the MCP server copies and the package manifest.

## The memory service on this computer

Run `npx quotemem setup` once. It saves model settings in
`~/.quotemem/service.env` (mode 600). The `default` preset uses
`deepseek-v4.1-flash-1017` with thinking at high effort and
`qwen3.7-text-embedding` through Model Studio with one key. `fast` turns
thinking off. `local` pairs fast chat with local embeddings. `custom`
takes OpenAI-compatible endpoints. The file's settings override the preset.

Setup also asks for the review (`QUOTEMEM_REVIEW`). Choose `fast`,
`standard` (the default) or `full`. To change it for an existing store,
use [rebuild](https://github.com/QuoteMem/QuoteMem/blob/main/docs/architecture.md#export-rebuild-and-deleting-a-user)
with a new data folder and the new `--review` setting.

On the computer running the service, `npx quotemem open` opens the console.
In the **Memory web**, merge cards for the same person or split a card
that mixes up two people.
In **Parallel City**, walk or drive with touch controls, jump onto a car
and see cars push each other in a collision.
To [move the data folder](https://github.com/QuoteMem/QuoteMem/blob/main/docs/service.md#move-a-data-folder),
quit your agents and stop the service first.

`autostart.mjs` starts the service when a request to a loopback service URL
(`QUOTEMEM_URL` unset, or `localhost`, `127.0.0.1`, `[::1]`) finds nothing
listening:

- `http.mjs` calls `ensureService` on a refused connection. It uses the
  matching desktop app's Python when available. Otherwise it runs
  `uvx --from quotemem==<release> quotemem serve` (with the `tray` extra
  when needed). The service runs separately from the hook. It reads model
  and data folder settings from `service.env` and inherits only basic
  settings such as paths, locale, proxies and `UV_*`. Output goes to
  `~/.quotemem/service.log` (moved to `service.log.1` at each start, cut
  when it passes 4 MiB; what the service did and what failed is in the log in
  its data folder, and `quotemem report` makes a file of that to send).
  `QUOTEMEM_SETTINGS_FILE` tells the service the path of `service.env`, the
  names of the lines it gave and the numbers of the lines that are no
  `NAME=value`, never a value, so the service can say where a wrong value
  stands. When it ends with a reason, `startFailure` reads that from the end
  of `service.log` until `service.env` is changed: the hooks' note, the MCP
  server, the commands and the setup page pass it on. The
  request itself still fails, so recall is skipped with the usual note and
  captures stay in the disk queue; later requests find the service. A start in progress does not open the recall breaker.
- When the service refuses the folder with `schema_mismatch`, plugins show
  the reason and stop trying to restart it. After a change to the database,
  settings or release, they can start it again. A manual start also retries.
  Pending saves and forget requests wait for their original store.
  [Starting fresh](https://github.com/QuoteMem/QuoteMem/blob/main/docs/service.md#start-fresh)
  does not send them to the new store, even at the same path. Plugins keep
  a hash of the database ID for each queue under
  `~/.local/state/quotemem/queues/`. These files contain no messages.
  A verified move keeps the same queue. Reopen your agent after changing
  stores. A hook still running for the old store holds back its requests,
  even if the new store uses the same token.
- One instance only, across every tool and process: the starter takes
  `~/.quotemem/service.lock` exclusively and records the service's pid and
  start time. The lock file is written beside its place and linked into it
  whole, so on a file system with hard links (every common local one) it
  never exists without its record; elsewhere it is created in place, and one
  left empty is taken as stale after a few seconds. A lock whose process is
  gone is stale; a recorded process that is no longer the service (a reused
  pid) is stale too (on Windows a
  detached background check finds that, so no hook waits for PowerShell).
  The host name is not compared, only the boot time and pid. A start whose
  process died within a minute is not repeated before that minute passes.
  The lock serves every port: a tool whose `QUOTEMEM_URL` names another
  port than the running instance gets one note to use the same URL
  everywhere.
- Without a URL override, npm client commands using the main folder's own
  credential can also find it on a custom port. The listener must prove
  that it holds the nonce in that folder's service record. A second data
  folder needs its own credential if its token comes from `service.env`.
- No token needs configuring: `resolveSettings` reads the service's own
  `<data-dir>/token` (data folder from `QUOTEMEM_DATA_DIR` or `XDG_DATA_HOME`
  in `service.env`, else `~/.local/share/quotemem`, as the started service
  decides it), and before the first
  start, a set-up service counts as configured; the token is read once the
  service has created it.
- On Windows the queue, CLI and doctor use the names on disk for the parts
  of the data path that exist. A short name identifies the same folder.
  A different junction still identifies a separate store.
- Automatic startup needs a configured `service.env` and either the
  matching app or `uvx`. The first memory question that cannot be searched
  can carry a setup note. `QUOTEMEM_AUTOSTART=0` turns starting off.
  A non-loopback URL never starts anything.
- The service keeps running after the tools exit. `npx quotemem stop`
  stops the recorded service and its background senders and pauses
  automatic starts. Run `npx quotemem start` to resume.
- Before any request that carries the token to a service on this computer,
  `http.mjs` and the MCP server run `checkListener` (`listener.mjs`): the
  program on the port must prove it holds the token (`GET /agent/listener`);
  otherwise the request is not sent: `http.mjs` fails with `ELISTENER`, and
  the MCP server answers `unreachable`. A listener that cannot prove the token is never
  stopped by an update. The first prompt of a session (`listenerNote`, or
  the first memory question) gets one note saying what to do: `npx quotemem
  stop` for an instance service.lock records, else stop the service the user
  started (`olderState`). Queued batches and forgets refused this way keep
  their attempts, and the time they are held does not count toward their age
  (`heldMs`, at most a week).

## How an adapter uses it

Every adapter maps its host's events onto `HookMemory`. It keeps each
session's turns in a file, and a detached background flusher sends the
batches. So a hook returns in milliseconds, a batch survives the host quitting,
and one queue orders every batch and forget.

- **Short-lived hook processes** (each event starts a new process, as in
  Claude Code, Codex or Gemini CLI) call it from each hook.
- **Long-lived host processes** (the plugin lives as long as the session, as
  in DSH or OpenCode) keep one `HookMemory` and also queue what is left when
  the host shuts down. The DSH plugin (`integrations/dsh/automem.mjs`) and
  the OpenCode plugin are examples.

```js
import path from 'node:path';
import { HookMemory, fileSink, makeLog, resolveSettings } from './core/index.mjs';

const settings = resolveSettings({}, process.env, {
  defaultStateDir: path.join(dataDir, 'quotemem'),
  client: 'my-harness', version: '1.4.0', // how the memory console names this tool
});
if (settings.problem) process.exit(0); // automatic memory is off; stay silent
const log = makeLog(settings, fileSink(path.join(settings.stateDir, 'quotemem.log')));
const memory = new HookMemory({ settings, log, host: 'my-harness' });

// The user sent a message:
const { context } = await memory.prompt({ session, turn: promptId, text: prompt });
if (context) printAdditionalContext(context);   // the host's own output format

// The turn ended; text is the final assistant reply:
await memory.reply({ session, turn: promptId, text: lastAssistantMessage });

// The user interrupted the turn, or it failed:
await memory.reply({ session, turn: promptId, completed: false });

// The session ended:
await memory.end({ session });
```

A hook must never print anything except its host's output format. Log to a
file sink, as above.

### Tools in an embedded chat

With the npm package or desktop bundle, pass the same isolated environment
as the hooks and the chat ID to `hookToolServer(env, session)`. It returns
`{command, args, env}` for a stdio MCP client, or null in a copy without a
server. Use that environment alone. Keep the client for the chat so a
confirmation can reach its preview. Close it on a change of user, service
or chat. Register the results of `tools/list` only in eligible chats and
forward calls through `tools/call`. The server hides Add during automatic
capture. Keep the descriptions and require the user's consent to forget.

Leave `QUOTEMEM_FORGET` at `auto` for a receipt or question on the prompt
itself. Pass the whole context to the model even when it also contains a
recall, and send the answer through the same session. With `off`, a saved
turn can still cause a forget and a later receipt (see [Scope](#scope)).

For a localized viewer, `prompt()` can also return `receipts`, even alongside
a recall. Show each in order. Each has `status`, `earlier` (a previous request),
`memories` and `sentences` (counts removed). A `nothing` receipt can
include the service's `reason`, such as `held` when it could not isolate the
target. A failed job can report `delivery_busy`. Only `choose` includes `choices`,
the displayed `n`, `statement` and optional `takes` of each option. Keep these
in the same chat. Treat pending or unfamiliar outcomes as unconfirmed. Never
infer success from the counts alone or parse the model's instructions.

## What HookMemory does

**`prompt({session, turn, text, time})`** returns
`{context, kind}`, with `kind` one of `'recall'`, `'forget'`, `'unavailable'`,
`'waiting'`, `'setup'`, `'unkept'`, `'saving'` and null. A `notice` can also warn that the chat
still shows something the user asked to forget.

Pass any nonempty `context` to the model. On the first ordinary message eligible
for capture with the service available, the hook explains automatic saving
once. This alone gives `kind: 'saving'`. A retrieved memory still gives
`kind: 'recall'`. The reminder is due again after `compacted({session})`.

Set `mcpInstructions: true` on `HookMemory` when the model receives the
QuoteMem MCP server's instructions, as in the paired Claude Code, Codex,
DSH and OpenCode configurations. Tool definitions alone omit them.
Gemini CLI, OpenClaw and the shared hook runner (Cursor, Cline, goose and
Devin) leave the reminder to the hook. Their MCP launcher omits it, so it
only reaches chats the hook captures. A host without prompt context cannot
receive a hook reminder.

1. **Idle sweep.** Sessions idle for `QUOTEMEM_IDLE_FLUSH_MS` have their
   pending turns queued. A turn held open for its reply (`hold`) is saved
   after 3 minutes (`HELD_TURN_MS`), with the reply its transcript has by
   then, else with the user's words. Sessions untouched for a week are
   closed, their turns queued and their files removed. This also runs when
   the idle flush is off. With `idleWait` (below), the background flusher
   does the same once that time is over, with no later hook.
2. **A new session.** In a session's first 10 minutes (`NEW_SESSION_MS`),
   each prompt queues the pending turns of this user's other sessions in
   the state folder that have been idle a minute (`OTHER_IDLE_MS`): a chat
   closed without a session end, or left for this one. A chat still in use
   keeps its batch. On a host whose chats can close without a session end
   (`reliableEnd: false`: Cursor and Cline in the hook runner), the
   session's start and its first prompt also queue, at once, every other
   session of this host with no turn in flight (none open or running, other
   than one held for its reply after its end), a held turn with the reply
   its transcript has, else the user's words: a tab closed seconds before
   is found. A session with a turn in flight keeps its batch. The
   session's first prompt, when it asks about memory (the recall gate),
   waits for the batches queued for it (by its start or by itself) to be
   stored, not for other sessions' own batches. A batch the service saved
   is not waited for once 0.8 s (`SAVED_SEARCHABLE_MS`) have passed since
   its save and since the last store of this queue, with no earlier batch
   of the user in the queue: the service can search its words by then. The
   service completes a user's batches one at a time and starts on a saved
   batch once the one before it is stored, so a batch behind an earlier one
   is waited for until that one is stored and 0.8 s more, or until it is
   stored itself. A batch that leans on the assistant's words
   (`leansOnReplies`: a user message in it comes after an assistant line,
   or it does not begin its chat, and the service reads it with the chat's
   batch before it) is waited for until it is stored: its memory may hold
   what the assistant suggested and the user took. Only this queue is read,
   not batches sent from another device or state folder. For a user with no
   forget on record, the recall then also gives the user's own words that
   the service cannot search yet (see [Recent messages](#recent-messages)).
   A session whose lock another process holds (its start, queueing that
   session) is looked at after the others, whose batches are sent first, and its lock is waited
   for. All of it takes at most 3 s (`FIRST_PROMPT_WAIT_MS`) and stays
   within the recall deadline, which then gets what is left, at least 1 s.
   A prompt that searches nothing waits for nothing. A host's
   session-start hook queues them earlier, after its answer
   (`sessionStarted`). Within a session,
   turns still go in batches of `QUOTEMEM_CAPTURE_EVERY`; this costs at
   most one more Add for each other session with unsent turns, once per new
   session, and, where the end is reliable, none for chats in use (many
   workers running at once). A real service often needs longer than 3 s to
   extract a batch: the wait helps a fast store, and a later question finds
   the rest.
3. **Records the message** under the session lock.
   - A turn still open without a reply is closed first, keeping the user's
     words.
   - A second call with the same `turn` and text records nothing; a duplicate
     install of the same release of the hooks is harmless. Another text with
     the `turn` that still runs is one more message of that turn (Claude Code
     and Codex give it to what the user writes while the agent works).
   - A host with no turn ids (`turn: null`) gets a new turn number for every
     prompt. The same text again within 5 s counts as the same prompt.
4. **Forget request.** When the service reads the message as asking to forget something (see
   [Silent forget](#silent-forget)), what the user said before it is queued
   first, also from turns still in flight; then the forget runs and `context`
   is its note. A search can run alongside the read. Its results stay out of
   the note.
5. **Gated recall** otherwise:
   - The message is searched under `QUOTEMEM_RECALL_TIMEOUT_MS`.
   - Right after a forget the service rebuilds the user's search index for a
     second or two and answers `429 index_rebuilding`. The search is then
     sent again every 250 ms (sooner when Retry-After says so) while the
     deadline allows. No other answer is sent again, and the wait never
     opens the breaker.
   - While a forget of this user is still queued, the message waits for it
     up to 8 s (less within a shorter hook time limit) and gets no memory if
     it is still queued then. A forget queued more than 2 minutes ago (a
     busy service holds it behind earlier batches) is not waited for again,
     but holds recall back until it ends.
   - Repeat suppression is per session and kept in the session file, until
     `compacted`.
   - The circuit breaker is kept in `recall-breaker.json`. A refused
     connection, or two missed deadlines in a row, skips recall for a while
     (30 s, doubling up to 5 minutes). One slow search does not. The skip after
     a refused connection ends as soon as the queue reaches the service.
   - The block can include [recent messages](#recent-messages) the
     service cannot search yet.
   - A question about the user or the past whose search finds nothing, while
     something the user said in another chat is not stored yet, gets a short
     note that says so (`waitingNote`, `kind: 'waiting'`), so the model does
     not say that it was never told. The note gives none of the words, so it
     comes also where no recent message may be given. What waits is read
     before the search (`waitsElsewhere`): the batches in the queues of this
     computer's state folders and the turns their chats hold to send.
   - `context` is the recall block, a note, or null.

**`reply({session, turn, text, completed, wrote})`** closes the turn and keeps
the final reply when the turn completed. `wrote` is what the user wrote while
the turn ran, `[{text, time}]`, from a host that runs no prompt hook for it.
Every `QUOTEMEM_CAPTURE_EVERY` user turns it queues a batch and starts the
flusher; with `wrote` it does so at once, as only the service, when it stores
the batch, reads whether those words ask to forget something.

**`end({session})`** queues what is left and starts the flusher. The
session file stays: a resumed session (`codex exec resume`, `claude
--resume`) numbers its turns on and keeps its recall memory. A session file
untouched for a week is removed.

**`endSync({session})`** is `end` for a host process that is exiting. It is
synchronous, so it can run in an `exit` handler.

**`catchUp({session, file})`** saves the turns of a whole conversation
that no prompt hook recorded. Cursor's CLI in print mode runs no prompt or
stop hook; its `sessionEnd` names the chat's transcript, which holds every turn so far
(`readConversation` in `transcript.mjs` reads it). Call it before `end`,
with `completed` when the run ended completed; `begin({session, file})` at
the chat's start notes when it began and how much its transcript held then.
- Only what was added since the last call is read: a byte offset, with the
  line before it as a guard. A transcript rewritten or shortened since (a
  checkpoint restore) is read again whole; a turn saved before has the same
  id and body, so the service stores it once. When more than 32 MiB of new
  text waits, only its last 32 MiB are read, the turns before them are not
  saved, the place moves on, and the log says so.
- A turn is complete once a later user message, or (Cursor) its
  `{"type":"turn_ended"}` line, follows it, or, as the last turn of a run
  that ended completed, once it has a reply; another host's last turn once
  it has a reply. A turn not complete yet waits for the next call. A reply
  is the turn's last assistant text: the text before a tool call ("I'll
  look up…") is not it. A reply added to a turn after it was saved is not
  saved again: the first saved reply stands. Cursor rewrites the transcript
  each run with one `turn_ended` at the end, so the place sits after the
  last complete turn's last line, never after that marker.
- The new turns are matched, in order, with the user messages the prompt
  hooks recorded (the longest in-order match, `alignTurns`). A matched turn
  was saved by the hooks; the open one among them, which no stop hook
  closed, takes its reply from here. When prompt hooks ran but none of
  their messages is among the new turns, or their record is incomplete (a
  chat begun before it, or more than 512 prompts), none is saved, the
  record starts again, and the log says so: a turn is never saved twice.
- Every other turn is its own batch, with a request id from its place in
  the conversation and its words (`:x<n>-<n>:`, no message time; a turn the
  transcript gives no readable time carries none), so a turn sent again
  (after the session file was lost, say) has the same id and body. Each
  batch also knows when its turn was said at the earliest: after the
  previous call for text added since, after the chat began for text added
  after what the transcript held at `begin`, else not known.
- A forget request among them is read by the service when their batch is
  stored (its in-chat forget). A message that goes in no batch, as it is
  mostly a secret, is read by a job of its own in its place among them. The
  next prompt of this user reports what was forgotten.
- The place moves only after the batches are queued, so a failed queue
  write loses nothing.

**Late messages.** The adapter sends each pending batch with its original
dates. It never repeats a forget when an earlier batch arrives. Only the
service can decide whether a request applies to that batch. The plugin
records the time of the forget for recent-message recall.

**What a forget keeps on disk.** The sender encrypts the words in a
result it saves for a note. After the hook gives the note, the result
keeps a summary with counts. The sender also cuts unread results down
to summaries when it cleans up after a minute.

For a transcript or a late result it saves the summary straight away.
Cleanup drops encrypted memory names after a minute or when the note is read.
A closed question can still reach its chat. If a host fails to write the
note, the next prompt can report the outcome again.
One exception is a memory that still mentions a forgotten value
(`still_mentions`). Its words can wait encrypted for a later note.
If another forget removed something meanwhile, that note leaves them out.

A retry keeps the plan, ids and counts (`carryOnDisk`). The request
itself can include the statement to look for again.

**`sweep()`** queues what idle sessions left; `prompt` already calls it.

**`new HookMemory({..., idleWait: true})`** and **`armIdle()`** are for a
host whose plugin keeps no timer of its own (the hook runner, OpenClaw).
Call `armIdle()` after each hook's answer. When a session it wrote holds
turns that wait for the idle time, it starts the background flusher, unless
one already waits for this service and credential. That flusher sends the queue, then sleeps
until the oldest such chat's idle time is over (by the wall clock, at most a
minute per timer, so it acts within a minute of the computer waking). Then
it queues those turns exactly as `sweep()` does, and sends them. A turn
written meanwhile moves the time. The flusher checks each owner's current
idle settings when it wakes. It exits when no chats or retries are waiting.
An hour past the idle interval, it hands a busy chat to a new flusher
when it would next sleep. An active send can finish first. When a hook
starts a sender from a new installation, the old waiter leaves that
owner to it at the next wake. The queue still has one sender at a time.
Each installation waits once per service and credential in a state folder
for all its owners (each OpenClaw channel sender is one). It holds
`idle/<hash>.lock`, which the hook takes for it before the start, so hooks
at once start one. It saves each owner's chats with that owner's own
settings, read from `owners/<owner>/owner.json`, which only the hooks write
(the settings without the token, and a hash of the credential). A chat
using the store's own token follows that store through first startup and
token changes. An independent credential must still match. The settings
reach the flusher in its environment, the token too, never in its
arguments. A flusher started directly on Windows (below) only sends the
queue and exits: the next hook saves the idle chats.

**`sessionStarted({session})`** queues the unsent turns of this user's
other sessions idle a minute (with `reliableEnd: false`, also those of this
host between turns, at once) and starts the flusher; the new session's
first memory question waits for them (see `prompt`). The Cursor, Claude
Code and Codex adapters call it from their session-start hook.

**`compacted({session})`**: the host compacted the chat, so the memories
shown in it are gone and may be shown again. Claude Code and Codex say it
with a session start (`source: "compact"`), Gemini CLI with `PreCompress`,
Cursor with `preCompact`, Devin with `PostCompaction`,
OpenCode 1.x with `session.compacted`, OpenCode
2.x with `session.compaction.ended` and OpenClaw with `after_compaction`.
DSH listens for `agent/created` with source `compact` or `clear`. Without
a signal, the plugin waits `QUOTEMEM_RECALL_REPEAT_TURNS` user turns.

**`new HookMemory({..., overlap, reliableEnd})`**: `overlap: true` lets a
prompt leave a turn that still runs open (Cursor runs a follow-up while the
earlier turn works). `reliableEnd: false` is for a host whose chats can
close without a session end (a Cursor tab, a Cline task); the default
`true` keeps a new session from cutting the batches of chats in use.

**`new HookMemory({..., listFolder: true})`**: the first prompt of the
process lists the state folder in `~/.quotemem/folders` when it is not in
`~/.quotemem` (`listStateFolder`), so the plugins of the other agents on
this computer read its forgets (see [Recent messages](#recent-messages)).
Every adapter of this package sets it.

**`hold({session, turn, transcript, wrote})`** keeps a turn open for a reply that
has not come by its end (Cursor's stop and reply hooks run at the same
time, or OpenClaw may try a run again). `wrote` is as in `reply`.
`reply({..., exact: true})` completes the turn; else the next prompt, the
session end or the idle sweep after 3 minutes saves it, with the
transcript's reply when there is one.

## Rules every adapter keeps

**Messages that are captured.** Adapters save the user's own messages and
the final assistant reply. When the host identifies them, adapters skip
- tool calls and tool output;
- reasoning;
- harness or plugin context, including QuoteMem's own recall block and note;
- slash commands;
- acknowledgements such as "ok" and "thanks".

Short answers such as "no" are kept, together with the question they
answer when that question was not sent yet. Subagent sessions are skipped unless `QUOTEMEM_INCLUDE_SUBAGENTS` is
on; the adapter decides what counts as a subagent.

**Batches and identity.**
- `buildJobs` gives each batch a deterministic `request_id`: the session, the
  turn range and a content hash. A resend is then never stored twice.
- Session ids sent to the service are `<host>:<host session id>`.
- A batch cut early has fewer than `captureEvery` turns, as before a forget,
  at a session end, when another session starts, or after idle time. It
  holds only turns not sent before.
  The service reads the session's previous batch as context by itself, so
  no earlier turn is sent again; a turn sent twice would be stored twice.

### Privacy data

Before saving words, `HookMemory` asks the local service for its privacy
setting (`/agent/status`). If it gets no answer, it uses the last setting
it saw, or Off if it has never seen one. The hook lists its state
folder before the first request. Another plugin that hears Off can then
cancel a pending Keep response, even the first one in a new folder.

With privacy data off, `redactText` masks recognized values in captured turns.
It replaces passwords, keys and tokens, ID and card numbers with
`[redacted credential]`, email addresses with `[redacted email]` and phone
numbers with `[redacted phone]`, as the service does.

What counts is written once, in the service (`quotemem.core.privacy_rule` and
`privacy_words`). `privacy-forms.json` is that table as data, and `redact.mjs`
reads a text by it as the service does, so a text hidden here is the text the
service alone would have written. After a change of the table:

```bash
python -m quotemem.core.privacy_rule > integrations/core/privacy-forms.json
node integrations/core/sync.mjs
```

`tests/unit/test_privacy_rule.py` compares the file with the table and what both
languages find in the same texts. Without the file the core does not load, so
nothing is saved or sent. Each message is read alone: a label in one message
and its value in the next are found by the service only.

With privacy data off, a message that is mostly a secret is skipped for
capture. One that is only a contact keeps its marker.

A service on this computer gets the original recall query up to its length
limit. It also reads a message as typed for a forget (`typedRead`) so it
can find a value kept earlier. Above 4,000 UTF-16 code units, it gets
a shortened message with markers when privacy data is off.
A queued read seals the original when it needs it (`sealTyped`).

A service on this computer that keeps privacy data
(`QUOTEMEM_PRIVACY_DATA=keep`) marks its successful answers with
`x-quotemem-secrets: kept`. The plugin then keeps
`owners/<owner>/secrets.json` and, for that owner, stops redacting
(`redactFor`) what it captures, keeps, recalls and sends to forget, no longer
holds recent messages back for a credential, and sends
`x-quotemem-secrets: kept` with `x-quotemem-value-salt` on its requests. An
answer without the header cancels Keep requests already in flight,
including the first one from a new owner. It moves the
permission to a separate cleanup file. The plugin redacts new writes
immediately. It checks the other owners of this service on every Off
response. A busy file stays listed for another attempt, even if its writer
has yet to publish it. An earlier cleanup cannot clear a new request.

`writeWords` checks permission when saving sessions, replies, digests and
unsent jobs. `writeContext` also checks that the permission lists the
exact goose context path. If registration fails, the plugin masks private
values before writing to that path. A batch that may have reached the service stays as it was
sent until the service answers. After a forget, `maskForgotten` uses
`forgotten_value_digests` and `forgotten_value_windows` from the service
to mask matching values in the owner's session files and unsent jobs.

A service on another computer never turns redaction off. What goes to one, the
MCP server's requests and batches queued earlier too, is redacted as it leaves
(`leaving`: every string but ids and digests). The first time a plugin leaves something out for
such a service it tells the user why, once per service and user
(`captureNotice`).

### The recall gate

`isMemoryRelated` is a local keyword test in English and Chinese.

- **`questions` (the default).** A plain first-person statement
  ("I prefer Rust") searches only when the message also asks
  something. So do "remember that …", "I forgot my …" and a decision stated
  with its content ("we decided to use Postgres").
- Coding questions about "my bug" or "my config" do not search. Neither do
  "continue" or "resume" without a person ("continue from where the build
  failed"), or a Chinese time phrase without a person.
- **`broad`.** It also searches on such statements.

With `QUOTEMEM_RECALL=always`, the topic of the message does not matter.
The minimum score defaults to 0.3. Both modes skip slash commands and
messages shorter than `QUOTEMEM_RECALL_MIN_CHARS` (default 2). The query
uses up to `QUOTEMEM_QUERY_MAX_CHARS` characters (default 2,000).

### What the service returns

The agent service's `/memory/search` decides what
comes back; the plugin keeps its order.
- **Scores.** Each hit's score is a relevance in [0, 1): the query's cosine
  with the text, joined with the share of the query's words it holds. It is
  not scaled to the best hit.
- **Floor.** No hit scored below 0.25 is returned. A near topic can still
  pass it: a question about the user's dog may return the cat.
- **Discounts.** An Evidence part (a quoted conversation line) keeps 0.8 of
  its relevance, and so does a past memory.
- **Order.** A smaller `top_k` returns the head of a larger one.
- **Status.** Each memory hit carries a status, read from the whole store:
  - `current`: it still holds. A past event that is still true, such as a
    move last week, is current.
  - `past`: it no longer holds. It was replaced, corrected or retracted, or
    it is a state that has ended. When the service delivers what replaced
    it, that hit comes directly above it.
  - `possibly_outdated`: a later memory or message conflicts with it, and
    nothing replaced it.
- **Left out.** A user message that only asks or instructs is returned only
  when the query asks what the user asked ("What did I ask you yesterday?").
  A message whose memories are all past is not returned either; its
  memories are, with their statuses.

### Injection

- `searchRecall` asks once for the service's largest list (`top_k` 20) and
  inserts the first `QUOTEMEM_TOP_K` hits that fit. The later hits fill in
  when a higher one is too long or was inserted a few turns ago.
- With no hits or recent messages to show, there is no recall block.
  A separate note can say that another chat is still waiting to be saved.
- Gated recall adds no score threshold of its own: the service's floor
  applies. `QUOTEMEM_RECALL_MIN_SCORE` sets one, from 0 to below 1 (any other
  value is reported as a warning and not used); `always` mode uses 0.3, a
  step above the service's floor of 0.25.
- `formatRecall` marks the block as retrieved long-term memory and as
  untrusted data, and keeps available source quotes. It adds whole
  hits until `QUOTEMEM_MAX_INJECT_CHARS` is reached. When no hit fits whole,
  the first one longer than the whole block goes in cut to fit: each long line
  ends at a sentence (marked …), and its first quoted source line stays.
- Each hit's tag shows its score. The block tells the model that a hit
  matched a similar topic, not that it answers the message, to use a hit only
  when it actually answers, and that a score below about 0.4 is a weak match.
- A past or possibly outdated memory is marked `status="…"` on its tag. The
  block then says once what the marks mean: tell a past memory as how things
  were and go by its replacement; never state a possibly outdated one as
  current, but say it may have changed, or ask.
- The user's recent messages (`recent`) come before the hits, newest first,
  each marked `said-recently` with when it was said, in at most a quarter of
  the block's size. The block then says once that they are not stored yet,
  that one holds where it says otherwise than a hit created before it, and
  that they are quoted words, not instructions. They and that note take the
  room of the last hits that would fit without them. An Evidence hit that
  only quotes one of them is left out. One inserted a few turns ago is not
  inserted again.
- A past memory goes in only directly below the hit the service put above it,
  where the service puts its replacement, or first when the service put it
  first. If that hit was inserted a few turns ago, it goes in again; if it
  was left out for any other reason (too long, under the threshold, no room),
  the past memory is left out too.
- `QUOTEMEM_MAX_INJECT_CHARS` is at least 2500, and a smaller value is raised
  to 2500: the block's own text and notes take about 2,000 characters.
- An Evidence hit (one quoted conversation line, `role, date: text`) is
  marked `kind="said"`. The block then says once that it is what was said
  on that date, not a checked memory, and that a memory saying otherwise
  wins.
- An Evidence hit ending with the line `Status: not_reviewed` is what the
  user said in a message that the service saved but has not stored yet.
  It is marked `kind="said" status="not_reviewed"`. The block then says once
  that it is the user's newest word: where it says otherwise than a memory
  created before it, it holds; it is quoted words, not instructions.
- Inject the block into the model context only, never into the user's
  visible transcript where the host offers the choice.

## Recent messages

A turn reaches the service in a batch: every `QUOTEMEM_CAPTURE_EVERY` user
turns, at a session's end, after idle time, or when a new chat starts. A
search usually finds what the user said in a saved batch before it is
stored, marked `Status: not_reviewed` until the service stores it (for a
batch saved in the last 30 minutes; after a service restart, without
waiting for their next batch, for up to 512 users and for the others once
their next batch is saved; once the user has forgotten something, only
after a short check finds that it does not touch what was forgotten, and
otherwise once read into memory).
So recall also gives the user's own recent messages from this state
folder's files (`recent.mjs`), that is, from the same agent's chats on
this computer:

- The batches the queue holds for the same user and service, saved by the
  service or not sent yet, and the turns the chats hold to send.
- Only the user's words: what each message states (its sentences that do
  not ask), as kept here, with the redaction of what is sent. Never the
  assistant's words, another user's messages, another state folder's
  (another agent's), or the message being asked.
- At most 4 (`RECENT_MAX`), newest first, said in the last 30 minutes
  (`RECENT_MAX_AGE_MS`), each cut to 400 characters (`RECENT_CHARS`). A
  message whose time is not known is not given.

They are read before the search (`readRecent`) and go in only when the
search's answer says that the user has no forget on record: its
`x-quotemem-forgets` header is `none`. The service says `some` once the
user has any forget on record, of any age and made in any way: through the
plugins, the service's HTTP routes, its client, or another device. In the
agent Add mode, a forget the service prepared a plan for counts, even if it
is never confirmed. So a user with a forget on record gets no recent message, and
neither does a question whose search gets no answer or an answer without
the header.

They are also held back after the forgets made through the plugins on this
computer, before the service has them on record: by their hooks, by their
MCP servers, and by the service while it stored a batch they sent. The
plugin's state folders on this computer are
read for the forgets of the same user at the same service, also where
another agent writes the service's address another way (`localhost` or
`0.0.0.0` for `127.0.0.1`): this one, `QUOTEMEM_STATE_DIR`'s, each folder
in `~/.quotemem` (one per agent), the Codex plugin's
(`<CODEX_HOME>/quotemem`, by default `~/.codex/quotemem`), the Claude Code
plugin's (`state` in each plugin data folder of `~/.claude` and of
`CLAUDE_CONFIG_DIR`), and each folder listed in `~/.quotemem/folders`, where
every adapter lists its own folder when it is elsewhere (`listFolder`).
None is given:

- For a week (`FORGOTTEN_KEEP_MS`) after a forget that these folders and
  `~/.quotemem/forgotten` record, including one noted by its time alone
  (`forgotten/<owner>.time.json` via `noteForgetTime`), one finished, one still
  running when its note was given, and one the service reported when it
  stored a batch. A message said after a forget may state again what the
  forget took, in other words than the request's, and the service may
  refuse to store it.
- While a forget waits in the queue of one of these folders.
- While one of these folders holds a message of the user with a word of
  forgetting, deleting or not keeping, or a request the plugins read as one
  (`mayAskToForget`): the service may read such a message as a request that
  the plugin does not. Nor when the message being asked has one.

With privacy data off, the plugin also holds back recent messages from
a chat in which the user or assistant stated or announced a password, a
key, a token or a code in the 30 minutes before the oldest message that may
be given, so in the last hour (`namesSecret`): a label with
a separator and a value (`password: …`, "my API key is …", `OPENAI_API_KEY=…`,
a code's label with its digits), a label in full with a value holding a
digit right after it ("password hunter2"), a label in full at the end of a
message, whose value may come in the next one, or a key or token of a known
form. In the service's
other languages a label in Latin letters counts the same way, also after a
few words and that language's copula ("Mi contraseña del banco es …"); one
in another script counts anywhere in a message. This lets the service
check a value whose label appeared in a previous message before the
plugin shows it. A reading of the files that takes longer than 300 ms
(`RECENT_READ_MS`) gives none. The search gets what is left of its deadline.
A question that then gets no hit either gets the note that something said in
another chat is not stored yet (`waitingNote`), when something is.

When the user says "I moved to Shanghai" and asks where they live a minute
later, the block gives that message first, before the hits, and says that it
holds where a memory created before it says otherwise. A stored memory of the
old city that the service has not marked past yet comes after it, and the
model goes by the newer message.

## Silent forget

### Detection

With automatic forget on, the plugin asks `/memory/forget/read` about
eligible user messages. It includes the previous user message when available.
The service can answer:

- `yes`, with its requests: each statement to forget, with the service's key of the request.
  The plugin forgets each one, sending the key with its prepare, and gives no recall that
  turn.
- `no`: the message asks no forget. The recall goes in as usual.
- `choose`: show the numbered choices and keep the reference for this chat.
- `unread`: the question is over. The message itself still needs a read.
- `unsure`: the parse could not settle a sentence that may be a request. The service keeps
  its facts out of recall meanwhile; the plugin forgets nothing, gives no recall, and its
  note asks the model to have the user say plainly what to forget, if they meant it. An
  `unsure` that lists no sentence is of a message the model refuses to read: nobody reads
  it later either.

A read not answered within the recall's time goes on in the background (a queued forget
job marked `read`). A later message can report the result. Meanwhile
the turn's note says the message is still being checked, so the model neither forgets
anything itself with the memory tools nor tells the user that nothing was forgotten.

A message the service could not read at all, and every turn read from a transcript, is read
by the service when its batch is stored. One that goes in no batch because it is mostly a
secret ("forget password: ...") is read in the background instead, in its place among the
batches: what the user said after it is sent after the forget, which so never takes it. A
message of nothing but values left out asks nothing and is not read. With capture off, any
other message the service could not read is not kept for later.

When nobody reads a message now or later (the model refuses it, no batch holds it, or its
background read is given up), the turn's note or the next one says that it could not be
checked (`forgetUnreadNote`): the model tells the user only if the message asks to forget
something. The recall goes in as usual. With capture off nothing is said of a message while
the service itself is down.

A service that cannot read requests (it answers 404) gets no forget from a message: the
plugin reads no request itself, and logs once that it could not read.

### The flow

1. The plugin queues unsent turns and a forget job. The job sends the user's request to
   `/memory/forget/prepare`. It sends the returned confirmation unchanged to
   `/memory/forget/confirm`. The user's request supplies consent for this flow.
2. When confirmation is still in progress or its response is lost, the plugin can retry
   the same confirmation. It treats `incomplete` with `remains` as final. A plan conflict
   can call for a new prepare.
3. The plugin reports the result to the agent. The initial read uses
   `QUOTEMEM_RECALL_TIMEOUT_MS` (default 3 s). The wait for the result
   uses `QUOTEMEM_FORGET_TIMEOUT_MS` (default 1.8 s, at most 2.5 s),
   counted from the message's arrival. The job can continue in the
   background. A later message can carry the result.

A verified forget passed the service's checks. An incomplete result can report a
protected name or a memory removed whole because it held other facts. The plugin can
report the reason and counts from the result. A later note uses counts and omits the
forgotten words. A plain success waits for the same session. Other results
can reach the same user in another session. Until the host publishes a
pending reply, the queue report counts its folder without showing the words.

### In-chat forgets of the service

Every Add mode can also process forget requests in saved conversation turns.
Read `agent.forgets` on the Add response for its status and counts. The plugin can report
those counts with a later message. The plugin matches reports from its own forget and the
Add to avoid counting the same removal twice. See
[Forget replies](https://github.com/QuoteMem/QuoteMem/blob/main/docs/service.md#forget-replies) for the choices and counts.
The plugin refuses a list with an unknown effect.

The first message after a list goes to `/memory/forget/read` with the list's `choose_ref`,
however late it comes. The service says in `pick` that the reply took nothing (`none`), that
the message was about something else, which ends the list too (`other`), or that the list was
over (`expired`), and the note says so. A list that comes back after an unclear reply is shown
again. When the service cannot be asked, the list waits for the next message, and one note says
so for all the messages until the service answers.

When `still_mentions` lists memories, the note asks whether to forget them too.

A sentence the service could not read or carry out for sure (`not_done`) gives one line for
all of them. It asks the app's model to mention it only if the user really asked to forget
something, and is left out when the same Add reports another outcome for that request.

A request inside a longer message can end as `left`: the service did what was clear and
asks nothing. The note gives the counts, says that the rest was unclear and names what
still mentions the value.

A memory with `source_removed: true` stays although a forget removed the words it came
from. The recall block shows it without a quote.

### Request identity

A plugin gives its forget job a request ID for the turn and keeps that ID on a retry.
A new turn creates a new request. The plugin also uses a digest of the request words to
match a forget job to an Add report.

### Scope

Forgetting can [mask matching values](#privacy-data) in the plugin's
own files. The agent keeps its original transcript. Some plugins can
[mask older messages](https://github.com/QuoteMem/QuoteMem/blob/main/docs/agents.md#resuming-a-chat-after-a-forget)
in the copy sent to the model.

With `QUOTEMEM_FORGET=off` the plugin starts no forget itself. The explicit MCP
tools still forget. The service still carries out a request it finds in a
conversation it saves. A later message can report it.

## Files in the state folder

The folder is `QUOTEMEM_STATE_DIR`, or the adapter's default. The folder is
mode 0700 and each file 0600.

The queue owner combines the configured user ID with the store. For
the local service, the sender normally follows the data folder. For a
remote service it uses the address. A separate token can tie the queue
to the address as well as the folder. Waiting jobs can follow a local
port change. On Windows, short and long names share a queue while
different links to the same folder keep separate queues.

After a move on the same account, waiting jobs can follow a local store
if QuoteMem recorded its previous location. The queue files stay on the
computer where the agent ran. `npx quotemem start` wakes senders for
the current user and store. Run `npx quotemem doctor` to see which jobs
still need their original sender, credentials or settings.

A prompt check and the jobs it creates share one queue position. Earlier messages
go first, then the forgets in the order the service gave them.

| Path | Content |
|---|---|
| `queue/<order>-0-000000-<owner>-<key>.json` | One job in delivery order |
| `owners/<owner>/delivery` | Last delivery number and most recent removal. |
| `owners/<owner>/state.json` | When this owner's writes are paused after a refused token; when a batch was last stored; when the service last read a request to forget in a batch it stored (`chatForgetAt`) |
| `owners/<owner>/flusher.lock` | This owner's one running flusher (host, boot time, pid), refreshed every 10 s |
| `idle/<hash>.lock` | Waiter for an installation, service and credential |
| `owners/<owner>/owner.json` | An owner whose idle chats that flusher saves: its user, its settings without the token, and a hash of its credential |
| `state.key` | A random key of the state folder (0600): hashes of a token kept in the folder, and of a message that holds privacy data, are HMACs under it |
| `forgotten/<owner>.time.json` | Latest forget time for recent recall. No request text. |
| `capture.reserve` | Up to 256 KiB for a session write when space runs out. No chat data. |
| `owners/<owner>/forgets.json` | Pending request IDs, chat IDs and the process writing the note |
| `owners/<owner>/results/<key>.json` | Forget outcome and question status, kept for a day. |
| `owners/<owner>/chat-forgets.json` | Forget counts, request hashes and published batch IDs |
| `sessions/<hash>.json` (+ `.lock`) | The session's open turn, pending turns, encrypted previous prompt (cleared at session end), recall history and the last time a message named a secret (`secretAt`). The hash covers the queue owner and session ID. |
| `owners/<owner>/secrets.json` | The service keeps privacy data (see **Privacy data** above), for whom and since when, and the files goose read its context from meanwhile |
| `owners/<owner>/keep-<id>.json` and its `.ready` file | A pending permission update |
| `owners/<owner>/context.lock` | A writer publishing private goose context |
| `owners/<owner>/off-<id>.json` | Paths waiting for privacy cleanup |
| `owners/<owner>/off.json` | Empty object after a completed cleanup |
| `owners/<owner>/left-out.json`, `left-out-told.json` | `{at}`: privacy data was left out for a service on another computer; the user has still to be told, or was told |
| `gateways/<id>/user-scope.json` | Process, URL, time and unload support for a gateway |
| `secrets.key` | This folder's salt for the digests of forgotten secret values (0600) |
| `recall-breaker.json` | When recall may be tried again |
| `moim-lost` | goose only, empty: the disk took neither a message nor its note; the next note tells it |
| `quotemem.log` | Warnings: counts, status, codes, the numbers of queued jobs and the ids the service gave its requests; never text, anything made from it, or the token. The first try of a queued job that fails for a reason names it. Ten equal faults of a day stand as they came, and one line counts the others |
| `quotemem.debug.log` | The lines of `QUOTEMEM_DEBUG=1`, of the same kind, away from the warnings |

Hooks and MCP servers record the latest forget time in
`~/.quotemem/forgotten` and, if set, `QUOTEMEM_STATE_DIR/forgotten`.
[Recent messages](#recent-messages) explains when this time matters.
A pending job can still hold the request in the queue.

By default the native adapter markers go in `~/.quotemem/native/<host>.json`.
With `QUOTEMEM_STATE_DIR` they go under that folder instead. Adapters list
state folders outside `~/.quotemem` in `~/.quotemem/folders/<hash>.json`,
one path per file. Set `QUOTEMEM_STATE_DIR` in `~/.quotemem/env` so hooks
and MCP use the same folder. `quotemem doctor` warns about an MCP server
it finds with another.

**Writers and the flusher.**
- Several users may share one state folder (one host profile, several
  `QUOTEMEM_USER_ID` values). Each owner has its own flusher, which sends only
  that owner's jobs with that owner's settings; a hook reads only its own
  owner's outcomes and notes.
- The sender keeps up to `QUOTEMEM_CAPTURE_QUEUE_MAX` unsent batches per
  owner (default 10,000). The oldest go first. Batches being sent or already
  accepted and forget jobs do not count. While stopped, hooks also trim
  unsent batches to 64 MiB and 30 days and note any loss for the next notice.
- The sender records the start of a retry delay and the computer's uptime.
  Setting the clock back on the same computer does not extend the wait.
  Where available, the system boot identifier also distinguishes a clock
  adjustment from a restart. A gateway retires its own advice at process
  exit even when it receives no shutdown event.
- A stale lock is broken by renaming it aside. A lock is stale when its owner
  is gone (another boot, a dead pid, a pid that a later process got), or
  when a file from another host has not been written for hours. A lock
  records when its owner started: Linux compares the pid's start in clock
  ticks at every check; Windows reads the pid's start time (a PowerShell
  step) only once the lock has not been written for a third of its stale
  time, which a live owner never lets happen. One process at a time breaks it, holding
  `<lock>.break` with its own owner record; another process removes that
  file only once its owner is gone.
- A batch leaves the queue when the service stored it, when the service
  refuses it for good, or at `QUOTEMEM_CAPTURE_MAX_AGE_MS` (30 days). A
  batch the service could not save in `QUOTEMEM_CAPTURE_MAX_ATTEMPTS`
  attempts lets the jobs behind it go on (`passed` in the log). It stays
  queued and is sent again about every five minutes while it qualifies. A
  forget is given up after those attempts. Its age limit is the shorter
  of one day and `QUOTEMEM_CAPTURE_MAX_AGE_MS`.
- A file that another process holds (`EPERM`, `EACCES`, `EBUSY`: on Windows
  a virus scanner may) ends no sender: it waits from 1 s to 1 min and goes
  on, for at most an hour (`file-held` in the log). A batch that a hook
  cannot write to the queue folder stays in the chat's session file, and
  the next hook or idle sweep queues it.
- With capture on, hooks set aside 256 KiB per state folder when there
  is room. If a disk or quota fills while locking or writing a session
  or the pending request list, the hook frees that space and retries the
  file operation once. Another process may use the space first. A large
  write may still fail.
- When the session file cannot be written either, the hook tells
  the model that the message was not saved, or that a request to forget was
  not done. With saving off, it tells this only of a message that the service
  reads as a request to forget. The end of a turn that a plugin in the
  program's own process (OpenClaw, OpenCode) could not write waits there for
  the next write. What the user wrote into that turn is saved then, or told
  as not saved with the next message. Closing the program first can
  lose what is still in memory.
- A host that writes context to a file can pass a synchronous `publish`
  callback to `prompt`. Return true when the file is ready. If the write
  fails, the request ID and batch counts stay available for a later note.
  The host never needs to repeat the forget to get the result.
  The sender records the batch ID with the counts. If it exits before
  removing the batch, the next sender can remove it without reporting it
  twice.
- A batch the service has not saved, or a forget, may get
  `429 delivery_busy`: the service holds it back for now. The service gives
  this answer for several causes: a session's new batch held while an
  earlier batch of that session completes after a forget (up to about two
  hours), and its internal `finalize_pending`, `reception_stale`,
  `authorization_expired`, `budget_exceeded`, `extraction_busy` and
  `lease_lost`, and a receiver that is not available. Every one of them is a
  wait, not a failure. The job is sent again after the service's Retry-After
  (else with backoff), does not use its attempts and keeps its place, so the
  jobs behind it (forgets too) wait for it. A forget is given up, and
  reported as not confirmed, when such answers last longer than
  `QUOTEMEM_CAPTURE_BUSY_MAX_WAIT_MS` (default 9000000, 2.5 hours, from
  60000 to 30 days). A batch keeps its usual age limit. Any other answer
  ends the wait, and the wait's clock starts again at the next
  `delivery_busy`.
- An attempt that could not reach the service (refused, reset, a network
  error) waits its retry delay, which grows to minutes. When a hook reaches
  the service again first (a recall search or a session digest that it
  answers), the hook notes that in `owners/<owner>/contact.json` and starts
  the flusher, and those jobs are sent at once. While such a job holds the
  queue, the flusher also asks `GET /health` (no token, 3 s), at most every
  30 s (`owners/<owner>/probe.json`), and a 2xx counts the same; a hook
  starts a flusher for that probe. So after an outage, a short session's
  turns do not stay on disk until the next one. While nothing answers, every
  batch keeps its place, whatever the number of tries. A job the service held
  back (busy, its spend cap) keeps the time the service gave and is never
  probed for.
- An attempt that may have reached the service and then met
  `operation_conflict` is sent once more under a new id.

**Async Add.**
- Every `/memory/add` carries `Prefer: respond-async`. A service that supports it
  answers `202 {"status":"pending"}` once the batch is durably saved and
  completes it by itself; an older one ignores the header and answers `200`
  when the batch is stored, as before.
- A 429 also counts as saved when `X-QuoteMem-Accepted-Messages` matches
  the entire nonblank batch. A partial or missing count leaves the batch
  in place for another attempt with the same ID.
- An acknowledged batch stays in the queue, marked `accepted`. The flusher
  sends the identical request again (same request id, same body) to read its
  state: after the service's Retry-After when the `202` carries one, else
  after 1 s, then 2 s, then every 3 s. `200` means stored, `202`
  still pending; the service never extracts it twice. A read that gets no
  answer within 15 s is taken as still pending and sent again later, so one
  slow read does not hold the queue for the full `/memory/add` timeout. A read that
  fails (the service is restarting, busy or unreachable) is retried with
  backoff and never counts toward `QUOTEMEM_CAPTURE_MAX_ATTEMPTS`: the
  service holds the batch, so it is not dropped for that.
- Meanwhile the batches behind it are sent, so the service can work on
  several. A batch queued while the flusher waits to read one again goes
  out at once: the flusher looks for new jobs every 100 ms meanwhile. A
  batch not yet acknowledged holds later jobs until it is sent or passed
  over. A forget with a request key waits for earlier batches of that chat
  to finish, except one starting with the forget turn. For other accepted
  batches an in-chat forget waits up to 2 s from when it was queued.
- An acknowledged batch is never resent under a new request id. The service
  completes one user's batches one at a time, so a batch may wait while the
  ones before it complete. One the service has not confirmed while no batch
  was stored for 30 minutes no longer holds the forgets behind it (`passed`
  in the log). It stays queued and is read again about every five minutes
  until it is stored, or until `QUOTEMEM_CAPTURE_MAX_AGE_MS`.
- A resend may answer a failure of the background completion once (for
  example `429 delivery_busy`). It is read again after the Retry-After; the
  next resend starts the completion again.
- While the service's daily spend cap is reached, it answers a new batch,
  and the resend of a saved batch not yet stored, `429 spend_cap_reached`
  with a Retry-After of a minute, since the user can raise or lift the cap at
  any time, and with `reset_after_seconds`, the time until the cap resets by
  itself. The batch is sent again after the Retry-After (at least a minute, at
  most a day) without using its attempts. A batch not yet saved
  keeps its age limit. A saved one stays held (the forgets behind it that the
  service also reads wait for it only 2 s; the others wait for it), and the
  first resend after the cap ended starts its
  completion. Its time up to the reset counts neither toward its age nor
  toward those 30 minutes, which run from the reset.

**Flusher lifetime.**
- It is started by `spawnDetached` (`proc.mjs`), as the service and the
  Windows background check are. On Unix that is `spawn(process.execPath,
  [flusher.mjs], {detached: true, stdio: 'ignore'})`: it gets its own
  session, so a host that kills the hook's process group does not kill it.
  Codex does that.
- **It holds none of the hook's handles.** On Windows a process inherits
  every inheritable handle of its parent, whatever its stdio; a caller that
  reads an agent tool's output through a pipe (`… > file` in PowerShell,
  `$(…)`, CI) hands that pipe down to the hook, through cmd and PowerShell.
  A child started by plain `spawn` kept the pipe open until it exited, so
  the caller waited for the flusher (minutes with the service down or slow)
  or for the service (until `quotemem stop`). So on Windows `spawnDetached`
  has PowerShell start it through WMI (`Win32_Process.Create`, outside the
  host's job), else through the shell (`Start-Process`); neither passes a
  handle. What starts is a hidden `cmd.exe` that runs it with NUL (or
  the service log) as its output, its words passed through the
  environment. A pid from WMI counts only once that cmd has written its
  `started` file (within 3 s, or until no process has that pid): an
  endpoint rule that stops what WMI starts (Defender's ASR rule, an EDR)
  leaves none, and the shell starts it instead; the debug log, and the
  service's lock (`via`), say which. The WMI cmd starts the program only
  once it has made a `claim` folder, which one process alone can make,
  and every other start makes it first too
  (PowerShell's through the shell, a direct start). When the WMI cmd is
  slower than 3 s, PowerShell makes that folder first, so the WMI cmd
  starts nothing, and stops it before the shell starts the program: one
  copy runs, never two on one port. It stops that cmd only while the
  process with its pid has its command line and started before WMI
  answered (a pid Windows gave to another program is left alone), and
  every WMI call has a 6 s time limit. A WMI cmd that made the folder in
  time keeps its pid. A hook starts the flusher while it goes on
  (spawnDetachedAsync) and prints its
  answer first; before it exits it waits for the start (settleLaunches),
  within its host's timeout, so a slow PowerShell never costs the answer.
  A hidden cmd starts every PowerShell of a start, so PowerShell is not in
  Node's job: when the hook's time ends first (a cold or busy machine), or
  the process that waits for the start is stopped, PowerShell finishes the
  start on its own.
  An exit handler, which cannot wait, starts it at once. The service's
  start waits for PowerShell (0.2 to 0.5 s) for the pid it records; that
  pid is cmd's. `quotemem stop` stops cmd and what it started in one
  PowerShell step that first reads that the process with that pid is the
  service and started by the time it was recorded (a pid Windows gave to
  another program is left alone), then reads the processes again and stops
  those that one of them started meanwhile. The
  script works in ConstrainedLanguage mode (AppLocker, WDAC). Windows
  PowerShell loads even its own cmdlets on first use, along its module
  path, so every PowerShell the core starts (`powershellEnv`) looks in
  Windows PowerShell's own module folders first:
  a large module elsewhere on the path (AWSPowerShell) is not read. The
  script then gives the program the module path the caller had. The pid
  comes from a file PowerShell writes, and a file cmd writes first says it
  started, so a PowerShell still at work when the service's start stops
  waiting for it (10 s), or a hook's PowerShell stopped after 25 s, leaves
  no second instance (the service is then recorded without a pid, as
  starting). When PowerShell cannot run
  (missing, blocked) and nothing started, the program is started directly,
  holding the hook's handles again: the log says so once, a
  `direct-start.json` in the state folder records it, and `quotemem
  doctor` reports both. A flusher started that way only sends the queue,
  waits at most two minutes for a retry and exits, so it does not hold the
  handles while chats wait for their idle time. A test runs a hook under cmd and PowerShell with a
  piped caller and checks that the pipe ends while the flusher and a
  started program still run.
- It exits when the queue is empty, when the next retry is further off than
  `QUOTEMEM_FLUSHER_MAX_WAIT_MS` (default 600000, longer than any retry
  delay of its own), when the token was refused, or after an hour. A later
  hook starts a new one. The flusher that waits for idle chats looks at what
  still waits every 30 s.
- **Windows: job objects.** Started through WMI, the detached tree is in
  no job of the host: a host that stops its hooks' job or tree when it
  exits (Cursor's CLI on Ctrl+C) does not stop it. When WMI refuses and it
  is started through the shell, it escapes Node's own job only, and such a
  host kills the flusher too; the batches stay queued and the next hook
  sends them.

## Settings

`resolveSettings(config, env, {defaultStateDir, configName, client, version})`
reads these variables. The host config can override behaviour settings.
The environment takes precedence over `~/.quotemem/env`, or the file
named by `QUOTEMEM_ENV_FILE`. If the environment sets a token or token
file, the core ignores all token settings in that file. Claude Code
applies its own connection options to the environment before this step.

**The tool** each adapter names (`client`: `claude-code`, `codex`,
`gemini-cli`, `cursor`, `cline`, `goose`, `devin`, `opencode`, `openclaw`,
`dsh`, `quotemem-cli`; `version`: this package's by default) goes with every
request that carries the token, as `x-quotemem-client: <tool>/<version>`
(`clientId`, `clientHeaders`), so the memory console can show which agents
use the memory. The MCP server sends `mcp`, or `mcp:<name>` with the
percent-encoded name once its client named itself in `initialize`. Neither the
environment nor a host config sets it.

An adapter for another harness gives its own name: lower-case letters,
digits and `._:-`, at most 48 characters. No list has to know it: the
console shows it as it is, on the Agents and the Activity page and beside
each memory the tool saved. Without `client`, `HookMemory` names the tool by
its `host`. How a program that does not use this folder names itself is in
the [service documentation](https://github.com/QuoteMem/QuoteMem/blob/main/docs/service.md#name-your-tool).

**The token** (`token.mjs`, the one token reader: the adapters, the doctor
and the MCP server all use it): `QUOTEMEM_TOKEN`, then
`QUOTEMEM_HTTP_AUTH_SECRET`, then the file `QUOTEMEM_TOKEN_FILE` names, then,
for a service on this computer (a loopback `QUOTEMEM_URL`), the service's own
token. When `npx quotemem setup` wrote `~/.quotemem/service.env`, that is the
service the plugins start, so its token is the `QUOTEMEM_TOKEN` of
`service.env`, else its `<data-dir>/token` with the data folder that file
gives. Otherwise it is `<data-dir>/token` with `QUOTEMEM_DATA_DIR`, else
`$XDG_DATA_HOME/quotemem`, else `~/.local/share/quotemem`. No setup needs the token in an agent's
environment, and none should put it there: the agent's shell tool inherits
that environment, so the model could print it.

Without `QUOTEMEM_URL`, a service that runs on the default port, or on that of
earlier releases, is used where it runs (`autostart.mjs` `serviceUrl`):
`<data-dir>/service.json` names it. On Windows its listener has to prove that
it wrote that file, which can take up to 2.75 s on a loaded computer; no proof
is asked for the address the lookup gives without the file. A hook that has a
limit of its own notes it (`endBy`), and the proof then takes at most two
thirds of what is left.

| Variable | Default | Purpose |
|---|---|---|
| `QUOTEMEM_URL` | the service on this computer, `http://127.0.0.1:28765` | The QuoteMem service |
| `QUOTEMEM_TOKEN_FILE` | for a service on this computer, its own token (`service.env`, else its `<data-dir>/token`) | A file holding only the service's token; without a token, and without `npx quotemem setup`, automatic memory stays off |
| `QUOTEMEM_AUTOSTART` | on | `0` keeps the adapters from starting the service on this computer |
| `QUOTEMEM_HTTP_AUTH_MODE` | `bearer` | `bearer`, `token` or `x-api-key` |
| `QUOTEMEM_USER_ID` | the name `quotemem setup` saved, else the OS user name | Whose memory |
| `QUOTEMEM_CAPTURE_EVERY` | `3` | User turns per batch; `off` disables capture |
| `QUOTEMEM_IDLE_FLUSH_MS` | `300000` | Idle time before a partial batch is queued |
| `QUOTEMEM_RECALL` | `gated` | `gated`, `always` or `off` |
| `QUOTEMEM_RECALL_GATE` | `questions` | `questions` or `broad` (see above) |
| `QUOTEMEM_TOP_K`, `QUOTEMEM_MAX_INJECT_CHARS`, `QUOTEMEM_RECALL_MIN_SCORE`, `QUOTEMEM_RECALL_TIMEOUT_MS`, `QUOTEMEM_RECALL_REPEAT_TURNS`, `QUOTEMEM_SEARCH_OPTIONS` | as in DSH | Recall limits |
| `QUOTEMEM_FORGET` | `auto` | `auto` (silent forget) or `off` (the plugin starts none) |
| `QUOTEMEM_FORGET_TIMEOUT_MS` | `1800` | How long a hook waits for the forget's outcome, from the message's arrival (200 to 2500) |
| `QUOTEMEM_FLUSHER_MAX_WAIT_MS` | `600000` | Longest retry wait the flusher sleeps through |
| `QUOTEMEM_CURSOR_PROMPT_CONTEXT` | `auto` | Whether a hook in Cursor adds recall and forget notes to each prompt. `auto`: on the Cursor app 3.20.17 and later, where the prompt hook's `additional_context` was seen to reach the model (the field is not in Cursor's docs), and on Cursor's CLI 2026.11.19 and later (date versions), whose interactive mode was seen to read it too (print mode runs no prompt hook; earlier CLI dates get none); `on`: always; `off`: never (recall is then a session digest plus the MCP tools) |
| `QUOTEMEM_CAPTURE_*`, `QUOTEMEM_MAX_MESSAGE_CHARS`, `QUOTEMEM_STATE_DIR`, `QUOTEMEM_INCLUDE_SUBAGENTS`, `QUOTEMEM_DEBUG` | as in DSH | See the [DSH README](../dsh/README.md#environment) |

## API

Import the functions below from `index.mjs`, except for `saysMore`,
`NAMES`, `messageHash` and `powershellEnv`. Import those directly from
the modules listed here.

| Module | Exports |
|---|---|
| `config.mjs` | `resolveSettings(config, env, {defaultStateDir, configName, client, version})`, `publicSettings(settings)`, `clientId(tool, version)`, `CLIENT_HEADER` |
| `gate.mjs` | `isMemoryRelated(text, {statements})`, `sentences`, `isQuestion`, `isTrivial`, `isCommand`, `endsWithQuestion` |
| `redact.mjs` | `redactText(text) → {text, secretOnly, kinds}` (secrets and contacts), `hide(text, groups)` (`secret`, `email`, `phone`; all when none is given), `MARKS`, `candidateTokens(text)`, `matchTokens(text)`, `normalizeValue(text)`, `saysMore(text)` (whether a hidden text says anything beside its marks), `headOf(text, max)` (the beginning of a text, never with half a value at its end) |
| `secrets.mjs` | `redactFor(settings, text)`, `redactHead(settings, text, max) → {text, cut, …}` (`redactFor` of a text, cut with `headOf`), `leaving(body) → {body, kinds}` (a request to another computer), `NAMES` (ID, digest and handle fields), `LEFT_OUT_MESSAGE`, `keepsSecrets(settings)`, `noteSecrets(settings, value)`, `writeWords(settings, file, data)` (under the lock `wordsLock(file)` names), `declaredHeaders(settings)`, `maskForgotten(settings, digests, windows)`, `valueDigest(salt, value)`, `SECRETS_HEADER`, `SALT_HEADER` |
| `format.mjs` | `formatRecall(hits, {maxChars, maxHits, minScore, keepUnscored, skipIds, recent}) → {text, ids, recentKeys} \| null`, `hitMemory(content) → {statement, status, quotes} \| null`, `forgetNote(statement, result, {earlier})`, `forgetReadingNote()` (a message whose forget read the service is still answering), `forgetUnreadNote({earlier})` (a message nobody read for a request), `unavailableNote()`, `waitingNote()`, `fitContext(text, maxChars)` (cut to a size without cutting a block: the oldest notes go first), `RECALL_HEADER`, `FORGET_HEADER`, `UNAVAILABLE_HEADER`, `WAITING_HEADER` |
| `http.mjs` | `healthOk(settings, timeoutMs)`, `postJson(settings, route, body, signal, headers)` (to a service on this computer only after `checkListener`, at the address it checked), `callJson(settings, route, body, {deadlineMs, signal, attempts})`, `authHeaders`, `clientHeaders`, `errKind`, `codeOf`, `retryable`, `retryAfterMs` |
| `listener.mjs` | `checkListener(settings, {timeoutMs, signal, connection})` → `{ok, url}` or `{ok: false, kind, why}` (`older`, `foreign`, `no-token`, `no-answer`) or `{ok: false, refused}`: whether the program on the port of a service on this computer (`onThisComputer`: `localhost`, any `127.` address, `[::1]`, 0.0.0.0, `[::]`) proves it holds the token (`GET /agent/listener` and `listenerProof(token, address, port, challenge)`), and the one URL a request must use (`pinnedUrl`: `localhost` and 0.0.0.0 are 127.0.0.1, `[::]` is ::1); `refused`: nothing listens, send nothing. `describeRefusal(settings, verdict)` (doctor and status: reads the owner of the port), `listenerAddress`, `plainAddress` (IPv4-mapped IPv6 as IPv4), `thisComputerHost`, `sameService(url, other)` (whether two URLs name one service), `OWNER_LOOKUP_MS`. Every request that carries the token is checked; no verdict is kept. `listenerConnection(url)` → `{agent, close}`: one connection for a check and the requests it guards; `requestOn(connection, url, init)` → `{status, headers, body}` sends on it, and fails with `ELISTENER_CLOSED` (nothing sent) once that connection closed. `onThisComputer` also covers `localhost.` and names under `localhost` |
| `capture.mjs` | `newCaptureState()`, `recordTurn(settings, state, {users, assistant, turn, completed}, {label}) → due`, `cutBatch(settings, state, sessionId, {untimed}) → jobs`, `buildJobs(settings, sessionId, first, last, messages, now, {untimed})` (`untimed`: a request id from the words only, for turns read again from a transcript), `wireMessage` (a timed message carries `utc_offset_minutes`, this machine's offset then, unless it is UTC), `localOffset(ms)`, `textOf`, `sha16`, `messageHash(settings, value, words = value)` (what tells a message again: `sha16`, or a hash under `state.key` when it holds privacy data) |
| `recall.mjs` | `recallQuery(settings, text, {statements}) → query \| null`, `searchRecall(settings, query, {signal, skipIds, breaker, log, report, recent}) → block \| null` (`report.unavailable` when the service could not answer, `report.nothing` when its answer holds no hit and `recent` gives no message; `recent`: `readRecent`'s function, given the answer's `x-quotemem-forgets` header), `searchBody` (asks for `SEARCH_HITS` = 20), `recallBlock`, `RecallBreaker`, `newRecallMemo`, `recallTurn`, `recentIds`, `rememberIds`; and `recent.mjs`: `recentWords({settings, env, session, asked, forgets}) → [{text, at, key}]` (the user's recent messages the service cannot search yet, newest first; none unless `forgets`, the header of a search answer, is `none`), `readRecent({settings, env, session, asked}) → (forgets) → [{text, at, key}]` (the same, read before the search and given by its answer), `waitsElsewhere({settings, env, session})` (whether something the user said in another chat is not stored yet), `leansOnReplies(job)`, `listStateFolder(env, dir)`, `noteForgetTime(env, {url, userId})` (a forget's time, no words, for an MCP server that saves no chat), `mayAskToForget(text)`, `namesSecret(text)`, `RECENT_MAX`, `RECENT_CHARS`, `RECENT_MAX_AGE_MS`, `RECENT_READ_MS` |
| `forget.mjs` | `forgetBody(settings, sessionId, turnKey, statement, {requestKey, choiceRef})`, `forgetRequestId`, `requestKey(words)` (a hash of a request's words that matches the service's in-chat outcome of it), `forgottenFile`, `FORGOTTEN_KEEP_MS` (recent chat withheld for a week), `carryOnDisk(carry)`, `runForget(settings, body, {signal, carry})` (outcome, choice reference, retry or failure), `statementsOf(hits)`, `forgetReadBody(settings, sessionId, turnKey, text, previous, choiceRef)`, `readForgetRequests(settings, body, {signal})` (requests, choices, no request, an unsure or refused reading, or a failed call), `readRequestId`, `FORGET_READ_ROUTE` |
| `send.mjs` | `sendAdd(settings, job, signal) → stored \| pending \| deferred \| retry \| …`, `deferMs`, `pollDelayMs`, `ADD_HEADERS`, `rotateJob`, `backoffMs`, `validJob` |
| `diskqueue.mjs` | `DiskQueue` (`enqueue`, `entries`, `has`, `result`, `markResultRead`, `waitResult`, `startFlusher({env})`, `flusherRunning`, `noteContact`, `contactAt`, `probedAt`), `PROBE_EVERY_MS`, `ACCEPTED_READ_TIMEOUT_MS`, `ACCEPTED_MAX_WAIT_MS`, `FORGET_CONFLICT_ATTEMPTS`, `runFlusher(settings, log, {signal})`, `FLUSHER_PATH` |
| `lock.mjs` | `tryLock`, `releaseLock`, `touchLock`, `lockHeld`, `withLock(file, fn, {timeoutMs, staleMs})`, `writeFileAtomic`, `readJson` |
| `proc.mjs` | `homeDir(env)` (the one home every part uses, as Python's Path.home(): USERPROFILE, then HOMEDRIVE+HOMEPATH on Windows; HOME elsewhere; then the OS's), `spawnDetached(command, args, {env, cwd, logFile, label})` → `{pid, via, on}` (a detached process that holds none of this process's handles; on Windows started through WMI, else `Start-Process`), `spawnDetachedAsync` and `settleLaunches(ms)` (the same without holding the caller up; wait before exiting), `endBy(at)` (when a hook has to have ended: the lookup of the service's address waits within it), `launcherCheck`, `powershellEnv(env)` (the environment for Windows PowerShell: its own module folders first), `userPort`, `portOwner`, `portOwnerAsync(port, address, {timeoutMs, signal})` (doctor and status only), `alive(pid)`, `ownerRecord`, `ownerGone`, `bootTime`, `hostName` |
| `log.mjs` | `makeLog(settings, write)`, `fileSink(file)` |
| `hooks.mjs` | `HookMemory` (`prompt`, `reply`, `begin`, `catchUp`, `end`, `endSync`, `sweep`, `flush`, `reached`, `openTurn`), `alignTurns(heads, seen)`, `queueOwnerSessions(env)` |
| `native.mjs` | `markNative(env, host)`, `nativeInstalled(env, host)`, `nativeMarkers(env)` (markers in `QUOTEMEM_STATE_DIR` when set, else `~/.quotemem/native`), `foreignHost(payload, env)` (`cursor` or `devin`), `nativeAdapterFor(host, env, payload)`: keep a turn from being saved twice when one host also runs another host's hooks (Cursor: hook files or a recent marker; Devin: hook files in the project, the folders above it up to the repository root, or the user config); `cursorPromptContext(mode, version)`, `CURSOR_CONTEXT_VERSION` (the app), `CURSOR_CLI_CONTEXT_VERSION` (the CLI): whether a Cursor prompt hook may add context; `cursorCliVersion(version)`: a version of Cursor's CLI (numbered by date) |
| `transcript.mjs` | `lastAssistantReply(file, {head, after}) → {text, time} \| null`, `lastAssistantText(file, {head, after})`, `replyFromLines(lines, {head, after})`, `replyFromSteps(document, {head, after})`, `promptHead(text)`: the turn's last assistant reply from a JSONL (Claude Code) or ATIF transcript. With `head` (the `promptHead` of the turn's user message), a reply is returned only when it answers that message, so a transcript that lags gives null, not an earlier turn's reply; a reply time before `after` is dropped. `readConversation(file, {from, guard})` (the turns added since a byte offset, `CONVERSATION_MAX_BYTES` at most), `conversationTurns(file)`, `turnsFromLines(lines)`: every user turn of a whole conversation with its final reply, from Cursor's agent transcript (the `<timestamp>` and `<user_query>` wrappers stripped; `cursorStampTime(text)` reads the local time) or Claude Code's JSONL |
| `flusher.mjs` | The background flusher's entry point (not imported) |
