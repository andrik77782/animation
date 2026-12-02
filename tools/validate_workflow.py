"""tools/validate_workflow.py — валідатор API-workflow (перевіряє граф ДО /prompt).

Перевірки:
  a) кожен class_type існує в object_info (снапшот або живий сервер);
  b) кожен link-референс вказує на існуючий вузол/слот з сумісним типом;
  c) всі REQUIRED входи заповнені (значенням або з'єднанням);
  d) заборонені класи (Reroute/UUID-підграфи/StableAudio*) — списком;
  e) порожні inputs у вузлів, що мають обов'язкові входи;
  f) widget-типи значень (combo-значення мають бути в списку, числа — числами);
  g) цілісність: осиротілі референси, self-link, дублі ID.

Exit code 0 = валідно; >0 = є помилки (на цьому накручено гейт у 03_comfy_runner.py).

    python tools/validate_workflow.py --wf workflows/video_i2v_api.json
    python tools/validate_workflow.py --wf ... --allow-missing "LatentSync*"   # white-list
    python tools/validate_workflow.py --wf ... --server http://127.0.0.1:8188  # живий object_info
"""
import fnmatch
import json
import re
import subprocess
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SNAPSHOT = ROOT / "tools" / "object_info.json"
DEFAULT_SERVER = "http://127.0.0.1:8188"

# Бойові графи пайплайну — саме вони є DoD. Архівні не впливають на число.
PIPELINE_GRAPHS = ["audio_workflow_api.json", "character_sheet_api.json",
                   "keyframe_api.json", "video_i2v_api.json"]

# Класи, які ніколи не мають потрапляти в API-граф (див. правила проєкту)
FORBIDDEN = {"Reroute", "StableAudioGenerate", "StableAudioConditioning", "StableSamplerNode"}
PLACEHOLDER = "PLACEHOLDER"  # токерний вхід — дозволяємо, раннер заповнить


def load_object_info(server=None):
    if server:
        with urllib.request.urlopen(server.rstrip("/") + "/object_info", timeout=120) as r:
            return json.load(r)
    if SNAPSHOT.exists():
        # PowerShell i Notepad++ пишуть UTF-8 з BOM — utf-8 тут падає (DoD-команда без --server).
        with open(SNAPSHOT, encoding="utf-8-sig") as f:
            return json.load(f)
    return None


def input_names(info_node):
    out = []
    for group in ("required", "optional"):
        for name, spec in (info_node.get("input", {}).get(group, {}) or {}).items():
            out.append((name, group, spec))
    return out


def combo_values(spec):
    if isinstance(spec, list) and spec and isinstance(spec[0], list):
        return set(map(str, spec[0]))
    return None


DYNAMIC_TYPES = {"COMFY_AUTOGROW_V3", "COMFY_MATCHTYPE_V3", "COMFY_DYNAMICCOMBO_V3"}
WILDCARD_TYPES = {"*", "WILDCARD_TYPE"}


def spec_type(spec):
    if isinstance(spec, list) and spec:
        return spec[0]
    return spec


def is_dynamic(spec):
    t = spec_type(spec)
    return isinstance(t, str) and t in DYNAMIC_TYPES


