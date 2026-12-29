# Use with your agents

[On 0.6.9 or earlier? Update by hand once more.](#update-quotemem)

One npm package, `quotemem`, carries the agent adapters, the MCP server
and the command. The plugins share a local service. That service uses the
model providers you configure. The default setup uses one main user across
tools. Setup saves the name in `QUOTEMEM_USER_ID`. Different names still
share that user's memories unless you enable [multi-user mode](service.md#which-user).

Agents search your memory by default. To search a dataset, name it in the
request, for example “Search the Work dataset for the release date.”
The agent passes `dataset: "Work"` to `quotemem_search` for that call only.
The full name, `dataset:Work`, means the same dataset.
Results come from that dataset alone. An empty result stays empty.
A search never changes where later turns are saved.

Every hook and MCP server reads `~/.quotemem/env` (up to 64 KiB, UTF-8).
Set `QUOTEMEM_ENV_FILE` to use another file. Give one setting as `NAME=value` per line.
Blank lines and lines starting with `#` are ignored. The agent's environment
wins over the file. Claude Code's URL, token and memory name options win
over both. Setup keeps the other lines when it saves your name. Run
`npx quotemem doctor` to check settings. An unreadable line or an unknown
switch value does not stop your agent. A name that is no setting does
nothing, and the doctor names it. If the whole file cannot be read (over
64 KiB, no text in UTF-8 or marked UTF-16, or no permission), the agents
save and search nothing until it can. So do they while the memory name
(`QUOTEMEM_USER_ID`) is not UTF-8. Restart the agent after editing.

`QUOTEMEM_STATE_DIR` selects the plugin's folder for queues and logs.
It does not move files. `QUOTEMEM_DEBUG=1` adds diagnostic
events in `quotemem.debug.log`. `QUOTEMEM_CURSOR_PROMPT_CONTEXT` accepts `auto`, `on` and `off`.
For MCP, `QUOTEMEM_SESSION_ID` sets the session, `QUOTEMEM_TIMEOUT_MS`
the tool deadline, and `QUOTEMEM_AUTO=1` hides Add during automatic capture.
Change service settings on the computer running the service.

Before storing a message, a plugin asks the local service whether to keep
privacy data. If it cannot reach the service it uses the last answer, or
Off if it has none. See [Privacy data](configuration.md#privacy-data) for what the plugin
masks, what waits on disk and what the local service reads as typed.

The plugin log contains event names, codes, counts and request IDs. It keeps
two files of up to 256 KiB each. Each file has ten equal faults of a day, and
one line that counts the others. The npm command `quotemem report` includes
up to 1,000 validated plugin records, a part from each agent. Read the
report before sharing it.

Quick start (to run a clone instead, follow "From a clone" below):

1. Install the plugin for your agent (see the [install matrix](#install-matrix)).
2. Run this once:

   ```bash
   npx quotemem setup
   ```

   It asks which models the service calls, saves the settings to
   `~/.quotemem/service.env` (mode 600), and checks them with
   `quotemem check`. When the input is a terminal, a key shows one `*` per
   character as you type it. A key is never put on a command line. Four
   choices are offered:

   | Preset | Models | Trade-off |
   |---|---|---|
   | `default` (recommended) | The competition configuration: chat `deepseek-v4.1-flash-1017` with thinking at high effort, embeddings `qwen3.7-text-embedding` (1024 dimensions), both through Alibaba Cloud Model Studio (DashScope), one API key | Saving memories is slower: a large batch of corrections can take several minutes. Thinking tokens are billed as output tokens. |
   | `fast` | The same models and key, thinking off | Asks for no thinking from the first call. |
   | `custom` | Your own OpenAI-compatible chat and embedding models | Yours to choose |
   | `local` | The chat model and key of `fast`, with [embeddings on this computer](configuration.md#embeddings-on-this-computer) | About 665 MB to download once |

   With `custom` you choose the endpoints, keys and structured output
   (`json_schema` or `json_object`). You can ask for no thinking immediately
   or when detected, or choose high effort.

   Once models are saved, a fifth choice keeps them, and Enter takes it.

   Then it asks the [review](configuration.md#review), which decides whether a
   new memory repeats, updates or corrects a stored one: `fast` (local rules
   only), `standard` (the default) or `full` (the chat model reviews every new
   memory). It is fixed when the memory store is created. Last it asks the
   [memory name](service.md#which-user). `--review` and `--user` answer both
   without a question. `npx quotemem status` shows what the running service uses:
   its models, and its review when it is not `standard`.

   Every preset but `custom` takes a Model Studio API key from
   [bailian.console.aliyun.com](https://bailian.console.aliyun.com) (China
   region), and bills your own Model Studio account at its usual prices. The
   models, DeepSeek included, are called through Model Studio, so a DeepSeek
   platform key or an international Model Studio key is refused there. The
   check ends with `Key works.`, or with the model that failed, the
   provider's error code (such as `401` or `Arrearage`, an overdue account)
   and a hint; the settings are saved either way. To
   switch later, change the models in the memory console, or run `npx quotemem
   setup` again (`--preset fast` skips the question), then `npx quotemem stop`
   and `npx quotemem start`. A line of `~/.quotemem/service.env` works, too:
   each `QUOTEMEM_*` value there overrides the preset, for example
   `QUOTEMEM_CHAT_REASONING=off` asks for no thinking from the first call.
   With `--chat-reasoning default` (`none`), QuoteMem first sends no thinking
   parameter. If a reply shows thinking, QuoteMem learns how to turn it off
   for that model. Models chosen in the console take precedence over a
   manual edit to `service.env`. Setup normally clears that choice and
   warns if it remains. For scripts,
   `npx quotemem setup --yes --preset default|fast|custom|local --review fast|standard|full` asks nothing and
   takes the keys from `QUOTEMEM_CHAT_API_KEY` and `QUOTEMEM_EMBED_API_KEY`
   (or `DASHSCOPE_API_KEY` for the presets); `npx quotemem setup --help`
   lists the options.
3. When an agent first needs memory, its plugin starts the service in
   the background. It uses the [desktop app](desktop.md)'s Python if the
   releases match. Otherwise it runs
   `uvx --from quotemem==<selected version> quotemem serve` with
   [uv](https://docs.astral.sh/uv/). The first download can take a few
   minutes. Check `~/.quotemem/service.log` for progress. Turns can go on
   without memory until the service answers.
   When the service stops because of a line in `service.env`, the
   agent is told which, once. `npx quotemem start`, `npx quotemem status` and
   `npx quotemem doctor` say why the service stopped, or which model it waits
   for, and what to do.

   **Behind a proxy.** The started service keeps the proxy settings
   (`HTTPS_PROXY`, `NO_PROXY`) of the tool that starts it, and so do
   `quotemem setup` and `quotemem check`. If your proxy is only for PyPI and
   the model host must be reached directly, add that host to `NO_PROXY`, for
   example `NO_PROXY=127.0.0.1,localhost,.aliyuncs.com` for Model Studio.
   [What Windows does](desktop.md#behind-a-proxy) without a proxy variable.

Run `npx quotemem open` on the computer running the service to see the
memory console. In the **Memory web**, open a person's card to merge two
cards for the same person or split a card that mixes up two people.
In **Parallel City**, turn on **Free walk**. Use the touch controls to
walk or drive. Tap **Jump** or press Space to jump onto a car. Cars can
push each other in a collision. In a mapped place, walkers adjust their
feet to the ground under each shoe as they turn and cross slopes.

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

### Update QuoteMem

**On 0.6.9 or earlier, update by hand once more.** Let imports and forget
requests finish. Quit the connected tools. Keep the
[existing data folder](service.md#start-fresh) from 0.6.1 onward in place.

For a global npm installation, run the following commands.

```bash
npm install -g quotemem@latest
quotemem start
quotemem status
```

Without a global install, run `npx quotemem@latest start` and
`npx quotemem@latest status`. The new start stops the older managed service
normally and waits for the new one to answer. Check the version in
`status`. If the old managed service is still running, stop it with
`npx quotemem@latest stop`, then start again. If you run `quotemem serve`
yourself, stop it, update the Python package and start it again. For the
[desktop app](desktop.md), replace the app once.

**From 0.7.0**, QuoteMem checks the public npm version daily. The check
sends no identifier, usage counts or memory content. QuoteMem prepares
a newer release in the background and switches when memory is idle.
Automatic updates wait until the latest release is at least 24 hours old
and skip deprecated releases. In **Settings → Service**, see the last
check and release notes or turn off **Automatic updates**. You can also
run `quotemem settings set auto_update off`. The [npm commands](cli.md#check-for-updates)
still let you check and update by hand with the switch off.

Automatic updates leave a stopped service alone. Update by hand if you
disabled automatic starts, started the service yourself or use a Git
checkout. For a remote service, update it on the computer that runs it.

**Update the plugin inside each tool too.** An old plugin can use a newer
running service but can still start its old version. QuoteMem's switch
controls its own updater. Tools manage their installed files separately.

- In [Claude Code](https://code.claude.com/docs/en/plugins/install), open
  `/plugin`, choose **Marketplaces**, select **quotemem** and turn on
  auto-update. Only you can enable it. The manual commands are below.
- For a [Codex marketplace install](https://developers.openai.com/plugins/build/plugins),
  upgrade by hand. Restart Codex and review the hooks in `/hooks`.
- For [OpenCode 2](https://opencode.ai/docs/plugins), run
  `quotemem install opencode`. Replace the existing plugin entry with
  the printed npm range (for example `quotemem@0.x`) so OpenCode can
  refresh it. Keep the MCP command. A local folder also works if you
  update it yourself. Use the folder for OpenCode 1.
- From QuoteMem 0.7.0, install the [Gemini CLI](https://geminicli.com/docs/extensions/reference/)
  extension from GitHub for automatic updates. To switch from a local
  copy, run `gemini extensions uninstall quotemem` first.

  ```bash
  gemini extensions install https://github.com/QuoteMem/QuoteMem --auto-update
  ```

  To keep a local copy, update your npm package or checkout first.
  Then run `gemini extensions update quotemem`. Local folders do not
  support `--auto-update`.

```bash
claude plugin marketplace update quotemem
claude plugin update quotemem@quotemem
codex plugin marketplace upgrade quotemem
copilot plugin marketplace update quotemem
copilot plugin update quotemem@quotemem
dsh plugin --profile quotemem add quotemem@latest
# For OpenClaw with a global npm install
openclaw plugins install "$(npm root -g)/quotemem/integrations/openclaw" --force
openclaw gateway restart
```

Run only the commands for your tools. Restart tools and MCP servers
that already loaded the plugin. OpenClaw and DSH can load a newer
module at registration only if their loader can `require` ES modules.
Otherwise they use the copy you installed.

### Resuming after a pause on the same version

If you see “memory is stopped”, run `npx quotemem start`. It wakes the
senders for your user and store, even if the agent has closed. Check
`npx quotemem status` and look for a fact you mentioned during the pause.

Each plugin state folder has a queue for each user and store. For a
remote service the queue uses the service address. By default
the sender keeps up to 10,000 unsent batches (`QUOTEMEM_CAPTURE_QUEUE_MAX`).
A batch usually holds three turns. Large turns can span batches, and a
chat can end with a smaller batch.

While stopped, the queue also limits these files to 64 MiB and 30 days.
It checks as turns arrive and when sending resumes. It keeps the newest
batches that fit and reports a loss in the next supported chat notice.
Pending forgets, batches being sent or already accepted, and turns still
in session files do not count towards the size limits.

When a host can only attach context to a prompt, the agent relays the notice
in its next reply. Older Codex installations that use only `notify` write
the notice to the hook's stderr. Older Cursor hosts can attach a notice at
the start of a new chat, and a resumed print-mode chat may have no display
hook. In MCP-only clients, `quotemem_health` reports the pause and an
explicit Add says when a turn could not be saved.

**Where the plugins find the service.** The default local address is
`http://127.0.0.1:28765`. The plugin can discover a running local service from its
recorded address. To choose another address, set `QUOTEMEM_URL` in
`~/.quotemem/env`, or in the environment the agents start in, which wins. Run
`quotemem doctor` to see the selected address.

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
`~/.quotemem/env` (`QUOTEMEM_URL=http://127.0.0.1:<port>`) and their plugins start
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
address. Port 8765, the default of releases before 0.4.0, always means the
service of this computer itself. A gateway on this computer that puts keys of
its own in front of the service is refused too.

By default, the local service creates `<data-dir>/token` on its first start.
Every plugin reads it there. Leave `QUOTEMEM_TOKEN` unset and use the same
`QUOTEMEM_URL`, or none, in every tool. When a plugin starts the service,
the model settings and data folder come from `~/.quotemem/service.env`.
The default folder is `~/.local/share/quotemem`, or
`$XDG_DATA_HOME/quotemem` if you set `XDG_DATA_HOME` in that file.

**[Moving a data folder](service.md#move-a-data-folder).** For a service
started by plugins, quit the agents and run `npx quotemem stop`.
Move the whole folder, set `QUOTEMEM_DATA_DIR`
in `~/.quotemem/service.env` to its new absolute path and run
`npx quotemem start`. Let the checks finish before reopening the agents.
Run `npx quotemem doctor` to check for waiting saves. They can follow the
move on this account if QuoteMem already recorded the store at its old
location. Plugin queues stay on the computer where the messages were sent.

**Running the service yourself** still works: start
`uvx quotemem serve` (or `quotemem serve`) with the model settings of
[Run the HTTP service](service.md#run-the-http-service) in its environment. Only the
npm command reads `~/.quotemem/service.env`: `npx quotemem serve` and
`npx quotemem check` add its settings, while a plain `uvx quotemem serve` or
`quotemem serve` from pip does not. The plugins find a running service and start
nothing. Started by hand, it keeps its data in `~/.local/share/quotemem`, or
in `$XDG_DATA_HOME/quotemem` when that is set. `QUOTEMEM_DATA_DIR` selects
another folder. Make sure the plugins point to that same folder. If you
ran setup, they still look for the token in the folder set by `service.env`.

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
with `env`. For a service on another computer, keep its token in a file
only you can read, such as `~/.quotemem/token`. Add or update these two
lines in `~/.quotemem/env`, keeping your other settings.

```text
QUOTEMEM_URL=https://memory.example.org
QUOTEMEM_TOKEN_FILE=~/.quotemem/token
```

On macOS or Linux, run `chmod 700 ~/.quotemem` and
`chmod 600 ~/.quotemem/token ~/.quotemem/env`. Claude Code can also keep
the token in its plugin option, which goes only to its hooks and MCP server.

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
A file it changes keeps its permissions and is written through a symlink; its
text from before QuoteMem was in it is kept as `<file>.quotemem.bak`.
[Remove QuoteMem](#remove-quotemem) says how to take it out again.
`quotemem doctor` checks the settings, the token, the service, its
autostart and `uvx`. After a rebuild, it reports any changes to people
that QuoteMem could not apply again. `quotemem doctor --compact` runs
`quotemem compact`, which rewrites the stopped store without its free pages
([What stays in the store's files](forgetting.md#what-stays-in-the-stores-files)). The service's own
commands also run through this
command: `quotemem serve`, `check`, `settings`, `remove-kept`, `memories`, `import`, `forget`,
`place`, `phone`, `cloud`, `export`, `rebuild`, `compact`, `delete-user`, `repair`, `report` and
`bench` run through the matching Python package with their arguments and
the settings of `~/.quotemem/service.env`. The command uses the matching
desktop app's Python when available, otherwise `uvx`. Commands that need
extras such as `bench` use `uvx`.
If uv cannot get the service,
`check` and `report` show its error and what the first run needs. Connect to
the network. If your Python is older than 3.12, run `uv python install 3.12`.
Then try again.

`memories`, `import`, `forget`, `phone`, `place`,
`settings`, `remove-kept`, `cloud`, `delete-user` and `repair` call the running service as the
plugins do: with their `QUOTEMEM_URL`, user and token, from the environment or `~/.quotemem/env`.
The token of `service.env`, or of the service's data folder, goes only to a
service on this computer, never to another one. For another data folder than
that service has (`--data-dir`, or `QUOTEMEM_DATA_DIR` in the shell when
`service.env` leaves it unset), they use that folder's address and token
unless the shell overrides them. The Python package installs a
command named `quotemem` too, which runs only the service commands. With both
installed, the first one on `PATH` answers; `npx quotemem` always runs the npm one.

| Agent | Install | Memory |
|---|---|---|
| DSH | `dsh plugin --profile quotemem add quotemem` (DSH installs plugins with [pnpm](https://pnpm.io), so `pnpm` must be on `PATH`), then start `dsh --profile quotemem` | seamless |
| Claude Code | `claude plugin marketplace add QuoteMem/QuoteMem --sparse .claude-plugin integrations`, then `claude plugin install quotemem@quotemem` | seamless |
| Codex CLI | `codex plugin marketplace add QuoteMem/QuoteMem --sparse .agents --sparse integrations/codex`, then `codex plugin add quotemem@quotemem`. Without the plugin system, use `quotemem install codex --write`. | seamless after you trust the hooks with `/hooks`. Repeat after updates. |
| OpenCode 1.x, 2.x | `quotemem install opencode` prints the block to merge into `opencode.jsonc` | seamless |
| Gemini CLI | `quotemem install gemini` prints the GitHub and local install commands | seamless |
| Cline (VS Code) | `quotemem install cline --write`, then turn on Enable Hooks | seamless |
| goose | `quotemem install goose --write`, then set `GOOSE_MOIM_MESSAGE_FILE` as it prints | seamless |
| OpenClaw | `quotemem install openclaw` prints the `openclaw plugins install` command | seamless for the owner. [Separate channel senders](../integrations/hooks/README.md#openclaw) need multi-user mode. |
| Cursor | `quotemem install cursor --write`, plus the rule it prints, in each project | Cursor CLI in interactive mode, 2026.11.19 and later: seamless through the turn hooks. Cursor CLI in print mode (`-p`): recall is a session-start digest plus the tools; each run's turns are saved at its end, from the chat's transcript that `sessionEnd` names; forget through the tools or when the conversation is saved; the MCP tools need `--approve-mcps --force`. Keep `QUOTEMEM_*` settings in `~/.quotemem/env`, which both the hooks and the MCP tools read. App 3.20.17 and later: per-turn recall through the prompt hook, and a note to the model for each forget. Every app version saves its turns through the turn hooks; on versions before 3.20.17, recall is a session digest plus the tools |
| Devin CLI and Desktop | `quotemem install devin --write` in each project | seamless; with Devin CLI 3000.5.20 and later, each turn is saved with the agent's reply |
| GitHub Copilot CLI | after `quotemem setup`: `copilot plugin marketplace add QuoteMem/QuoteMem`, then `copilot plugin install quotemem@quotemem` | the model saves and searches through MCP tools, guided by the plugin's skill |
| [Continue](#continue-cli) | `quotemem install continue --write` per project | MCP tools |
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

### Continue CLI

From the project folder, run `cn --mcp ./.continue/mcpServers/quotemem.yaml`
to load the tools. You can leave out the flag if your active configuration
already includes the server. Seeing the rule alone does not tell you the
tools are available.

### Remove QuoteMem

```bash
quotemem stop
quotemem install --remove --all --write
npm uninstall -g quotemem
```

The second command takes QuoteMem out of every file that
`quotemem install <tool> --write` wrote: its hooks, its MCP server and its own
files, with what you changed in them. Your other entries stay, and so do the
entries of another copy of QuoteMem that still works. A file that held nothing
but QuoteMem is deleted. Without `--write` the command shows what it would do.
For one tool, run `quotemem install <tool> --remove --write`.

It checks the files in `~/.quotemem/connected.json` and each tool's usual
place. For older installs missing from the list, `--remove --all` also
checks folders you name with `--project DIR` (Devin and Continue),
`--dir DIR` (Cline hooks) and `--codex-home DIR` (Codex).
To remove only Devin or Continue, run
`quotemem install devin --remove --write` (or `continue`) in the project,
or name the folder with the option that set it up.

For Cursor, the command leaves the rule you copied by hand in place.
Remove `.cursor/rules/quotemem.mdc` in each project where you no longer
use QuoteMem. Save any edits you need first.

A plugin that the tool installed itself is removed there.
`quotemem install <tool> --remove` prints how:

| Tool | Remove it |
|---|---|
| Claude Code | `claude plugin uninstall quotemem@quotemem`, then `claude plugin marketplace remove quotemem` |
| Codex CLI, as a plugin | `codex plugin remove quotemem@quotemem`, then `codex plugin marketplace remove quotemem` |
| DSH | `dsh plugin --profile quotemem remove quotemem` |
| Gemini CLI | `gemini extensions uninstall quotemem` |
| OpenClaw | `openclaw plugins uninstall quotemem` |
| OpenCode | take the two QuoteMem entries out of `opencode.jsonc` |
| Cherry Studio | delete `quotemem` in Settings > MCP Servers |

Your memories stay in `~/.local/share/quotemem` and your settings, with the
model keys, in `~/.quotemem`. A plugin can keep messages that it has not sent
outside them, in `~/.codex/quotemem` or the `quotemem` folder of a DSH profile
for example; the second command names the ones it finds. To remove
everything, delete all of these; the data folder needs
[its own command](service.md#quickstart-quotemem-serve). `uv` keeps the
downloaded service in its cache, which `uv cache clean` empties for every
program.
The desktop app has an uninstaller of its own ([Desktop app](desktop.md)).

### Resuming a chat after a forget

Each tool keeps its own transcript. In OpenCode and DSH the plugin sends
previous message text, including replies, recall notes and tool results, to
your local QuoteMem service for a check before the model call. The service
returns only character positions. The plugin masks matches in the outgoing
copy. The current prompt and the saved chat stay as you wrote them.
The service reuses the local check while the store is unchanged. A forget
or user deletion clears the cached check and session labels immediately.

Gemini CLI can mask matching text through `BeforeModel`. Non-text tool
parts stay in place. OpenClaw can mask matches in the outgoing request
when you allow the plugin
[model requests](../integrations/hooks/README.md#openclaw).
These checks also apply when you resume a chat.

The local check looks for the passage QuoteMem withheld and for names,
codes and other distinctive values in it. For example, if the passage
said “I live in Mossmead”, the check can mask “Mossmead” in an older
answer that said “Home is Mossmead”, even when the saved memory used
another name.

When the forget saved a translation index, the service can also match
a translated value and its relation in the same sentence. For example,
after forgetting “I speak Finnish”, it can mask the word for Finnish in
a Chinese translation of that sentence while keeping the translation of
“I bought a Finnish dictionary”. The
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

A seamless plugin saves turns in batches and can give the model quoted
memories when you ask about the past. You can ask it to forget in chat.
A note can tell the model what happened or
[ask you to choose](forgetting.md#answer-a-question-in-chat).

When you ask to forget during a running turn, the plugin sends your
earlier words first. The order comes from the prompts in this chat.
If the check takes too long, the sender can still do this while the
turn is open. If the turn has ended, the service checks its saved messages.

A new chat can send unsaved turns from other chats in the same agent.
If the first prompt asks about memory, it waits up to 3 s for those
batches. See [how the hook waits](../integrations/core/README.md#what-hookmemory-does).

- **Cursor and Cline** send other chats with no turn running at the first
  prompt. Cursor also does this at session start. A chat with a turn still
  running waits until it has been idle a minute.
- **Claude Code, Codex, Gemini CLI, Devin, goose, OpenCode, OpenClaw and DSH**
  send other chats idle for a minute at prompts in the first 10 minutes.
  Claude Code, Codex and Gemini CLI also check at session start.

A memory question can include your recent words from the plugin's files
before the service can search them. A forget on record at the service
blocks these messages. See [Recent messages](../integrations/core/README.md#recent-messages)
for the local checks, including the week after a forget through a plugin.

Otherwise a chat's last turns go out when the agent reports that it ended,
before a forget or after 5 minutes of inactivity (`QUOTEMEM_IDLE_FLUSH_MS`).
Closing a Codex or goose window can leave the last turn or two waiting
until your next chat or message. On Windows, PowerShell starts the
background sender. When it cannot, the plugins start it directly and the
turns can wait for the next prompt or session start. Run `quotemem doctor`
to see how the sender started.

The MCP tools stay available for explicit requests: search, history,
provenance (the quoted evidence behind a memory), a list of what is
remembered (`quotemem_memories`) and a two-step forget.
When the service cannot be reached, the turns wait on disk and go out on a
later hook, after a retry delay of up to 5 minutes, or when the service
answers a search or a background check. After closing a tool, check
`npx quotemem status` for any turns still waiting.

The [plugin files](../integrations/core/README.md#files-in-the-state-folder)
include a timestamp for recent recall. A pending forget can still hold the
request in the queue.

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
only when the app's folder exists. Everything else in it is kept, its text
from before QuoteMem is kept as `<file>.quotemem.bak`, and a file that is not
plain JSON is never rewritten: the entry is printed to add by hand.

[Remove QuoteMem](#remove-quotemem) takes the entry out again, and the
WorkBuddy rule while it is the one QuoteMem wrote.
`quotemem install --detect [--json]` lists the apps found, with the file,
the entry and whether it is connected.

The desktop app uses four more commands of the same `quotemem` command:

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
  asking: it turns the sign-in item off, takes out the entries this app wrote
  for your apps and agents, stops the service, deletes `~/.quotemem/runtime.json`, and moves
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
in the CLI. If turns are missing, check `~/.codex/quotemem/quotemem.log`, the
plugin's own log. To report a problem, send the
[report file](service.md#report-a-problem) of the service.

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
| Codex CLI | yes, after you trust the hooks in `/hooks` | yes | yes, with a note | yes |
| OpenCode 1.x and 2.x | yes | yes | yes, with a note | yes |
| Gemini CLI | yes | yes | yes, with a note | yes |
| Cline (VS Code) | yes, once hooks are turned on | yes | yes, with a note | yes |
| goose | yes | yes, through its context file | yes, with a note | yes |
| Devin CLI and Desktop | yes; with Devin CLI 3000.5.20 and later, with the agent's reply | yes | yes, with a note | yes |
| OpenClaw | yes | yes | yes, with a note | yes |
| Cursor | CLI print mode: at the end of each run, from the chat's transcript; CLI interactive mode and app: each turn | CLI interactive mode: yes, 2026.11.19 and later; app: yes, 3.20.17 and later; everywhere, a session-start digest, and the model can search | CLI print mode: when the conversation is saved, without a note, or through the tools; CLI interactive mode: with a note; app 3.20.17 and later: with a note | yes |
| GitHub Copilot CLI | no | no | no | yes, with a skill (the model decides) |
| Continue | no | no | no | yes, with a rule (the model decides) |
| WorkBuddy | no | no | no | yes, with a rule (the model decides) |
| Claude Desktop, Cherry Studio | no | no | no | yes |
| Any other MCP client | no | no | no | yes |

Cursor's per-turn recall uses `additional_context` on its prompt hook.
Cursor and Devin also run the hooks in Claude Code's settings files; when
their own QuoteMem hooks are installed, those Claude Code hooks stay silent
inside them, so a turn is saved once. Where Devin reads the Claude Code
hooks, set up either those hooks or the Devin hooks, not both.

### Another harness

A harness that is not in the table can use the same memory: through the
[QuoteMem MCP server](../integrations/dsh/README.md), with a plugin built on
[`integrations/core`](../integrations/core/README.md), or by calling the
[HTTP service](service.md#quickstart-quotemem-serve) itself. The console shows
it under its own name. An MCP client has one already. Any other program sends it
in a header with every request:

```text
x-quotemem-client: my-harness/1.4.0
```

[Name your tool](service.md#name-your-tool) has a whole request and says how the
name appears.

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
