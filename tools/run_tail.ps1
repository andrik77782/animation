# tools/run_tail.ps1 - the tail: background music -> lipsync -> assemble.
# Split out of gpu_handoff.ps1: step 03 died at the honest RAM gate for YuE2 (27.6
# free vs 30 required) AFTER all five videos were rendered. Full handoff would
# re-render five finished videos (~25 min GPU) for nothing.
# Same mentor-approved contract: self-contained, stops LLM, ALWAYS gives LLM back in
# 'finally', then notifies the human. Run: powershell -ExecutionPolicy Bypass -File tools\run_tail.ps1
# -Scene3Keyframe / -Scene3Video: mentor-ordered re-generation of ONE scene (scene_3
# lost its fruit - the whole point of the verse). Split in two because the mentor's
# checklist requires an eyeball gate on the keyframe BEFORE any LTX is spent, and the
# human is not at this box, so both stages must be non-interactive. Stage 1 archives
# images\scene_3.png and regenerates ONLY it (no --force: the other four report [skip],
# and characters\hero1.png, the reference, must not move). Stage 2 spends LTX on
# scene_3 only, then redoes 03b + 04 and the numeric gates.
param([switch]$Scene3Keyframe, [switch]$Scene3Video)

$ErrorActionPreference = 'Continue'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8   # PS 5.1 defaults to ANSI; python logs are UTF-8
$Root     = Split-Path -Parent $PSScriptRoot
$Python   = Join-Path $Root '.venv\Scripts\python.exe'
$Comfy    = 'http://127.0.0.1:8188'
$Ffprobe  = if ($env:FFPROBE_PATH) { $env:FFPROBE_PATH } else { 'ffprobe' }
$LlamaBat = if ($env:LLAMA_BAT) { $env:LLAMA_BAT } else { 'C:\llama-cpp\llama.bat' }
$LogDir   = Join-Path $Root 'logs'
$stamp    = (Get-Date).ToUniversalTime().ToString('yyyyMMddTHHmmssZ')
$LogFile  = Join-Path $LogDir ('run_tail_' + $stamp + '.log')
function Log($msg) {
    $line = '{0} | {1}' -f (Get-Date).ToString('yyyy-MM-dd HH:mm:ss'), $msg
    Write-Host $line
    Add-Content -Path $LogFile -Value $line
}
function ComfyAlive {
    try { Invoke-RestMethod -Uri "$Comfy/system_stats" -TimeoutSec 15 | Out-Null; return $true } catch { return $false }
}
function ComfyFree {
    try {
        Invoke-RestMethod -Method Post -Uri "$Comfy/free" -Body '{"unload_models":true,"free_memory":true}' -ContentType 'application/json' -TimeoutSec 20 | Out-Null
        return $true
    } catch { return $false }
}
# run one python step with a wall-clock budget; tee output into the log. Over budget
# => kill the python child (not us), report, signal failure.
function Run-Step {
    param([string]$Label, [string[]]$PyArgs, [int]$BudgetMin)
    Log ('--- ' + $Label + ' : ' + ($PyArgs -join ' ') + '   (budget ' + $BudgetMin + ' min)')
    $safe = ($Label -replace '[^a-zA-Z0-9]','')
    $outFile = Join-Path $LogDir ('tail_' + $safe + '_' + $stamp + '.out')
    # Start-Process CANNOT report a child exit code on PS 5.1 - measured 2026-12-02:
    # WaitForExit(ms) -> empty, poll+WaitForExit() -> empty, only -Wait -> correct. So we
    # drive System.Diagnostics.Process directly: it gave 0 / 3 / kill-on-timeout correctly,
    # which is what the mentor's gate demands (FAILED only on a real non-zero exit).
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $Python
    $psi.Arguments = ($PyArgs | ForEach-Object { if ($_ -match '\s') { '"' + $_ + '"' } else { $_ } }) -join ' '
    $psi.WorkingDirectory = $Root
    $psi.UseShellExecute = $false
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $psi.CreateNoWindow = $true
    $p = New-Object System.Diagnostics.Process
    $p.StartInfo = $psi
    try { [void]$p.Start() } catch { Log ($Label + ': could not start - ' + $_); return $false }
    $outTask = $p.StandardOutput.ReadToEndAsync()
    $errTask = $p.StandardError.ReadToEndAsync()
    $deadline = (Get-Date).AddMinutes($BudgetMin)
    while ((-not $p.HasExited) -and ((Get-Date) -lt $deadline)) { Start-Sleep -Milliseconds 500 }
    if (-not $p.HasExited) {
        Log ($Label + ': OVER BUDGET (' + $BudgetMin + ' min) - killing pid ' + $p.Id)
        try { $p.Kill() } catch {}
        Start-Sleep -Seconds 5
        return $false
    }
    [void]$p.WaitForExit()
    $code = $p.ExitCode
    if ($null -eq $code) { Log ($Label + ': exit code unavailable - charged as failure, not guessed as 0'); $code = -1 }
    # streams are already drained into tasks; give them a moment, then persist as UTF-8
    # (the old Get-Content path read UTF-8 as ANSI and wrote mojibake into the log).
    try { [void][System.Threading.Tasks.Task]::WaitAll(@($outTask, $errTask), 15000) } catch {}
    try { Set-Content -Path $outFile -Value $outTask.Result -Encoding UTF8 } catch {}
    try { Set-Content -Path ($outFile + '.err') -Value $errTask.Result -Encoding UTF8 } catch {}
    foreach ($line in ($outTask.Result -split "`r?`n")) { if ($line.Trim()) { Write-Host $line; Add-Content -Path $LogFile -Value $line -Encoding UTF8 } }
    foreach ($line in ($errTask.Result -split "`r?`n")) { if ($line.Trim()) { Write-Host $line; Add-Content -Path $LogFile -Value $line -Encoding UTF8 } }
    Log ('--- ' + $Label + ' : exit ' + $code)
    return ($code -eq 0)
}
function FfprobeDur($path) {
    $d = (& $Ffprobe -v error -show_entries format=duration -of default=noprint_wrappers=1:nokey=1 $path 2>$null)
    if ($d) { return [double]($d -join '').Trim() }
    return $null
}
# 8k+1 frame budget (AGENTS.md section 2) - same formula as tools/media.py ltx_frames();
# expectations are computed from scenes.json in the final gate, nothing is hardcoded.
function LtxFrames([double]$duration, [int]$fps = 24) {
    $raw = [math]::Ceiling(($duration + 0.5) * $fps)
    return [int]((([math]::Floor(($raw - 1 + 7) / 8)) * 8) + 1)
}
$LlamaStopped = $false
$TailFailed = $false
$started = Get-Date
try {
    Log '=== run_tail started ==='
    if (-not (Test-Path $Python))   { throw 'venv python not found' }
    if (-not (Test-Path $LlamaBat)) { throw 'llama launcher not found - cannot promise to bring it back' }
    if (-not (ComfyAlive)) { throw 'ComfyUI does not answer - start it first' }
    $llama = Get-Process llama-server -ErrorAction SilentlyContinue
    if ($llama) {
        foreach ($p in $llama) { Log ('stopping llama-server PID ' + $p.Id); Stop-Process -Id $p.Id -Force }
        $LlamaStopped = $true
        Start-Sleep -Seconds 8
    } else { Log 'llama-server not running - nothing to stop' }
    # 1) background music (the step that failed the RAM gate). --only-audio does NOT
    #    re-render the five finished videos. Writes background.wav + meta.json.
    if ($Scene3Keyframe) {
        # STAGE 1 - keyframe only. Archive the rejected frame (never delete: we need
        # before/after side by side), then regenerate exactly one keyframe.
        $kf = Join-Path $Root 'images\scene_3.png'
        if (Test-Path $kf) {
            $bdir = Join-Path $LogDir ('backup_' + $stamp)
            New-Item -ItemType Directory -Force -Path $bdir | Out-Null
            Move-Item -Path $kf -Destination (Join-Path $bdir 'scene_3.png')
            Log ('archived rejected keyframe -> ' + (Join-Path $bdir 'scene_3.png'))
        }
        if (-not (Run-Step '02_keyframes' @('02_generate_images.py','--only-stage','keyframes') 30)) { $TailFailed = $true }
        Log 'STAGE 1 END - eyeball images\scene_3.png against characters\hero1.png before any LTX is spent.'
    } elseif ($Scene3Video) {
        # STAGE 2 - LTX for scene_3 only (--scene skips the four good scenes; --only-video
        # leaves background.wav alone). background.wav/meta are already valid and unchanged.
        if (-not (Run-Step '03_video_scene3' @('03_comfy_runner.py','--only-video','--scene','3','--force') 30)) { $TailFailed = $true }
    } else {
        if (-not (Run-Step '03_audio' @('03_comfy_runner.py','--only-audio','--force') 120)) { $TailFailed = $true }
    }
    if ((-not $TailFailed) -and (-not $Scene3Keyframe)) {
        if (-not (Run-Step '03b_lipsync' @('run_pipeline.py','--only','03b_lipsync','--force') 40)) { $TailFailed = $true }
    }
    if ((-not $TailFailed) -and (-not $Scene3Keyframe)) {
        if (-not (Run-Step '04_assemble' @('run_pipeline.py','--only','04_assemble') 15)) { $TailFailed = $true }
    }
    if ((-not $TailFailed) -and (-not $Scene3Keyframe)) {
        Log '=== FINAL GATE: lipsync durations vs 8k+1 budgets (+-0.05 each, sum +-0.15) ==='
        $Expect = @()
        $ExpectedSum = 0.0
        $scenesPath = Join-Path $Root 'scenes.json'
        $scenes = $null
        if (Test-Path $scenesPath) {
            try { $scenes = Get-Content -Raw -Encoding UTF8 $scenesPath | ConvertFrom-Json } catch { Log ('FINAL GATE: ' + $scenesPath + ' did not parse - ' + $_) }
        } else {
            Log ('FINAL GATE: ' + $scenesPath + ' not found - expectations cannot be computed')
        }
        if ($scenes) {
            foreach ($s in $scenes) {
                $frames = LtxFrames ([double]$s.duration) 24
                $Expect += @{ n = [int]$s.id; s = [math]::Round($frames / 24.0, 3) }
            }
        }
        if ($Expect.Count -eq 0) {
            Log 'FINAL GATE: scenes.json gave no scenes - nothing to check against'
            $TailFailed = $true
        } else {
            $ExpectedSum = [math]::Round((($Expect | ForEach-Object { $_.s }) | Measure-Object -Sum).Sum, 3)
            Log ('FINAL GATE: expectations from ' + (Split-Path -Leaf $scenesPath) + ' - ' + $Expect.Count + ' scenes, sum ' + ('{0:N3}' -f $ExpectedSum) + ' s')
        }
        $sum = 0.0
        foreach ($e in $Expect) {
            $f = Join-Path $Root ('videos\scene_' + $e.n + '_lipsync.mp4')
            if (-not (Test-Path $f)) { Log ('scene_' + $e.n + ': MISSING ' + $f); $TailFailed = $true; continue }
            $d = FfprobeDur $f
            if ($null -eq $d) { Log ('scene_' + $e.n + ': ffprobe failed'); $TailFailed = $true; continue }
            $sum += $d
            $delta = [math]::Abs($d - $e.s)
            $ok = 'OK'; if ($delta -gt 0.05) { $ok = 'BAD' }
            Log ('scene_' + $e.n + ': ffprobe ' + ('{0:N3}' -f $d) + ' s vs expected ' + ('{0:N3}' -f $e.s) + ' (delta ' + ('{0:N3}' -f $delta) + ') -> ' + $ok)
            if ($ok -ne 'OK') { $TailFailed = $true }
        }
        $dsum = [math]::Abs($sum - $ExpectedSum)
        $oks = 'OK'; if ($dsum -gt 0.150) { $oks = 'BAD' }
        Log ('SUM: ' + ('{0:N3}' -f $sum) + ' s vs expected ' + ('{0:N3}' -f $ExpectedSum) + ' (delta ' + ('{0:N3}' -f $dsum) + ') -> ' + $oks)
        if ($dsum -gt 0.150) { $TailFailed = $true }
        $mp4 = Join-Path $Root 'output\cartoon.mp4'
        if (Test-Path $mp4) { Log ('cartoon.mp4 present: ' + (Get-Item $mp4).Length + ' bytes, ' + ('{0:N3}' -f (FfprobeDur $mp4)) + ' s') }
        else { Log 'cartoon.mp4 MISSING'; $TailFailed = $true }
    }
    if ($TailFailed) { throw 'tail failed - see log' }
    Log '=== run_tail OK ==='
}
catch {
    Log ('FAILED: ' + $_)
    $TailFailed = $true
}
finally {
    if ($LlamaStopped) {
        $freed = ComfyFree
        Log ('unloading ComfyUI models before llama relaunch: ' + $(if ($freed) {'ok'} else {'FAILED (ComfyUI down?)'}))
        Start-Sleep -Seconds 3
        Log ('bringing llama-server back up (' + $LlamaBat + ')')
        try { Start-Process -FilePath $LlamaBat -WindowStyle Minimized } catch { Log ('could not relaunch: ' + $_) }
        Start-Sleep -Seconds 3
    }
    Log ('wall clock = ' + [math]::Round(((Get-Date) - $started).TotalSeconds) + ' s')
    Log ('log: ' + $LogFile)
    try { & (Join-Path $PSScriptRoot 'notify_run.ps1') -Status $(if ($TailFailed) {'FAILED'} else {'OK'}) -Log $LogFile } catch { Log ('notify failed: ' + $_) }
}
if ($TailFailed) { exit 1 }