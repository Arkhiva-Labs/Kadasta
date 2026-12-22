param(
    [Parameter(Mandatory)][string]$Runtime
)
$ErrorActionPreference = 'Stop'
$runtimeRoot = (Resolve-Path -LiteralPath $Runtime).Path
$launcherPath = Join-Path $runtimeRoot 'Kadasta.exe'
if (-not (Test-Path -LiteralPath $launcherPath -PathType Leaf)) {
    throw 'Build the native Kadasta.exe launcher first.'
}
$shortcutPath = Join-Path $runtimeRoot 'Kadasta.lnk'
$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($shortcutPath)
$shortcut.TargetPath = $launcherPath
$shortcut.Arguments = ''
$shortcut.WorkingDirectory = $runtimeRoot
$shortcut.IconLocation = (Join-Path $runtimeRoot 'kadasta/branding/kadasta.ico') + ',0'
$shortcut.Description = 'Kadasta — browser for people and agents'
$shortcut.WindowStyle = 7
$shortcut.Save()
