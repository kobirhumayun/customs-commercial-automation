# Run only the read-only configuration resolver before creating folders or opening applications.
function Get-LauncherPaths {
    param(
        [string]$RepoRoot, [string]$Workflow, [string]$Config, [string]$Launcher,
        [string]$Document, [string]$Log, [string]$OutputDirectory
    )
    if (-not (Test-Path -LiteralPath $RepoRoot -PathType Container)) {
        throw "Repository directory is unavailable."
    }
    $arguments = @("run", "--no-project", "python", "-B", "-m", "project.launcher", $Workflow)
    if ($Launcher) { $arguments += @("--launcher", $Launcher) }
    foreach ($pair in @{config=$Config; document=$Document; log=$Log; output=$OutputDirectory}.GetEnumerator()) {
        if ($pair.Value) {
            $absolute = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($pair.Value)
            $arguments += @("--$($pair.Key)", $absolute)
        }
    }
    Push-Location -LiteralPath $RepoRoot
    try {
        $json = & uv @arguments
        if ($LASTEXITCODE -ne 0 -or -not $json) { throw "Launcher path validation failed." }
        return ($json | ConvertFrom-Json)
    } finally {
        Pop-Location
    }
}
