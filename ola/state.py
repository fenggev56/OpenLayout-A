"""Layout state: the single source of truth. Plain JSON, read and changed only through tools.

  components   {name: {devices, rows, rings, box, fixed, orient, offset}}
  wires, vias  routing geometry, every shape tagged with its net
  pins         one label per pin net
The GDS is generated from this object (engine.py). A snapshot is saved after every stage and after every
state-changing tool call, so a failed stage can be rolled back and retried.
"""
import copy, json, os, time
import os
import pickle


def new_state(design_name):
    from . import config as C
    return {
        "design": design_name,
        # generation of the device generators: 2 = compact MOS rows by default (source / drain tracks over the diffusion, supply strips
        # and dummy gates straight into the tap ring, tight ring), each choosable per component (Engine.style). A state without it
        # keeps the earlier geometry.
        # 3 (2026-11-28, from a classic pair layout and the rules of a layout course): rows in mirrored pairs around one gate
        # channel, two via1 cuts on a track over the diffusion. A state with 2 keeps stacked rows and single cuts.
        # 4 (2026-11-28, from LDO pass devices of 7 and 11 rows): a tap bar between the row groups of an array taller than 29 um
        # (latch-up rules LU.2 / LU.3). A state with 3 keeps tall arrays without it.
        # 5 (2026-12-02, from dynamic comparators with one-finger devices): a row that is the mirror image of itself under a
        # matched pair is ORIENTED as a mirror image (both nets of the pair get the same strips, end strips and dummy gates), and
        # make_array takes mirror rows for a matched pair when its usual pattern leaves the pair's nets unequal.
        "gen": 5,
        # "quiet": MOS rows are oriented so that dummies sit against supply diffusion where possible (arraygen.orient_row);
        # a state without that value was routed on the earlier orientation
        "dummy_strips": "quiet" if C.BALANCE else "as_before",
        "cap_dummies": "shorted",      # how Engine._gen_cap draws DUM units; a state without this key was routed around the old dummies
        # OLA_BUILD=grid: MOS components are drawn in the grid build unless a component chooses otherwise (Engine.style, "build")
        **({"style": {"build": "grid"}} if os.environ.get("OLA_BUILD") == "grid" else {}),
        "stage": "analysis",
        "analysis": None,
        "components": {},
        "wires": [],
        "vias": [],
        "pins": [],
        "next_id": 1,
        "floorplan_approved": False,
        "placement_done": [],
        "history": [],
    }


def layout_signature(s, component=None):
    """A hash of what is drawn: the components (shapes, boxes, rings, orientation), every wire, via and pin by net, layer and
    place. Ids, the order of the lists and the history are left out, so a layout that was put back from a snapshot, or routed
    again in the same way, has the signature it had before. `component`: only that component and the routing (the loop of one
    component's placement, while other components are placed at the same time)."""
    import hashlib
    comps = s.get("components") or {}
    body = {"components": {n: c for n, c in comps.items() if component is None or n == component},
            "wires": sorted([w.get("net"), w.get("layer"), w.get("rect"), w.get("kind"), bool(w.get("strap"))] for w in s.get("wires") or []),
            "vias": sorted([v.get("net"), v.get("type"), v.get("x"), v.get("y"), v.get("box")] for v in s.get("vias") or []),
            "pins": sorted([p.get("net"), p.get("layer"), p.get("rect")] for p in s.get("pins") or []),
            "folds": s.get("folds"), "gen": s.get("gen"), "dummy_strips": s.get("dummy_strips"), "cap_dummies": s.get("cap_dummies")}
    return hashlib.sha1(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()[:20]


def failing_signature(results):
    """The hard rules that fail with what was measured, as one string: equal for two rounds = the round changed nothing that a
    hard rule measures."""
    return json.dumps(sorted(([r.get("id"), r.get("measured")] for r in results if r.get("status") == "FAIL"), key=lambda x: str(x[0])),
                      sort_keys=True, default=str)


class StateStore:
    """Holds the live state, an undo stack, and writes snapshots to <run>/snapshots/."""

    def __init__(self, design_name, run_dir):
        self.s = new_state(design_name)
        self.run_dir = run_dir
        self.snap_dir = os.path.join(run_dir, "snapshots")
        os.makedirs(self.snap_dir, exist_ok=True)
        self._undo = []
        self._n = 0
        self.version = 0

    # ---- change tracking
    def checkpoint(self):
        """Call before a mutating tool; `rollback_last()` restores it if the tool fails."""
        try:                                             # a pickle round trip is a deep copy too and about ten times faster than
            snap = pickle.loads(pickle.dumps(self.s, pickle.HIGHEST_PROTOCOL))   # copy.deepcopy (the top level of a 67-block DAC spent
        except Exception:                                # 437 of 1180 s of one arrangement in deepcopy, 2026-11-29)
            snap = copy.deepcopy(self.s)
        self._undo.append(snap)
        if len(self._undo) > 50:
            self._undo.pop(0)
        # which layout version this copy is: after a rollback the engine takes its cached shape list of that version again
        # instead of building it from every component, wire and via (Engine.tagged). Kept by object, so a copy that was dropped
        # from the stack by hand (`_undo.pop()` after a success) is forgotten here at the next checkpoint.
        live = {id(x) for x in self._undo}
        self._undo_ver = {k: v for k, v in getattr(self, "_undo_ver", {}).items() if k in live and v[1] is not None}
        self._undo_ver[id(snap)] = (self.version, snap)

    def rollback_last(self):
        if self._undo:
            snap = self._undo.pop()
            was = getattr(self, "_undo_ver", {}).pop(id(snap), None)
            self.s = snap
            self.version += 1
            self.restored = (self.version, was[0]) if (was and was[1] is snap) else None   # (version now, the version it equals)
            return True
        return False

    def commit(self, action):
        self.version += 1
        self.s["history"].append({"t": round(time.time(), 2), "action": action})

    # ---- snapshots
    def snapshot(self, tag):
        self._n += 1
        path = os.path.join(self.snap_dir, f"{self._n:03d}_{tag}.json")
        json.dump(self.s, open(path, "w"), indent=1)
        return path

    def restore(self, path):
        self.s = json.load(open(path))
        self.version += 1
        self._undo.clear()

    def restore_component(self, path, cname):
        """Put back ONE component from a snapshot (other components may have moved on in parallel)."""
        snap = json.load(open(path))
        if cname in snap["components"]:
            self.s["components"][cname] = snap["components"][cname]
            self.version += 1
            self._undo.clear()
            return True
        return False

    def new_id(self, prefix):
        i = self.s["next_id"]
        self.s["next_id"] = i + 1
        return f"{prefix}{i}"
