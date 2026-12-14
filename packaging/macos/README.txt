QuoteMem for Mac（Apple 芯片：M1 及更新）
=========================================

QuoteMem 给 WorkBuddy、Claude Desktop、Cursor 等应用加上长期记忆。它自带运行所需的一切，
不需要安装 Python、Node 或使用终端。

安装
1. 把 QuoteMem 和 QuoteMem Settings 拖到“应用程序”(Applications) 文件夹。
2. 在“应用程序”里双击 QuoteMem。
   第一次打开时，macOS 会提示“无法验证开发者”或“Apple 无法检查其是否包含恶意软件”：
   提示可能会提供“移到废纸篓”。点“完成”或“取消”，然后打开“系统设置” > “隐私与安全性”，
   在页面下方找到“已阻止 QuoteMem”，
   点“仍要打开”，输入登录密码，再点“打开”。之后不会再问。
3. 设置页面会在浏览器中打开：填入模型密钥，勾选要连接的应用，选择是否登录时自动启动，
   然后点“保存”。
4. WorkBuddy：打开 WorkBuddy 的 MCP 设置，在 quotemem 旁点“信任”，然后重启 WorkBuddy。
   Claude Desktop：完全退出后重新打开。

使用
- 记忆服务在菜单栏显示一个图标。再次双击 QuoteMem 会打开记忆控制台。
- 更换密钥或模型、连接新装的应用、开关登录时启动：打开 QuoteMem Settings。
  第一次打开时 macOS 同样会提示，按上面第 2 步为 QuoteMem Settings 单独点“仍要打开”。
- 运行记录在 ~/.quotemem/launch.log。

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
   The first time, macOS says it cannot verify the developer (or that Apple could not check
   it for malicious software). The dialog may offer Move to Trash. Click Done or Cancel, then
   open System Settings > Privacy & Security and find "QuoteMem was blocked" near the bottom.
   Click Open Anyway, enter your login password and click Open. macOS does not ask again.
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
