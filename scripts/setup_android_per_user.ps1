<#
.SYNOPSIS
  Resumable, integrity-verified per-user installation of Microsoft Build of OpenJDK 21
  and Android SDK (API 35, Build-Tools 35.0.0, Platform-Tools/ADB) into %LOCALAPPDATA%\selia-toolchains.
  Preserves existing Zulu JDK 25 globally and requires zero Administrator elevation.
#>
param(
    [switch]$AcceptAndroidLicenses
)
$ErrorActionPreference = "Stop"

$Root = Join-Path $env:LOCALAPPDATA "selia-toolchains"
$JdkRoot = Join-Path $Root "ms-jdk-21"
$SdkRoot = Join-Path $Root "android-sdk"
$CmdToolsLatest = Join-Path $SdkRoot "cmdline-tools\latest"
$CacheDir = Join-Path $Root "downloads"
New-Item -ItemType Directory -Force -Path $Root, $SdkRoot, $CacheDir | Out-Null

# 1. Microsoft Build of OpenJDK 21 (official Microsoft CDN + SHA-256 verification)
$JavaExe = Get-ChildItem -Path $JdkRoot -Filter "java.exe" -Recurse -ErrorAction SilentlyContinue | Select-Object -First 1
if (-not $JavaExe) {
    $JdkUrl = "https://aka.ms/download-jdk/microsoft-jdk-21-windows-x64.zip"
    $ShaUrl = "https://aka.ms/download-jdk/microsoft-jdk-21-windows-x64.zip.sha256sum.txt"
    $JdkZip = Join-Path $CacheDir "microsoft-jdk-21-windows-x64.zip"

    Write-Host "[1/3] Fetching official Microsoft OpenJDK 21 SHA-256 checksum..."
    $shaLine = (& curl.exe -fsSL --connect-timeout 20 --retry 3 $ShaUrl).Trim()
    if ($LASTEXITCODE -ne 0 -or -not $shaLine) { throw "Failed to fetch official Microsoft OpenJDK 21 SHA-256." }
    $expectedSha = ($shaLine -split '\s+')[0].ToLowerInvariant()
    Write-Host "  Expected SHA-256: $expectedSha ($shaLine)"

    Write-Host "[1/3] Downloading Microsoft Build of OpenJDK 21 (resumable)..."
    & curl.exe -fL -C - --connect-timeout 20 --retry 5 --retry-delay 3 -o $JdkZip $JdkUrl
    if ($LASTEXITCODE -ne 0) { throw "Microsoft OpenJDK 21 download failed (exit $LASTEXITCODE)." }

    $actualSha = (Get-FileHash -Path $JdkZip -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($actualSha -ne $expectedSha) {
        Remove-Item $JdkZip -Force -ErrorAction SilentlyContinue
        throw "SHA-256 mismatch for $JdkZip! Expected $expectedSha, got $actualSha"
    }
    Write-Host "  SHA-256 VERIFIED: $actualSha"

    Write-Host "[1/3] Extracting Microsoft OpenJDK 21 into $JdkRoot..."
    if (Test-Path $JdkRoot) { Remove-Item $JdkRoot -Recurse -Force }
    Expand-Archive -Path $JdkZip -DestinationPath $JdkRoot -Force
    $JavaExe = Get-ChildItem -Path $JdkRoot -Filter "java.exe" -Recurse | Select-Object -First 1
    if (-not $JavaExe) { throw "java.exe not found after extracting Microsoft OpenJDK 21." }
}
$JdkHome = Split-Path (Split-Path $JavaExe.FullName -Parent) -Parent
Write-Host "JDK_HOME=$JdkHome"
& $JavaExe.FullName -version

# 2. Android Command-Line Tools (official dl.google.com, resumable)
$SdkManager = Join-Path $CmdToolsLatest "bin\sdkmanager.bat"
if (-not (Test-Path $SdkManager)) {
    $CmdUrl = "https://dl.google.com/android/repository/commandlinetools-win-11076708_latest.zip"
    $CmdZip = Join-Path $CacheDir "commandlinetools-win-11076708_latest.zip"
    $CmdTmp = Join-Path $SdkRoot "cmdline-tools-tmp"

    Write-Host "[2/3] Downloading Android Command-Line Tools (resumable)..."
    & curl.exe -fL -C - --connect-timeout 20 --retry 5 --retry-delay 3 -o $CmdZip $CmdUrl
    if ($LASTEXITCODE -ne 0) { throw "Android cmdline-tools download failed (exit $LASTEXITCODE)." }

    if (Test-Path $CmdTmp) { Remove-Item $CmdTmp -Recurse -Force }
    Expand-Archive -Path $CmdZip -DestinationPath $CmdTmp -Force
    New-Item -ItemType Directory -Force -Path (Split-Path $CmdToolsLatest -Parent) | Out-Null
    Move-Item -Path (Join-Path $CmdTmp "cmdline-tools") -Destination $CmdToolsLatest -Force
    Remove-Item $CmdTmp -Recurse -Force -ErrorAction SilentlyContinue
}

# 3. Install platform-tools (adb), Android 15 (API 35), Build-Tools 35.0.0
$env:JAVA_HOME = $JdkHome
$env:ANDROID_HOME = $SdkRoot
$env:ANDROID_SDK_ROOT = $SdkRoot
$env:PATH = "$JdkHome\bin;$SdkRoot\platform-tools;$CmdToolsLatest\bin;$env:PATH"

if ($AcceptAndroidLicenses) {
    Write-Host "[3/3] Accepting Android SDK licenses (explicitly authorized via -AcceptAndroidLicenses)..."
    1..20 | ForEach-Object { "y" } | & $SdkManager --sdk_root="$SdkRoot" --licenses | Out-Null
}
Write-Host "[3/3] Installing platform-tools, platforms;android-35, build-tools;35.0.0..."
& $SdkManager --sdk_root="$SdkRoot" "platform-tools" "platforms;android-35" "build-tools;35.0.0"
if ($LASTEXITCODE -ne 0) { throw "sdkmanager failed with exit code $LASTEXITCODE" }

Write-Host "ANDROID_HOME=$SdkRoot"
& (Join-Path $SdkRoot "platform-tools\adb.exe") version
