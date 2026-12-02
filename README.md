# Їжачок-хитрячок — AI анімаційний пайплайн

Головний закон проєкту: `PROJECT_GOAL.md`. Правила пайплайну: `AGENTS.md` / `.clinerules/`.
Повний прогін однією командою: `python run_pipeline.py` (`--force` перезаписує готові сцени).

Ланцюжок: `01_generate_voice.py` → `02_generate_images.py` → `03_comfy_runner.py` → `03b_lipsync.py` → `04_assemble.py` → `output/cartoon.mp4`.

## Підготовка свіжого клону
1. Створити venv `.venv/` і поставити залежності за `requirements-lock-after-holos.txt` (сам venv у git не входить).
2. `cp .env.example .env` і вписати `GEMINI_API_KEY` — без нього `01_generate_voice.py` / `mentor_mcp.py` впадуть.
3. ComfyUI на `http://127.0.0.1:8188` (запущений; `--disable-dynamic-vram --reserve-vram 1.5`).
4. ffmpeg/ffprobe — абсолютні шляхи у `tools/media.py`.

## Ваги моделей (у git не входять — завеликі; provenance)
Завантажено з Hugging Face через `huggingface_hub`, коміт `5d40fbaa99e55ebd3359a161bc86728ffdbd5c5f`. Покласти у `models/holos/` і перевірити SHA256:

| Файл | Розмір | SHA256 |
|---|---|---|
| `holos.pt` | 542 470 875 B | `ecb427ea9dce0ec5d3587e36016cfd25f447581eb1eb9579d35d28cef5d7dda6` |
| `voices.pt` | 34 161 B | `58033c9bedfed0a34d581310f89e1053a091c80356e23ab18baec2881c861ef8` |
| `voice_encoder.pt` | 192 376 731 B | `81d6134dbfe105131d908333f5132a01c471e80d9070f5f381745eabdd48fe74` |

## Що в git
Код пайплайну, вхідники (`poem.txt`, `promts.txt`, `voices.json`, `scenes.json` — останній похідний, крок 01 його переписує), графи `workflows/` (включно з `_archive` baseline), правила `.clinerules/`, й доказова база збірки: `audio/`, `characters/`, `images/` (+`_diag`), `videos/`, `output/`, `voice_refs/` (реальний голос людини, consent у `voice_refs/my_voice.json`), а з `logs/` — лише докази (`latest.*`, `handoff_20261201T090522Z.log`, ланцюг запуску 143923, QC-бэкапи `backup_*/`). Решта `logs/`, `.venv/`, `models/`, `__pycache__/` — у `.gitignore`.
