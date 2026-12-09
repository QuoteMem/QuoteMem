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
升级：解压新版本后双击新的 QuoteMem.exe。它会停止旧版本的记忆服务，开机启动和已连接
      的应用会自动改用新版本，然后可以删除旧文件夹。
移除：双击 Uninstall QuoteMem.exe 并点“是”（停止服务、删除开机启动和应用里的
      QuoteMem 条目），然后删除文件夹。也可以在 QuoteMem Settings 页面底部点
      “卸载 QuoteMem…”，它会打开同一个程序。
你的记忆和设置保存在 %USERPROFILE%\.quotemem 和数据文件夹里，移除 QuoteMem 不会删除它们。
出现问题时，请查看 %USERPROFILE%\.quotemem\launch.log 和 service.log。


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
To upgrade: unzip the new version and double-click its QuoteMem.exe. It stops the old
version's memory service, and sign-in start and the connected apps move to the new folder;
then you can delete the old one.
To remove: double-click Uninstall QuoteMem.exe and click Yes (it stops the service and
removes the sign-in entry and the QuoteMem entries in your apps). Then delete the folder.
Or click "Uninstall QuoteMem…" at the bottom of QuoteMem Settings, which opens the same
program.
Your memories and settings stay in %USERPROFILE%\.quotemem and the data folder; removing
QuoteMem does not delete them.
If something goes wrong, see %USERPROFILE%\.quotemem\launch.log and service.log.
