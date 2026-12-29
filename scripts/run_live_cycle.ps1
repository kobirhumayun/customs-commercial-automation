param(
    [string]$Workflow = "export_lc_sc",
    [ValidateNotNullOrEmpty()][string]$Config,
    [string]$DocumentRootBase = "",
    [string]$LauncherLogRoot = "",
    [string]$RepoRoot = (Split-Path -Parent $PSScriptRoot),
    [switch]$PreviewCommand,
    [switch]$SkipReadiness,
    [switch]$PauseAtEnd
)

$ErrorActionPreference = "Stop"

function Write-Section {
    param([string]$Text)
    Write-Host ""
    Write-Host "=== $Text ===" -ForegroundColor Cyan
    Add-Content -LiteralPath $script:LauncherLogPath -Value ""
    Add-Content -LiteralPath $script:LauncherLogPath -Value "=== $Text ==="
}

. (Join-Path $PSScriptRoot "workflow_result.ps1")

function Write-LauncherLine {
    param(
        [string]$Text,
        [string]$Color = "Gray"
    )
    Write-Host $Text -ForegroundColor $Color
    Add-Content -LiteralPath $script:LauncherLogPath -Value $Text
}

function Normalize-LauncherText {
    param([AllowNull()][object]$Value)
    if ($null -eq $Value) {
        return ""
    }
    return [string]$Value
}

function Format-ProcessArgument {
    param([AllowNull()][string]$Argument)

    $text = Normalize-LauncherText $Argument
    if ($text -eq "") {
        return '""'
    }
    if ($text -notmatch '[\s"]') {
        return $text
    }

    $escaped = $text -replace '(\\*)"', '$1$1\"'
    $escaped = $escaped -replace '(\\+)$', '$1$1'
    return '"' + $escaped + '"'
}

function Get-JsonFromCommandOutput {
    param([AllowNull()][string]$Text)

    $Text = Normalize-LauncherText $Text
    if (-not $Text) {
        throw "Command output did not contain a parseable JSON payload."
    }

    $candidateIndexes = @()
    for ($i = 0; $i -lt $Text.Length; $i++) {
        if ($Text[$i] -eq "{") {
            $candidateIndexes += $i
        }
    }
    [array]::Reverse($candidateIndexes)

    foreach ($jsonStart in $candidateIndexes) {
        $jsonText = $Text.Substring($jsonStart)
        try {
            return $jsonText | ConvertFrom-Json
        }
        catch {
            continue
        }
    }

    throw "Command output did not contain a parseable JSON payload."
}

function Invoke-ProjectJsonCommand {
    param(
        [string[]]$Arguments,
        [switch]$AllowFailure
    )

    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = "uv"
    $psi.Arguments = (($Arguments | ForEach-Object { Format-ProcessArgument $_ }) -join " ")
    $psi.WorkingDirectory = $RepoRoot
    $psi.UseShellExecute = $false
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $psi.CreateNoWindow = $true

    $process = New-Object System.Diagnostics.Process
    $process.StartInfo = $psi
    [void]$process.Start()
    $stdout = $process.StandardOutput.ReadToEnd()
    $stderr = $process.StandardError.ReadToEnd()
    $process.WaitForExit()

    $exitCode = $process.ExitCode
    $outputSegments = @()
    $stdoutText = Normalize-LauncherText $stdout
    $stderrText = Normalize-LauncherText $stderr
    if ($stderrText.Trim()) {
        $outputSegments += $stderrText.Trim()
    }
    if ($stdoutText.Trim()) {
        $outputSegments += $stdoutText.Trim()
    }
    $joinedOutput = Normalize-LauncherText ($outputSegments -join "`n")
    $outputText = $joinedOutput.Trim()

    if ($outputText) {
        Write-Host $outputText
        Add-Content -LiteralPath $script:LauncherLogPath -Value $outputText
    }

    if (-not $AllowFailure -and $exitCode -ne 0) {
        throw "Command failed with exit code $exitCode."
    }

    return [pscustomobject]@{
        ExitCode = $exitCode
        Output = $outputText
        Json = if ($outputText) { Get-JsonFromCommandOutput -Text $outputText } else { $null }
    }
}

function Finish-Script {
    param([int]$ExitCode = 0)
    if ($PauseAtEnd) {
        Write-Host ""
        Read-Host "Press Enter to close"
    }
    exit $ExitCode
}

