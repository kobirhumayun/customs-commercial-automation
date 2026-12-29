# Run only the read-only configuration resolver before creating folders or opening applications.
function Get-LauncherPaths {
    param(
        [string]$RepoRoot, [string]$Workflow, [string]$Config, [string]$Launcher,
        [string]$Document, [string]$Log, [string]$OutputDirectory, [switch]$Preview
    )
    if (-not (Test-Path -LiteralPath $RepoRoot -PathType Container)) {
        throw "Repository directory is unavailable."
    }
    $mode = if ($Preview) { "--no-project" } else { "--frozen" }
    $arguments = @("run", $mode, "python", "-B", "-m", "project.launcher", $Workflow)
    if (-not $Preview) { $arguments += "--check-workbook" }
    if ($Launcher) { $arguments += @("--launcher", $Launcher) }
    if ($Config) { $arguments += @("--config", $Config) }
    foreach ($pair in @{document=$Document; log=$Log; output=$OutputDirectory}.GetEnumerator()) {
        if ($pair.Value) {
            $absolute = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($pair.Value)
            $arguments += @("--$($pair.Key)", $absolute)
        }
    }
    Push-Location -LiteralPath $RepoRoot
    try {
        $json = & uv @arguments
        if ($LASTEXITCODE -eq 3 -and $json) {
            Write-Host ($json -join "`n") -ForegroundColor Yellow
            return $null
        }
        if ($LASTEXITCODE -ne 0 -or -not $json) { throw "Launcher path validation failed." }
        return ($json | ConvertFrom-Json)
    } finally {
        Pop-Location
    }
}
