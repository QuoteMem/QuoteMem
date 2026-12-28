// QuoteMem.exe: the program a user double-clicks at the top of the unzipped Windows folder.
//
// It is a Windows-subsystem program, so no console window opens, and it does one thing: run
//
//     "<folder>\python\pythonw.exe" -I "<folder>\launch.pyw" <its own arguments>
//
// wait for it and exit with its exit code (launch.pyw's are 0 to 4; a pythonw.exe that was ended
// from outside, or crashed, gave none: a start is run again within its one wait, anything else
// exits 1, and a line in ~\.quotemem\launch.log says so). pythonw.exe has no console either.
// Everything else
// (starting the service, the setup page, the console, autostart, --remove) is in launch.pyw.
// Built with /define:SETTINGS it is "QuoteMem Settings.exe", which runs --setup when it is given
// no arguments; built with /define:UNINSTALL it is "Uninstall QuoteMem.exe", which runs
// --uninstall (launch.pyw asks first, then removes).
//
// packaging/build_bundle.py compiles it with the C# compiler of .NET Framework 4 that every
// Windows 10 and 11 has, so the build needs no other toolchain.

using System;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Runtime.InteropServices;
using System.Security.AccessControl;
using System.Text;
using System.Threading;
using Microsoft.Win32.SafeHandles;

static class QuoteMemLauncher
{
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    static extern int MessageBoxW(IntPtr owner, string text, string caption, uint type);

    [DllImport("user32.dll")]
    static extern IntPtr GetProcessWindowStation();

    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    static extern bool GetUserObjectInformationW(IntPtr handle, int index, StringBuilder info, int length, out int needed);

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern int GetFinalPathNameByHandleW(SafeFileHandle file, StringBuilder path, int length, int flags);

    const uint IconError = 0x10;
    const int ObjectName = 2;  // UOI_NAME
    // launch.pyw's "could not": the reason is in launch.log.
    const int CouldNot = 1;
    // The highest of launch.pyw's exit codes (4: the setup page found no browser window).
    const int LastCode = 4;
    // Only repeated crashes of the launcher count against this limit.
    const int StartAttempts = 3;
    const int PollMs = 500;
    // A log line is tried this often, so it costs a start less than one poll.
    const int NoteTries = 5;
    const int NotePauseMs = 100;

    static int Main(string[] args)
    {
#if !SETTINGS && !UNINSTALL
        // Only the updater's private copy exchanges directories.
        if (AppDomain.CurrentDomain.FriendlyName == "Swap.exe"
            && Path.GetFileName(typeof(QuoteMemLauncher).Assembly.Location) == "Swap.exe")
            return Swap.Run(args);
#endif
        string root = Root();
        string pythonw = Path.Combine(root, "python", "pythonw.exe");
        string script = Path.Combine(root, "launch.pyw");
        if (!File.Exists(pythonw) || !File.Exists(script))
        {
            // Started from inside the zip (Explorer copies only this file to a temporary folder),
            // or from a folder that lost its python folder.
            Tell("请先解压整个压缩包（右键 → 全部解压缩），再双击解压出的文件夹里的 QuoteMem.exe。\n\n"
                 + "Unzip the whole download first (right-click > Extract All), then double-click "
                 + "QuoteMem.exe in the unzipped folder.\n\n" + root);
            return 2;
        }
        bool clicked = args.Length == 0;
#if SETTINGS
        if (args.Length == 0) args = new string[] { "--setup" };
#elif UNINSTALL
        if (args.Length == 0) args = new string[] { "--uninstall" };
#endif
        StringBuilder line = new StringBuilder("-I ");
        line.Append(Quote(script));
        foreach (string arg in args) line.Append(' ').Append(Quote(arg));
        ProcessStartInfo start = new ProcessStartInfo(pythonw, line.ToString());
        start.UseShellExecute = false;
        start.WorkingDirectory = root;
        // A start says what the service's own state is, so one whose pythonw.exe was ended is
        // run again, as launch.pyw does with node.exe.
        bool starts = clicked ? Starts("launch") : Starts(args[0]);
        int attempts = 0;
        try
        {
            for (;;)
            {
                int code;
                using (Process child = Process.Start(start))
                {
                    child.WaitForExit();
                    code = child.ExitCode;
                }
                // launch.pyw exits with 0 to 4 only (its docstring). Any other code means
                // pythonw.exe was ended from outside (TerminateProcess gives -1) or crashed: it
                // gave no result, and such a code is never passed on.
                if (code >= 0 && code <= LastCode) return code;
                bool again = starts && ++attempts < StartAttempts;
                string log = Note(string.Format(CultureInfo.InvariantCulture,
                    "-- pythonw.exe gave no result (exit 0x{0:X8}: another program ended it, or it crashed); {1}",
                    code, again ? "running it again within the same start" : "QuoteMem.exe exits 1"));
                if (again)
                {
                    Thread.Sleep(PollMs);
                    continue;
                }
                // A click gets a box, as launch.pyw gives one; a sign-in or a command line does not.
                if (clicked)
                    Tell("QuoteMem 未能完成这一步。详情见：\n" + log + "\n\n"
                         + "QuoteMem could not finish this step. Details:\n" + log);
                return CouldNot;
            }
        }
        catch (Exception error)
        {
            Tell("QuoteMem 无法启动 / QuoteMem could not start:\n" + pythonw + "\n" + error.Message);
            return 1;
        }
    }

