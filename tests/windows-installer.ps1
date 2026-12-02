#Requires -Version 7.0
param(
    [Parameter(Mandatory)][string]$Installer,
    [Parameter(Mandatory)][string]$ExpectedVersion
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$Installer = (Resolve-Path -LiteralPath $Installer).Path
$registration = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\{59A5BA7B-F670-43B9-85A0-76D59D68C3DF}_is1'
$programs = [Environment]::GetFolderPath('Programs', 'DoNotVerify')
if (-not $programs) { throw 'Could not locate the current user Start menu Programs folder.' }
$shortcutPath = Join-Path $programs 'ECO.lnk'
if ((Test-Path -LiteralPath $registration) -or (Test-Path -LiteralPath $shortcutPath)) {
    throw 'Run this test under a Windows account without an existing ECO installation or Start menu shortcut.'
}

$fixture = Join-Path ([IO.Path]::GetTempPath()) ("ECO installer test " + [guid]::NewGuid())
$installPath = Join-Path $fixture 'Installed application'
$dataPath = Join-Path $fixture 'Local app data\ECO'
$executable = Join-Path $installPath 'ECO.exe'
$uninstaller = Join-Path $installPath 'unins000.exe'
$installLog = Join-Path $fixture 'install.log'
$uninstallLog = Join-Path $fixture 'uninstall.log'
$backgroundLog = Join-Path $dataPath 'eco-background.log'
$headers = @{ 'X-ECO-Request' = '1' }
$silent = @('/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART')
$ecoProcess = $null

function Invoke-EcoSetup([string]$Program, [string[]]$Arguments, [string]$LogPath) {
    $start = [Diagnostics.ProcessStartInfo]::new($Program)
    $start.UseShellExecute = $false
    $start.WorkingDirectory = $fixture
    $start.Arguments = ($Arguments + ('/LOG="{0}"' -f $LogPath)) -join ' '
    $process = [Diagnostics.Process]::Start($start)
    try {
        if (-not $process.WaitForExit(120000)) {
            $process.Kill($true)
            throw "$Program did not exit within two minutes."
        }
        if ($process.ExitCode -ne 0) { throw "$Program exited with code $($process.ExitCode)." }
    } finally {
        $process.Dispose()
    }
}

function Start-InstalledEco([switch]$Background) {
    $start = [Diagnostics.ProcessStartInfo]::new($executable)
    $start.UseShellExecute = $false
    $start.WorkingDirectory = $fixture
    $start.ArgumentList.Add('--no-browser')
    if ($Background) { $start.ArgumentList.Add('--background') }
    $start.Environment['PATH'] = "$env:SystemRoot\System32;$env:SystemRoot"
    [void]$start.Environment.Remove('PYTHONHOME')
    [void]$start.Environment.Remove('PYTHONPATH')
    $start.Environment['PYTHONTZPATH'] = ''
    $start.Environment['LOCALAPPDATA'] = Split-Path -Parent $dataPath
    [void]$start.Environment.Remove('ECO_DATA_DIR')
    $start.Environment['ECO_PORT'] = "$port"
    [Diagnostics.Process]::Start($start)
}

function Wait-Eco([Diagnostics.Process]$Process) {
    $deadline = [DateTime]::UtcNow.AddSeconds(35)
    do {
        if ($Process.HasExited) { throw "Installed ECO exited with code $($Process.ExitCode)." }
        try {
            $status = Invoke-RestMethod -Uri "$origin/api/status" -Headers $headers -NoProxy -TimeoutSec 2
        } catch {
            Start-Sleep -Milliseconds 200
            continue
        }
        if ($status.status -ne 'ready' -or $status.version -cne $ExpectedVersion -or $status.data_directory -ne $dataPath) {
            throw "Unexpected status from installed ECO: $($status | ConvertTo-Json -Compress -Depth 6)"
        }
        return
    } while ([DateTime]::UtcNow -lt $deadline)
    throw 'Installed ECO did not become ready within 35 seconds.'
}

function Stop-InstalledEco([Diagnostics.Process]$Process) {
    if ($null -eq $Process) { return }
    if (-not $Process.HasExited) {
        $Process.Kill($true)
        if (-not $Process.WaitForExit(10000)) { throw 'Installed ECO did not stop.' }
    }
    $Process.Dispose()
}

function Uninstall-Eco {
    Invoke-EcoSetup $uninstaller $silent $uninstallLog
    # Inno Setup may remove its original executable shortly after the first process exits.
    $deadline = [DateTime]::UtcNow.AddSeconds(15)
    while ((Test-Path -LiteralPath $uninstaller) -and [DateTime]::UtcNow -lt $deadline) {
        Start-Sleep -Milliseconds 200
    }
    foreach ($entry in @($executable, $uninstaller, $registration, $shortcutPath)) {
        if (Test-Path -LiteralPath $entry) { throw "Uninstall left an application entry: $entry" }
    }
}

New-Item -Path $fixture -ItemType Directory | Out-Null
try {
    $listener = [Net.Sockets.TcpListener]::new([Net.IPAddress]::Loopback, 0)
    $listener.Start()
    $port = $listener.LocalEndpoint.Port
    $listener.Stop()
    $origin = "http://127.0.0.1:$port"

    $installArguments = $silent + @('/SP-', ('/DIR="{0}"' -f $installPath))
    Invoke-EcoSetup $Installer $installArguments $installLog
    foreach ($entry in @($executable, $uninstaller, $registration, $shortcutPath)) {
        if (-not (Test-Path -LiteralPath $entry)) { throw "Installation is missing: $entry" }
    }
    $shortcut = (New-Object -ComObject WScript.Shell).CreateShortcut($shortcutPath)
    if ($shortcut.TargetPath -ne $executable -or $shortcut.WorkingDirectory -ne $installPath -or $shortcut.Arguments) {
        throw 'The ECO Start menu shortcut must launch the installed executable from its installation folder.'
    }

    $ecoProcess = Start-InstalledEco
    Wait-Eco $ecoProcess
    $bound = @([Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners() |
        Where-Object Port -eq $port)
    if ($bound.Count -ne 1 -or -not $bound[0].Address.Equals([Net.IPAddress]::Loopback)) {
        throw 'Installed ECO did not bind exclusively to the local loopback address.'
    }
    $denied = Invoke-WebRequest -Uri "$origin/api/status" -NoProxy -TimeoutSec 5 -SkipHttpErrorCheck
    $crossOrigin = Invoke-WebRequest -Uri "$origin/api/status" -NoProxy -TimeoutSec 5 -SkipHttpErrorCheck `
        -Headers @{ 'X-ECO-Request' = '1'; 'Origin' = 'https://untrusted.example' }
    if ($denied.StatusCode -ne 403 -or $crossOrigin.StatusCode -ne 403) { throw 'ECO local-request boundary is missing.' }

    $page = Invoke-WebRequest -Uri "$origin/" -NoProxy -TimeoutSec 5
    $module = Invoke-WebRequest -Uri "$origin/assets/hologram.js" -NoProxy -TimeoutSec 5
    $moduleSource = [Text.Encoding]::UTF8.GetString($module.RawContentStream.ToArray())
    if ($page.Content -notmatch 'class="voice-hologram"' -or $moduleSource -notmatch 'export function createHologram' -or
        ($module.Headers['Content-Type'] -join '') -notmatch 'javascript') {
        throw 'The installed voice hologram assets are missing or served with the wrong content type.'
    }

    $details = @{
        title = 'Installed ECO persistence check'
        remind_at = [DateTime]::UtcNow.AddDays(1).ToString('yyyy-MM-ddTHH:mm:ssZ')
        reminder_repeat = 'daily'
        reminder_timezone = 'America/New_York'
    } | ConvertTo-Json -Compress
    $task = Invoke-RestMethod -Uri "$origin/api/tasks" -Method Post -Headers $headers -NoProxy -TimeoutSec 5 `
        -ContentType 'application/json' -Body $details
    if (-not $task.next_reminder_at) { throw 'The installed ECO did not calculate an IANA-zone recurring reminder.' }

    Stop-InstalledEco $ecoProcess
    $ecoProcess = $null
    Invoke-EcoSetup $Installer $installArguments $installLog
    $ecoProcess = Start-InstalledEco -Background
    Wait-Eco $ecoProcess
    $tasks = Invoke-RestMethod -Uri "$origin/api/tasks" -Headers $headers -NoProxy -TimeoutSec 5
    $saved = @($tasks.items | Where-Object id -eq $task.id)
    if ($saved.Count -ne 1 -or $saved[0].reminder_repeat -ne 'daily' -or $saved[0].reminder_timezone -ne 'America/New_York') {
        throw 'Installed ECO did not restore the recurring task after reinstall and restart.'
    }
    if ((Get-Content -LiteralPath $backgroundLog -Raw) -notmatch 'Uvicorn running on http://127\.0\.0\.1:') {
        throw 'The installed background process did not log startup.'
    }

    Stop-InstalledEco $ecoProcess
    $ecoProcess = $null
    Uninstall-Eco
    foreach ($file in @('eco.sqlite3', 'credentials.key')) {
        if (-not (Test-Path -LiteralPath (Join-Path $dataPath $file))) { throw "Uninstall removed ECO data: $file" }
    }
    Write-Host "Windows installer lifecycle passed for ECO $ExpectedVersion."
} catch {
    foreach ($log in @($installLog, $uninstallLog, $backgroundLog)) {
        if (Test-Path -LiteralPath $log) { Get-Content -LiteralPath $log -Tail 30 | Out-Host }
    }
    throw
} finally {
    Stop-InstalledEco $ecoProcess
    if (Test-Path -LiteralPath $uninstaller) {
        try { Uninstall-Eco } catch { Write-Warning "Could not clean up the test installation: $_" }
    }
    Remove-Item -LiteralPath $fixture -Recurse -Force
}
