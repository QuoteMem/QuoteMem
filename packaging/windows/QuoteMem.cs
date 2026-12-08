// QuoteMem.exe: the program a user double-clicks at the top of the unzipped Windows folder.
//
// It is a Windows-subsystem program, so no console window opens, and it does one thing: run
//
//     "<folder>\python\pythonw.exe" -I "<folder>\launch.pyw" <its own arguments>
//
// wait for it and exit with its exit code. pythonw.exe has no console either. Everything else
// (starting the service, the setup page, the console, autostart, --remove) is in launch.pyw.
// Built with /define:SETTINGS it is "QuoteMem Settings.exe", which runs --setup when it is given
// no arguments; built with /define:UNINSTALL it is "Uninstall QuoteMem.exe", which runs
// --uninstall (launch.pyw asks first, then removes).
//
// packaging/build_bundle.py compiles it with the C# compiler of .NET Framework 4 that every
// Windows 10 and 11 has, so the build needs no other toolchain.

using System;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;

static class QuoteMemLauncher
{
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    static extern int MessageBoxW(IntPtr owner, string text, string caption, uint type);

    [DllImport("user32.dll")]
    static extern IntPtr GetProcessWindowStation();

    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    static extern bool GetUserObjectInformationW(IntPtr handle, int index, StringBuilder info, int length, out int needed);

    const uint IconError = 0x10;
    const int ObjectName = 2;  // UOI_NAME

    static int Main(string[] args)
    {
        string root = AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\');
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
        try
        {
            using (Process child = Process.Start(start))
            {
                child.WaitForExit();
                return child.ExitCode;
            }
        }
        catch (Exception error)
        {
            Tell("QuoteMem 无法启动 / QuoteMem could not start:\n" + pythonw + "\n" + error.Message);
            return 1;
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
