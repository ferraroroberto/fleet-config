# Dot-sourced by install.ps1 and uninstall.ps1: the helpers for the machine's fleet-paths answer in
# ~/.fleet (fleet.toml plus the config, venv and root junctions), so the two scripts agree on what
# "this tree owns it" means. Functions only, no top-level work.
#
# NOTE: ASCII only in this file - it runs under Windows PowerShell 5.1, which misreads BOM-less
# non-ASCII.

# A TOML basic string: backslashes and quotes escaped, so a Windows path round-trips.
function ConvertTo-TomlString([string]$text) {
    return '"' + $text.Replace('\', '\\').Replace('"', '\"') + '"'
}

# The value of a top-level string key in fleet.toml text, or $null when the key is absent.
function Get-TomlStringValue([string]$text, [string]$key) {
    $match = [regex]::Match($text, '(?m)^\s*' + [regex]::Escape($key) + '\s*=\s*"((?:[^"\\]|\\.)*)"')
    if (-not $match.Success) { return $null }
    return ($match.Groups[1].Value -replace '\\(.)', '$1')
}

function Test-SamePath([string]$a, [string]$b) {
    $left = $a.Replace('/', '\').TrimEnd('\')
    $right = $b.Replace('/', '\').TrimEnd('\')
    return [string]::Equals($left, $right, [StringComparison]::OrdinalIgnoreCase)
}

# FLEET_HOME replaces ~/.fleet rather than adding to it.
function Get-FleetHomePath {
    if ($env:FLEET_HOME) { return $env:FLEET_HOME }
    return (Join-Path $env:USERPROFILE '.fleet')
}

# True when FLEET_HOME is set for this process only. A UAC relaunch starts from the registry
# environment, so such a value would be dropped and the elevated copy would write the real home.
function Test-ProcessOnlyFleetHome {
    if (-not $env:FLEET_HOME) { return $false }
    foreach ($scope in @('User', 'Machine')) {
        if ([Environment]::GetEnvironmentVariable('FLEET_HOME', $scope) -eq $env:FLEET_HOME) { return $false }
    }
    return $true
}

# Who owns the fleet home, judged from fleet.toml: @{ Owned; Write; Why }.
#   Owned - the recorded config_home is this tree (uninstall removes only then).
#   Write - this install may write it: Owned, or free (absent or empty), or taking over from
#           a moved checkout of the same kind. Anything else already there belongs to another
#           config tree or cannot be told apart from one, and is left untouched.
function Get-FleetHomeVerdict([string]$FleetHome, [string]$ConfigHome, [string]$Kind) {
    $item = Get-Item -LiteralPath $FleetHome -Force -ErrorAction SilentlyContinue
    if (-not $item) { return @{ Owned = $false; Write = $true; Why = '' } }
    if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) {
        return @{ Owned = $false; Write = $false; Why = "is a link into another tree ($([string]($item.Target | Select-Object -First 1)))" }
    }
    if (-not $item.PSIsContainer) { return @{ Owned = $false; Write = $false; Why = 'is a file, not a folder' } }
    $tomlPath = Join-Path $FleetHome 'fleet.toml'
    if (-not (Test-Path -LiteralPath $tomlPath -PathType Leaf)) {
        if (@(Get-ChildItem -LiteralPath $FleetHome -Force -ErrorAction SilentlyContinue).Count -eq 0) {
            return @{ Owned = $false; Write = $true; Why = '' }
        }
        return @{ Owned = $false; Write = $false; Why = 'holds files but no fleet.toml, so its owner is not confirmed' }
    }
    try { $text = [System.IO.File]::ReadAllText($tomlPath) }
    catch { return @{ Owned = $false; Write = $false; Why = "has a fleet.toml that cannot be read ($($_.Exception.Message))" } }
    $recorded = Get-TomlStringValue $text 'config_home'
    $recordedKind = Get-TomlStringValue $text 'config_kind'
    if (-not $recorded) { return @{ Owned = $false; Write = $false; Why = 'has a fleet.toml with no config_home, so its owner is not confirmed' } }
    if (Test-SamePath $recorded $ConfigHome) { return @{ Owned = $true; Write = $true; Why = '' } }
    if ($recordedKind -eq $Kind -and -not (Test-Path -LiteralPath $recorded -PathType Container)) {
        return @{ Owned = $false; Write = $true; Why = "taking over from a moved checkout ($recorded)" }
    }
    $label = if ($recordedKind) { $recordedKind } else { 'unknown kind' }
    return @{ Owned = $false; Write = $false; Why = "is owned by another config tree ($label -> $recorded)" }
}

# The link target as the link itself records it, or $null when $Path is not a junction.
function Get-FleetLinkTarget([string]$Path) {
    $item = Get-Item -LiteralPath $Path -Force -ErrorAction SilentlyContinue
    if (-not $item -or $item.LinkType -ne 'Junction') { return $null }
    $target = [string]($item.Target | Select-Object -First 1)
    if ($target.StartsWith('\??\')) { $target = $target.Substring(4) }
    return $target
}

# One junction of the fleet home, replaced only when it is a junction already; a real folder or
# file under that name is never touched. Returns 'ok' (already right), 'linked' or 'blocked'.
function Set-FleetLink([string]$FleetHome, [string]$Name, [string]$Target, [string]$Hint) {
    $link = Join-Path $FleetHome $Name
    if (-not (Test-Path -LiteralPath $Target -PathType Container)) {
        Write-Host "BLOCKED $link (its target does not exist: $Target; $Hint)" -ForegroundColor Yellow
        return 'blocked'
    }
    $existing = Get-Item -LiteralPath $link -Force -ErrorAction SilentlyContinue
    if ($existing) {
        $current = Get-FleetLinkTarget $link
        if ($null -eq $current) {
            Write-Host "BLOCKED $link (exists and is not a junction; rename or move it, then re-run install.ps1)" -ForegroundColor Yellow
            return 'blocked'
        }
        if (Test-SamePath $current $Target) {
            Write-Host "OK      $link (already points at $Target)" -ForegroundColor Green
            return 'ok'
        }
        # Delete the link only; a recursive delete on a junction can walk into its target.
        [System.IO.Directory]::Delete($existing.FullName, $false)
        Write-Host "REPOINT $link (was $current)" -ForegroundColor Cyan
    }
    try {
        New-Item -ItemType Junction -Path $link -Target $Target | Out-Null
    } catch {
        Write-Host "BLOCKED $link (junction not made: $($_.Exception.Message))" -ForegroundColor Yellow
        return 'blocked'
    }
    Write-Host "LINKED  $link  ->  $Target  (junction)" -ForegroundColor Cyan
    return 'linked'
}

# -HomeRoot, for a test run: every home the installers derive from the user profile (and the
# variables the agent tools read for theirs) is pointed at a scratch folder. Returns the resolved
# folder. The agent CLIs that keep a home of their own (agy, copilot) cannot be redirected, so the
# callers skip their steps while -HomeRoot is set.
function Enter-HomeRoot([string]$HomeRoot) {
    if (-not (Test-Path -LiteralPath $HomeRoot -PathType Container)) {
        throw "-HomeRoot is not an existing folder: $HomeRoot"
    }
    $resolved = (Resolve-Path -LiteralPath $HomeRoot).Path
    $env:USERPROFILE = $resolved
    $env:HOME = $resolved
    $env:CLAUDE_CONFIG_DIR = Join-Path $resolved '.claude'
    $env:CODEX_HOME = Join-Path $resolved '.codex'
    $env:PI_CODING_AGENT_DIR = Join-Path (Join-Path $resolved '.pi') 'agent'
    $env:COPILOT_HOME = Join-Path $resolved '.copilot'
    # A FLEET_HOME left over from the real session must not pull the write back out of the scratch home.
    if ($env:FLEET_HOME -and -not $env:FLEET_HOME.Replace('/', '\').StartsWith($resolved.TrimEnd('\') + '\', [StringComparison]::OrdinalIgnoreCase)) {
        throw "-HomeRoot refuses a FLEET_HOME outside it: $env:FLEET_HOME"
    }
    return $resolved
}
