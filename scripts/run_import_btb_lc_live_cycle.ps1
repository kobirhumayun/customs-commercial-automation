param(
    [ValidateSet("current_full", "file_picker")]
    [string]$LauncherPath = "current_full",
    [ValidateNotNullOrEmpty()][string]$Config,
    [string]$ImportDocumentRoot = "",
    [string]$OutputDirectory = "",
    [string]$LauncherLogRoot = "",
    [string]$RepoRoot = (Split-Path -Parent $PSScriptRoot),
    [string]$ErpPIReport = "",
    [string[]]$InputPath = @(),
    [switch]$NoOpenReport,
    [switch]$PreviewCommand,
    [switch]$PauseAtEnd
)

$ErrorActionPreference = "Stop"

function Normalize-LauncherText {
    param([AllowNull()][object]$Value)
    if ($null -eq $Value) {
        return ""
    }
    return [string]$Value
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

function Write-Section {
    param([string]$Text)
    Write-Host ""
    Write-Host "=== $Text ===" -ForegroundColor Cyan
    Add-Content -LiteralPath $script:LauncherLogPath -Value ""
    Add-Content -LiteralPath $script:LauncherLogPath -Value "=== $Text ==="
}

function Finish-Script {
    param([int]$ExitCode = 0)
    if ($PauseAtEnd) {
        Write-Host ""
        Read-Host "Press Enter to close"
    }
    exit $ExitCode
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
    param([string[]]$Arguments)

    $argumentText = (($Arguments | ForEach-Object { Format-ProcessArgument $_ }) -join " ")
    Write-LauncherLine "uv $argumentText" "DarkGray"
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = "uv"
    $psi.Arguments = $argumentText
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

    $outputSegments = @()
    $stderrText = Normalize-LauncherText $stderr
    $stdoutText = Normalize-LauncherText $stdout
    if ($stderrText.Trim()) {
        $outputSegments += $stderrText.Trim()
    }
    if ($stdoutText.Trim()) {
        $outputSegments += $stdoutText.Trim()
    }
    $outputText = (Normalize-LauncherText ($outputSegments -join "`n")).Trim()

    if ($outputText) {
        Write-Host $outputText
        Add-Content -LiteralPath $script:LauncherLogPath -Value $outputText
    }
    if ($process.ExitCode -ne 0) {
        throw "Command failed with exit code $($process.ExitCode)."
    }

    return [pscustomobject]@{
        ExitCode = $process.ExitCode
        Output = $outputText
        Json = if ($outputText) { Get-JsonFromCommandOutput -Text $outputText } else { $null }
    }
}

function Test-PathUnderRoot {
    param(
        [string]$Path,
        [string]$Root
    )

    $fullPath = [System.IO.Path]::GetFullPath($Path)
    $fullRoot = [System.IO.Path]::GetFullPath($Root)
    if (-not $fullRoot.EndsWith([System.IO.Path]::DirectorySeparatorChar)) {
        $fullRoot += [System.IO.Path]::DirectorySeparatorChar
    }
    return $fullPath.StartsWith($fullRoot, [System.StringComparison]::OrdinalIgnoreCase)
}

function Select-ImportPdfFiles {
    param([string]$InitialDirectory)

    Add-Type -AssemblyName System.Windows.Forms
    [System.Windows.Forms.Application]::EnableVisualStyles()
    $dialog = New-Object System.Windows.Forms.OpenFileDialog
    $dialog.Title = "Select stored Import BTB LC PDF file(s)"
    $dialog.InitialDirectory = $InitialDirectory
    $dialog.Filter = "PDF files (*.pdf)|*.pdf"
    $dialog.Multiselect = $true
    $dialog.CheckFileExists = $true
    $dialog.CheckPathExists = $true
    $result = $dialog.ShowDialog()
    if ($result -ne [System.Windows.Forms.DialogResult]::OK) {
        return @()
    }
    return @($dialog.FileNames)
}

function Select-ImportPIRegisterReport {
    param([string]$InitialDirectory)

    Add-Type -AssemblyName System.Windows.Forms
    [System.Windows.Forms.Application]::EnableVisualStyles()
    $dialog = New-Object System.Windows.Forms.OpenFileDialog
    $dialog.Title = "Select downloaded Import PI register report"
    $dialog.InitialDirectory = $InitialDirectory
    $dialog.Filter = "PI register reports (*.csv;*.json)|*.csv;*.json|CSV files (*.csv)|*.csv|JSON files (*.json)|*.json|All files (*.*)|*.*"
    $dialog.Multiselect = $false
    $dialog.CheckFileExists = $true
    $dialog.CheckPathExists = $true
    $result = $dialog.ShowDialog()
    if ($result -ne [System.Windows.Forms.DialogResult]::OK) {
        return ""
    }
    return $dialog.FileName
}

function Assert-ImportPIRegisterReport {
    param([string]$Path)

    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) {
        throw "Import PI register report does not exist: $Path"
    }
    $extension = [System.IO.Path]::GetExtension($Path).ToLowerInvariant()
    if ($extension -notin @(".csv", ".json")) {
        throw "Import PI register report must be a CSV or JSON file: $Path"
    }
}

