param(
    [ValidateSet('run','doctor','scan','init')][string]$Action = 'run',
    [switch]$Headless,
    [switch]$ShowWindow
)
$ErrorActionPreference = 'Stop'
$taskRoot = Split-Path -Parent $PSScriptRoot
$taskPython = Join-Path $taskRoot 'windows_bridge/.venv/Scripts/python.exe'
if (-not (Test-Path -LiteralPath $taskPython)) {
    throw 'Create windows_bridge/.venv and install windows_bridge[dev] first.'
}
if ($Headless -and $ShowWindow) { throw 'Choose Headless or ShowWindow, not both.' }
if ($Action -ne 'run' -and ($Headless -or $ShowWindow)) { throw 'Window options apply only to run.' }
$taskArguments = @('-m', 'm5vibe', $Action)
if ($Headless) { $taskArguments += '--headless' }
if ($ShowWindow) { $taskArguments += '--show' }
& $taskPython @taskArguments
if ($LASTEXITCODE -ne 0) { throw "Vibe Bridge $Action failed ($LASTEXITCODE)." }
