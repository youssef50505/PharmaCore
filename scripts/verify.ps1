<#
.SYNOPSIS
  PharmaCore ERP - Windows PowerShell Software Factory verification gates.

.DESCRIPTION
  Windows counterpart to scripts/verify.sh (compatible with Windows PowerShell 5.1
  and PowerShell 7+). Runs all 4 Software Factory quality gates with per-gate logs,
  timing, and a final PASS/FAIL summary table:

    Gate 1 - Backend lint:   ruff check backend
    Gate 2 - Backend tests:  parallel pytest runner (one process per backend/tests/test_*.py)
                             + optional PostgreSQL full suite when $env:PHARMACORE_TEST_PG is set
    Gate 3 - Frontend:       npx.cmd tsc --noEmit, npx.cmd vitest run,
                             npm.cmd run build, node scripts/check-bundle-budget.mjs
    Gate 4 - Desktop:        npm.cmd run build, npm.cmd test

  Exits 0 only when every executed gate passes; exits 1 if any gate fails.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\scripts\verify.ps1
.EXAMPLE
  .\scripts\verify.ps1 -MaxJobs 6
.EXAMPLE
  .\scripts\verify.ps1 -SkipDesktop
#>
[CmdletBinding()]
param(
    [switch]$SkipBackend,
    [switch]$SkipFrontend,
    [switch]$SkipDesktop,
    [int]$MaxJobs = 0,
    [string]$PythonPath = ""
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$RepoRoot = Split-Path -Parent $PSScriptRoot
$BackendDir = Join-Path $RepoRoot "backend"
$FrontendDir = Join-Path $RepoRoot "frontend"
$DesktopDir = Join-Path $RepoRoot "desktop"

$Timestamp = Get-Date -Format "yyyyMMdd-HHmmss"
$LogDir = Join-Path $env:TEMP ("pharmacore-verify-" + $Timestamp)
$PytestLogDir = Join-Path $LogDir "pytest"
New-Item -ItemType Directory -Path $PytestLogDir -Force | Out-Null

if ($MaxJobs -le 0) {
    $cpuCount = [Environment]::ProcessorCount
    $MaxJobs = [Math]::Min(6, [Math]::Max(2, $cpuCount))
}

$TotalTimer = [System.Diagnostics.Stopwatch]::StartNew()
$Results = New-Object System.Collections.Generic.List[PSObject]
$AnyFailed = $false

function Resolve-PythonExe {
    param([string]$OverridePath)
    if ($OverridePath -and (Test-Path $OverridePath)) {
        return (Resolve-Path $OverridePath).Path
    }
    $venvPy = Join-Path $BackendDir ".venv\Scripts\python.exe"
    if (Test-Path $venvPy) {
        return $venvPy
    }
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if ($cmd) {
        return $cmd.Source
    }
    return ""
}

function Resolve-RuffCommand {
    param([string]$PyExe)
    $venvRuff = Join-Path $BackendDir ".venv\Scripts\ruff.exe"
    if (Test-Path $venvRuff) {
        return @{ FilePath = $venvRuff; BaseArgs = @() }
    }
    $cmd = Get-Command ruff -ErrorAction SilentlyContinue
    if ($cmd) {
        return @{ FilePath = $cmd.Source; BaseArgs = @() }
    }
    if ($PyExe) {
        return @{ FilePath = $PyExe; BaseArgs = @("-m", "ruff") }
    }
    return $null
}

function Merge-ProcessLogs {
    param(
        [string]$OutFile,
        [string]$ErrFile,
        [string]$CombinedFile
    )
    $lines = New-Object System.Collections.Generic.List[string]
    if (Test-Path $OutFile) {
        $outContent = Get-Content -Path $OutFile -ErrorAction SilentlyContinue
        if ($outContent) {
            foreach ($l in $outContent) { $lines.Add([string]$l) }
        }
    }
    if (Test-Path $ErrFile) {
        $errContent = Get-Content -Path $ErrFile -ErrorAction SilentlyContinue
        if ($errContent) {
            if ($lines.Count -gt 0) { $lines.Add("--- stderr ---") }
            foreach ($l in $errContent) { $lines.Add([string]$l) }
        }
    }
    Set-Content -Path $CombinedFile -Value $lines -Encoding UTF8
    Remove-Item -Path $OutFile, $ErrFile -Force -ErrorAction SilentlyContinue
}

function Invoke-LoggedProcess {
    param(
        [string]$FilePath,
        [string[]]$ArgumentList,
        [string]$WorkingDirectory,
        [string]$LogFile
    )
    $outTmp = $LogFile + ".out"
    $errTmp = $LogFile + ".err"

    $startParams = @{
        FilePath               = $FilePath
        WorkingDirectory       = $WorkingDirectory
        NoNewWindow            = $true
        PassThru               = $true
        RedirectStandardOutput = $outTmp
        RedirectStandardError  = $errTmp
    }
    if ($ArgumentList -and $ArgumentList.Count -gt 0) {
        $startParams["ArgumentList"] = $ArgumentList
    }

    $proc = Start-Process @startParams
    # Cache Handle immediately so Process.ExitCode is reliably populated in Windows PowerShell 5.1
    $null = $proc.Handle
    $proc.WaitForExit()
    $exitCode = $proc.ExitCode
    $proc.Dispose()

    Merge-ProcessLogs -OutFile $outTmp -ErrFile $errTmp -CombinedFile $LogFile
    return $exitCode
}

function Invoke-CmdLogged {
    param(
        [string]$CommandLine,
        [string]$WorkingDirectory,
        [string]$LogFile
    )
    return Invoke-LoggedProcess `
        -FilePath "cmd.exe" `
        -ArgumentList @("/d", "/c", $CommandLine) `
        -WorkingDirectory $WorkingDirectory `
        -LogFile $LogFile
}

function Add-GateResult {
    param(
        [string]$Name,
        [string]$Status,
        [double]$Seconds,
        [string]$Detail,
        [string]$LogFile
    )
    $Results.Add([PSCustomObject]@{
        Gate     = $Name
        Status   = $Status
        Duration = ("{0:N1}s" -f $Seconds)
        Detail   = $Detail
        Log      = $LogFile
    })
}

function Write-GateFailureTail {
    param([string]$LogFile)
    if (Test-Path $LogFile) {
        $tail = Get-Content -Path $LogFile -Tail 15 -ErrorAction SilentlyContinue
        foreach ($line in $tail) {
            Write-Host ("        " + $line) -ForegroundColor DarkGray
        }
    }
}

function Run-Gate {
    param(
        [string]$Name,
        [string]$LogName,
        [scriptblock]$Action
    )
    $logFile = Join-Path $LogDir $LogName
    Write-Host ("==> {0}" -f $Name) -ForegroundColor Cyan
    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    $exitCode = 1
    $detail = ""
    try {
        $res = & $Action $logFile
        if ($res -is [hashtable]) {
            $exitCode = [int]$res.ExitCode
            if ($res.ContainsKey("Detail")) { $detail = [string]$res.Detail }
        } else {
            $exitCode = [int]$res
        }
    } catch {
        $detail = $_.Exception.Message
        Set-Content -Path $logFile -Value ("ERROR: " + $detail) -Encoding UTF8
        $exitCode = 1
    }
    $sw.Stop()

    if ($exitCode -eq 0) {
        $suffix = ""
        if ($detail) { $suffix = " - " + $detail }
        Write-Host ("    [PASS] ({0:N1}s){1}" -f $sw.Elapsed.TotalSeconds, $suffix) -ForegroundColor Green
        Add-GateResult -Name $Name -Status "PASS" -Seconds $sw.Elapsed.TotalSeconds -Detail $detail -LogFile $logFile
    } else {
        $script:AnyFailed = $true
        $suffix = ""
        if ($detail) { $suffix = " - " + $detail }
        Write-Host ("    [FAIL] ({0:N1}s){1}  log: {2}" -f $sw.Elapsed.TotalSeconds, $suffix, $logFile) -ForegroundColor Red
        Write-GateFailureTail -LogFile $logFile
        Add-GateResult -Name $Name -Status "FAIL" -Seconds $sw.Elapsed.TotalSeconds -Detail $detail -LogFile $logFile
    }
}

function Skip-Gate {
    param(
        [string]$Name,
        [string]$Reason
    )
    Write-Host ("==> {0}" -f $Name) -ForegroundColor Cyan
    Write-Host ("    [SKIP] ({0})" -f $Reason) -ForegroundColor Yellow
    Add-GateResult -Name $Name -Status "SKIP" -Seconds 0.0 -Detail $Reason -LogFile ""
}

function Invoke-ParallelPytest {
    param(
        [string]$PyExe,
        [string]$AggregateLog
    )
    $testsDir = Join-Path $BackendDir "tests"
    $testFiles = @(Get-ChildItem -Path $testsDir -Filter "test_*.py" -File | Sort-Object Name)
    if ($testFiles.Count -eq 0) {
        Set-Content -Path $AggregateLog -Value "No backend/tests/test_*.py files found." -Encoding UTF8
        return @{ ExitCode = 1; Detail = "0 test files found" }
    }

    $queue = New-Object "System.Collections.Generic.Queue[System.IO.FileInfo]"
    foreach ($tf in $testFiles) { $queue.Enqueue($tf) }

    $running = New-Object System.Collections.ArrayList
    $failedFiles = New-Object System.Collections.Generic.List[string]
    $passedCount = 0
    $completedCount = 0
    $passLines = New-Object System.Collections.Generic.List[string]
    $failLines = New-Object System.Collections.Generic.List[string]

    while ($queue.Count -gt 0 -or $running.Count -gt 0) {
        while ($running.Count -lt $MaxJobs -and $queue.Count -gt 0) {
            $tf = $queue.Dequeue()
            $outFile = Join-Path $PytestLogDir ($tf.BaseName + ".out.log")
            $errFile = Join-Path $PytestLogDir ($tf.BaseName + ".err.log")
            $proc = Start-Process `
                -FilePath $PyExe `
                -ArgumentList @("-m", "pytest", ("tests/" + $tf.Name), "-q") `
                -WorkingDirectory $BackendDir `
                -NoNewWindow `
                -PassThru `
                -RedirectStandardOutput $outFile `
                -RedirectStandardError $errFile
            # Cache Handle immediately for reliable ExitCode in Windows PowerShell 5.1
            $null = $proc.Handle
            $null = $running.Add([PSCustomObject]@{
                Name    = $tf.Name
                Process = $proc
                OutFile = $outFile
                ErrFile = $errFile
            })
        }

        $completedAny = $false
        for ($i = $running.Count - 1; $i -ge 0; $i--) {
            $item = $running[$i]
            if ($item.Process.HasExited) {
                $completedAny = $true
                $item.Process.WaitForExit()
                $code = $item.Process.ExitCode
                $item.Process.Dispose()

                $combinedFile = Join-Path $PytestLogDir ($item.Name + ".log")
                Merge-ProcessLogs -OutFile $item.OutFile -ErrFile $item.ErrFile -CombinedFile $combinedFile

                $completedCount++
                if ($code -eq 0) {
                    $passedCount++
                    $passLines.Add(("PASS  tests/{0}" -f $item.Name))
                } else {
                    $failedFiles.Add($item.Name)
                    $failLines.Add(("FAIL  tests/{0} (exit {1})" -f $item.Name, $code))
                    $failTail = Get-Content -Path $combinedFile -Tail 6 -ErrorAction SilentlyContinue
                    foreach ($fl in $failTail) {
                        $failLines.Add(("      " + $fl))
                    }
                }
                if (($completedCount % 25) -eq 0 -and $completedCount -lt $testFiles.Count) {
                    Write-Host ("    ... {0}/{1} pytest files finished ({2} failed)" -f $completedCount, $testFiles.Count, $failedFiles.Count) -ForegroundColor DarkGray
                }
                $running.RemoveAt($i)
            }
        }

        if (-not $completedAny) {
            Start-Sleep -Milliseconds 100
        }
    }

    $summaryLines = New-Object System.Collections.Generic.List[string]
    $summaryLines.Add(("Ran {0} pytest files with up to {1} parallel workers ({2} passed, {3} failed)." -f $testFiles.Count, $MaxJobs, $passedCount, $failedFiles.Count))
    foreach ($pl in $passLines) { $summaryLines.Add($pl) }
    if ($failLines.Count -gt 0) {
        $summaryLines.Add("--- FAILURES ---")
        foreach ($fl in $failLines) { $summaryLines.Add($fl) }
    }

    Set-Content -Path $AggregateLog -Value $summaryLines -Encoding UTF8
    $detail = "{0}/{1} files passed (workers={2})" -f $passedCount, $testFiles.Count, $MaxJobs
    if ($failedFiles.Count -gt 0) {
        $detail = "{0} failed: {1}" -f $failedFiles.Count, ($failedFiles -join ", ")
        return @{ ExitCode = 1; Detail = $detail }
    }
    return @{ ExitCode = 0; Detail = $detail }
}

Write-Host "============================================================" -ForegroundColor White
Write-Host "  PharmaCore ERP - Software Factory Verification Gates" -ForegroundColor White
Write-Host ("  Repo:    {0}" -f $RepoRoot) -ForegroundColor DarkGray
Write-Host ("  Logs:    {0}" -f $LogDir) -ForegroundColor DarkGray
Write-Host ("  Workers: {0} parallel pytest processes" -f $MaxJobs) -ForegroundColor DarkGray
Write-Host "============================================================" -ForegroundColor White
Write-Host ""

# ==============================================================================
# Gate 1 & 2: Backend (ruff check + parallel pytest)
# ==============================================================================
if ($SkipBackend) {
    Skip-Gate -Name "1. Backend: ruff check backend" -Reason "-SkipBackend specified"
    Skip-Gate -Name "2. Backend: parallel pytest (SQLite)" -Reason "-SkipBackend specified"
} else {
    $PythonExe = Resolve-PythonExe -OverridePath $PythonPath
    if (-not $PythonExe) {
        Run-Gate -Name "1. Backend: ruff check backend" -LogName "backend-ruff.log" -Action {
            param($log)
            Set-Content -Path $log -Value "Python executable not found. Create backend\.venv or install Python 3.12." -Encoding UTF8
            return @{ ExitCode = 1; Detail = "python not found" }
        }
        Run-Gate -Name "2. Backend: parallel pytest (SQLite)" -LogName "backend-pytest.log" -Action {
            param($log)
            Set-Content -Path $log -Value "Python executable not found. Create backend\.venv or install Python 3.12." -Encoding UTF8
            return @{ ExitCode = 1; Detail = "python not found" }
        }
    } else {
        $RuffCmd = Resolve-RuffCommand -PyExe $PythonExe
        Run-Gate -Name "1. Backend: ruff check backend" -LogName "backend-ruff.log" -Action {
            param($log)
            if (-not $RuffCmd) {
                Set-Content -Path $log -Value "ruff not found. Install with: pip install ruff==0.17.6" -Encoding UTF8
                return @{ ExitCode = 1; Detail = "ruff not installed" }
            }
            $argsList = @()
            foreach ($a in $RuffCmd.BaseArgs) { $argsList += $a }
            $argsList += @("check", "backend")
            $rc = Invoke-LoggedProcess -FilePath $RuffCmd.FilePath -ArgumentList $argsList -WorkingDirectory $RepoRoot -LogFile $log
            return @{ ExitCode = $rc; Detail = "" }
        }

        Run-Gate -Name "2. Backend: parallel pytest (SQLite)" -LogName "backend-pytest.log" -Action {
            param($log)
            return Invoke-ParallelPytest -PyExe $PythonExe -AggregateLog $log
        }

        if ($env:PHARMACORE_TEST_PG) {
            Run-Gate -Name "2b. Backend: pytest (PostgreSQL)" -LogName "backend-pytest-pg.log" -Action {
                param($log)
                $rc = Invoke-LoggedProcess `
                    -FilePath $PythonExe `
                    -ArgumentList @("-m", "pytest", "tests", "-q") `
                    -WorkingDirectory $BackendDir `
                    -LogFile $log
                return @{ ExitCode = $rc; Detail = "PHARMACORE_TEST_PG" }
            }
        } else {
            Skip-Gate -Name "2b. Backend: pytest (PostgreSQL)" -Reason "set `$env:PHARMACORE_TEST_PG to enable"
        }
    }
}

# ==============================================================================
# Gate 3: Frontend (tsc, vitest, vite build, 400 KB bundle budget)
# ==============================================================================
if ($SkipFrontend) {
    Skip-Gate -Name "3a. Frontend: tsc --noEmit" -Reason "-SkipFrontend specified"
    Skip-Gate -Name "3b. Frontend: vitest run" -Reason "-SkipFrontend specified"
    Skip-Gate -Name "3c. Frontend: vite build" -Reason "-SkipFrontend specified"
    Skip-Gate -Name "3d. Frontend: bundle budget (<= 400 KB)" -Reason "-SkipFrontend specified"
} else {
    Run-Gate -Name "3a. Frontend: tsc --noEmit" -LogName "frontend-tsc.log" -Action {
        param($log)
        $rc = Invoke-CmdLogged -CommandLine "npx.cmd tsc --noEmit" -WorkingDirectory $FrontendDir -LogFile $log
        return @{ ExitCode = $rc; Detail = "" }
    }

    Run-Gate -Name "3b. Frontend: vitest run" -LogName "frontend-vitest.log" -Action {
        param($log)
        $rc = Invoke-CmdLogged -CommandLine "npx.cmd vitest run" -WorkingDirectory $FrontendDir -LogFile $log
        return @{ ExitCode = $rc; Detail = "" }
    }

    Run-Gate -Name "3c. Frontend: vite build" -LogName "frontend-build.log" -Action {
        param($log)
        $rc = Invoke-CmdLogged -CommandLine "npm.cmd run build" -WorkingDirectory $FrontendDir -LogFile $log
        return @{ ExitCode = $rc; Detail = "" }
    }

    Run-Gate -Name "3d. Frontend: bundle budget (<= 400 KB)" -LogName "frontend-budget.log" -Action {
        param($log)
        $rc = Invoke-LoggedProcess `
            -FilePath "node" `
            -ArgumentList @("scripts/check-bundle-budget.mjs") `
            -WorkingDirectory $RepoRoot `
            -LogFile $log
        $summaryLine = ""
        if (Test-Path $log) {
            $summaryLine = (Get-Content -Path $log -Tail 1 -ErrorAction SilentlyContinue)
        }
        return @{ ExitCode = $rc; Detail = [string]$summaryLine }
    }
}

# ==============================================================================
# Gate 4: Desktop (tsc build + vitest unit tests)
# ==============================================================================
if ($SkipDesktop) {
    Skip-Gate -Name "4a. Desktop: npm run build" -Reason "-SkipDesktop specified"
    Skip-Gate -Name "4b. Desktop: npm test" -Reason "-SkipDesktop specified"
} else {
    Run-Gate -Name "4a. Desktop: npm run build" -LogName "desktop-build.log" -Action {
        param($log)
        $rc = Invoke-CmdLogged -CommandLine "npm.cmd run build" -WorkingDirectory $DesktopDir -LogFile $log
        return @{ ExitCode = $rc; Detail = "" }
    }

    Run-Gate -Name "4b. Desktop: npm test" -LogName "desktop-test.log" -Action {
        param($log)
        $rc = Invoke-CmdLogged -CommandLine "npm.cmd test" -WorkingDirectory $DesktopDir -LogFile $log
        return @{ ExitCode = $rc; Detail = "" }
    }
}

# ==============================================================================
# Summary Table
# ==============================================================================
$TotalTimer.Stop()
Write-Host ""
Write-Host "===================== VERIFY SUMMARY =======================" -ForegroundColor White
Write-Host ("{0,-42} {1,-8} {2,8}  {3}" -f "Gate", "Status", "Time", "Detail") -ForegroundColor White
Write-Host ("{0,-42} {1,-8} {2,8}  {3}" -f ("-" * 42), ("-" * 8), ("-" * 8), ("-" * 24)) -ForegroundColor DarkGray

foreach ($r in $Results) {
    $color = "White"
    if ($r.Status -eq "PASS") { $color = "Green" }
    elseif ($r.Status -eq "FAIL") { $color = "Red" }
    elseif ($r.Status -eq "SKIP") { $color = "Yellow" }
    Write-Host ("{0,-42} {1,-8} {2,8}  {3}" -f $r.Gate, $r.Status, $r.Duration, $r.Detail) -ForegroundColor $color
}

Write-Host "============================================================" -ForegroundColor White
Write-Host ("Total time: {0:N1}s  |  Logs: {1}" -f $TotalTimer.Elapsed.TotalSeconds, $LogDir) -ForegroundColor DarkGray

if ($AnyFailed) {
    Write-Host "RESULT: SOME GATES FAILED - inspect logs above." -ForegroundColor Red
    exit 1
}

Write-Host "RESULT: ALL GATES PASSED" -ForegroundColor Green
exit 0
