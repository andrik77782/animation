# tools/gpu_handoff.ps1 - the ONLY sane way to run the pipeline while the LLM owns the GPU.
#
# Why this exists: the RTX 5070 Ti has ~15.9 GB and the agent's own llama-server holds
# all of it. Nothing renders while the LLM is up. This script hands the GPU over, runs
# the pipeline, and gives the LLM back in 'finally' - so nobody has to remember to.
#
#   double-click it, or:  powershell -ExecutionPolicy Bypass -File tools\gpu_handoff.ps1
#   add -Auto to skip the visual eyeball gate after step 02 (unattended DoD run).
#
#   add -StopAfter02 to stop right after step 02 (both eyeball gates analysed post-factum).
param(
    [switch]$Auto,
    [switch]$StopAfter02,
    [switch]$EnsureLlm,
    [switch]$StopLlm,
    [switch]$EnsureComfy
)

$ErrorActionPreference = "Stop"
$Root      = Split-Path -Parent $PSScriptRoot
$Python    = Join-Path $Root ".venv\Scripts\python.exe"
$Comfy     = "http://127.0.0.1:8188"
$MinVramGiB = 13.5
$LlamaBat   = if ($env:LLAMA_BAT) { $env:LLAMA_BAT } else { "C:\llama-cpp\llama.bat" }
$LogDir     = Join-Path $Root "logs"

$stamp  = (Get-Date).ToUniversalTime().ToString("yyyyMMddTHHmmssZ")
$LogFile = Join-Path $LogDir "handoff_$stamp.log"
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null

function Log($msg) {
    $line = "{0} | {1}" -f (Get-Date).ToString("yyyy-MM-dd HH:mm:ss"), $msg
    Write-Host $line
    Add-Content -Path $LogFile -Value $line
}

# NVML is the only trustworthy source on this box: ComfyUI's system_stats.vram_free
# sits at 0 (cudaMallocAsync pool) even when the driver reports 14+ GiB free. That
# unsatisfiable gate is what aborted the first real run on 2026-12-01 04:41.
function VramFreeGiB {
    try {
        $line = (nvidia-smi --query-gpu=memory.free,memory.total --format=csv,noheader,nounits 2>$null | Select-Object -First 1)
        if (-not $line) { return -1 }
        return [math]::Round([double](($line -split ',')[0]) / 1024, 2)
    } catch { return -1 }
}
# separate liveness probe - a ComfyUI that is up but reports 0 is fine, one that is
# down means nobody will run the graph and the poll below would loop for nothing.
function ComfyAlive {
    try { Invoke-RestMethod -Uri "$Comfy/system_stats" -TimeoutSec 15 | Out-Null; return $true } catch { return $false }
}
# without this NVML counts ComfyUI's cached models as used memory, so the poll after
# stopping llama would see ~2.7 GiB instead of ~15 on the SECOND run (Krea2 = 12.6 GB
# resident after step 02). First run passes without it; Ctrl+C at the eyeball gate does not.
function ComfyFree {
    try {
        Invoke-RestMethod -Method Post -Uri "$Comfy/free" `
            -Body '{"unload_models":true,"free_memory":true}' `
            -ContentType "application/json" -TimeoutSec 20 | Out-Null
        return $true
    } catch { return $false }
}

# NOTE: the parameter must NOT be named $args - that is an automatic PowerShell
# variable and it binds empty, so every step would silently run the WHOLE pipeline.
function Run-Step {
    param([string]$Label, [string[]]$StepArgs)
    Log ("--- {0} : run_pipeline.py {1}" -f $Label, ($StepArgs -join ' '))
    # EAP=Stop + native stderr = terminating error on the FIRST warning line from
    # python (ukrainian-tts / urllib3 write to stderr even on exit 0). Scope it here.
    $prev = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    & $Python (Join-Path $Root "run_pipeline.py") @StepArgs 2>&1 | ForEach-Object {
        Write-Host $_
        Add-Content -Path $LogFile -Value $_
    }
    $code = $LASTEXITCODE
    $ErrorActionPreference = $prev
    if ($code -ne 0) { throw "$Label exited with code $code" }
    Log "--- $Label : exit 0"
}

