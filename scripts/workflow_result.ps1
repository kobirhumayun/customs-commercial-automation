# Display evidence-backed phases independently. Process exit codes remain the runner's responsibility.
function Write-WorkflowResult {
    param([object]$Result)

    $summary = $Result.execution_summary
    if ($Result.report_index_warning) {
        Write-LauncherLine ("[WARNING] {0}" -f $Result.report_index_warning) "Yellow"
    } elseif ($Result.report_index_path) {
        Write-LauncherLine ("[INFO] Report index: {0}" -f $Result.report_index_path) "Cyan"
    }
    if ($Result.run_id) {
        Write-LauncherLine ("[INFO] Run ID: {0}" -f $Result.run_id) "Cyan"
    }
    if ($summary.publication_warning) {
        Write-LauncherLine ("[WARNING] {0}" -f $summary.publication_warning) "Yellow"
    }
    $labels = [ordered]@{
        validation = "Validation"
        workbook = "Workbook write"
        print = "Print submission"
        mail_move = "Mail movement"
        backup = "Workbook backup"
    }
    foreach ($key in $labels.Keys) {
        $phase = $summary.phases.$key
        $status = [string]$phase.status
        $level = [string]$phase.severity
        if (-not $status) {
            $status = "unknown"
            $level = "warning"
        }
        $color = switch ($level) {
            "error"   { "Red" }
            "success" { "Green" }
            "info"    { "Cyan" }
            default   { $level = "warning"; "Yellow" }
        }
        Write-LauncherLine ("[{0}] {1}: {2}  {3}" -f $level.ToUpperInvariant(), $labels[$key], $status, $phase.detail) $color
    }
    if ($summary.html_path) {
        Write-LauncherLine ("[INFO] Execution report: {0}" -f $summary.html_path) "Cyan"
    }
    if ($Result.overall_decision) {
        $decision = [string]$Result.overall_decision
        if ($decision -eq "hard_block") {
            Write-LauncherLine "[ERROR] Overall decision: hard_block" "Red"
        } elseif ($decision -eq "pass") {
            Write-LauncherLine "[INFO] Overall decision: pass" "Cyan"
        } else {
            Write-LauncherLine "[WARNING] Overall decision: $decision" "Yellow"
        }
    }
    if (($null -ne $Result.html_report_opened -and -not $Result.html_report_opened -and
            $Result.html_report_open_requested -ne $false) -or
        ($null -ne $Result.print_annotation_html_opened -and -not $Result.print_annotation_html_opened)) {
        $report = @($Result.html_output_path, $Result.verification_report_html, $Result.html_path, $summary.html_path) |
            Where-Object { $_ } | Select-Object -First 1
        Write-LauncherLine "[WARNING] Browser did not open. Open the saved report manually. $report" "Yellow"
    }
    foreach ($warning in $Result.warnings) {
        if ($warning.message -and $warning.code -ne "import_report_browser_open_failed") {
            Write-LauncherLine ("[WARNING] {0}" -f $warning.message) "Yellow"
        }
    }
}
