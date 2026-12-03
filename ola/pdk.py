"""Rule / layer lookup on the extracted rule file (pdk/sky130_key_rules.json). Agents never read the DRC deck."""
import json, os, re

from . import config as C

_DB = None
MAGIC_TO_DECK = [(r"^met(\d)\.", r"m\1."), (r"^diff/tap\.", "difftap."), (r"^li\.", "li."), (r"^mcon\.", "ct."),
                 (r"^via1?\.", "via."), (r"^locali\.", "li.")]
LAYER_QUERY = {"metal1": "met1", "metal2": "met2", "metal3": "met3", "metal4": "met4", "metal5": "met5", "m1": "met1",
               "m2": "met2", "m3": "met3", "m4": "met4", "m5": "met5", "li": "li1", "locali": "li1", "diff": "diff/tap",
               "tap": "diff/tap", "difftap": "diff/tap", "ndiff": "diff/tap", "pdiff": "diff/tap", "via1": "via",
               "contact": "licon", "polycont": "licon", "mim": "capm", "mimcap": "capm"}


def db():
    global _DB
    if _DB is None:
        _DB = json.load(open(os.path.join(C.PDK_DIR, "sky130_key_rules.json")))
        _DB["by_id"] = {r["rule_id"].lower(): r for r in _DB["rules"]}
    return _DB


def norm_id(rule_id):
    r = rule_id.strip().lower()
    if r in db()["by_id"]:
        return r
    for pat, rep in MAGIC_TO_DECK:
        r2 = re.sub(pat, rep, r)
        if r2 in db()["by_id"]:
            return r2
    return r


def rule(rule_id):
    return db()["by_id"].get(norm_id(rule_id))


def lookup(query, limit=40):
    """Rules by exact id ("m2.2", "met2.2"), by layer ("met2", "poly", "nwell", "via2", "capm") or by text."""
    q = query.strip().lower()
    r = rule(q)
    if r:
        return [r]
    layer = LAYER_QUERY.get(q, q)
    hits = [r for r in db()["rules"] if r["layer"].lower() == layer]
    if not hits:
        hits = [r for r in db()["rules"] if q in r["rule_id"].lower() or q in r["description"].lower()]
    hits.sort(key=lambda r: (not r.get("key", False), r["rule_id"]))
    return hits[:limit]


def layer_info(layer):
    q = layer.strip().lower()
    name = LAYER_QUERY.get(q, q)
    L = db()["layers"].get(name)
    if L:
        vias = [v for v in db()["vias"] if name in v["connects"]]
        return {"layer": name, **L, "vias": vias}
    v = next((v for v in db()["vias"] if v["cut"] == name), None)
    if v:
        return {"layer": name, "type": "cut", **v}
    return None


def list_layers():
    d = db()
    return {"routing_and_interconnect": [{"layer": k, "min_width": v["min_width"], "min_space": v["min_space"],
                                          "sheet_r_ohm_sq": v["sheet_r"], "pdk_direction": v["pdk_direction"],
                                          "flow_use": v["flow_use"]} for k, v in d["layers"].items()],
            "cuts": [{"cut": v["cut"], "connects": v["connects"], "size": v["size"]} for v in d["vias"]],
            "device_layers": ["nwell", "diff/tap", "poly", "licon", "npc", "capm"],
            "note": "route() accepts met2, met3 and met4. li1 and met1 are used only inside the generated components."}


def cheat_sheet():
    return open(os.path.join(C.PDK_DIR, "sky130_key_rules.md")).read()
