// Swap.exe <live> checks an installation. A second path exchanges two directories.
// The caller runs a private copy outside both directories and handles retries.
using System;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Runtime.InteropServices;
using System.Security.AccessControl;
using System.Security.Principal;
using Microsoft.Win32.SafeHandles;

[assembly: DefaultDllImportSearchPaths(DllImportSearchPath.System32)]

static class Swap
{
    const int Blocked = 1;
    const int Busy = 2;
    const int Disk = 3;
    const int Unsupported = 4;
    const int Delete = 0x10000;
    const int AddDirectory = 4;
    const int OpenExisting = 3;
    const int OpenDirectory = 0x02000000 | 0x00200000; // Backup semantics, open reparse point.

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern SafeFileHandle CreateFile(string name, int rights, FileShare sharing,
        IntPtr attributes, int mode, int flags, IntPtr template);

    [DllImport("KtmW32.dll", ExactSpelling = true, SetLastError = true)]
    static extern SafeFileHandle CreateTransaction(IntPtr attributes, IntPtr uow,
        int options, int isolation, int flags, int timeout, IntPtr description);

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern bool MoveFileTransacted(string source, string destination,
        IntPtr progress, IntPtr data, int flags, SafeFileHandle transaction);

    [DllImport("KtmW32.dll", ExactSpelling = true, SetLastError = true)]
    static extern bool CommitTransaction(SafeFileHandle transaction);

    static int Failure(int code)
    {
        switch (code)
        {
            case 39: case 112: case 6628: return Disk;
            case 32: case 33: case 170: case 1224: case 6800: return Busy;
            default: return Blocked;
        }
    }

    static int TransactionFailure(int code)
    {
        switch (code)
        {
            // No transaction provider or no support for renaming these directories.
            case 1: case 50: case 120: case 6801: case 6803: case 6805: case 6816: case 6853:
                return Unsupported;
            default: return Failure(code);
        }
    }

    static int Access(string path, int rights)
    {
        using (SafeFileHandle handle = CreateFile(path, rights, FileShare.ReadWrite
            | FileShare.Delete, IntPtr.Zero, OpenExisting, OpenDirectory, IntPtr.Zero))
            return handle.IsInvalid ? Failure(Marshal.GetLastWin32Error()) : 0;
    }

    static int Check(string path)
    {
        if (path.Length < 4 || path[1] != ':' || path[2] != '\\'
            || Path.GetFullPath(path) != path || path.IndexOf(':', 2) >= 0) return Blocked;
        DirectoryInfo folder = new DirectoryInfo(path);
        if (folder.Parent == null || new DriveInfo(folder.Root.Name).DriveType == DriveType.Network)
            return Blocked;
        for (DirectoryInfo dir = folder; dir != null; dir = dir.Parent)
            if ((dir.Attributes & FileAttributes.ReparsePoint) != 0) return Blocked;
        // A normal unzip inherits rights. Never discard a deliberate restriction on the app.
        DirectorySecurity access = folder.GetAccessControl(AccessControlSections.Access);
        if (access.AreAccessRulesProtected) return Blocked;
        foreach (FileSystemAccessRule rule in access.GetAccessRules(
            true, false, typeof(SecurityIdentifier)))
            if (rule.AccessControlType == AccessControlType.Deny) return Blocked;
        int code = Access(folder.Parent.FullName, AddDirectory);
        return code != 0 ? code : Access(path, Delete);
    }

    static int Exchange(string live, string candidate)
    {
        string kept = Path.Combine(Path.GetDirectoryName(candidate), Path.GetRandomFileName());
        // Closing the last uncommitted handle rolls back all three moves, even on process exit.
        using (SafeFileHandle tx = CreateTransaction(IntPtr.Zero, IntPtr.Zero, 0, 0, 0, 0,
            IntPtr.Zero))
        {
            if (tx.IsInvalid) return TransactionFailure(Marshal.GetLastWin32Error());
            if (!MoveFileTransacted(live, kept, IntPtr.Zero, IntPtr.Zero, 0, tx)
                || !MoveFileTransacted(candidate, live, IntPtr.Zero, IntPtr.Zero, 0, tx)
                || !MoveFileTransacted(kept, candidate, IntPtr.Zero, IntPtr.Zero, 0, tx))
            {
                int error = Marshal.GetLastWin32Error();
                // A mapped image can deny the rename after both access checks passed.
                return error == 5 ? Busy : TransactionFailure(error);
            }
            return CommitTransaction(tx) ? 0 : TransactionFailure(Marshal.GetLastWin32Error());
        }
    }

    // The caller journals both paths before requesting this fallback.
    static int Plain(string live, string candidate)
    {
        string kept = Path.Combine(Path.GetDirectoryName(candidate), "kept");
        long start = Stopwatch.GetTimestamp();
        Directory.Move(live, kept);
        try
        {
            Directory.Move(candidate, live);
        }
        catch
        {
            Directory.Move(kept, live);
            throw;
        }
        long elapsed = Stopwatch.GetTimestamp() - start;
        Directory.Move(kept, candidate);
        // Both moves bound the interval without a launcher. A closed pipe cannot undo a swap.
        try
        {
            long micros = (long)Math.Ceiling(elapsed * 1000000.0 / Stopwatch.Frequency);
            byte[] value = System.Text.Encoding.ASCII.GetBytes(
                micros.ToString(CultureInfo.InvariantCulture) + "\n");
            using (Stream output = Console.OpenStandardOutput())
                output.Write(value, 0, value.Length);
        }
        catch (IOException) { }
        return 0;
    }

    public static int Run(string[] args)
    {
        bool plain = args.Length == 3 && args[2] == "plain";
        if (args.Length != 1 && args.Length != 2 && !plain) return Blocked;
        try
        {
            int live = Check(args[0]);
            if (live != 0 || args.Length == 1) return live;
            int candidate = Check(args[1]);
            if (candidate != 0) return candidate;
            string first = args[0] + "\\";
            string second = args[1] + "\\";
            if (first.StartsWith(second, StringComparison.OrdinalIgnoreCase)
                || second.StartsWith(first, StringComparison.OrdinalIgnoreCase)
                || !string.Equals(Path.GetPathRoot(first), Path.GetPathRoot(second),
                                  StringComparison.OrdinalIgnoreCase)) return Blocked;
            if (!plain) return Exchange(args[0], args[1]);
            try { return Plain(args[0], args[1]); }
            catch (UnauthorizedAccessException) { return Busy; }
            catch (IOException error)
            {
                int code = error.HResult & 0xffff;
                return code == 5 ? Busy : Failure(code);
            }
        }
        catch (DllNotFoundException) { return Unsupported; }
        catch (EntryPointNotFoundException) { return Unsupported; }
        catch (IOException error) { return Failure(error.HResult & 0xffff); }
        catch (Exception) { return Blocked; }
    }
}
