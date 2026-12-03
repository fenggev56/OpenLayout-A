#!/usr/bin/env python3
"""Extract the SKY130 design rules once into a compact, structured rule file for the agents.

  python pdk/extract_rules.py        -> pdk/sky130_key_rules.json, pdk/sky130_key_rules.md

Sources (read on this machine, never by the agents):
  $PDKPATH/libs.tech/klayout/drc/sky130A.lydrc      (full deck)
  $PDKPATH/libs.tech/klayout/drc/sky130A_mr.drc     (manufacturing-rule deck used for sign-off)
Every `.output("<id>", "<id> : <text> : <value>um")` statement becomes one record
  {rule_id, layer, type, value_um, description, deck}.
The hand-curated parts are (a) which rules are *key* (the cheat sheet of spec section 6) and (b) the
per-layer routing table (direction, pitch, sheet resistance), which the DRC decks do not contain.
The script cross-checks every curated number against the deck and prints any disagreement.
"""
import json, os, re, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
from ola import config as C

OUT_RE = re.compile(r'output\(\s*"([^"]+)"\s*,\s*"([^"]+)"\s*\)', re.S)
VAL_RE = re.compile(r"(-?\d+(?:\.\d+)?)\s*um", re.I)

LAYER_ALIASES = {"m1": "met1", "m2": "met2", "m3": "met3", "m4": "met4", "m5": "met5", "li": "li1",
                 "ct": "mcon", "difftap": "diff/tap", "via": "via", "via2": "via2", "via3": "via3", "via4": "via4"}

