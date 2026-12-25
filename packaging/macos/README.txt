QuoteMem for Mac（Apple 芯片：M1 及更新）
=========================================

QuoteMem 给 WorkBuddy、Claude Desktop、Cursor 等应用加上长期记忆。它自带运行所需的一切，
不需要安装 Python、Node 或使用终端。

安装
1. 把 QuoteMem 和 QuoteMem Settings 拖到“应用程序”(Applications) 文件夹。
2. 在“应用程序”里双击 QuoteMem。
   两个应用都使用临时签名，未经 Apple 公证。首次打开时若提示无法验证开发者，
   点“完成”或“取消”。仅在确认下载来源可信后，到“系统设置”→“隐私与安全性”，
   找到 QuoteMem，点“仍要打开”，按提示验证身份，再点“打开”。
3. 设置页面会在浏览器中打开：填入模型密钥，勾选要连接的应用，选择是否登录时自动启动，
   然后点“保存”。
4. WorkBuddy：打开 WorkBuddy 的 MCP 设置，在 quotemem 旁点“信任”，然后重启 WorkBuddy。
   Claude Desktop：完全退出后重新打开。

使用
- 记忆服务在菜单栏显示一个图标。再次双击 QuoteMem 会打开记忆控制台。
- 更换密钥或模型、连接新装的应用、开关登录时启动：打开 QuoteMem Settings。
  第一次打开时 macOS 同样会提示，按上面第 2 步为 QuoteMem Settings 单独点“仍要打开”。
- 运行记录在 ~/.quotemem/launch.log。

升级
从 0.6.1 或更新的版本升级时，记忆会保留，新版本直接使用原来的记忆文件夹。
1. 退出已连接的应用。按住 Control 点菜单栏的 QuoteMem 图标，选“停止记忆服务”。
2. 用新的 QuoteMem 和 QuoteMem Settings 替换“应用程序”里的旧版本，再打开 QuoteMem。
从 0.6.0 或更早的版本升级时，新版本不能使用旧版本保存的记忆。请在第 2 步之前，在 Finder 里选
“前往”→“前往文件夹…”，输入 ~/.local/share，把 quotemem 改个名字，例如 quotemem-old，并保留它。
如果你设置过 QUOTEMEM_DATA_DIR，请把它改成一个新的空文件夹。
需要以前的聊天时，可以重新导入：
https://github.com/QuoteMem/QuoteMem/blob/main/docs/service.md#import-past-conversations

卸载
1. 打开 QuoteMem Settings，在页面底部点“卸载 QuoteMem…”，再点“卸载”确认。QuoteMem 会关闭
   登录时启动、从已连接的应用中移除、停止记忆服务，并把 QuoteMem 和 QuoteMem Settings
   移到废纸篓。记忆和设置保留在 ~/.quotemem 和数据文件夹中。
   如果没能移到废纸篓，Finder 会显示 QuoteMem：把它拖到废纸篓即可。
2. 打不开 QuoteMem Settings 时：打开“终端”，粘贴下面这一行并回车，效果相同：
   open -n -b io.github.quotemem --args --remove
   如果它提示先把 QuoteMem 拖到“应用程序”文件夹：先推出 QuoteMem 磁盘映像再运行一次，
   或者运行下面这一行（<文件夹> 换成 QuoteMem 所在的文件夹）：
   "<文件夹>/QuoteMem.app/Contents/MacOS/QuoteMem" --remove


QuoteMem for Mac (Apple silicon: M1 or later)
=============================================

QuoteMem gives WorkBuddy, Claude Desktop, Cursor and other apps a long-term memory. It
carries everything it needs: no Python, Node or Terminal.

Install
1. Drag QuoteMem and QuoteMem Settings to the Applications folder.
2. Open QuoteMem from Applications.
   Both apps are signed ad hoc and lack Apple notarization. If macOS cannot verify the
   developer on first opening, click Done or Cancel. Only if you trust the download, open
   System Settings > Privacy & Security, scroll down to QuoteMem and click Open Anyway.
   Authenticate if asked and click Open.
3. The setup page opens in your browser: enter your model key, tick the apps to connect,
   choose whether QuoteMem starts when you sign in, and click Save.
4. WorkBuddy: open WorkBuddy's MCP settings, click Trust next to quotemem, and restart
   WorkBuddy. Claude Desktop: quit it fully and open it again.

Use
- The memory service shows an icon in the menu bar. Opening QuoteMem again opens the memory
  console.
- To change the key or the models, connect an app installed later, or turn the start at
  sign-in on or off: open QuoteMem Settings. The first time, macOS asks about it too. Follow
  step 2 again to click Open Anyway separately for QuoteMem Settings.
- Each run is logged in ~/.quotemem/launch.log.

Upgrade
From 0.6.1 or later your memories stay. The new version uses the same memory folder.
1. Quit the connected apps. Control-click the QuoteMem icon in the menu bar and choose
   Stop memory service.
2. Replace QuoteMem and QuoteMem Settings in Applications with the new ones, then open
   QuoteMem.
From 0.6.0 or earlier, the new version cannot use the memories saved by the old one. Before
step 2, choose Go > Go to Folder in Finder and enter ~/.local/share. Rename quotemem, for
example to quotemem-old, and keep it. If you set QUOTEMEM_DATA_DIR, point it to a new, empty
folder instead.
To bring back past chats, import them again:
https://github.com/QuoteMem/QuoteMem/blob/main/docs/service.md#import-past-conversations

Uninstall
1. Open QuoteMem Settings, click "Uninstall QuoteMem…" at the bottom of the page, then click
   Uninstall. QuoteMem turns off the start at sign-in, takes itself out of the connected apps,
   stops the memory service, and moves QuoteMem and QuoteMem Settings to the Trash. Your
   memories and settings stay in ~/.quotemem and the data folder.
   If an app could not be moved to the Trash, Finder shows it: drag it to the Trash.
2. If QuoteMem Settings does not open: open Terminal, paste this line and press Return. It
   does the same:
   open -n -b io.github.quotemem --args --remove
   If it asks you to move QuoteMem to the Applications folder first, eject the QuoteMem disk
   image and run the line again, or run
   "<folder>/QuoteMem.app/Contents/MacOS/QuoteMem" --remove
   with <folder> the folder QuoteMem is in.
