# QuoteMem tray host for Windows (Windows PowerShell 5.1).
#
# A thin view started by the QuoteMem service: it shows the icon, tooltip and menu the
# service sends and reports clicks. JSON lines, UTF-8, on standard input (from the service)
# and standard output (to it):
#   in:  {"op":"set",...}  {"op":"notify",...}  {"op":"launch","argv":[...]}  {"op":"quit"}
#   out: {"event":"ready"} {"event":"activate"} {"event":"menu","id":...}
#        {"event":"closed"} {"event":"error","message":...}
#        {"event":"icon","dpi":...,"size":...,"frame":...,"awareness":...}
# Standard input is read on a background runspace; a timer on the window thread takes the
# lines from a queue. The host exits when its input closes or on "quit".
#
# The notification area draws icons at the screen's DPI. A DPI-unaware process sees 96 DPI
# on every screen, loads the 16-pixel frame and leaves Windows to stretch it, which blurs
# it at 125% and above; a size between two frames, or a stale one after the scaling
# changes, blurs it as well. So the host makes sure it is DPI-aware before it makes any
# window (Windows PowerShell may already be), draws the icon at the small icon size of the
# primary screen's current DPI, and draws it again when that DPI changes. The "icon" event
# reports each new size and the awareness in effect (the service ignores it).

$ErrorActionPreference = 'Stop'

$script:utf8 = New-Object System.Text.UTF8Encoding($false)
$script:out = New-Object System.IO.StreamWriter([Console]::OpenStandardOutput(), $script:utf8)
$script:out.AutoFlush = $true

function Send-Event([hashtable]$payload) {
  try {
    $script:out.WriteLine((ConvertTo-Json -InputObject $payload -Compress))
  } catch { }
}

function Send-Error([string]$message) {
  if ($message.Length -gt 300) { $message = $message.Substring(0, 300) }
  Send-Event @{ event = 'error'; message = $message }
}

# Before any window exists: a process's DPI awareness is fixed once it has made one.
$script:native = $false
$script:awareness = 'unavailable'
try {
  Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;

public static class QuoteMemTrayDpi {
  [StructLayout(LayoutKind.Sequential)]
  struct Point { public int X; public int Y; }

  [DllImport("user32.dll")] static extern bool SetProcessDpiAwarenessContext(IntPtr value);
  [DllImport("user32.dll")] static extern bool SetProcessDPIAware();
  [DllImport("user32.dll")] static extern IntPtr GetThreadDpiAwarenessContext();
  [DllImport("user32.dll")] static extern int GetAwarenessFromDpiAwarenessContext(IntPtr value);
  [DllImport("user32.dll")] static extern IntPtr MonitorFromPoint(Point point, uint flags);
  [DllImport("shcore.dll")]
  static extern int GetDpiForMonitor(IntPtr monitor, int kind, out uint x, out uint y);
  [DllImport("user32.dll")] static extern IntPtr GetDC(IntPtr window);
  [DllImport("user32.dll")] static extern int ReleaseDC(IntPtr window, IntPtr dc);
  [DllImport("gdi32.dll")] static extern int GetDeviceCaps(IntPtr dc, int index);
  [DllImport("user32.dll")] public static extern bool DestroyIcon(IntPtr icon);

  // Per-monitor (version 2) where Windows has it, else system-wide; the awareness in effect.
  public static string MakeAware() {
    try {
      if (SetProcessDpiAwarenessContext(new IntPtr(-4))) return "per-monitor-v2";
    } catch (EntryPointNotFoundException) { }
    string now = Awareness();
    if (now == "system" || now == "per-monitor") return now;
    try {
      if (SetProcessDPIAware() && now == "unknown") return "system";
    } catch (EntryPointNotFoundException) { }
    return Awareness();
  }

  public static string Awareness() {
    try {
      switch (GetAwarenessFromDpiAwarenessContext(GetThreadDpiAwarenessContext())) {
        case 0: return "unaware";
        case 1: return "system";
        case 2: return "per-monitor";
      }
    } catch (EntryPointNotFoundException) { }
    return "unknown";
  }

  // The effective DPI of the primary screen, which holds the notification area.
  public static int PrimaryDpi() {
    try {
      uint x, y;
      IntPtr monitor = MonitorFromPoint(new Point(), 1);
      if (GetDpiForMonitor(monitor, 0, out x, out y) == 0 && x > 0) return (int)x;
    } catch (EntryPointNotFoundException) {
    } catch (DllNotFoundException) { }
    IntPtr dc = GetDC(IntPtr.Zero);
    try { return GetDeviceCaps(dc, 88); } finally { ReleaseDC(IntPtr.Zero, dc); }
  }
}
'@
  $script:native = $true
  $script:awareness = [QuoteMemTrayDpi]::MakeAware()
} catch {
  Send-Error ('DPI awareness is not available: ' + $_.Exception.Message)
}

