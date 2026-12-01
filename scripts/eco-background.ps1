[CmdletBinding()]
param(
    [Parameter(Position = 0)]
    [ValidateSet('Install', 'Start', 'Pause', 'Resume', 'Status', 'Uninstall')]
    [string]$Action = 'Status'
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

if ($env:OS -ne 'Windows_NT') {
    throw 'ECO background management requires Windows Task Scheduler.'
}

$identity = [System.Security.Principal.WindowsIdentity]::GetCurrent()
$taskName = "ECO-$($identity.User.Value)"
$taskPath = '\'
$description = 'ECO personal assistant (current user)'
$repo = Split-Path -Parent $PSScriptRoot
$interpreter = '.venv\Scripts\pythonw.exe'
$arguments = '-m eco --background'

function Get-EcoTask {
    try {
        Get-ScheduledTask -TaskName $taskName -TaskPath $taskPath
    } catch {
        if ($_.CategoryInfo.Category -ne 'ObjectNotFound') { throw }
    }
}

function Assert-EcoTask($Task) {
    if ($Task.Description -ne $description -or @($Task.Actions).Count -ne 1 -or
        $Task.Principal.UserId -notin @($identity.User.Value, $identity.Name) -or
        $Task.Principal.LogonType -ne 'Interactive' -or $Task.Principal.RunLevel -ne 'Limited') {
        throw "Task '$taskName' does not match the ECO task for this account."
    }
    $launch = $Task.Actions[0]
    if (-not [IO.Path]::IsPathRooted($launch.WorkingDirectory) -or
        $launch.Execute -ne [IO.Path]::Combine($launch.WorkingDirectory, $interpreter) -or
        $launch.Arguments -ne $arguments) {
        throw "Task '$taskName' does not match the ECO launch command."
    }
}

function Assert-Launcher($Root) {
    if (-not (Test-Path -LiteralPath (Join-Path $Root $interpreter) -PathType Leaf) -or
        -not (Test-Path -LiteralPath (Join-Path $Root 'eco\__main__.py') -PathType Leaf)) {
        throw "Prepare the Python 3.12 .venv and ECO checkout in '$Root' first. See README.md."
    }
}

function Suspend-EcoTask($Task) {
    if ($Task.Settings.Enabled) {
        Disable-ScheduledTask -InputObject $Task | Out-Null
    }
    Stop-ScheduledTask -InputObject $Task
}

$task = Get-EcoTask
if ($null -ne $task) { Assert-EcoTask $task }
if ($null -eq $task -and $Action -in @('Start', 'Pause', 'Resume')) {
    throw 'ECO background operation is not installed. Run Install first.'
}

switch ($Action) {
    'Install' {
        if ($null -ne $task) {
            if ($task.Actions[0].WorkingDirectory -ne $repo) {
                throw 'ECO is registered from another checkout. Inspect Status and Uninstall it before moving the registration.'
            }
            break
        }
        Assert-Launcher $repo
        $launch = New-ScheduledTaskAction -Execute (Join-Path $repo $interpreter) `
            -WorkingDirectory $repo -Argument $arguments
        $trigger = New-ScheduledTaskTrigger -AtLogOn -User $identity.Name
        $principal = New-ScheduledTaskPrincipal -UserId $identity.Name -LogonType Interactive -RunLevel Limited
        $settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit ([TimeSpan]::Zero) `
            -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
        Register-ScheduledTask -TaskName $taskName -TaskPath $taskPath -Description $description `
            -Action $launch -Trigger $trigger -Principal $principal -Settings $settings | Out-Null
    }
    { $_ -in @('Start', 'Resume') } {
        Assert-Launcher $task.Actions[0].WorkingDirectory
        if (-not $task.Settings.Enabled) {
            if ($Action -eq 'Start') { throw 'ECO background operation is paused. Run Resume to enable it.' }
            Enable-ScheduledTask -InputObject $task | Out-Null
            $task = Get-EcoTask
        }
        if ($task.State -notin @('Running', 'Queued')) {
            Start-ScheduledTask -InputObject $task
        }
    }
    'Pause' { Suspend-EcoTask $task }
    'Uninstall' {
        if ($null -ne $task) {
            Suspend-EcoTask $task
            Unregister-ScheduledTask -InputObject $task -Confirm:$false
        }
    }
}

$task = Get-EcoTask
if ($null -eq $task) {
    [pscustomobject]@{ TaskName = $taskName; State = 'NotInstalled' }
} else {
    Assert-EcoTask $task
    $info = Get-ScheduledTaskInfo -InputObject $task
    [pscustomobject]@{
        TaskName = $taskName
        State = $task.State
        Enabled = $task.Settings.Enabled
        WorkingDirectory = $task.Actions[0].WorkingDirectory
        LastRunTime = $info.LastRunTime
        LastTaskResult = $info.LastTaskResult
    }
}
