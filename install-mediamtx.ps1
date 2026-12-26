$ErrorActionPreference = "Stop"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$repoRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$targetDir = Join-Path $repoRoot "tools\mediamtx"
New-Item -ItemType Directory -Force -Path $targetDir | Out-Null
$release = Invoke-RestMethod -Uri "https://api.github.com/repos/bluenviron/mediamtx/releases/latest" -Headers @{ "User-Agent" = "LocalCast-Installer" }
$asset = $release.assets | Where-Object { $_.name -match "windows_amd64\.zip$" } | Select-Object -First 1
if (-not $asset) { throw "Could not find the Windows x64 MediaMTX release asset." }
$zip = Join-Path $env:TEMP "localcast-mediamtx.zip"
Write-Host "Downloading MediaMTX $($release.tag_name)..."
Invoke-WebRequest -Uri $asset.browser_download_url -OutFile $zip
$temp = Join-Path $env:TEMP "localcast-mediamtx"
if (Test-Path $temp) { Remove-Item $temp -Recurse -Force }
Expand-Archive -Path $zip -DestinationPath $temp -Force
$exe = Get-ChildItem -Path $temp -Filter "mediamtx.exe" -Recurse | Select-Object -First 1
if (-not $exe) { throw "The downloaded archive did not contain mediamtx.exe." }
Copy-Item $exe.FullName (Join-Path $targetDir "mediamtx.exe") -Force
$exePath = Join-Path $targetDir "mediamtx.exe"
$configPath = Join-Path $targetDir "mediamtx.yml"
& $exePath "--validate-conf=$configPath"
if ($LASTEXITCODE -ne 0) { throw "MediaMTX configuration validation failed." }
$version = & $exePath --version
if ($LASTEXITCODE -ne 0) { throw "MediaMTX executable validation failed." }
Write-Host $version
Remove-Item $zip -Force
Remove-Item $temp -Recurse -Force
Write-Host "MediaMTX installed to $targetDir"
Write-Host "Allow LocalCast/MediaMTX through Windows Firewall on your Private network (TCP 8554)."
