$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$repo = Split-Path -Parent $PSScriptRoot
$fixture = Join-Path ([IO.Path]::GetTempPath()) ("ECO deployment test " + [guid]::NewGuid())
$scriptPath = Join-Path $fixture 'scripts\eco-background.ps1'
$dataPath = Join-Path $fixture '.eco'
$log = Join-Path $dataPath 'eco-background.log'
$headers = @{ 'X-ECO-Request' = '1' }
$ownsTask = $false

function Wait-Eco([bool]$Ready) {
    $deadline = [DateTime]::UtcNow.AddSeconds(20)
    do {
        $status = $null
        try {
            $status = Invoke-RestMethod -Uri "$origin/api/status" -Headers $headers -NoProxy -TimeoutSec 2
        } catch {
            if (-not $Ready) { return }
        }
        if ($null -ne $status -and $status.status -eq 'ready' -and $status.data_directory -eq $dataPath -and $Ready) {
            return
        }
        Start-Sleep -Milliseconds 200
    } while ([DateTime]::UtcNow -lt $deadline)

    & $scriptPath Status | Format-List | Out-Host
    if (Test-Path -LiteralPath $log) { Get-Content -LiteralPath $log | Out-Host }
    throw "ECO did not reach the expected readiness: $Ready."
}

try {
    New-Item -Path $fixture -ItemType Directory | Out-Null
    Copy-Item -LiteralPath (Join-Path $repo 'eco'), (Join-Path $repo 'scripts') -Destination $fixture -Recurse
    python -m venv --system-site-packages (Join-Path $fixture '.venv')
    if ($LASTEXITCODE -ne 0) { throw 'Could not prepare the Windows test environment.' }

    $listener = [Net.Sockets.TcpListener]::new([Net.IPAddress]::Loopback, 0)
    $listener.Start()
    $port = $listener.LocalEndpoint.Port
    $listener.Stop()
    $origin = "http://127.0.0.1:$port"
    Set-Content -LiteralPath (Join-Path $fixture '.env') -Encoding ascii -Value @('ECO_DATA_DIR=./.eco', "ECO_PORT=$port")

    if ((& $scriptPath Status).State -ne 'NotInstalled') { throw 'The test requires an unregistered task.' }
    $ownsTask = $true
    $installed = & $scriptPath Install
    if (-not $installed.Enabled -or $installed.WorkingDirectory -ne $fixture) { throw 'Unexpected installation.' }
    $registered = Get-ScheduledTask -TaskName $installed.TaskName -TaskPath '\'
    if ($registered.Triggers[0].CimClass.CimClassName -ne 'MSFT_TaskLogonTrigger') { throw 'Missing sign-in trigger.' }

    & $scriptPath Start | Out-Null
    Wait-Eco $true
    $task = Invoke-RestMethod -Uri "$origin/api/tasks" -Method Post -Headers $headers -NoProxy `
        -ContentType 'application/json' -Body '{"title":"Background lifecycle check"}'
    if ((& $scriptPath Install).State -ne 'Running') { throw 'Reinstall interrupted the running task.' }

    if ((& $scriptPath Pause).Enabled) { throw 'Pause did not disable the task.' }
    Wait-Eco $false
    if ((& $scriptPath Pause).Enabled) { throw 'A paused task was reenabled.' }

    if (-not (& $scriptPath Resume).Enabled) { throw 'Resume did not enable the task.' }
    Wait-Eco $true
    $tasks = Invoke-RestMethod -Uri "$origin/api/tasks" -Headers $headers -NoProxy
    if ($tasks.items.id -notcontains $task.id) { throw 'ECO did not reload the saved task.' }
    if ((Get-Content -LiteralPath $log -Raw) -notmatch 'Uvicorn running on http://127\.0\.0\.1:') {
        throw 'The background process did not write a startup log.'
    }

    if ((& $scriptPath Uninstall).State -ne 'NotInstalled') { throw 'Uninstall left the task registered.' }
    Wait-Eco $false
    if (-not (Test-Path -LiteralPath (Join-Path $dataPath 'eco.sqlite3'))) { throw 'Uninstall removed ECO data.' }
    Write-Host 'Windows Task Scheduler lifecycle passed.'
} finally {
    if ($ownsTask) { & $scriptPath Uninstall | Out-Null }
    Remove-Item -LiteralPath $fixture -Recurse -Force
}