try {
  Add-Type -AssemblyName System.Windows.Forms
  Add-Type -AssemblyName System.Drawing
  [System.Windows.Forms.Application]::SetUnhandledExceptionMode(
    [System.Windows.Forms.UnhandledExceptionMode]::CatchException)
  [System.Windows.Forms.Application]::add_ThreadException({
    param($source, $failure)
    Send-Error ('unhandled: ' + $failure.Exception.Message)
  })
  [System.Windows.Forms.Application]::EnableVisualStyles()
} catch {
  Send-Error ('Windows Forms is not available: ' + $_.Exception.Message)
  [Environment]::Exit(3)
}

$script:queue = New-Object 'System.Collections.Concurrent.ConcurrentQueue[string]'
$script:shared = [hashtable]::Synchronized(@{ eof = $false })
$script:notify = New-Object System.Windows.Forms.NotifyIcon
$script:activated = New-Object System.Diagnostics.Stopwatch
$script:iconPath = ''
$script:currentIcon = $null
$script:reportedSize = 0
$script:ticks = 0
$script:quitting = $false

# Standard input, on a runspace of its own: ReadLine blocks.
$script:readerRunspace = [runspacefactory]::CreateRunspace()
$script:readerRunspace.Open()
$script:reader = [powershell]::Create()
$script:reader.Runspace = $script:readerRunspace
[void]$script:reader.AddScript({
  param($queue, $shared)
  try {
    $encoding = New-Object System.Text.UTF8Encoding($false)
    $stdin = New-Object System.IO.StreamReader([Console]::OpenStandardInput(), $encoding)
    while ($true) {
      $line = $stdin.ReadLine()
      if ($null -eq $line) { break }
      if ($line.Length -gt 0) { $queue.Enqueue($line) }
    }
  } catch { }
  $shared.eof = $true
}).AddArgument($script:queue).AddArgument($script:shared)

function Quote-Argument([string]$value) {
  # The quoting CommandLineToArgvW and the C runtime read back as the same argument.
  if ($value.Length -gt 0 -and $value -notmatch '[\s"]') { return $value }
  $builder = New-Object System.Text.StringBuilder
  [void]$builder.Append('"')
  $slashes = 0
  foreach ($character in $value.ToCharArray()) {
    if ($character -eq [char]92) { $slashes++; continue }
    if ($character -eq [char]34) {
      [void]$builder.Append([char]92, 2 * $slashes + 1)
      [void]$builder.Append([char]34)
    } else {
      if ($slashes -gt 0) { [void]$builder.Append([char]92, $slashes) }
      [void]$builder.Append($character)
    }
    $slashes = 0
  }
  if ($slashes -gt 0) { [void]$builder.Append([char]92, 2 * $slashes) }
  [void]$builder.Append('"')
  return $builder.ToString()
}