$LlamaStopped = $false
try {
    if ($EnsureLlm) {
        if ($Auto -or $StopAfter02) {
            throw "-EnsureLlm cannot be combined with -Auto or -StopAfter02"
        }
        Log "=== EnsureLlm started ==="
        $llamaHealthUrl = if ($env:LLAMA_HEALTH_URL) { $env:LLAMA_HEALTH_URL } else { "http://127.0.0.1:10100/health" }
        function LlamaHealthOk {
            try {
                $resp = Invoke-WebRequest -UseBasicParsing -Uri $llamaHealthUrl -TimeoutSec 5
                return ($resp.StatusCode -eq 200)
            } catch { return $false }
        }
        if (LlamaHealthOk) {
            Log "=== EnsureLlm: llama-server already healthy (200 OK) ==="
        } else {
            if (-not (Test-Path $LlamaBat)) {
                throw "llama launcher not found: $LlamaBat"
            }
            if (ComfyAlive) {
                $freed = ComfyFree
                Log ("EnsureLlm: unloading ComfyUI models via POST /free: " + $(if ($freed) { "ok" } else { "failed" }))
                Start-Sleep -Seconds 3
                Log ("EnsureLlm: vram_free = {0} GiB" -f (VramFreeGiB))
            }
            $llamaProc = Get-Process llama-server -ErrorAction SilentlyContinue
            if (-not $llamaProc) {
                Log "EnsureLlm: starting llama-server ($LlamaBat)"
                Start-Process -FilePath $LlamaBat -WindowStyle Minimized
            } else {
                Log ("EnsureLlm: llama-server process already present (PID {0}), waiting for /health 200 OK" -f ($llamaProc.Id -join ','))
            }
            $deadline = (Get-Date).AddSeconds(120)
            $healthy = $false
            while ((Get-Date) -lt $deadline) {
                if (LlamaHealthOk) {
                    $healthy = $true
                    break
                }
                Start-Sleep -Seconds 3
            }
            if (-not $healthy) {
                throw "llama-server did not return 200 OK within 120s"
            }
            Log "=== EnsureLlm: llama-server healthy (200 OK) ==="
        }
    }
    if ($StopLlm) {
        Log "=== StopLlm: stopping llama-server ==="
        $llama = Get-Process llama-server -ErrorAction SilentlyContinue
        if ($llama) {
            foreach ($p in $llama) { Log ("stopping llama-server PID {0}" -f $p.Id); Stop-Process -Id $p.Id -Force }
            $LlamaStopped = $true
            Start-Sleep -Seconds 8
        } else {
            Log "llama-server not running - nothing to stop"
        }
    }
    if ($EnsureComfy) {
        Log "=== EnsureComfy: ensuring ComfyUI is running and free ==="
        if (-not (ComfyAlive)) {
            throw "ComfyUI does not answer on $Comfy - start ComfyUI first"
        }
        $freed = ComfyFree
        Log ("EnsureComfy: freeing ComfyUI memory: " + $(if ($freed) { "ok" } else { "failed" }))
        Start-Sleep -Seconds 3
        $free = VramFreeGiB
        Log ("EnsureComfy: vram_free = {0} GiB" -f $free)
        if ($free -lt 13.5) {
            throw "VRAM insufficient after freeing ComfyUI - need >= 13.5 GiB, have ${free}"
        }
    }
    Log "=== GPU handoff started (root=$Root, auto=$Auto, stopAfter02=$StopAfter02) ==="
    if (-not (Test-Path $Python)) { throw "venv python not found: $Python" }
    if (-not (Test-Path $LlamaBat)) { throw "llama launcher not found: $LlamaBat - cannot promise to bring it back" }

    # 0) BEFORE killing the LLM: if ComfyUI is down, do not take the GPU away for nothing,
    #    and do not park an interactive gate on a redirected stdin forever.
    if (-not (ComfyAlive)) { throw "ComfyUI does not answer on $Comfy - start ComfyUI first" }
    if ($Auto -and $StopAfter02) { throw "-Auto and -StopAfter02 are mutually exclusive - pick one" }
    if (-not $Auto -and -not $StopAfter02 -and [Console]::IsInputRedirected) {
        throw "eyeball gate needs an interactive console; use -Auto or -StopAfter02 for unattended runs"
    }

    # 1) stop the LLM (llama.bat has a 'pause' at the end, no supervisor, so it stays down)
    $llama = Get-Process llama-server -ErrorAction SilentlyContinue
    if ($llama) {
        foreach ($p in $llama) { Log ("stopping llama-server PID {0}" -f $p.Id); Stop-Process -Id $p.Id -Force }
        $LlamaStopped = $true
        Start-Sleep -Seconds 8
    } else {
        Log "llama-server not running - nothing to stop"
    }

    # 2) wait until the VRAM is actually back (driver reclaim is not instant).
    #    VramFreeGiB reads the driver (NVML); -1 means nvidia-smi is broken -> say so,
    #    do not blame it on low VRAM.
    $deadline = (Get-Date).AddSeconds(120)
    while ((Get-Date) -lt $deadline) {
        ComfyFree | Out-Null
        $free = VramFreeGiB
        if ($free -lt 0) { throw "nvidia-smi unavailable - cannot read VRAM from the driver (NVML)" }
        Log ("vram_free = {0} GiB (need >= {1})" -f $free, $MinVramGiB)
        if ($free -ge $MinVramGiB) { break }
        Start-Sleep -Seconds 5
    }
    if ((VramFreeGiB) -lt $MinVramGiB) { throw "VRAM never came back - aborting before any generation" }

    # 3a) step 01 first. scenes.json on disk is currently a schema-shaped doc with
    #     2 of 5 records, and 01 is the only thing that republishes it (plus
    #     full_dialogue.wav). Cheap: TTS only, no LTX.
    Run-Step "01_voice" @("--only", "01_voice")

    # 3b) cheap contract check (2 s): audio/*.wav vs the freshly written scenes.json.
    Run-Step "01b_verify_audio" @("--only", "01b_verify_audio")

    # 3c) step 02, then an EYEBALL GATE. Step 02 has never run end to end, and
    #    multi-ref Redux has no spatial binding - scene_4 (4 heroes) is where leakage shows.
    Run-Step "02_images" @("--only","02_images","--force")

    if ($StopAfter02) {
        Log "=== STOP after 02 (-StopAfter02): no LTX spent, llama comes back ==="
        Log "    gate A: characters/hero1.png  (VAE = qwen_image_vae, node 3 in both graphs)"
        Log "    gate B: images/scene_4.png    (BASELINE of the current Redux ref path)"
    } else {
        if (-not $Auto) {
            Write-Host ""
            Write-Host "  >>> GATE A: characters\hero1.png - VAE check (node 3 = qwen_image_vae)." -ForegroundColor Yellow
            Write-Host "  >>> Grey noise / washed-out colour -> stop and send the file, do NOT run LTX." -ForegroundColor Yellow
            Write-Host "  >>> GATE B: images\scene_4.png - BASELINE only. The Redux ref path is ruled" -ForegroundColor Yellow
            Write-Host "  >>> inert on Krea2 by the mentor; judge only that the graph ran, not likeness." -ForegroundColor Yellow
            Write-Host "  >>> Ctrl+C to abort, Enter to spend an hour of LTX on this look." -ForegroundColor Yellow
            Read-Host "  >>> Enter to continue" | Out-Null
        }
        Run-Step "03_video"    @("--only","03_video","--force")
        Run-Step "03b_lipsync" @("--only","03b_lipsync","--force")
        Run-Step "04_assemble" @("--only","04_assemble")
        Log "=== pipeline finished OK ==="
    }
}
catch {
    Log ("FAILED: " + $_)
    $Global:HandoffFailed = $true
}
finally {
    # 4) give the GPU back no matter how we left. ComfyUI KEEPS the last model resident
    #    (Krea2 = 12.6 GB after 02, LTX = 25 GB after 04) - llama cannot load next to it.
    if ($LlamaStopped) {
        $freed = ComfyFree
        Log ("unloading ComfyUI models before llama relaunch: " + $(if ($freed) { "ok" } else { "FAILED (ComfyUI down?)" }))
        Start-Sleep -Seconds 3
        Log ("vram_free before llama relaunch = {0} GiB" -f (VramFreeGiB))
        Log "bringing llama-server back up ($LlamaBat)"
        try { Start-Process -FilePath $LlamaBat -WindowStyle Minimized } catch { Log "could not relaunch: $_" }
        # the human asked to be told when a long run ends - they waited hours blind
        try { & (Join-Path $PSScriptRoot "notify_run.ps1") -Status $(if ($Global:HandoffFailed) {'FAILED'} else {'OK'}) -Log $LogFile } catch { Log "notify failed: $_" }
    }
    Log "log: $LogFile"
}
if ($Global:HandoffFailed) { exit 1 }
