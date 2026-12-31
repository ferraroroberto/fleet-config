<#
.SYNOPSIS
    First step of a standby machine: install the toolchain, clone fleet-config and hand over to Python.

.DESCRIPTION
    Runs on a clean Windows profile, under Windows PowerShell 5.1, before git or Python exist. Safe to
    run again: an installed package, an existing clone and an existing .venv are all left as they are.

    The first run stops after writing the standby config, because only its owner knows the backup
    folders and the main machine's address. Fill the file in and run the same command again.
    Playbook: docs/operations/standby-machine.md

.PARAMETER FleetRoot
    The folder that holds every fleet repo. Use the same path as the main machine.

.PARAMETER Owner
    The GitHub account the repos belong to.
#>
# NOTE: ASCII only in this file - Windows PowerShell 5.1 misreads BOM-less non-ASCII.
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$FleetRoot,
    [Parameter(Mandatory = $true)][string]$Owner
)

$ErrorActionPreference = 'Stop'

# winget id -> the command that proves it is already here.
$Packages = [ordered]@{
    'Git.Git'              = 'git'
    'GitHub.cli'           = 'gh'
    'Python.Python.3.13'   = 'py'
    'OpenJS.NodeJS.LTS'    = 'node'
    'Tailscale.Tailscale'  = 'tailscale'
    'Anthropic.ClaudeCode' = 'claude'
    'OpenAI.Codex'         = 'codex'
    'GitHub.Copilot'       = 'copilot'
}

function Update-SessionPath {
    $env:Path = (@('Machine', 'User') | ForEach-Object { [Environment]::GetEnvironmentVariable('Path', $_) }) -join ';'
}

function Assert-Exit([string]$what) {
    if ($LASTEXITCODE -ne 0) { throw "$what failed with exit $LASTEXITCODE" }
}

# Windows PowerShell 5.1 turns a redirected native stderr line into an error, and 'Stop' would end the script on it.
function Test-GitHubSignIn {
    $ErrorActionPreference = 'Continue'
    gh auth status *> $null
    return ($LASTEXITCODE -eq 0)
}

if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
    throw 'winget is missing. Install "App Installer" from the Microsoft Store, then run this again.'
}

Update-SessionPath
foreach ($id in $Packages.Keys) {
    if (Get-Command $Packages[$id] -ErrorAction SilentlyContinue) {
        Write-Host "OK      $id"
        continue
    }
    Write-Host "INSTALL $id"
    winget install --id $id --exact --silent --accept-source-agreements --accept-package-agreements
    Assert-Exit "winget install $id"
    Update-SessionPath
    if (-not (Get-Command $Packages[$id] -ErrorAction SilentlyContinue)) {
        throw "$id was installed but '$($Packages[$id])' is not on PATH yet. Open a new terminal and run this again."
    }
}

if (-not (Test-GitHubSignIn)) {
    Write-Host 'GitHub sign-in is needed for the private repos.'
    gh auth login --hostname github.com --git-protocol https --web
    Assert-Exit 'gh auth login'
}
gh auth setup-git
Assert-Exit 'gh auth setup-git'

$Config = Join-Path $FleetRoot 'fleet-config'
if (-not (Test-Path -LiteralPath $Config)) {
    New-Item -ItemType Directory -Force -Path $FleetRoot | Out-Null
    git clone "https://github.com/$Owner/fleet-config.git" $Config
    Assert-Exit 'git clone fleet-config'
}

$Python = Join-Path $Config '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $Python)) {
    py -3 -m venv (Join-Path $Config '.venv')
    Assert-Exit 'py -m venv'
}

$Cli = Join-Path $Config 'skills\_lib\standby\cli.py'
if ($env:FLEET_STANDBY_HOME) { $StandbyHome = $env:FLEET_STANDBY_HOME }
else { $StandbyHome = Join-Path $env:LOCALAPPDATA 'fleet-standby' }
if (-not (Test-Path -LiteralPath (Join-Path $StandbyHome 'config.toml'))) {
    & $Python $Cli init
    Assert-Exit 'standby init'
    Write-Host 'Fill in that file, then run this script again.'
    exit 0
}

& $Python $Cli bootstrap
exit $LASTEXITCODE
