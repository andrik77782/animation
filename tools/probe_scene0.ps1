# probe_scene0.ps1 - скоупена проба 03 на ОДНІЙ сцені, з гарантованим поверненням llama.
# Не gpu_handoff.ps1: run_pipeline EXPECT["03_video"] = усi 5 вiдео -> хибний FAILED на скоупенiй пробi.
$ErrorActionPreference = "Continue"

try {
    [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
    $OutputEncoding = [System.Text.Encoding]::UTF8
} catch {}
$Root    = Split-Path -Parent $PSScriptRoot
$Python  = Join-Path $Root ".venv\Scripts\python.exe"
$Comfy   = "http://127.0.0.1:8188"
$LlamaBat = if ($env:LLAMA_BAT) { $env:LLAMA_BAT } else { "C:\llama-cpp\llama.bat" }
$Log     = Join-Path $Root ("logs\probe_scene0_" + (Get-Date).ToUniversalTime().ToString("yyyyMMddTHHmmssZ") + ".log")
function Log($m) { $l = "{0} | {1}" -f (Get-Date).ToString("yyyy-MM-dd HH:mm:ss"), $m; Write-Host $l; Add-Content -Path $Log -Value $l }
$started = Get-Date
$LlamaStopped = $false
try {
    if (-not (Test-Path $Python))  { throw "venv python not found" }
    if (-not (Test-Path $LlamaBat)) { throw "llama.bat not found - cannot promise to bring it back" }
    try { Invoke-RestMethod -Uri "$Comfy/system_stats" -TimeoutSec 15 | Out-Null } catch { throw "ComfyUI does not answer on $Comfy" }
    $llama = Get-Process llama-server -ErrorAction SilentlyContinue
    if ($llama) { foreach ($p in $llama) { Log ("stopping llama-server PID {0}" -f $p.Id); Stop-Process -Id $p.Id -Force }; $LlamaStopped = $true; Start-Sleep -Seconds 8 }
    else { Log "llama-server not running - nothing to stop" }
    Log "--- probe: 03_comfy_runner.py --only-video --force --scene 0"
    & $Python (Join-Path $Root "03_comfy_runner.py") --only-video --force --scene 0 2>&1 | ForEach-Object { Write-Host $_; Add-Content -Path $Log -Value $_ }
    $code = $LASTEXITCODE
    Log "--- probe exit code = $code"
    if ($code -ne 0) { throw "probe exited with code $code" }
    Log "=== probe OK ==="
}
catch { Log ("FAILED: " + $_); $Global:ProbeFailed = $true }
finally {
    if ($LlamaStopped) {
        try { Invoke-RestMethod -Method Post -Uri "$Comfy/free" -Body '{"unload_models":true,"free_memory":true}' -ContentType "application/json" -TimeoutSec 20 | Out-Null; Log "ComfyUI /free: ok" } catch { Log "ComfyUI /free FAILED" }
        Start-Sleep -Seconds 3
        Log "bringing llama-server back up"
        try { Start-Process -FilePath $LlamaBat -WindowStyle Minimized } catch { Log "could not relaunch: $_" }
    }
    Log ("wall clock = {0:n0} s" -f ((Get-Date) - $started).TotalSeconds)
    Log ("log: $Log")
}
if ($Global:ProbeFailed) { exit 1 }