# ---------------------------------------------------------------- curated: cheat sheet (spec section 6)
KEY_FRONT = [  # (rule, value, meaning)
    ("poly.1a", 0.15, "min poly width (min gate length)"),
    ("poly.2", 0.21, "min poly spacing"),
    ("poly.4", 0.075, "min poly (on field) spacing to diff"),
    ("poly.6", 0.30, "min gate spacing to tap"),
    ("poly.7", 0.25, "min diff extension past gate (source/drain length)"),
    ("poly.8", 0.13, "min poly extension past gate (endcap)"),
    ("difftap.1", 0.15, "min diff / tap width"),
    ("difftap.3", 0.27, "min diff/tap spacing"),
    ("difftap.8", 0.18, "min nwell enclosure of p+ diff"),
    ("difftap.9", 0.34, "min n+ diff spacing to nwell"),
    ("difftap.10", 0.18, "min nwell enclosure of n+ tap"),
    ("difftap.11", 0.13, "min p+ tap spacing to nwell"),
    ("nwell.1", 0.84, "min nwell width"),
    ("nwell.2a", 1.27, "min nwell spacing (merge if closer)"),
    ("licon.1", 0.17, "licon size (exactly 0.17 x 0.17)"),
    ("licon.2", 0.17, "min licon spacing"),
    ("licon.5", 0.04, "min diff enclosure of licon"),
    ("licon.8", 0.05, "min poly enclosure of licon"),
    ("licon.11", 0.055, "min licon spacing to gate"),
    ("licon.14", 0.19, "min poly-licon spacing to diff/tap"),
    ("npc.1", 0.27, "min npc width (needed around poly contacts)"),
    ("licon.15", 0.10, "min npc enclosure of poly-licon"),
]
# layer: min width, min space, wide-metal space (>3 um), min area, PDK preferred direction, pitch, sheet R
LAYERS = {
    "li1":  dict(min_width=0.17, min_space=0.17, wide_space=None, min_area=0.0561, pdk_direction="vertical", pitch=0.46, sheet_r=12.8,
                 rules=dict(width="li.1", space="li.3", area="li.6")),
    "met1": dict(min_width=0.14, min_space=0.14, wide_space=0.28, min_area=0.083, pdk_direction="horizontal", pitch=0.34, sheet_r=0.125,
                 rules=dict(width="m1.1", space="m1.2", wide="m1.3ab", area="m1.6")),
    "met2": dict(min_width=0.14, min_space=0.14, wide_space=0.28, min_area=0.0676, pdk_direction="vertical", pitch=0.46, sheet_r=0.125,
                 rules=dict(width="m2.1", space="m2.2", wide="m2.3ab", area="m2.6")),
    "met3": dict(min_width=0.30, min_space=0.30, wide_space=0.40, min_area=0.240, pdk_direction="horizontal", pitch=0.68, sheet_r=0.047,
                 rules=dict(width="m3.1", space="m3.2", wide="m3.3cd", area="m3.6")),
    "met4": dict(min_width=0.30, min_space=0.30, wide_space=0.40, min_area=0.240, pdk_direction="vertical", pitch=0.92, sheet_r=0.047,
                 rules=dict(width="m4.1", space="m4.2", wide="m4.5ab", area="m4.4a")),
    "met5": dict(min_width=1.60, min_space=1.60, wide_space=None, min_area=4.0, pdk_direction="horizontal", pitch=3.4, sheet_r=0.0285,
                 rules=dict(width="m5.1", space="m5.2", area="m5.4")),
}
# how OpenLayout-A's generators use the layers (the worker routes on met2..met4)
FLOW_USE = {
    "li1": "device-internal only (source/drain and gate contacts); ~100x the resistance of metal; not a routing layer",
    "met1": "device-internal only: vertical stubs from the contacts to the met2 tracks, and the tap/guard rings",
    "met2": "routing layer. Inside every component the generator draws one HORIZONTAL met2 track per net per row band "
            "(these tracks are the component's terminals). Default wire width 0.30, track pitch 0.50",
    "met3": "routing layer, normally VERTICAL columns/trunks that tie the met2 tracks of one net together (via2). "
            "Default width 0.40, column pitch 0.80",
    "met4": "routing layer, normally HORIZONTAL trunks that join met3 columns (via3). Default width 0.40, pitch 0.80",
    "met5": "not used by the route action (min width 1.6 um): top-level power only",
}
ROUTE_DEFAULTS = {"met2": dict(width=0.30, pitch=0.50), "met3": dict(width=0.40, pitch=0.80), "met4": dict(width=0.40, pitch=0.80)}
VIAS = [  # cut, connects, size, min space, bottom enclosure, top enclosure
    dict(cut="licon", connects=["diff/poly", "li1"], size=0.17, min_space=0.17, bottom_enclosure="diff 0.04 / poly 0.05",
         top_enclosure="li 0.08 (2 opposite edges)", rules=["licon.1", "licon.2", "licon.5", "licon.8"]),
    dict(cut="mcon", connects=["li1", "met1"], size=0.17, min_space=0.19, bottom_enclosure="must be covered by li",
         top_enclosure="met1 0.06 (2 adjacent edges)", rules=["ct.1", "ct.2", "ct.4"]),
    dict(cut="via", connects=["met1", "met2"], size=0.15, min_space=0.17, bottom_enclosure="met1 0.055 (0.085 on 2 adjacent edges)",
         top_enclosure="met2 0.055 (0.085 on 2 adjacent edges)", rules=["via.1a", "via.2", "via.4a", "via.5a", "m2.4", "m2.5"]),
    dict(cut="via2", connects=["met2", "met3"], size=0.20, min_space=0.20, bottom_enclosure="met2 0.04",
         top_enclosure="met3 0.065 (0.085 on 2 adjacent edges)", rules=["via2.1a", "via2.2", "via2.4", "via2.5", "m3.4"]),
    dict(cut="via3", connects=["met3", "met4"], size=0.20, min_space=0.20, bottom_enclosure="met3 0.06 (0.09 on 2 adjacent edges)",
         top_enclosure="met4 0.065", rules=["via3.1", "via3.2", "via3.4", "via3.5", "m4.3"]),
    dict(cut="via4", connects=["met4", "met5"], size=0.80, min_space=0.80, bottom_enclosure="met4 0.19", top_enclosure="met5 0.31",
         rules=["via4.1", "via4.2", "via4.4", "m5.3"]),
]
KEY_CAPM = [("capm.1", 1.0, "min capm width"), ("capm.2a", 0.84, "min capm spacing"),
            ("capm.2b", 1.2, "min spacing between met3 bottom plates"), ("capm.3", 0.14, "min met3 enclosure of capm"),
            ("capm.6", 20.0, "max capm length/width ratio"), ("capm.11", 0.5, "min capm spacing to unrelated met3 / met2")]


def classify(text):
    t = text.lower()
    for key, typ in (("enclos", "enclosure"), ("overlap", "enclosure"), ("extens", "extension"), ("extent", "extension"),
                     ("endcap", "extension"), ("spacing", "space"), ("space", "space"), ("separation", "space"),
                     ("area", "area"), ("width", "width"), ("length", "width"), ("size", "width"),
                     ("grid", "grid"), ("density", "density")):
        if key in t:
            return typ
    return "other"


def layer_of(rule_id):
    head = rule_id.split(".")[0].replace("MR_", "")
    return LAYER_ALIASES.get(head, head)


def parse_deck(path, deck):
    rules = {}
    for rid, text in OUT_RE.findall(open(path, errors="replace").read()):
        desc = text.split(" : ", 1)[1].strip() if " : " in text else text.strip()
        vals = VAL_RE.findall(desc)
        rules[rid] = {"rule_id": rid, "layer": layer_of(rid), "type": classify(desc),
                      "value_um": float(vals[-1]) if vals else None, "description": desc, "deck": deck}
    return rules


