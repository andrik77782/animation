# tools/notify_run.ps1 - tell the human the long run is DONE, without them babysitting a window.
#
# Why: a full handoff takes tens of minutes with the LLM killed, so the agent that
# launched it dies mid-run and cannot report. The human waited hours blindly.
# This fires at the END of every run, from 'finally', so it fires on failure too.
#
# Three channels, because remote desktop is what this box is driven from:
#   1) tray balloon (works over the Chrome remote session - dry-tested 2026-12-02)
#   2) system sound (audible even if the balloon is swallowed by a fullscreen app)
#   3) a short report FILE on the Desktop - the durable one, cannot be missed
#
#   powershell -ExecutionPolicy Bypass -File tools\notify_run.ps1 -Status OK
#   powershell -ExecutionPolicy Bypass -File tools\notify_run.ps1 -Status FAILED -Tail 30
param(
    [ValidateSet('OK','FAILED')] [string]$Status = 'OK',
    [string]$Log = '',
    [int]$Tail = 25,
    [switch]$NoBalloon
)

$ErrorActionPreference = 'SilentlyContinue'

# ASCII-only literals: PowerShell 5.1 reads .ps1 as ANSI and chokes on UTF-8 Cyrillic.
$title = if ($Status -eq 'OK') { 'PIPELINE DONE - OK' } else { 'PIPELINE DONE - FAILED' }
$what  = if ($Status -eq 'OK') { 'Run finished. llama-server is back up, agent is alive. No action needed.' }
         else { 'Run FAILED. Check the log; llama-server should still be back up. Agent will report.' }

$lines = @()
$lines += $title
$lines += ('finished: ' + (Get-Date).ToString('yyyy-MM-dd HH:mm:ss'))
if ($Log) {
    $lines += ('log: ' + $Log)
    if (Test-Path $Log) {
        $lines += ''
        $lines += ('--- last ' + $Tail + ' lines ---')
        $lines += (Get-Content -Path $Log -Tail $Tail -Encoding UTF8)
    } else {
        $lines += '(log file not found at that path)'
    }
}
$report = $lines -join [Environment]::NewLine

Write-Host ''
Write-Host ('=== ' + $title + ' ===')
Write-Host $what

# 3) Desktop file - the durable channel
$desktop = [Environment]::GetFolderPath('Desktop')
if (-not $desktop) { $desktop = Join-Path $env:USERPROFILE 'Desktop' }
$out = Join-Path $desktop ('PIPELINE_' + $Status + '_' + (Get-Date).ToString('yyyyMMdd_HHmmss') + '.txt')
try { Set-Content -Path $out -Value $report -Encoding UTF8; Write-Host ('desktop report: ' + $out) }
catch { Write-Host 'could not write desktop report' }
# 3b) ASCII mirror of the same report, for the no-model watchdog (agent-side channel).
#     Cyrillic in the OneDrive Desktop name does not survive tool round-trips, so the
#     watchdog cannot glob it. This path is pure ASCII on purpose.
$asciiCopy = Join-Path $env:TEMP 'opencode\PIPELINE_LATEST.txt'
try { Set-Content -Path $asciiCopy -Value $report -Encoding UTF8; Write-Host ('watchdog copy: ' + $asciiCopy) }
catch { Write-Host 'could not write watchdog copy' }

if ($NoBalloon) { return }

# 1) tray balloon + 2) sound
Add-Type -AssemblyName System.Windows.Forms | Out-Null
Add-Type -AssemblyName System.Drawing | Out-Null
$ni = New-Object System.Windows.Forms.NotifyIcon
$ni.Icon = if ($Status -eq 'OK') { [System.Drawing.SystemIcons]::Information } else { [System.Drawing.SystemIcons]::Exclamation }
$ni.Visible = $true
$ni.BalloonTipIcon  = if ($Status -eq 'OK') { [System.Windows.Forms.ToolTipIcon]::Info } else { [System.Windows.Forms.ToolTipIcon]::Error }
$ni.BalloonTipTitle = $title
$ni.BalloonTipText  = $what
$ni.ShowBalloonTip(20)
try { if ($Status -eq 'OK') { [System.Media.SystemSounds]::Exclamation.Play() } else { [System.Media.SystemSounds]::Hand.Play() } } catch {}
# Give the tray time to actually render it before the process exits and disposes the icon.
Start-Sleep -Seconds 12
$ni.Dispose()
