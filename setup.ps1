$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot

if (-not (Test-Path '.venv\Scripts\python.exe')) {
    py -3.12 -m venv .venv
    if ($LASTEXITCODE -ne 0) { throw 'Install Python 3.12 for Windows, including Tk and the py launcher.' }
}
& '.\.venv\Scripts\python.exe' -m pip install -r requirements.txt
if ($LASTEXITCODE -ne 0) { throw 'Could not install the Python dependencies.' }

if (Test-Path 'engine\stockfish\stockfish-windows-*.exe') { return }
$arch = if ($env:PROCESSOR_ARCHITECTURE -eq 'ARM64' -or $env:PROCESSOR_ARCHITEW6432 -eq 'ARM64') {
    'arm64'
} else {
    'x86-64'
}
$release = Invoke-RestMethod -Uri 'https://api.github.com/repos/official-stockfish/Stockfish/releases/tags/sf_19'
$asset = $release.assets | Where-Object name -eq "stockfish-windows-$arch-universal.zip"
if (-not $asset -or -not $asset.digest) { throw 'Could not find the verified Stockfish 19 release archive.' }
$archive = Join-Path ([System.IO.Path]::GetTempPath()) ('chess-stockfish-' + [guid]::NewGuid() + '.zip')
try {
    Write-Host 'Downloading Stockfish 19...'
    $ProgressPreference = 'SilentlyContinue'
    Invoke-WebRequest -UseBasicParsing -Uri $asset.browser_download_url -OutFile $archive
    $digest = (Get-FileHash -Algorithm SHA256 -LiteralPath $archive).Hash.ToLowerInvariant()
    if ("sha256:$digest" -ne $asset.digest) { throw 'The Stockfish archive failed the SHA-256 check.' }
    Expand-Archive -LiteralPath $archive -DestinationPath 'engine' -Force
} finally {
    if (Test-Path -LiteralPath $archive) { Remove-Item -LiteralPath $archive }
}
