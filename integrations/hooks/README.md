# QuoteMem for other agents: Gemini CLI, Cursor, Cline, goose, Devin, OpenClaw

These adapters give more agents the same automatic memory as the DSH plugin:

- **Silent capture.** The conversation is saved every few user turns, and
  the rest when the session ends.
- **Silent recall.** When you ask about the past or about yourself, the
  plugin can add matching memories and available quotes to the model's context.
- **[Silent forget](../core/README.md#silent-forget).** The service reads
  requests in chat. A note can report the result or ask you to choose.

Agents with the QuoteMem MCP tools can also handle explicit requests.
The adapters share a [core](../core/README.md). By default all agents
using one service share a memory. In [multi-user mode](https://github.com/QuoteMem/QuoteMem/blob/main/docs/service.md#which-user),
`QUOTEMEM_USER_ID` selects whose memory to use. It defaults to the
name saved by `npx quotemem setup`, then your OS user name.

| Agent | Mechanism | Capture | Recall | Forget |
|---|---|---|---|---|
| [Gemini CLI](#gemini-cli) | Extension: hooks, MCP and `GEMINI.md` | yes | yes, each turn | yes, with a note |
| [Cursor](#cursor) | User hooks, MCP and a rule | app and CLI interactive mode: yes, by the turn hooks; CLI print mode: at the end of each run, from the chat's transcript | app: yes, each turn (3.20.17 and later); CLI interactive mode: yes, each turn (2026.11.19 and later); CLI print mode: a session-start digest and the tools | app: yes, with a note (3.20.17 and later); CLI interactive mode: yes, with a note; CLI print mode: when the run ends, without a note, or through the tools |
| [Cline](#cline) (VS Code) | Hook files | yes | yes, each turn | yes, with a note |
| [goose](#goose) | Plugin hooks and the context file | yes | yes, each turn | yes, with a note |
| [Devin](#devin-cli-and-devin-desktop) (CLI, Desktop) | Hooks | yes (CLI 3000.5.20 and later) | yes, each turn | yes, with a note |
| [OpenClaw](#openclaw) | In-process plugin and MCP | yes | yes, each turn | yes, with a note |
| [Continue](#continue) | MCP and a rule | by the model | by the model | by the model |

Claude Code, Codex and OpenCode have their own adapters in
[`integrations/`](..).

## Before you start

1. **Set up the QuoteMem service, once:** `npx quotemem setup`. It asks for
   the models, keys, thinking and review, and saves them to `~/.quotemem/service.env`. The
   hooks then start the service on your computer by themselves when it is
   first needed (with [uv](https://docs.astral.sh/uv/) or the desktop app
   of the same release), and read its
   token from its data folder. A service you start yourself works too; see
   [Use with your agents](https://github.com/QuoteMem/QuoteMem/blob/main/docs/agents.md).
2. **Install Node 20.3 or later** and make sure it is on `PATH`.
3. **Install the hooks.** The shortest way is the npm package:

   ```bash
   npm install -g quotemem
   quotemem install <agent>           # prints what it would write
   quotemem install <agent> --write   # writes it
   ```

   `<agent>` is `gemini`, `cursor`, `cline`, `goose`, `devin`, `continue` or
   `openclaw`. The files it writes call the installed hook runner by its
   absolute path, so they work even when an editor started from the dock
   has no shell `PATH`. For agents that install a folder themselves (Gemini
   CLI, OpenClaw) it prints the agent's own install command. It never writes
   the token. A file it changes keeps its permissions and is written through a
   symlink; its text from before QuoteMem is kept as `<file>.quotemem.bak`.
   `quotemem install <agent> --remove --write` takes it out again.

   From a clone instead, put `quotemem-hook` on `PATH` and copy the files as
   shown in each section below:

   ```bash
   mkdir -p ~/.local/bin
   ln -sf "$PWD/integrations/hooks/quotemem-hook.mjs" ~/.local/bin/quotemem-hook
   quotemem-hook --help   # "command not found": add ~/.local/bin to PATH
   ```

   `quotemem-hook <agent> <event>` is the hook program.
   `quotemem-hook mcp` runs the MCP server.
4. **Only for a service on another computer, or other settings:** store
   them in `~/.quotemem/env`. With the service on your computer nothing is
   needed here. Some agents start hooks without your shell environment.
   Gemini CLI strips any variable whose name contains `TOKEN`.

   Add or update these lines in `~/.quotemem/env`. Keep your other settings.

   ```text
   QUOTEMEM_URL=https://memory.example.com
   QUOTEMEM_TOKEN_FILE=~/.quotemem/remote-token
   ```

   - Run `chmod 600 ~/.quotemem/env` on macOS or Linux.
   - Only `QUOTEMEM_*` lines are read.
   - A variable set in the environment always wins over the file.
   - `QUOTEMEM_ENV_FILE` selects a different file.
   - `QUOTEMEM_TOKEN_FILE` names a file holding only the token; here it is
     a copy of the token of the service elsewhere (chmod 600). For a service
     on this computer, leave both lines out: the plugins find it and read
     the token file `quotemem serve` creates in its data directory.
   - Never export the token itself (`QUOTEMEM_TOKEN`) where an agent
     starts: the agent's shell tool inherits that environment, so the model
     could print it.

   Every [core setting](../core/README.md#settings) works here, for example
   `QUOTEMEM_CAPTURE_EVERY=3` or `QUOTEMEM_RECALL=off`.

## Gemini CLI

The [`gemini-cli`](../gemini-cli) extension includes the MCP server, a
short `GEMINI.md` explaining memory to the model and six hooks.
`SessionStart` checks for pending turns. `BeforeAgent` handles recall and
forget. `BeforeModel` can [mask forgotten details](https://github.com/QuoteMem/QuoteMem/blob/main/docs/agents.md#resuming-a-chat-after-a-forget)
in the outgoing history. `AfterAgent` saves the turn. `PreCompress` lets
the plugin show a memory again after compaction. `SessionEnd` queues the rest.

From QuoteMem 0.7.0, install from GitHub so Gemini can update the
extension automatically. To switch from a local copy, first run
`gemini extensions uninstall quotemem`.

```bash
gemini extensions install https://github.com/QuoteMem/QuoteMem --auto-update
```

For a local install, `quotemem install gemini` prints the folder path.
After updating the npm package or checkout, run
`gemini extensions update quotemem` to refresh Gemini's copy.

```bash
gemini extensions install /path/to/QuoteMem/integrations/gemini-cli
# or, to follow a checkout: gemini extensions link /path/to/QuoteMem/integrations/gemini-cli
```

Gemini asks for the URL, the token and the user id. Leave all three empty to
use `~/.quotemem/env` and the service on this computer. Gemini then lists
them as missing settings; none is missing. Gemini stores a token you give it
in the system keychain. Without a terminal, add `--consent --skip-settings`.

When a memory question cannot be checked, the hook sends Gemini a
warning without the question or any memories.
Gemini shows an indicator while a hook runs. To hide it, set
`"hooksConfig": {"notifications": false}` in `~/.gemini/settings.json`; that
change is yours to make.

## Cursor

Capture and forget are fully automatic. How, and how recall works, depend
on whether it is the desktop app or Cursor's CLI, and on the app's version:

- **Every version.** At session start, a short digest of what is known
  about the user goes into the conversation's system context. Cursor does
  not wait for that hook, so a first prompt sent quickly may go without it.
- **Settings: in `~/.quotemem/env`.** Cursor's CLI does not pass its own
  environment to the MCP server it starts, and the MCP tools read
  `~/.quotemem/env`. So keep every `QUOTEMEM_*` setting for Cursor in that
  file (step 4 above), and none only in the shell. `quotemem install cursor`
  warns about a setting set only in the shell.
- **Cursor's CLI in interactive mode** (`cursor-agent`; its versions are
  dates, such as 2026.11.19). Version 2026.11.19 was run on Windows: it runs
  `beforeSubmitPrompt`, `afterAgentResponse` and `stop` for each turn, and
  the prompt hook's `additional_context` reaches the model. So it works as
  the desktop app below: recall and the forget note in each turn, from
  2026.11.19 on. `/quit` runs `sessionEnd`, which finds those turns saved
  and saves none again.
- **Cursor's CLI in print mode** (`-p`). Version 2026.11.19 was run on
  Windows: it runs only `sessionStart` (for a new chat) and `sessionEnd` (at
  the end of every run). `beforeSubmitPrompt`, `afterAgentResponse` and
  `stop` never run. So:
  - recall is the session-start digest plus the tools (`quotemem_search`);
  - the conversation is saved at the end of each run. The hook reads what
    the chat's transcript gained since the last run (the `transcript_path`
    of `sessionEnd`, a file named `<chat id>.jsonl`) and saves the turns no
    prompt hook saw: the user's words, without Cursor's `<timestamp>` and
    `<user_query>` wrappers, and the final reply. Each turn is saved once:
    a resumed chat's later run saves only its new turns, and a turn sent
    again keeps its request id and body. A run's last turn is saved when
    the run ended completed, or once its `turn_ended` line is written; the
    reply is the turn's last text, not the text before a tool call, and a
    reply added later is not saved again;
  - a forget request in those turns is carried out then, in the background,
    without a note to the model. So the rule tells the model, when a forget
    request comes without a `[QuoteMem: automatic forget]` note, to forget
    through the tools itself (`quotemem_forget_prepare`, then
    `quotemem_forget_confirm`) and never to say something was forgotten
    unless a note or a tool result says so. When Cursor sends the
    transcript later, the service checks those turns against earlier
    forgets. The plugin sends no second forget.
  - in print mode, Cursor runs the MCP tools only with
    `--approve-mcps --force`; with `--approve-mcps` alone it rejects the
    tool call, and recall and forget through the tools do not happen.
- When Cursor sends `preCompact`, the next question can recall a memory
  that appeared before compaction. Chats without this event keep the usual
  repeat limit.
- **The desktop app, 3.20.17 and later.** The prompt hook
  (`beforeSubmitPrompt`) answers with `additional_context`, which Cursor
  adds to that turn. So a memory question gets the relevant memories, and a
  forget gets one note, as in the other agents. The app 3.31.15 was run on
  Windows: the recall the prompt hook added reached the model. If the
  first prompt went before the session digest was ready, the next prompt
  carries it once. The prompt hook does not wait for a new digest.
- **The turn's reply.** Cursor runs `afterAgentResponse` (each assistant
  message) and `stop` (the end of the turn) as separate hooks, started at
  the same time, in either order, so the stop may run before the last
  message is kept. The stop takes a message kept for its own turn
  (`generation_id`), or the turn's reply in the transcript `stop` names,
  waiting at most 1 s for either. With neither, the turn stays open: the
  reply completes it when it comes. Else the chat's next prompt, its
  session end, a new chat's start or first prompt, or, 3 minutes later, any
  later hook of this user (the app runs no `sessionEnd` when a tab is
  closed) saves it, with the reply the
  transcript has by then, or with the user's words when it has none. A
  turn is saved once, and a message kept for another turn is never read
  for it: a reply is never saved with a later user message, nor twice. A
  follow-up can leave the earlier turn open. If you ask to forget
  something while that turn is running, the plugin can close it with
  only your words, leaving out the assistant's reply.
  Cursor runs a chat's turns one at a time, so once a later turn has ended,
  an earlier one whose stop never came is saved a minute later (at the
  next hook), with the transcript's reply if it has one; one with no later
  turn, after 10 minutes. Such a turn reaches the service after the later
  turns; each batch carries its messages' times.
- **Closing the console.** A later hook can send turns already in the
  queue. Killing a print-mode run can lose the last turn because
  Cursor never reports its end.
- **The app saves through its turn hooks.** It runs no `sessionEnd` when a
  chat tab is closed (and the CLI may run none when its console is closed
  without `/quit`), so its turns are saved by the turn hooks: every few
  turns; the last ones when another chat starts:
  - at the new chat's `sessionStart` and at its first prompt, at once, from
    every other chat with no turn running (its last `stop` came). A turn
    whose reply had not come by its stop goes with the reply the transcript
    has by then, else with the user's words. The new chat's first memory
    question waits up to 3 s for them to be stored. For a chat's first
    turn it waits only for 0.8 s after the service saved it when it has no
    earlier batch of the user to complete first. A fact said in a tab
    closed just before may come from the service or from the user's
    recent messages, read from the plugin's own files, unless a forget, a
    word of forgetting or a credential holds the recent messages back;
  - a chat whose turn still runs keeps its batch; the new chat's prompts in
    its first 10 minutes send it once it has been idle a minute;
  - else a chat goes once it has been idle for `QUOTEMEM_IDLE_FLUSH_MS`
    (5 minutes), with no further hook: after a hook that leaves unsent
    turns, the background sender waits for that time, saves them, and
    exits.

  Starting a new chat can therefore send a partial batch from each
  other chat between turns.
- **Older app versions.** The prompt hook cannot add context.
  The rule asks the model to call `quotemem_search` on memory questions and,
  since no forget note comes, to forget through the tools itself. The forget
  also runs before the prompt is submitted, so the tools may find nothing
  left; the model then says it is not in memory.
- **Both.** At `sessionEnd`, the transcript's new turns are matched in
  order with the messages the prompt hooks saw. A matched turn is never
  saved again; one whose `stop` hook never came takes its reply from the
  transcript. A turn no hook saw is saved with its original date.
  When prompt hooks ran but none of their messages is in the
  transcript, or their record is incomplete, nothing is saved from it that
  time and the record starts again, so a turn is never saved twice.

Per-turn recall reaches the model through `additional_context` in the
prompt hook's (`beforeSubmitPrompt`) answer, for that turn.
`QUOTEMEM_CURSOR_PROMPT_CONTEXT` sets when the hook sends it:
- `auto` (the default): on the app 3.20.17 and later, read from the
  payload's `cursor_version`, and on the CLI 2026.11.19 and later (its
  interactive mode; print mode runs no prompt hook);
- `on`: on every version;
- `off`: never. Recall is then the session digest and the tools.

```bash
mkdir -p ~/.cursor
cp integrations/cursor/hooks.json ~/.cursor/hooks.json   # merge by hand if you already have one
cp integrations/cursor/mcp.json ~/.cursor/mcp.json       # or add its "quotemem" entry
# in each project:
mkdir -p .cursor/rules && cp /path/to/QuoteMem/integrations/cursor/rules/quotemem.mdc .cursor/rules/
```

- `QUOTEMEM_SESSION_DIGEST=off` turns the digest off.
- What the hook adds to one prompt stays under 9,500 characters; Cursor
  moves longer text to a file. When notes and recall would be longer, the
  oldest notes are dropped; a block is never cut.
- Recall waits at most 10 s in Cursor's and Devin's prompt hooks, so the
  hook answers before their 15 s timeout.
- **A timeout you edit holds.** Cursor's and Devin's hooks read their own
  timeout from the hooks file that runs them: for Cursor,
  `~/.cursor/hooks.json`, then each workspace's `.cursor/hooks.json`; for
  Devin, the project's `.devin/hooks.v1.json`, then the `"hooks"` of
  `~/.config/devin/config.json`. The first entry whose command runs
  QuoteMem's hook for that event counts. The hook then answers ("carry on"
  at the latest) and ends the work after its answer 1 s before that
  timeout. Without such an entry it uses the timeouts `quotemem install`
  writes: 15 s for the prompt hook, 5 s for the others. When a shorter
  timeout ends the hook first, a later hook starts the background sender.
- Background agents are not remembered unless
  `QUOTEMEM_INCLUDE_SUBAGENTS=on`.

## Cline

Cline runs executable files named after the event:
- `UserPromptSubmit` does recall and forget, and adds the result as
  `contextModification`;
- `TaskComplete` captures the turn;
- `TaskCancel` closes the turn.

Cline runs no hook when a task ends or is left. So a new task's first
prompt sends, at once, the unsent turns of every other task with no turn
running, and its memory question waits up to 3 s for them to be stored.
For a task's first turn it waits only for 0.8 s after the service saved
it when it has no earlier batch of the user to complete first.
A task whose turn still runs keeps its batch; the new task's prompts in
its first 10 minutes send it once it has been idle a minute.

```bash
mkdir -p ~/Documents/Cline/Hooks          # or ~/.cline/hooks
cp integrations/cline/hooks/* ~/Documents/Cline/Hooks/
chmod +x ~/Documents/Cline/Hooks/UserPromptSubmit ~/Documents/Cline/Hooks/TaskComplete ~/Documents/Cline/Hooks/TaskCancel
```

Then, in Cline's settings, turn on **Enable Hooks**.

- **MCP tools:** add this server in Cline's MCP settings:
  `"quotemem": {"command": "quotemem-hook", "args": ["mcp"]}`.
- **Without `quotemem-hook`:** if it is not on `PATH`, set `QUOTEMEM_HOOK` to
  its absolute path, or edit the hook files. A hook that cannot find it lets
  the turn go on.

Use the VS Code extension on macOS or Linux. Cline CLI 3.0.77 did not
give these hooks enough information to save the conversation.

## goose

goose hooks cannot add context. goose's built-in `tom` extension, though,
adds the file named by `GOOSE_MOIM_MESSAGE_FILE` to every model call. So the
hooks work like this:
- The `UserPromptSubmit` hook writes the recall block or the forget note to
  `~/.quotemem/goose/moim.md`. If it cannot write the result of a finished
  forget, the hook can report the counts at a later prompt. A simple
  success waits for the chat that requested it.
- `Stop` captures the turn. `SessionEnd` flushes the session. Both clear
  the file even if the service settings are invalid. If goose is killed,
  the next prompt clears the previous turn's file before checking memory.
- What goose tells a side agent (`delegate`) is neither saved nor recalled for.

```bash
mkdir -p ~/.agents/plugins
cp -R integrations/goose/quotemem ~/.agents/plugins/quotemem
# goose must read the context file; put this in your shell profile:
export GOOSE_MOIM_MESSAGE_FILE=~/.quotemem/goose/moim.md
```

For the MCP tools, add an extension in `~/.config/goose/config.yaml`, or run
`goose configure`, choose "Add Extension" and then "Command-line Extension":

```yaml
extensions:
  quotemem:
    type: stdio
    name: quotemem
    cmd: quotemem-hook
    args: [mcp]
    enabled: true
    timeout: 300
```

If goose closes before `Stop` runs, the file can keep the last recall
until your next prompt. Chats using the same file can replace each other's
context. To use another file, set `QUOTEMEM_GOOSE_MOIM_FILE` and
`GOOSE_MOIM_MESSAGE_FILE` to the same path.

## Devin CLI and Devin Desktop

Devin uses Claude Code's hook format.
- `UserPromptSubmit` does recall and forget.
- `Stop` saves the final reply and closes the turn.
- `SessionEnd` flushes the session.

```bash
mkdir -p .devin && cp /path/to/QuoteMem/integrations/devin/hooks.v1.json .devin/hooks.v1.json
```

To install for every project, put the same object under `"hooks"` in
`~/.config/devin/config.json`. For the MCP tools, add a stdio server with
command `quotemem-hook` and argument `mcp`.

**Where the reply comes from.**
- When Devin sends `PostCompaction`, the next question can recall a memory
  shown before compaction. The plugin ignores the summary.
- Devin CLI 3000.5.20 and later send the final reply to `Stop` as
  `last_assistant_message` (Devin's changelog). Devin Desktop's local agent
  shares that harness.
- Without that field, a `transcript_path` in the payload is read instead, if
  the payload has one. The reader reads
  Claude Code's JSONL or an ATIF file. It takes the last reply only when the
  user message it answers is this turn's own message. A transcript that is
  not yet written up to this turn gives no reply, not an earlier turn's. An
  ATIF file over 2 MiB gives no reply.
- Without either, the turn keeps the user's messages only. The hook never
  waits for or fails on this.
- If another `Stop` hook makes Devin go on, the reply kept is the one at the
  first `Stop`.

Hooks do not run in Restricted Mode.

## OpenClaw

The [`openclaw`](../openclaw) folder is a native plugin. It runs in the
Gateway process:
- `before_prompt_build` does recall and forget and returns `prependContext`;
- `before_model_request` masks matches in the outgoing history. OpenClaw
  runs it only when you set `allowModelRequest` to `true` under
  `plugins.entries.quotemem.hooks`. This gives the plugin access to
  the model request, including earlier messages.
- `agent_end` captures the turn;
- `after_compaction` lets a memory shown before be shown again;
- `session_end` flushes the session.

The manifest also adds the MCP server.

```bash
openclaw plugins install /path/to/QuoteMem/integrations/openclaw
openclaw gateway restart
openclaw plugins inspect quotemem --runtime --json   # check that it loaded
```

OpenClaw asks twice: whether you trust the folder, and whether the plugin
may have what it lists. *Conversation access* is what recall and capture
need; without it the plugin loads and remembers nothing. An OpenClaw that
does not list it, or a plugin loaded from another folder, needs
`"allowConversationAccess": true` under `plugins.entries.quotemem.hooks` in
`openclaw.json`. `inspect` names each hook that is blocked. Without a
terminal, add `--force --accept-capabilities` to the first command. An
older OpenClaw, seen with 2026.4.29, refuses the folder as dangerous code:
update OpenClaw first.

**Settings.**
- Set the `QUOTEMEM_*` variables in the Gateway's environment or in
  `~/.quotemem/env`.
- Behaviour settings can also go in `plugins.entries.quotemem.config`:
  `captureEvery`, `recall`, `recallGate`, `topK`, `maxInjectChars`, `forget`
  and others; see `openclaw.plugin.json`. `maxInjectChars` takes 500 to
  50000, and a value below 2500 is raised to 2500.

**Whose memory.** By default all conversations share the owner's memory,
and only the owner uses it.
- A message typed into OpenClaw itself (its CLI, terminal, apps and Control
  UI) is the owner's, also on a gateway that several people sign in to:
  OpenClaw does not tell the plugin who typed it. It does so only for a
  message sent while the agent works, and that one is saved only when it is
  the owner's or `"ownerSenders"` lists its sender (`"webchat:<profile id>"`).
- A channel message is the owner's only when its sender is listed in
  `"ownerSenders"` (`"<sender id>"` or `"<channel>:<sender id>"`). Messages
  from anyone else get no recall, no forget and no capture, and one warning
  per sender is logged. Without this, anyone in a group or a DM could read
  and forget the owner's memories.
- To give each channel sender (`<channel>:<sender id>`) a separate memory,
  set `QUOTEMEM_MULTI_USER=1` in `~/.quotemem/service.env` and restart
  the service, or run `quotemem serve --multi-user` yourself. Then set
  `"userScope": "sender"`. A one-user service refuses these requests.
  Signed-in messages sent during a run use
  `webchat:<profile id>`. A connection ID alone does not identify a person.
- When a gateway stops or unloads the plugin, its advice about enabling
  multiple users ends. Another gateway can still need it. Without an unload
  callback, the advice can remain for a week.

**A message sent while the agent works.** OpenClaw gives it to the turn that
runs (queue mode `steer`). It is saved with that turn as soon as the turn ends,
also when somebody else or a heartbeat began the turn, for the one who wrote
it, and a request to forget in it is carried out then; until then the memory
can still be shown. No memories are looked up for it: the agent has the search
tool. A signed-in profile takes precedence over a connection ID. Messages
from different senders remain separate even when the words are identical.

The plugin sets aside 256 KiB when it can. If the disk fills during
the turn, it can use that space to finish saving. If the write still
fails, keep OpenClaw running, free space and send another message.

**What is skipped.** Heartbeat, cron and system turns are never remembered.
Turns from another agent session are skipped unless `includeSubagents` is
on.

## Continue

Continue's hooks are not called from its chat loop, so the model does the
memory work itself through the MCP tools, as the rule asks. The tool
`quotemem_add` stays visible here (`QUOTEMEM_AUTO=0`).
Use a client that loads MCP tools. Continue's CLI showed the rule but
no tools in testing.

```bash
mkdir -p .continue/mcpServers .continue/rules
cp /path/to/QuoteMem/integrations/continue/quotemem.yaml .continue/mcpServers/quotemem.yaml
cp /path/to/QuoteMem/integrations/continue/quotemem-rule.md .continue/rules/quotemem.md
```

Start the Continue CLI from the project folder with
`cn --mcp ./.continue/mcpServers/quotemem.yaml` to load the tools alongside
the rule.

## See what is remembered

Ask the agent, for example "what do you remember about me?": it lists the
memories with the `quotemem_memories` tool. In a terminal, run
[`quotemem memories`](https://github.com/QuoteMem/QuoteMem/blob/main/docs/cli.md#see-what-is-remembered).

On the computer running the service, `npx quotemem open` opens the console.
In the **Memory web**, merge cards for the same person or split a card
that mixes up two people.
In **Parallel City**, walk or drive with touch controls, jump onto a car
and see cars push each other in a collision.
To [move the data folder](https://github.com/QuoteMem/QuoteMem/blob/main/docs/service.md#move-a-data-folder),
quit your agents and stop the service first.

## How the hooks behave

**Answers and failures.**
- Each hook reads its agent's JSON payload on stdin. It prints exactly the
  answer that agent expects, or nothing, and always exits 0.
- A service failure lets the agent continue. Recall waits up to
  `QUOTEMEM_RECALL_TIMEOUT_MS` (default 3 s). See
  [the forget flow](../core/README.md#the-flow) for read and result waits.

**Background sending.** A detached process sends batches from a disk queue.
Queued turns can survive the agent quitting within the
[queue limits](../core/README.md#files-in-the-state-folder).

**Logs and state.**
- Warnings go to `~/.quotemem/<agent>/quotemem.log`, never to stdout.
- The log holds counts, status codes and request ids. It never holds the
  token or message text.
- A configuration problem is a line with `"event":"problem"` in the same
  file. `npx quotemem doctor` says in words what is wrong.

**Session ids** sent to QuoteMem are `<agent>:<agent session id>`, for
example `gemini-cli:…` or `cursor:…`.

**Hooks written for another agent.** Cursor and Devin also run the hooks in
Claude Code's settings files. If you set up both the Claude Code hooks and
that agent's own hooks, each turn would reach QuoteMem twice. So a Claude
Code hook stays silent when it runs inside another agent whose own QuoteMem
hooks are installed:
- Cursor: its input carries `cursor_version`. Cursor's hooks are per user,
  so they count as installed when `~/.cursor/hooks.json` or a workspace
  root's `.cursor/hooks.json` runs `quotemem-hook`, or when the Cursor hook
  left its marker, `~/.quotemem/native/cursor.json` (`native/cursor.json`
  under `QUOTEMEM_STATE_DIR` when that is set), in the last 30 days.
- Devin: its input has `prompt_id` but no `transcript_path` (Claude Code
  always sends one), and `DEVIN_PROJECT_DIR` is set. Devin's hooks are per
  project, so only the files count: `.devin/hooks.v1.json` in the project
  or a folder above it, up to the repository root, and
  `~/.config/devin/config.json`.

Without the agent's own hooks, the Claude Code hooks still do the work.
Where Devin reads the Claude Code hooks, set up either those hooks or the
Devin hooks, not both. Inside a Cursor that reads
`additional_context` from the prompt hook, the Claude Code prompt hook
answers with that field only.

## Tests

```console
node --test integrations/hooks/test/hosts.test.mjs
npm test                                     # every adapter's tests, from the package root
node integrations/hooks/bundle.mjs --check   # the bundles' copies of the runner and server
node integrations/core/sync.mjs --check      # the bundles' copies of the core
```

**How the tests run.**
- Each hook runs exactly as configured: the command from the shipped
  `hooks.json`, hook file or plugin script, through `sh -c`.
- Each gets the agent's own payload shape, a temporary `HOME` and a stub
  QuoteMem service.
- The OpenClaw plugin runs in a test host that offers OpenClaw's plugin API.

**What they cover.**
- capture batches and their session ids;
- recall in each agent's output format, Cursor's version gate, its session
  digest when the first prompt comes early, and the 10 s recall bound;
- Cursor CLI turns and forgets saved from the transcript at each run's end
  (recorded payload shapes), once each, also after the plugin's state is
  lost, a rewrite or a failed queue write, and never a turn the app's hooks
  saved. Late turns cause no second forget.
- Devin's reply from `last_assistant_message`, from a transcript, or none,
  and never an earlier turn's reply from a transcript that lags;
- forget order and notes;
- session-end flushes;
- the services being down, slow or unconfigured;
- the token sources;
- the MCP launchers;
- that no token or message text reaches a log.

**Editing the code.** `gemini-cli` and `openclaw` carry copies of the hook
runner and the MCP server. Edit the sources here and in `../dsh/server.mjs`,
then run `node integrations/hooks/bundle.mjs` and
`node integrations/core/sync.mjs`.
