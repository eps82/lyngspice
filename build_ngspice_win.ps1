<#
.SYNOPSIS
    Build the ngspice shared library (ngspice.dll) for Windows using Visual Studio MSBuild.

.DESCRIPTION
    Downloads any missing Windows build dependencies (win_flex_bison, libsndfile, libsamplerate)
    into the repository root, locates Visual Studio's MSBuild and C++ platform toolset via vswhere,
    compiles ngspice\visualc\sharedspice.sln, and copies the required runtime DLLs next to ngspice.dll.

.PARAMETER Configuration
    MSBuild configuration to build (default: Release). Options include Release, ReleaseOMP, Debug.

.PARAMETER Platform
    Target platform (default: x64).

.PARAMETER PlatformToolset
    Optional MSVC platform toolset override (e.g. v143, v145). Auto-detected if omitted.

.PARAMETER Rebuild
    Perform a full rebuild (/t:Rebuild) instead of an incremental build.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\build_ngspice_win.ps1

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\build_ngspice_win.ps1 -Configuration Release -Rebuild
#>
[CmdletBinding()]
param(
    [string]$Configuration = "Release",
    [string]$Platform = "x64",
    [string]$PlatformToolset = "",
    [switch]$Rebuild
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$RepoRoot = $PSScriptRoot
$SlnPath = Join-Path $RepoRoot "ngspice\visualc\sharedspice.sln"

if (-not (Test-Path $SlnPath)) {
    throw "ngspice submodule not found at '$SlnPath'. Run 'git submodule update --init' first."
}

Add-Type -AssemblyName System.IO.Compression.FileSystem

function Ensure-Dependency {
    param(
        [string]$Name,
        [string]$CheckPath,
        [string]$Url,
        [string]$TargetDir,
        [string]$InnerSubdir = ""
    )

    if (Test-Path $CheckPath) {
        Write-Host "[deps] $Name already present."
        return
    }

    Write-Host "[deps] Downloading $Name from $Url ..."
    $tmpRoot = Join-Path $RepoRoot ".build_tmp_$Name"
    if (Test-Path $tmpRoot) {
        Remove-Item -Recurse -Force $tmpRoot
    }
    New-Item -ItemType Directory -Force -Path $tmpRoot | Out-Null

    try {
        $zipPath = Join-Path $tmpRoot "$Name.zip"
        $ProgressPreference = 'SilentlyContinue'
        Invoke-WebRequest -Uri $Url -OutFile $zipPath

        $extractDir = Join-Path $tmpRoot "extracted"
        [System.IO.Compression.ZipFile]::ExtractToDirectory($zipPath, $extractDir)

        if (Test-Path $TargetDir) {
            Remove-Item -Recurse -Force $TargetDir
        }

        if ($InnerSubdir) {
            $sourceDir = Join-Path $extractDir $InnerSubdir
            if (-not (Test-Path $sourceDir)) {
                throw "Expected directory '$InnerSubdir' not found inside $Name archive."
            }
            Move-Item -Path $sourceDir -Destination $TargetDir
        } else {
            Move-Item -Path $extractDir -Destination $TargetDir
        }

        if (-not (Test-Path $CheckPath)) {
            throw "Dependency '$Name' extracted, but '$CheckPath' was not found."
        }
        Write-Host "[deps] $Name ready at $TargetDir"
    } finally {
        if (Test-Path $tmpRoot) {
            Remove-Item -Recurse -Force $tmpRoot
        }
    }
}

# 1. Ensure Windows build dependencies exist alongside ngspice/
Ensure-Dependency `
    -Name "win_flex_bison" `
    -CheckPath (Join-Path $RepoRoot "flex-bison\win_bison.exe") `
    -Url "https://github.com/lexxmark/winflexbison/releases/download/v2.5.24/win_flex_bison-2.5.24.zip" `
    -TargetDir (Join-Path $RepoRoot "flex-bison")

Ensure-Dependency `
    -Name "libsndfile" `
    -CheckPath (Join-Path $RepoRoot "libsndfile\lib\sndfile.lib") `
    -Url "https://github.com/libsndfile/libsndfile/releases/download/1.2.2/libsndfile-1.2.2-win64.zip" `
    -TargetDir (Join-Path $RepoRoot "libsndfile") `
    -InnerSubdir "libsndfile-1.2.2-win64"

Ensure-Dependency `
    -Name "libsamplerate" `
    -CheckPath (Join-Path $RepoRoot "libsamplerate\lib\samplerate.lib") `
    -Url "https://github.com/libsndfile/libsamplerate/releases/download/0.2.2/libsamplerate-0.2.2-win64.zip" `
    -TargetDir (Join-Path $RepoRoot "libsamplerate") `
    -InnerSubdir "libsamplerate-0.2.2-win64"

# 2. Locate Visual Studio with C++ tools and MSBuild
$vswhere = Join-Path ${env:ProgramFiles(x86)} "Microsoft Visual Studio\Installer\vswhere.exe"
if (-not (Test-Path $vswhere)) {
    throw "Visual Studio Installer (vswhere.exe) not found at '$vswhere'. Install Visual Studio 2022 or newer with the 'Desktop development with C++' workload."
}

$vsPath = & $vswhere -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath | Select-Object -First 1
if (-not $vsPath) {
    throw "No Visual Studio installation with C++ tools (Microsoft.VisualStudio.Component.VC.Tools.x86.x64) was found."
}

$msbuild = Join-Path $vsPath "MSBuild\Current\Bin\MSBuild.exe"
if (-not (Test-Path $msbuild)) {
    throw "MSBuild.exe not found at '$msbuild'."
}

# 3. Auto-detect MSVC platform toolset if not explicitly specified
if (-not $PlatformToolset) {
    $vcDir = Join-Path $vsPath "MSBuild\Microsoft\VC"
    $toolsets = @()
    if (Test-Path $vcDir) {
        $toolsets = @(
            Get-ChildItem -Path $vcDir -Directory |
                ForEach-Object {
                    $tsDir = Join-Path $_.FullName "Platforms\$Platform\PlatformToolsets"
                    if (Test-Path $tsDir) {
                        Get-ChildItem -Path $tsDir -Directory | Where-Object { $_.Name -match '^v14\d$' }
                    }
                } |
                Select-Object -ExpandProperty Name -Unique |
                Sort-Object
        )
    }

    if ($toolsets -contains "v143") {
        $PlatformToolset = "v143"
    } elseif ($toolsets.Count -gt 0) {
        $PlatformToolset = $toolsets[-1]
    } else {
        $PlatformToolset = "v143"
    }
}

Write-Host "[build] Visual Studio : $vsPath"
Write-Host "[build] MSBuild       : $msbuild"
Write-Host "[build] Configuration : $Configuration|$Platform (PlatformToolset=$PlatformToolset)"

# 4. Compile sharedspice.sln
$msbuildArgs = @(
    $SlnPath,
    "/p:Configuration=$Configuration",
    "/p:Platform=$Platform",
    "/p:PlatformToolset=$PlatformToolset",
    "/m",
    "/v:minimal"
)
if ($Rebuild) {
    $msbuildArgs += "/t:Rebuild"
}

& $msbuild @msbuildArgs
if ($LASTEXITCODE -ne 0) {
    throw "MSBuild failed with exit code $LASTEXITCODE."
}

# 5. Copy runtime DLL dependencies next to ngspice.dll
$outDir = Join-Path $RepoRoot "ngspice\visualc\sharedspice\$Configuration.$Platform"
$dllPath = Join-Path $outDir "ngspice.dll"
if (-not (Test-Path $dllPath)) {
    throw "Build succeeded but expected output '$dllPath' was not found."
}

Copy-Item -Path (Join-Path $RepoRoot "libsndfile\bin\sndfile.dll") -Destination $outDir -Force
Copy-Item -Path (Join-Path $RepoRoot "libsamplerate\bin\samplerate.dll") -Destination $outDir -Force

Write-Host ""
Write-Host "[done] Built ngspice shared library: $dllPath"
Write-Host "[done] Copied sndfile.dll and samplerate.dll into $outDir"
