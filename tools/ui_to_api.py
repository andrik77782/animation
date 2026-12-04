"""tools/ui_to_api.py — конвертер UI-workflow ComfyUI у API-формат (який їсть /prompt).

Реаліність, яку враховуємо (стара версія ламалась саме на цьому):
  1. Лінки всередині definitions.subgraphs[].links — СЛОВНИКИ
     {id, origin_id, origin_slot, target_id, target_slot, type}, на корені —
     списки [id, src, src_slot, dst, dst_slot, type]. Нормалізуємо обидва.
  2. Instance-вузол сабграфа (type == UUID сабграфа): його inputs[] (socket-и з
     лінками) + widgets_values (для решти input-ів сабграфа, за порядком
     объявления в definitions) — це і є передачі всередину підграфа.
  3. Proxy-вузли сабграфа (UUID) у фінальному графі не лишаються — кожен
     link resolve-иться на реального class-вузла або literal-значення.
  4. Reroute — frontend-only (немає в /object_info): інлаймимо, споживачі
     отримують джерело напряму.
  5. Widgets вирівнюються за порядком object_info (required, потім optional)
     серед socket-ів, що НЕ мають лінка.

    python tools/ui_to_api.py workflows/ref_ltx23_i2v.json workflows/video_i2v_api.json
    python tools/ui_to_api.py workflows/ref_ltx23_t2v.json workflows/_archive/video_t2v_api.json
    python tools/ui_to_api.py workflows/ref_ltx23_i2v.json --dump       # тільки показати граф
    python tools/ui_to_api.py workflows/ref_ltx23_i2v.json out.json --validate
"""
import json
import os
import subprocess
import sys
import urllib.parse
import urllib.request
from pathlib import Path

COMFYUI = os.environ.get("COMFYUI_URL", "http://127.0.0.1:8188")
SNAPSHOT = Path(__file__).resolve().parent / "object_info.json"
VALIDATOR = Path(__file__).resolve().parent / "validate_workflow.py"

NOTE_TYPES = {"MarkdownNote", "Note"}
INLINED_TYPES = {"Reroute"}  # frontend-only, інлаймимо на боці споживача

_info_cache = {}


def load_object_info():
    if SNAPSHOT.exists():
        with open(SNAPSHOT, encoding="utf-8") as f:
            return json.load(f)
    if not _info_cache:
        with urllib.request.urlopen(f"{COMFYUI}/object_info", timeout=120) as r:
            _info_cache.update(json.load(r))
    return _info_cache


def object_names(class_type):
    """Повний список входів ноди у порядку object_info: required, потім optional."""
    info = load_object_info().get(class_type)
    if info is None:
        url = f"{COMFYUI}/object_info/{urllib.parse.quote(class_type)}"
        try:
            with urllib.request.urlopen(url, timeout=30) as r:
                info = json.load(r).get(class_type)
        except Exception:
            info = None
    if not info:
        return None
    names = []
    for group in ("required", "optional"):
        names.extend((info.get("input", {}).get(group, {}) or {}).keys())
    return names


def norm_link(l):
    if isinstance(l, dict):
        return {"id": l.get("id"), "origin_id": l.get("origin_id"),
                "origin_slot": l.get("origin_slot"), "target_id": l.get("target_id"),
                "target_slot": l.get("target_slot"), "type": l.get("type")}
    return {"id": l[0], "origin_id": l[1], "origin_slot": l[2],
            "target_id": l[3], "target_slot": l[4], "type": l[5]}


DYNAMICCOMBO = "COMFY_DYNAMICCOMBO_V3"
# контейнери-входи:Value-слоти НЕ споживають позицію у widgets_values
CONTAINER_TYPES = {"COMFY_MATCHTYPE_V3", "COMFY_AUTOGROW_V3"}
WIDGET_TYPES = {"STRING", "INT", "FLOAT", "BOOLEAN", "COMBO", DYNAMICCOMBO}


