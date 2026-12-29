<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/QuoteMem/QuoteMem/main/docs/images/logo-dark.svg">
    <img src="https://raw.githubusercontent.com/QuoteMem/QuoteMem/main/docs/images/logo.svg" width="320" alt="QuoteMem">
  </picture>
</p>

<h3 align="center">Memory that can quote its source.</h3>

<p align="center">
  One local, long-term memory for Claude Code, Codex, Cursor and your other AI tools.<br>
  Each new memory quotes the words it came from and is reviewed before it is saved.
</p>

<p align="center">
  <a href="https://quotemem.github.io/QuoteMem/"><img src="https://img.shields.io/badge/website-quotemem.github.io-1f4e5f" alt="Website"></a>
  <a href="https://www.npmjs.com/package/quotemem"><img src="https://img.shields.io/npm/v/quotemem" alt="npm"></a>
  <a href="https://pypi.org/project/quotemem/"><img src="https://img.shields.io/pypi/v/quotemem" alt="PyPI"></a>
  <a href="https://github.com/QuoteMem/QuoteMem/actions/workflows/ci.yml"><img src="https://github.com/QuoteMem/QuoteMem/actions/workflows/ci.yml/badge.svg?branch=main" alt="CI"></a>
  <a href="https://glama.ai/mcp/servers/QuoteMem/QuoteMem"><img src="https://glama.ai/mcp/servers/QuoteMem/QuoteMem/badges/score.svg" alt="QuoteMem MCP server"></a>
</p>

<p align="center">
  <a href="https://quotemem.github.io/QuoteMem/"><img src="https://raw.githubusercontent.com/QuoteMem/QuoteMem/main/docs/images/demo-061-place.webp" width="800" alt="The user picks two friends on Place Bellecour in Lyon. The memory assistant recalls their last visit, with a board game and an apple pie. The view pulls back to a globe in space and shows the same people in the Cosmos, Cloud Isles, Pixel and Comic looks."></a>
  <br>
  <sub>Pick two friends, ask about them, and the assistant answers from what you told it. The <strong>Memory web</strong> has five looks: <strong>Cosmos</strong>, <strong>Comic</strong>, <strong>Cloud Isles</strong>, <strong>Pixel</strong> and <strong>Parallel City</strong>.</sub>
</p>

```bash
npm install -g quotemem
quotemem setup
```