def main():
    full = parse_deck(C.KL_DRC_DECK_FULL, "sky130A.lydrc")
    mr = parse_deck(C.KL_DRC_DECK, "sky130A_mr.drc")
    rules = dict(full)
    for k, v in mr.items():
        if k in rules:
            rules[k]["deck"] = "sky130A.lydrc+sky130A_mr.drc"
        else:
            rules[k] = v
    problems = []

    def check(rid, val, what):
        r = rules.get(rid)
        if r is None:
            problems.append(f"{rid}: not found in either deck ({what} = {val})")
        elif r["value_um"] is None or abs(r["value_um"] - val) > 1e-9:
            problems.append(f"{rid}: curated {val} vs deck {r['value_um']} ({r['description']})")

    key_ids = []
    for rid, val, meaning in KEY_FRONT + KEY_CAPM:
        check(rid, val, meaning)
        key_ids.append(rid)
        if rid in rules:
            rules[rid]["meaning"] = meaning
    for name, L in LAYERS.items():
        for kind, rid in L["rules"].items():
            val = {"width": L["min_width"], "space": L["min_space"], "wide": L["wide_space"], "area": L["min_area"]}[kind]
            if kind == "area":                       # the deck writes areas as "um2" (no plain um value)
                r = rules.get(rid)
                m = re.search(r"(\d+(?:\.\d+)?)\s*um", r["description"]) if r else None
                if not r:
                    problems.append(f"{rid}: not found ({name} min area {val})")
                elif m and abs(float(m.group(1)) - val) > 1e-9:
                    problems.append(f"{rid}: curated area {val} vs deck {m.group(1)}")
            else:
                check(rid, val, f"{name} {kind}")
            key_ids.append(rid)
    for v in VIAS:
        key_ids += [r for r in v["rules"] if r in rules]
    for rid in key_ids:
        if rid in rules:
            rules[rid]["key"] = True
    out = {
        "pdk": "sky130A", "grid_um": C.GRID,
        "source": {"full_deck": C.KL_DRC_DECK_FULL, "mr_deck": C.KL_DRC_DECK,
                   "note": "values parsed from the .output() statements of the KLayout decks; layer table curated (spec section 6)"},
        "layers": {k: {**{a: b for a, b in v.items() if a != "rules"}, "rule_ids": v["rules"], "flow_use": FLOW_USE[k],
                       **({"route_default": ROUTE_DEFAULTS[k]} if k in ROUTE_DEFAULTS else {})} for k, v in LAYERS.items()},
        "vias": VIAS,
        "key_rule_ids": sorted(set(key_ids)),
        "rules": sorted(rules.values(), key=lambda r: r["rule_id"]),
        "curation_check": problems,
    }
    json.dump(out, open(os.path.join(HERE, "sky130_key_rules.json"), "w"), indent=1)

    md = ["# SKY130A key design rules (cheat sheet)", "",
          "All values in um. Snap every coordinate to the 0.005 um grid. Anything not listed: call `get_drc_rule` / `get_layer_info`.",
          "", "## Front-end layers (devices)", "", "| Rule | Value | Meaning |", "|---|---|---|"]
    md += [f"| {r} | {v:g} | {m} |" for r, v, m in KEY_FRONT]
    md += ["", "## Back-end layers (routing)", "",
           "| Layer | Min width | Min space | Wide-metal space (>3 um) | Min area (um2) | Sheet R (ohm/sq) | Use in this flow |", "|---|---|---|---|---|---|---|"]
    for k, v in LAYERS.items():
        md.append(f"| {k} | {v['min_width']:g} | {v['min_space']:g} | {v['wide_space'] or '-'} | {v['min_area']:g} | {v['sheet_r']:g} | {FLOW_USE[k]} |")
    md += ["", "## Contacts and vias", "", "| Cut | Connects | Size | Min space | Bottom enclosure | Top enclosure |", "|---|---|---|---|---|---|"]
    md += [f"| {v['cut']} | {v['connects'][0]} -> {v['connects'][1]} | {v['size']:g} | {v['min_space']:g} | {v['bottom_enclosure']} | {v['top_enclosure']} |" for v in VIAS]
    md += ["", "## MiM capacitor (capm)", ""] + [f"- {r}: {m} {v:g}" for r, v, m in KEY_CAPM]
    md += ["", "## Component spacing used by the placer", "",
           "- two n-wells at different potential, or not merged: >= 1.27 (nwell.2a)",
           "- n+ diffusion to an n-well: >= 0.34 (difftap.9); tap ring to tap ring: >= 0.27 (difftap.3)", ""]
    open(os.path.join(HERE, "sky130_key_rules.md"), "w").write("\n".join(md))
    print(f"{len(rules)} rules ({len(full)} full deck, {len(mr)} mr deck), {len(set(key_ids))} key rules")
    for p in problems:
        print("  CHECK:", p)


if __name__ == "__main__":
    main()
