[CmdletBinding()]
param([switch]$SkipPip, [switch]$AutoStart)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$src = Join-Path $root 'src'
if (-not $env:LOCALAPPDATA) {
    $env:LOCALAPPDATA = Join-Path $env:USERPROFILE 'AppData\Local'
}
$state = Join-Path $env:LOCALAPPDATA 'triplus'
$manifest = Join-Path $state 'install-manifest.json'
$startup = [Environment]::GetFolderPath('Startup')
if ([string]::IsNullOrWhiteSpace($startup) -and $env:APPDATA) {
    $startup = Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs\Startup'
}
$link = if (-not [string]::IsNullOrWhiteSpace($startup)) { Join-Path $startup 'TriplusHUD.lnk' } else { $null }
$owned = $null
if (Test-Path -LiteralPath $manifest) {
    $previous = Get-Content -LiteralPath $manifest -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($previous.startupShortcut -and $link -and ($previous.startupShortcut -eq $link)) { $owned = $link }
}

# IShellLinkW creates a native shortcut without a script host.
function New-HudShortcut([string]$Target, [string]$WorkingDirectory, [string]$Destination) {
    if (-not ('TriplusShortcut' -as [type])) {
        Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
using System.Runtime.InteropServices.ComTypes;

public static class TriplusShortcut {
    [ComImport, Guid("00021401-0000-0000-C000-000000000046")]
    private class ShellLink {}
    [ComImport, InterfaceType(ComInterfaceType.InterfaceIsIUnknown),
     Guid("000214F9-0000-0000-C000-000000000046")]
    private interface IShellLinkW {
        // Unused methods retain the COM vtable order.
        void GetPath(); void GetIDList(); void SetIDList(); void GetDescription();
        void SetDescription([MarshalAs(UnmanagedType.LPWStr)] string value);
        void GetWorkingDirectory();
        void SetWorkingDirectory([MarshalAs(UnmanagedType.LPWStr)] string value);
        void GetArguments();
        void SetArguments([MarshalAs(UnmanagedType.LPWStr)] string value);
        void GetHotkey(); void SetHotkey(); void GetShowCmd(); void SetShowCmd();
        void GetIconLocation(); void SetIconLocation(); void SetRelativePath(); void Resolve();
        void SetPath([MarshalAs(UnmanagedType.LPWStr)] string value);
    }
    public static void Create(string target, string directory, string destination) {
        var link = (IShellLinkW)new ShellLink();
        try {
            link.SetPath(target);
            link.SetWorkingDirectory(directory);
            link.SetArguments("-m triplus hud");
            ((IPersistFile)link).Save(destination, true);
        } finally { Marshal.ReleaseComObject(link); }
    }
}
'@
    }
    [TriplusShortcut]::Create($Target, $WorkingDirectory, $Destination)
}

$oldPath = $env:PYTHONPATH
$oldEncoding = $env:PYTHONIOENCODING
Push-Location -LiteralPath $root
try {
    if (-not $SkipPip) {
        try {
            python -m pip install --no-build-isolation --no-deps --user -e .
            if ($LASTEXITCODE -ne 0) { throw "pip exit $LASTEXITCODE" }
        } catch {
            Write-Warning "pip 安装失败，将继续从源码注册。$_"
        }
    }
    $env:PYTHONPATH = $src
    $env:PYTHONIOENCODING = 'utf-8'
    python -m triplus install --init-config
    if ($LASTEXITCODE -ne 0) { throw 'Triplus 注册失败。' }

    [void][IO.Directory]::CreateDirectory($state)
    if ($AutoStart) {
        if ([string]::IsNullOrWhiteSpace($startup) -or -not $link) {
            throw '无法定位当前用户的 Startup 启动目录。'
        }
        [void][IO.Directory]::CreateDirectory($startup)
        if ((Test-Path -LiteralPath $link) -and -not $owned) {
            throw '同名启动快捷方式不在安装清单中，已保留。'
        }
        $encoded = python -c "import base64, pathlib, sys; print(base64.b64encode(str(pathlib.Path(sys.executable).with_name('pythonw.exe')).encode()).decode())"
        $pythonw = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($encoded))
        if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $pythonw -PathType Leaf)) {
            throw '无法定位 pythonw.exe。'
        }
        New-HudShortcut $pythonw $src $link
        $owned = $link
        Write-Host '已启用当前用户自启。'
    }
    @{ startupShortcut = $owned; source = $root } | ConvertTo-Json |
        Set-Content -LiteralPath $manifest -Encoding UTF8
    Write-Host "Triplus 安装清单已保存到 $manifest"
} finally {
    $env:PYTHONIOENCODING = $oldEncoding
    $env:PYTHONPATH = $oldPath
    Pop-Location
}
