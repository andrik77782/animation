"""tools/runlog.py — детальний лог для автономного прогону пайплайну.

Пише ОДНОЧАСНО:
  logs/pipeline_<UTC>.log     — людиночитабний, кожен рядок з таймстампом і тегом кроку
                                (сюди стікається stdout+stderr усіх підскриптів)
  logs/pipeline_<UTC>.json    — структуровані події для машинного аналізу
  logs/latest.log|.json       — копія останнього прогону (щоб мати стабільний шлях)

Запуск без мене (llama-server вимкнено, VRAM вільний):
    python run_pipeline.py --force
Потім llama-server угору -> аналiз по logs/latest.json.
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

# tools/ у sys.path — щоб import media не залежав від того, хто викликав runlog
# (run_pipeline.py вставляє його сам, але прямий виклик runlog — вже ні).
sys.path.insert(0, str(Path(__file__).resolve().parent))
import media  # noqa: E402  — єдине джерело правди для ffmpeg/ffprobe
from workspace import REPO_ROOT, resolve as resolve_workspace  # noqa: E402

ROOT = REPO_ROOT  # скрипти та .venv живуть у корені репозиторію


def sha256_12(path) -> str:
    p = Path(path)
    if not p.exists():
        return ""
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()[:12]


def probe(path) -> dict:
    """{duration, streams} через ffprobe; {} якщо не вийшло (не валимо прогін)."""
    p = Path(path)
    if not p.exists():
        return {}
    try:
        r = subprocess.run(
            [media.FFPROBE, "-v", "error", "-show_entries",
             "format=duration:stream=codec_type,codec_name,width,height,r_frame_rate,nb_frames",
             "-of", "json", str(p)],
            capture_output=True, text=True, timeout=60,
        )
        j = json.loads(r.stdout or "{}")
        return {
            "duration": round(float(j.get("format", {}).get("duration", 0) or 0), 3),
            "streams": [
                {k: v for k, v in s.items() if k in ("codec_type", "codec_name", "width", "height", "r_frame_rate", "nb_frames")}
                for s in j.get("streams", [])
            ],
        }
    except Exception as e:
        return {"error": str(e)[:200]}



def env_snapshot(comfy_base="http://127.0.0.1:8188") -> dict:
    """Що бачить машина перед важким прогоном — VRAM, ComfyUI, версії."""
    import shutil as _sh
    import subprocess as _sp
    import sys

    snap = {"python": sys.version.split()[0], "venv": sys.prefix}
    try:
        import requests
        d = requests.get(comfy_base.rstrip("/") + "/system_stats", timeout=15).json()
        dev = d["devices"][0]
        snap["comfyui"] = d.get("system", {}).get("comfyui_version")
        snap["vram_free_gib"] = round(dev["vram_free"] / 2**30, 2)
        snap["vram_total_gib"] = round(dev["vram_total"] / 2**30, 2)
        snap["torch_vram_total_gib"] = round(dev.get("torch_vram_total", 0) / 2**30, 2)
    except Exception as e:
        snap["comfyui_error"] = str(e)[:200]
    exe = _sh.which("nvidia-smi")
    if exe:
        try:
            r = _sp.run([exe, "--query-compute-apps=pid,used_memory,process_name",
                         "--format=csv,noheader"], capture_output=True, text=True, timeout=30)
            snap["gpu_processes"] = [(r.stdout or "").strip()]
        except Exception as e:
            snap["nvidia_smi_error"] = str(e)[:200]
    return snap


class RunLogger:
    def __init__(self, tag="pipeline", ws=None):
        self.ws = ws or resolve_workspace()
        self.log_dir = self.ws.logs_dir
        self.log_dir.mkdir(parents=True, exist_ok=True)
        ts = time.strftime("%Y%m%d_%H%M%SZ", time.gmtime())
        self.tag = tag
        self.ts = ts
        self.text_path = self.log_dir / f"{tag}_{ts}.log"
        self.json_path = self.log_dir / f"{tag}_{ts}.json"
        self.events = []
        self._fh = open(self.text_path, "a", encoding="utf-8", buffering=1)

    # --- low level -----------------------------------------------------------
    def _stamp(self):
        return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    def line(self, step, msg, level="info", echo=True, **fields):
        extra = ("  " + " ".join(f"{k}={v}" for k, v in fields.items())) if fields else ""
        line = f"{self._stamp()} [{step}][{level.upper():5}] {msg}{extra}"
        self._fh.write(line + "\n")
        if echo:
            print(line, flush=True)
        return line

    def event(self, step, event, **fields):
        e = {"ts": self._stamp(), "step": step, "event": event}
        e.update(fields)
        self.events.append(e)
        return e

    # --- запуск дочірнього скрипта зі стрімінгом виводу ----------------------
    def run(self, step, script, args=None, cwd=None):
        args = list(args or [])
        cwd = str(cwd or ROOT)
        script_path = str(ROOT / script) if not os.path.isabs(script) else script
        python = os.environ.get("PIPELINE_PYTHON") or str(ROOT / ".venv" / "Scripts" / "python.exe")
        if not Path(python).exists():
            python = sys.executable
        cmd = [python, script_path] + args
        self.line(step, f"$ {' '.join(cmd)}")
        self.event(step, "start", cmd=cmd, args=args)

        env = dict(os.environ, PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8")
        t0 = time.time()
        proc = subprocess.Popen(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, encoding="utf-8", errors="replace", env=env)
        tail = []
        for raw in proc.stdout:
            line = raw.rstrip("\n")
            tail.append(line)
            if len(tail) > 60:
                tail.pop(0)
            # рядки дочірнього процесу вже містять свій зміст — лише тегуємо їх часом і кроком
            self.line(step, "  | " + line, echo=True)
        proc.wait()
        dur = round(time.time() - t0, 1)
        lvl = "info" if proc.returncode == 0 else "error"
        self.line(step, f"exit={proc.returncode} тривалість={dur}s", level=lvl)
        self.event(step, "finish", exit_code=proc.returncode, seconds=dur, tail=tail[-25:])
        return proc.returncode

    # --- підсумок ------------------------------------------------------------
    def check(self, step, rel_path, expect=True, expect_dur=None, tol=0.05):
        p = self.ws.root / rel_path
        exists = p.exists()
        info = probe(p) if exists else {}
        rec = {"path": rel_path, "exists": exists,
               "bytes": p.stat().st_size if exists else 0,
               "sha256_12": sha256_12(p) if exists else "",
               "duration": info.get("duration"), "streams": info.get("streams", [])}
        ok = bool(exists) == bool(expect)
        if ok and expect_dur is not None and rec["duration"] is not None:
            # Наявнiсть файлу ще не DoD: cartoon.mp4 вiд старого прогону «зеленiв», поки мав бути 14.875 s.
            if abs(rec["duration"] - expect_dur) > tol:
                ok = False
                self.line(step, f"BAD {rel_path}: dur={rec['duration']} != {expect_dur:.3f}+-{tol}",
                          level="error")
        self.line(step, f"{'OK ' if ok else 'BAD'} {rel_path}", level="info" if ok else "error",
                  **{k: v for k, v in (("bytes", rec["bytes"]), ("sha", rec["sha256_12"]), ("dur", rec["duration"])) if v})
        self.event(step, "artifact", ok=ok, **rec)
        return ok

    def finish(self, status):
        out = {"tag": self.tag, "started_utc": self.ts, "finished_utc": time.strftime("%Y%m%d_%H%M%SZ", time.gmtime()),
               "status": status, "events": self.events}
        self._fh.close()
        with open(self.json_path, "w", encoding="utf-8") as f:
            json.dump(out, f, indent=2, ensure_ascii=False)
        for ext in (".log", ".json"):
            shutil.copyfile(str(self.text_path if ext == ".log" else self.json_path), str(self.log_dir / f"latest{ext}"))
        print(f"\nLOG: {self.text_path}\nJSON: {self.json_path}\n(копії: {self.log_dir / 'latest.log'}, {self.log_dir / 'latest.json'})")
        return out
