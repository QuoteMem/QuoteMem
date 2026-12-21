# Use with your agents

One npm package, `quotemem`, carries the agent adapters, the MCP server
and the command. The plugins share a local service. That service uses the
model providers you configure. The default setup uses one main user across
tools. Setup saves the name in `QUOTEMEM_USER_ID`.

Quick start (to run a clone instead, follow "From a clone" below):

1. Install the plugin for your agent (see the [install matrix](#install-matrix)).
2. Run this once:

   ```bash
   npx quotemem setup
   ```

   It asks which models the service calls, saves the settings to
   `~/.quotemem/service.env` (mode 600), and checks them with
   `quotemem check`. When the input is a terminal, a key shows one `*` per
   character as you type it. A key is never put on a command line. Three
   choices are offered:

   | Preset | Models | Trade-off |
   |---|---|---|
   | `default` (recommended) | The competition configuration: chat `deepseek-v4.1-flash-1017` with thinking at high effort, embeddings `qwen3.7-text-embedding` (1024 dimensions), both through Alibaba Cloud Model Studio (DashScope), one API key | Saving memories is slower: a large batch of corrections can take several minutes. Thinking tokens are billed as output tokens. |
   | `fast` | The same models and key, thinking off | Memories are saved in seconds. |
   | `custom` | Any OpenAI-compatible chat and embedding endpoints, models and keys; structured output `json_schema` or `json_object`; thinking off, high or the provider's default | Yours to choose |

   Then it asks the review, which decides whether a new memory repeats,
   updates or corrects a stored one (`--review` sets it without asking;
   saved as `QUOTEMEM_REVIEW`):

   | Review | What decides | Trade-off |
   |---|---|---|
   | `fast` | The local review rules of the competition submission; no review calls | The fastest and cheapest. A change of state said outright ("Hangzhou, not Beijing") retires the old memory. |
   | `standard` (default) | The chat model reviews only the new memories that may repeat, update or correct a stored one | Review calls only where they matter |
   | `full` | The chat model reviews every new memory | The slowest and most careful, with the most model calls |

   The review is fixed when the memory store is created: the service refuses
   to open a store with another one. To change it later, stop the service and
   rebuild the store into a new data directory
   (`npx quotemem stop`, then
   `npx quotemem rebuild --from ~/.local/share/quotemem --to ~/.local/share/quotemem-full --review full`),
   then run `npx quotemem setup --review full` and put
   `QUOTEMEM_DATA_DIR=~/.local/share/quotemem-full` in
   `~/.quotemem/service.env`. `npx quotemem status` shows the review.

   Both presets take a Model Studio API key from
   [bailian.console.aliyun.com](https://bailian.console.aliyun.com) (China
   region), and bill your own Model Studio account at its usual prices. Both
   models, DeepSeek included, are called through Model Studio, so a DeepSeek
   platform key or an international Model Studio key is refused there. The
   check ends with `Key works.`, or with the model that failed, the
   provider's error code (such as `401` or `Arrearage`, an overdue account)
   and a hint; the settings are saved either way. To
   switch later, run `npx quotemem setup` again (`--preset fast` skips the
   question), or edit a line of `~/.quotemem/service.env`: each
   `QUOTEMEM_*` value there overrides the preset, for example
   `QUOTEMEM_CHAT_REASONING=off` turns thinking off. For scripts,
   `npx quotemem setup --yes --preset default|fast|custom --review fast|standard|full` asks nothing and
   takes the keys from `QUOTEMEM_CHAT_API_KEY` and `QUOTEMEM_EMBED_API_KEY`
   (or `DASHSCOPE_API_KEY` for the presets); `npx quotemem setup --help`
   lists the options.
3. Done. When an agent first needs memory, its plugin starts the service in
   the background (`uvx --from quotemem==<plugin version> quotemem serve`,
   so [uv](https://docs.astral.sh/uv/) must be installed). With the [desktop
   app](desktop.md) on this computer, its own Python starts it instead
   ([Desktop apps](#desktop-apps)). That turn goes on
   without memory; the next ones use it. The first start downloads the
   service and can take a few minutes; `~/.quotemem/service.log` shows its
   progress.

   **Behind a proxy.** The started service keeps the proxy settings
   (`HTTPS_PROXY`, `NO_PROXY`) of the tool that starts it, and so do
   `quotemem setup` and `quotemem check`. If your proxy is only for PyPI and
   the model host must be reached directly, add that host to `NO_PROXY`, for
   example `NO_PROXY=127.0.0.1,localhost,.aliyuncs.com` for Model Studio.
   On Windows, with no proxy variable set, the service uses the system proxy
   only when that proxy is running, and never for hosts in the system's
   bypass list or for this computer.

The service keeps running after the agents exit, because they all share it.
`npx quotemem status` shows whether it runs, its pid, URL and log.
`npx quotemem stop` stops the service and its background senders. Agents
with automatic capture keep saving turns on this computer. The chat shows a
stopped notice and `npx quotemem status` and `npx quotemem doctor` give the
same instructions. Run `npx quotemem start` to resume. Setup, opening the
desktop app and an enabled sign-in launch also resume memory. To turn off
automatic starts before the service is first used, set `QUOTEMEM_AUTOSTART=0`
where the agents start. The plugins share one local service and start it
only for a service URL on this computer (`QUOTEMEM_URL` unset, or
`localhost`, `127.0.0.1` or `[::1]`).

### Starting 0.6.1 after an earlier release

From 0.6.1 or 0.6.2, stop the service, replace the program and restart the
agent: the new release opens the same data folder as it is. From 0.6.0 or
earlier, stop the old service, quit connected tools and set the old data
folder aside. Start the new release with an empty data folder. Replacing the
program leaves existing data in place. See [Start fresh](service.md#start-fresh) before
opening the new app. After setup, restart the agent so it loads the new
plugin. Use [import](service.md#import-past-conversations) for saved chats.

### Resuming after a pause on the same version

If you see “memory is stopped”, run `npx quotemem start`. Check
`npx quotemem status` and save a fresh turn. The background sender can now
send queued turns in order. Look for a fact you mentioned during the pause.

While stopped, each automatic-capture queue keeps up to 200 pending batches
per user and service by default (`QUOTEMEM_CAPTURE_QUEUE_MAX`), with up to
64 MiB of those batch files and a 30-day retention window. A normal batch
holds three turns, so 200 batches can hold about 600 ordinary turns. Large
turns can span batches, and closing a chat can save a smaller batch. The
queue makes room by discarding the oldest unsent batches and flags the loss
in the next supported chat notice. A paused queue is checked as turns are
queued and when it starts sending again. The quota covers Add batches and
excludes pending forget requests, batches sent without a confirmed result,
and partial turns still in session files. Separate agent profiles have
separate queues.

When a host can only attach context to a prompt, the agent relays the notice
in its next reply. Older Codex installations that use only `notify` write
the notice to the hook's stderr. Older Cursor hosts can attach a notice at
the start of a new chat, and a resumed print-mode chat may have no display
hook. In MCP-only clients, `quotemem_health` reports the pause and an
explicit Add says when a turn could not be saved.

**Where the plugins find the service.** The default local address is
`http://127.0.0.1:28765`. The plugin can discover a running local service from its
recorded address. To choose another address, set `QUOTEMEM_URL` where the agents
start. Run `quotemem doctor` to see the selected address.

**Two people signed in at once** on one computer (fast user switching,
remote desktop, a shared server) cannot both use port 28765. So before the
plugins, the MCP server and the `quotemem` commands send the token to a
service on this computer, they check who listens on its port. The service
must answer a fresh challenge at `GET /agent/listener` that only the
token's holder can answer, for the address and port it listens on. The
check carries no token and no content. Only a service that answers it gets
the token and the request, at the address the check reached: `localhost`
and `0.0.0.0` mean 127.0.0.1, `[::]` means ::1. When nothing listens,
nothing is sent. Without a token (a service set up but never started), no
content goes to a program on the port either.

So another person's service, or any other program that took the port
first, gets no token and no content; the second person gets no memory.
`npx quotemem doctor`, `npx quotemem status` and the plugins' log say so. Doctor and
status also read who owns the port, and name a port of that person's own
(20000–25999, from the user name and home folder). Put it in that person's
`~/.quotemem/env` (`QUOTEMEM_URL=http://127.0.0.1:<port>`) and in the
environment their Claude Code, Codex and DSH start in, and their plugins start
their own service there. Claude Code can also take the URL in its plugin's URL
option.
The first person keeps 28765.

**If several people use the computer at once**, give yourself a port of your
own as above, and start the service before you open your tools. The check
covers URLs whose host is `localhost` (also `localhost.` and names under it,
such as `app.localhost`), an address that starts with `127.`, `[::1]`,
`0.0.0.0` or `[::]`: use one of them, such as 127.0.0.1, for a service on this
computer (the plugins warn about a host name of this computer). Every request
that carries the token is checked again, and goes on the connection the check
went on, so a program that takes the port after the service stops, even
between the check and the request, gets neither the token nor the request.
The proof is keyed by the token: if you choose a token yourself, make it
long and random, as the service's own is.

A service reached through a forward to another port (`ssh -L 9000:127.0.0.1:28765`,
or a local proxy) proves itself for the port it listens on, not the one
the plugins connect to, so the plugins refuse it: forward to the same port
number (`ssh -L 28765:127.0.0.1:28765`), with `QUOTEMEM_URL` set to that
address; port 8765 of this computer is its own service's address (above). A
gateway on this computer that puts keys of its own in front of the service is
refused too.

No token needs to be copied: the service creates one in `<data-dir>/token` on
its first start, and every plugin reads it from there. The data folder is
`~/.local/share/quotemem`; a `QUOTEMEM_DATA_DIR` line in
`~/.quotemem/service.env` moves it. The started service takes its settings,
token and data folder from that file only, never from the environment of the
tool that happened to start it, so every tool gets the same service. Leave
`QUOTEMEM_TOKEN` unset for it (or put the same token in `service.env`), and
use the same `QUOTEMEM_URL`, or none, in every tool.

**Running the service yourself** still works: start
`uvx quotemem serve` (or `quotemem serve`) with the model settings of
[Run the HTTP service](service.md#run-the-http-service) in its environment. Only the
npm command reads `~/.quotemem/service.env`: `npx quotemem serve` and
`npx quotemem check` add its settings, while a plain `uvx quotemem serve` or
`quotemem serve` from pip does not. The plugins find a running service and start
nothing. Started by hand, it keeps its data in `~/.local/share/quotemem`, or
in `$XDG_DATA_HOME/quotemem` when that is set (`QUOTEMEM_DATA_DIR` moves it),
and the agents read its `<data-dir>/token` the same way, so they need no token
setting either.

**From a clone.** The automatic start and setup's check run
`uvx --from quotemem==<plugin version>`, the published package. To run a clone
instead (after `uv sync`), write the settings without the check, then check and
start the service from the clone with the same file:

```bash
node integrations/cli/quotemem.mjs setup --no-check
uv run --env-file ~/.quotemem/service.env quotemem check
uv run --env-file ~/.quotemem/service.env quotemem serve
```

Set `QUOTEMEM_AUTOSTART=0` where the agents start, so no plugin tries to
start the published service while yours is stopped.

**Do not export the token in the shell that starts an agent.** The agent's
own shell tool inherits that environment, so the model could print the token
with `env`. For a service on another computer, keep its token in a file that
only you can read, and point the agents at the file:

- **DSH, Claude Code and Codex** read `QUOTEMEM_URL` and
  `QUOTEMEM_TOKEN_FILE` (the file's path, not the token) from the environment
  they start in. Claude Code can instead keep the token in its plugin option,
  which goes only to the plugin's hooks and MCP server.
- **The other agents** often start hooks without your shell environment.
  They also read `~/.quotemem/env`:

  ```bash
  mkdir -p ~/.quotemem && chmod 700 ~/.quotemem
  # save the service's token, and nothing else, in ~/.quotemem/token; then:
  chmod 600 ~/.quotemem/token
  printf 'QUOTEMEM_URL=https://memory.example.org\nQUOTEMEM_TOKEN_FILE=~/.quotemem/token\n' > ~/.quotemem/env
  chmod 600 ~/.quotemem/env
  ```

A variable set in the environment wins over the file. `QUOTEMEM_TOKEN` itself
is still read when it is set, so unset it if an old setup exported it. The
adapters need Node 20.3 or later on `PATH`.

## Install matrix

In the tools marked "seamless" below, conversations are saved and recalled by
themselves, and "forget my ..." is carried out for you. Ask "what do you
remember about me?" in any of them.

For the rows that use `quotemem`, install the package once with
`npm install -g quotemem`. `quotemem install <tool>` only prints what it
would do; add `--write` to write the files. It never writes the token.
A file it changes keeps its permissions, is written through a symlink, and
its old text is kept as `<file>.quotemem.bak`.
`quotemem doctor` checks the settings, the token, the service, its
autostart and `uvx`; `quotemem doctor --compact` runs `uvx quotemem compact`,
which rewrites the stopped store without its free pages
([What stays in the store's files](forgetting.md)). The service's own
commands also run through this
command: `quotemem serve`, `check`, `memories`, `import`, `forget`, `place`, `phone`,
`cloud`, `export`, `rebuild`, `compact`, `delete-user`, `repair` and `bench` are handed
to `uvx quotemem` with their arguments and
the settings of `~/.quotemem/service.env`. `memories`, `delete-user` and
`repair` call the running service as the plugins do: with their
`QUOTEMEM_URL`, user and token, from the environment or `~/.quotemem/env`.
The token of `service.env`, or of the service's data folder, goes only to a
service on this computer, never to another one. The Python package installs a
command named `quotemem` too, which runs only the service commands. With both
installed, the first one on `PATH` answers; `npx quotemem` always runs the npm one.

| Agent | Install | Memory |
|---|---|---|
| DSH | `dsh plugin --profile quotemem add quotemem` (DSH installs plugins with [pnpm](https://pnpm.io), so `pnpm` must be on `PATH`), then start `dsh --profile quotemem` | seamless |
| Claude Code | `claude plugin marketplace add QuoteMem/QuoteMem --sparse .claude-plugin integrations`, then `claude plugin install quotemem@quotemem` | seamless |
| Codex CLI | `codex plugin marketplace add QuoteMem/QuoteMem --sparse .agents --sparse integrations/codex`, then `codex plugin add quotemem@quotemem`, then trust the hooks once with `/hooks` (without the plugin system: `quotemem install codex --write`) | seamless after the one-time trust |
| OpenCode 1.x, 2.x | `quotemem install opencode` prints the block to merge into `opencode.jsonc` | seamless |
| Gemini CLI | `quotemem install gemini` prints the `gemini extensions install` command | seamless |
| Cline (VS Code) | `quotemem install cline --write`, then turn on Enable Hooks | seamless |
| goose | `quotemem install goose --write`, then set `GOOSE_MOIM_MESSAGE_FILE` as it prints | seamless |
| OpenClaw | `quotemem install openclaw` prints the `openclaw plugins install` command | seamless |
| Cursor | `quotemem install cursor --write`, plus the rule it prints, in each project | Cursor CLI in interactive mode, 2026.11.19 and later: seamless through the turn hooks. Cursor CLI in print mode (`-p`): recall is a session-start digest plus the tools; each run's turns are saved at its end, from the chat's transcript that `sessionEnd` names; forget through the tools or when the conversation is saved; the MCP tools need `--approve-mcps --force`. Keep `QUOTEMEM_*` settings in `~/.quotemem/env`, which both the hooks and the MCP tools read. App 3.20.17 and later: per-turn recall through the prompt hook, and a note to the model for each forget. Every app version saves its turns through the turn hooks; on versions before 3.20.17, recall is a session digest plus the tools |
| Devin CLI and Desktop | `quotemem install devin --write` in each project | seamless; with Devin CLI 3000.5.20 and later, each turn is saved with the agent's reply |
| Continue | `quotemem install continue --write` in each project | through the tools: the model saves and searches, guided by a rule |
| WorkBuddy | the [desktop app](desktop.md), or `quotemem install workbuddy --write`; then Trust the server once in WorkBuddy ([Desktop apps](#desktop-apps)) | through the tools: the model saves and searches, guided by a rule |
| Claude Desktop | the [desktop app](desktop.md), or `quotemem install claude-desktop --write` | through the tools (the model decides) |
| Cherry Studio | the [desktop app](desktop.md) shows the entry to import, or `quotemem install cherry-studio` prints it | through the tools (the model decides) |
| Any other MCP client | command `quotemem-mcp` (stdio) | tools only |

**From a clone** (`git clone https://github.com/QuoteMem/QuoteMem.git`),
run `node integrations/cli/quotemem.mjs install <tool>` in place of
`quotemem install <tool>`. The files it writes then point at the clone. The
Claude Code and Codex marketplace commands read this GitHub repository, so
they need no npm package. DSH installs the bundle from npm, or from a packed
tarball of the clone (see the [DSH guide](../integrations/dsh/README.md)).

### Resuming a chat after a forget

Each tool keeps its own transcript. In OpenCode and DSH the plugin sends
previous message text, including replies, recall notes and tool results, to
your local QuoteMem service for a check before the model call. The service
returns only character positions. The plugin masks matches in the outgoing
copy. The current prompt and the saved chat stay as you wrote them.

Gemini CLI can mask matching text through `BeforeModel`. Non-text tool
parts stay in place. OpenClaw can mask matches in the outgoing request
when the plugin has model request and conversation access and permission
to modify the prompt. These checks also apply when you resume a chat.

The local check looks for the passage QuoteMem withheld and for names,
codes and other distinctive values in it. For example, if the passage
said “I live in Mossmead”, the check can mask “Mossmead” in an older
answer that said “Home is Mossmead”, even when the saved memory used
another name.

When the forget saved a translation index, the service can also match
a translated value and its relation in the same sentence. For example,
after forgetting “I speak Finnish”, it can mask “芬兰语” in “我会说芬兰语”
while keeping “我买了芬兰语字典” (I bought a Finnish dictionary). The
check runs locally without sending the chat to a model. It can miss
different descriptions of the same fact, such as “I never eat meat”
and “I’m a vegetarian”. Attachments and provider caches can also
carry the fact. The translation check skips messages over 8,192
characters and stops early on long chats to leave time for exact matches.

If the service on this computer does not answer in time, the plugin masks
what its last check found in messages that have not changed. It keeps keyed
digests and positions for this, never the text. A message it could not check
can still reach the model, and with a service on another computer there is
no check. Start a new chat to leave the whole transcript behind.

Other turn hooks can give a reminder in the same chat after a successful
automatic forget. Codex and Claude Code can show it directly. Cursor,
Cline, Devin and goose can pass an instruction to the model on the next
prompt. QuoteMem sends it once. The model can skip or repeat it.

With MCP alone, a successful confirmation asks the model to disregard the
forgotten details in earlier messages, recall notes, tool results and the
preview. Clients that support resources can read the same general advice
at `quotemem://guidance/forget`. It contains no chat or memory data.
The server cannot edit those messages, force the model to follow the
advice or intercept the next prompt. Your client may still send the
transcript to its model.

### Saving and recalling turns

"Seamless" means the agent's own hooks or plugin do the work: the
conversation is saved every few turns, memory questions get the relevant
quoted memories as hidden context, and "forget …" requests are carried out
and confirmed through a note to the model. The plugins read everyday
requests such as "forget Ben's name" and "could you please not remember my
phone number?" The done note counts related memories without quoting them
and counts reworded memories separately. A follow-up note reports any extra
removals from saving the request turn. The user calls no tool. When a
new chat starts, the same agent's other chats' unsent turns go out, and the
new chat's first question about memory waits up to 3 s for them to be
stored. For a chat's first turn, when the service has no earlier batch of
the user to complete first, it waits only for 0.8 s after the service saved
it: the service can search it by then.
What the user said in the last minutes in the same agent that the service
cannot search yet comes with a memory question too, read from the plugin's
own files and marked as said recently: its words are not stored yet (see
integrations/core/README.md, Recent messages). None comes for a user with
any forget on record, which the service says in each Search answer, nor
for a week after a forget made through the plugins on this computer, by
their hooks or their MCP servers.
When depends on whether the agent reports a chat's end:
- **Cursor and Cline** (a closed Cursor tab runs no session end, a closed
  console may run none; Cline has none): at the new chat's start (Cursor)
  and at its first prompt,
  every other chat with no turn running goes out at once. A fact said seconds
  before in a chat closed just now is then in the new chat's first memory
  question, from the service when it can search it within those 3 s, else as
  a recent message, unless a forget, a word of forgetting or a credential
  holds the recent messages back (a credential does not when the service
  keeps secrets, [Privacy data](configuration.md#privacy-data)). A chat whose turn still runs keeps its
  batch, and goes once it has been idle a minute.
- **Claude Code, Codex, Gemini CLI, Devin, goose, OpenCode, OpenClaw and
  DSH**: a closed chat goes out at its own session end. A new chat sends the
  other chats only once they have been idle a minute, at its start (Claude
  Code, Codex) or at any of its prompts in its first 10 minutes, so chats in
  use (many workers at once) keep their batches. A fact said seconds before
  in a chat left open goes out at the new chat's first hook after that chat
  has been idle a minute; until the service can search it, a memory question
  in the same agent gets it as a recent message, unless a forget, a word of
  forgetting or a credential holds the recent messages back.

Otherwise a chat's last turns go out when it ends, or before a forget. A
chat's last turns are saved once it has been idle for 5 minutes
(`QUOTEMEM_IDLE_FLUSH_MS`), with no further prompt. (On Windows, PowerShell
starts this background sender. When it cannot, the plugins start it directly,
and the turns are saved at the next prompt or session start;
`quotemem doctor` says which.) The MCP tools stay available for explicit requests: search, history,
provenance (the quoted evidence behind a memory), a list of what is
remembered (`quotemem_memories`) and a two-step forget.
When the service cannot be reached, the turns wait on disk and go out on a
later hook, after a retry delay of up to 5 minutes, or at once when a hook's
search reaches the service again. Turns queued when an agent's console is
closed also go out on a later hook.

For late captures, the plugins keep up to 200 keyed hashes per user and
service for one week. They match the request with differences in case,
spacing or punctuation. The files live in `~/.quotemem/forgotten` and,
when set, in `QUOTEMEM_STATE_DIR/forgotten`. Set `QUOTEMEM_STATE_DIR`
in `~/.quotemem/env` so the service and plugins can find the same files.

While earlier turns can still arrive, a plugin can need the request again
to catch a different wording. It keeps an encrypted copy with secrets
redacted. A hook or sender removes that copy after the queue and open
turns drain. A host that delivers a transcript only at the end can keep
it until that delivery. The first hook after a week removes expired
entries. The key lives alongside them, so protect your profile and its
backups. Files use mode 600 on macOS and Linux and the user profile's
access rights on Windows. Uninstall clears the replay files. Erasing a
user through the local service clears that user's files in the folders
the service knows.
A forget through the MCP tools is kept only next to an automatic-memory
plugin, once confirmed or when nothing matched. Without one, only the time
of such a forget is noted, with no words, so that the plugins on this
computer give no recent message for a week.

## Desktop apps

WorkBuddy, Claude Desktop and Cherry Studio have no hooks: they reach the
memory through the MCP tools, and their model decides when to call them. The
[desktop app](desktop.md) connects them from its setup page and needs no
Python, Node or terminal. With the npm package, the same targets are:

| Target | What `quotemem install <target> --write` does |
|---|---|
| `workbuddy` | Merges a `quotemem` server into `~/.workbuddy/mcp.json` (else `~/.workbuddy-ai/mcp.json`), and writes the rule `~/.workbuddy/rules/quotemem.md`, which tells WorkBuddy's model to search memory before answering and to save what should be remembered. WorkBuddy then asks you to Trust the server once. |
| `claude-desktop` | Merges a `quotemem` server into `claude_desktop_config.json` (`%APPDATA%\Claude`, or the Microsoft Store copy under `%LOCALAPPDATA%\Packages\Claude_*`, on Windows; `~/Library/Application Support/Claude` on macOS). Quit Claude Desktop fully and open it again. |
| `cherry-studio` | Writes nothing: prints the entry to paste in Settings > MCP Servers > Add Server > Import from JSON. |

The entry runs `<node> <package>/integrations/cli/quotemem.mjs mcp` with
`QUOTEMEM_AUTO=0`, so the tools include `quotemem_add`, and carries the
description "QuoteMem (added by the QuoteMem installer)". A file is written
only when the app's folder exists. Everything else in it is kept, its first
original is kept as `<file>.quotemem.bak`, and a file that is not plain JSON
is never rewritten: the entry is printed to add by hand. Each write is
recorded in `~/.quotemem/connected.json`.

- `quotemem install <target> --remove --write` (`workbuddy`, `claude-desktop`,
  `cursor`) takes out QuoteMem's entry only while it is unchanged, and the
  WorkBuddy rule only while it is the one QuoteMem wrote; for Cursor it also
  takes out QuoteMem's own hooks, and no others.
- `quotemem install --remove --all --write` removes every recorded entry.
- `quotemem install --detect [--json]` lists the apps found, with the file,
  the entry and whether it is connected.

The desktop app adds four commands to the same `quotemem` command:

- `quotemem setup --ui` opens the setup page: the models, the key and its
  check, the review, the apps to connect and sign-in start, in Chinese or
  English, on `127.0.0.1` for this session only.
- `quotemem start` starts the memory service now and waits until it is ready.
  It exits 3 when nothing is set up yet.
- `quotemem autostart on|off|status` adds or removes the desktop app's
  sign-in entry: the `QuoteMem` value of the Windows `Run` key, or the
  LaunchAgent `io.github.quotemem.start.plist` on macOS. `off` removes only an
  entry that starts QuoteMem.
- `quotemem uninstall [--json | --summary]` (the Mac app only, run with its
  own Node) does what the setup page's Uninstall button does, without
  asking: it turns the sign-in item off, takes out the app entries this app
  wrote, stops the service, deletes `~/.quotemem/runtime.json`, and moves
  QuoteMem and QuoteMem Settings to the Trash. The sign-in item and the service of another QuoteMem copy that still
  exists are kept; memories and settings stay. It exits 0 when done, 1 when a
  step failed (then nothing is moved), and 5 when an app could not be moved
  (Finder then shows it). `--summary` prints a short Chinese and English
  summary for a dialog (`QuoteMem --remove` shows it). On Windows,
  `Uninstall QuoteMem.exe` does this.

**One service for both.** When the desktop app has started once, it records
its Python in `~/.quotemem/runtime.json`. The npm plugins of the same release
on that computer then start the service with that Python instead of `uvx`, so
they need no uv and never start a second service. A plugin of another release
uses `uvx` as before.

### Codex in the ChatGPT desktop app

On macOS, Codex in the ChatGPT app uses the same `~/.codex` as the Codex
CLI. Install the QuoteMem plugin with the Codex commands in the
[install matrix](#install-matrix). If you have only the app, run those
commands with its bundled executable at
`/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex`.
Both the hooks and the MCP server need `node` on the app's PATH.

In ChatGPT, open **Settings** > **Hooks** > **From Plugins** > **QuoteMem**
and choose **Trust all**. Codex starts running the hooks after they are
trusted. The trust is saved in `~/.codex/config.toml` and also applies
in the CLI. If turns are missing, check `~/.codex/quotemem/quotemem.log`.

To keep the app's memories apart from those of Codex started by another
launcher, start the shared service with `QUOTEMEM_MULTI_USER=1` (or
`quotemem serve --multi-user`). For a service the plugins start, add the
setting to `~/.quotemem/service.env` and restart the service. Set a different
`QUOTEMEM_USER_ID` in each launcher's environment. For Orca, set it in the
environment Orca passes to Codex. For ChatGPT on macOS, run
`launchctl setenv QUOTEMEM_USER_ID <id>` and quit and reopen the app. The
setting lasts until you log out. A launcher with no override uses the
name saved by QuoteMem setup, or your OS user name.

## Agent support at a glance

| Agent | Silent capture | Silent recall | Silent forget | MCP tools |
|---|---|---|---|---|
| DSH | yes | yes | yes, with a note to the model | yes |
| Claude Code | yes | yes | yes, with a note to the model | yes |
| Codex CLI | yes, after a one-time `/hooks` trust | yes | yes, with a note | yes |
| OpenCode 1.x and 2.x | yes | yes | yes, with a note | yes |
| Gemini CLI | yes | yes | yes, with a note | yes |
| Cline (VS Code) | yes, once hooks are turned on | yes | yes, with a note | yes |
| goose | yes | yes, through its context file | yes, with a note | yes |
| Devin CLI and Desktop | yes; with Devin CLI 3000.5.20 and later, with the agent's reply | yes | yes, with a note | yes |
| OpenClaw | yes | yes | yes, with a note | yes |
| Cursor | CLI print mode: at the end of each run, from the chat's transcript; CLI interactive mode and app: each turn | CLI interactive mode: yes, 2026.11.19 and later; app: yes, 3.20.17 and later; everywhere, a session-start digest, and the model can search | CLI print mode: when the conversation is saved, without a note, or through the tools; CLI interactive mode: with a note; app 3.20.17 and later: with a note | yes |
| Continue | no | no | no | yes, with a rule (the model decides) |
| WorkBuddy | no | no | no | yes, with a rule (the model decides) |
| Claude Desktop, Cherry Studio | no | no | no | yes |
| Any other MCP client | no | no | no | yes |

Cursor's per-turn recall uses `additional_context` on its prompt hook.
Cursor and Devin also run the hooks in Claude Code's settings files; when
their own QuoteMem hooks are installed, those Claude Code hooks stay silent
inside them, so a turn is saved once. Where Devin reads the Claude Code
hooks, set up either those hooks or the Devin hooks, not both.

## Where each adapter lives

| Folder | What it is | Guide |
|---|---|---|
| [`integrations/dsh`](../integrations/dsh) | DSH bundle: automatic memory plugin, MCP server and skill | [README](../integrations/dsh/README.md) |
| [`integrations/claude-code`](../integrations/claude-code) | Claude Code plugin: hooks and MCP server | [README](../integrations/claude-code/README.md) |
| [`integrations/codex`](../integrations/codex) | Codex plugin, and `install.mjs` for a setup without plugins | [README](../integrations/codex/README.md) |
| [`integrations/opencode`](../integrations/opencode) | OpenCode plugin for 1.x and 2.x | [README](../integrations/opencode/README.md) |
| [`integrations/hooks`](../integrations/hooks) | One hook program for Gemini CLI, Cursor, Cline, goose and Devin; the OpenClaw plugin; Continue | [README](../integrations/hooks/README.md) |
| [`integrations/core`](../integrations/core) | The zero-dependency code every adapter shares, and the guide to writing a new adapter | [README](../integrations/core/README.md) |
| [`integrations/cli`](../integrations/cli) | The `quotemem` command: `setup`, `status` and `stop` of the local service, plugin setup, and the service commands through `uvx quotemem` | `quotemem --help` |

The package's entry points:

- bins: `quotemem`, `quotemem-mcp` (the MCP server) and `quotemem-hook`
  (the hook program for Gemini CLI, Cursor, Cline, goose and Devin);
- `quotemem hook <agent> <event>` runs the hook for `claude-code`, `codex`,
  `gemini`, `cursor`, `cline`, `goose` or `devin`;
- subpath exports: `quotemem/dsh` (also the package's main entry, for DSH),
  `quotemem/core`, `quotemem/opencode` and `quotemem/openclaw`.

The adapters and the MCP server run on Node 20.3 or later and have no
dependencies. DSH itself needs DSH 0.1.2-rc.1 or later (no upper bound), with
its own prerequisites (Node 24 and pnpm).
