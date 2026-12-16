<#
.SYNOPSIS
    Uninstall fleet-config: remove only the links install.ps1 created.

.DESCRIPTION
    Reads ~/.claude/.fleet-config-installed.json and removes each recorded
    junction/hardlink, then deletes the manifest. Never touches anything not
    in the manifest -- real files and unrelated directories under ~/.claude/
    are left untouched.

    Also removes the five pieces of state install.ps1 writes OUTSIDE the
    junction/symlink manifest, none of which a manifest-only uninstall would
    ever reach:
      - the OTel project-attribution $PROFILE block, from
        both the pwsh and Windows PowerShell 5.1 profile files;
      - the agy context-filter plugin under
        ~/.gemini/config/plugins/fleet-context-filter;
      - the two agy global-rules files ~/.gemini/GEMINI.md and ~/.gemini/AGENTS.md,
        only while they still carry install.ps1's generated-file marker;
      - the Copilot CLI context-filter hook at
        ~/.copilot/hooks/fleet-context-filter.json;
      - the Copilot CLI default model and sub-agent pins, while still the ones install.ps1 set.
    Each mirrors its Install-* counterpart and removes only what that function
    writes -- a hook file this repo did not author is left alone.

    Does NOT modify ~/.claude/settings.json -- remove the hooks block yourself
    if you want it gone.
#>

[CmdletBinding()]
param([string]$ProjectRoot)

$ErrorActionPreference = 'Stop'
$RepoRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
if ($ProjectRoot -or (Test-Path -LiteralPath (Join-Path $RepoRoot '.git') -PathType Leaf)) {
    if (-not $ProjectRoot) { $ProjectRoot = $RepoRoot }
    & (Join-Path $RepoRoot '.venv/Scripts/python.exe') (Join-Path $RepoRoot 'skills/_lib/scoped_discovery.py') uninstall --repo $ProjectRoot
    exit $LASTEXITCODE
}
& (Join-Path $RepoRoot '.venv/Scripts/python.exe') (Join-Path $RepoRoot 'skills/_lib/scoped_discovery.py') uninstall --registered
$discoveryExit = $LASTEXITCODE

$ClaudeHome     = Join-Path $env:USERPROFILE '.claude'
$ManifestPath   = Join-Path $ClaudeHome '.fleet-config-installed.json'
# Mirrors install.ps1's own $GeminiConfHome / $CopilotHome.
$GeminiConfHome = Join-Path (Join-Path $env:USERPROFILE '.gemini') 'config'
$CopilotHome    = Join-Path $env:USERPROFILE '.copilot'

function Remove-OtelProjectProfileHook {
    # Mirrors Install-OtelProjectProfileHook's marker in install.ps1 --
    # strips exactly the BEGIN..END block, leaving the rest of the profile
    # (if the user has added anything else to it by then) untouched.
    $markerBegin = '# fleet-config:claude-otel-project BEGIN (docs/otel-project-attribution.md, fleet-config#310)'
    $markerEnd   = '# fleet-config:claude-otel-project END'

    $profiles = @(
        (Join-Path $env:USERPROFILE 'Documents\PowerShell\Microsoft.PowerShell_profile.ps1'),
        (Join-Path $env:USERPROFILE 'Documents\WindowsPowerShell\Microsoft.PowerShell_profile.ps1')
    )

    foreach ($profilePath in $profiles) {
        if (-not (Test-Path $profilePath)) {
            Write-Host "MISSING $profilePath (no profile file -- nothing to remove)" -ForegroundColor DarkGray
            continue
        }

        $lines = Get-Content -Path $profilePath
        $beginIdx = [array]::IndexOf($lines, $markerBegin)
        if ($beginIdx -lt 0) {
            Write-Host "SKIP    $profilePath (OTel project hook not present)" -ForegroundColor DarkGray
            continue
        }
        $endIdx = [array]::IndexOf($lines, $markerEnd)
        if ($endIdx -lt $beginIdx) {
            Write-Host "SKIP    $profilePath (marker found but END missing -- leaving alone, edit by hand)" -ForegroundColor Yellow
            continue
        }

        $kept = @()
        for ($i = 0; $i -lt $lines.Count; $i++) {
            if ($i -ge $beginIdx -and $i -le $endIdx) { continue }
            $kept += $lines[$i]
        }
        Set-Content -Path $profilePath -Value $kept -Encoding UTF8
        Write-Host "REMOVED OTel project hook from $profilePath" -ForegroundColor Cyan
    }
}