function Start-Argv($argv) {
  $list = @(@($argv) | ForEach-Object { [string]$_ })
  if ($list.Count -lt 1 -or [string]::IsNullOrEmpty($list[0])) { return }
  $info = New-Object System.Diagnostics.ProcessStartInfo
  $info.FileName = $list[0]
  $info.Arguments = (@($list | Select-Object -Skip 1 | ForEach-Object { Quote-Argument $_ })) -join ' '
  # Through the shell: the new program inherits none of this host's pipes.
  $info.UseShellExecute = $true
  try {
    [void][System.Diagnostics.Process]::Start($info)
  } catch {
    Send-Error ('launch failed: ' + $_.Exception.Message)
  }
}

function Set-Menu($items) {
  $strip = New-Object System.Windows.Forms.ContextMenuStrip
  foreach ($entry in @($items)) {
    if ($null -eq $entry) { continue }
    if ($entry.sep -eq $true) {
      [void]$strip.Items.Add((New-Object System.Windows.Forms.ToolStripSeparator))
      continue
    }
    $item = New-Object System.Windows.Forms.ToolStripMenuItem([string]$entry.label)
    $item.Tag = [string]$entry.id
    if ($entry.enabled -eq $false) { $item.Enabled = $false }
    if ($entry.default -eq $true) {
      $item.Font = New-Object System.Drawing.Font($item.Font, [System.Drawing.FontStyle]::Bold)
    }
    $item.add_Click({
      param($source, $arguments)
      try { Send-Event @{ event = 'menu'; id = [string]$source.Tag } } catch { }
    })
    [void]$strip.Items.Add($item)
  }
  $old = $script:notify.ContextMenuStrip
  $script:notify.ContextMenuStrip = $strip
  if ($null -ne $old) { $old.Dispose() }
}

# What a press on the icon does. As with other notification area icons, a left click opens
# the console ("activate") and the right button shows the menu, which Windows Forms opens
# itself from the ContextMenuStrip. A double-click is a click and a second press: Windows
# Forms reports MouseClick for the first and MouseDoubleClick for the second, so the second
# opens nothing when the first opened the console within the double-click time, and a
# double-click opens it once. A click on a notice opens it too. $since is the milliseconds
# since the last "activate", or -1 before the first. Pure, so tests can call it alone.
function Test-TrayActivate([string]$press, [string]$button, [long]$since, [int]$window) {
  if ($press -eq 'notice') { return $true }
  if ($button -ne 'Left') { return $false }
  if ($press -eq 'click') { return $true }
  if ($press -eq 'double') { return ($since -lt 0 -or $since -gt $window) }
  return $false
}

function Send-Activate([string]$press, [string]$button) {
  $since = -1
  if ($script:activated.IsRunning) { $since = $script:activated.ElapsedMilliseconds }
  $window = [System.Windows.Forms.SystemInformation]::DoubleClickTime
  if (-not (Test-TrayActivate $press $button $since $window)) { return }
  $script:activated.Restart()
  Send-Event @{ event = 'activate' }
}

# The small icon size at a DPI as Windows computes it (SM_CXSMICON: 16 pixels at 96 DPI,
# scaled and rounded), and the frame of an icon file to draw it from: the frame of that
# size, else the next larger one (scaled down it stays sharper than a smaller one scaled
# up), else the largest. Returns @(size, frame). Pure, so tests can call it alone.
function Get-TrayIconChoice([int]$dpi, [int[]]$frames) {
  if ($dpi -le 0) { $dpi = 96 }
  $size = [int][Math]::Floor((16 * $dpi + 48) / 96)
  $sorted = @(@($frames) | Where-Object { $_ -gt 0 } | Sort-Object -Unique)
  if ($sorted.Count -eq 0) { return @($size, $size) }
  $frame = $sorted[$sorted.Count - 1]
  foreach ($candidate in $sorted) {
    if ($candidate -ge $size) { $frame = $candidate; break }
  }
  return @($size, $frame)
}

