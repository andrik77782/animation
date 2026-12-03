# -*- coding: utf-8 -*-
"""tools/ask_coder.py — запуск автономного кодера OpenCode (Qwen 3.8 Flash).

Послідовність:
1. Перевірка, що файл завдання (за замовчуванням TASK_SPEC.md) існує й не порожній.
2. Перевірка .gitignore для важких медіа-тек і створення git-чекпоінта.
3. Гарантія активного llama-server (200 OK на /health) через tools/gpu_handoff.ps1 -EnsureLlm.
4. Запуск `opencode-cli.exe run --auto "Прочитай TASK_SPEC.md і виконай"` з таймаутом,
   stdin=DEVNULL, PYTHONUTF8=1 та завершенням дерева процесів у разі таймауту.
5. Вивід `git diff --stat` і `git status --short`.
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SPEC = "TASK_SPEC.md"
DEFAULT_AGENT = "build"
DEFAULT_TIMEOUT = 600
DEFAULT_HEALTH_URL = "http://127.0.0.1:10100/health"
HEAVY_MEDIA_DIRS = ("audio", "images", "videos", "output", "characters", "models")


def _default_opencode_candidates() -> list[Path]:
    local_app = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local"))
    return [
        local_app / "Programs" / "OpenCode Rune" / "opencode-cli.exe",
        local_app / "Programs" / "OpenCode" / "opencode-cli.exe",
        Path.home() / ".opencode" / "bin" / "opencode.exe",
        Path.home() / ".local" / "bin" / "opencode.exe",
    ]


def find_opencode_bin(explicit: str | None = None) -> str:
    """Знайти виконуваний файл OpenCode CLI."""
    candidates: list[str] = []
    if explicit:
        candidates.append(explicit)
    env_bin = os.environ.get("OPENCODE_BIN")
    if env_bin:
        candidates.append(env_bin)

    for raw in candidates:
        p = Path(raw)
        if p.is_file():
            return str(p)
        resolved = shutil.which(raw)
        if resolved:
            return resolved

    for name in ("opencode", "opencode-cli", "opencode-cli.exe"):
        resolved = shutil.which(name)
        if resolved:
            return resolved

    for p in _default_opencode_candidates():
        if p.is_file():
            return str(p)

    raise FileNotFoundError(
        "Не знайдено OpenCode CLI (перевірено OPENCODE_BIN, PATH і стандартні теки OpenCode Rune)."
    )


def _run_git(root: Path, args: list[str], check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *args],
        cwd=str(root),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=check,
    )


def ensure_media_ignored(root: Path, dirs: tuple[str, ...] = HEAVY_MEDIA_DIRS) -> None:
    """Переконатися, що важкі медіа-теки ігноруються в .gitignore до git add -A."""
    missing: list[str] = []
    for d in dirs:
        probe = f"{d}/__gitignore_probe__.bin"
        res = _run_git(root, ["check-ignore", "--no-index", "-q", probe], check=False)
        if res.returncode != 0:
            missing.append(d)
    if missing:
        raise RuntimeError(
            "Важкі медіа-теки не ігноруються у .gitignore: "
            + ", ".join(missing)
            + ". Додай їх у .gitignore перед git-чекпоінтом."
        )


def git_checkpoint(root: Path) -> tuple[bool, str]:
    """Створити git-чекпоінт перед запуском кодера. Повертає (created, commit_sha)."""
    ensure_media_ignored(root)
    status = _run_git(root, ["status", "--porcelain"]).stdout.strip()
    if status:
        _run_git(root, ["add", "-A"])
        staged = _run_git(root, ["diff", "--cached", "--name-only"]).stdout.strip()
        if staged:
            stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
            _run_git(root, ["commit", "-m", f"chore(checkpoint): before ask_coder {stamp}"])
            sha = _run_git(root, ["rev-parse", "--short", "HEAD"]).stdout.strip()
            return True, sha
    head = _run_git(root, ["rev-parse", "--short", "HEAD"], check=False)
    return False, (head.stdout.strip() if head.returncode == 0 else "")


def check_llama_health(health_url: str = DEFAULT_HEALTH_URL, timeout: float = 5.0) -> bool:
    """Повернути True, якщо llama-server відповідає 200 OK на /health."""
    try:
        req = urllib.request.Request(health_url, method="GET")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return getattr(resp, "status", resp.getcode()) == 200
    except (urllib.error.URLError, TimeoutError, OSError):
        return False


def ensure_llama_server(root: Path, health_url: str = DEFAULT_HEALTH_URL) -> None:
    """Гарантувати активність llama-server через tools/gpu_handoff.ps1 -EnsureLlm."""
    handoff = root / "tools" / "gpu_handoff.ps1"
    if not handoff.is_file():
        raise FileNotFoundError(f"Не знайдено скрипт: {handoff}")

    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["LLAMA_HEALTH_URL"] = health_url

    res = subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(handoff),
            "-EnsureLlm",
        ],
        cwd=str(root),
        stdin=subprocess.DEVNULL,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        # -EnsureLlm can legitimately take ~5 min (180 s NVML floor + 120 s /health);
        # 180 s here used to kill the handoff mid-flight and leave llama half-started.
        timeout=420,
    )
    if res.stdout:
        print(res.stdout.rstrip())
    if res.stderr:
        print(res.stderr.rstrip(), file=sys.stderr)
    if res.returncode != 0:
        raise RuntimeError(f"gpu_handoff.ps1 -EnsureLlm завершився з кодом {res.returncode}")

    if not check_llama_health(health_url):
        raise RuntimeError(f"llama-server не повернув 200 OK на {health_url}")


def build_opencode_cmd(
    opencode_bin: str,
    spec_rel: str = DEFAULT_SPEC,
    agent: str | None = DEFAULT_AGENT,
    model: str | None = None,
) -> list[str]:
    """Сформувати команду запуску `opencode run --auto`."""
    prompt = f"Прочитай {spec_rel} і виконай"
    cmd = [opencode_bin, "run", "--auto"]
    if agent:
        cmd.extend(["--agent", agent])
    if model:
        cmd.extend(["--model", model])
    cmd.append(prompt)
    return cmd


def terminate_process_tree(proc: subprocess.Popen) -> None:
    """Надійно завершити процес і всі його дочірні процеси (Windows/POSIX)."""
    if proc.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
    else:
        proc.kill()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=5)


def run_opencode(
    cmd: list[str],
    root: Path,
    timeout: int,
    log_path: Path | None = None,
) -> int:
    """Запустити OpenCode CLI з таймаутом, stdin=DEVNULL, UTF-8 і потоковим логом."""
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"

    popen_kwargs: dict = {
        "cwd": str(root),
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.STDOUT,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "env": env,
    }
    if os.name == "nt" and hasattr(subprocess, "CREATE_NEW_PROCESS_GROUP"):
        popen_kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP

    if log_path is not None:
        log_path.parent.mkdir(parents=True, exist_ok=True)

    proc = subprocess.Popen(cmd, **popen_kwargs)
    log_file = open(log_path, "w", encoding="utf-8", errors="replace") if log_path else None

    def _pump() -> None:
        assert proc.stdout is not None
        for line in proc.stdout:
            sys.stdout.write(line)
            sys.stdout.flush()
            if log_file is not None:
                log_file.write(line)
                log_file.flush()

    reader = threading.Thread(target=_pump, daemon=True)
    reader.start()

    try:
        try:
            rc = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            msg = f"\n[ask_coder] TIMEOUT після {timeout}s — завершую дерево процесів (PID {proc.pid})\n"
            sys.stderr.write(msg)
            if log_file is not None:
                log_file.write(msg)
                log_file.flush()
            terminate_process_tree(proc)
            reader.join(timeout=3)
            return 124

        reader.join(timeout=5)
        return rc
    finally:
        if proc.stdout is not None:
            proc.stdout.close()
        if log_file is not None:
            log_file.close()


def print_git_summary(root: Path) -> None:
    """Вивести git diff --stat та короткий git status після завершення кодера."""
    print("\n=== git diff --stat ===")
    diff = _run_git(root, ["diff", "--stat"], check=False)
    print(diff.stdout.rstrip() if diff.stdout.strip() else "(немає змін у відстежуваних файлах)")

    status = _run_git(root, ["status", "--short"], check=False)
    if status.stdout.strip():
        print("\n=== git status --short ===")
        print(status.stdout.rstrip())


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Делегувати задачу в OpenCode (Qwen 3.8 Flash).")
    p.add_argument("--spec", default=DEFAULT_SPEC, help="Шлях до файлу специфікації (відносно кореня або абсолютний).")
    p.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT, help="Таймаут OpenCode у секундах.")
    p.add_argument("--agent", default=DEFAULT_AGENT, help="Агент OpenCode (за замовчуванням build).")
    p.add_argument("--model", default=None, help="Модель OpenCode (напр. local-llama/qwen3.8-local).")
    p.add_argument("--health-url", default=DEFAULT_HEALTH_URL, help="URL перевірки /health llama-server.")
    p.add_argument("--no-checkpoint", action="store_true", help="Не створювати git-чекпоінт перед запуском.")
    p.add_argument("--opencode-bin", default=None, help="Явний шлях до opencode-cli.exe.")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    spec_path = Path(args.spec)
    if not spec_path.is_absolute():
        spec_path = ROOT / spec_path
    if not spec_path.is_file() or not spec_path.read_text(encoding="utf-8", errors="replace").strip():
        print(f"ERROR: файл специфікації відсутній або порожній: {spec_path}", file=sys.stderr)
        return 2

    try:
        spec_rel = spec_path.resolve().relative_to(ROOT.resolve()).as_posix()
    except ValueError:
        spec_rel = str(spec_path)

    if not args.no_checkpoint:
        created, sha = git_checkpoint(ROOT)
        if created:
            print(f"[ask_coder] Створено git-чекпоінт: {sha}")
        else:
            print(f"[ask_coder] Робоче дерево чисте (HEAD={sha})")

    ensure_llama_server(ROOT, health_url=args.health_url)
    opencode_bin = find_opencode_bin(args.opencode_bin)
    cmd = build_opencode_cmd(opencode_bin, spec_rel=spec_rel, agent=args.agent, model=args.model)

    stamp = time.strftime("%Y%m%d_%H%M%SZ", time.gmtime())
    log_path = ROOT / "logs" / f"ask_coder_{stamp}.log"
    print(f"[ask_coder] Запуск: {' '.join(cmd)} (timeout={args.timeout}s)")
    rc = run_opencode(cmd, ROOT, timeout=args.timeout, log_path=log_path)
    print(f"[ask_coder] Код завершення OpenCode: {rc} (лог: {log_path.relative_to(ROOT).as_posix()})")

    print_git_summary(ROOT)
    return rc


if __name__ == "__main__":
    sys.exit(main())