function Remove-AgyPlugins {
    # Counterpart to install.ps1's Install-AgyPlugins: one agy plugin per
    # folder under hooks\agents\agy. agy owns the plugin registry as well as
    # the copied files, so the removal goes through agy's own `plugin uninstall
    # <name>` (verified against the live CLI's `agy plugin` help) rather than
    # deleting the directory behind its back and leaving a dangling registry
    # entry. Directory left over anyway (a failed or partial uninstall) -> say
    # so; never delete a tree agy still lists.
    $agy = Get-Command agy -ErrorAction SilentlyContinue
    foreach ($plugin in Get-ChildItem -Directory (Join-Path $RepoRoot 'hooks\agents\agy')) {
        $name = $plugin.Name
        $installed = Join-Path $GeminiConfHome (Join-Path 'plugins' $name)
        if (-not (Test-Path $installed)) {
            Write-Host "MISSING agy plugin $name (nothing to remove)" -ForegroundColor DarkGray
            continue
        }
        if (-not $agy) {
            Write-Host "SKIP    $installed (agy CLI not on this machine -- remove by hand)" -ForegroundColor Yellow
            continue
        }
        & $agy.Source plugin uninstall $name | Out-Null
        if (Test-Path $installed) {
            Write-Host "SKIP    $installed (agy plugin uninstall left the files -- remove by hand)" -ForegroundColor Yellow
        } else {
            Write-Host "REMOVED agy plugin $name" -ForegroundColor Cyan
        }
    }
}

function Remove-AgyRules {
    # Counterpart to install.ps1's Install-AgyRules: removes only the two files
    # that installer generated (they start with its marker); a GEMINI.md or
    # AGENTS.md the user wrote is left alone.
    $py = Join-Path $RepoRoot '.venv\Scripts\python.exe'
    & $py (Join-Path $RepoRoot 'skills\_lib\agy_rules\cli.py') remove --home (Join-Path $env:USERPROFILE '.gemini') | ForEach-Object { Write-Host "$_" -ForegroundColor Cyan }
}

function Remove-CopilotContextFilterHook {
    # Counterpart to install.ps1's Install-CopilotContextFilterHook. ~/.copilot/hooks
    # is a shared dir holding tool-managed and sister-repo files, so this removes
    # exactly the one file that installer writes and nothing else.
    $dst = Join-Path (Join-Path $CopilotHome 'hooks') 'fleet-context-filter.json'
    if (-not (Test-Path $dst)) {
        Write-Host "MISSING $dst (nothing to remove)" -ForegroundColor DarkGray
        return
    }
    Remove-Item -LiteralPath $dst -Force
    Write-Host "REMOVED $dst (copilot context-filter hook)" -ForegroundColor Cyan
}

# Counterpart to install.ps1's Install-CopilotDefaultModel: unsets the CLI's `model` setting only
# while it still holds the id that installer writes, so a model chosen since is left alone.
function Remove-CopilotDefaultModel {
    if (-not (Get-Command copilot -ErrorAction SilentlyContinue)) { return }
    $model = (Get-Content -LiteralPath (Join-Path $RepoRoot 'hooks\agents\copilot\default-model.txt') -Raw).Trim()
    $ErrorActionPreference = 'Continue'
    if ("$(& copilot config model 2>$null)".Trim() -ne $model) {
        Write-Host "SKIP    copilot default model (not the one install.ps1 sets)" -ForegroundColor DarkGray
        return
    }
    & copilot config --rm model 2>$null | Out-Null
    if ("$(& copilot config model 2>$null)".Trim() -ne $model) {
        Write-Host "REMOVED copilot default model" -ForegroundColor Cyan
        return
    }
    Write-Host "UNKNOWN copilot default model not confirmed removed; check with: copilot config model" -ForegroundColor Yellow
}