. (Join-Path $PSScriptRoot "launcher_paths.ps1")
try {
    $paths = Get-LauncherPaths -RepoRoot $RepoRoot -Config $Config -Log $LauncherLogRoot `
        -Workflow "import_btb_lc" -Launcher $LauncherPath -Document $ImportDocumentRoot -OutputDirectory $OutputDirectory `
        -Preview:$PreviewCommand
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
$configStateTimezone = $paths.state_timezone
$ImportDocumentRoot = $paths.document_root
$OutputDirectory = $paths.output_directory

New-Item -ItemType Directory -Force -Path $ImportDocumentRoot | Out-Null
New-Item -ItemType Directory -Force -Path $OutputDirectory | Out-Null
New-Item -ItemType Directory -Force -Path $LauncherLogRoot | Out-Null

$timestamp = (Get-Date -Format "yyyyMMdd-HHmmss") + "-" + [guid]::NewGuid().ToString("N")
$script:LauncherLogPath = Join-Path $LauncherLogRoot ("import_btb_lc.{0}.{1}.log" -f $LauncherPath, $timestamp)
New-Item -ItemType File -Path $script:LauncherLogPath | Out-Null

Write-LauncherLine "Workflow: import_btb_lc" "Cyan"
Write-LauncherLine "Launcher path: $LauncherPath" "Cyan"
Write-LauncherLine "Config source: $($paths.config_source)" "Cyan"
Write-LauncherLine "Config: $Config" "Cyan"
Write-LauncherLine "State timezone: $configStateTimezone" "Cyan"
Write-LauncherLine "Import amount currency: $($paths.import_amount_currency)" "Cyan"
Write-LauncherLine "Import document root: $ImportDocumentRoot" "Cyan"
Write-LauncherLine "Output directory: $OutputDirectory" "Cyan"
Write-LauncherLine "Launcher log: $script:LauncherLogPath" "Cyan"

Push-Location $RepoRoot
try {
    $useLivePIRegister = -not $ErpPIReport
    if ($useLivePIRegister) {
        Write-LauncherLine "Import PI register source: live import ERP download" "Cyan"
    } else {
        Assert-ImportPIRegisterReport -Path $ErpPIReport
        Write-LauncherLine "Import PI register report: $ErpPIReport" "Cyan"
    }

    if ($LauncherPath -eq "current_full") {
        Write-Section "Current Full Live Run"
        $arguments = @(
            "run", "python", "-m", "project",
            "run-import-btb-lc-current",
            "--config", $Config,
            "--live-outlook-snapshot",
            "--output", $OutputDirectory,
            "--import-document-root", $ImportDocumentRoot,
            "--apply-live-writes",
            "--move-mails",
            "--live-mail-moves"
        )
        if ($useLivePIRegister) {
            $arguments += "--live-erp-pi-register"
        } else {
            $arguments += "--erp-pi-report"
            $arguments += $ErpPIReport
        }
    } else {
        Write-Section "Select Stored PDFs"
        $selectedPaths = @($InputPath)
        if ($selectedPaths.Count -eq 0) {
            $selectedPaths = Select-ImportPdfFiles -InitialDirectory $ImportDocumentRoot
        }
        if ($selectedPaths.Count -eq 0) {
            Write-LauncherLine "[INFO] No PDF files selected. Nothing to do." "Cyan"
            Finish-Script 1
        }
        foreach ($selectedPath in $selectedPaths) {
            if (-not (Test-Path -LiteralPath $selectedPath -PathType Leaf)) {
                throw "Selected file does not exist: $selectedPath"
            }
            if ([System.IO.Path]::GetExtension($selectedPath).ToLowerInvariant() -ne ".pdf") {
                throw "Selected file is not a PDF: $selectedPath"
            }
            if (-not (Test-PathUnderRoot -Path $selectedPath -Root $ImportDocumentRoot)) {
                throw "Selected PDF must be beneath import document root. File: $selectedPath; root: $ImportDocumentRoot"
            }
            Write-LauncherLine "Selected: $selectedPath" "Gray"
        }

        $workbookPath = $paths.workbook
        if (-not (Test-Path -LiteralPath $workbookPath -PathType Leaf)) {
            throw "Workbook path from config does not exist: $workbookPath"
        }
        Write-LauncherLine "Workbook: $workbookPath" "Cyan"

        Write-Section "File Picker Live Run"
        $arguments = @(
            "run", "python", "-m", "project",
            "run-import-btb-lc-file-picker",
            "--config", $Config,
            "--output", $OutputDirectory,
            "--workbook", $workbookPath,
            "--import-document-root", $ImportDocumentRoot,
            "--state-timezone", $configStateTimezone,
            "--apply-live-writes"
        )
        if ($useLivePIRegister) {
            $arguments += "--live-erp-pi-register"
        } else {
            $arguments += "--erp-pi-report"
            $arguments += $ErpPIReport
        }
        foreach ($selectedPath in $selectedPaths) {
            $arguments += "--input"
            $arguments += $selectedPath
        }
    }

    if ($NoOpenReport) {
        $arguments += "--no-open-report"
    }

    $result = Invoke-ProjectJsonCommand -Arguments $arguments
    if ($result.Json) {
        Write-Section "Summary"
        Write-WorkflowResult $result.Json
        Write-LauncherLine ("[INFO] JSON report: {0}" -f $result.Json.output_path) "Cyan"
        Write-LauncherLine ("[INFO] HTML report: {0}" -f $result.Json.html_output_path) "Cyan"
    }
    else {
        Write-LauncherLine "[WARNING] No execution summary received. Check the launcher log." "Yellow"
    }
}
catch {
    Write-Host ""
    Write-Host "[ERROR] Launcher error: $($_.Exception.Message)" -ForegroundColor Red
    Add-Content -LiteralPath $script:LauncherLogPath -Value ""
    Add-Content -LiteralPath $script:LauncherLogPath -Value "Launcher error: $($_.Exception.Message)"
    Add-Content -LiteralPath $script:LauncherLogPath -Value ($_ | Out-String)
    Write-Host "Launcher log: $script:LauncherLogPath" -ForegroundColor Yellow
    Finish-Script 1
}
finally {
    Pop-Location
}

Finish-Script 0
