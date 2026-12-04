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
    [switch]$EnsureComfy,
    [int]$ComfyBootTimeoutSec = 300,
    [string]$ComfyPython = "C:\Users\andri\AppData\Local\Comfy-Desktop\ComfyUI-Installs\ComfyUI\ComfyUI\.venv\Scripts\python.exe",
    [string]$ComfyRoot = "C:\Users\andri\AppData\Local\Comfy-Desktop\ComfyUI-Installs\ComfyUI\ComfyUI",
    [string]$ComfySharedDir = "C:\Users\andri\AppData\Local\Comfy-Desktop\ComfyUI-Shared",
    [string]$ComfyModelPathsConfig = ""
)

$ErrorActionPreference = "Stop"

try {
    [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
    $OutputEncoding = [System.Text.Encoding]::UTF8
} catch {}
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

# Start-Process on '<venv>\Scripts\python.exe' returns the venv REDIRECTOR, which spawns
# the real interpreter as a child: the child is the one that binds 8188 and holds the CUDA
# context. Stopping only the recorded PID orphans that child, so kill the whole tree.
function Stop-ProcessTree {
    param([int]$ProcessId)
    try { & taskkill /PID $ProcessId /T /F 2>&1 | Out-Null } catch { }
    try { Stop-Process -Id $ProcessId -Force -ErrorAction SilentlyContinue } catch { }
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

# -EnsureLlm / -EnsureComfy are HANDOFF-ONLY modes: they move the GPU to the requested
# owner, prove the handover with NVML and exit. They must never fall through into the
# pipeline - a fall-through used to stop the LLM and start rendering the whole film
# from a mere "start the LLM" call (logs/handoff_20261203T185028Z.log).
$Global:HandoffFailed = $false
try {
    if ($EnsureLlm -and $EnsureComfy) { throw "-EnsureLlm and -EnsureComfy are mutually exclusive" }
    if ($StopLlm -and ($EnsureLlm -or $EnsureComfy)) { throw "-StopLlm cannot be combined with -EnsureLlm or -EnsureComfy" }
    if (($EnsureLlm -or $EnsureComfy -or $StopLlm) -and ($Auto -or $StopAfter02)) {
        throw "-EnsureLlm / -EnsureComfy / -StopLlm cannot be combined with -Auto or -StopAfter02 (handoff-only modes never run the pipeline)"
    }
    # 'powershell -File script.ps1 -Typo' does NOT fail parameter binding: the unknown
    # parameter is dropped into $args and the script runs anyway. A misspelled -EnsureComfy
    # would then fall through into the FULL pipeline (killing llama first), so refuse every
    # stray argument here instead of trusting the binder.
    if ($args.Count -gt 0) {
        throw ("unrecognised arguments: " + ($args -join ' ') + " - check the flag names (handoff-only: -EnsureLlm / -EnsureComfy)")
    }
} catch {
    # the guards run BEFORE the main try/finally - log them so every failure leaves a trace
    # in the handoff log and the caller always gets exit 1, not just a raw exception.
    Log ("FAILED: " + $_)
    exit 1
}

$LlamaStopped = $false
try {
    if ($EnsureLlm) {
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
            # no handover happened, so the floor does NOT apply here: llama legitimately
            # owns the VRAM. Still read the driver, so the log states the truth instead
            # of implying that an NVML-proven switch took place.
            Log ("EnsureLlm: vram_free = {0} GiB (llama already owns the card)" -f (VramFreeGiB))
        } else {
            if (-not (Test-Path $LlamaBat)) {
                throw "llama launcher not found: $LlamaBat"
            }
            # ComfyUI keeps its last model resident (Krea2 12.6 GB, LTX 27 GB) and POST /free
            # cannot touch memory owned by another process. Wait for the DRIVER to hand the
            # VRAM back before llama starts, otherwise llama-server never reaches /health 200.
            $vramDeadline = (Get-Date).AddSeconds(180)
            $vramFree = -1
            while ((Get-Date) -lt $vramDeadline) {
                if (ComfyAlive) { ComfyFree | Out-Null }
                $vramFree = VramFreeGiB
                if ($vramFree -lt 0) { throw "nvidia-smi unavailable - cannot read VRAM from the driver (NVML)" }
                Log ("EnsureLlm: vram_free = {0} GiB (need >= {1} for llama-server)" -f $vramFree, $MinVramGiB)
                if ($vramFree -ge $MinVramGiB) { break }
                Start-Sleep -Seconds 5
            }
            if ($vramFree -lt $MinVramGiB) {
                throw "VRAM still under the floor for llama-server - need >= $MinVramGiB GiB, have $vramFree"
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
        Log "=== EnsureLlm: GPU handed to llama-server, pipeline not started ==="
        return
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
        Log "=== StopLlm: GPU released, pipeline not started ==="
        return
    }
    if ($EnsureComfy) {
        Log "=== EnsureComfy: handing the GPU to ComfyUI ==="
        # initialise here, so 'finally' can clean up a headless server we started even when
        # the VRAM floor (step 3) is what fails.
        $comfyProc = $null
        # the Electron UI can spawn its own server on 8188 at any moment - say so loudly,
        # but only when we are actually about to start our own, otherwise it is pure noise.
        if (-not (ComfyAlive)) {
            $desktopProc = Get-Process -Name "Comfy Desktop" -ErrorAction SilentlyContinue
            if ($desktopProc) {
                Log ("EnsureComfy: WARNING - Comfy Desktop UI is open (PID {0}); it may start its own server and fight for port 8188" -f ($desktopProc.Id -join ','))
            }
        }
        # 1) whoever holds the card now has to let go first: llama-server pins ~14 GiB and
        #    POST /free CANNOT free memory owned by ANOTHER process. The old version polled
        #    with llama alive and saw 0.4 GiB (logs/handoff_20261203T185031Z.log).
        $llama = Get-Process llama-server -ErrorAction SilentlyContinue
        if ($llama) {
            foreach ($p in $llama) { Log ("EnsureComfy: stopping llama-server PID {0}" -f $p.Id); Stop-Process -Id $p.Id -Force }
            $LlamaStopped = $true
            Start-Sleep -Seconds 8
        } else {
            Log "EnsureComfy: llama-server not running - nothing to stop"
        }
        # 2) ComfyUI itself: start the SERVER headless (no Electron window, no Comfy Desktop UI).
        if (-not (ComfyAlive)) {
            if (-not (Test-Path $ComfyPython)) { throw "ComfyUI python not found: $ComfyPython" }
            $comfyMain = Join-Path $ComfyRoot "main.py"
            if (-not (Test-Path $comfyMain)) { throw "ComfyUI main.py not found: $comfyMain" }
            # the extra-model-paths yaml is what makes the SHARED model folders visible
            # (checkpoints/diffusion_models/vae live in ComfyUI-Shared\models, the install
            # dir only has put_checkpoints_here). Without it every graph says "model not found".
            if (-not $ComfyModelPathsConfig) {
                $mpDir = Join-Path $env:APPDATA "Comfy Desktop\instance-model-paths"
                $mpFile = Get-ChildItem -Path $mpDir -Filter "inst-*.yaml" -ErrorAction SilentlyContinue |
                    Sort-Object LastWriteTime -Descending | Select-Object -First 1
                if ($mpFile) { $ComfyModelPathsConfig = $mpFile.FullName }
            }
            if (-not $ComfyModelPathsConfig -or -not (Test-Path $ComfyModelPathsConfig)) {
                throw "ComfyUI extra model paths yaml not found - the shared models would be invisible"
            }
            $inDir = Join-Path $ComfySharedDir "input"
            $outDir = Join-Path $ComfySharedDir "output"
            New-Item -ItemType Directory -Force -Path $inDir, $outDir | Out-Null
            $headlessOut = Join-Path $LogDir "comfyui_headless_$stamp.log"
            $headlessErr = Join-Path $LogDir "comfyui_headless_${stamp}.err.log"
            # one string with explicit quotes: Start-Process joins an array with spaces and
            # would split "Comfy Desktop" in the yaml path into two arguments.
            $argLine = '-s "' + $comfyMain + '" --listen 127.0.0.1 --port 8188 --enable-manager' +
                ' --disable-dynamic-vram --reserve-vram 1.5' +
                ' --extra-model-paths-config "' + $ComfyModelPathsConfig + '"' +
                ' --input-directory "' + $inDir + '" --output-directory "' + $outDir + '"'
            $comfyProc = $null
            try {
                Log ("EnsureComfy: ComfyUI down - launching HEADLESS: {0} {1}" -f $ComfyPython, $argLine)
                $comfyProc = Start-Process -FilePath $ComfyPython -ArgumentList $argLine -WorkingDirectory $ComfyRoot `
                    -WindowStyle Hidden -RedirectStandardOutput $headlessOut -RedirectStandardError $headlessErr -PassThru
                Log ("EnsureComfy: headless ComfyUI PID {0}, stdout -> {1}, stderr -> {2}" -f $comfyProc.Id, $headlessOut, $headlessErr)
                $bootDeadline = (Get-Date).AddSeconds($ComfyBootTimeoutSec)
                while ((Get-Date) -lt $bootDeadline) {
                    if (ComfyAlive) { break }
                    if ($comfyProc.HasExited) {
                        # ExitCode reads $null on this PowerShell (5.1.26100) - point at the log
                        throw ("headless ComfyUI exited before answering - see {0}" -f $headlessErr)
                    }
                    Start-Sleep -Seconds 5
                }
                if (-not (ComfyAlive)) {
                    throw "ComfyUI did not answer on $Comfy within $ComfyBootTimeoutSec s after headless launch"
                }
            } catch {
                # never leave the child behind: it would hold 8188 AND a CUDA context, and the
                # llama that 'finally' relaunches would have no VRAM left to load into.
                if ($comfyProc -and -not $comfyProc.HasExited) {
                    Log ("EnsureComfy: killing orphaned headless ComfyUI tree (PID {0})" -f $comfyProc.Id)
                    Stop-ProcessTree -ProcessId $comfyProc.Id
                }
                throw
            }
            if ($comfyProc.HasExited) {
                Log "EnsureComfy: WARNING - our headless child exited; the server answering on $Comfy was started by someone else"
            } else {
                Log ("EnsureComfy: headless ComfyUI is up (PID {0})" -f $comfyProc.Id)
            }
        } else {
            Log "EnsureComfy: ComfyUI already answers on $Comfy"
        }
        # 3) same NVML poll as the pipeline path: reclaim after POST /free is not instant
        #    and one early sample false-aborts a run that is fine five seconds later.
        $deadline = (Get-Date).AddSeconds(180)
        $free = -1
        while ((Get-Date) -lt $deadline) {
            ComfyFree | Out-Null
            $free = VramFreeGiB
            if ($free -lt 0) { throw "nvidia-smi unavailable - cannot read VRAM from the driver (NVML)" }
            Log ("EnsureComfy: vram_free = {0} GiB (need >= {1})" -f $free, $MinVramGiB)
            if ($free -ge $MinVramGiB) { break }
            Start-Sleep -Seconds 5
        }
        if ($free -lt $MinVramGiB) {
            $owner = if ($comfyProc) { " (we started headless ComfyUI PID $($comfyProc.Id))" } else { "" }
            throw "VRAM still under the floor after freeing ComfyUI - need >= $MinVramGiB GiB, have $free$owner"
        }
        Log ("=== EnsureComfy: ready - ComfyUI owns the GPU (vram_free = {0} GiB), pipeline not started ===" -f $free)
        return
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
    # Handoff-only modes (-EnsureLlm / -EnsureComfy / -StopLlm) are terminal: on success the
    # card stays with the owner they chose (a -StopLlm that relaunches llama releases nothing,
    # and a successful -EnsureComfy must not have the VRAM stolen back). Only a FAILED handoff
    # restores the LLM, so the operator is never left with no owner at all. The pipeline path
    # (-Auto / -StopAfter02 / no flags) always gets llama back.
    # a FAILED -EnsureComfy may already have started the headless server; it must not
    # survive into the llama relaunch below - two owners cannot share a 15.89 GiB card.
    if ($Global:HandoffFailed -and $comfyProc -and -not $comfyProc.HasExited) {
        Log ("cleaning up headless ComfyUI tree (PID {0}) after the failed handoff" -f $comfyProc.Id)
        Stop-ProcessTree -ProcessId $comfyProc.Id
        Start-Sleep -Seconds 3
    }
    $handoffOnly = $EnsureLlm -or $EnsureComfy -or $StopLlm
    $restoreLlm = $LlamaStopped -and ((-not $handoffOnly) -or $Global:HandoffFailed)
    if ($restoreLlm) {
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