function Remove-CopilotSubagentModels {
    if (-not (Get-Command copilot -ErrorAction SilentlyContinue)) { return }
    $py = Join-Path $RepoRoot '.venv\Scripts\python.exe'
    & $py (Join-Path $RepoRoot 'hooks\agents\copilot\subagent_models.py') --remove | ForEach-Object { Write-Host $_ }
}

Remove-OtelProjectProfileHook
Remove-AgyPlugins
Remove-AgyRules
Remove-CopilotContextFilterHook
Remove-CopilotDefaultModel
Remove-CopilotSubagentModels
Write-Host ""

if (-not (Test-Path $ManifestPath)) {
    Write-Host "No manifest at $ManifestPath -- nothing else to uninstall." -ForegroundColor Yellow
    if ($discoveryExit -ne 0) { exit $discoveryExit }
    return
}

$manifest = Get-Content $ManifestPath -Raw | ConvertFrom-Json

$removed = 0
$missing = 0
$skipped = 0
$retained = @{}

foreach ($prop in $manifest.PSObject.Properties) {
    # Prefer the absolute target recorded by install.ps1 (handles non-~/.claude bases like
    # ~/.agents); fall back to the legacy ~/.claude-relative key for older manifests.
    $target    = if ($prop.Value.target) { $prop.Value.target } else { Join-Path $ClaudeHome $prop.Name }
    $entryKind = $prop.Value.kind

    $info = Get-Item -LiteralPath $target -Force -ErrorAction SilentlyContinue
    if (-not $info) {
        Write-Host "MISSING $target (already gone)" -ForegroundColor DarkGray
        $missing++
        continue
    }

    if ($info.LinkType -notin @('Junction', 'SymbolicLink', 'HardLink')) {
        Write-Host "SKIP    $target (not a link any more -- leaving alone)" -ForegroundColor Yellow
        $skipped++
        $retained[$prop.Name] = $prop.Value
        continue
    }

    $linkSource = @($info.Target)[0]
    if ($linkSource -and -not [System.IO.Path]::IsPathRooted($linkSource)) {
        $linkSource = Join-Path (Split-Path -Parent $target) $linkSource
    }
    if (-not $prop.Value.source -or -not $linkSource -or
        [System.IO.Path]::GetFullPath($linkSource) -ne [System.IO.Path]::GetFullPath($prop.Value.source)) {
        Write-Host "SKIP    $target (link target changed -- leaving alone)" -ForegroundColor Yellow
        $retained[$prop.Name] = $prop.Value
        $skipped++
        continue
    }

    # Remove the link itself, not the target. The .NET delete call is type-specific:
    # Directory::Delete handles junctions and directory symlinks; File::Delete handles
    # file symlinks and hardlinks. Using Directory::Delete on a file reparse point throws
    # "The directory name is invalid.", so branch on the type we already fetched.
    if ($info.PSIsContainer) { [System.IO.Directory]::Delete($target, $false) }
    else                     { [System.IO.File]::Delete($target) }
    Write-Host "REMOVED $target ($entryKind)" -ForegroundColor Cyan
    $removed++
}

if ($retained.Count -gt 0) {
    $retained | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $ManifestPath -Encoding UTF8
} else {
    Remove-Item -LiteralPath $ManifestPath -Force
}

Write-Host ""
Write-Host "Done. removed=$removed missing=$missing skipped=$skipped" -ForegroundColor Cyan
Write-Host "Reminder: edit ~/.claude/settings.json by hand if you want the 'hooks' block gone too."
if ($discoveryExit -ne 0 -or $skipped -gt 0) { exit 1 }