# The square frame sizes an .ico file holds, from its directory (a width of 0 means 256).
function Get-IconFrames([string]$path) {
  $sizes = New-Object System.Collections.Generic.List[int]
  try {
    $bytes = [System.IO.File]::ReadAllBytes($path)
    if ($bytes.Length -ge 6 -and [BitConverter]::ToUInt16($bytes, 0) -eq 0 -and
        [BitConverter]::ToUInt16($bytes, 2) -eq 1) {
      $count = [BitConverter]::ToUInt16($bytes, 4)
      for ($index = 0; $index -lt $count; $index++) {
        $at = 6 + 16 * $index
        if ($at + 16 -gt $bytes.Length) { break }
        $width = [int]$bytes[$at]
        $height = [int]$bytes[$at + 1]
        if ($width -eq 0) { $width = 256 }
        if ($height -eq 0) { $height = 256 }
        if ($width -eq $height) { $sizes.Add($width) }
      }
    }
  } catch { }
  return , $sizes.ToArray()
}

function Get-ScreenDpi {
  if (-not $script:native) { return 96 }
  return [QuoteMemTrayDpi]::PrimaryDpi()
}

# An icon of `size` pixels from a file: its frame of that size, or `frame` scaled down.
function New-TrayIcon([string]$path, [int]$size, [int]$frame) {
  if ($frame -eq $size -or -not $script:native) {
    return New-Object System.Drawing.Icon($path, $size, $size)
  }
  $source = New-Object System.Drawing.Icon($path, $frame, $frame)
  $image = $null
  $canvas = $null
  $graphics = $null
  $attributes = $null
  try {
    $image = $source.ToBitmap()
    $canvas = New-Object System.Drawing.Bitmap($size, $size,
      [System.Drawing.Imaging.PixelFormat]::Format32bppArgb)
    $graphics = [System.Drawing.Graphics]::FromImage($canvas)
    $graphics.CompositingMode = [System.Drawing.Drawing2D.CompositingMode]::SourceCopy
    $graphics.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
    $graphics.PixelOffsetMode = [System.Drawing.Drawing2D.PixelOffsetMode]::HighQuality
    $attributes = New-Object System.Drawing.Imaging.ImageAttributes
    $attributes.SetWrapMode([System.Drawing.Drawing2D.WrapMode]::TileFlipXY)
    $graphics.DrawImage($image, (New-Object System.Drawing.Rectangle(0, 0, $size, $size)),
      0, 0, $image.Width, $image.Height, [System.Drawing.GraphicsUnit]::Pixel, $attributes)
    $handle = $canvas.GetHicon()
    try {
      # Clone copies the handle into an icon that owns its copy.
      return [System.Drawing.Icon]::FromHandle($handle).Clone()
    } finally {
      [void][QuoteMemTrayDpi]::DestroyIcon($handle)
    }
  } finally {
    foreach ($item in @($attributes, $graphics, $canvas, $image, $source)) {
      if ($null -ne $item) { $item.Dispose() }
    }
  }
}

function Set-Icon([string]$path) {
  $choice = Get-TrayIconChoice $script:dpi (Get-IconFrames $path)
  $icon = New-TrayIcon $path $choice[0] $choice[1]
  $old = $script:currentIcon
  $script:notify.Icon = $icon
  $script:currentIcon = $icon
  $script:iconPath = $path
  if ($null -ne $old) { $old.Dispose() }
  if ($choice[0] -ne $script:reportedSize) {
    $script:reportedSize = $choice[0]
    Send-Event @{ event = 'icon'; dpi = $script:dpi; size = $choice[0]; frame = $choice[1];
                  awareness = $script:awareness }
  }
}

# Once a second: the primary screen's scaling changed, or a new primary screen.
function Watch-Scale {
  $script:ticks++
  if ($script:quitting -or ($script:ticks % 10) -ne 0) { return }
  $dpi = Get-ScreenDpi
  if ($dpi -eq $script:dpi) { return }
  $script:dpi = $dpi
  if ($script:iconPath) { Set-Icon $script:iconPath }
}