    // The folder with launch.pyw. A program started through a symbolic link (winget makes one for
    // a portable program) is told the link's folder; the files are next to the link's target.
    static string Root()
    {
        string beside = AppDomain.CurrentDomain.BaseDirectory;
        try
        {
            using (FileStream self = new FileStream(
                typeof(QuoteMemLauncher).Assembly.Location, FileMode.Open, FileAccess.Read,
                FileShare.ReadWrite | FileShare.Delete))
            {
                StringBuilder path = new StringBuilder(32768);
                int length = GetFinalPathNameByHandleW(self.SafeFileHandle, path, path.Capacity, 0);
                if (length <= 0 || length >= path.Capacity) return beside;
                string file = path.ToString();
                if (file.StartsWith(@"\\?\UNC\", StringComparison.Ordinal)) file = @"\\" + file.Substring(8);
                else if (file.StartsWith(@"\\?\", StringComparison.Ordinal)) file = file.Substring(4);
                return Path.GetDirectoryName(file) ?? beside;
            }
        }
        catch (Exception)
        {
            return beside;
        }
    }

    // Whether launch.pyw starts the service for this argument (its parse_args): a double-click
    // of QuoteMem.exe (launch), the sign-in entry or --start.
    static bool Starts(string arg)
    {
#if SETTINGS || UNINSTALL
        if (arg == "launch") return false;
#endif
        string name = arg.ToLowerInvariant();
        if (name.StartsWith("--", StringComparison.Ordinal)) name = name.Substring(2);
        return name == "launch" || name == "signin" || name == "autostart" || name == "start";
    }

    // Add a line to ~\.quotemem\launch.log, the log launch.pyw writes (Python's Path.home() is
    // USERPROFILE there too); returns the log's path. The log may be open elsewhere: the node.exe
    // of a launcher that was ended still writes to it. So the file is shared, and the handle only
    // appends (AppendData without WriteData): Windows puts the line at the end of the file. A log
    // that cannot be written after a few tries is left: a line never stops a start.
    static string Note(string line)
    {
        string home = Environment.GetEnvironmentVariable("USERPROFILE");
        if (string.IsNullOrEmpty(home)) home = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
        string log = Path.Combine(Path.Combine(home, ".quotemem"), "launch.log");
        byte[] text = new UTF8Encoding(false).GetBytes(line + "\n");
        for (int tries = 1; ; tries++)
        {
            try
            {
                Directory.CreateDirectory(Path.GetDirectoryName(log));
                using (FileStream stream = new FileStream(
                    log, FileMode.Append, FileSystemRights.AppendData | FileSystemRights.Synchronize,
                    FileShare.ReadWrite | FileShare.Delete, 1, FileOptions.None))
                    stream.Write(text, 0, text.Length);
                return log;
            }
            catch (Exception)
            {
                if (tries >= NoteTries) return log;
            }
            Thread.Sleep(NotePauseMs);
        }
    }

    // A message box, only where someone can see it: a session without a desktop (a service, a
    // task run without a sign-in) would wait for a click forever.
    static void Tell(string text)
    {
        StringBuilder name = new StringBuilder(256);
        int needed;
        if (!GetUserObjectInformationW(GetProcessWindowStation(), ObjectName, name, name.Capacity * 2, out needed)) return;
        if (!string.Equals(name.ToString(), "WinSta0", StringComparison.OrdinalIgnoreCase)) return;
        MessageBoxW(IntPtr.Zero, text, "QuoteMem", IconError);
    }

    // One argument, quoted so that the C runtime's command-line parser (pythonw.exe's) reads
    // it back unchanged.
    static string Quote(string arg)
    {
        if (arg.Length > 0 && arg.IndexOfAny(new char[] { ' ', '\t', '\n', '\v', '"' }) < 0) return arg;
        StringBuilder text = new StringBuilder("\"");
        int slashes = 0;
        foreach (char c in arg)
        {
            if (c == '\\')
            {
                slashes++;
                continue;
            }
            if (c == '"') text.Append('\\', slashes * 2 + 1);
            else text.Append('\\', slashes);
            text.Append(c);
            slashes = 0;
        }
        text.Append('\\', slashes * 2).Append('"');
        return text.ToString();
    }
}
