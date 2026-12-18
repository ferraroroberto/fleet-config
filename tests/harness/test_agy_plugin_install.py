"""Install-AgyPlugins resolves junctions and never reports a failed install as installed.

Lifts the shipped agy plugin helper functions from `install.ps1` into one
Windows PowerShell process and drives them against isolated temporary homes:
failing installs (existing or fresh), single and chained directory junctions,
benign stderr on exit 0, missing output directories, up-to-date no-ops, and
(when `agy` is on PATH) the real CLI installing from a junctioned source.

Run: `.venv/Scripts/python.exe tests/harness/test_agy_plugin_install.py`
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(REPO / "tests" / "_lib"))
# isort: split
from check_harness import CheckHarness

_h = CheckHarness()
check = _h.check

POWERSHELL = "C:/Windows/System32/WindowsPowerShell/v1.0/powershell.exe"

_DRIVER = r"""
param($Repo, $Work, $ResultsFile)
$ErrorActionPreference = 'Stop'

$origPath = $env:PATH
$origProfile = $env:USERPROFILE
$origHome = $env:HOME
$realAgyCmd = Get-Command agy -ErrorAction SilentlyContinue

$ast = [System.Management.Automation.Language.Parser]::ParseFile(
    (Join-Path $Repo 'install.ps1'), [ref]$null, [ref]$null
)
foreach ($fnName in @('Get-LinkSource', 'Get-RealPath', 'Get-RenderedHookText', 'Write-RenderedHookFile', 'Install-AgyPlugins')) {
    $fn = $ast.Find({
        param($n)
        $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq $fnName
    }, $true)
    if ($fn) { Invoke-Expression $fn.Extent.Text }
}

function Write-FakeAgy([string]$Dir, [string]$Body) {
    New-Item -ItemType Directory -Path $Dir -Force | Out-Null
    [IO.File]::WriteAllText((Join-Path $Dir 'agy.cmd'), $Body, [Text.Encoding]::ASCII)
}

function Invoke-Case([string]$Name, [string]$CaseRepo, [string]$CaseHome, [string]$BinDir, [bool]$UseRealAgy) {
    $script:RepoRoot = $CaseRepo
    $script:GeminiConfHome = Join-Path (Join-Path $CaseHome '.gemini') 'config'
    $script:blocked = 0
    $env:USERPROFILE = $CaseHome
    $env:HOME = $CaseHome
    if ($UseRealAgy) {
        $env:PATH = $origPath
    } else {
        $env:PATH = "$BinDir;$env:SystemRoot\System32"
    }
    $ErrorActionPreference = 'Stop'
    $threw = ''
    $lines = @()
    try {
        $lines = @(Install-AgyPlugins 6>&1 | ForEach-Object { $_.ToString() })
    } catch {
        $threw = $_.Exception.Message
    }
    $eapAfter = $ErrorActionPreference.ToString()
    return [ordered]@{
        name      = $Name
        blocked   = $script:blocked
        output    = ($lines -join "`n")
        threw     = $threw
        eap_after = $eapAfter
    }
}

$realRoot = Join-Path $Work 'real_root'
$realRepo = Join-Path $realRoot 'repo'
$pluginSrc = Join-Path $realRepo 'hooks\agents\agy\demo-plugin'
New-Item -ItemType Directory -Path $pluginSrc -Force | Out-Null
[IO.File]::WriteAllText((Join-Path $pluginSrc 'plugin.json'), '{"name":"demo-plugin","version":"1.0.0"}')
[IO.File]::WriteAllText((Join-Path $pluginSrc 'hooks.json'), '{"repo":"{{REPO}}","home":"{{HOME}}"}')

$juncOne = Join-Path $Work 'junc_one'
$juncOuter = Join-Path $Work 'junc_outer'
New-Item -ItemType Junction -Path $juncOne -Target $realRoot | Out-Null
New-Item -ItemType Junction -Path $juncOuter -Target $juncOne | Out-Null

