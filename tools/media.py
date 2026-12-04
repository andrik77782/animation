"""tools/media.py — єдине джерело правди для вимірювань медіа в пайплайні.

Формула кадрів LTX (AGENTS.md §2):
    raw = ceil((duration + 0.5) * fps)  ->  frames = ((raw - 1 + 7) // 8) * 8 + 1

Усі кроки (03, 03b, 04) ІМПОРТУЮТЬ ці функції — жодної локальної копії формули,
інакше 04 обріже голос до коротшої тривалості і таймлайн поїде.

    sys.path.insert(0, str(ROOT / "tools"))
    import media
"""
import math
import os
import shutil
import subprocess
from pathlib import Path

FPS = 24

# Шляхи: змінні середовища FFMPEG_PATH / FFPROBE_PATH, потім PATH (shutil.which).
# Зашитого домашнього шляху більше немає. Якщо нічого не знайдено — None; зрозумілу
# помилку з порадою кидаємо ліниво, у момент фактичного виклику (щоб `import media`
# і `run_pipeline.py --plan` працювали й на машині без ffmpeg).
FFMPEG = os.environ.get("FFMPEG_PATH") or shutil.which("ffmpeg")
FFPROBE = os.environ.get("FFPROBE_PATH") or shutil.which("ffprobe")

COMFYUI_URL = os.environ.get("COMFYUI_URL", "http://127.0.0.1:8188")


def require_ffmpeg() -> str:
    """Повертає шлях до ffmpeg або кидає зрозумілу RuntimeError (контракт шапки)."""
    if not FFMPEG:
        raise RuntimeError(
            "ffmpeg не знайдено. Встановіть ffmpeg або задайте FFMPEG_PATH (або додайте ffmpeg у PATH)."
        )
    return FFMPEG


