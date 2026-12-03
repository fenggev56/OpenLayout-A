#!/usr/bin/env python3
"""Extract what constrains the SHAPE of the passive devices and write it where the agents read it.

  scripts/extract_skills.py      ->  skills/general/passive_rules.json, and the table between the RULES markers of skills/general/passive_shapes.md

Two sources, nothing typed by hand:
  - the SKY130A design rules of the MIM capacitor (capm.*) and the poly resistor (rpm.*): pdk/sky130_key_rules.json
  - the constants of the generators that draw the arrays (ola/flow/arraygen.py, ola/engine.py): pitches, enclosures, ring gap
From them: the pitch of a unit in an array and the formulas for the size of an array of R rows x C columns.
"""
import json, os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from ola.flow import arraygen as ag
from ola import engine as E

rules = {r["rule_id"]: r for r in json.load(open(os.path.join(ROOT, "pdk", "sky130_key_rules.json")))["rules"]}
pick = lambda ids: {i: {"value_um": rules[i]["value_um"], "meaning": rules[i].get("meaning") or rules[i]["description"]} for i in ids if i in rules}
CA = ag.CapArray
out = {
    "source": "pdk/sky130_key_rules.json + generator constants; made by scripts/extract_skills.py",
    "mim_capacitor": {
        "rules": pick(["capm.1", "capm.2a", "capm.2b", "capm.3", "capm.6", "capm.11"]),
        "generator": {"bottom_plate_enclosure_um": CA.PLATE, "gap_between_units_in_a_row_um": CA.GAPX, "gap_to_other_met3_um": CA.CAPM_M3,
                      "track_pitch_um": ag.TP, "track_width_um": ag.TW},
        "unit_pitch_x_um": "w + %.2f" % CA.GAPX,
        "row_pitch_um": "w + %.2f + %.2f x (bottom-plate nets in the row)" % (CA.PLATE + CA.CAPM_M3 + 0.05 + 0.2 + CA.PLATE + 0.2, ag.TP),
        "array_width_um": "C x w + (C - 1) x %.2f + %.2f" % (CA.GAPX, 2 * CA.PLATE),
        "free_choices": ["number of rows (1 .. number of units)", "rows of unequal length when the capacitor is not matched (L, T or staircase outline)",
                         "dummy ring only when matched", "order of the units (matched: common centroid)"],
        "fixed": ["the unit size w x w and the number of units (they set the capacitance)", "one component per top-plate net and unit size",
                  "nothing on met3 or met4 over the array; met5 may cross it"]},
    "poly_resistor": {
        "rules": pick(["rpm.1a", "rpm.2", "rpm.3", "rpm.7"]),
        "generator": {"stripe_pitch_um": 0.83, "row_side_margin_um": 0.6, "track_pitch_um": ag.TP},
        "row_width_um": "1.2 + (n - 1) x 0.83 for n stripes (dummies count)",
        "row_height_um": "stripe length L + contact pads + one met2 track per net below and above (about L + 3)",
        "free_choices": ["number of rows (a chain of n stripes in 1 row is wide and low; in k rows it is n/k wide and k times as high)",
                         "rows of unequal length", "dummy stripes only when matched (a single stripe always needs one on each side: rpm.1a)"],
        "fixed": ["stripe width, length L and the number of stripes (they set the resistance)", "at least 2 stripes in a row (implant width rpm.1a)"]},
    "ring": {"gap_array_to_tap_ring_um": E.RING_GAP, "note": "a p+ tap ring adds about %.1f um on every side" % (E.RING_GAP + 0.6)},
}
os.makedirs(os.path.join(ROOT, "skills", "general"), exist_ok=True)
json.dump(out, open(os.path.join(ROOT, "skills", "general", "passive_rules.json"), "w"), indent=1)
T = ["| Device | Rule | Value (um) | What it means for the shape |", "|---|---|---|---|"]
for dev, key in (("MIM capacitor", "mim_capacitor"), ("poly resistor", "poly_resistor")):
    for rid, r in out[key]["rules"].items():
        T.append(f"| {dev} | {rid} | {r['value_um']} | {r['meaning']} |")
T += ["", f"- Unit capacitor w x w in an array: pitch in x = {out['mim_capacitor']['unit_pitch_x_um']} um; row pitch = {out['mim_capacitor']['row_pitch_um']} um; "
          f"array width = {out['mim_capacitor']['array_width_um']} um.",
      f"- Resistor row: width = {out['poly_resistor']['row_width_um']}; height = {out['poly_resistor']['row_height_um']}.",
      f"- Tap ring: {out['ring']['note']}."]
md = os.path.join(ROOT, "skills", "general", "passive_shapes.md")
if os.path.exists(md):
    s = open(md).read()
    a, b = s.index("<!-- RULES:BEGIN -->") + len("<!-- RULES:BEGIN -->"), s.index("<!-- RULES:END -->")
    open(md, "w").write(s[:a] + "\n" + "\n".join(T) + "\n" + s[b:])
print("\n".join(T))
