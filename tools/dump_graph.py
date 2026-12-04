"""tools/dump_graph.py — точний дашборд графу UI-workflow (з subgraph-ами).

Показує для кожного вузла: тип, widgets_values «як є» + які входи під'єднані
(через inputs[].link / inputs[].links -> links[id] -> [_, src_node, src_slot, dst_node, dst_slot, type]).

    python tools/dump_graph.py workflows/ref_ltx23_i2v.json
"""
import json
import sys


def walk(doc):
    subs = (doc.get("definitions", {}) or {}).get("subgraphs", []) or []
    scopes = [("", doc.get("nodes", []), doc.get("links", []))]
    for i, sub in enumerate(subs):
        scopes.append((f"s{i}_", sub.get("nodes", []), sub.get("links", [])))
    return scopes


def _node_key(n):
    nid = n.get("id")
    try:
        return (0, int(nid))
    except (TypeError, ValueError):
        return (1, str(nid))


def main():
    path = sys.argv[1]
    with open(path, encoding="utf-8") as f:
        doc = json.load(f)
    for prefix, nodes, links in walk(doc):
        if not nodes:
            continue
        byid = {}
        for l in links:
            if isinstance(l, dict):          # subgraph-links: словники, не списки
                byid[str(l.get("id"))] = (l.get("origin_id"), l.get("origin_slot"),
                                         l.get("target_id"), l.get("target_slot"),
                                         l.get("type") or l.get("kind"))
            else:
                byid[str(l[0])] = tuple(l[1:])
        print(f"\n===== scope '{prefix or '(root)'}' : {len(nodes)} node(ів), {len(links)} link(ів) =====")
        for n in sorted(nodes, key=_node_key):
            if n.get("type") == "MarkdownNote":
                continue
            wired = []
            for sock in n.get("inputs", []) or []:
                refs = sock.get("links") or ([sock["link"]] if sock.get("link") is not None else [])
                for ref in refs:
                    l = byid.get(str(ref))
                    if l:
                        org, osl, _tgt, _tsl, ltype = l
                        wired.append(f"{sock['name']}<-[{prefix}{org}:{osl}]:{ltype}")
            wv = n.get("widgets_values")
            title = f" «{n['title']}»" if n.get("title") else ""
            mode = f" mode={n['mode']}" if n.get("mode", 0) else ""
            print(f"#{prefix}{n['id']} {n['type']}{title}{mode}")
            if wired:
                print(f"    IN : {'; '.join(wired)}")
            if wv:
                print(f"    WID: {json.dumps(wv, ensure_ascii=False)[:400]}")


if __name__ == "__main__":
    main()