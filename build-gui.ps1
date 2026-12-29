# Build portable Windows GUI: PyInstaller onedir + remote/restore/moodle-plugin.
# .\build-gui.ps1              -> dist\Moo-backup-portable-<VERSION>.zip   (release, before git push)
# .\build-gui.ps1 -Unreleased  -> dist\Moo-backup-portable-unreleased.zip  (local commit)
param(
    [switch]$Unreleased
)

$ErrorActionPreference = 'Stop'

$Root = $PSScriptRoot
Set-Location $Root

function Find-Python {
    $venvPy = Join-Path $Root '.venv\Scripts\python.exe'
    if (Test-Path -LiteralPath $venvPy) {
        return $venvPy
    }
    if ($env:VIRTUAL_ENV) {
        $activePy = Join-Path $env:VIRTUAL_ENV 'Scripts\python.exe'
        if (Test-Path -LiteralPath $activePy -PathType Leaf) { return $activePy }
    }
    foreach ($cmd in @('py -3', 'python', 'python3')) {
        $name, $arg = $cmd -split ' ', 2
        if (-not (Get-Command $name -ErrorAction SilentlyContinue)) { continue }
        if ($arg) {
            & $name $arg -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" 2>$null
        } else {
            & $name -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" 2>$null
        }
        if ($LASTEXITCODE -eq 0) {
            if ($arg) { return @($name, $arg) }
            return @($name)
        }
    }
    throw 'Python 3.10+ not found. Run run-gui.bat once to create .venv, or install Python.'
}

function Invoke-Python {
    param([string[]]$Python, [Parameter(ValueFromRemainingArguments = $true)][string[]]$Args)
    if ($Python.Count -eq 1) {
        & $Python[0] @Args
    } else {
        & $Python[0] $Python[1] @Args
    }
    if ($LASTEXITCODE -ne 0) {
        throw "Command failed ($LASTEXITCODE): $($Args -join ' ')"
    }
}

$python = Find-Python
$packager = Join-Path $Root 'portable_package.py'
Invoke-Python $python $packager --check
Write-Host "Using Python: $($python -join ' ')"

Write-Host ''
Write-Host 'Installing build dependencies...'
Invoke-Python $python -m pip install --upgrade pip
Invoke-Python $python -m pip install -r (Join-Path $Root 'requirements.txt')
Invoke-Python $python -m pip install -r (Join-Path $Root 'requirements-dev.txt')

Write-Host ''
Write-Host 'Building Moodle plugin ZIPs...'
Invoke-Python $python (Join-Path $Root 'moodle-plugin\build-zip.py')

Write-Host ''
Write-Host 'Running PyInstaller...'
Invoke-Python $python -m PyInstaller --noconfirm --clean (Join-Path $Root 'moo-backup.spec')

$distDir = Join-Path $Root 'dist\Moo-backup'
if (-not (Test-Path -LiteralPath (Join-Path $distDir 'Moo-backup.exe'))) {
    throw "Expected exe not found: $distDir\Moo-backup.exe"
}

Write-Host ''
Write-Host 'Copying package data...'

$portableReadme = Join-Path $distDir 'PORTABLE.txt'
@'
Moo-backup — portable Windows package

Documentation: README.md (project overview and usage).
Plugin install ZIPs: moodle-plugin\dist\*.zip (see moodle-plugin\README.md).

Run Moo-backup.exe from this folder (keep _internal\ and sibling folders intact).

First run:
  1. Copy gui\profiles.json.example to gui\profiles.json and edit, or use Connections in the GUI.
  2. Review the paths and Extra settings before using Deploy scripts. It replaces moodle-backup.env.
  3. Follow README.md and docs/site-lock.md to prepare the lock files and permissions before installing the plugins.
  4. Install both plugins from moodle-plugin\dist and complete the Moodle upgrade. Check readiness with env-check.

Upgrading from 1.0.3: read README.md first. Keep the GUI, VERSION, remote and restore from the same package.
Coordinate the upgrade with Toolboard if it shares this site. Simulation takes Moodle into maintenance mode.
'@ | Set-Content -LiteralPath $portableReadme -Encoding UTF8

$appVersion = (Get-Content -LiteralPath (Join-Path $Root 'VERSION') -TotalCount 1).Trim()
if ($appVersion -notmatch '^\d+\.\d+\.\d+([-+][0-9A-Za-z.-]+)?$') {
    throw "Invalid VERSION: '$appVersion' (expected SemVer, e.g. 1.0.0)"
}
$zipSuffix = if ($Unreleased) { 'unreleased' } else { $appVersion }
$zipPath = Join-Path $Root "dist\Moo-backup-portable-$zipSuffix.zip"
Write-Host "Creating and verifying $zipPath ..."
Invoke-Python $python $packager $zipPath

Write-Host 'Done.'
Write-Host "  Folder: $distDir"
Write-Host "  ZIP:    $zipPath"
