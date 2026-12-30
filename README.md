<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/QuoteMem/QuoteMem/main/docs/images/logo-dark.svg">
  <img src="https://raw.githubusercontent.com/QuoteMem/QuoteMem/main/docs/images/logo.svg" width="120" alt="QuoteMem">
</picture>

## Did I really say that?

With QuoteMem, Claude Code, Codex and Cursor share one memory on your
computer. Each new entry quotes the words it came from.

[Quick start](#quick-start) · [Desktop app](#desktop-app) · [Website](https://quotemem.github.io/QuoteMem/) · [简体中文](https://quotemem.github.io/QuoteMem/zh/)

<p align="center">
  <a href="https://quotemem.github.io/QuoteMem/#use"><picture>
    <source media="(prefers-reduced-motion: reduce)" srcset="https://raw.githubusercontent.com/QuoteMem/QuoteMem/main/site/assets/harbor-en-still.webp">
    <img src="https://raw.githubusercontent.com/QuoteMem/QuoteMem/main/docs/images/harbor-en.webp" width="720" alt="In the memory list you open the Harbor launch and see your own words, said on November 28. You ask how many days the project took. The assistant answers 75 days and cites the kickoff and the launch.">
  </picture></a>
</p>

Open the Harbor launch and read the original message. Then ask how long the
project took. The assistant cites the September 14 kickoff and the November 28
launch, **75 days** apart.

**Which day was "today"?** You wrote "Project Harbor launched today" on
November 28. Claude Code saved the memory on December 13. "Today" still means
November 28.

## Why does Lily stop in April?

<p align="center">
  <a href="https://quotemem.github.io/QuoteMem/#timeline"><picture>
    <source media="(prefers-reduced-motion: reduce)" srcset="https://raw.githubusercontent.com/QuoteMem/QuoteMem/main/site/assets/lanes-en-still.webp">
    <img src="https://raw.githubusercontent.com/QuoteMem/QuoteMem/main/docs/images/lanes-en.webp" width="900" alt="Two years of memories play from left to right. People, pets and projects join your road one by one. Lily's lane stops in April 2025 and a dashed line runs on without her.">
  </picture></a>
</p>

Every person, pet and project gets a lane. The middle road is your timeline,
and each plank is a memory. A side lane starts at the first memory you share
with someone. Their figure stands just past the latest one.

- **Lily**, your sister, joins in January 2025. Her lane stops that April,
  after your week together in Tokyo.
- **Mike**, a friend, joins the same month. By November 2026 you share 31
  memories.
- **Max** the cat joins in February 2025. His July entry has him asleep on your
  keyboard.
- **Project Atlas** stops in December 2025. **Project Harbor** starts the next
  month, and **Ben** joins you on it in March.
- **Lucky** the dog joins in November 2025. **Anna** joins in October 2026,
  engaged to Mike.

**Has QuoteMem forgotten Lily?** No. The 3 beside her name counts your shared
memories, and all three are there. The dashes carry her lane on to the present.

## How are Emma and Noah connected?

<p align="center">
  <a href="https://quotemem.github.io/QuoteMem/#city"><picture>
    <source media="(prefers-reduced-motion: reduce)" srcset="https://raw.githubusercontent.com/QuoteMem/QuoteMem/main/site/assets/ties-still.webp">
    <img src="https://raw.githubusercontent.com/QuoteMem/QuoteMem/main/docs/images/ties.webp" width="720" alt="On Place Bellecour in Lyon the view moves in on you and the nine people around you. Golden arcs join you to them. You pick Emma and Noah. They walk up to each other and talk, with their memories on cards above them. You ask when they last came over. The assistant finds a board game night.">
  </picture></a>
  <br><sub>Map data: Métropole de Lyon and IGN, 2018 to 2026</sub>
</p>

In **Parallel City**, the people in your memories stand around you in a real
square. Golden arcs join those who share a memory.

Select Emma and Noah. They walk up to each other and start to talk, and their
memories hang above them. Ask about their last visit. The assistant finds two
memories from December 6. One is a board game night, the other an apple pie.

**Did they eat the pie?** The memory says "The user **baked** an apple pie for
Emma and Noah." Whether they ate it, this entry doesn't say.

## Forget half a sentence

> Max is seven and his kite looks like a red dragon.

This Max is a seven-year-old boy. In the QuoteMem console, ask the assistant
to forget that his kite looks like a red dragon. It lists what will go and
what stays, then waits for you to confirm. This is what is left:

> Max is seven and [withheld].

<p align="center">
  <img src="https://raw.githubusercontent.com/QuoteMem/QuoteMem/main/docs/images/forget-en.webp" width="720" alt="The user asks QuoteMem to forget that Max's kite looks like a red dragon. The plan shows the one memory that goes and the nine that stay. After confirming, the original text shows only those words withheld.">
</p>

In a connected AI tool, a clear request can take effect at once. QuoteMem may
ask a follow-up question or miss a copy, so check **Memories** and **Original
text** afterwards. The tool keeps its own chat history.
[How forgetting works](https://github.com/QuoteMem/QuoteMem/blob/main/docs/forgetting.md).

## How QuoteMem saves a memory

1. **Check the source.** QuoteMem looks for each quote in its source message.
   It needs at least one match to save a new fact.
2. **Compare with what is there.** A repeat, an update, a correction? By default
   a model reviews close calls, and two judgments must agree before a current
   memory is marked as past.
3. **Keep the history.** You move from Beijing to Shanghai. The Beijing entry is
   marked as past and stays linked to the new one.
4. **Store it at home.** Your memory library lives on your computer. To move it,
   stop the service first and
   [follow the guide](https://github.com/QuoteMem/QuoteMem/blob/main/docs/service.md#move-a-data-folder).

Read [one conversation step by step](https://github.com/QuoteMem/QuoteMem/blob/main/docs/how-it-works.md).

## Quick start

The default setup needs your own API key from
[Alibaba Cloud Model Studio](https://bailian.console.aliyun.com/) in the China
region.
[Other models](https://github.com/QuoteMem/QuoteMem/blob/main/docs/configuration.md#models-and-providers)
work too. QuoteMem sends relevant text to the providers you choose, and they
may charge for it.

Install Node.js 20.3 or later and [uv](https://docs.astral.sh/uv/) first.

```bash
npm install -g quotemem
quotemem setup
```

**Just want to look around?** Choose **Open demo** in setup or run
`quotemem sample`. It opens 128 sample memories in a space of their own. Read
the quotes and walk through Parallel City without a key.
[Clear it all](https://github.com/QuoteMem/QuoteMem/blob/main/docs/service.md#sample-memories)
when you're done.

<p align="center">
  <a href="https://quotemem.github.io/QuoteMem/#sample"><picture>
    <source media="(prefers-reduced-motion: reduce)"
            srcset="https://raw.githubusercontent.com/QuoteMem/QuoteMem/main/site/assets/noel-still.webp">
    <img src="https://raw.githubusercontent.com/QuoteMem/QuoteMem/main/docs/images/noel.webp"
         width="720" alt="Snow falls around the Christmas tree as a memory appears above Alex and Emma. They met at a photography workshop.">
  </picture></a>
  <br>The fictional characters from the sample story gather on Place Bellecour in Lyon, where the Christmas lights and snow last from December 1 through February 1.
  <br><sub>Map data: Métropole de Lyon and IGN, 2018 to 2026</sub>
</p>

Then connect the tools you use.

**Claude Code**

```bash
claude plugin marketplace add QuoteMem/QuoteMem --sparse .claude-plugin integrations
claude plugin install quotemem@quotemem
```

**GitHub Copilot CLI**

```bash
copilot plugin marketplace add QuoteMem/QuoteMem
copilot plugin install quotemem@quotemem
```

**Cursor.** Run this in each project, then copy the rule it prints.

```bash
quotemem install cursor --write
```

Check the setup with `quotemem doctor`.

QuoteMem also works with Codex CLI, Gemini CLI, Cline, goose, OpenCode,
OpenClaw, DSH, Devin, Continue, WorkBuddy, Claude Desktop, Cherry Studio and
any MCP client.
[Every tool's setup](https://github.com/QuoteMem/QuoteMem/blob/main/docs/agents.md#install-matrix).

**Now try this.** Connect two tools. In the first, say "Use QuoteMem to
remember where I parked my bike", and tell it where. Once the entry shows up
in **Memories**, start a new chat in the other tool. Ask "Can you check
QuoteMem for where I parked my bike?"

### Desktop app

No Node.js, uv or terminal. Download one file from the
[latest release](https://github.com/QuoteMem/QuoteMem/releases/latest), open
it, set up your models and choose the apps to connect:

- **Windows 10 and 11 (x64):** `QuoteMem-<version>-windows-x64.zip`
- **Mac with Apple silicon, macOS 13.5 or later:** `QuoteMem-<version>-macos-arm64.dmg`

Windows or macOS may warn you the first time you open it.
[The desktop app guide](https://github.com/QuoteMem/QuoteMem/blob/main/docs/desktop.md)
shows what to do.

### Updates

From 0.7.0, the desktop app and the npm install check for a new version once a
day and switch to it when memory is idle. The check sends none of your messages
or memories. To turn it off, open **Settings → Service → Automatic updates**.

If you start the service yourself, or use 0.6.9 or earlier,
[update by hand][update] and keep your memory folder where it is. Each tool's
plugin updates separately. QuoteMem 0.8.0 [opens folders from 0.6.1 onward][folders].

[update]: https://github.com/QuoteMem/QuoteMem/blob/main/docs/agents.md#update-quotemem
[folders]: https://github.com/QuoteMem/QuoteMem/blob/main/docs/service.md#start-fresh

## Build a square you know

In Parallel City, choose **Place → Build your own square**. Enter the
coordinates and confirm which map service gets the rough area. QuoteMem then
[builds it on your computer](https://github.com/QuoteMem/QuoteMem/blob/main/docs/cli.md#build-your-own-place),
and the people in your memories turn up on it.

<p align="center">
  <img src="https://raw.githubusercontent.com/QuoteMem/QuoteMem/main/docs/images/square-en.webp" width="720" alt="The user names a new square Plaza Mayor, pastes its coordinates and picks a map server. QuoteMem builds the square in Trinidad, Cuba, from map data, and the friends stand on the lawn in front of the yellow church.">
  <br><sub>Building Plaza Mayor in Trinidad, Cuba. © <a href="https://www.openstreetmap.org/copyright">OpenStreetMap contributors</a></sub>
</p>

## Good to know

<details>
<summary><b>Is my data sent anywhere?</b></summary>

Your store stays on your computer. QuoteMem sends relevant text to the model
provider you choose. By default it masks the secrets, email addresses and phone
numbers it recognizes. It can miss some, so keep sensitive information out of
the chats you save.
[Privacy data](https://github.com/QuoteMem/QuoteMem/blob/main/docs/configuration.md#privacy-data).

</details>

<details>
<summary><b>Which models can I use?</b></summary>

The default preset uses DeepSeek for chat and review and Qwen for embeddings,
both through Alibaba Cloud Model Studio. You can choose your own
OpenAI-compatible endpoints instead. Embeddings can also run on your computer.

</details>

<details>
<summary><b>What if it mixes up two people?</b></summary>

[Merge two cards for the same person, or split a card](https://github.com/QuoteMem/QuoteMem/blob/main/docs/cli.md#correct-who-a-memory-is-about)
that mixes up two. You see a preview first. You can undo it from the card while
the memories still match the change.

</details>

<details>
<summary><b>Can I bring in past chats?</b></summary>

Yes. In **Memories**, choose **Import chats**. Pick a ChatGPT or Claude export,
a Telegram export in JSON, or
[your own JSON or CSV file](https://github.com/QuoteMem/QuoteMem/blob/main/docs/chat-file.md).
You see a preview before anything is saved.

</details>

<details>
<summary><b>Can I use it on my phone?</b></summary>

Yes, to read, search and add memories. Connect both devices to the same private
network you trust. On the computer, turn on **Settings → Phone** and scan the
code there. Keep the computer awake and QuoteMem running. The Memory web and
Parallel City stay on the computer.
[How](https://github.com/QuoteMem/QuoteMem/blob/main/docs/service.md#use-quotemem-on-your-phone).

</details>

<details>
<summary><b>Can I run just the Python service?</b></summary>

Yes, with Python 3.12 or later. Run `pip install quotemem`, configure the
models and start `quotemem serve`. See
[Run the memory service](https://github.com/QuoteMem/QuoteMem/blob/main/docs/service.md).

</details>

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

MIT licence, see [LICENSE](https://github.com/QuoteMem/QuoteMem/blob/main/LICENSE).
Third-party components are listed in [NOTICE](https://github.com/QuoteMem/QuoteMem/blob/main/NOTICE).
