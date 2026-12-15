[CmdletBinding()]
param()
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
if (-not $env:LOCALAPPDATA) {
    $env:LOCALAPPDATA = Join-Path $env:USERPROFILE 'AppData\Local'
}
$manifest = Join-Path $env:LOCALAPPDATA 'triplus\install-manifest.json'
$startup = [Environment]::GetFolderPath('Startup')
if ([string]::IsNullOrWhiteSpace($startup) -and $env:APPDATA) {
    $startup = Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs\Startup'
}
$link = if (-not [string]::IsNullOrWhiteSpace($startup)) { Join-Path $startup 'TriplusHUD.lnk' } else { $null }

$session = (Get-Process -Id $PID).SessionId
Get-CimInstance Win32_Process -Filter "SessionId = $session AND (Name = 'powershell.exe' OR Name = 'pwsh.exe')" |
    Where-Object {
        $_.ProcessId -ne $PID -and
        $_.CommandLine -match '(?i)\s-File\s+"?(?:[^"]*[\\/])?TriplusHUD\.ps1"?(?:\s|$)'
    } | ForEach-Object {
        Stop-Process -Id $_.ProcessId -ErrorAction SilentlyContinue
    }

$oldPath = $env:PYTHONPATH
$oldEncoding = $env:PYTHONIOENCODING
Push-Location -LiteralPath $root
try {
    $env:PYTHONPATH = Join-Path $root 'src'
    $env:PYTHONIOENCODING = 'utf-8'
    python -m triplus uninstall
    if ($LASTEXITCODE -ne 0) { throw 'Triplus 注销失败，已保留清单。' }
} finally {
    $env:PYTHONIOENCODING = $oldEncoding
    $env:PYTHONPATH = $oldPath
    Pop-Location
}

if (Test-Path -LiteralPath $manifest -PathType Leaf) {
    $record = Get-Content -LiteralPath $manifest -Raw -Encoding UTF8 | ConvertFrom-Json
    # Never pass a manifest-supplied path directly to Remove-Item.
    if ($link -and $record.startupShortcut -eq $link -and (Test-Path -LiteralPath $link -PathType Leaf)) {
        Remove-Item -LiteralPath $link
    }
    Remove-Item -LiteralPath $manifest
}
Write-Host '已移除 Triplus 注册和已记录的自启项。用户配置和运行记录已保留。'
