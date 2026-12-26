# Lädt yt-dlp, ffmpeg und deno von den offiziellen GitHub-Releases nach tools\
# und prüft jede Datei gegen die dort veröffentlichte SHA-256-Summe.
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

$tools = Join-Path (Split-Path $PSScriptRoot) 'tools'
$temp = Join-Path ([IO.Path]::GetTempPath()) "videoscript-tools-$PID"
New-Item -ItemType Directory -Force $tools, $temp | Out-Null

function Get-Verified($repo, $file, $sums) {
    $base = "https://github.com/$repo/releases/latest/download"
    $target = Join-Path $temp $file
    $sumFile = Join-Path $temp "$file.sums"
    Invoke-WebRequest "$base/$file" -OutFile $target
    Invoke-WebRequest "$base/$sums" -OutFile $sumFile
    $hash = (Get-FileHash $target -Algorithm SHA256).Hash
    # Entweder steht nur eine Summe in der Datei (deno) oder je Zeile "Summe  Dateiname".
    $sumLines = @(Get-Content $sumFile | Where-Object { $_ -match '\b[0-9a-fA-F]{64}\b' })
    if ($sumLines.Count -gt 1) {
        $sumLines = @($sumLines | Where-Object { ($_ -split '\s+')[-1].TrimStart('*') -eq $file })
    }
    if ($sumLines.Count -ne 1 -or $sumLines[0] -notmatch "\b$hash\b") {
        throw "Prüfsumme von $file stimmt nicht."
    }
    Write-Host "$file OK ($hash)"
    return $target
}

try {
    Copy-Item (Get-Verified 'yt-dlp/yt-dlp' 'yt-dlp.exe' 'SHA2-256SUMS') $tools -Force

    $deno = Get-Verified 'denoland/deno' 'deno-x86_64-pc-windows-msvc.zip' 'deno-x86_64-pc-windows-msvc.zip.sha256sum'
    Expand-Archive $deno $tools -Force

    $ffmpeg = Get-Verified 'yt-dlp/FFmpeg-Builds' 'ffmpeg-master-latest-win64-gpl-shared.zip' 'checksums.sha256'
    Expand-Archive $ffmpeg "$temp\ffmpeg" -Force
    $root = Get-ChildItem "$temp\ffmpeg" -Directory | Select-Object -First 1
    Copy-Item "$($root.FullName)\bin\*" $tools -Exclude 'ffplay.exe' -Force
    Copy-Item "$($root.FullName)\LICENSE.txt" "$tools\ffmpeg-LICENSE.txt" -Force
}
finally {
    Remove-Item $temp -Recurse -Force
}
