# -*- coding: utf-8 -*-
"""tools/comfy.py — спільний клієнт ComfyUI для кроків пайплайну (T4).

Тут ЄДИНІ копії: die, comfy_up, load_graph, substitute, upload_file,
gate_validate, run_workflow, download_output, order_candidates. Кроки 01/02/03/03b
імпортують їх звідси — жодної локальної копії.

Адресу беремо з media.COMFYUI_URL (змінна середовища, див. .env.example).

Імпорт — плаский (`import comfy` через sys.path.insert(tools)), як і решта модулів
tools/. Ризик на майбутнє: якщо в середовищі з'явиться пакет на ім'я `comfy`
(ComfyUI сам по собі), він затінить цей модуль; на обох інтерпретаторах проєкту
зараз find_spec("comfy") -> None (перевірено техлідом).
"""
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

import requests

# tools/ у sys.path — щоб import media не залежав від того, хто завантажив comfy
sys.path.insert(0, str(Path(__file__).resolve().parent))
import media  # noqa: E402  — COMFYUI_URL + спільні вимірювання

ROOT = Path(__file__).resolve().parent.parent
VALIDATOR = ROOT / "tools" / "validate_workflow.py"
MEDIA_EXTS = (".mp4", ".webm", ".mov", ".wav", ".mp3", ".flac", ".png", ".jpg", ".jpeg", ".webp")

COMFYUI = media.COMFYUI_URL

# Мережевий збій при опитуванні /history: одиночні повторюємо, фатально на 5-й поспіль.
MAX_CONSECUTIVE_NETWORK_FAILURES = 5


def die(msg: str) -> None:
    print(f"ERROR: {msg}")
    sys.exit(1)


def comfy_up() -> bool:
    try:
        return requests.get(f"{COMFYUI}/system_stats", timeout=5).status_code == 200
    except Exception:
        return False


def load_graph(path: Path) -> dict:
    with open(path, encoding="utf-8-sig") as fh:
        wf = json.load(fh)
    if isinstance(wf, dict) and "workflow" in wf and isinstance(wf["workflow"], dict):
        wf = wf["workflow"]
    return wf


def substitute(graph: dict, mapping: dict) -> dict:
    """Плейсхолдери підставляються ЗБЕРЕЖЕННЯМ ТИПУ: `"{{X}}"` -> число, якщо int/float.

    Вбудований плейсхолдер (серед рядка) — значення екранується як JSON-рядок, бо
    лапка всередині значення інакше ламає фінальний json.loads.
    Побічний ефект (був і лишається): значення, що САМО містить `{{...}}`, дасть
    хибний unfilled-throw на фінальній перевірці.
    """
    s = json.dumps(graph, ensure_ascii=False)
    before = set(re.findall(r"\{\{(\w+)\}\}", s))
    for k, v in mapping.items():
        s = s.replace('"' + "{{" + k + "}}" + '"', json.dumps(v, ensure_ascii=False))
        s = s.replace("{{" + k + "}}", json.dumps(str(v), ensure_ascii=False)[1:-1])
    # Пропущений ключ ранiше вилiтав 400 вiд /prompt — уже ПІСЛЯ аплоадiв. Ловимо тут.
    if "{{" in s:
        raise RuntimeError(f"substitute: незаповненi плейсхолдери {sorted(before - set(mapping))}")
    return json.loads(s)


def order_candidates(pairs: list) -> list:
    """Кандидати (node_id, item) у порядку за номером вузла.

    Числові id порівнюються як числа (щоб «10» не лізло перед «6»), решта — lexicographic.
    sorted() стабільний → порядок item-ів у межах одного вузла зберігається.
    """
    def key(p):
        nid = str(p[0])
        return (0, int(nid), "") if nid.isdigit() else (1, 0, nid)
    return sorted(pairs, key=key)


def upload_file(path: Path) -> str:
    """ComfyUI приймає зображення й аудіо через /upload/image; файл падає в input/."""
    with open(path, "rb") as f:
        r = requests.post(f"{COMFYUI}/upload/image", files={"image": (path.name, f)},
                           data={"overwrite": "true"}, timeout=120)
    r.raise_for_status()
    return r.json()["name"]


def download_output(fname: str, subfolder: str, ftype: str, output_dir: Path, prefix: str) -> Path:
    url = f"{COMFYUI}/view?" + urllib.parse.urlencode(
        {"filename": fname, "subfolder": subfolder, "type": ftype})
    target = output_dir / f"{prefix}_{fname}"
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_name(target.name + ".part")
    try:
        with urllib.request.urlopen(url, timeout=300) as resp, open(part, "wb") as fo:
            shutil.copyfileobj(resp, fo)
        os.replace(part, target)
    except BaseException:
        try:
            part.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    print(f"  [OK] saved {target}")
    return target


