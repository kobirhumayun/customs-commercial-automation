param(
    [string]$Config = "",
    [string]$LauncherLogRoot = "",
    [string]$RepoRoot = (Split-Path -Parent $PSScriptRoot),
    [switch]$PreviewCommand,
    [switch]$SkipReadiness,
    [switch]$PauseAtEnd
)

$sharedRunner = Join-Path $PSScriptRoot "run_live_cycle.ps1"
$arguments = @{
    Workflow = "bb_dashboard_verification"
    Config = $Config
    LauncherLogRoot = $LauncherLogRoot
    RepoRoot = $RepoRoot
    PreviewCommand = $PreviewCommand
}

if ($SkipReadiness) {
    $arguments["SkipReadiness"] = $true
}
if ($PauseAtEnd) {
    $arguments["PauseAtEnd"] = $true
}

& $sharedRunner @arguments
exit $LASTEXITCODE