. (Join-Path $PSScriptRoot "launcher_paths.ps1")
try {
    $paths = Get-LauncherPaths -RepoRoot $RepoRoot -Config $Config -Log $LauncherLogRoot `
        -Workflow $Workflow -Document $DocumentRootBase -Preview:$PreviewCommand
    if ($null -eq $paths) { Finish-Script 1 }
} catch {
    Write-Host "[ERROR] $($_.Exception.Message)" -ForegroundColor Red
    if ($PreviewCommand) { exit 1 }
    Finish-Script 1
}
if ($PreviewCommand) {
    $paths | ConvertTo-Json
    exit 0
}
$Config = $paths.config
$LauncherLogRoot = $paths.launcher_log_root
$timestamp = (Get-Date -Format "yyyyMMdd-HHmmss") + "-" + [guid]::NewGuid().ToString("N")
$documentRoot = $paths.document_root
$isBBDashboardWorkflow = $Workflow -eq "bb_dashboard_verification"
if (-not $isBBDashboardWorkflow) { New-Item -ItemType Directory -Force -Path $documentRoot | Out-Null }
New-Item -ItemType Directory -Force -Path $LauncherLogRoot | Out-Null
$script:LauncherLogPath = Join-Path $LauncherLogRoot ("{0}.{1}.log" -f $Workflow, $timestamp)
New-Item -ItemType File -Path $script:LauncherLogPath | Out-Null

Write-LauncherLine "Workflow: $Workflow" "Cyan"
Write-LauncherLine "Config source: $($paths.config_source)" "Cyan"
Write-LauncherLine "Config: $Config" "Cyan"
if (-not $isBBDashboardWorkflow) { Write-LauncherLine "Document root: $documentRoot" "Cyan" }
Write-LauncherLine "Launcher log: $script:LauncherLogPath" "Cyan"

Push-Location $RepoRoot
try {
    if (-not $SkipReadiness) {
        Write-Section "Live Readiness"
        $readiness = Invoke-ProjectJsonCommand -Arguments @(
            "run", "python", "-m", "project",
            "report-live-readiness", $Workflow,
            "--config", $Config
        )
        if ($readiness.Json.overall_status -ne "ready") {
            Write-Host ""
            Write-LauncherLine "[WARNING] Readiness did not return 'ready'. Stopping before any live mutation." "Yellow"
            Finish-Script 1
        }
    }

    Write-Section "Validate Run"
    $validateArguments = @(
        "run", "python", "-m", "project",
        "validate-run", $Workflow,
        "--config", $Config,
        "--live-erp",
        "--live-workbook",
        "--apply-live-writes"
    )
    if ($isBBDashboardWorkflow) {
        $validateArguments += "--live-dashboard"
    } else {
        $validateArguments += "--live-outlook-snapshot"
        $validateArguments += "--document-root"
        $validateArguments += $documentRoot
    }
    $validate = Invoke-ProjectJsonCommand -Arguments $validateArguments
    $runId = [string]$validate.Json.run_id
    $writePhaseStatus = [string]$validate.Json.write_phase_status
    $hardBlockCount = [int]$validate.Json.summary.hard_block
    $stagedWriteOperationCount = [int]$validate.Json.staged_write_operation_count

    Write-Host ""
    Write-WorkflowResult $validate.Json

    if ($hardBlockCount -gt 0) {
        Write-Section "Failure Explanation"
        $explanation = Invoke-ProjectJsonCommand -Arguments @(
            "run", "python", "-m", "project",
            "explain-run-failure", $Workflow,
            "--config", $Config,
            "--run-id", $runId
        )
    }

    if ($writePhaseStatus -notin @("committed", "not_started")) {
        Write-LauncherLine "[WARNING] Write phase stopped at '$writePhaseStatus'. Stopping before print." "Yellow"
        Write-Host "Explain the exact cause with:" -ForegroundColor Yellow
        Write-Host "uv run python -m project explain-run-failure $Workflow --config `"$Config`" --run-id `"$runId`"" -ForegroundColor Yellow
        Write-Host "Check full status with:" -ForegroundColor Yellow
        Write-Host "uv run python -m project report-run-status $Workflow --config `"$Config`" --run-id `"$runId`"" -ForegroundColor Yellow
        Finish-Script 1
    }

    if ($hardBlockCount -gt 0) {
        Write-LauncherLine "[ERROR] Validation blocked $hardBlockCount item(s). Eligible items can continue." "Red"
        if (-not $isBBDashboardWorkflow) {
            Write-LauncherLine "[INFO] Blocked mails will stay out of downstream print/mail-move handling for this run." "Cyan"
        }
    }

    if ($isBBDashboardWorkflow) {
        Write-Section "Final Status"
        $status = Invoke-ProjectJsonCommand -Arguments @(
            "run", "python", "-m", "project",
            "report-run-status", $Workflow,
            "--config", $Config,
            "--run-id", $runId
        )

        Write-Host ""
        Finish-Script 0
    }

    if ($stagedWriteOperationCount -eq 0) {
        Write-LauncherLine "[INFO] No workbook writes were staged. Skipping print planning and print execution." "Cyan"
        $status = Invoke-ProjectJsonCommand -Arguments @(
            "run", "python", "-m", "project",
            "report-run-status", $Workflow,
            "--config", $Config,
            "--run-id", $runId
        )
        $eligibleMailMoveCount = [int]$status.Json.mail_move_policy_summary.eligible_mail_count

        if ($eligibleMailMoveCount -gt 0) {
            Write-Section "Execute Mail Moves"
            $mailMove = Invoke-ProjectJsonCommand -Arguments @(
                "run", "python", "-m", "project",
                "execute-mail-moves", $Workflow,
                "--config", $Config,
                "--run-id", $runId,
                "--live-outlook"
            )
            Write-WorkflowResult $mailMove.Json

            Write-Section "Final Status"
            $status = Invoke-ProjectJsonCommand -Arguments @(
                "run", "python", "-m", "project",
                "report-run-status", $Workflow,
                "--config", $Config,
                "--run-id", $runId
            )
        } else {
            Write-LauncherLine "[INFO] No mails remain eligible for downstream movement. Skipping mail moves." "Cyan"
            Write-Section "Final Status"
            $status = Invoke-ProjectJsonCommand -Arguments @(
                "run", "python", "-m", "project",
                "report-run-status", $Workflow,
                "--config", $Config,
                "--run-id", $runId
            )
        }

        if (($Workflow -in @("ud_ip_exp", "export_lc_sc")) -and ($hardBlockCount -gt 0)) {
            Write-Section "Generate Diagnostic HTML Report"
            $printAnnotation = Invoke-ProjectJsonCommand -Arguments @(
                "run", "python", "-m", "project",
                "generate-print-annotation-html", $Workflow,
                "--config", $Config,
                "--run-id", $runId,
                "--live-workbook",
                "--open-browser"
            )
            if ($printAnnotation.Json.print_annotation_html_opened -eq $false) { Write-WorkflowResult $printAnnotation.Json }
        }

        Write-Host ""
        Finish-Script 0
    }

    Write-Section "Plan Print"
    $plan = Invoke-ProjectJsonCommand -Arguments @(
        "run", "python", "-m", "project",
        "plan-print", $Workflow,
        "--config", $Config,
        "--run-id", $runId
    )

    if ($Workflow -in @("ud_ip_exp", "export_lc_sc")) {
        Write-Section "Generate Print Annotation"
        $printAnnotation = Invoke-ProjectJsonCommand -Arguments @(
            "run", "python", "-m", "project",
            "generate-print-annotation-html", $Workflow,
            "--config", $Config,
            "--run-id", $runId,
            "--live-workbook"
        )
        if ($printAnnotation.Json.print_annotation_html_opened -eq $false) { Write-WorkflowResult $printAnnotation.Json }
    }

    Write-Section "Execute Print"
    $print = Invoke-ProjectJsonCommand -Arguments @(
        "run", "python", "-m", "project",
        "execute-print", $Workflow,
        "--config", $Config,
        "--run-id", $runId,
        "--live-print"
    )
    Write-WorkflowResult $print.Json
    $printPhaseStatus = [string]$print.Json.print_phase_status

    if ($printPhaseStatus -ne "completed") {
        Write-Host ""
        Write-LauncherLine "[WARNING] Print did not complete cleanly. Mail moves were not attempted." "Yellow"
        Write-Host "Run ID: $runId" -ForegroundColor Yellow
        if ($printPhaseStatus -eq "uncertain_incomplete") {
            Write-Host "If paper already printed, use:" -ForegroundColor Yellow
            Write-Host "uv run python -m project acknowledge-partial-print $Workflow --config `"$Config`" --run-id `"$runId`" --printed-count <N>" -ForegroundColor Yellow
            Write-Host "Then rerun:" -ForegroundColor Yellow
            Write-Host "uv run python -m project execute-print $Workflow --config `"$Config`" --run-id `"$runId`" --live-print" -ForegroundColor Yellow
        } else {
            Write-Host "Check status with:" -ForegroundColor Yellow
            Write-Host "uv run python -m project report-run-status $Workflow --config `"$Config`" --run-id `"$runId`"" -ForegroundColor Yellow
        }
        Finish-Script 1
    }

    Write-Section "Execute Mail Moves"
    $mailMove = Invoke-ProjectJsonCommand -Arguments @(
        "run", "python", "-m", "project",
        "execute-mail-moves", $Workflow,
        "--config", $Config,
        "--run-id", $runId,
        "--live-outlook"
    )
    Write-WorkflowResult $mailMove.Json

    Write-Section "Final Status"
    $status = Invoke-ProjectJsonCommand -Arguments @(
        "run", "python", "-m", "project",
        "report-run-status", $Workflow,
        "--config", $Config,
        "--run-id", $runId
    )

    Write-Host ""
}
catch {
    Write-Host ""
    Write-Host "[ERROR] Launcher error: $($_.Exception.Message)" -ForegroundColor Red
    Add-Content -LiteralPath $script:LauncherLogPath -Value ""
    Add-Content -LiteralPath $script:LauncherLogPath -Value "Launcher error: $($_.Exception.Message)"
    Add-Content -LiteralPath $script:LauncherLogPath -Value "Script stack trace:"
    Add-Content -LiteralPath $script:LauncherLogPath -Value ($_ | Out-String)

    if ($runId) {
        Write-Host "Latest run id: $runId" -ForegroundColor Yellow
        Write-Host "Check status with:" -ForegroundColor Yellow
        Write-Host "uv run python -m project report-run-status $Workflow --config `"$Config`" --run-id `"$runId`"" -ForegroundColor Yellow
        Add-Content -LiteralPath $script:LauncherLogPath -Value "Latest run id: $runId"
    }

    Write-Host "Launcher log: $script:LauncherLogPath" -ForegroundColor Yellow
    Finish-Script 1
}
finally {
    Pop-Location
}

Finish-Script 0
