# The desktop app

**From 0.6.1 or later, keep your folder.** Choose **Stop memory service** in
the menu of the QuoteMem icon and open the new app: it opens the same data
folder as it is.

**From 0.6.0 or an earlier release, [start with an empty
folder](service.md#start-fresh).** Replacing the app leaves the old
[data folder](#where-things-are) in place, so move it aside before you open the
new app.

The desktop app is for people who use an AI app such as WorkBuddy, Claude
Desktop, Cherry Studio or Cursor, and have no Python, Node or terminal. It
needs nothing installed first. You download one file, open it, enter your
model key, and tick the apps to connect.

Each release has two desktop files on the
[Releases page](https://github.com/QuoteMem/QuoteMem/releases/latest):

| File | For |
|---|---|
| `QuoteMem-<version>-windows-x64.zip` | Windows 10 and 11, 64-bit (x64) |
| `QuoteMem-<version>-macos-arm64.dmg` | Mac with Apple silicon (M1 or later), macOS 13.5 or later |

There is no build for Windows on Arm, Intel Macs or Linux. On those, use the
npm package and uv ([Quick start](../README.md#quick-start)).

The files are built by GitHub Actions from the release tag. They hold the
release's own Python package and npm package, unchanged, with a Python
(python-build-standalone) and the official Node. QuoteMem downloads more only
when you choose it: the [local embedding model](configuration.md#embeddings-on-this-computer),
a [place for Parallel City](cli.md#manage-parallel-city-places) or, on Windows, the
[tools for 3D models](cli.md#build-3d-models-of-places-from-your-photos).
The memories stay on your computer; the model calls go to your
model provider. `SHA256SUMS` on the same page lists each file's SHA-256.

The Windows app is unsigned. The Mac apps have ad hoc signatures and lack
Apple notarization. See the first-opening instructions below.

## 中文说明

1. 在 [Releases 页面](https://github.com/QuoteMem/QuoteMem/releases/latest)
   下载：Windows 选 `QuoteMem-<版本>-windows-x64.zip`，Mac（M1 及更新的
   Apple 芯片）选 `QuoteMem-<版本>-macos-arm64.dmg`。不需要安装 Python 或 Node。
2. Windows：在 zip 上点右键 →“全部解压缩”，然后双击文件夹里的
   `QuoteMem.exe`。如果提示“Windows 已保护你的电脑”，点“更多信息”→“仍要运行”。
   Mac：把 QuoteMem 和 QuoteMem Settings 拖到“应用程序”。两个应用都使用临时签名，
   未经 Apple 公证。双击后若系统阻止打开，点“完成”或“取消”。仅在确认下载来源可信后，
   到“系统设置”→“隐私与安全性”点“仍要打开”，再点“打开”。两个应用需分别确认。
3. 第一次打开会出现设置页：填入阿里云百炼（中国内地地域）的 API Key，点“检查 Key”，
   勾选要连接的应用，选择是否开机启动，点“保存并启动”。
4. WorkBuddy：第一次连接时 WorkBuddy 会提示这个 MCP 服务器需要信任，在 quotemem
   旁点“信任”，然后重启 WorkBuddy。Claude Desktop：完全退出后重新打开。
5. 以后再打开 QuoteMem 会显示记忆控制台。更换 Key、连接新应用、开关开机启动：
   Windows 双击 `QuoteMem Settings.exe`，Mac 打开 `QuoteMem Settings`。
6. 卸载：Windows 双击 `Uninstall QuoteMem.exe`（或在 QuoteMem Settings 页面底部点
   “卸载 QuoteMem…”），再删除文件夹；Mac 打开 QuoteMem Settings，点页面底部的
   “卸载 QuoteMem…”并确认，QuoteMem 和 QuoteMem Settings 会移到废纸篓。记忆和设置会保留。
7. 升级：先在 QuoteMem 图标的菜单里选“停止记忆服务”，再换成新版本，记忆会保留。
   从 0.6.0 或更早的版本升级时，请先移走旧的[数据文件夹](#where-things-are)，用空文件夹开始。

## Windows

1. Download `QuoteMem-<version>-windows-x64.zip`.
2. Right-click it and choose **Extract All** (全部解压缩). Do not run it from
   inside the zip: it then only shows a message asking you to extract it.
   Extract it to a short path, such as Documents or `D:\QuoteMem`. Any folder
   name works, including Chinese characters and spaces.
3. Open the extracted `QuoteMem` folder and double-click `QuoteMem.exe`.

   Windows shows **Windows protected your PC** (Windows 已保护你的电脑) for an
   unsigned program from the internet. Click **More info** (更多信息), then
   **Run anyway** (仍要运行). If Windows asks "Do you want to run this file?"
   (打开文件 - 安全警告), click **Run** (运行).

   To skip these questions, unblock the zip before you extract it: right-click
   the zip, choose **Properties** (属性), tick **Unblock** (解除锁定) and click
   OK.
4. The setup page opens in its own window (see [Setup page](#setup-page)).
   Click **Save and start** (保存并启动) when you are done.
5. The memory service runs in the background, with a QuoteMem icon in the
   taskbar's notification area. No console window opens.

In the `QuoteMem` folder:

| File | What it does |
|---|---|
| `QuoteMem.exe` | Starts the memory service if it is not running and opens the memory console. The first time, it opens the setup page instead. |
| `QuoteMem Settings.exe` | Opens the setup page again: change the key or the models, connect an app you installed later, turn sign-in start on or off. |
| `Uninstall QuoteMem.exe` | Asks first, then removes QuoteMem from this computer (see **Remove** below). |
| `README.txt` | These steps, in Chinese and English. |

**Start at sign-in.** When it is ticked on the setup page, QuoteMem adds a
`QuoteMem` value under
`HKEY_CURRENT_USER\Software\Microsoft\Windows\CurrentVersion\Run` that runs
`QuoteMem.exe signin`. It starts the service and opens nothing. No
administrator rights are needed.

**Replace the Windows app.** Right-click the QuoteMem icon and choose
**Stop memory service** (停止记忆服务). From 0.6.0 or earlier, also follow the
empty-folder steps above. Extract the new ZIP to a separate folder and open its
`QuoteMem.exe`. Check your sign-in and connected apps in Settings.

**Remove.** Double-click `Uninstall QuoteMem.exe` in the `QuoteMem` folder
and click **Yes** (是). It stops the service, removes the sign-in entry, and
takes QuoteMem's entries out of the connected apps (`QuoteMem.exe --remove`
does the same without asking). The sign-in entry and the service of a newer
QuoteMem folder are left alone. The uninstaller waits for background senders.
If it names a program that is still open, close that program and try again.
Unsent turns stay on disk. After uninstall finishes, you can remove the old
application folder. Your memories and settings
stay (see [Where things are](#where-things-are)).
The **Uninstall QuoteMem…** button at the bottom of QuoteMem Settings opens
the same program.

**Smart App Control.** On a Windows 11 computer where Smart App Control is on
(Settings > Privacy & security > Windows Security > App & browser control),
Windows blocks unsigned programs from the internet and offers no Run anyway.
QuoteMem cannot run there until it is code-signed.

**Antivirus.** Some antivirus programs warn about unsigned programs. The three
small `.exe` files at the top of the folder are built from
`packaging/windows/QuoteMem.cs` in this repository and only start
`python\pythonw.exe launch.pyw`. To check a download, compare
`certutil -hashfile QuoteMem-<version>-windows-x64.zip SHA256` with its line
in `SHA256SUMS`.

## Mac

1. Download `QuoteMem-<version>-macos-arm64.dmg` and open it.
2. Drag **QuoteMem** and **QuoteMem Settings** onto the **Applications**
   folder beside them. Run QuoteMem from Applications, not from the disk
   image: from there it asks you to move it.
3. Open QuoteMem from Applications.

   Gatekeeper can block the first opening because the app is signed ad hoc
   and Apple has not notarized it. If macOS cannot verify the developer,
   click **Done** or **Cancel**. Only if you trust the download, open
   **System Settings → Privacy & Security**, scroll down to QuoteMem, click
   **Open Anyway**, authenticate if asked and click **Open**. If macOS
   reports damage or malware, stop. See [Apple’s guidance](https://support.apple.com/en-us/102445).
4. The setup page opens in a browser window (see [Setup page](#setup-page)).
5. The memory service runs in the background, with a QuoteMem icon in the
   menu bar. QuoteMem has no Dock icon. Opening QuoteMem again opens the
   memory console.

**Start at sign-in.** When it is ticked, QuoteMem writes
`~/Library/LaunchAgents/io.github.quotemem.start.plist`, which runs
`QuoteMem --autostart` when you log in: it starts the service and opens
nothing.

**Change settings later.** Open **QuoteMem Settings** from Applications: it
opens the setup page again (change the key or the models, connect an app
installed later, turn the start at sign-in on or off). The first time, macOS
asks about it as it did for QuoteMem. Dismiss that dialog with **Done** or
**Cancel**, then click **Open Anyway** separately for QuoteMem Settings.

**Replace the Mac app.** Control-click the menu bar icon and choose
**Stop memory service** (停止记忆服务). From 0.6.0 or earlier, also follow the
empty-folder steps above. Open the new disk image and replace the apps in
Applications before opening QuoteMem.

**Remove.** Open **QuoteMem Settings**, click **Uninstall QuoteMem…**
(卸载 QuoteMem…) at the bottom of the page, and confirm with **Uninstall**. It
turns off the start at sign-in, takes QuoteMem's entries out of the connected
apps (and WorkBuddy's rule file), stops the memory service and its menu bar
icon, and moves QuoteMem and QuoteMem Settings to the Trash (to restore
them, drag them out of the Trash). The sign-in item and the service of
another QuoteMem copy that still exists are left alone. Your memories and
settings stay (see [Where things are](#where-things-are)).

Use **Uninstall** before dragging the app to the Trash. Dragging it by
itself leaves its sign-in item, connected-app entries, WorkBuddy rule and
running service in place. The app configuration backup named
`mcp.json.quotemem.bak` is kept so you can restore the previous settings.

If your user cannot change the folder the apps are in (a standard account
and `/Applications`), or macOS refuses the move, a Finder window shows the
app: drag it to the Trash; Finder may ask for an administrator's password.

If QuoteMem Settings does not open, run this in Terminal. It does the same,
without asking:

```bash
open -n -b io.github.quotemem --args --remove
```

If it asks you to move QuoteMem to the Applications folder first, macOS
picked the copy on the disk image: eject the QuoteMem disk image and run the
line again, or run the app's own launcher, with `<folder>` the folder
QuoteMem is in:

```bash
"<folder>/QuoteMem.app/Contents/MacOS/QuoteMem" --remove
```

For a while after that, macOS may still list QuoteMem under **System
Settings** > **General** > **Login Items** > **App Background Activity**.
That is macOS's own record; it goes away by itself.

## Setup page

The page runs on your own computer (`127.0.0.1`) and closes after you save,
or after 15 idle minutes. Downloading the local model is not idle time. It is
in Chinese or English; the button at the top switches.

- **Models.** **Fast** (recommended): `deepseek-v4.1-flash` without thinking
  and the `qwen3.7-text-embedding` embeddings, both through Alibaba Cloud
  Model Studio (DashScope); memories are saved in seconds. **Careful**: the
  same models with thinking on; slower, and thinking is billed. **Local**:
  the chat model of Fast, with Qwen3 embeddings on this computer (about
  665 MB, downloaded once; the page shows how far it is). **Custom**:
  any OpenAI-compatible chat and embedding endpoints; a server on this
  computer needs no key. The presets are the
  `fast` and `default` presets of `quotemem setup`
  ([Use with your agents](agents.md)).
- **API key.** A Model Studio key from
  [bailian.console.aliyun.com](https://bailian.console.aliyun.com) (China
  region). A DeepSeek platform key or an international Model Studio key is
  refused. Model Studio bills your own account. A saved key is kept when you
  leave the field empty.
- **Check key.** Calls each model once. It says "Both models answer.", or why not: a
  refused key, an overdue account (Arrearage), a rate limit or refused
  settings.
- **Review.** How new memories are checked against the stored ones; fixed
  once the memory store exists ([Review](configuration.md#review)).
- **Connect your apps.** Each app found on this computer, ticked, with the
  file QuoteMem would change (see [Connect your apps](#connect-your-apps)).
  An app that already has a `quotemem` entry of its own is not ticked: tick
  it to replace that entry (the backup keeps it). Unticking an app that is
  connected takes QuoteMem out of it.
- **Start at sign-in.** Ticked the first time.
- **Save and start** (保存并启动). Saves the settings to
  `~/.quotemem/service.env` (readable by you only), connects or disconnects
  the apps, starts the memory service (again, when it runs with other
  settings), and opens the memory console. It then shows what to do in each
  connected app. Models chosen earlier in the memory console give way to what
  you save here.
- **Uninstall** (卸载), in the desktop app only. **Uninstall QuoteMem…** at the
  bottom of the page removes QuoteMem from this computer: on a Mac after you
  confirm on the page (see **Remove** under [Mac](#mac)), on Windows through
  `Uninstall QuoteMem.exe`, which asks first.

The key never appears in a web address, a command line or a log.

## Connect your apps

QuoteMem adds one MCP server, `quotemem`, to each app you tick. The entry runs
the desktop app's own Node; for a folder extracted to `D:\QuoteMem` it reads:

```json
{
  "mcpServers": {
    "quotemem": {
      "command": "D:\\QuoteMem\\node\\node.exe",
      "args": ["D:\\QuoteMem\\app\\integrations\\cli\\quotemem.mjs", "mcp"],
      "env": { "QUOTEMEM_AUTO": "0" },
      "description": "QuoteMem (added by the QuoteMem installer)"
    }
  }
}
```

On a Mac the paths are inside `/Applications/QuoteMem.app/Contents/Resources`.
The app gets 8 tools: search, add, history, provenance, the list of what is
remembered, and a two-step forget. No token is written into the app's file.
If the service is not running, the first tool call starts it.

| App | File QuoteMem changes | Then |
|---|---|---|
| WorkBuddy | `~/.workbuddy/mcp.json` (else `~/.workbuddy-ai/mcp.json`; the folder `WORKBUDDY_CONFIG_DIR` names when it is set); on Windows `~` is `C:\Users\<you>`. When WorkBuddy is not found, the page shows the entry to add by hand | Click **Trust** (信任) next to quotemem, then restart WorkBuddy |
| Claude Desktop | Windows: `%APPDATA%\Claude\claude_desktop_config.json` (the Microsoft Store version keeps it under `%LOCALAPPDATA%\Packages\Claude_*\LocalCache\Roaming\Claude`); Mac: `~/Library/Application Support/Claude/claude_desktop_config.json` | Quit it fully (also from the tray or menu bar) and open it again |
| Cursor | `~/.cursor/mcp.json` and `~/.cursor/hooks.json` | Restart Cursor |
| Cherry Studio | none: it keeps its servers in its own store | Settings > MCP Servers > Add Server > Import from JSON, paste the entry the page shows, save, and turn it on |

A file is changed only when the app's folder exists. Everything else in it is
kept, and its text from before QuoteMem is kept as `<file>.quotemem.bak`. A file
that is not plain JSON (with comments, for example) is never rewritten: the
page shows the entry to add by hand. Each change is recorded in
`~/.quotemem/connected.json`. Removing QuoteMem takes out only the entries
that start this copy of it, or a copy that is gone.

### WorkBuddy

1. After **Save and start**, open WorkBuddy. In its MCP settings, quotemem
   shows "This MCP server requires your trust before first connection". Click
   **Trust** (信任). QuoteMem never clicks it for you.
2. Restart WorkBuddy. quotemem turns green with 8 tools.

WorkBuddy's model calls the memory tools only when it is told to. So
connecting WorkBuddy also writes a rule file, `~/.workbuddy/rules/quotemem.md`
(the setup page's "Let WorkBuddy use memory on its own" box, ticked). WorkBuddy
applies the rules in that folder to every task. This one tells its model to
search memory before answering anything that may depend on earlier tasks, to
save what you ask it to remember or what is worth keeping, to forget only when
you ask, and never to save passwords or keys. To stop it, untick the box, or
delete the file. QuoteMem never overwrites or deletes a file of that name that
it did not write.

You can also ask outright: "用 quotemem 记住……" (remember with quotemem) or
"用 quotemem 搜一下……" (search quotemem for ...).

### How much is automatic

In WorkBuddy, Claude Desktop and Cherry Studio memory works through the MCP
tools: the app's model decides when to call them, so a conversation is saved
only when the model calls `quotemem_add`. Cursor also gets hooks, which save
every conversation ([what they do](agents.md#install-matrix)).

## Behind a proxy

Calls to a model server on this computer never go through a proxy.

On Windows, when no proxy variable (`HTTPS_PROXY`, `HTTP_PROXY`, `ALL_PROXY`)
is set, the service uses the system proxy only when that proxy is running, and
never for hosts in the system's bypass list. So a proxy app that was closed no
longer blocks the model calls.

## Where things are

| What | Where |
|---|---|
| Settings and the key | `~/.quotemem/service.env` |
| Logs | `log` in the folder of the memories; `~/.quotemem/launch.log` and `~/.quotemem/service.log` (how the app and the service start) |
| Connected apps | `~/.quotemem/connected.json` |
| Memories | `~/.local/share/quotemem` (on Windows `C:\Users\<you>\.local\share\quotemem`) |

Uninstalling or replacing the app leaves these files in place. To delete the
memories too, see [how to delete a data
folder](service.md#quickstart-quotemem-serve). The npm plugins of the terminal agents
on the same computer use the same service: when the desktop app is set up,
they start it with the desktop app's Python, so `uv` is not needed for them
either.

## Report a problem

In the console, open **Settings** and click **Save a report file**. Read the
file, then attach it to an
[issue](https://github.com/QuoteMem/QuoteMem/issues). It holds no memories,
messages, names, keys or paths, and QuoteMem does not send it by itself. An
issue on GitHub is public. When the console does not open, run the `report`
[command](#commands). More: [Report a problem](service.md#report-a-problem).

## Commands

For support, `QuoteMem.exe` on Windows takes these arguments:

| Argument | What it does |
|---|---|
| none | Start the service and open the console; the setup page the first time |
| `--setup` | Open the setup page (what `QuoteMem Settings.exe` does) |
| `--open` | Open the memory console |
| `--start`, `--stop` | Start or stop the memory service |
| `signin` | Start the service and open nothing (the sign-in entry runs this) |
| `--remove` | Stop the service, remove the sign-in entry and the app entries; the folder stays |
| `--uninstall` | The same, after asking (what `Uninstall QuoteMem.exe` does) |

On a Mac, `QuoteMem.app/Contents/MacOS/QuoteMem` (in the folder you keep
QuoteMem.app in) takes none, `--setup` (what QuoteMem Settings runs),
`--autostart` (what `signin` is on Windows) and `--remove` (what the
Uninstall button does, without asking; `open -n -b io.github.quotemem --args
--remove` runs it wherever the app is).

The same `quotemem` command as the npm package is inside, run by the bundled
Node. For example, on Windows, in the `QuoteMem` folder (on a Mac, the
same with `Contents/Resources/node/bin/node` and
`Contents/Resources/app/integrations/cli/quotemem.mjs`):

```bat
node\node.exe app\integrations\cli\quotemem.mjs status
node\node.exe app\integrations\cli\quotemem.mjs doctor
node\node.exe app\integrations\cli\quotemem.mjs report
```

`quotemem setup --ui`, `quotemem start`, `quotemem autostart on|off|status`,
`quotemem uninstall` and `quotemem install workbuddy|claude-desktop|cherry-studio`
are described in
[Use with your agents](agents.md#desktop-apps).