def input_specs(class_type):
    """Входи у порядку object_info: [(name, type, options, cag, upload)]."""
    info = load_object_info().get(class_type)
    if not info:
        return None
    out = []
    for group in ("required", "optional"):
        for name, spec in (info.get("input", {}).get(group, {}) or {}).items():
            if isinstance(spec, list) and spec:
                typ = spec[0] if isinstance(spec[0], str) else "COMBO"  # ['a','b'] = комбо
                opts = spec[1] if len(spec) > 1 and isinstance(spec[1], dict) else {}
            else:
                typ, opts = spec, {}
            out.append((name, typ,
                        opts.get("options") if isinstance(opts.get("options"), list) else None,
                        bool(opts.get("control_after_generate")),
                        bool(opts.get("image_upload"))))
    return out


def is_widget_type(t):
    if t in WIDGET_TYPES:
        return True
    # композитні widget-типи на кшталт "FLOAT,INT" (widgetType FLOAT)
    parts = [p.strip() for p in str(t).split(",")]
    return len(parts) > 1 and all(p in {"STRING", "INT", "FLOAT", "BOOLEAN", "COMBO"}
                                  for p in parts)


def widget_slots(node):
    """Socket-и без лінка — вони споживають позицію у widgets_values."""
    return [s.get("name") for s in (node.get("inputs", []) or [])
            if not (s.get("links") or s.get("link") is not None)]

