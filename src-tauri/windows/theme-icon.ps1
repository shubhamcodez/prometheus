# Point shortcuts that launch this Prometheus.exe at the themed icon.
# PROMETHEUS_THEME_ICO, PROMETHEUS_THEME_TARGET, and optional PROMETHEUS_THEME_EXTRA.
# PROMETHEUS_THEME_ONLY_EXTRA=1 limits the search to the extra folder.
$ico = $env:PROMETHEUS_THEME_ICO
$target = $env:PROMETHEUS_THEME_TARGET
if ([string]::IsNullOrWhiteSpace($ico) -or [string]::IsNullOrWhiteSpace($target)) {
  [Console]::Error.WriteLine('theme icon path missing')
  exit 2
}
if (-not (Test-Path -LiteralPath $ico)) {
  [Console]::Error.WriteLine('theme icon file missing')
  exit 2
}

Add-Type -TypeDefinition @"
using System;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;

[ComImport, Guid("000214F9-0000-0000-C000-000000000046"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
public interface IPrometheusShellLink {
    void GetPath([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder pszFile, int cchMaxPath, IntPtr pfd, int fFlags);
    void GetIDList(out IntPtr ppidl);
    void SetIDList(IntPtr pidl);
    void GetDescription([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder pszName, int cchMaxName);
    void SetDescription([MarshalAs(UnmanagedType.LPWStr)] string pszName);
    void GetWorkingDirectory([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder pszDir, int cchMaxPath);
    void SetWorkingDirectory([MarshalAs(UnmanagedType.LPWStr)] string pszDir);
    void GetArguments([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder pszArgs, int cchMaxPath);
    void SetArguments([MarshalAs(UnmanagedType.LPWStr)] string pszArgs);
    void GetHotkey(out short pwHotkey);
    void SetHotkey(short wHotkey);
    void GetShowCmd(out int piShowCmd);
    void SetShowCmd(int iShowCmd);
    void GetIconLocation([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder pszIconPath, int cchIconPath, out int piIcon);
    void SetIconLocation([MarshalAs(UnmanagedType.LPWStr)] string pszIconPath, int iIcon);
    void SetRelativePath([MarshalAs(UnmanagedType.LPWStr)] string pszPathRel, int dwReserved);
    void Resolve(IntPtr hwnd, int fFlags);
    void SetPath([MarshalAs(UnmanagedType.LPWStr)] string pszFile);
}

[ComImport, Guid("0000010b-0000-0000-C000-000000000046"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
public interface IPrometheusPersistFile {
    void GetClassID(out Guid pClassID);
    [PreserveSig] int IsDirty();
    void Load([MarshalAs(UnmanagedType.LPWStr)] string pszFileName, uint dwMode);
    void Save([MarshalAs(UnmanagedType.LPWStr)] string pszFileName, bool fRemember);
    void SaveCompleted([MarshalAs(UnmanagedType.LPWStr)] string pszFileName);
    void GetCurFile(out IntPtr ppszFileName);
}

[ComImport, Guid("00021401-0000-0000-C000-000000000046")]
public class PrometheusShellLink { }

public static class PrometheusShellNotify {
    [DllImport("shell32.dll", CharSet = CharSet.Unicode)]
    public static extern void SHChangeNotify(int wEventId, uint uFlags, string dwItem1, IntPtr dwItem2);
}

public static class PrometheusThemeIcon {
    static string Normalize(string path) {
        if (string.IsNullOrWhiteSpace(path)) return "";
        path = path.Trim().Trim('"');
        if (path.StartsWith(@"\\?\")) path = path.Substring(4);
        try { path = Path.GetFullPath(path); } catch { }
        return path.TrimEnd('\\');
    }

    static bool Same(string a, string b) {
        a = Normalize(a);
        b = Normalize(b);
        return a.Length > 0 && string.Equals(a, b, StringComparison.OrdinalIgnoreCase);
    }

    public static string Apply(string lnkPath, string expectedTarget, string icoPath) {
        IPrometheusShellLink link = (IPrometheusShellLink)new PrometheusShellLink();
        IPrometheusPersistFile file = (IPrometheusPersistFile)link;
        file.Load(lnkPath, 2);
        StringBuilder buf = new StringBuilder(1024);
        link.GetPath(buf, buf.Capacity, IntPtr.Zero, 0);
        if (!Same(buf.ToString(), expectedTarget)) return "skip";
        StringBuilder iconBuf = new StringBuilder(1024);
        int iconIndex;
        link.GetIconLocation(iconBuf, iconBuf.Capacity, out iconIndex);
        if (Same(iconBuf.ToString(), icoPath) && iconIndex == 0) return "unchanged";
        link.SetIconLocation(icoPath, 0);
        file.Save(lnkPath, true);
        PrometheusShellNotify.SHChangeNotify(0x2000, 0x1005, lnkPath, IntPtr.Zero);
        return "updated";
    }
}
"@

$dirs = @()
$extra = $env:PROMETHEUS_THEME_EXTRA
if ($env:PROMETHEUS_THEME_ONLY_EXTRA -ne '1') {
  foreach ($name in @('Desktop', 'CommonDesktopDirectory', 'StartMenu', 'CommonStartMenu')) {
    $folder = [Environment]::GetFolderPath($name)
    if ($folder) { $dirs += $folder }
  }
  $pin = Join-Path $env:APPDATA 'Microsoft\Internet Explorer\Quick Launch\User Pinned\TaskBar'
  if ($pin -and (Test-Path -LiteralPath $pin)) { $dirs += $pin }
}
if ($extra -and (Test-Path -LiteralPath $extra)) { $dirs += $extra }

$seen = @{}
$changed = @()
foreach ($dir in $dirs) {
  if (-not (Test-Path -LiteralPath $dir)) { continue }
  $links = @(Get-ChildItem -LiteralPath $dir -Filter *.lnk -Recurse -Depth 3 -ErrorAction SilentlyContinue)
  foreach ($item in $links) {
    if ($seen.ContainsKey($item.FullName)) { continue }
    $seen[$item.FullName] = $true
    try {
      $result = [PrometheusThemeIcon]::Apply($item.FullName, $target, $ico)
      if ($result -eq 'updated') { $changed += $item.FullName }
    } catch {
      [Console]::Error.WriteLine("skip $($item.FullName): $($_.Exception.Message)")
    }
  }
}
if ($changed.Count -gt 0) {
  [PrometheusShellNotify]::SHChangeNotify(0x2000, 0x1005, $ico, [IntPtr]::Zero)
  $changed | ForEach-Object { Write-Output $_ }
}
