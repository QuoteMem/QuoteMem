<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/QuoteMem/QuoteMem/main/docs/images/logo-dark.svg">
    <img src="https://raw.githubusercontent.com/QuoteMem/QuoteMem/main/docs/images/logo.svg" width="280" alt="QuoteMem">
  </picture>
</p>

[![Website](https://img.shields.io/badge/website-quotemem.github.io-1f4e5f)](https://quotemem.github.io/QuoteMem/) [![npm](https://img.shields.io/npm/v/quotemem)](https://www.npmjs.com/package/quotemem) [![PyPI](https://img.shields.io/pypi/v/quotemem)](https://pypi.org/project/quotemem/) [![CI](https://github.com/QuoteMem/QuoteMem/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/QuoteMem/QuoteMem/actions/workflows/ci.yml) [![QuoteMem MCP server](https://glama.ai/mcp/servers/QuoteMem/QuoteMem/badges/score.svg)](https://glama.ai/mcp/servers/QuoteMem/QuoteMem)

**Memory that can quote its source** for Claude Code, Codex, Cursor and other AI tools.

QuoteMem gives your tools one local, long-term memory. It keeps the exact
words behind each memory and saves the old version when a fact changes.
When you ask it to forget a fact, it takes out what you named, keeps the
rest and tells you what still mentions it.

```bash
npm install -g quotemem
quotemem setup
```

[Quick start](#quick-start) · [Desktop app for Windows and Mac](#desktop-app-windows-and-mac)

<p align="center">
  <a href="https://quotemem.github.io/QuoteMem/#assistant-title"><img src="https://raw.githubusercontent.com/QuoteMem/QuoteMem/main/docs/images/assistant-memories-en.webp" width="890" alt="A memory of Project Harbor's launch beside the assistant's answer. It took 75 days from kickoff to launch, with a quote for each date."></a>
</p>

- **Check an answer.** Follow a quote back to the original conversation, in the language you used.
- **See what changed.** After a move, Shanghai is current and Beijing stays linked as a past home.
- **Forget a detail.** Ask QuoteMem to forget your cat's name. It can still remember you have a cat.

## Quick start

**Upgrading from an earlier version?** Quit connected tools, stop the old
service and [set its data folder aside](https://github.com/QuoteMem/QuoteMem/blob/main/docs/service.md#start-fresh).
**Start with an empty folder.** Do not reuse an earlier store or backup.
After setup, [import saved chats](https://github.com/QuoteMem/QuoteMem/blob/main/docs/service.md#import-past-conversations)
from Claude Code, Codex or Cursor. Check the preview first. Your old
forget requests do not carry over.

For the terminal, you need Node.js 20.3 or later and
[uv](https://docs.astral.sh/uv/) on your `PATH`. Your memories live on your
computer. QuoteMem sends text to the model providers you choose.

1. **Install and set up.** Run `npm install -g quotemem`, then
   `quotemem setup`. The default preset uses a DashScope key for the China
   region of Alibaba Cloud Model Studio. Enter your key when prompted. Setup
   checks it with a call to each model. You can also choose
   [your own models](https://github.com/QuoteMem/QuoteMem/blob/main/docs/configuration.md#models-and-providers)
   for chat, review and embeddings. **Local** runs the embeddings
   [on your computer](https://github.com/QuoteMem/QuoteMem/blob/main/docs/configuration.md#run-qwen3-embeddings-on-this-computer).
2. **Connect an agent.** For Cursor, run `quotemem install cursor --write`.
   Copy the rule it prints into each project and restart Cursor. If you
   import past chats, review the estimated time and cost before confirming.
   Run `quotemem doctor` to check the setup. For another tool, follow the
   [agent setup guide](https://github.com/QuoteMem/QuoteMem/blob/main/docs/agents.md#install-matrix).
3. **Save a fact.** In a chat, say “I live in Beijing. My cat is called Bob.”
   The plugin starts the service when it needs memory. After a few turns
   or five idle minutes, run `quotemem memories`. Look for a quote like this.

   ```text
   [current] The user's cat is named Bob.
     - user: My cat is called Bob.
   ```

4. **Try another chat.** Ask “Where do I live?” in a fresh conversation.
   Try it in another connected tool, too. By default, both use the same memory.
5. **Try forgetting.** Say “Forget my cat's name.” If QuoteMem asks which
   memory you mean, answer with the number. Check the reply and run
   `quotemem memories` again to see what remains.

## Desktop app (Windows and Mac)

The [desktop app](https://github.com/QuoteMem/QuoteMem/blob/main/docs/desktop.md)
connects WorkBuddy, Claude Desktop, Cherry Studio or Cursor without a
terminal. [Download the app](https://github.com/QuoteMem/QuoteMem/releases/latest)
as a zip for Windows 10 or 11 (x64) or a disk image for a Mac with Apple
silicon and macOS 13.5 or later.

**First opening on Mac.** Both apps are signed ad hoc and lack Apple
notarization. If macOS blocks the first opening, click **Done** or **Cancel**.
Only if you trust the download, go to **System Settings → Privacy & Security**,
click **Open Anyway** and confirm **Open**. Repeat for **QuoteMem Settings**
when you first use it.

On first launch, enter your model key, check it and choose the apps to
connect. You can have QuoteMem start at sign-in. Choose **Save and start**.
After setup, opening QuoteMem takes you to the memory console.

## See and manage your memories

Run `quotemem open` or click the QuoteMem tray or menu bar icon to open the console.
Pick a memory and ask the assistant a question. Open
**Original text** to read the passage behind a quote. You can correct a
name, attach photos or choose **Save as a diary entry** in **Add** and
pick a date. QuoteMem encrypts photos on disk and leaves them out of
model requests. To read and ask from your phone on a network you trust,
[scan the QR code](https://github.com/QuoteMem/QuoteMem/blob/main/docs/service.md#use-quotemem-on-your-phone)
under **Settings → Phone**.

The **Memory web** shows who shares a memory. The **Memory universe**
shows how those connections change over time. Choose a figure on the
**You** card in any of these three looks.

| Cloud Isles | Pixel | Parallel City |
|:---:|:---:|:---:|
| ![Bridges link grassy islands above the clouds](https://raw.githubusercontent.com/QuoteMem/QuoteMem/main/site/assets/look-isles.webp) | ![Pixel figures stand on islands above fields](https://raw.githubusercontent.com/QuoteMem/QuoteMem/main/site/assets/look-pixel.webp) | ![Friends meet on the waterfront](https://raw.githubusercontent.com/QuoteMem/QuoteMem/main/site/assets/look-real.webp) |

In **Parallel City**, choose **Place** to switch from the waterfront to
[Lyon's Place Bellecour](https://github.com/QuoteMem/QuoteMem/blob/main/docs/cli.md#manage-parallel-city-places)
(50 MB download, 97 MB on disk).

Pick a spot on the map and [build your own square](https://github.com/QuoteMem/QuoteMem/blob/main/docs/cli.md#build-your-own-place)
on your computer from open map data. Paste its coordinates under **Place**.
You can also [turn your own photos of a statue or a facade into a 3D model](https://github.com/QuoteMem/QuoteMem/blob/main/docs/cli.md#build-3d-models-of-places-from-your-photos).

In the example below, Emma and Noah meet on Place Bellecour. Asked about
their last visit, the assistant finds two memories about a board game
night and an apple pie.

<p align="center">
  <img src="https://raw.githubusercontent.com/QuoteMem/QuoteMem/main/docs/images/memory-web-real.webp" width="840" alt="Friends on Place Bellecour. Emma and Noah meet, then the assistant shows the two memories behind its answer.">
  <br>
  Map data: Métropole de Lyon and IGN
</p>

## How it works

QuoteMem turns a conversation into short statements in English. It checks
each quote against the original message and compares the statement with
related memories before saving it. Names and quotes stay as you wrote them.

![How QuoteMem checks a quote, reviews a change and recalls or forgets a fact](https://raw.githubusercontent.com/QuoteMem/QuoteMem/main/docs/images/how-quotemem-works.svg)

Here is what one person's conversations looked like with the default settings.

| Date | What they said | What changed |
|---|---|---|
| 1 Nov | “I live in Beijing. My cat is called Bob. I work as a nurse.” | Each fact has its own quote. |
| 5 Nov | “I'm a nurse, by the way.” | The same memory gains a second quote. |
| 8 Nov | “I work as a nurse at Ruijin Hospital.” | QuoteMem adds the workplace. |
| 10 Nov | “Sorry, I got that wrong earlier: my cat is called Max, not Bob.” | Max is the corrected name. Bob stays in the history. |
| 20 Nov | “I moved from Beijing to Shanghai last month.” | Shanghai is current. The move links back to Beijing. |
| 21 Nov | “I have a dentist appointment next Tuesday at 3 pm.” | QuoteMem saves an event. |
| 22 Nov | “Please forget that I have a dentist appointment.” | The appointment disappears from search. |
| Later | “Forget that I work at Ruijin Hospital.” | The workplace goes. The job stays, without the hospital's name. |

[Follow the whole conversation step by step](https://github.com/QuoteMem/QuoteMem/blob/main/docs/how-it-works.md)
to see how QuoteMem checks a quote, handles later mentions of the hospital,
ranks search results and stores each version.

### Forgetting

Ask in chat or choose a memory in the console. QuoteMem takes what you
asked for and keeps the other facts from the same message. If your request
is unclear, it asks, usually with numbered choices. Answer with the number
in your next message. If the reply says `incomplete`, it names what still
needs your attention. Ask for one thing in each sentence. Rarely, a forget
takes a fact you did not name.
[See how to check and what to do](https://github.com/QuoteMem/QuoteMem/blob/main/docs/forgetting.md#limits).
Forgetting a person deletes **every photo they're tagged in** from
QuoteMem, including group photos.

QuoteMem checks later messages and imports against a record of what you
forgot. A fact can come back in different words, especially in another
language. [Check after importing](https://github.com/QuoteMem/QuoteMem/blob/main/docs/forgetting.md).
Your chat app keeps its own history. Start a fresh chat to leave it behind.

## Connected tools

Connect Claude Code, Codex CLI, Cursor, OpenCode, Gemini CLI, Cline, goose,
OpenClaw or DSH. Some tools save and recall turns automatically. With a
Model Context Protocol (MCP) connection alone, the model decides when
to use memory. [Compare agent support](https://github.com/QuoteMem/QuoteMem/blob/main/docs/agents.md#agent-support-at-a-glance).

With the right hooks and permissions, OpenCode, DSH, Gemini CLI and OpenClaw
can mask forgotten text when you [resume a chat](https://github.com/QuoteMem/QuoteMem/blob/main/docs/agents.md#resuming-a-chat-after-a-forget).
This requires a working local check.

By default, QuoteMem masks recognised secrets, email addresses and phone
numbers before saving a message. If you choose to
[keep these details](https://github.com/QuoteMem/QuoteMem/blob/main/docs/configuration.md#privacy-data),
QuoteMem still masks them in its own model requests, but recall can pass
them to your agent and its model. An optional encrypted cloud copy includes
stored values and photos.

## Use it from code

For the Python service, use Python 3.12 or later in a virtual environment.
Run `pip install quotemem`, [configure the models](https://github.com/QuoteMem/QuoteMem/blob/main/docs/service.md#quickstart-quotemem-serve)
and run `quotemem serve`. Both packages install a command called `quotemem`.
The npm package includes the agent setup commands.

The [HTTP API](https://github.com/QuoteMem/QuoteMem/blob/main/docs/service.md)
lets you add messages, search, inspect history and prepare and confirm a
forget. [Multi-user mode](https://github.com/QuoteMem/QuoteMem/blob/main/docs/service.md#which-user)
keeps different users' memories separate.

### Demo

The [demo](https://github.com/QuoteMem/QuoteMem/blob/main/examples/demo/README.md)
walks through a move and a request to forget a cat's name. See
[the quotes, review and receipt from one run](https://github.com/QuoteMem/QuoteMem/blob/main/examples/demo/README.md#one-run).

## Result

In [Agent Memory Leaderboard Cycle 2](https://agentmemoryleaderboard.ai/results/cycle-2/#industry-textual),
QuoteMem scored **59.83** overall and ranked **23rd of 125** entries in
*Textual Memory · Closed-source Methods*.

## Documentation

- [All guides](https://github.com/QuoteMem/QuoteMem/blob/main/docs/README.md) · [Commands](https://github.com/QuoteMem/QuoteMem/blob/main/docs/cli.md) · [Configuration](https://github.com/QuoteMem/QuoteMem/blob/main/docs/configuration.md) · [Architecture](https://github.com/QuoteMem/QuoteMem/blob/main/docs/architecture.md)
- [Benchmarks](https://github.com/QuoteMem/QuoteMem/blob/main/docs/benchmarks.md) · [Contributing](https://github.com/QuoteMem/QuoteMem/blob/main/CONTRIBUTING.md) · [Report a security issue](https://github.com/QuoteMem/QuoteMem/blob/main/SECURITY.md)
- [Changelog](https://github.com/QuoteMem/QuoteMem/blob/main/CHANGELOG.md) · [Releases](https://github.com/QuoteMem/QuoteMem/releases)

## Licence

QuoteMem is released under the MIT License, see [LICENSE](https://github.com/QuoteMem/QuoteMem/blob/main/LICENSE).
The included HeavenBase is MIT-licensed too. Third-party components and the
licences of the benchmark sources are listed in [NOTICE](https://github.com/QuoteMem/QuoteMem/blob/main/NOTICE).
Benchmark datasets are not redistributed here and keep their own licences.