$results = [ordered]@{}
try {
    # 1. Failing install over an already-installed plugin must not report INSTALL or overwrite files.
    $home1 = Join-Path $Work 'home_fail_existing'
    $inst1 = Join-Path $home1 '.gemini\config\plugins\demo-plugin'
    New-Item -ItemType Directory -Path $inst1 -Force | Out-Null
    [IO.File]::WriteAllText((Join-Path $inst1 'plugin.json'), '{"old":true}')
    [IO.File]::WriteAllText((Join-Path $inst1 'hooks.json'), '{"old":true}')
    $bin1 = Join-Path $Work 'bin_fail_existing'
    Write-FakeAgy $bin1 "@echo off`r`necho Error: failed to copy plugin 1>&2`r`nexit /b 1`r`n"
    $r1 = Invoke-Case 'fail_existing' $realRepo $home1 $bin1 $false
    $r1['plugin_json'] = [IO.File]::ReadAllText((Join-Path $inst1 'plugin.json'))
    $r1['hooks_json'] = [IO.File]::ReadAllText((Join-Path $inst1 'hooks.json'))
    $results['fail_existing'] = $r1

    # 2. Failing fresh install must report UNKNOWN and count blocked.
    $home2 = Join-Path $Work 'home_fail_fresh'
    New-Item -ItemType Directory -Path $home2 -Force | Out-Null
    $bin2 = Join-Path $Work 'bin_fail_fresh'
    Write-FakeAgy $bin2 "@echo off`r`necho Error: failed to copy plugin 1>&2`r`nexit /b 1`r`n"
    $r2 = Invoke-Case 'fail_fresh' $realRepo $home2 $bin2 $false
    $r2['installed_exists'] = Test-Path -LiteralPath (Join-Path $home2 '.gemini\config\plugins\demo-plugin')
    $results['fail_fresh'] = $r2

    # 3. Fresh install through a directory junction hands agy the real path while keeping invoking {{REPO}}.
    $home3 = Join-Path $Work 'home_junc_one'
    New-Item -ItemType Directory -Path $home3 -Force | Out-Null
    $bin3 = Join-Path $Work 'bin_junc_one'
    $arg3 = Join-Path $Work 'arg_junc_one.txt'
    $dst3 = Join-Path $home3 '.gemini\config\plugins\demo-plugin'
    Write-FakeAgy $bin3 ("@echo off`r`n" +
        "echo %~3>`"$arg3`"`r`n" +
        "echo %~3 | findstr /i /c:`"junc_one`" >nul && (echo Error: junction path 1>&2 & exit /b 1)`r`n" +
        "mkdir `"$dst3`" 2>nul`r`n" +
        "copy /y `"%~3\*`" `"$dst3\`" >nul`r`n" +
        "exit /b 0`r`n")
    $r3 = Invoke-Case 'junction_fresh' (Join-Path $juncOne 'repo') $home3 $bin3 $false
    $r3['passed_source'] = if (Test-Path $arg3) { ([IO.File]::ReadAllText($arg3)).Trim() } else { '' }
    $r3['expected_real'] = $pluginSrc
    $r3['hooks_json'] = if (Test-Path (Join-Path $dst3 'hooks.json')) { [IO.File]::ReadAllText((Join-Path $dst3 'hooks.json')) } else { '' }
    $r3['expected_repo_fwd'] = (Join-Path $juncOne 'repo') -replace '\\', '/'
    $r3['expected_home_fwd'] = $home3 -replace '\\', '/'
    $results['junction_fresh'] = $r3

    # 4. Chained junctions resolve all the way to the real directory.
    $home4 = Join-Path $Work 'home_junc_outer'
    New-Item -ItemType Directory -Path $home4 -Force | Out-Null
    $bin4 = Join-Path $Work 'bin_junc_outer'
    $arg4 = Join-Path $Work 'arg_junc_outer.txt'
    $dst4 = Join-Path $home4 '.gemini\config\plugins\demo-plugin'
    Write-FakeAgy $bin4 ("@echo off`r`n" +
        "echo %~3>`"$arg4`"`r`n" +
        "echo %~3 | findstr /i /c:`"junc_`" >nul && (echo Error: junction path 1>&2 & exit /b 1)`r`n" +
        "mkdir `"$dst4`" 2>nul`r`n" +
        "copy /y `"%~3\*`" `"$dst4\`" >nul`r`n" +
        "exit /b 0`r`n")
    $r4 = Invoke-Case 'junction_chained' (Join-Path $juncOuter 'repo') $home4 $bin4 $false
    $r4['passed_source'] = if (Test-Path $arg4) { ([IO.File]::ReadAllText($arg4)).Trim() } else { '' }
    $r4['expected_real'] = $pluginSrc
    $results['junction_chained'] = $r4

    # 5. Already up-to-date plugin prints OK and does not invoke agy.
    $bin5 = Join-Path $Work 'bin_no_call'
    $flag5 = Join-Path $Work 'called_5.txt'
    Write-FakeAgy $bin5 ("@echo off`r`necho called>`"$flag5`"`r`nexit /b 9`r`n")
    $r5 = Invoke-Case 'already_fresh' (Join-Path $juncOne 'repo') $home3 $bin5 $false
    $r5['agy_called'] = Test-Path $flag5
    $results['already_fresh'] = $r5

    # 6. Benign stderr with exit 0 still installs cleanly and preserves ErrorActionPreference.
    $home6 = Join-Path $Work 'home_ok_stderr'
    New-Item -ItemType Directory -Path $home6 -Force | Out-Null
    $bin6 = Join-Path $Work 'bin_ok_stderr'
    $dst6 = Join-Path $home6 '.gemini\config\plugins\demo-plugin'
    Write-FakeAgy $bin6 ("@echo off`r`n" +
        "echo notice: replacing plugin 1>&2`r`n" +
        "mkdir `"$dst6`" 2>nul`r`n" +
        "copy /y `"%~3\*`" `"$dst6\`" >nul`r`n" +
        "exit /b 0`r`n")
    $r6 = Invoke-Case 'ok_stderr' $realRepo $home6 $bin6 $false
    $results['ok_stderr'] = $r6

    # 7. Zero exit without creating the installed folder still reports UNKNOWN and counts blocked.
    $home7 = Join-Path $Work 'home_missing_dir'
    New-Item -ItemType Directory -Path $home7 -Force | Out-Null
    $bin7 = Join-Path $Work 'bin_missing_dir'
    Write-FakeAgy $bin7 "@echo off`r`nexit /b 0`r`n"
    $r7 = Invoke-Case 'zero_exit_missing' $realRepo $home7 $bin7 $false
    $results['zero_exit_missing'] = $r7

    # 8. Real agy CLI installing an uninstalled plugin through a directory junction in an isolated home.
    $results['real_agy_present'] = [bool]$realAgyCmd
    if ($realAgyCmd) {
        $liveRealRoot = Join-Path $Work 'live_real'
        $liveRepo = Join-Path $liveRealRoot 'repo'
        $livePlug = Join-Path $liveRepo 'hooks\agents\agy\fleet-conversation-capture'
        New-Item -ItemType Directory -Path $livePlug -Force | Out-Null
        Copy-Item -Path (Join-Path $Repo 'hooks\agents\agy\fleet-conversation-capture\*') -Destination $livePlug
        $liveJunc = Join-Path $Work 'live_junc'
        New-Item -ItemType Junction -Path $liveJunc -Target $liveRealRoot | Out-Null
        try {
            $home8 = Join-Path $Work 'home_real_agy'
            New-Item -ItemType Directory -Path $home8 -Force | Out-Null
            $juncLiveRepo = Join-Path $liveJunc 'repo'
            $r8a = Invoke-Case 'real_agy_first' $juncLiveRepo $home8 '' $true
            $inst8 = Join-Path $home8 '.gemini\config\plugins\fleet-conversation-capture'
            $r8a['installed_exists'] = Test-Path -LiteralPath (Join-Path $inst8 'hooks.json')
            $r8a['hooks_json'] = if ($r8a['installed_exists']) { [IO.File]::ReadAllText((Join-Path $inst8 'hooks.json')) } else { '' }
            $r8a['expected_repo_fwd'] = $juncLiveRepo -replace '\\', '/'
            $r8a['expected_home_fwd'] = $home8 -replace '\\', '/'
            $results['real_agy_first'] = $r8a
            $results['real_agy_second'] = Invoke-Case 'real_agy_second' $juncLiveRepo $home8 '' $true
        } finally {
            if (Test-Path -LiteralPath $liveJunc) { [System.IO.Directory]::Delete($liveJunc, $false) }
        }
    }
} finally {
    $env:PATH = $origPath
    $env:USERPROFILE = $origProfile
    $env:HOME = $origHome
    foreach ($j in @($juncOuter, $juncOne)) {
        if (Test-Path -LiteralPath $j) { [System.IO.Directory]::Delete($j, $false) }
    }
}