function Set-View($op) {
  $path = [string]$op.icon
  if ($path -and $path -ne $script:iconPath) { Set-Icon $path }
  $tip = [string]$op.tooltip
  # A NotifyIcon's text holds at most 63 characters.
  if ($tip.Length -gt 63) { $tip = $tip.Substring(0, 62) + [char]0x2026 }
  $script:notify.Text = $tip
  if ($null -ne $op.menu) { Set-Menu $op.menu }
  if ($null -ne $script:currentIcon -and -not $script:notify.Visible) {
    $script:notify.Visible = $true
  }
}

function Stop-Host {
  if ($script:quitting) { return }
  $script:quitting = $true
  try { $script:timer.Stop() } catch { }
  try {
    $script:notify.Visible = $false
    $script:notify.Dispose()
  } catch { }
  Send-Event @{ event = 'closed' }
  [System.Windows.Forms.Application]::ExitThread()
}

function Invoke-Line([string]$line) {
  try {
    $op = ConvertFrom-Json -InputObject $line
  } catch {
    Send-Error 'unreadable line'
    return
  }
  try {
    switch ([string]$op.op) {
      'set' { Set-View $op }
      'notify' {
        if ($script:notify.Visible) {
          $script:notify.ShowBalloonTip(10000, [string]$op.title, [string]$op.text,
            [System.Windows.Forms.ToolTipIcon]::None)
        }
      }
      'launch' { Start-Argv $op.argv }
      'quit' { Stop-Host }
      default { }
    }
  } catch {
    Send-Error ([string]$op.op + ' failed: ' + $_.Exception.Message)
  }
}

function Invoke-Pump {
  $line = ''
  while (-not $script:quitting -and $script:queue.TryDequeue([ref]$line)) {
    Invoke-Line $line
  }
  if (-not $script:quitting -and $script:shared.eof -and $script:queue.IsEmpty) {
    Stop-Host
  }
}

try {
  $script:notify.add_MouseClick({
    param($source, $arguments)
    try { Send-Activate 'click' ([string]$arguments.Button) } catch { }
  })
  $script:notify.add_MouseDoubleClick({
    param($source, $arguments)
    try { Send-Activate 'double' ([string]$arguments.Button) } catch { }
  })
  $script:notify.add_BalloonTipClicked({ try { Send-Activate 'notice' '' } catch { } })
  $script:timer = New-Object System.Windows.Forms.Timer
  $script:timer.Interval = 100
  $script:timer.add_Tick({
    try { Invoke-Pump } catch { Send-Error $_.Exception.Message }
    try { Watch-Scale } catch { Send-Error ('scale failed: ' + $_.Exception.Message) }
  })
  $script:dpi = Get-ScreenDpi
  [void]$script:reader.BeginInvoke()
  $script:timer.Start()
  Send-Event @{ event = 'ready' }
  [System.Windows.Forms.Application]::Run()
} catch {
  Send-Error ('host failed: ' + $_.Exception.Message)
  try { $script:notify.Visible = $false; $script:notify.Dispose() } catch { }
  try { $script:out.Flush() } catch { }
  [Environment]::Exit(1)
}
try { $script:out.Flush() } catch { }
# Once the reader has seen the end of input, end like a script: [Environment]::Exit costs
# Windows PowerShell about two seconds, and the service waits three. While the input stays
# open after "quit", the blocked reader would hold the process, so Exit ends it then.
$script:waited = [System.Diagnostics.Stopwatch]::StartNew()
while (-not $script:shared.eof -and $script:waited.ElapsedMilliseconds -lt 500) {
  Start-Sleep -Milliseconds 20
}
if ($script:shared.eof) { exit 0 }
[Environment]::Exit(0)
