#!/usr/bin/env bash
# Serve the default local model (env.sh: Qwen3.5-9B) on one GPU and run the cell designs with the agents, amplifiers first.
#   scripts/eval_cells_job.sh <gpu> <port>        model-free parts stay off; summary -> results/cells_<model>_agents_only.md
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; cd "$HERE/.."; source env.sh
GPU=$1; PORT=$2; TAG=${OLA_MODEL_NAME}
serve/start_vllm.sh $GPU $PORT > logs/vllm_${TAG}_$PORT.log 2>&1 &
SP=$!
trap 'kill $SP 2>/dev/null; pkill -u $USER -f "vllm serve.*--port $PORT" 2>/dev/null' EXIT
for i in $(seq 1 180); do curl -s -m 5 http://127.0.0.1:$PORT/v1/models > /dev/null && break; sleep 5; done
AMP=($(ls designs | grep -E "^(ota|opamp|comp_)" | sort)); REST=($(ls designs | grep -v "^pll_\|^_" | grep -vE "^(ota|opamp|comp_)" | sort))
ALL=("${AMP[@]}" "${REST[@]}"); batches=(); cur=""; c=0
for d in "${ALL[@]}"; do cur="${cur:+$cur,}$d"; c=$((c+1)); [ "$c" -eq 3 ] && { batches+=("$cur"); cur=""; c=0; }; done
[ -n "$cur" ] && batches+=("$cur")
scripts/run_batches.sh $PORT "${batches[@]}" > logs/cells_${TAG}_agents_only.log 2>&1
$OLA_PY - <<PY
import json, re, os
rows, log = [], open("logs/cells_${TAG}_agents_only.log").read()
dirs = dict(re.findall(r"\[(\w+)\] run dir (\S+)", log))
for d, rd in dirs.items():
    try:
        rec = json.load(open(os.path.join(rd, "run_record.json")))
    except Exception:
        rows.append((d, "no record", "", "", "", "", "")); continue
    so = rec.get("signoff") or {}
    fb = "; ".join(rec.get("fallbacks") or [])[:110]
    sz = ((so.get("metrics") or {}).get("floorplan") or {})
    rows.append((d, "clean" if so.get("clean") else ("sign-off not clean" if so else "stopped before sign-off"), so.get("drc_magic", {}).get("count"), so.get("drc_klayout", {}).get("count"),
                 str(so.get("lvs", {}).get("result"))[:26], sz.get("area_um2"), f"{rec.get('wall_clock_s')} s" + (f"; {fb}" if fb else "")))
ok = sum(r[1] == "clean" for r in rows)
L = ["# Cell designs by the agents only (${TAG}, model-free parts off)", "", f"{ok} of {len(rows)} designs ended DRC- and LVS-clean. One run each, in the order they ran (amplifiers first).", "",
     "| Design | Result | Magic DRC | KLayout DRC | LVS | Area (um2) | Time; what stopped it |", "|---|---|---|---|---|---|---|"]
L += [f"| {r[0]} | {r[1]} | {r[2]} | {r[3]} | {r[4]} | {r[5]} | {r[6]} |" for r in rows]
open("results/cells_${TAG}_agents_only.md", "w").write("\n".join(L) + "\n")
print(f"{ok} of {len(rows)} clean")
PY
echo "ALL DONE"