$results | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $ResultsFile -Encoding UTF8
"""


def _run_driver() -> dict:
    with tempfile.TemporaryDirectory(prefix="agy-plugin-install-") as tmp:
        work = Path(tmp)
        driver = work / "driver.ps1"
        results_file = work / "results.json"
        driver.write_text(_DRIVER, encoding="utf-8")
        done = subprocess.run(
            [POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(driver),
             str(REPO), str(work), str(results_file)],
            check=False, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        check(done.returncode == 0 and results_file.is_file(),
              f"PowerShell driver finished cleanly (rc={done.returncode}): {(done.stdout + done.stderr)[-400:]}")
        if not results_file.is_file():
            return {}
        return json.loads(results_file.read_text(encoding="utf-8-sig"))


def main() -> None:
    if sys.platform != "win32":
        _h.skip("Install-AgyPlugins uses Windows PowerShell and NTFS junctions")
        _h.report_and_exit("test_agy_plugin_install")
        return

    res = _run_driver()
    if not res:
        _h.report_and_exit("test_agy_plugin_install")
        return

    r1 = res["fail_existing"]
    check(r1["threw"] == "" and r1["blocked"] == 1 and "UNKNOWN" in r1["output"] and "INSTALL" not in r1["output"]
          and "exit 1" in r1["output"] and "failed to copy plugin" in r1["output"],
          f"failing re-install reports UNKNOWN with exit code and detail, not INSTALL: {r1!r}")
    check(r1["plugin_json"] == '{"old":true}' and r1["hooks_json"] == '{"old":true}',
          f"failing re-install leaves existing installed files untouched: {r1!r}")

    r2 = res["fail_fresh"]
    check(r2["threw"] == "" and r2["blocked"] == 1 and "UNKNOWN" in r2["output"] and "INSTALL" not in r2["output"]
          and not r2["installed_exists"],
          f"failing fresh install reports UNKNOWN, counts blocked, and writes nothing: {r2!r}")

    r3 = res["junction_fresh"]
    check(r3["threw"] == "" and r3["blocked"] == 0 and "INSTALL" in r3["output"],
          f"fresh install through a junction succeeds with blocked=0: {r3!r}")
    check(r3["passed_source"].lower() == r3["expected_real"].lower(),
          f"agy receives the junction-free real source path: got={r3['passed_source']!r} want={r3['expected_real']!r}")
    check(r3["expected_repo_fwd"] in r3["hooks_json"] and r3["expected_home_fwd"] in r3["hooks_json"]
          and "{{REPO}}" not in r3["hooks_json"] and "{{HOME}}" not in r3["hooks_json"],
          f"rendered hooks.json keeps the invoking checkout spelling and home: {r3['hooks_json']!r}")

    r4 = res["junction_chained"]
    check(r4["threw"] == "" and r4["blocked"] == 0 and "INSTALL" in r4["output"]
          and r4["passed_source"].lower() == r4["expected_real"].lower(),
          f"chained directory junctions resolve to the real source path: {r4!r}")

    r5 = res["already_fresh"]
    check(r5["threw"] == "" and r5["blocked"] == 0 and "OK" in r5["output"] and not r5["agy_called"],
          f"up-to-date plugin reports OK without invoking agy: {r5!r}")

    r6 = res["ok_stderr"]
    check(r6["threw"] == "" and r6["blocked"] == 0 and "INSTALL" in r6["output"] and r6["eap_after"] == "Stop",
          f"exit-0 install with stderr succeeds and restores ErrorActionPreference: {r6!r}")

    r7 = res["zero_exit_missing"]
    check(r7["threw"] == "" and r7["blocked"] == 1 and "UNKNOWN" in r7["output"] and "INSTALL" not in r7["output"],
          f"exit-0 install leaving no plugin directory reports UNKNOWN and counts blocked: {r7!r}")

    if res.get("real_agy_present"):
        r8a = res["real_agy_first"]
        check(r8a["threw"] == "" and r8a["blocked"] == 0 and "INSTALL" in r8a["output"] and r8a["installed_exists"]
              and r8a["expected_repo_fwd"] in r8a["hooks_json"] and r8a["expected_home_fwd"] in r8a["hooks_json"]
              and "{{REPO}}" not in r8a["hooks_json"],
              f"real agy installs an uninstalled plugin from a junctioned checkout with blocked=0: {r8a!r}")
        r8b = res["real_agy_second"]
        check(r8b["threw"] == "" and r8b["blocked"] == 0 and "OK" in r8b["output"],
              f"second install run after real agy install reports OK and blocked=0: {r8b!r}")

    _h.report_and_exit("test_agy_plugin_install")


if __name__ == "__main__":
    main()
