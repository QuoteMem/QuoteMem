# The desktop app

**On 0.6.9 or earlier, replace the app once by hand.** Quit connected apps
and stop memory from the QuoteMem icon. Follow the replacement steps for
[Windows](#windows) or [Mac](#mac). Keep the [data folder](service.md#start-fresh)
where it is. QuoteMem 0.7.0 opens folders from 0.6.1 onward.

From 0.7.0 the app checks the public version number daily and updates
when memory is idle. The check sends none of your
messages or memories. The setup page
and tray menu show progress. In the memory console, open **Settings →
Service** to see release notes or turn off **Automatic updates**.
If QuoteMem cannot write to the app folder, use the download for your
computer or ask your administrator. If space is low, free space first.

The package in the npm registry has one extra file compared with the
source, `desktop.json`. It lists the size and SHA-256 digest of each
desktop download. The app checks both before replacing its files.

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
The store lives on your computer. Your model providers receive the text
they process. You can also turn on an encrypted
[cloud copy](service.md#cloud-copy). `SHA256SUMS` on the same page lists
each download's SHA-256.

The Windows app is unsigned. The Mac apps have ad hoc signatures and lack
Apple notarization. See the first-opening instructions below.

<details>
<summary>中文</summary>

## 中文说明

1. 在 [Releases 页面](https://github.com/QuoteMem/QuoteMem/releases/latest)
   下载：Windows 10 或 11（x64）选 `QuoteMem-<版本>-windows-x64.zip`，
   Mac（M1 或更新的 Apple 芯片，macOS 13.5 或以上）选
   `QuoteMem-<版本>-macos-arm64.dmg`。不需要安装 Python 或 Node。
2. Windows：在 zip 上点右键 →“全部解压缩”，然后双击文件夹里的
   `QuoteMem.exe`。如果提示“Windows 已保护你的电脑”，请先确认下载来源可信，
   再点“更多信息”→“仍要运行”。解压时尽量选短路径。Windows 11 如果开启了
   “智能应用控制”，可能会阻止这个未签名的程序运行。
   Mac：把 QuoteMem 和 QuoteMem Settings 拖到“应用程序”。两个应用都使用临时签名，
   未经 Apple 公证。双击后若系统阻止打开，点“完成”或“取消”。仅在确认下载来源可信后，
   到“系统设置”→“隐私与安全性”点“仍要打开”，再点“打开”。两个应用需分别确认。
3. 第一次打开会出现设置页。使用推荐配置时，填入阿里云百炼（中国内地地域）的
   API Key，点“检查 Key”，勾选要连接的应用，选择是否登录时启动，点“保存并启动”。
   记忆保存在本机。模型服务商会收到需要处理的文字。即使选择本地向量模型，
   默认的聊天模型仍会调用百炼。也可以开启加密的云端副本。
4. WorkBuddy：第一次连接时 WorkBuddy 会提示这个 MCP 服务器需要信任，在 quotemem
   旁点“信任”，然后重启 WorkBuddy。Claude Desktop：完全退出后重新打开。
5. 以后再打开 QuoteMem 会显示记忆控制台。在记忆宇宙或记忆网中打开人物卡片，
   可以合并同一个人的两张卡片，也可以拆分同名的人。在镜城里可以用触屏
   行走、开车，跳到车上搭车。撞上别的车时，可以把它推开。
   更换 Key、连接新应用、开关登录时启动：
   Windows 双击 `QuoteMem Settings.exe`，Mac 打开 `QuoteMem Settings`。
6. 卸载：Windows 双击 `Uninstall QuoteMem.exe`（或在 QuoteMem Settings 页面底部点
   “卸载 QuoteMem…”），再删除文件夹；Mac 打开 QuoteMem Settings，点页面底部的
   “卸载 QuoteMem…”并确认，QuoteMem 和 QuoteMem Settings 会移到废纸篓。记忆和设置会保留。
7. 使用 0.6.9 或更早版本时，请再手动更新一次。退出已连接的应用，在 QuoteMem
   图标的菜单里选“停止记忆服务”。Windows 用户把新版本解压到另一个程序文件夹，
   打开 QuoteMem.exe，核对登录启动和应用连接。Mac 用户用新磁盘映像中的两个应用
   替换“应用程序”中的旧版，再打开 QuoteMem。[数据文件夹](service.md#start-fresh)
   留在原处。0.7.0 可直接打开从 0.6.1 起各发布版本的数据文件夹。
   从 0.7.0 起，应用每天查询公开版本号，空闲时自动更新。查询时不会发送你的消息或记忆。
   设置页面和托盘菜单会显示进度。在记忆控制台的“设置”里打开“服务”，
   可以查看版本说明或关闭“自动更新”。如果没有写入权限，请用页面提供的链接
   下载适合本机的版本，或联系管理员。空间不足时请先腾出空间。
   npm 软件包比源码多一个 `desktop.json` 文件。应用用它核对下载文件的大小和
   SHA-256 摘要。
8. 要[移动数据文件夹](service.md#move-a-data-folder)，先退出已连接的应用，
   停止记忆服务。把整个数据文件夹移到新位置，在 `~/.quotemem/service.env`
   中把 `QUOTEMEM_DATA_DIR` 设为新的完整路径，再打开 QuoteMem。移动前后使用同一版本。

**遇到问题时**

- 在控制台的“设置”里点“保存报告文件”。先自己查看，再决定是否附在
  [公开的问题报告](https://github.com/QuoteMem/QuoteMem/issues)里。QuoteMem 不会自动发送。
  控制台打不开时，查看数据文件夹下 `log` 里以日期命名的文件。请勿上传
  `crash-….txt`、`launch.log` 或 `service.log`，其中可能包含带用户名的路径。
- Mac 上如果打不开 QuoteMem Settings，仍然可以在“终端”里卸载。
  先推出安装用的磁盘映像，再运行 `open -n -b io.github.quotemem --args --remove`。
  如果两个应用都在“应用程序”里，也可以运行
  `/Applications/QuoteMem.app/Contents/MacOS/QuoteMem --remove`。

</details>

## Windows

1. Download `QuoteMem-<version>-windows-x64.zip`.
2. Right-click it and choose **Extract All**. Do not run it from
   inside the zip: it then only shows a message asking you to extract it.
   Extract it to a short path, such as Documents or `D:\QuoteMem`. Any folder
   name works, including Chinese characters and spaces.
3. Open the extracted `QuoteMem` folder and double-click `QuoteMem.exe`.

   Windows may show **Windows protected your PC** for an unsigned program
   from the internet. Only if you trust the download, click **More info**,
   then **Run anyway**. If Windows asks "Do you want to run this file?",
   click **Run**.
4. The setup page opens in its own window (see [Setup page](#setup-page)).
   Click **Save and start** when you are done.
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
**Stop memory service**. Close QuoteMem Settings.
Extract the new ZIP to a separate folder and open its
`QuoteMem.exe`. Check your sign-in and connected apps in Settings.

**Remove.** Double-click `Uninstall QuoteMem.exe` in the `QuoteMem` folder
and click **Yes**. It stops the service, removes the sign-in entry, and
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

If a step fails, the Windows launcher names it in Chinese and English.
The last message from the command appears in its original language.
Check the path shown in the dialog for the full log. If the launcher
cannot write that file, check the folder permissions and free disk space.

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
**Stop memory service**. Close QuoteMem Settings.
Open the new disk image and replace the apps in
Applications before opening QuoteMem.

**Remove.** Open **QuoteMem Settings**, click **Uninstall QuoteMem…**
at the bottom of the page, and confirm with **Uninstall**. It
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

The setup page runs on your computer (`127.0.0.1`). The session ends after
the console opens or after 15 idle minutes. Checking models, saving and
downloading a local model count as activity. Use the button at the top to
switch between English and Chinese.

- **Models.** **Fast** (recommended): `deepseek-v4.1-flash` without thinking
  and the `qwen3.7-text-embedding` embeddings, both through Alibaba Cloud
  Model Studio (DashScope). **Careful** uses the same models with thinking
  on, which takes longer and is billed. **Local** uses
  the chat model of Fast, with Qwen3 embeddings on this computer (about
  665 MB on first use). Chat still sends text to Model Studio. **Custom**
  lets you set [your own models](configuration.md#quotemem-serve).
  For the command-line equivalents, see [Use with your agents](agents.md).
- **API key.** A Model Studio key from
  [bailian.console.aliyun.com](https://bailian.console.aliyun.com) (China
  region). A DeepSeek platform key or an international Model Studio key is
  refused by these presets. Model Studio bills your account. Leave a key
  field empty to reuse the key saved for the same address.
- **Check key.** Tests the embedding model, then chat. If the embedding
  model needs calibration, this can take several calls. A successful check
  says "Both models answer." If it fails, check the provider address, key,
  account balance and rate limits.
- **Review.** How new memories are checked against the stored ones; fixed
  once the memory store exists ([Review](configuration.md#review)).
- **Connect your apps.** Each app found on this computer, ticked, with the
  file QuoteMem would change (see [Connect your apps](#connect-your-apps)).
  An app that already has a `quotemem` entry of its own is not ticked: tick
  it to replace that entry (the backup keeps it). Unticking an app that is
  connected takes QuoteMem out of it.
- **Start at sign-in.** Ticked the first time.
- **Save and start** saves the settings to
  `~/.quotemem/service.env` (readable by you only), connects or disconnects
  the apps, starts the memory service (again, when it runs with other
  settings), and opens the memory console. It then shows what to do in each
  connected app. Models chosen earlier in the memory console give way to what
  you save here.
- **Uninstall** is available in the desktop app only. **Uninstall QuoteMem…** at the
  bottom of the page removes QuoteMem from this computer: on a Mac after you
  confirm on the page (see **Remove** under [Mac](#mac)), on Windows through
  `Uninstall QuoteMem.exe`, which asks first.

The key never appears in a web address, a command line or a log.

In the console, open a person's card to [merge or split
people](cli.md#correct-who-a-memory-is-about). In [Parallel
City](service.md#memory-universe-and-memory-web), use the touch controls
to walk or drive. Jump onto a car to ride it. In a collision you can push
another car or knock over a passer-by.

## Connect your apps

The MCP server is called `quotemem`. It uses the desktop app's own Node.
For a folder extracted to `D:\QuoteMem`, this is the entry for Claude
Desktop or Cherry Studio.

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
The WorkBuddy entry also has `"type": "stdio"`. These three apps get eight
tools for search, add, history, provenance, listing memories, health and
a two-step forget. Cursor uses a launcher for hooks and normally omits
the add tool. The entries contain no access token. The first tool call
can start a stopped service when automatic start is allowed.

| App | File QuoteMem changes | Then |
|---|---|---|
| WorkBuddy | `~/.workbuddy/mcp.json` or `~/.workbuddy-ai/mcp.json`. `WORKBUDDY_CONFIG_DIR` overrides the folder. If WorkBuddy is missing, the page shows the entry to add by hand. | Click **Trust** next to quotemem, then restart WorkBuddy |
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
   **Trust**. QuoteMem never clicks it for you.
2. Restart WorkBuddy. quotemem turns green with 8 tools.

With **Let WorkBuddy use memory on its own** ticked, the installer also
writes `rules/quotemem.md` under the folder that holds WorkBuddy's
`mcp.json`. This rule asks the model to
search memory before answering anything that may depend on earlier tasks, to
save what you ask it to remember or what is worth keeping, to forget only when
you ask, and never to save passwords, keys or tokens. To stop it, untick the box, or
delete the file. QuoteMem never overwrites or deletes a file of that name that
it did not write.

You can also ask, "Use QuoteMem to remember my preferred name is Sam."

### How much is automatic

In WorkBuddy, Claude Desktop and Cherry Studio memory works through the MCP
tools: the app's model decides when to call them, so a conversation is saved
only when the model calls `quotemem_add`. Cursor also gets
[hooks](agents.md#install-matrix) that can save exchanges automatically.

## Behind a proxy

Calls to a model server on this computer never go through a proxy.

On Windows, when no proxy variable (`HTTPS_PROXY`, `HTTP_PROXY`, `ALL_PROXY`)
is set, the service uses the system proxy only when that proxy is running, and
never for hosts in the system's bypass list. So a proxy app that was closed no
longer blocks the model calls.

## Where things are

| What | Where |
|---|---|
| Desktop setup and keys | `~/.quotemem/service.env` |
| Console model settings and keys | `settings.json` in the data folder |
| Privacy setting | `kept-secrets.json` in the data folder |
| Logs | `log` in the folder of the memories; `~/.quotemem/launch.log` and `~/.quotemem/service.log` (how the app and the service start) |
| Connected apps | `~/.quotemem/connected.json` |
| Default data folder | `~/.local/share/quotemem` (on Windows `C:\Users\<you>\.local\share\quotemem`) |

To [move the data folder](service.md#move-a-data-folder), quit connected
apps and choose **Stop memory service**. Move the whole data folder.
Use the same release before and after the move.
In `~/.quotemem/service.env`, set `QUOTEMEM_DATA_DIR` to the new full path,
then reopen QuoteMem. Leave the settings folder `~/.quotemem` in place.
Wait for the checks to finish before you reopen the connected apps.

Uninstalling or replacing the app keeps your memories and settings. To delete the
memories too, see [how to delete a data
folder](service.md#quickstart-quotemem-serve). Terminal agents on this
computer can share the service. Plugins from the same release can use
the desktop app's Python. Other releases need `uv`.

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
