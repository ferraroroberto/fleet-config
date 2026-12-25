<#
.SYNOPSIS
    Install fleet-config into ~/.claude/ via Windows junctions and symlinks.

.DESCRIPTION
    Creates a link from C:/Users/<you>/.claude/<name> -> <repo>/<name> so edits
    in either path appear in the other instantly (no copy step).

    Link kinds:
      - 'junction' for directories. Cross-volume OK. No admin needed.
      - 'symlink'  for files cross-volume. Requires admin (or Developer Mode).
                   The script self-elevates with a single UAC prompt only when
                   symlink work is actually pending.

    The install is idempotent:
      - Existing link pointing at the repo path  -> no-op (reports OK)
      - Existing link pointing elsewhere         -> refuses with the existing target
      - Existing real file/directory             -> refuses with "rename then re-run"
      - Nothing there                            -> creates the link

    Records every link it creates in ~/.claude/.fleet-config-installed.json so
    uninstall.ps1 can remove exactly what it added.

    Also writes this machine's fleet paths answer to ~/.fleet (FLEET_HOME
    redirects it): fleet.toml plus the config, venv and root junctions. The
    fleet root is this checkout's parent folder unless -FleetRoot names one.
    -HomeRoot <folder> redirects every home to a scratch folder for a test run
    and refuses to elevate. docs/install.md has the ownership rules.

.NOTES
    Run from any directory; the script resolves its own location.
#>

[CmdletBinding()]
param(
    [switch]$ConfigureCodexStatusline,
    [switch]$ConfigureGrokStatusline,
    [switch]$ConfigureAgyStatusline,
    [switch]$ConfigureCodexModelPolicy,
    [switch]$ConfigureSessionRetention,
    [switch]$VerifyCodexSandbox,
    [switch]$VerifyGrokCompat,
    [string]$ProjectRoot,
    [string]$FleetRoot,
    [string]$HomeRoot
)

$ErrorActionPreference = 'Stop'

$RepoRoot       = Split-Path -Parent $MyInvocation.MyCommand.Path

# A named checkout (including a linked worktree) installs only its local links.
# Never redirect machine-wide homes to a transient worktree.
if ($ProjectRoot -or (Test-Path -LiteralPath (Join-Path $RepoRoot '.git') -PathType Leaf)) {
    if ($ConfigureCodexStatusline -or $ConfigureGrokStatusline -or $ConfigureAgyStatusline -or $ConfigureCodexModelPolicy -or $ConfigureSessionRetention -or $VerifyCodexSandbox -or $VerifyGrokCompat) {
        throw 'Scoped installation cannot change or verify user-home configuration; run the requested switch from the primary checkout.'
    }
    if (-not $ProjectRoot) { $ProjectRoot = $RepoRoot }
    & (Join-Path $RepoRoot '.venv/Scripts/python.exe') (Join-Path $RepoRoot 'skills/_lib/scoped_discovery.py') install --repo $ProjectRoot
    exit $LASTEXITCODE
}

. (Join-Path $RepoRoot 'scripts/shell/fleet_home.ps1')

if ($FleetRoot -and -not (Test-Path -LiteralPath $FleetRoot -PathType Container)) {
    throw "-FleetRoot is not an existing folder: $FleetRoot"
}

# -HomeRoot redirects every home below at a scratch folder (fleet_home.ps1); the agent CLIs keep their
# own homes (agy, copilot), so their steps are skipped.
if ($HomeRoot) { $HomeRoot = Enter-HomeRoot $HomeRoot }
$FleetHome      = Get-FleetHomePath
$ClaudeHome     = Join-Path $env:USERPROFILE '.claude'
$AgentsHome     = Join-Path $env:USERPROFILE '.agents'
$CodexHome      = Join-Path $env:USERPROFILE '.codex'
# Pi's config dir is ~/.pi/agent (PI_CODING_AGENT_DIR), where it reads a user-scope AGENTS.md;
# Copilot reads ~/.copilot/copilot-instructions.md. Both verified empirically.
$PiAgentHome    = Join-Path (Join-Path $env:USERPROFILE '.pi') 'agent'
$CopilotHome    = Join-Path $env:USERPROFILE '.copilot'
# agy (Antigravity CLI) loads plugins from ~/.gemini/config/plugins/<name>/ --
# verified live against agy 1.1.8. Unlike every other agent,
# the wiring is agy's own `plugin install` (registry entry + file copy), not a
# link: its Go plugin scanner does not descend directory junctions (observed
# live -- a junctioned plugin dir loads 0 hooks), and file symlinks would drag
# elevation into a step agy handles fine itself. Install-AgyPlugins
# below re-copies whenever the installed files drift from the repo source, and
# tests/run_acceptance.py fails loud on that drift between installs.
$GeminiConfHome = Join-Path (Join-Path $env:USERPROFILE '.gemini') 'config'
$ManifestPath   = Join-Path $ClaudeHome '.fleet-config-installed.json'

# Link targets live under a base home. 'claude' (default) -> ~/.claude; 'agents' -> ~/.agents
# (the cross-agent skills location Codex reads); 'codex' -> ~/.codex (Codex's own home, for
# AGENTS.md, hooks/, prompts/, hooks.json); 'pi' -> ~/.pi/agent and 'copilot' -> ~/.copilot
# (each agent's user-scope context-file home). Keep targets base-relative so one repo
# source can be linked into more than one home.
function Get-BaseHome([string]$base) {
    switch ($base) {
        'agents'  { $AgentsHome }
        'codex'   { $CodexHome }
        'pi'      { $PiAgentHome }
        'copilot' { $CopilotHome }
        default   { $ClaudeHome }
    }
}

