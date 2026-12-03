#!/usr/bin/env python3
"""Tool-layer test with a fixed, non-LLM policy (no reference data): group by type/W/L, common-centroid rows,
vertical stack, one met3 column per net in the right channel. It proves that the tools alone can produce a
DRC/LVS-clean layout, and it is the baseline the agents are compared with (`--policy scripted`).

  python tests/scripted_flow.py <design> [run_dir]
"""
import json, os, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ola.scripted import run


if __name__ == "__main__":
    name = sys.argv[1]
    run_dir = sys.argv[2] if len(sys.argv) > 2 else tempfile.mkdtemp()
    s, _ = run(name, run_dir)
    print(json.dumps(s, indent=1))
