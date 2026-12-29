# Spielt auf einem Testrechner durch: installieren, starten, Update bei laufender App.
# Installiert die App wirklich, also nur in der CI verwenden.
$ErrorActionPreference = 'Stop'
$setup = Join-Path (Split-Path $PSScriptRoot) 'dist\VideoScriptDownload-Setup.exe'
$app = "$env:LOCALAPPDATA\Programs\Video Script Download\VideoScriptDownload.exe"

$install = Start-Process $setup '/VERYSILENT /SUPPRESSMSGBOXES /NORESTART' -PassThru
if (-not $install.WaitForExit(240000) -or $install.ExitCode -ne 0) { throw 'Installation fehlgeschlagen.' }
if (-not (Test-Path $app)) { throw "Nach der Installation fehlt $app" }
Write-Host 'Installation: OK'

$old = Start-Process $app -PassThru
Start-Sleep 8
if ($old.HasExited) { throw 'Die installierte App hat sich sofort beendet.' }

# Wie videoscript/updater.py: Der Installer muss warten, bis die App zu ist.
$update = Start-Process $setup '/VERYSILENT /SUPPRESSMSGBOXES /NORESTART /UPDATE=1' -PassThru
Start-Sleep 5
if ($old.HasExited -or $update.HasExited) { throw 'Der Installer hat nicht auf die App gewartet.' }
$old.CloseMainWindow() | Out-Null
if (-not $old.WaitForExit(20000)) { throw 'Die App ließ sich nicht schließen.' }
if (-not $update.WaitForExit(240000) -or $update.ExitCode -ne 0) { throw 'Update fehlgeschlagen.' }

$new = $null
foreach ($i in 1..30) {
    $new = Get-Process VideoScriptDownload -ErrorAction SilentlyContinue | Where-Object Id -ne $old.Id
    if ($new) { break }
    Start-Sleep 1
}
if (-not $new) { throw 'Nach dem Update wurde die App nicht wieder geöffnet.' }
Write-Host 'Update bei laufender App: OK'
$new | Stop-Process