def ltx_frames(duration_s: float, fps: int = FPS) -> int:
    """Кадри LTX за правилом 8k+1 (з буфером +0.5 с з AGENTS.md)."""
    raw = math.ceil((float(duration_s) + 0.5) * fps)
    return ((raw - 1 + 7) // 8) * 8 + 1


def probe_duration(path) -> float:
    """Реальна тривалість медіафайлу через ffprobe. RuntimeError, якщо не вийшло."""
    p = Path(path)
    if not p.exists():
        raise RuntimeError(f"probe_duration: файла не існує: {p}")
    if not FFPROBE:
        raise RuntimeError(
            "probe_duration: ffprobe не знайдено. Встановіть ffmpeg і задайте змінну "
            "середовища FFPROBE_PATH (або покладіть ffmpeg у PATH), потім повторіть")
    r = subprocess.run(
        [FFPROBE, "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", str(p)],
        capture_output=True, text=True,
    )
    try:
        return float((r.stdout or "").strip())
    except ValueError:
        raise RuntimeError(f"probe_duration: не вдалося зняти тривалість {p}: {(r.stderr or '').strip()[:300]}")


def pcm_sha256(path) -> str:
    """SHA256 PCM-даних WAV — той самий хеш, що 01 пише у scenes.json."""
    import hashlib
    import wave

    with wave.open(str(path), "rb") as wf:
        return hashlib.sha256(wf.readframes(wf.getnframes())).hexdigest()


MIN_FREE_GIB = 13.5  # Krea2 int8 (12.6 GB) + VAE + активації; нижче цього порогу будь-який граф падає з OOM

# YuE2 background music contract: 03 генерує, 04 звіряє (той самий prompt/seed).
MUSIC_PROMPT = ("cheerful playful children's background music, ukulele, acoustic guitar, "
                "soft claps, bright and light, storybook tone")
MUSIC_SEED = 42


def vram_free_gib(comfy_base: str, try_free_first: bool = True) -> tuple:
    """(free_GiB, total_GiB) з живого ComfyUI.

    /free саме POST з тілом — GET повертає 500. Це звільняє лише те, що тримає
    сам ComfyUI; чужий процес (llama.cpp) звільнить тільки його власник.
    """
    import requests  # локальний імпорт, щоб модуль працював і без requests

    if try_free_first:
        try:
            requests.post(comfy_base.rstrip("/") + "/free",
                          json={"unload_models": True, "free_memory": True}, timeout=30)
        except Exception:
            pass
    d = requests.get(comfy_base.rstrip("/") + "/system_stats", timeout=15).json()["devices"][0]
    return d["vram_free"] / 2**30, d["vram_total"] / 2**30


def nvidia_smi_free_gib() -> tuple:
    """(free_GiB, total_GiB) з драйвера; (None, None) якщо NVML недоступний.

    Це ЄДИНЕ чесне число, бо воно бачить пам'ять чужих процесів. Поле
    system_stats.vram_free на цій машині з cudaMallocAsync бреше: тримає 0
    навіть коли драйвер звітує вільними 14+ GiB (перевірено 2026-12-01 —
    саме на цьому впав перший реальний прогін handoff).
    """
    import shutil as _sh
    import subprocess as _sp
    exe = _sh.which("nvidia-smi")
    if not exe:
        return None, None
    try:
        r = _sp.run([exe, "--query-gpu=memory.free,memory.total",
                     "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=30)
        line = (r.stdout or "").strip().splitlines()[0]
        free, total = [float(x) for x in line.split(",")[:2]]
        return round(free / 1024, 2), round(total / 1024, 2)
    except Exception:
        return None, None


def preflight_ok(comfy_base: str, min_free_gib: float = MIN_FREE_GIB,
                 wait_s: float = 20.0) -> tuple:
    """(ok, free_GiB, total_GiB). PIPELINE_ALLOW_LOW_VRAM=1 — свідомий обхід порогу."""
    import os
    import time
    # /free робимо завжди: він вириває з пам'яті сам ComfyUI (моделі кешовані).
    try:
        vram_free_gib(comfy_base)
    except Exception:
        pass
    # а порогуємо вже по драйверу — Comfy-ве vram_free бреше (див. докстринг вище).
    free, total = nvidia_smi_free_gib()
    if free is None:
        free, total = vram_free_gib(comfy_base)   # NVML мертвий -> хоч щось краще ніж нічого
    free = float(free or 0.0)
    total = float(total or 0.0)
    if os.environ.get("PIPELINE_ALLOW_LOW_VRAM") == "1":
        return True, free, total
    # server.py /free лише СТАВИТЬ прапорець у чергу (PromptQueue.set_flag), а
    # розвантаження робить воркер -> POST повертається ДО звільнення VRAM. Читати
    # NVML одразу = прочитати ще зайняту пам'ять і вбити прогін хибним "замало"
    # (02 лишає Krea2 12.6 GiB резидентно -> 03 бачить ~3 GiB). Чекаємо, доки воркер
    # реально звільнить; нормальний шлях (пам'ять вже вільна) не чекає ні секунди.
    deadline = time.time() + wait_s
    while free < min_free_gib and time.time() < deadline:
        time.sleep(1.0)
        f2, t2 = nvidia_smi_free_gib()
        if f2 is None:
            break
        free, total = f2, t2
    return free >= min_free_gib, free, total


MIN_FREE_RAM_GIB = 30.0  # YuE2: 25.28 GB 32B-енкодер йде на CPU -> має вільляжатися з запасом


def ram_free_gib() -> tuple:
    """(free_GiB, total_GiB) фізичної RAM. Windows через GlobalMemoryStatusEx (psutil у venv нема)."""
    import ctypes
    import ctypes.wintypes as wt

    class MEMORYSTATUSEX(ctypes.Structure):
        _fields_ = [("dwLength", wt.DWORD), ("dwMemoryLoad", wt.DWORD),
                    ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]

    m = MEMORYSTATUSEX()
    m.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)):
        raise RuntimeError("GlobalMemoryStatusEx не вдався")
    return m.ullAvailPhys / 2**30, m.ullTotalPhys / 2**30


def ram_preflight_ok(min_free_gib: float = MIN_FREE_RAM_GIB) -> tuple:
    """(ok, free_GiB, total_GiB). PIPELINE_ALLOW_LOW_RAM=1 — свідомий обхід (піде в своп)."""
    import os
    free, total = ram_free_gib()
    if os.environ.get("PIPELINE_ALLOW_LOW_RAM") == "1":
        return True, free, total
    return free >= min_free_gib, free, total
