# Baut dist\VideoScriptDownload\ und, falls Inno Setup vorhanden ist, den Installer.
$ErrorActionPreference = 'Stop'
Set-Location (Split-Path $PSScriptRoot)

if (-not (Test-Path tools\yt-dlp.exe)) { & packaging\fetch_tools.ps1 }

python -m PyInstaller --noconfirm --clean --windowed --name VideoScriptDownload `
    --add-data "$PWD\videoscript\assets;videoscript\assets" `
    --collect-binaries curl_cffi --hidden-import _cffi_backend `
    --specpath build --paths . videoscript\__main__.py
if ($LASTEXITCODE) { throw 'PyInstaller ist fehlgeschlagen.' }
Copy-Item tools dist\VideoScriptDownload\tools -Recurse

# Das fertige Paket einmal wirklich starten.
$report = Join-Path (Get-Location) 'dist\selbsttest.txt'
$test = Start-Process dist\VideoScriptDownload\VideoScriptDownload.exe `
    -ArgumentList '--self-test', "`"$report`"" -PassThru
if (-not $test.WaitForExit(180000)) { $test.Kill(); throw 'Selbsttest hängt.' }
if (Test-Path $report) { Get-Content $report -Encoding utf8 }
if ($test.ExitCode -ne 0) { throw "Selbsttest fehlgeschlagen (Code $($test.ExitCode))." }

$iscc = @(
    (Get-Command ISCC -ErrorAction SilentlyContinue).Source,
    "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
    "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe"
) | Where-Object { $_ -and (Test-Path $_) } | Select-Object -First 1
if ($iscc) {
    $version = python -c "import videoscript; print(videoscript.__version__)"
    & $iscc /Qp "/DAppVersion=$version" packaging\installer.iss
    if ($LASTEXITCODE) { throw 'Inno Setup ist fehlgeschlagen.' }
} else {
    Write-Warning 'Inno Setup 6 nicht gefunden, der Installer wird übersprungen.'
}