# A manifest key must be unique across bases: the bare target 'skills' is used by both
# ~/.claude/skills and ~/.agents/skills, so non-default bases get a 'base/target' key.
function Get-ManifestKey($item) {
    if ($item.base -and $item.base -ne 'claude') { "$($item.base)/$($item.target)" } else { $item.target }
}

# The absolute path a link points at, read from the link itself so a dangling link
# still answers.
function Get-LinkSource($info) {
    $target = @($info.Target)[0]
    if ($target -and -not [System.IO.Path]::IsPathRooted($target)) {
        $target = Join-Path (Split-Path -Parent $info.FullName) $target
    }
    $target
}

# Resolve every directory junction or symlink along a path to its real target so
# tools whose walker refuses junctions (such as `agy plugin install`) receive a
# junction-free source path.
function Get-RealPath([string]$Path) {
    $current = [System.IO.Path]::GetFullPath($Path)
    for ($hop = 0; $hop -lt 32; $hop++) {
        $root = [System.IO.Path]::GetPathRoot($current)
        if (-not $root) { break }
        $tail = $current.Substring($root.Length).TrimEnd('\', '/')
        if (-not $tail) { break }
        $parts = $tail -split '[\\/]+'
        $walk = $root
        $rewritten = $false
        for ($i = 0; $i -lt $parts.Length; $i++) {
            $walk = Join-Path $walk $parts[$i]
            $item = Get-Item -LiteralPath $walk -Force -ErrorAction SilentlyContinue
            if (-not $item) { break }
            if ($item.LinkType -in @('Junction', 'SymbolicLink')) {
                $target = Get-LinkSource $item
                if (-not $target) { break }
                if ($target.StartsWith('\\?\UNC\') -or $target.StartsWith('\??\UNC\')) {
                    $target = '\\' + $target.Substring(8)
                } elseif (($target.StartsWith('\\?\') -or $target.StartsWith('\??\')) -and $target.Length -gt 5 -and $target[5] -eq ':') {
                    $target = $target.Substring(4)
                }
                if ($i -lt ($parts.Length - 1)) {
                    $rest = ($parts[($i + 1)..($parts.Length - 1)]) -join '\'
                    $current = [System.IO.Path]::GetFullPath((Join-Path $target $rest))
                } else {
                    $current = [System.IO.Path]::GetFullPath($target)
                }
                $rewritten = $true
                break
            }
        }
        if (-not $rewritten) { break }
    }
    return $current
}

# True when the manifest records this installer creating the link with its current
# target: only then is re-pointing or removing it this script's call to make.
function Test-OwnedLink([string]$manifestKey, $info) {
    $entry = $manifest[$manifestKey]
    $linkSource = Get-LinkSource $info
    if (-not $entry -or -not $entry.source -or -not $linkSource) { return $false }
    [System.IO.Path]::GetFullPath($linkSource) -eq [System.IO.Path]::GetFullPath($entry.source)
}

# Delete the link, never its target. Directory::Delete handles junctions and
# directory symlinks, File::Delete file symlinks and hardlinks (same split as
# uninstall.ps1).
function Remove-LinkOnly($info) {
    if ($info.PSIsContainer) { [System.IO.Directory]::Delete($info.FullName, $false) }
    else                     { [System.IO.File]::Delete($info.FullName) }
}

function Install-OtelProjectProfileHook {
    # Wires scripts/shell/claude-otel-project.ps1 into $PROFILE for
    # both PowerShell 7 (pwsh) and Windows PowerShell 5.1, so `claude`
    # auto-tags OTEL_RESOURCE_ATTRIBUTES with the current repo name regardless
    # of which host launches it. Explicit paths (not the ambient $PROFILE)
    # because this function can run inside the elevated Windows PowerShell
    # 5.1 relaunch below, whose $PROFILE would otherwise point at the wrong
    # host's profile file, silently wiring the hook into the wrong shell.
    $sourceScript = Join-Path $RepoRoot 'scripts\shell\claude-otel-project.ps1'
    if (-not (Test-Path $sourceScript)) {
        Write-Warning "Source missing, skipping OTel project-attribution hook: $sourceScript"
        return
    }

    # Matched against text already written into profiles, so it keeps its first wording, old page path included.
    $markerBegin   = '# fleet-config:claude-otel-project BEGIN (docs/otel-project-attribution.md, fleet-config#310)'
    $markerEnd     = '# fleet-config:claude-otel-project END'
    $dotSourceLine = ". `"$sourceScript`""

    $profiles = @(
        (Join-Path $env:USERPROFILE 'Documents\PowerShell\Microsoft.PowerShell_profile.ps1'),
        (Join-Path $env:USERPROFILE 'Documents\WindowsPowerShell\Microsoft.PowerShell_profile.ps1')
    )

    foreach ($profilePath in $profiles) {
        $profileDir = Split-Path -Parent $profilePath
        if (-not (Test-Path $profileDir)) {
            New-Item -ItemType Directory -Path $profileDir -Force | Out-Null
        }
        if (-not (Test-Path $profilePath)) {
            New-Item -ItemType File -Path $profilePath | Out-Null
        }

        $content = Get-Content -Path $profilePath -Raw -ErrorAction SilentlyContinue
        if ($null -eq $content) { $content = '' }

        if ($content.Contains($markerBegin)) {
            if ($content.Contains($dotSourceLine)) {
                Write-Host "OK      $profilePath (OTel project hook already wired)" -ForegroundColor Green
                continue
            }
            # The block is ours (marker-delimited), so a stale path inside it -- the
            # snippet moved within the repo, or the repo moved -- is rewritten in place;
            # left alone, every new shell would fail to dot-source a missing file.
            $lines = @(Get-Content -Path $profilePath)
            $beginIdx = [array]::IndexOf($lines, $markerBegin)
            $endIdx = [array]::IndexOf($lines, $markerEnd)
            if ($beginIdx -lt 0 -or $endIdx -le $beginIdx) {
                Write-Host "BLOCKED $profilePath (OTel project hook marker present but the block is malformed -- edit by hand)" -ForegroundColor Yellow
                continue
            }
            $kept = @()
            if ($beginIdx -gt 0) { $kept += $lines[0..($beginIdx - 1)] }
            $kept += $markerBegin, $dotSourceLine, $markerEnd
            if ($endIdx -lt $lines.Count - 1) { $kept += $lines[($endIdx + 1)..($lines.Count - 1)] }
            Set-Content -Path $profilePath -Value $kept -Encoding UTF8
            Write-Host "UPDATED $profilePath  ->  $sourceScript  (profile dot-source re-pointed)" -ForegroundColor Cyan
            continue
        }

        $block = "`n$markerBegin`n$dotSourceLine`n$markerEnd`n"
        Add-Content -Path $profilePath -Value $block -Encoding UTF8
        Write-Host "LINKED  $profilePath  ->  $sourceScript  (profile dot-source)" -ForegroundColor Cyan
    }
}

function Invoke-CodexSandboxVerification {
    $codex = Get-Command codex -ErrorAction SilentlyContinue
    if (-not $codex) {
        throw "Codex CLI not found on PATH; cannot verify sandbox startup."
    }
    $codexPath = $codex.Source

    Write-Host ""
    Write-Host "Verifying Codex workspace-write sandbox..." -ForegroundColor Cyan

    $probe = 'Print exactly: codex-sandbox-ok'
    $output = & $codexPath exec --sandbox workspace-write $probe 2>&1
    $exitCode = $LASTEXITCODE
    $text = $output | Out-String
    $trimmedText = $text.TrimEnd()

    if ($exitCode -ne 0) {
        Write-Host $trimmedText
        throw "Codex workspace-write sandbox verification failed with exit code $exitCode. Use --sandbox danger-full-access only as a temporary fallback."
    }

    if ($text -notmatch 'codex-sandbox-ok') {
        Write-Host $trimmedText
        throw "Codex workspace-write sandbox ran, but the sentinel output was missing."
    }

    Write-Host "OK      Codex workspace-write sandbox completed." -ForegroundColor Green
}

function Invoke-GrokCompatVerification {
    # Grok Build gets NO links of its own. It reaches the
    # global instructions, the fleet skills, and every hook in this repo through
    # its own Claude-compatibility scanning, which is on by default. That makes
    # those defaults load-bearing config we do not own -- if xAI flips a cell,
    # or a managed/requirements layer turns one off, Grok silently loses the
    # fleet's guards with nothing in this repo changing. So verify the reach
    # itself rather than a link that deliberately does not exist.
    $grok = Get-Command grok -ErrorAction SilentlyContinue
    if (-not $grok) {
        $fallback = Join-Path $env:USERPROFILE '.grok\bin\grok.exe'
        if (Test-Path $fallback) { $grokPath = $fallback }
        else { throw "Grok CLI not found on PATH or at $fallback; cannot verify compat reach." }
    } else {
        $grokPath = $grok.Source
    }

    Write-Host ""
    Write-Host "Verifying Grok Claude-compatibility reach..." -ForegroundColor Cyan

    $raw = & $grokPath inspect --json 2>&1
    if ($LASTEXITCODE -ne 0) {
        throw "grok inspect --json failed with exit code $LASTEXITCODE."
    }

    try { $report = ($raw | Out-String) | ConvertFrom-Json }
    catch { throw "grok inspect --json returned unparseable output." }

    $problems = @()

    # 1. The compat cells this repo's reach depends on must be enabled.
    foreach ($surface in @('rules', 'agents', 'skills', 'hooks')) {
        $cell = $report.externalCompat.cells |
            Where-Object { $_.vendor -eq 'claude' -and $_.surface -eq $surface }
        if (-not $cell) {
            $problems += "compat.claude.$surface : not reported by grok inspect"
        } elseif (-not $cell.enabled) {
            $problems += "compat.claude.$surface : DISABLED (source: $($cell.source))"
        } else {
            Write-Host "OK      compat.claude.$surface enabled (source: $($cell.source))" -ForegroundColor Green
        }
    }

    # 2. The global instructions must actually resolve, not merely be scannable.
    $claudeMd = $report.projectInstructions |
        Where-Object { $_.scope -eq 'global' -and $_.path -like '*\.claude\*' }
    if ($claudeMd) {
        Write-Host "OK      global instructions reach Grok ($($claudeMd[0].path), ~$($claudeMd[0].approxTokens) tokens)" -ForegroundColor Green
    } else {
        $problems += "global instructions: no ~/.claude context file resolved"
    }

    # 3. The fleet skills must resolve through one of the scanned roots.
    $fleetSkills = $report.skills | Where-Object {
        $_.source.path -like '*\.claude\skills\*' -or $_.source.path -like '*\.agents\skills\*'
    }
    if ($fleetSkills.Count -gt 0) {
        Write-Host "OK      $($fleetSkills.Count) fleet skill(s) resolve inside Grok" -ForegroundColor Green
    } else {
        $problems += "skills: no fleet skill resolved from ~/.claude/skills or ~/.agents/skills"
    }

    if ($problems.Count -gt 0) {
        foreach ($p in $problems) { Write-Host "FAILED  $p" -ForegroundColor Red }
        throw "Grok compat reach is broken -- the fleet's hooks/skills/instructions may not be active in Grok sessions. See docs/agents/adding-a-coding-harness.md."
    }

    Write-Host "OK      Grok reaches the fleet config through Claude compatibility." -ForegroundColor Green
}

# What to install. Each entry: { kind = 'junction'|'symlink'; source = <relative to repo>; target = <relative to base home>; base = 'claude'|'agents'|'codex'|'pi'|'copilot' (default 'claude') }
# NOTE: Grok Build (~/.grok) deliberately has NO entry here -- it reads ~/.claude
# directly via [compat.claude]. Verify that reach with -VerifyGrokCompat rather
# than adding a duplicate link.
$Items = @(
    @{ kind = 'junction'; source = 'hooks';                  target = 'hooks' },
    @{ kind = 'junction'; source = 'skills';                 target = 'skills' },
    # The shared tray_lifecycle.ps1 --
    # every sister app's tray.bat prefers it at this stable path and falls back
    # to the byte copy vendored in its own repo. Junction, not symlink: it is a
    # directory entry, same mechanism as hooks/ and skills/ above.
    @{ kind = 'junction'; source = 'scripts/tray';           target = 'tray' },
    @{ kind = 'junction'; source = 'skills';                 target = 'skills';                 base = 'agents' },
    @{ kind = 'symlink';  source = 'statusline-command.ps1'; target = 'statusline-command.ps1' },
    @{ kind = 'symlink';  source = 'global-CLAUDE.md';       target = 'CLAUDE.md' },
    @{ kind = 'symlink';  source = 'design.md';              target = 'design.md' },
    @{ kind = 'symlink';  source = 'design.dark.md';         target = 'design.dark.md' },
    @{ kind = 'symlink';  source = 'design.web.md';          target = 'design.web.md' },
    # Codex (~/.codex): mirror the same source files into Codex's own home so editing once is
    # live in both agents. Skills reach Codex AND Pi via the ~/.agents/skills junction above --
    # that is the documented user-skills path both scan (Codex per developers.openai.com/codex/skills;
    # Pi per pi.dev/docs/skills, which also reads ~/.agents/skills). All four agents use the same
    # SKILL.md format, so a junction is the whole port -- no per-agent translation.
    @{ kind = 'junction'; source = 'hooks';                  target = 'hooks';                  base = 'codex' },
    @{ kind = 'symlink';  source = 'global-CLAUDE.md';       target = 'AGENTS.md';              base = 'codex' },
    @{ kind = 'symlink';  source = 'codex-hooks.json';       target = 'hooks.json';             base = 'codex' },
    # Pi (~/.pi/agent) and Copilot (~/.copilot): link the one global context file into each
    # agent's user-scope path so a single edit reaches them too. Pi also auto-discovers global
    # extensions from ~/.pi/agent/extensions, so its Claude-style footer/statusline is junctioned
    # from this repo. Pi/Copilot settings files are tool-managed -- documented non-goals (Copilot's
    # model settings are the exception, written further down).
    # Skills, however, ARE wired: Pi reads ~/.agents/skills (junctioned above); Copilot scans its
    # own ~/.copilot/skills/<name>/SKILL.md (auto-discovered, no enable step), junctioned below.
    @{ kind = 'symlink';  source = 'global-CLAUDE.md';       target = 'AGENTS.md';              base = 'pi' },
    @{ kind = 'junction'; source = 'hooks/agents/pi/extensions'; target = 'extensions';             base = 'pi' },
    @{ kind = 'symlink';  source = 'global-CLAUDE.md';       target = 'copilot-instructions.md'; base = 'copilot' },
    @{ kind = 'junction'; source = 'skills';                 target = 'skills';                 base = 'copilot' }
)

# Links an earlier install created for a surface this repo no longer ships. Each is
# removed only while it still points where the manifest says this installer put it;
# a link someone re-pointed by hand is reported BLOCKED and left alone.
$RetiredItems = @(
    # The one slash command became skills/restart-webapp/, which every agent
    # already reaches through its skills link.
    @{ target = 'commands' },
    @{ target = 'prompts'; base = 'codex' }
)

foreach ($baseDir in @($ClaudeHome, $AgentsHome, $CodexHome, $PiAgentHome, $CopilotHome)) {
    if (-not (Test-Path $baseDir)) {
        New-Item -ItemType Directory -Path $baseDir | Out-Null
    }
}

# The tracked hook files of the copy-installed agents (agy plugins, the Copilot
# hook) hold `{{HOME}}` (the user-profile folder) and `{{REPO}}` (this checkout,
# where the venv python lives), so the public repo carries no local path; the
# installed copy gets both as forward-slash paths. Drift is judged on the
# rendered source, newline-insensitive.
function Get-RenderedHookText {
    param([string]$Path)
    $homeFwd = $env:USERPROFILE -replace '\\', '/'
    $repoFwd = $RepoRoot -replace '\\', '/'
    return ([IO.File]::ReadAllText($Path)).Replace('{{HOME}}', $homeFwd).Replace('{{REPO}}', $repoFwd) -replace "`r`n", "`n"
}

function Write-RenderedHookFile {
    param([string]$Source, [string]$Destination)
    [IO.File]::WriteAllText($Destination, (Get-RenderedHookText $Source), (New-Object System.Text.UTF8Encoding($false)))
}

# agy (Antigravity CLI) plugins: registry + copy via agy's own installer,
# re-run per plugin only when its installed files drift from the repo source
# (see the $GeminiConfHome note above). Silent no-op when the agy CLI is not
# on this machine. Every folder under hooks\agents\agy is one plugin.
function Install-AgyPlugins {
    $agy = Get-Command agy -ErrorAction SilentlyContinue
    if (-not $agy) { return }
    if ($HomeRoot) {
        Write-Host "SKIP    agy plugins (-HomeRoot: agy keeps its own home, which a scratch run cannot redirect)" -ForegroundColor Yellow
        return
    }
    foreach ($plugin in Get-ChildItem -Directory (Join-Path $RepoRoot 'hooks\agents\agy')) {
        $source = $plugin.FullName
        $installed = Join-Path $GeminiConfHome (Join-Path 'plugins' $plugin.Name)
        $fresh = $true
        foreach ($name in @('plugin.json', 'hooks.json')) {
            $src = Join-Path $source $name
            $dst = Join-Path $installed $name
            # Newline-insensitive compare: git renormalizes the repo copy to CRLF
            # while the installed copy keeps its installed bytes — not drift.
            if (-not (Test-Path $dst) -or ((Get-RenderedHookText $src) -ne (([IO.File]::ReadAllText($dst)) -replace "`r`n", "`n"))) {
                $fresh = $false
            }
        }
        if ($fresh) {
            Write-Host "OK      agy plugin $($plugin.Name) (installed copy matches repo)" -ForegroundColor Green
            continue
        }
        # agy's copy walker fails on source paths that traverse a directory junction;
        # hand it the real target while keeping $RepoRoot for rendered {{REPO}} paths.
        $installSource = Get-RealPath $source
        # Windows PowerShell turns redirected native stderr into a terminating error under 'Stop',
        # so switch to 'Continue' for this invocation only and judge success by $LASTEXITCODE.
        $prevEap = $ErrorActionPreference
        $ErrorActionPreference = 'Continue'
        $global:LASTEXITCODE = 0
        try {
            $installOut = & $agy.Source plugin install $installSource 2>&1
            $installExit = $LASTEXITCODE
        } finally {
            $ErrorActionPreference = $prevEap
        }
        if ($installExit -ne 0) {
            $detail = ($installOut | ForEach-Object { $_.ToString().Trim() } | Where-Object { $_ }) -join '; '
            $suffix = if ($detail) { ": $detail" } else { '' }
            Write-Host "UNKNOWN agy plugin $($plugin.Name) install failed (exit $installExit)$suffix" -ForegroundColor Yellow
            $script:blocked++
            continue
        }
        # agy copied the tracked bytes, placeholder included: overwrite them rendered.
        if (-not (Test-Path -LiteralPath $installed)) {
            Write-Host "UNKNOWN agy plugin $($plugin.Name) not found at $installed after agy plugin install" -ForegroundColor Yellow
            $script:blocked++
            continue
        }
        foreach ($name in @('plugin.json', 'hooks.json')) {
            Write-RenderedHookFile (Join-Path $source $name) (Join-Path $installed $name)
        }
        Write-Host "INSTALL agy plugin $($plugin.Name) (agy plugin install: registry + copy, paths rendered)" -ForegroundColor Cyan
    }
}

# Copilot CLI context-filter hook: a per-feature file under
# ~/.copilot/hooks/ (Copilot's native user-scope hook location, camelCase
# events). A drift-guarded copy, same pattern as the agy plugin above — the
# hooks dir holds tool-managed and sister-repo files, so a whole-dir junction
# is off the table, and a file symlink would drag elevation into a step a
# byte-compare copy handles fine. tests/run_acceptance.py fails loud on drift.
function Install-CopilotContextFilterHook {
    if (-not (Get-Command copilot -ErrorAction SilentlyContinue)) { return }
    $src = Join-Path $RepoRoot 'hooks\agents\copilot\fleet-context-filter.json'
    $dstDir = Join-Path $CopilotHome 'hooks'
    $dst = Join-Path $dstDir 'fleet-context-filter.json'
    if ((Test-Path $dst) -and ((Get-RenderedHookText $src) -eq (([IO.File]::ReadAllText($dst)) -replace "`r`n", "`n"))) {
        Write-Host "OK      copilot hook fleet-context-filter (installed copy matches repo)" -ForegroundColor Green
        return
    }
    if (-not (Test-Path $dstDir)) { New-Item -ItemType Directory -Path $dstDir | Out-Null }
    Write-RenderedHookFile $src $dst
    Write-Host "INSTALL copilot hook fleet-context-filter (drift-guarded copy, paths rendered)" -ForegroundColor Cyan
}

# agy (Antigravity CLI) global rules: agy reads ~/.gemini/GEMINI.md and ~/.gemini/AGENTS.md but
# cuts each file at 24,000 bytes, and global-CLAUDE.md is larger, so a link would drop its tail.
# skills/_lib/agy_rules/ splits it at a `##` heading into those two files (drift-guarded
# copies, like the plugins above) and replaces an empty file; a file holding anything else is
# reported BLOCKED. Silent no-op when the agy CLI is not on this machine.
function Install-AgyRules {
    if (-not (Get-Command agy -ErrorAction SilentlyContinue)) { return }
    $py = Join-Path $RepoRoot '.venv\Scripts\python.exe'
    $out = & $py (Join-Path $RepoRoot 'skills\_lib\agy_rules\cli.py') sync --home (Join-Path $env:USERPROFILE '.gemini')
    $failed = ($LASTEXITCODE -ne 0)
    foreach ($line in $out) {
        $color = if ($line -match '^(BLOCKED|TOO-BIG)') { 'Yellow' } elseif ($line -match '^OK') { 'Green' } else { 'Cyan' }
        Write-Host "$line" -ForegroundColor $color
    }
    if ($failed) { $script:blocked++ }
}

# A `copilot` run with no --model spends on the CLI's saved `model` setting, so that default
# decides what hand-typed and unpinned runs cost. Written through `copilot config`, which owns
# settings.json: this script neither reads that file nor prints what was saved in it.
function Install-CopilotDefaultModel {
    if (-not (Get-Command copilot -ErrorAction SilentlyContinue)) { return }
    if ($HomeRoot) {
        Write-Host "SKIP    copilot default model (-HomeRoot: the CLI keeps its own settings, which a scratch run cannot redirect)" -ForegroundColor Yellow
        return
    }
    $model = (Get-Content -LiteralPath (Join-Path $RepoRoot 'hooks\agents\copilot\default-model.txt') -Raw).Trim()
    # Windows PowerShell turns redirected native stderr into a terminating error under 'Stop',
    # and reading an unset key writes to stderr.
    $ErrorActionPreference = 'Continue'
    if ("$(& copilot config model 2>$null)".Trim() -eq $model) {
        Write-Host "OK      copilot default model ($model)" -ForegroundColor Green
        return
    }
    & copilot config model $model 2>$null | Out-Null
    if ("$(& copilot config model 2>$null)".Trim() -eq $model) {
        Write-Host "INSTALL copilot default model ($model)" -ForegroundColor Cyan
        return
    }
    Write-Host "UNKNOWN copilot default model not confirmed; check with: copilot config model" -ForegroundColor Yellow
    $script:blocked++
}

# `--model` and the setting above do not reach a sub-agent that names its own model. The helper
# merges those keys into settings.json, which `copilot config` refuses to write.
function Install-CopilotSubagentModels {
    if (-not (Get-Command copilot -ErrorAction SilentlyContinue)) { return }
    $py = Join-Path $RepoRoot '.venv\Scripts\python.exe'
    & $py (Join-Path $RepoRoot 'hooks\agents\copilot\subagent_models.py') | ForEach-Object { Write-Host $_ }
    if ($LASTEXITCODE -ne 0) { $script:blocked++ }
}

# This machine's fleet-paths answer in ~/.fleet (FLEET_HOME redirects it): fleet.toml plus the
# config, venv and root junctions, for fleet code and agent text to read instead of a spelled-out
# path. Written only while this tree owns the folder (see Get-FleetHomeVerdict); the junctions
# are not in the link manifest, fleet.toml's config_home is their ownership record.
function Install-FleetHome {
    $verdict = Get-FleetHomeVerdict $FleetHome $RepoRoot 'fleet-config'
    if (-not $verdict.Write) {
        Write-Host "BLOCKED $FleetHome (fleet paths left untouched: $($verdict.Why))" -ForegroundColor Yellow
        $script:blocked++
        return
    }
    if ($verdict.Why) { Write-Host "NOTE    fleet paths $($verdict.Why)" -ForegroundColor Cyan }
    $rootPath = if ($FleetRoot) { (Resolve-Path -LiteralPath $FleetRoot).Path } else { Split-Path -Parent $RepoRoot }
    $tomlPath = Join-Path $FleetHome 'fleet.toml'
    New-Item -ItemType Directory -Force -Path $FleetHome | Out-Null

    # An unchanged answer keeps its bytes, so a re-run is a no-op rather than a new written_at.
    $writtenAt = $null
    if ($verdict.Owned) {
        $old = [System.IO.File]::ReadAllText($tomlPath)
        if ((Get-TomlStringValue $old 'config_kind') -eq 'fleet-config' -and
            (Get-TomlStringValue $old 'fleet_root') -and (Test-SamePath (Get-TomlStringValue $old 'fleet_root') $rootPath)) {
            $writtenAt = Get-TomlStringValue $old 'written_at'
        }
    }
    if ($writtenAt) {
        Write-Host "OK      $tomlPath (already current)" -ForegroundColor Green
    } else {
        $writtenAt = (Get-Date).ToUniversalTime().ToString("yyyy-MM-dd'T'HH:mm:ss'Z'", [Globalization.CultureInfo]::InvariantCulture)
        $toml = @(
            '# Written by fleet-config install.ps1; re-run it after moving the checkout.',
            'version = 1',
            'config_kind = "fleet-config"',
            ('config_home = ' + (ConvertTo-TomlString $RepoRoot)),
            ('fleet_root = ' + (ConvertTo-TomlString $rootPath)),
            'written_by = "fleet-config install.ps1"',
            ('written_at = ' + (ConvertTo-TomlString $writtenAt))
        ) -join "`n"
        # WriteAllText writes BOM-less UTF-8, which every reader of the file accepts.
        [System.IO.File]::WriteAllText($tomlPath, $toml + "`n")
        Write-Host "WROTE   $tomlPath (fleet paths, fleet-config)" -ForegroundColor Cyan
    }
    $results = @(
        (Set-FleetLink $FleetHome 'config' $RepoRoot 'this checkout'),
        (Set-FleetLink $FleetHome 'venv' (Join-Path $RepoRoot '.venv') 'create the venv, then re-run install.ps1'),
        (Set-FleetLink $FleetHome 'root' $rootPath 'pass -FleetRoot <folder holding the repos>')
    )
    $script:blocked += @($results | Where-Object { $_ -eq 'blocked' }).Count
}

# Self-elevation pre-pass: file symlinks require admin (or Developer Mode) on Windows.
# Junctions and hardlinks do not. So we only relaunch under UAC if there is real
# symlink work pending. Reinstalls that find the symlinks already in place stay UAC-free.
function Test-IsElevated {
    $id = [Security.Principal.WindowsIdentity]::GetCurrent()
    (New-Object Security.Principal.WindowsPrincipal $id).IsInRole(
        [Security.Principal.WindowsBuiltinRole]::Administrator
    )
}

$needsElevation = $false
foreach ($item in $Items) {
    if ($item.kind -ne 'symlink') { continue }
    $sourceAbs = Join-Path $RepoRoot          $item.source
    $targetAbs = Join-Path (Get-BaseHome $item.base) $item.target
    if (-not (Test-Path $sourceAbs)) { continue }
    if (-not (Test-Path $targetAbs)) { $needsElevation = $true; break }
    $existing = Get-Item $targetAbs -Force
    if ($existing.LinkType -ne 'SymbolicLink') { $needsElevation = $true; break }
    $linkTarget = $existing.Target
    $linkTargetStr = if ($linkTarget -is [array]) { $linkTarget[0] } else { $linkTarget }
    $resolved = (Resolve-Path $linkTargetStr -ErrorAction SilentlyContinue).Path
    if ($resolved -ne (Resolve-Path $sourceAbs).Path) { $needsElevation = $true; break }
}

if ($needsElevation -and -not (Test-IsElevated)) {
    # The elevated copy starts from the registry environment, so a redirected home would be dropped
    # and it would write the real one. Refuse rather than fall back to it.
    if ($HomeRoot) {
        throw "-HomeRoot refuses to elevate: the elevated copy would not see the scratch home. Symlinks are needed here, so run this from an already-elevated shell or leave the symlink sources out of the scratch checkout."
    }
    if (Test-ProcessOnlyFleetHome) {
        throw "FLEET_HOME is set for this process only and an elevated copy would not see it, so it would write the real ~/.fleet. Set it for the user, or run this from an already-elevated shell."
    }
    Write-Host "Symlink creation requires admin (cross-volume file linking). Requesting UAC..." -ForegroundColor Yellow
    $psExe   = 'C:/Windows/System32/WindowsPowerShell/v1.0/powershell.exe'
    $psArgs  = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $PSCommandPath)
    # The parent exits on the child's exit code below, so it never reaches its
    # own Invoke-*Verification calls at the end of the script. Any switch not
    # forwarded here silently no-ops on exactly the machines that need the UAC
    # prompt -- a fresh install -- reporting a successful install for a
    # verification that never ran.
    if ($ConfigureCodexStatusline) { $psArgs += '-ConfigureCodexStatusline' }
    if ($ConfigureGrokStatusline) { $psArgs += '-ConfigureGrokStatusline' }
    if ($ConfigureAgyStatusline) { $psArgs += '-ConfigureAgyStatusline' }
    if ($ConfigureCodexModelPolicy) { $psArgs += '-ConfigureCodexModelPolicy' }
    if ($ConfigureSessionRetention) { $psArgs += '-ConfigureSessionRetention' }
    if ($VerifyCodexSandbox) { $psArgs += '-VerifyCodexSandbox' }
    if ($VerifyGrokCompat)   { $psArgs += '-VerifyGrokCompat' }
    # A string parameter is dropped as silently as a switch, and would change fleet.toml's fleet_root.
    if ($FleetRoot)          { $psArgs += '-FleetRoot', "`"$FleetRoot`"" }
    $proc   = Start-Process -FilePath $psExe -ArgumentList $psArgs -Verb RunAs -WindowStyle Hidden -Wait -PassThru
    exit $proc.ExitCode
}

# Load (or initialize) manifest
$manifest = @{}
if (Test-Path $ManifestPath) {
    try {
        $raw = Get-Content $ManifestPath -Raw -ErrorAction Stop
        if ($raw.Trim()) {
            $loaded = $raw | ConvertFrom-Json -ErrorAction Stop
            $loaded.PSObject.Properties | ForEach-Object { $manifest[$_.Name] = $_.Value }
        }
    } catch {
        throw "Existing manifest at $ManifestPath is unreadable; preserve it and repair ownership before installing."
    }
}

$created  = 0
$skipped  = 0
$blocked  = 0

foreach ($item in $Items) {
    $sourceAbs   = Join-Path $RepoRoot               $item.source
    $targetAbs   = Join-Path (Get-BaseHome $item.base) $item.target
    $manifestKey = Get-ManifestKey $item

    if (-not (Test-Path $sourceAbs)) {
        Write-Warning "Source missing, skipping: $sourceAbs"
        continue
    }

    # Get-Item, not Test-Path: Test-Path follows the link, so a link whose source
    # folder moved reads as absent and New-Item then fails on the dangling entry.
    $existing = Get-Item -LiteralPath $targetAbs -Force -ErrorAction SilentlyContinue
    if ($existing) {
        if ($existing.LinkType -in @('Junction', 'SymbolicLink', 'HardLink')) {
            $linkTargetStr = Get-LinkSource $existing
            $sourceFull    = (Resolve-Path $sourceAbs).Path

            if ($linkTargetStr -and ((Resolve-Path $linkTargetStr -ErrorAction SilentlyContinue).Path -eq $sourceFull)) {
                Write-Host "OK      $targetAbs (already linked to repo)" -ForegroundColor Green
                # A matching user-created link is usable, but is not ours to uninstall.
                $skipped++
                continue
            } elseif (Test-OwnedLink $manifestKey $existing) {
                # This installer made the link and its source moved inside the repo.
                Remove-LinkOnly $existing
                Write-Host "REPOINT $targetAbs (was $linkTargetStr)" -ForegroundColor Cyan
            } else {
                Write-Host "BLOCKED $targetAbs (linked to a different target: $linkTargetStr)" -ForegroundColor Yellow
                $blocked++
                continue
            }
        } else {
            Write-Host "BLOCKED $targetAbs (real directory/file exists)" -ForegroundColor Yellow
            Write-Host "        Rename or move it, then re-run install.ps1." -ForegroundColor Yellow
            $blocked++
            continue
        }
    }

    switch ($item.kind) {
        'junction' {
            New-Item -ItemType Junction -Path $targetAbs -Target $sourceAbs | Out-Null
            Write-Host "LINKED  $targetAbs  ->  $sourceAbs  (junction)" -ForegroundColor Cyan
        }
        'symlink' {
            New-Item -ItemType SymbolicLink -Path $targetAbs -Target $sourceAbs | Out-Null
            Write-Host "LINKED  $targetAbs  ->  $sourceAbs  (symlink)" -ForegroundColor Cyan
        }
        default {
            throw "Unknown link kind: $($item.kind)"
        }
    }

    $manifest[$manifestKey] = @{ kind = $item.kind; source = $sourceAbs; target = $targetAbs; installed_at = (Get-Date -Format 'o') }
    $created++
}

foreach ($item in $RetiredItems) {
    $targetAbs   = Join-Path (Get-BaseHome $item.base) $item.target
    $manifestKey = Get-ManifestKey $item
    if (-not $manifest.ContainsKey($manifestKey)) { continue }
    $existing = Get-Item -LiteralPath $targetAbs -Force -ErrorAction SilentlyContinue
    if (-not $existing) {
        $manifest.Remove($manifestKey)
        continue
    }
    if ($existing.LinkType -in @('Junction', 'SymbolicLink', 'HardLink') -and (Test-OwnedLink $manifestKey $existing)) {
        Remove-LinkOnly $existing
        $manifest.Remove($manifestKey)
        Write-Host "RETIRED $targetAbs (surface no longer shipped)" -ForegroundColor Cyan
    } else {
        Write-Host "BLOCKED $targetAbs (retired link no longer points where install.ps1 put it; remove it by hand)" -ForegroundColor Yellow
        $blocked++
    }
}

# Persist manifest
$manifest | ConvertTo-Json -Depth 5 | Set-Content -Path $ManifestPath -Encoding UTF8

Write-Host ""
Install-FleetHome
Install-OtelProjectProfileHook
Install-AgyPlugins
Install-AgyRules
Install-CopilotContextFilterHook
Install-CopilotDefaultModel
Install-CopilotSubagentModels

# The fleet registry is machine-local and gitignored; a fresh clone starts from
# the tracked template. An existing file is never overwritten.
$ProjectsToml = Join-Path $RepoRoot 'hooks/projects.toml'
if (-not (Test-Path -LiteralPath $ProjectsToml)) {
    Copy-Item -LiteralPath "$ProjectsToml.example" -Destination $ProjectsToml
    Write-Host "Seeded hooks/projects.toml from hooks/projects.toml.example"
}

# The same scoped manifest/reconcile engine backs install, diagnosis and teardown.
& (Join-Path $RepoRoot '.venv/Scripts/python.exe') (Join-Path $RepoRoot 'skills/_lib/scoped_discovery.py') install --registered
$discoveryExit = $LASTEXITCODE

if ($ConfigureCodexStatusline) {
    & (Join-Path $RepoRoot '.venv/Scripts/python.exe') (Join-Path $RepoRoot 'codex_statusline.py') --apply --config (Join-Path $CodexHome 'config.toml')
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}
if ($ConfigureGrokStatusline) {
    # Adds a command-type [ui.status_line] only when ~/.grok/config.toml has none.
    & (Join-Path $RepoRoot '.venv/Scripts/python.exe') (Join-Path $RepoRoot 'grok_statusline.py') --apply
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}
# agy_statusline.py --check always reports whether agy's statusLine row (which also
# writes the per-session context snapshot) is set; the switch is what applies it.
if ($ConfigureAgyStatusline) {
    # Adds a command-type statusLine only when agy's settings.json has none.
    & (Join-Path $RepoRoot '.venv/Scripts/python.exe') (Join-Path $RepoRoot 'agy_statusline.py') --apply
} else {
    & (Join-Path $RepoRoot '.venv/Scripts/python.exe') (Join-Path $RepoRoot 'agy_statusline.py') --check
}
# A broken settings.json only fails the install when the switch asked to change it.
if ($ConfigureAgyStatusline -and $LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
if ($ConfigureCodexModelPolicy) {
    & (Join-Path $RepoRoot '.venv/Scripts/python.exe') (Join-Path $RepoRoot 'codex_model_policy.py') --apply `
        --config (Join-Path $CodexHome 'config.toml') `
        --policy-root (Join-Path $RepoRoot 'hooks\agents\codex')
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}
if ($ConfigureSessionRetention) {
    & (Join-Path $RepoRoot '.venv/Scripts/python.exe') (Join-Path $RepoRoot 'session_retention.py') --apply `
        --claude-settings (Join-Path $ClaudeHome 'settings.json') `
        --codex-config (Join-Path $CodexHome 'config.toml')
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}

Write-Host ""
Write-Host "Done. created=$created skipped=$skipped blocked=$blocked" -ForegroundColor Cyan
Write-Host "Manifest: $ManifestPath"
if ($VerifyCodexSandbox) {
    Invoke-CodexSandboxVerification
}
if ($VerifyGrokCompat) {
    Invoke-GrokCompatVerification
}
Write-Host ""
Write-Host "Next step: merge the 'hooks' block from settings.template.json into ~/.claude/settings.json,"
Write-Host "then restart Claude Code so the new hooks load."
if ($ConfigureCodexStatusline) {
    Write-Host "Open a fresh Codex terminal to load the updated native footer."
}
if ($ConfigureGrokStatusline) {
    Write-Host "Start a new Grok session to load the status line; Grok reads it at startup."
}
if ($ConfigureAgyStatusline) {
    Write-Host "Start a new agy session to load the status line; agy reads it at startup."
}
if ($ConfigureCodexModelPolicy) {
    Write-Host "Open a fresh Codex terminal to load the managed model policy."
}
if ($ConfigureSessionRetention) {
    Write-Host "Open fresh Claude Code and Codex sessions to load the retention settings."
}
if ($discoveryExit -ne 0 -or $blocked -gt 0) { exit 1 }
