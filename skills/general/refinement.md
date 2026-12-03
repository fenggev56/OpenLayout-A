# Skill: a refinement round

The stage already passes its hard rules. A refinement round has one aim: a measurably lower cost. The harness measures the
cost before and after; if it is not lower, or a hard rule fails, the layout is put back as it was.

1. `get_cost`: the cost, its parts, and the largest losses, each with the object and a way to reduce it.
2. Take the LARGEST loss. Make one change aimed at it (two at most).
3. `get_cost` again. Lower: keep it. Not lower: undo it and try the next loss.
4. `check_rules`: every hard rule still passes. Then `finish_stage` with the cost before and after in one sentence.

Do not re-do what already works, and do not start over: a refinement round changes little and measures every change.
