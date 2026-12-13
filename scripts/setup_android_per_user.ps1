<#
.SYNOPSIS
  Per-user, non-admin installation of Eclipse Temurin JDK 21 + Android SDK (API 35, Build-Tools 35.0.0, Platform-Tools/ADB)
  into %LOCALAPPDATA%\selia-toolchains without modifying global JAVA_HOME or existing Zulu JDK 25.
#>
$ErrorActionPreference = "Stop"

$Root = Join-Path $env:LOCALAPPDATA "selia-toolchains"
$JdkRoot = Join-Path $Root "jdk-21"
$SdkRoot = Join-Path $Root "android-sdk"
$CmdToolsLatest = Join-Path $SdkRoot "cmdline-tools\latest"
New-Item -ItemType Directory -Force -Path $Root, $SdkRoot | Out-Null

# 1. Per-user Eclipse Temurin JDK 21 (official Adoptium API)
$JavaExe = Get-ChildItem -Path $JdkRoot -Filter "java.exe" -Recurse -ErrorAction SilentlyContinue | Select-Object -First 1
if (-not $JavaExe) {
    $JdkZip = Join-Path $env:TEMP "temurin-jdk21-win-x64.zip"
    Write-Host "[1/3] Downloading official Eclipse Temurin JDK 21 (x64 zip) via curl.exe..."
    & curl.exe -fL --retry 3 -o $JdkZip "https://api.adoptium.net/v3/binary/latest/21/ga/windows/x64/jdk/hotspot/normal/eclipse"
    if ($LASTEXITCODE -ne 0) { throw "JDK 21 download failed" }
    Write-Host "[1/3] Extracting JDK 21 into $JdkRoot..."
    Expand-Archive -Path $JdkZip -DestinationPath $JdkRoot -Force
    Remove-Item $JdkZip -Force -ErrorAction SilentlyContinue
    $JavaExe = Get-ChildItem -Path $JdkRoot -Filter "java.exe" -Recurse | Select-Object -First 1
}
$JdkHome = Split-Path (Split-Path $JavaExe.FullName -Parent) -Parent
Write-Host "JDK_HOME=$JdkHome"
& $JavaExe.FullName -version

# 2. Per-user Android Command-Line Tools (official dl.google.com)
$SdkManager = Join-Path $CmdToolsLatest "bin\sdkmanager.bat"
if (-not (Test-Path $SdkManager)) {
    $CmdZip = Join-Path $env:TEMP "android-cmdline-tools-win.zip"
    $CmdTmp = Join-Path $SdkRoot "cmdline-tools-tmp"
    Write-Host "[2/3] Downloading official Android Command-Line Tools via curl.exe..."
    & curl.exe -fL --retry 3 -o $CmdZip "https://dl.google.com/android/repository/commandlinetools-win-11076708_latest.zip"
    if ($LASTEXITCODE -ne 0) { throw "Android cmdline-tools download failed" }
    Expand-Archive -Path $CmdZip -DestinationPath $CmdTmp -Force
    Remove-Item $CmdZip -Force -ErrorAction SilentlyContinue
    New-Item -ItemType Directory -Force -Path (Split-Path $CmdToolsLatest -Parent) | Out-Null
    Move-Item -Path (Join-Path $CmdTmp "cmdline-tools") -Destination $CmdToolsLatest -Force
    Remove-Item $CmdTmp -Recurse -Force -ErrorAction SilentlyContinue
}

# 3. Install platform-tools (adb), Android 15 (API 35), Build-Tools 35.0.0
$env:JAVA_HOME = $JdkHome
$env:ANDROID_HOME = $SdkRoot
$env:ANDROID_SDK_ROOT = $SdkRoot
$env:PATH = "$JdkHome\bin;$SdkRoot\platform-tools;$CmdToolsLatest\bin;$env:PATH"

Write-Host "[3/3] Accepting Android SDK licenses & installing platform-tools, platforms;android-35, build-tools;35.0.0..."
1..20 | ForEach-Object { "y" } | & $SdkManager --sdk_root="$SdkRoot" --licenses | Out-Null
& $SdkManager --sdk_root="$SdkRoot" "platform-tools" "platforms;android-35" "build-tools;35.0.0"

Write-Host "ANDROID_HOME=$SdkRoot"
& (Join-Path $SdkRoot "platform-tools\adb.exe") version