class Converter:
    def __init__(self, doc):
        self.doc = doc
        self.subs = (doc.get("definitions", {}) or {}).get("subgraphs", []) or []
        self.sg_by_id = {str(s.get("id")): i for i, s in enumerate(self.subs)}
        self.instances = {}          # sg_id -> [instance nodes у корені]
        for n in doc.get("nodes", []) or []:
            t = str(n.get("class_type") or n.get("type"))
            if t in self.sg_by_id:
                self.instances.setdefault(t, []).append(n)
        self.warnings = []
        self.api = {}

    # --- scope helpers -------------------------------------------------
    def scope_links(self, sg_index=None):
        src = (self.doc if sg_index is None else self.subs[sg_index]).get("links", []) or []
        return {str(norm_link(l)["id"]): norm_link(l) for l in src}

    def scope_nodes(self, sg_index=None):
        return (self.doc if sg_index is None else self.subs[sg_index]).get("nodes", []) or []

    def gid(self, sg_index, nid):
        return str(nid) if sg_index is None else f"s{sg_index}_{nid}"

    def proxies(self, sg_index):
        sg = self.subs[sg_index]
        m = {}
        for kind in ("inputs", "outputs"):
            for entry in sg.get(kind, []) or []:
                m[str(entry["id"])] = {"kind": kind[:-1], "entry": entry}
        return m

    # --- resolution ----------------------------------------------------
    def resolve_link(self, link, sg_index, seen=None):
        """Джерело лінка -> [gid, slot] | ('__lit__', value) | None."""
        seen = seen or set()
        oid = str(link["origin_id"])
        if sg_index is not None and isinstance(link["origin_id"], int) and link["origin_id"] < 0:
            # віртуальний вхід сабграфа: origin_slot = індекс у definitions.inputs
            decl = self.subs[sg_index].get("inputs", []) or []
            idx = link["origin_slot"]
            if idx is not None and idx < len(decl):
                return ("__lit__", self.proxy_input_value(sg_index, decl[idx], seen))
            return None
        if sg_index is None and oid in self.sg_by_id:
            return self.instance_output_source(oid, link["origin_slot"], seen)
        if sg_index is not None and oid in self.proxies(sg_index):
            pr = self.proxies(sg_index)[oid]
            if pr["kind"] == "input":
                return ("__lit__", self.proxy_input_value(sg_index, pr["entry"], seen))
            return None
        node = next((n for n in self.scope_nodes(sg_index) if str(n["id"]) == oid), None)
        if node is None:
            self.warnings.append(f"лінк {link['id']}: невідомий origin {oid}")
            return None
        ntype = str(node.get("class_type") or node.get("type"))
        if ntype in self.sg_by_id:  # instance сабграфа -> його output proxy
            return self.instance_output_source(ntype, link["origin_slot"], seen)
        if ntype in INLINED_TYPES:
            key = (sg_index, oid)
            if key in seen:
                return None
            seen.add(key)
            for sock in node.get("inputs", []) or []:
                refs = sock.get("links") or ([sock["link"]] if sock.get("link") is not None else [])
                for ref in refs:
                    l = self.scope_links(sg_index).get(str(ref))
                    if l:
                        return self.resolve_link(l, sg_index, seen)
            return None
        return [self.gid(sg_index, oid), link["origin_slot"]]

    def proxy_input_value(self, sg_index, entry, seen=None):
        """Значення input-а сабграфа з instance-вузла (socket-link або widget)."""
        seen = seen or set()
        instances = self.instances.get(str(self.subs[sg_index].get("id")), [])
        if len(instances) > 1:
            self.warnings.append(f"сабграф {sg_index}: кілька instance-ів — береться перший")
        if not instances:
            return None
        inst = instances[0]
        name = entry.get("name")
        for sock in inst.get("inputs", []) or []:
            if sock.get("name") != name:
                continue
            refs = sock.get("links") or ([sock["link"]] if sock.get("link") is not None else [])
            for ref in refs:
                l = self.scope_links(None).get(str(ref))
                if l:
                    return self.resolve_link(l, None, seen)
        decl = [e.get("name") for e in (self.subs[sg_index].get("inputs", []) or [])]
        socketed = {s.get("name") for s in (inst.get("inputs", []) or [])
                    if s.get("links") or s.get("link") is not None}
        order = [n for n in decl if n not in socketed]
        values = list(inst.get("widgets_values", []) or [])
        if name in order and order.index(name) < len(values):
            return values[order.index(name)]
        self.warnings.append(f"сабграф {sg_index}: input {name!r} не має значення на instance")
        return None

    def instance_output_source(self, sg_id, slot_index, seen=None):
        seen = seen or set()
        if sg_id in seen:
            return None
        seen.add(sg_id)
        sg_index = self.sg_by_id[sg_id]
        outs = self.subs[sg_index].get("outputs", []) or []
        if slot_index is None or slot_index >= len(outs):
            return None
        for lid in outs[slot_index].get("linkIds", []) or []:
            l = self.scope_links(sg_index).get(str(lid))
            if l:
                return self.resolve_link(l, sg_index, seen)
        return None


    # --- emit ----------------------------------------------------------
    def emit(self, node, sg_index=None):
        class_type = node.get("class_type") or node.get("type")
        if class_type in NOTE_TYPES or class_type in INLINED_TYPES or class_type in self.sg_by_id:
            return
        me = f"#{self.gid(sg_index, node['id'])}"
        inputs = {}
        for sock in node.get("inputs", []) or []:
            refs = sock.get("links") or ([sock["link"]] if sock.get("link") is not None else [])
            if not refs:
                continue  # порожній socket = widget, значення візьметься нижче
            resolved = []
            for ref in refs:
                l = self.scope_links(sg_index).get(str(ref))
                if not l:
                    self.warnings.append(f"{me} {class_type}: лінк {ref} не знайдено")
                    continue
                src = self.resolve_link(l, sg_index)
                if src is None:
                    self.warnings.append(f"{me} {class_type}: вхід {sock['name']}: джерело {ref} не резолвиться")
                    continue
                resolved.append(src)
            if not resolved:
                continue
            if len(resolved) == 1:
                inputs[sock["name"]] = resolved[0][1] if resolved[0][0] == "__lit__" else resolved[0]
            else:
                inputs[sock["name"]] = [r[1] if r[0] == "__lit__" else r for r in resolved]

        names = input_specs(class_type)
        values = list(node.get("widgets_values", []) or [])
        if names is None:
            self.warnings.append(f"{me} {class_type}: немає в object_info — widgets не розкладено")
            for i, v in enumerate(values):
                inputs[f"_widget_{0}_{i}"] = v
        else:
            # споживання позицій widgets_values у порядку object_info:
            # widget-типи (STRING/INT/FLOAT/BOOLEAN/COMBO/DYNAMICCOMBO) споживають
            #   (навіть convert-to-input — link перебиває, позиція все одно спожита);
            # CAG-companions споживають другу позицію і НЕ пишуться;
            # контейнери (MATCHTYPE/AUTOGROW) та data-типи НЕ споживають
            i = 0
            for name, typ, options, cag, upload in names:
                if not is_widget_type(typ):
                    continue
                if i >= len(values):
                    break
                val = values[i]
                i += 1
                if cag and i < len(values):
                    i += 1  # companion control_after_generate (UI-only)
                if upload and i < len(values):
                    i += 1  # companion upload-кнопки (UI-only)
                if name not in inputs:
                    inputs[name] = val
                if typ == DYNAMICCOMBO and options:
                    opt = next((o for o in options
                                if isinstance(o, dict) and o.get("key") == val), None)
                    if opt:
                        for grp in ("required", "optional"):
                            for cname, cspec in ((opt.get("inputs") or {}).get(grp) or {}).items():
                                if i >= len(values):
                                    break
                                dot = f"{name}.{cname}"
                                if dot not in inputs:
                                    inputs[dot] = values[i]
                                i += 1
                                if isinstance(cspec, list) and len(cspec) > 1 \
                                        and isinstance(cspec[1], dict) \
                                        and cspec[1].get("control_after_generate") and i < len(values):
                                    i += 1
            if i < len(values):
                self.warnings.append(f"{me} {class_type}: зайві widget-значення: {values[i:]}")
        entry = {"class_type": class_type, "inputs": inputs}
        if node.get("title"):
            entry["_title"] = node["title"]
        self.api[self.gid(sg_index, node["id"])] = entry

    def convert(self):
        for node in self.scope_nodes(None):
            self.emit(node, None)
        for i in range(len(self.subs)):
            for node in self.scope_nodes(i):
                self.emit(node, i)
        return self.api


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    flags = [a for a in sys.argv[1:] if a.startswith("--")]
    dump = "--dump" in flags
    check_only = "--check-only" in flags
    do_validate = "--validate" in flags
    if not args:
        print(__doc__)
        sys.exit(1)
    with open(args[0], encoding="utf-8") as f:
        doc = json.load(f)
    conv = Converter(doc)
    api = conv.convert()
    print(f"UI-workflow: корінь {len(conv.scope_nodes(None))} node(ів), subgraph(ів): {len(conv.subs)}")
    print(f"=== ГРАФ ({len(api)} node(ів) у API) ===")
    for nid, entry in sorted(api.items()):
        parts = []
        for k, v in entry["inputs"].items():
            parts.append(f"{k}<-{v}" if isinstance(v, list) else f"{k}={json.dumps(v, ensure_ascii=False)[:44]}")
        title = f" [{entry['_title']}]" if "_title" in entry else ""
        print(f"  #{nid} {entry['class_type']}{title}: {', '.join(parts)}")
    if conv.warnings:
        print("ПОПЕРЕДЖЕННЯ:")
        for w in conv.warnings:
            print("  !", w)
    if dump or check_only or len(args) < 2:
        sys.exit(1 if (check_only and conv.warnings) else 0)
    with open(args[1], "w", encoding="utf-8") as f:
        json.dump(api, f, ensure_ascii=False, indent=2)
    print(f"\nЗаписано: {args[1]} ({len(api)} node(ів))")
    if do_validate:
        sys.exit(subprocess.run([sys.executable, str(VALIDATOR), "--wf", args[1]]).returncode)


if __name__ == "__main__":
    main()

