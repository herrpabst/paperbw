param(
    [Parameter(Mandatory = $true)]
    [string]$Executable
)

$ErrorActionPreference = 'Stop'
$executablePath = (Resolve-Path -LiteralPath $Executable).Path
$desktop = [Environment]::GetFolderPath('DesktopDirectory')
if (-not $desktop -or -not (Test-Path -LiteralPath $desktop -PathType Container)) {
    throw 'Der Desktop-Ordner konnte nicht gefunden werden.'
}
$shell = New-Object -ComObject WScript.Shell
$shortcutPath = Join-Path $desktop 'PaperB&W.lnk'
if (Test-Path -LiteralPath $shortcutPath) {
    $existing = $shell.CreateShortcut($shortcutPath)
    if ($existing.TargetPath -ne $executablePath) {
        throw "Die Verknuepfung existiert bereits und wurde nicht ueberschrieben: $shortcutPath"
    }
}
$shortcut = $shell.CreateShortcut($shortcutPath)
$shortcut.TargetPath = $executablePath
$shortcut.WorkingDirectory = Split-Path -Parent $executablePath
$shortcut.IconLocation = "$executablePath,0"
$shortcut.Save()