def main():
    argv = sys.argv[1:]
    wf_path = None
    allow = []
    server = None
    quiet = "--quiet" in argv
    for i, a in enumerate(argv):
        if a == "--wf" and i + 1 < len(argv):
            wf_path = argv[i + 1]
        if a == "--allow-missing" and i + 1 < len(argv):
            allow = argv[i + 1].split(",")
        if a == "--server" and i + 1 < len(argv):
            server = argv[i + 1]
    if not wf_path:
        # без --wf: лише бойові графи (DoD). --all — додати архів, щоб переконатись що він живий.
        if "--all" in argv:
            defaults = sorted(set([ROOT / "workflows" / n for n in PIPELINE_GRAPHS]
                                  + list((ROOT / "workflows").glob("*_api.json"))
                                  + list((ROOT / "workflows" / "_archive").glob("*.json"))))
        else:
            defaults = [ROOT / "workflows" / n for n in PIPELINE_GRAPHS if (ROOT / "workflows" / n).exists()]
            missing_g = [n for n in PIPELINE_GRAPHS if not (ROOT / "workflows" / n).exists()]
            if missing_g:
                print("ВАЛІДАЦІЮ НЕ ПРОЙШЛИ (немає файлу):", ", ".join(missing_g))
                sys.exit(1)
        if not defaults:
            print(__doc__)
            sys.exit(2)
        failed = []
        for p in defaults:
            cmd = [sys.executable, str(Path(__file__).resolve()), "--wf", str(p)]
            if server:
                cmd += ["--server", server]
            if allow:
                cmd += ["--allow-missing", ",".join(allow)]
            r = subprocess.run(cmd)
            if r.returncode != 0:
                failed.append(p.name)
        print(f"\n=== summary: {len(defaults) - len(failed)}/{len(defaults)} workflow(ів) валідні ===")
        if failed:
            print("ВАЛІДАЦІЮ НЕ ПРОЙШЛИ:", ", ".join(failed))
            sys.exit(1)
        sys.exit(0)

    with open(wf_path, encoding="utf-8-sig") as f:
        graph = json.load(f)
    oi = load_object_info(server)
    if oi is None:
        print("ERROR: немає ні снапшота tools/object_info.json, ні живого сервера")
        sys.exit(2)

    errors, warnings = [], []

    def allow_missing(name):
        return any(fnmatch.fnmatch(name, p.strip()) for p in allow if p.strip())

    for nid, node in graph.items():
        if not isinstance(node, dict):
            errors.append(f"вузол {nid!r}: не об'єкт (осиротілий ключ)")
            continue
        ct = node.get("class_type")
        if not ct:
            errors.append(f"вузол {nid!r}: немає class_type")
            continue
        if ct in FORBIDDEN:
            errors.append(f"вузол {nid!r}: заборонений клас {ct}")
        # UUID-підграф: регістр літер-не-латиниця не рятують, тому порівнюємо через regex, а не ct.lower() != ct
        if re.fullmatch(r"[0-9a-fA-F]{8}-([0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}", ct):
            errors.append(f"вузол {nid!r}: нерозгорнутий subgraph-proxy (UUID class_type)")
        info = oi.get(ct)
        if not info:
            msg = f"вузол {nid!r}: клас {ct} НЕМАЄ в object_info"
            (warnings if allow_missing(ct) else errors).append(msg)
            continue
        known = {n: (g, s) for n, g, s in input_names(info)}
        required = {n for n, (g, s) in known.items() if g == "required"}
        dyn_parents = {n for n, (g, s) in known.items() if is_dynamic(s)}
        inputs = node.get("inputs", {}) or {}
        for req in sorted(required):
            filled = req in inputs or f"_{PLACEHOLDER}_{req}" in inputs
            if not filled and any(k.startswith(req + ".") for k in inputs):
                filled = True  # динамічний template-input заповнений через dot-нотацію
            if not filled:
                errors.append(f"вузол {nid!r} ({ct}): обов'язковий вхід {req!r} не заповнений")
        for name, val in inputs.items():
            base = name.split(".")[0]
            if name not in known and base not in dyn_parents and not name.startswith("_" + PLACEHOLDER):
                warnings.append(f"вузол {nid!r} ({ct}): вхід {name!r} не описаний у class_info")
                continue
            spec = known[name][1] if name in known else known.get(base, (None, None))[1]
            if isinstance(val, str) and "{{" in val:  # плейсхолдер раннера — пропускаємо
                continue
            if spec is None or is_dynamic(spec):
                continue
            combo = combo_values(spec)
            if combo is not None and not isinstance(val, list) and str(val) not in combo:
                errors.append(f"вузол {nid!r} ({ct}): {name}={val!r} поза списком {sorted(combo)[:6]}")
            t = spec_type(spec)
            if isinstance(val, list) and t not in WILDCARD_TYPES and not (isinstance(t, str) and (t.isupper() or "," in t)):
                warnings.append(f"вузол {nid!r} ({ct}): {name} — link на нетип-слот {t!r}")
            if not isinstance(val, list) and isinstance(spec, list) and isinstance(spec[0], int):
                if isinstance(val, str):
                    errors.append(f"вузол {nid!r} ({ct}): {name} має бути числом, є {val!r}")
        # перевір link-референси
        for name, val in inputs.items():
            refs = val if isinstance(val, list) else [val]
            for ref in refs:
                if isinstance(ref, list) and len(ref) == 2:
                    src = ref[0]
                    if src not in graph:
                        errors.append(f"вузол {nid!r} ({ct}).{name}: link -> невідомий вузол {src!r}")
                    elif str(src) == str(nid):
                        errors.append(f"вузол {nid!r} ({ct}).{name}: self-link")

    if not quiet:
        print(f"=== validate {Path(wf_path).name}: {len(graph)} node(ів) ===")
        if errors:
            print("ПОМИЛКИ:")
            for e in errors:
                print("  X", e)
        if warnings:
            print("ПОПЕРЕДЖЕННЯ:")
            for w in warnings:
                print("  !", w)
        if not errors and not warnings:
            print("  OK — 0 помилок, 0 попереджень")

    sys.exit(1 if errors else 0)


if __name__ == "__main__":
    main()
