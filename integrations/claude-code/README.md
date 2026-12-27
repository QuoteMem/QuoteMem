# QuoteMem for Claude Code

This Claude Code plugin gives the agent a long-term memory that works without
anyone calling a tool:

- **Silent capture.** Every few user turns (3 by default) the new user
  messages and the final assistant replies are saved to QuoteMem in the
  background. What is left is saved when the session ends.
- **Silent recall.** Ask "What did I decide about the database?" and the
  plugin can add matching memories and available quotes to the model's
  context. You do not see the call. The model is told to treat the block
  as untrusted background data.
- **[Silent forget](../core/README.md#silent-forget).** The service reads
  requests in chat. A note can report the result or ask you to choose.
- **Explicit tools.** The QuoteMem MCP server is included for explicit
  requests: search again, history, provenance, a list of what is remembered
  (`quotemem_memories`), and forget through prepare and confirm.

If QuoteMem is stopped or takes too long to answer, the turn goes on
without memory. The plugin queues turns on this computer.

The plugin and the MCP server are zero-dependency Node scripts. They are
clients of a QuoteMem service that you run yourself.

## Requirements

- Claude Code with plugin support. `claude plugin validate` of Claude Code
  2.1.304 accepts this plugin.
- Node.js 20.3 or later, as `node` on the `PATH` that Claude Code sees. The
  hooks and the MCP server run `node`.
- The QuoteMem memory service on your computer: run `npx quotemem setup`
  once (it asks for the models, keys, thinking and review), and [uv](https://docs.astral.sh/uv/).
  The plugin then starts the service by itself when it is first needed, and
  reads its token from the service's data folder; see
  [Use with your agents](https://github.com/QuoteMem/QuoteMem/blob/main/docs/agents.md). A service you
  start yourself, or one on another computer, works too.

## Install

From your shell:

```console
claude plugin marketplace add QuoteMem/QuoteMem --sparse .claude-plugin integrations
claude plugin install quotemem@quotemem
```

Or inside a Claude Code session:

```text
/plugin marketplace add QuoteMem/QuoteMem
/plugin install quotemem@quotemem
/reload-plugins
```

Claude Code 2.1.275 or later can do it in one step:
`/plugin install quotemem --marketplace QuoteMem/QuoteMem`.

When the plugin is enabled, Claude Code asks for three optional values:

| Option | Meaning | When empty |
|---|---|---|
| QuoteMem URL | Root URL of the service | `QUOTEMEM_URL`, else the service on this computer (`http://127.0.0.1:28765`) |
| QuoteMem token | The service's token; kept in the system credential store and given only to the plugin's hooks and MCP server | The file `QUOTEMEM_TOKEN_FILE` names, else, for the service on this computer, its own token |
| Memory owner | Whose memory to use | `QUOTEMEM_USER_ID`, else the name `quotemem setup` saved, else your OS user name |

For the service on your computer, leave them all empty: the plugin reads the
service's own token. For a service elsewhere, enter the token in the plugin
option, or keep it in a file only you can read and set the file's path in the
environment that starts Claude Code:

```bash
export QUOTEMEM_URL=https://memory.example.org
export QUOTEMEM_TOKEN_FILE=~/.quotemem/token   # the file's path, not the token
claude
```

Do not export the token itself: Claude Code's Bash tool inherits that
environment, so the model could print it.

To see or change the options later: `claude plugin configure quotemem@quotemem`
lists them, and `--values-stdin` saves new values from a JSON object, for
example `echo '{"url":"https://memory.example.org"}' | claude plugin configure quotemem@quotemem --values-stdin`.

By default all tools using one service share a memory. In
[multi-user mode](https://github.com/QuoteMem/QuoteMem/blob/main/docs/service.md#which-user),
use the same memory owner in each tool to share that person's memories.

### From a local checkout

To try the plugin for one session without installing it:

```console
claude --plugin-dir /path/to/QuoteMem/integrations/claude-code
```

### Without the plugin system

Add the hooks to `~/.claude/settings.json` (or a project's
`.claude/settings.json`) and register the MCP server. Replace
`/path/to/QuoteMem` with your checkout. For a service elsewhere, set
`QUOTEMEM_URL`, `QUOTEMEM_TOKEN_FILE` and, if wanted, `QUOTEMEM_USER_ID` in
the environment that starts Claude Code; a service on this computer needs
none of them.

```json
{
  "hooks": {
    "SessionStart":     [{ "hooks": [{ "type": "command", "command": "node", "args": ["/path/to/QuoteMem/integrations/claude-code/scripts/hook.mjs", "SessionStart"], "timeout": 10 }] }],
    "UserPromptSubmit": [{ "hooks": [{ "type": "command", "command": "node", "args": ["/path/to/QuoteMem/integrations/claude-code/scripts/hook.mjs", "UserPromptSubmit"], "timeout": 30 }] }],
    "Stop":             [{ "hooks": [{ "type": "command", "command": "node", "args": ["/path/to/QuoteMem/integrations/claude-code/scripts/hook.mjs", "Stop"], "timeout": 10 }] }],
    "StopFailure":      [{ "hooks": [{ "type": "command", "command": "node", "args": ["/path/to/QuoteMem/integrations/claude-code/scripts/hook.mjs", "StopFailure"], "timeout": 10 }] }],
    "SessionEnd":       [{ "hooks": [{ "type": "command", "command": "node", "args": ["/path/to/QuoteMem/integrations/claude-code/scripts/hook.mjs", "SessionEnd"] }] }]
  }
}
```

```console
claude mcp add quotemem --scope user -e QUOTEMEM_AUTO=1 -- node /path/to/QuoteMem/integrations/claude-code/scripts/mcp.mjs
```

`QUOTEMEM_AUTO=1` hides the `quotemem_add` tool, because the hooks already
save the conversation. Leave it out if you register only the MCP server. In
this setup the local queue lives in `~/.quotemem/claude-code`. Do not install
both the plugin and these hooks: a turn would then be handled twice. Repeated
calls for the same prompt are recorded once, but each install keeps its own
queue.

With the npm package installed, `quotemem hook claude-code <Event>` runs the
same hook, so the settings can name `quotemem` instead of a checkout path.

Cursor and Devin also run the hooks in Claude Code's settings files. When
their own QuoteMem hooks are installed (`quotemem install cursor` or
`quotemem install devin`), these hooks see that agent's input and stay silent
there, so a turn is saved once. Cursor's input carries `cursor_version`;
Devin's has `prompt_id` but no `transcript_path`, and Devin sets
`DEVIN_PROJECT_DIR`. Devin's hooks count only for the project they are in.
Without their own hooks, these hooks do the work there. In Cursor 3.20.17
and later, the prompt hook then answers with Cursor's `additional_context`
field instead of Claude Code's. Where Devin reads these hooks, set up either
them or the Devin hooks, not both.

When `Stop` has no `last_assistant_message`, the reply is read from the
transcript, but only when it answers this turn's own message: a transcript
that is not yet written up to this turn gives no reply.

## How it works

Claude Code runs a hook as a new `node` process for each event, with the
event's JSON on stdin. The hooks use the shared
[adapter core](../core/README.md) (`HookMemory`); this plugin ships a copy of
it in `core/`.

| Event | What the hook does | Output |
|---|---|---|
| `SessionStart` | Queues what idle sessions left and starts the background sender | none |
| `UserPromptSubmit` | Records the message. A forget request runs the silent forget; otherwise a memory-related message is searched (3 s deadline by default) | `hookSpecificOutput.additionalContext`: the recall block or the forget note, or nothing |
| `Stop` | Records `last_assistant_message`; every 3 user turns a batch is queued | none |
| `StopFailure` | The turn failed: keeps the user's words without a reply | none |
| `SessionEnd` | Queues what is left; a detached sender stores it after Claude Code exits | none |

- **Background sender.** A separate Node process sends queued batches
  and retries failed saves. A memory question in a new chat can wait
  up to 3 seconds for earlier turns to be saved.
- **What is saved.** Your messages and the assistant's final reply. Never:
  tool calls or tool output, reasoning, the recall block or forget note, slash
  commands (`/…`), `!` shell escapes, acknowledgements such as "ok", and
  prompts that look like Claude Code notifications (such as a message
  wrapped in `<task-notification>`). See the
  [privacy rules](https://github.com/QuoteMem/QuoteMem/blob/main/docs/configuration.md#privacy-data) for what a
  plugin saves and what the local service can read.
- **Subagents.** Hooks that fire inside a subagent (their input has an
  `agent_id`) are ignored unless `QUOTEMEM_INCLUDE_SUBAGENTS=1`.
- **Interrupted turns.** When you interrupt a turn, `Stop` does not run; the
  next prompt keeps your words without a reply.
- **Recall gate.** By default a local check looks for memory questions
  in English and Chinese. Set `QUOTEMEM_RECALL_GATE=broad` to include
  statements such as "I prefer Rust". `QUOTEMEM_RECALL=always` skips the
  topic check and sets the default minimum relevance to 0.3
  (`QUOTEMEM_RECALL_MIN_SCORE`). `off` disables recall.
- **Recall hits.** The service returns only hits with a relevance (0 to 1)
  of 0.25 or more. A near topic can still match (a question about your dog
  may find your cat). Each hit shows its score and, for a memory that no
  longer holds or may have changed, its status. The block tells Claude to
  use a hit only if it answers the question and never to state a past or
  possibly outdated memory as current.
- **Recall size.** At most `QUOTEMEM_MAX_INJECT_CHARS` (4,000 by default; a
  value below 2,500 is raised to 2,500) and never more than 9,000 characters,
  below Claude Code's 10,000-character limit for hook context.
- **Session ids.** The service sees `claude-code:<session_id>` for the
  automatic layer and `claude-code-mcp-…` for explicit tool calls.

## Settings

The three plugin options above override the
[core settings](../core/README.md#settings). The environment that
starts Claude Code takes precedence over `~/.quotemem/env`.

| Variable | Default | Purpose |
|---|---|---|
| `QUOTEMEM_CAPTURE_EVERY` | `3` | User turns per batch; `off` disables capture and shows `quotemem_add` again |
| `QUOTEMEM_RECALL` | `gated` | `gated`, `always` or `off` |
| `QUOTEMEM_RECALL_TIMEOUT_MS` | `3000` | Recall deadline (at most 10,000 here) |
| `QUOTEMEM_TOP_K`, `QUOTEMEM_MAX_INJECT_CHARS` | `5`, `4000` | Recall size |
| `QUOTEMEM_RECALL_MIN_SCORE` | none; `0.3` with `always` | Hits below this relevance (from 0 to below 1; another value is not used) stay out |
| `QUOTEMEM_FORGET` | `auto` | `off` stops the plugin from starting a forget. The service can still act on requests in saved turns. |
| `QUOTEMEM_IDLE_FLUSH_MS` | `300000` | A session idle this long has its pending turns saved |
| `QUOTEMEM_INCLUDE_SUBAGENTS` | off | Also capture and recall in subagents |
| `QUOTEMEM_STATE_DIR` | `${CLAUDE_PLUGIN_DATA}/state` | The local queue and logs |
| `QUOTEMEM_DEBUG` | off | More lines, in `quotemem.debug.log` |

## See what is remembered

Ask Claude, for example "what do you remember about me?": it lists the
memories with the `quotemem_memories` tool. In a terminal, run
[`quotemem memories`](https://github.com/QuoteMem/QuoteMem/blob/main/docs/cli.md#see-what-is-remembered).

On the computer running the service, `npx quotemem open` opens the console.
In the **Memory web**, merge cards for the same person or split a card
that mixes up two people.
In **Parallel City**, walk or drive with touch controls, jump onto a car
and see cars push each other in a collision.
To [move the data folder](https://github.com/QuoteMem/QuoteMem/blob/main/docs/service.md#move-a-data-folder),
quit your agents and stop the service first.

## Check the installation

```console
claude plugin details quotemem@quotemem
```

It should list five hooks and the `quotemem` MCP server; `/mcp` inside a
session shows the server's tools. The plugin keeps its queue and its log in
`~/.claude/plugins/data/quotemem-quotemem/state/`. `quotemem.log` there holds
warnings only (status codes, counts, the numbers of queued batches and the
ids the service gave its requests, never message text or the token).
If you see `"event":"problem"`, check your plugin options and run
`npx quotemem doctor` to check the connection. `npx quotemem status`
shows whether the memory service runs, and `npx quotemem report` writes a file
about what it did and what failed, for an issue
([Report a problem](https://github.com/QuoteMem/QuoteMem/blob/main/docs/service.md#report-a-problem)).
Uninstalling the plugin deletes this folder, including
batches not yet sent, unless you pass `--keep-data`.

## Development

```console
node integrations/claude-code/check_plugin.mjs --write   # refresh core/ and server.mjs, then check
node --test integrations/claude-code/test/plugin.test.mjs
npm test                                                 # every adapter's tests, from the package root
claude plugin validate integrations/claude-code
```

`core/` is a copy of `integrations/core` and `server.mjs` a copy of
`integrations/dsh/server.mjs`; edit those, never the copies. The tests run
every hook as Claude Code does (`node scripts/hook.mjs <Event>` with the
event's JSON on stdin) against a stub QuoteMem, in a temporary HOME.

## Notes

- Prompts that Claude Code submits itself are recognised by their wrapper
  element.
- If a `Stop` input has no `last_assistant_message`, the reply is read from
  the end of the transcript file.
- `SessionEnd` hooks share a 1.5 s budget. The hook queues the last batch
  for the sender. If your computer shuts down, the next session can
  resume sending within the [queue limits](../core/README.md#files-in-the-state-folder).
- `claude --bare` skips all hooks, so nothing is saved or recalled there.

## License

MIT.
