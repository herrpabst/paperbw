param(
    [Parameter(Mandatory = $true)]
    [string]$Executable
)

$ErrorActionPreference = 'Stop'
$executablePath = (Resolve-Path -LiteralPath $Executable).Path
$root = $PSScriptRoot
$launcherPath = (Resolve-Path -LiteralPath (Join-Path $root 'launch.ps1')).Path
$powershellPath = (Get-Command powershell.exe).Source
$arguments = "-NoProfile -ExecutionPolicy Bypass -File `"$launcherPath`""
$desktop = [Environment]::GetFolderPath('DesktopDirectory')
if (-not $desktop -or -not (Test-Path -LiteralPath $desktop -PathType Container)) {
    throw 'Der Desktop-Ordner konnte nicht gefunden werden.'
}
$shell = New-Object -ComObject WScript.Shell
$shortcutPath = Join-Path $desktop 'PaperB&W.lnk'
if (Test-Path -LiteralPath $shortcutPath) {
    $existing = $shell.CreateShortcut($shortcutPath)
    $isOldShortcut = $existing.TargetPath -eq $executablePath
    $isLauncherShortcut = $existing.TargetPath -eq $powershellPath -and $existing.Arguments -eq $arguments
    if (-not $isOldShortcut -and -not $isLauncherShortcut) {
        throw "Die Verknuepfung existiert bereits und wurde nicht ueberschrieben: $shortcutPath"
    }
}
$shortcut = $shell.CreateShortcut($shortcutPath)
$shortcut.TargetPath = $powershellPath
$shortcut.Arguments = $arguments
$shortcut.WorkingDirectory = $root
$shortcut.IconLocation = "$executablePath,0"
$shortcut.Save()
