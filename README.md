<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/QuoteMem/QuoteMem/main/docs/images/logo-dark.svg">
    <img src="https://raw.githubusercontent.com/QuoteMem/QuoteMem/main/docs/images/logo.svg" width="320" alt="QuoteMem">
  </picture>
</p>

[![Website](https://img.shields.io/badge/website-quotemem.github.io-1f4e5f)](https://quotemem.github.io/QuoteMem/) [![npm](https://img.shields.io/npm/v/quotemem)](https://www.npmjs.com/package/quotemem) [![PyPI](https://img.shields.io/pypi/v/quotemem)](https://pypi.org/project/quotemem/) [![CI](https://github.com/QuoteMem/QuoteMem/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/QuoteMem/QuoteMem/actions/workflows/ci.yml) [![QuoteMem MCP server](https://glama.ai/mcp/servers/QuoteMem/QuoteMem/badges/score.svg)](https://glama.ai/mcp/servers/QuoteMem/QuoteMem)

<p align="center">
  The <strong>Memory web</strong> shows who is connected.<br>
  <sub>The people you talk about stand on a real square, and the assistant answers from what you told it. Pull back to space and switch the look with one click.</sub>
  <br>
  <sub>Five looks, one click each: <strong>Cosmos</strong>, <strong>Comic</strong>, <strong>Cloud Isles</strong>, <strong>Pixel</strong> and <strong>Parallel City</strong>.</sub>
  <br>
  <a href="https://quotemem.github.io/QuoteMem/"><img src="https://raw.githubusercontent.com/QuoteMem/QuoteMem/main/docs/images/demo-061-place.webp" width="800" alt="A high view of Place Bellecour in Lyon glides down to a group of friends; the user picks Noah and Emma, Noah walks over to stand beside Emma, and the Memory assistant answers that they last came over on 2026-12-06 for a board game night and an apple pie. The camera then pulls back and rises until the square becomes a globe in space and then the Cosmos memory web, and three clicks switch the same web to the Cloud Isles, Pixel and Comic looks before the clip loops."></a>
</p>

<h3 align="center">Memory that can quote its source.</h3>

<p align="center">
  One local, long-term memory for Claude Code, Codex, Cursor and your other AI tools.<br>
  Open a memory to see the words it came from.
</p>

[On 0.6.9 or earlier? Update by hand once more.](#quick-start)

```bash
npm install -g quotemem
quotemem setup
```

No terminal? Get the [desktop app](#desktop-app) for Windows or Mac.
[Quick start](#quick-start) · [Website](https://quotemem.github.io/QuoteMem/) · [Simplified Chinese](https://quotemem.github.io/QuoteMem/zh/) · [Changelog](https://github.com/QuoteMem/QuoteMem/blob/main/CHANGELOG.md)

## Ask your memories

Ask the memory assistant a question. It answers from your memories and
shows which ones it used. Choose **Original text** to see the quoted
words in context.

<p align="center">
  <sub>Follow the answer back to the recipe in your chat.</sub>
  <br>
  <img src="https://raw.githubusercontent.com/QuoteMem/QuoteMem/main/docs/images/demo-061-magic-quote.webp" width="800" alt="The user asks the memory assistant for Grandma Rosa's tomato-sauce secret. It answers from the stored memory; the user opens that memory, then Original text, where the exact sentence the user once said is lit up.">
</p>

## Watch your memory grow

The **Memory universe** shows how connections change over time.
Press play to see when each person joins.

<p align="center">
  <sub>Play a year of memories. Each person is a lane, and each memory is a notch.</sub>
  <br>
  <img src="https://raw.githubusercontent.com/QuoteMem/QuoteMem/main/docs/images/demo-061-universe.webp" width="800" alt="The Memory universe playing time: your trace runs through the middle, each person is a lane beside it, each memory a notch, and new people rise from the memories that brought them in.">
</p>

## Walk and drive in Parallel City

In the **Memory web** on your computer, turn on **Free walk** to meet
the people and pets in your memories. Talk to them or browse recent
memories in the library. On a touch screen, drag the stick to walk or
drive. Hold **Run** to run, tap **Jump** to jump or pinch the map to zoom.

<p align="center">
  <img src="https://raw.githubusercontent.com/QuoteMem/QuoteMem/main/site/assets/city-jump.webp"
       width="48%" alt="A walker jumps by the water in Parallel City, with the touch joystick and Jump button held.">
  <img src="https://raw.githubusercontent.com/QuoteMem/QuoteMem/main/site/assets/city-drive.webp"
       width="48%" alt="A cream car crosses an intersection in Parallel City at 32 km/h.">
</p>

| Key | Action |
|---|---|
| <kbd>W</kbd> <kbd>A</kbd> <kbd>S</kbd> <kbd>D</kbd> or arrow keys | Walk, or drive and steer |
| Hold <kbd>Shift</kbd> | Run, or drive faster |
| <kbd>Space</kbd> | Jump. Land on a car to ride along. |
| <kbd>E</kbd> | Talk, get in a car, sit down or buy a coffee |
| <kbd>M</kbd> | Open the area map |
| Drag | Look around |
| <kbd>Esc</kbd> | End the walk |

In a collision, your car can push another car, break a street tree or
knock over a passer-by who then gets back up. Your car stops for people
and pets from your memories.

## Build your own square in Parallel City

On a wide screen, choose **Place**, paste the coordinates of a real
square, and QuoteMem
builds it on your computer from OpenStreetMap data.
[How to build a place](https://github.com/QuoteMem/QuoteMem/blob/main/docs/cli.md#build-your-own-place).

| Macao, Largo do Senado | Siena, Piazza Indipendenza |
|:---:|:---:|
| ![Friends stand between sunlit pastel buildings and a shaded arcade](https://raw.githubusercontent.com/QuoteMem/QuoteMem/main/site/assets/place-macao.webp) | ![Friends meet in the morning sun in front of three pale arches](https://raw.githubusercontent.com/QuoteMem/QuoteMem/main/site/assets/place-siena.webp) |
| **Shanghai, Old City** | **Trinidad, Plaza Mayor** |
| ![Friends gather between red shopfronts with upturned eaves](https://raw.githubusercontent.com/QuoteMem/QuoteMem/main/site/assets/place-shanghai.webp) | ![Friends stand on the lawn and paths in front of a yellow church](https://raw.githubusercontent.com/QuoteMem/QuoteMem/main/site/assets/place-trinidad.webp) |

<sub>© [OpenStreetMap contributors](https://www.openstreetmap.org/copyright)</sub>

<p align="center">
  <sub>Build a square from the coordinates of a real place.</sub>
  <br>
  <img src="https://raw.githubusercontent.com/QuoteMem/QuoteMem/main/docs/images/demo-061-build-square.webp" width="800" alt="Under Place, the user names a new square San Marco, pastes its coordinates and picks a map server. QuoteMem builds Piazza San Marco in Venice from map data, and the friends appear on it in front of the basilica.">
</p>

Lyon's Place Bellecour is one
[download](https://github.com/QuoteMem/QuoteMem/blob/main/docs/cli.md#manage-parallel-city-places)
away (map data: Métropole de Lyon and IGN). You can also turn 20 to 200
photos of a statue or a facade into a
[3D model](https://github.com/QuoteMem/QuoteMem/blob/main/docs/cli.md#build-3d-models-of-places-from-your-photos).
The photos stay on your computer.

## What makes it different

- **Check the source.** Each new memory quotes the message it came from.
  After a forget, a memory you keep may have a shorter quote or a note
  that the words were removed.
- **History stays visible.** When a fact changes, the old memory stays,
  marked past and linked to the new one.
- **Choose what to forget.** Name a fact, a detail or a person. Check the
  reply for changes, questions and anything QuoteMem couldn't check.
- **One memory across tools.** Tell one agent something today and recall
  it in another tomorrow.
- **Your store stays local.** Memories, quotes and history live in one
  data folder on your computer. To [move the data folder](https://github.com/QuoteMem/QuoteMem/blob/main/docs/service.md#move-a-data-folder),
  quit connected agents and stop the service. Move the whole folder, then
  start the same release at the new path and let it finish checking the store.

## How it works

<p align="center"><img src="https://raw.githubusercontent.com/QuoteMem/QuoteMem/main/docs/images/how-quotemem-works.svg" width="900" alt="Conversation, extraction with a byte-range quote, review against the nearby memories, memory with versions, then recall with the quote, or forget with a tombstone"></p>

A move, a correction and a change of mind:

| You say | What happens |
|---|---|
| "I moved from Beijing to Shanghai last month." | Shanghai becomes current. Beijing stays as a past memory, linked to the update. |
| "Sorry, my cat is called Max, not Bob." | The name becomes Max. The earlier version stays in the history. |
| "Please forget that I have a dentist appointment." | The appointment leaves Search. Other facts from the same message stay. |

The memory assistant shows a plan before you confirm. In your agent's
chat, a clear request can take effect without another confirmation.

<p align="center">
  <sub>Ask QuoteMem to forget a detail. It shows the plan first.</sub>
  <br>
  <img src="https://raw.githubusercontent.com/QuoteMem/QuoteMem/main/docs/images/demo-061-forget-chat.webp" width="800" alt="In the memory assistant, the user asks QuoteMem to forget that Max's kite looks like a red dragon. The plan shows the one memory that goes and the nine that stay. After confirming, Original text shows only those words withheld, and the rest of the message and its other memory stay.">
</p>

Or forget in **Memories**. Check the reply for other memories that may
still mention the fact.

<p align="center">
  <sub>Forget a memory, and QuoteMem tells you where the fact is still mentioned.</sub>
  <br>
  <img src="https://raw.githubusercontent.com/QuoteMem/QuoteMem/main/docs/images/demo-061-forget-memory.webp" width="800" alt="In Memories, the user opens a memory and chooses Forget this memory. The plan shows what will be forgotten. After confirming, the reply names other memories that still mention the fact, and the user chooses Forget this too. Back in the list, both are gone, and a memory that came from the same words shows 'The original words were removed at your request.'">
</p>

**Known limits.** Forgetting is not perfect: QuoteMem sometimes asks back
or leaves a memory in place, so look in **Memories** after a forget.
[Limits and what to do](https://github.com/QuoteMem/QuoteMem/blob/main/docs/forgetting.md#limits).

More: [a conversation step by step](https://github.com/QuoteMem/QuoteMem/blob/main/docs/how-it-works.md) ·
[forgetting](https://github.com/QuoteMem/QuoteMem/blob/main/docs/forgetting.md).

## Works with your tools

Claude Code · Codex CLI · Cursor · Gemini CLI · Cline · goose · OpenCode ·
OpenClaw · DSH · Devin · Continue · WorkBuddy · Claude Desktop ·
Cherry Studio · any MCP client

```bash
# Claude Code
claude plugin marketplace add QuoteMem/QuoteMem --sparse .claude-plugin integrations
claude plugin install quotemem@quotemem

# Cursor: run in each project, then copy the rule it prints
quotemem install cursor --write

# Check the setup
quotemem doctor
```

By default, connected tools share one memory, so a forget changes what
every one of them can recall.
[Every tool's setup](https://github.com/QuoteMem/QuoteMem/blob/main/docs/agents.md#install-matrix).

## See your memory

Run `quotemem open`, or click the QuoteMem icon in the taskbar or menu bar.

<p align="center"><img src="https://raw.githubusercontent.com/QuoteMem/QuoteMem/main/site/assets/console-overview.webp" width="900" alt="QuoteMem console overview"></p>

- **See which agents are active** and what each one did recently.
- **Inspect memories.** Read their quotes and history. Add, correct or
  forget a memory by hand.
- **Bring in past chats** with **Import chats** on the Memories page. It reads
  ChatGPT, Claude and Telegram exports or
  [your own JSON or CSV file](https://github.com/QuoteMem/QuoteMem/blob/main/docs/chat-file.md),
  and shows a preview first.
- **Pick a figure** for yourself, a person or a pet from the small pictures
  on their card in the Memory web.
- **[Merge or split people](https://github.com/QuoteMem/QuoteMem/blob/main/docs/cli.md#correct-who-a-memory-is-about).**
  Merge two cards for the same person, or split one that mixes up two
  people with the same name. Preview the change and undo it from the card.
- **Read, search and add memories on your phone.** On a private network
  you trust, scan the QR code under **Settings → Phone**.
  The Memory web and Parallel City are on the computer.
  [How](https://github.com/QuoteMem/QuoteMem/blob/main/docs/service.md#use-quotemem-on-your-phone).

<p align="center">
  <img src="https://raw.githubusercontent.com/QuoteMem/QuoteMem/main/site/assets/console-merge.webp"
       width="900" alt="The merge dialog shows a dated memory for each card you could combine with Sarah’s.">
</p>

## Quick start

**On 0.6.9 or earlier?** [Update once by hand][update]. Keep your memory
folder where it is. QuoteMem 0.7.0 [opens folders from 0.6.1 onward][folders].

After that, QuoteMem checks the public version number daily and updates
when memory is idle. The check sends no personal data. To turn it off,
open **Settings → Service → Automatic updates**. Each AI tool can also
keep [its own plugin copy][update].

[update]: https://github.com/QuoteMem/QuoteMem/blob/main/docs/agents.md#update-quotemem
[folders]: https://github.com/QuoteMem/QuoteMem/blob/main/docs/service.md#start-fresh

You need Node.js 20.3 or later and [uv](https://docs.astral.sh/uv/) on
your `PATH`.

1. **Install and set up.** Choose a preset, then enter your model key.

   ```bash
   npm install -g quotemem
   quotemem setup
   ```

   The default preset uses DeepSeek and Qwen on Alibaba Cloud Model Studio.
   [Other models](https://github.com/QuoteMem/QuoteMem/blob/main/docs/configuration.md#models-and-providers).
2. **Connect an agent.** See [Works with your tools](#works-with-your-tools).
3. **Say something worth keeping.** Say "I live in Beijing." After a few
   turns or five idle minutes, run `quotemem memories` to see the quote.
   Then ask "Where do I live?" in a fresh chat.

### Desktop app

For WorkBuddy, Claude Desktop, Cherry Studio and Cursor, with no Node.js,
uv or terminal. Download one file from the
[latest release](https://github.com/QuoteMem/QuoteMem/releases/latest):

- **Windows 10 and 11 (x64):** `QuoteMem-<version>-windows-x64.zip`
- **Mac with Apple silicon, macOS 13.5 or later:** `QuoteMem-<version>-macos-arm64.dmg`

Windows and macOS warn the first time you open it.
[The desktop app guide](https://github.com/QuoteMem/QuoteMem/blob/main/docs/desktop.md)
shows what to do.

### Python

For the HTTP service alone, use Python 3.12 or later: `pip install quotemem`,
configure the models and run `quotemem serve`. See [Run the memory service](https://github.com/QuoteMem/QuoteMem/blob/main/docs/service.md).

## FAQ

**Is my data sent anywhere?** Your store lives on your computer. QuoteMem
sends relevant text to the model providers you choose. By default it masks
the secrets, email addresses and phone numbers it recognizes. It can miss
some, so keep sensitive information out of the chats you save.
[Privacy data](https://github.com/QuoteMem/QuoteMem/blob/main/docs/configuration.md#privacy-data).

**Which models can I use?** The default preset uses DeepSeek for chat and
review, and Qwen for embeddings. You can choose OpenAI-compatible
endpoints. Embeddings can also run on your computer.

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
