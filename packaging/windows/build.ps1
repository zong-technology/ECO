#Requires -Version 7.0
[CmdletBinding()]
param(
    [string] $InnoCompiler = "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe"
)

$ErrorActionPreference = 'Stop'
if (-not $IsWindows) {
    throw 'The ECO Windows installer must be built on Windows.'
}
$InnoCompiler = (Resolve-Path -LiteralPath $InnoCompiler).Path
$root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '../..')).Path
$build = Join-Path $root 'build'
$dist = Join-Path $root 'dist'
$bundle = Join-Path $dist 'ECO'
$release = Join-Path $dist 'release'
$chineseMessages = Join-Path $build 'ChineseSimplified.isl'

Push-Location $root
try {
    $version = python -c "from eco import VERSION; print(VERSION)"
    if ($LASTEXITCODE -ne 0 -or $version -notmatch '^(\d+\.\d+\.\d+)(?:-[a-z][a-z0-9-]*(?:\.(\d+))?)?$') {
        throw 'ECO VERSION must have a numeric major, minor and patch version and an optional prerelease suffix.'
    }
    $revision = if ($Matches[2]) { $Matches[2] } else { '0' }
    $windowsVersion = "$($Matches[1]).$revision"
    python -c "import platform, sys; sys.exit(sys.version_info[:2] != (3, 12) or platform.machine().upper() != 'AMD64')"
    if ($LASTEXITCODE -ne 0) {
        throw 'The ECO installer requires 64-bit x86 Python 3.12.'
    }

    python -m PyInstaller --noconfirm --clean --workpath $build --distpath $dist "$PSScriptRoot/eco.spec"
    if ($LASTEXITCODE -ne 0) {
        throw 'PyInstaller failed to build ECO.'
    }
    python "$PSScriptRoot/collect_notices.py" 'requirements.txt' (Join-Path $bundle 'licenses')
    if ($LASTEXITCODE -ne 0) {
        throw 'Failed to collect the bundled dependency licenses.'
    }

    Copy-Item -LiteralPath "$PSScriptRoot/runtime-notices.txt" -Destination (Join-Path $bundle 'licenses')

    $translationUrl = 'https://raw.githubusercontent.com/jrsoftware/issrc/is-6_7_4/Files/Languages/Unofficial/ChineseSimplified.isl'
    Invoke-WebRequest $translationUrl -OutFile $chineseMessages
    if ((Get-FileHash -LiteralPath $chineseMessages).Hash -ne '7d544b9bb1d142cfa11f2e5d3cc8abe2e55f8e066c5124e3772675aa236e1278') {
        throw 'Inno Setup Chinese translation hash mismatch.'
    }
    New-Item -ItemType Directory -Path $release -Force | Out-Null
    $arguments = @(
        "/DEcoVersion=$version", "/DWindowsVersion=$windowsVersion", "/DBundleDir=$bundle",
        "/DReleaseDir=$release", "/DChineseMessages=$chineseMessages", "$PSScriptRoot/eco.iss"
    )
    & $InnoCompiler @arguments
    if ($LASTEXITCODE -ne 0) {
        throw 'Inno Setup failed to build the ECO installer.'
    }
    $installer = "ECO-$version-windows-x64-setup.exe"
    $hash = (Get-FileHash -LiteralPath (Join-Path $release $installer)).Hash.ToLowerInvariant()
    "$hash  $installer" | Set-Content -LiteralPath (Join-Path $release 'SHA256SUMS.txt') -Encoding ascii
    Write-Host "Built $(Join-Path $release $installer)"
} finally {
    Pop-Location
}
