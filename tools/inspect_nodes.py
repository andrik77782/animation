"""tools/inspect_nodes.py — живий інспектор нод ComfyUI через /object_info.

Пише реальні назви моделей зі списків-combo (щоб workflow будувався на фактах,
а не на припущеннях) та точні входи вказаних нод.

    python tools/inspect_nodes.py [NodeName ...]
"""
import json
import os
import sys
import urllib.parse
import urllib.request

COMFYUI = os.environ.get("COMFYUI_URL", "http://127.0.0.1:8188")

LOADER_NODES = [
    "CheckpointLoaderSimple", "LTXAVTextEncoderLoader", "CLIPLoader", "VAELoader",
    "LoraLoader", "LoraLoaderModelOnly", "LTXVAudioVAELoader", "LatentUpscaleModelLoader",
    "UpscaleModelLoader", "CLIPVisionLoader",
]

DEFAULT_NODES = LOADER_NODES + [
    "LoadImage", "LoadImageMask",
    "EmptyLTXVLatentVideo", "LTXVAddGuide", "LTXVCropGuides", "LTXVAddGuideMulti",
    "LTXVCondGenerateToVideoPipeline", "LTXVAddAudioGuide", "LTXVRetakeFromFullLatent",
    "LTXVAudioVAEEncode", "LTXVAudioVAEDecode", "LTXVLatentUpscale", "LTXVScheduler",
    "ModelSamplingLTXV", "TrimVideoLatent",
    "BasicGuider", "BasicScheduler", "KSamplerSelect", "SamplerCustomAdvanced",
    "KSampler", "KSamplerAdvanced", "RandomNoise", "CFGNorm",
    "CLIPTextEncode", "CLIPTextEncodeFlux",
    "VAEDecode", "VAEEncode", "CreateVideo", "SaveVideo", "SaveImage", "SaveAudio",
    "SaveAnimatedWEBP", "ImageFromBatch", "EmptyLatentImage", "ImageBlend", "ImageResizeKJ",
]


def object_info(node):
    url = f"{COMFYUI}/object_info/{urllib.parse.quote(node)}"
    with urllib.request.urlopen(url, timeout=30) as r:
        return json.load(r)


def show(name, node_info):
    req = node_info.get("input", {}).get("required", {}) or {}
    opt = node_info.get("input", {}).get("optional", {}) or {}
    print(f"### {name}")
    print(f"    outputs: {node_info.get('output')}  names: {node_info.get('output_name')}")
    for label, group in (("R", req), ("o", opt)):
        for in_name, spec in group.items():
            combo = spec[0] if isinstance(spec, list) and spec else spec
            extra = ""
            if isinstance(spec, list) and len(spec) > 1 and isinstance(spec[1], dict):
                extra = " {" + json.dumps(spec[1], ensure_ascii=False)[:130] + "}"
            if isinstance(combo, list):
                combo = f"<{len(combo)} opts: {', '.join(map(str, combo[:6]))}{'...' if len(combo) > 6 else ''}>"
            print(f"   {label} {in_name}: {combo}{extra}")


def main():
    argv = sys.argv[1:]
    if argv and argv[0].startswith("http"):
        globals()["COMFYUI"] = argv.pop(0).rstrip("/")
    nodes = argv or DEFAULT_NODES

    print(f"ComfyUI @ {COMFYUI}")
    stats = json.load(urllib.request.urlopen(f"{COMFYUI}/system_stats", timeout=15))
    for dev in stats.get("devices", []):
        free = dev.get("vram_free", 0) / 1e9
        total = dev.get("vram_total", 0) / 1e9
        print(f"  GPU: {dev.get('name')}  vram {free:.1f}/{total:.1f} GB free")

    print("\n=== WHAT IS ACTUALLY LOADED (combo lists) ===")
    for loader in LOADER_NODES:
        try:
            info = object_info(loader)
        except Exception as exc:
            print(f"  {loader}: ERROR {exc}")
            continue
        if not info:
            print(f"  {loader}: NOT INSTALLED")
            continue
        for node_info in info.values():
            for spec in (node_info.get("input", {}).get("required", {}) or {}).values():
                if isinstance(spec, list) and spec and isinstance(spec[0], list):
                    print(f"  {loader}: {spec[0]}")
                    break

    print("\n=== NODE SCHEMAS ===")
    missing = []
    for node in nodes:
        try:
            info = object_info(node)
        except Exception as exc:
            print(f"### {node}: ERROR {exc}")
            continue
        if not info:
            missing.append(node)
            continue
        show(node, list(info.values())[0])
    if missing:
        print("\n=== NOT AVAILABLE (cannot use in workflows) ===")
        for m in missing:
            print("  -", m)


if __name__ == "__main__":
    main()