Then [connect your tools](#works-with-your-tools). No terminal? Get the
[desktop app](#desktop-app) for Windows or Mac. On 0.6.9 or earlier?
[Update by hand once more](#updates).

[Quick start](#quick-start) · [Website](https://quotemem.github.io/QuoteMem/) · [Simplified Chinese](https://quotemem.github.io/QuoteMem/zh/) · [Changelog](https://github.com/QuoteMem/QuoteMem/blob/main/CHANGELOG.md)

## Ask your memories

Ask the memory assistant. It links to the memories it cites. Open one and
choose **Original text** to read the quoted words in context.

<p align="center">
  <sub>Follow the answer back to the recipe in your chat.</sub>
  <br>
  <img src="https://raw.githubusercontent.com/QuoteMem/QuoteMem/main/docs/images/demo-061-magic-quote.webp" width="800" alt="The user asks the memory assistant for Grandma Rosa's tomato-sauce secret. It answers from the stored memory; the user opens that memory, then Original text, where the exact sentence the user once said is lit up.">
</p>

## Watch your memory grow

Press play in the **Memory universe** to see when each person joins and
how the connections grow.

<p align="center">
  <sub>A year of memories. Each person is a lane, and each memory is a notch.</sub>
  <br>
  <img src="https://raw.githubusercontent.com/QuoteMem/QuoteMem/main/docs/images/demo-061-universe.webp" width="800" alt="The Memory universe playing time: your trace runs through the middle, each person is a lane beside it, each memory a notch, and new people rise from the memories that brought them in.">
</p>

## What makes it different

- **Every new memory has a source.** It quotes the message it came from,
  and QuoteMem checks that the quoted words are in the saved message. When
  you say the same thing again, the memory can gain another quote.
- **Facts are reviewed before they are saved.** QuoteMem compares each new
  fact with related memories: is it a repeat, an added detail, an update, a
  correction or something new? By default, a model judges the close calls.
  To replace or correct a stored memory, two of its answers must agree.
  You can read the decision under **Why it is remembered**.
- **History stays visible.** An update marks the old memory as past and
  links it to the new one. A correction keeps the earlier wording in the
  history.
- **You choose what to forget.** Name a fact, a detail or a person. QuoteMem
  keeps a record of what you forgot and checks later messages against it.
  If you state the fact again yourself, it can become a new memory.
- **One memory across tools.** Tell one agent something today and recall it
  in another tomorrow. Search covers memories and saved messages, and marks
  each memory as current, past or possibly outdated.
- **Your store stays on your computer.** Memories, quotes and history live
  in one data folder, which you can [move](https://github.com/QuoteMem/QuoteMem/blob/main/docs/service.md#move-a-data-folder).
  QuoteMem sends relevant text to [the model provider you choose](#faq).

## How it works

<p align="center"><img src="https://raw.githubusercontent.com/QuoteMem/QuoteMem/main/docs/images/how-quotemem-works.svg" width="900" alt="Conversation, extraction with a byte-range quote, review against the nearby memories, memory with versions, then recall with the quote, or forget with a tombstone"></p>

A move, a correction and a change of mind:

| You say | What happens |
|---|---|
| "I moved from Beijing to Shanghai last month." | Shanghai becomes current. Beijing stays as a past memory, linked to the update. |
| "Sorry, my cat is called Max, not Bob." | The name becomes Max. The earlier version stays in the history. |
| "Please forget that I have a dentist appointment." | Search stops returning the appointment. Other facts from the same message stay. |

Read [one conversation step by step](https://github.com/QuoteMem/QuoteMem/blob/main/docs/how-it-works.md).

## Forget a detail, keep the rest

Tell the memory assistant what to forget. It shows a plan first, and you
confirm it. In your agent's chat, a clear request can take effect without
another confirmation.

<p align="center">
  <sub>QuoteMem withholds the words about the kite and keeps the rest of the message.</sub>
  <br>
  <img src="https://raw.githubusercontent.com/QuoteMem/QuoteMem/main/docs/images/demo-061-forget-chat.webp" width="800" alt="In the memory assistant, the user asks QuoteMem to forget that Max's kite looks like a red dragon. The plan shows the one memory that goes and the nine that stay. After confirming, Original text shows only those words withheld, and the rest of the message and its other memory stay.">
</p>

You can also open a memory in **Memories** and choose **Forget this
memory**. The reply can name other memories that still mention the fact,
so you can forget those too.

<p align="center">
  <sub>The reply names other memories that still mention the fact.</sub>
  <br>
  <img src="https://raw.githubusercontent.com/QuoteMem/QuoteMem/main/docs/images/demo-061-forget-memory.webp" width="800" alt="In Memories, the user opens a memory and chooses Forget this memory. The plan shows what will be forgotten. After confirming, the reply names other memories that still mention the fact, and the user chooses Forget this too. Back in the list, both are gone, and a memory that came from the same words shows 'The original words were removed at your request.'">
</p>

A memory you keep may end up with a shorter quote, or a note that its
original words were removed. A forget changes what QuoteMem stores. The
chat history inside each tool stays as it is.

**Known limits.** Forgetting is not perfect. QuoteMem sometimes asks back
or leaves a memory in place, so look in **Memories** after a forget.
Read [how forgetting works](https://github.com/QuoteMem/QuoteMem/blob/main/docs/forgetting.md) and
[its limits](https://github.com/QuoteMem/QuoteMem/blob/main/docs/forgetting.md#limits).

## Build your own square in Parallel City

In **Parallel City**, the people and pets in your memories stand together
in a real square. Turn on **Free walk** to stroll among them.

To build a square you know, choose **Place** on a wide screen and paste its
coordinates. QuoteMem builds it on your computer from OpenStreetMap data.
[How to build a place](https://github.com/QuoteMem/QuoteMem/blob/main/docs/cli.md#build-your-own-place).

<p align="center">
  <sub>Piazza San Marco in Venice, built from its coordinates.</sub>
  <br>
  <img src="https://raw.githubusercontent.com/QuoteMem/QuoteMem/main/docs/images/demo-061-build-square.webp" width="800" alt="Under Place, the user names a new square San Marco, pastes its coordinates and picks a map server. QuoteMem builds Piazza San Marco in Venice from map data, and the friends appear on it in front of the basilica.">
</p>

| Macao, Largo do Senado | Siena, Piazza Indipendenza |
|:---:|:---:|
| ![Friends stand between sunlit pastel buildings and a shaded arcade](https://raw.githubusercontent.com/QuoteMem/QuoteMem/main/site/assets/place-macao.webp) | ![Friends meet in the morning sun in front of three pale arches](https://raw.githubusercontent.com/QuoteMem/QuoteMem/main/site/assets/place-siena.webp) |
| **Shanghai, Old City** | **Trinidad, Plaza Mayor** |
| ![Friends gather between red shopfronts with upturned eaves](https://raw.githubusercontent.com/QuoteMem/QuoteMem/main/site/assets/place-shanghai.webp) | ![Friends stand on the lawn and paths in front of a yellow church](https://raw.githubusercontent.com/QuoteMem/QuoteMem/main/site/assets/place-trinidad.webp) |

<sub>© [OpenStreetMap contributors](https://www.openstreetmap.org/copyright)</sub>

Lyon's Place Bellecour is ready to
[download](https://github.com/QuoteMem/QuoteMem/blob/main/docs/cli.md#manage-parallel-city-places)
(map data: Métropole de Lyon and IGN). You can also turn 20 to 200 photos
of a statue or a facade into a
[3D model](https://github.com/QuoteMem/QuoteMem/blob/main/docs/cli.md#build-3d-models-of-places-from-your-photos).
The photos stay on your computer.

## Works with your tools

Claude Code · Codex CLI · Cursor · Gemini CLI · Cline · goose · OpenCode ·
OpenClaw · DSH · Devin · GitHub Copilot CLI · Continue · WorkBuddy ·
Claude Desktop · Cherry Studio · any MCP client

```bash
# Claude Code
claude plugin marketplace add QuoteMem/QuoteMem --sparse .claude-plugin integrations
claude plugin install quotemem@quotemem

# GitHub Copilot CLI
copilot plugin marketplace add QuoteMem/QuoteMem
copilot plugin install quotemem@quotemem

# Cursor: run in each project, then copy the rule it prints
quotemem install cursor --write

# Check the setup
quotemem doctor
```

By default, connected tools share one memory. A forget changes what each
of them can recall from it.
[Every tool's setup](https://github.com/QuoteMem/QuoteMem/blob/main/docs/agents.md#install-matrix).

## See your memory

Run `quotemem open`, or click the QuoteMem icon in the taskbar or menu bar.

<p align="center"><img src="https://raw.githubusercontent.com/QuoteMem/QuoteMem/main/site/assets/console-overview.webp" width="900" alt="QuoteMem console overview"></p>

- **See which agents are active** and what each one did recently.
- **Inspect memories.** Read their quotes, their history and why they were
  kept. Add, correct or forget a memory by hand.
- **Bring in past chats.** Choose **Import chats** on the Memories page to
  read ChatGPT, Claude and Telegram exports or
  [your own JSON or CSV file](https://github.com/QuoteMem/QuoteMem/blob/main/docs/chat-file.md).
  You see a preview before anything is saved.
- **[Merge or split people](https://github.com/QuoteMem/QuoteMem/blob/main/docs/cli.md#correct-who-a-memory-is-about).**
  Merge two cards for the same person, or split a card that mixes up two
  people. You see a preview first, and you can usually undo the change
  from the card.
- **Pick a figure** for yourself, a person or a pet on their card in the
  Memory web.
- **Use it on your phone.** Read, search and add memories over a private
  network you trust. Turn it on under **Settings → Phone** and scan the QR
  code. The Memory web and Parallel City stay on the computer.
  [How](https://github.com/QuoteMem/QuoteMem/blob/main/docs/service.md#use-quotemem-on-your-phone).

<p align="center">
  <img src="https://raw.githubusercontent.com/QuoteMem/QuoteMem/main/site/assets/console-merge.webp"
       width="900" alt="The merge dialog shows a dated memory for each card you could combine with Sarah’s.">
</p>

## Quick start

You need Node.js 20.3 or later and [uv](https://docs.astral.sh/uv/) on
your `PATH`.

1. **Install and set up.** Choose a preset, then enter your model key.

   ```bash
   npm install -g quotemem
   quotemem setup
   ```

   The default preset takes one Alibaba Cloud Model Studio key from the
   China region. You can also use
   [other models](https://github.com/QuoteMem/QuoteMem/blob/main/docs/configuration.md#models-and-providers).
2. **Connect an agent.** See [Works with your tools](#works-with-your-tools).
3. **Say something worth keeping.** Tell your agent "I live in Beijing."
   After a few turns or five idle minutes, run `quotemem memories` and look
   for the fact and its quote. Then ask "Where do I live?" in a fresh chat.
   If your tool uses QuoteMem only through MCP, ask it to remember the fact.

### Desktop app

For WorkBuddy, Claude Desktop, Cherry Studio and Cursor. It needs no
Node.js, uv or terminal. Download one file from the
[latest release](https://github.com/QuoteMem/QuoteMem/releases/latest):

- **Windows 10 and 11 (x64):** `QuoteMem-<version>-windows-x64.zip`
- **Mac with Apple silicon, macOS 13.5 or later:** `QuoteMem-<version>-macos-arm64.dmg`

Windows or macOS may warn you the first time you open it.
[The desktop app guide](https://github.com/QuoteMem/QuoteMem/blob/main/docs/desktop.md)
shows what to do.

### Python

To run only the HTTP service, use Python 3.12 or later. Run
`pip install quotemem`, configure the models and start `quotemem serve`.
See [Run the memory service](https://github.com/QuoteMem/QuoteMem/blob/main/docs/service.md).

### Updates

From 0.7.0, QuoteMem checks for a new version once a day and switches to it
when memory is idle. The check sends none of your messages or memories.
To turn it off, open **Settings → Service → Automatic updates**. Each AI
tool can also keep [its own plugin copy][update].

On 0.6.9 or earlier, [update once by hand][update] and keep your memory
folder where it is. QuoteMem 0.7.2 [opens folders from 0.6.1 onward][folders].

[update]: https://github.com/QuoteMem/QuoteMem/blob/main/docs/agents.md#update-quotemem
[folders]: https://github.com/QuoteMem/QuoteMem/blob/main/docs/service.md#start-fresh

## FAQ

**Is my data sent anywhere?** Your store stays on your computer. QuoteMem
sends relevant text to the model provider you choose. By default it masks
the secrets, email addresses and phone numbers it recognizes. It can miss
some, so keep sensitive information out of the chats you save.
[Privacy data](https://github.com/QuoteMem/QuoteMem/blob/main/docs/configuration.md#privacy-data).

**Which models can I use?** The default preset uses DeepSeek for chat and
review and Qwen for embeddings, both through Alibaba Cloud Model Studio.
You can choose your own OpenAI-compatible endpoints instead. Embeddings
can also run on your computer.

**Does it start when I sign in?** The desktop app asks you. With npm, the
service starts when an agent first needs it.

**Is it free?** Yes. Your model provider may charge for API calls.

## Documentation

[Docs](https://github.com/QuoteMem/QuoteMem/blob/main/docs/README.md) ·
[How it works](https://github.com/QuoteMem/QuoteMem/blob/main/docs/how-it-works.md) ·
[Forgetting](https://github.com/QuoteMem/QuoteMem/blob/main/docs/forgetting.md) ·
[Agents](https://github.com/QuoteMem/QuoteMem/blob/main/docs/agents.md) ·
[Service and API](https://github.com/QuoteMem/QuoteMem/blob/main/docs/service.md) ·
[Desktop app](https://github.com/QuoteMem/QuoteMem/blob/main/docs/desktop.md) ·
[Configuration](https://github.com/QuoteMem/QuoteMem/blob/main/docs/configuration.md) ·
[Changelog](https://github.com/QuoteMem/QuoteMem/blob/main/CHANGELOG.md)

Questions and bugs: open a GitHub issue. Security issues: see
[SECURITY.md](https://github.com/QuoteMem/QuoteMem/blob/main/SECURITY.md).
To contribute, see [CONTRIBUTING.md](https://github.com/QuoteMem/QuoteMem/blob/main/CONTRIBUTING.md).

## Licence

MIT, see [LICENSE](https://github.com/QuoteMem/QuoteMem/blob/main/LICENSE).
Third-party components are listed in [NOTICE](https://github.com/QuoteMem/QuoteMem/blob/main/NOTICE).
