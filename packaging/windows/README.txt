QuoteMem 使用说明（Windows）
==========================

QuoteMem 让 WorkBuddy、Claude Desktop、Cursor 等 AI 应用记住你说过的话。
这个文件夹里已经带好了需要的一切，不用安装 Python 或 Node。

1. 先解压：在压缩包上点右键 →“全部解压缩”。不要在压缩包里直接双击运行。
   请解压到路径较短的地方，例如“文档”或 D:\QuoteMem。
2. 双击 QuoteMem 文件夹里的 QuoteMem.exe。
   如果 Windows 提示“Windows 已保护你的电脑”，点“更多信息”→“仍要运行”。
   如果 Windows 11 开启了“智能应用控制”，未签名的程序无法运行，QuoteMem 暂时不能使用。
3. 第一次会打开设置页：填入阿里云百炼（DashScope）的 API Key，勾选要连接的应用，
   选择是否开机自动启动，然后点“保存”。
4. WorkBuddy：打开 设置 → MCP，在 quotemem 旁点“信任”，然后重启 WorkBuddy。
   需要时可以直接说“用 quotemem 记住……”或“用 quotemem 搜一下……”。
5. 以后双击 QuoteMem.exe 会打开 QuoteMem 控制台（查看和删除记忆）。

更换 API Key、连接新装的应用、打开或关闭开机启动：双击 QuoteMem Settings.exe。
升级：从 0.6.1 或更新的版本升级时，记忆会保留，新版本直接使用原来的记忆文件夹。
      1. 退出已连接的应用。在任务栏的 QuoteMem 图标上点右键，选“停止记忆服务”。
      2. 解压新版本，双击新的 QuoteMem.exe。开机启动和已连接的应用会自动改用新版本，
         然后可以删除旧的程序文件夹。
      从 0.6.0 或更早的版本升级时，新版本不能使用旧版本保存的记忆。请在第 2 步之前，把
      %USERPROFILE%\.local\share\quotemem 改个名字，例如 quotemem-old，并保留它。
      如果你设置过 QUOTEMEM_DATA_DIR，请把它改成一个新的空文件夹。
      需要以前的聊天时，可以重新导入：
      https://github.com/QuoteMem/QuoteMem/blob/main/docs/service.md#import-past-conversations
移除：双击 Uninstall QuoteMem.exe 并点“是”（停止服务、删除开机启动和应用里的
      QuoteMem 条目），然后删除文件夹。也可以在 QuoteMem Settings 页面底部点
      “卸载 QuoteMem…”，它会打开同一个程序。
你的记忆和设置保存在 %USERPROFILE%\.quotemem 和数据文件夹里，移除 QuoteMem 不会删除它们。
出现问题时：打开 QuoteMem 控制台的“设置”，点“保存报告文件”。先看一遍，再自己附到
      https://github.com/QuoteMem/QuoteMem/issues 的 issue 里（issue 是公开的）。
      报告里没有记忆、消息、名字、密钥或路径，QuoteMem 也不会自动发送它。
      控制台打不开时，请附上 %USERPROFILE%\.local\share\quotemem\log 里以日期命名的最新文件，
      例如 2026-12-23.jsonl。不要发送 crash-....txt、launch.log 或 service.log：
      里面可能有带用户名的路径。


QuoteMem for Windows
====================

QuoteMem lets AI apps such as WorkBuddy, Claude Desktop and Cursor remember what you told
them. Everything it needs is in this folder: no Python or Node to install.

1. Unzip first: right-click the download > Extract All. Do not run it from inside the zip.
   Pick a short path, such as Documents or D:\QuoteMem.
2. Double-click QuoteMem.exe in the QuoteMem folder.
   If Windows says "Windows protected your PC", click More info > Run anyway.
   If Smart App Control is on (Windows 11), unsigned programs cannot run, and neither can
   QuoteMem for now.
3. The first time, the setup page opens: enter your Alibaba Cloud Model Studio (DashScope)
   API key, tick the apps to connect, choose whether QuoteMem starts when you sign in, and
   click Save.
4. WorkBuddy: open Settings > MCP, click Trust next to quotemem, and restart WorkBuddy.
   You can say "use quotemem to remember ..." or "search quotemem for ...".
5. Later, double-clicking QuoteMem.exe opens the QuoteMem console (see and delete memories).

To change the API key, connect an app you installed later, or turn sign-in start on or off:
double-click QuoteMem Settings.exe.
To upgrade: from 0.6.1 or later your memories stay. The new version uses the same memory folder.
   1. Quit the connected apps. Right-click the QuoteMem icon in the taskbar and choose
      Stop memory service.
   2. Unzip the new version and double-click its QuoteMem.exe. Sign-in start and the connected
      apps move to the new version; then you can delete the old program folder.
   From 0.6.0 or earlier, the new version cannot use the memories saved by the old one. Before
   step 2, rename %USERPROFILE%\.local\share\quotemem, for example to quotemem-old, and keep
   it. If you set QUOTEMEM_DATA_DIR, point it to a new, empty folder instead.
   To bring back past chats, import them again:
   https://github.com/QuoteMem/QuoteMem/blob/main/docs/service.md#import-past-conversations
To remove: double-click Uninstall QuoteMem.exe and click Yes (it stops the service and
removes the sign-in entry and the QuoteMem entries in your apps). Then delete the folder.
Or click "Uninstall QuoteMem…" at the bottom of QuoteMem Settings, which opens the same
program.
Your memories and settings stay in %USERPROFILE%\.quotemem and the data folder; removing
QuoteMem does not delete them.
If something goes wrong: open Settings in the QuoteMem console and click "Save a report
file". Read it, then attach it to an issue at https://github.com/QuoteMem/QuoteMem/issues
(an issue is public). It holds no memories, messages, names, keys or paths, and QuoteMem does
not send it by itself. When the console does not open, attach the newest file in
%USERPROFILE%\.local\share\quotemem\log whose name is a date, such as 2026-12-23.jsonl.
Do not send crash-....txt, launch.log or service.log: they can hold paths with your account
name.