def gate_validate(graph_path: Path):
    r = subprocess.run(
        [sys.executable, str(VALIDATOR), "--wf", str(graph_path), "--server", COMFYUI, "--quiet"],
        capture_output=True,
        text=True,
    )
    if r.returncode != 0:
        print((r.stdout or "") + (r.stderr or ""))
        die(f"validate_workflow gate FAILED for {graph_path.name}")
    print(f"  [gate] {graph_path.name}: OK")


def interrupt(pid) -> None:
    """Best-effort POST /interrupt перед тим, як кинути помилку.

    Тіло — саме `prompt_id`: сервер (server.py, v0.46.4) читає з POST-тіла лише
    `prompt_id` і за нього знаходить завдання в черзі. `node_id` він НЕ читає,
    а без `prompt_id` падає у глобальний `interrupt_processing()`. Старі версії
    ComfyUI тіло просто ігнорували, тому `prompt_id` безпечний в обидва боки.
    pid може бути None (Ctrl-C під час POST /prompt, завдання ще не створене) —
    тоді переривати нічого і ми нічого не шлемо (глобальний інтерач не б'ємо).
    """
    if not pid:
        return
    try:
        requests.post(f"{COMFYUI}/interrupt", json={"prompt_id": pid}, timeout=10)
        print(f"  [interrupt] надіслано для {pid}")
    except Exception as e:
        print(f"  [interrupt] не вдалося для {pid}: {e}")


def run_workflow(wf: dict, output_dir: Path, prefix: str, wait_timeout: int = 5400,
                 exts: tuple = MEDIA_EXTS) -> list:
    """Посилає workflow на ComfyUI, чекає, завантажує медіа. Без тихих стабів.

    Мережеві збої /history: одиночні повторюємо (poll 3 c), фатально після
    MAX_CONSECUTIVE_NETWORK_FAILURES поспіль. При таймауті та Ctrl-C — /interrupt,
    потім кидаємо вихідну помилку (TimeoutError→TimeoutError, KeyboardInterrupt→
    KeyboardInterrupt; execution_error не інтерачу — завдання вже завершилось).
    """
    pid = None
    try:
        r = requests.post(f"{COMFYUI}/prompt", json={"prompt": wf}, timeout=30)
        r.raise_for_status()
        pid = r.json()["prompt_id"]
    except KeyboardInterrupt:
        interrupt(pid)   # pid ще None — завдання не створене; просто вихід
        raise
    print(f"  ComfyUI prompt_id: {pid}")

    fails = 0
    try:
        deadline = time.time() + wait_timeout
        while time.time() < deadline:
            try:
                h = requests.get(f"{COMFYUI}/history/{pid}", timeout=10).json()
                fails = 0
            except (requests.RequestException, ValueError) as e:
                fails += 1
                print(f"  [network] /history не відповів ({fails}/{MAX_CONSECUTIVE_NETWORK_FAILURES}): {e}")
                if fails >= MAX_CONSECUTIVE_NETWORK_FAILURES:
                    interrupt(pid)
                    raise RuntimeError(
                        f"run_workflow: {MAX_CONSECUTIVE_NETWORK_FAILURES} невдалих відповідей "
                        f"/history поспіль для {pid}") from e
                time.sleep(3)
                continue
            if pid in h:
                entry = h[pid]
                status = entry.get("status", {})
                if status.get("status_str") == "error" or (not status.get("completed") and "messages" in status):
                    for m in status.get("messages", []):
                        if m and m[0] == "execution_error":
                            raise RuntimeError(f"ComfyUI error: {m[1].get('exception_message', m)}")
                    raise RuntimeError(f"ComfyUI error (status=error): {status.get('messages')}")
                pairs = []
                for node_id, node in entry.get("outputs", {}).items():
                    for key in ("images", "gifs", "audio"):
                        for item in node.get(key, []):
                            name = item.get("filename") or ""
                            if name and name.lower().endswith(exts):
                                pairs.append((node_id, item))
                ordered = order_candidates(pairs)
                if len(ordered) > 1:
                    print(f"  [info] медіа-кандидатів кілька ({len(ordered)}) — беремо першого за номером вузла:")
                    for node_id, item in ordered:
                        print(f"          node {node_id}: {item['filename']}")
                files = [download_output(item["filename"], item.get("subfolder", ""),
                           item.get("type", "output"), output_dir, prefix)
                         for node_id, item in ordered]
                if files:
                    return files
                if status.get("completed"):
                    raise RuntimeError("Workflow finished but no media outputs found.")
            time.sleep(3)
    except KeyboardInterrupt:
        interrupt(pid)
        raise
    interrupt(pid)
    raise TimeoutError(f"ComfyUI task {pid} timed out after {wait_timeout}s")
