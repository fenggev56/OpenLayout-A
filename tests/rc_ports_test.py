#!/usr/bin/env python3
"""ola/engine.py rc_ports: the R+C netlist gets the ports and net names of the C netlist of the same layout.

Case from pll_shi2007 with a synthesized divider (2026-12-01): Magic extresist named the ground net after a node inside a
standard cell, dropped the port VSS and put a stray name in the port list; the bench then left the circuit without ground."""
import os, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ola.engine import rc_ports

PEX = """* C netlist
.subckt top IN OUT VDD VSS
X0 OUT IN VDD VDD sky130_fd_pr__pfet_01v8 w=1 l=0.15
X1 OUT IN VSS VSS sky130_fd_pr__nfet_01v8 w=1 l=0.15
X2 n1 OUT VSS VSS sky130_fd_pr__nfet_01v8 w=1 l=0.15
C0 OUT VSS 1f
.ends
"""
RC_BAD = """* R+C netlist
.subckt top IN OUT VDD XR0.R2
X0 OUT.t0 IN.t0 VDD.t1 VDD.t0 sky130_fd_pr__pfet_01v8 w=1 l=0.15
X1 OUT.t1 IN.t1 M.u1.VNB.t1 M.u1.VNB.t0 sky130_fd_pr__nfet_01v8
+ w=1 l=0.15
X2 n1.t0 OUT.t2 M.u1.VNB.t3 VSS.n0 sky130_fd_pr__nfet_01v8 w=1 l=0.15
R0 M.u1.VNB.t0 M.u1.VNB.n0 1.5
R1 M.u1.VNB.n0 M.u1.VNB.t1 0.5
R2 M.u1.VNB.n0 VSS.n0 0.7
R3 M.u1.VNB.n0 M.u1.VNB.t3 0.2
R4 VDD VDD.t0 1.0
R5 VDD VDD.t1 1.0
C0 OUT.t0 0 1f
.ends
"""
RC_GOOD = RC_BAD.replace("M.u1.VNB", "VSS").replace("VSS.n0 VSS.n0", "VSS.n0 VSS.n1").replace("XR0.R2", "VSS").replace("R3 VSS.n0 VSS.t3 0.2", "R3 VSS.n0 VSS.t3 0.2\nR6 VSS VSS.n0 0.1")
fails = 0


def ok(c, text):
    global fails
    fails += not c
    print(("ok  " if c else "FAIL"), text)


with tempfile.TemporaryDirectory() as d:
    p, r = os.path.join(d, "pex.spice"), os.path.join(d, "rc.spice")
    open(p, "w").write(PEX)
    open(r, "w").write(RC_BAD)
    out = rc_ports(r, p, "top")
    txt = open(r).read()
    head = [l for l in txt.splitlines() if l.startswith(".subckt")][0].split()
    ok(out and out["renamed"] == {"M.u1.VNB": "VSS"}, f"the net named after a cell-internal node is VSS again: {out}")
    ok(head[2:] == ["IN", "OUT", "VDD", "VSS"], f"the port list is the one of the C netlist: {head[2:]}")
    ok("M.u1.VNB" not in txt and "XR0.R2" not in txt, "no cell-internal name and no stray port left")
    nodes = set(x for l in txt.splitlines() if l[:1] in "RX" for x in l.split()[1:5] if "=" not in x)
    ok("VSS" in nodes, "a node carries the port name VSS (the best-connected node of the net)")
    res = [l.split()[1:3] for l in txt.splitlines() if l.startswith("R")]
    ok(len(res) == 6 and all(a != b for a, b in res), f"all 6 resistors kept, none shorted by the renaming: {res}")
    ok(len([l for l in txt.splitlines() if l.startswith("X")]) == 3, "3 devices kept")
    open(r, "w").write(RC_GOOD)
    before = open(r).read()
    out = rc_ports(r, p, "top")
    ok(out == {"renamed": {}, "ports_added": [], "ports_dropped": [], "ports_missing": []} and open(r).read() == before, f"a netlist that is already right is left untouched: {out}")
    open(r, "w").write(RC_BAD.replace("X2 n1.t0 OUT.t2 M.u1.VNB.t3 VSS.n0 sky130_fd_pr__nfet_01v8 w=1 l=0.15\n", ""))
    before = open(r).read()
    ok(rc_ports(r, p, "top") is None and open(r).read() == before, "a different device list: nothing is changed")
print(f"\n{fails} failure(s)")
sys.exit(1 if fails else 0)
