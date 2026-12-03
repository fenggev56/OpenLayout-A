#!/usr/bin/env bash
# Checks every template in templates/:
#   1. runs its testbench tb/tb_<name>.v with iverilog/vvp (must print "PASS <name>"),
#   2. synthesizes it with yosys to sky130_fd_sc_hd with the default parameters
#      (no unmapped cell, no latch),
#   3. synthesizes it again with USE_RESET = 0 (no flip-flop with reset or set, no latch,
#      area not above the default).
# Prints one line per template and exits non-zero if anything fails.
#
# usage: ./check.sh [--write-index] [name ...]     no name: all templates
#   --write-index   also write the measured cells_default / area_um2_default into index.json
# environment: YOSYS, LIB (liberty file), JOBS (parallel jobs, default 8), KEEP=1 (keep logs)

set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
YOSYS="${YOSYS:-/home/USER/.local/bin/yosys}"
[ -x "$YOSYS" ] || YOSYS="$(command -v yosys || true)"
LIB="${LIB:-/home/USER/PV_agent/opensource/pdks/sky130A/libs.ref/sky130_fd_sc_hd/lib/sky130_fd_sc_hd__tt_025C_1v80.lib}"
JOBS="${JOBS:-8}"

# ---- one synthesis run: synth <name> <USE_RESET> <prefix>; leaves <prefix>.log and <prefix>.stat
synth() {
    "$YOSYS" -p "read_verilog $HERE/templates/$1.v; chparam -set USE_RESET $2 $1; \
                 synth -top $1 -flatten; dfflibmap -liberty $LIB; abc -liberty $LIB; opt_clean; \
                 tee -o $3.stat stat -liberty $LIB" > "$3.log" 2>&1
}
cells_of() { awk '$3 == "cells" {c = $1} END {print c + 0}' "$1"; }
area_of()  { awk '/Chip area/ {a = $NF} END {printf "%.2f", a + 0}' "$1"; }

# ---- all checks of one template; writes the result line to <workdir>/<name>.result
check_one() {
    local n="$1" w="$2" out why="" c1 a1 c0 a0
    {
        # 1. testbench
        if ! iverilog -g2001 -s "tb_$n" -o "$w/tb_$n.vvp" "$HERE/tb/tb_$n.v" "$HERE"/templates/*.v > "$w/tb_$n.log" 2>&1; then
            why="testbench does not compile"
        else
            out="$(vvp -n "$w/tb_$n.vvp" 2>&1)"
            printf '%s\n' "$out" >> "$w/tb_$n.log"
            if [ "$out" != "PASS $n" ]; then
                why="testbench: $(printf '%s\n' "$out" | grep -m1 '^FAIL' || printf '%s' "$out" | head -1)"
            fi
        fi
        # 2. synthesis with the defaults
        if [ -z "$why" ]; then
            if ! synth "$n" 1 "$w/$n.rst"; then why="yosys failed (default parameters)"
            elif grep -q -i -E '__dl[xrc]|latch' "$w/$n.rst.stat" || grep -q -E '^[[:space:]]*Latch inferred' "$w/$n.rst.log"; then
                why="latch inferred (default parameters)"
            elif grep -q -F '$' "$w/$n.rst.stat"; then why="cells left unmapped (default parameters)"
            fi
        fi
        # 3. synthesis without reset
        if [ -z "$why" ]; then
            if ! synth "$n" 0 "$w/$n.norst"; then why="yosys failed (USE_RESET=0)"
            elif grep -q -i -E '__dl[xrc]|latch' "$w/$n.norst.stat" || grep -q -E '^[[:space:]]*Latch inferred' "$w/$n.norst.log"; then
                why="latch inferred (USE_RESET=0)"
            elif grep -q -F '$' "$w/$n.norst.stat"; then why="cells left unmapped (USE_RESET=0)"
            elif grep -q -E '__(dfr|dfs|dfb|sdfr|sdfs|sdfb)' "$w/$n.norst.stat"; then
                why="flip-flop with reset or set in the USE_RESET=0 netlist"
            fi
        fi
        if [ -z "$why" ]; then
            c1=$(cells_of "$w/$n.rst.stat");   a1=$(area_of "$w/$n.rst.stat")
            c0=$(cells_of "$w/$n.norst.stat"); a0=$(area_of "$w/$n.norst.stat")
            if [ "$c1" -eq 0 ] || [ "$c0" -eq 0 ]; then why="no cells in the netlist"
            elif awk -v x="$a0" -v y="$a1" 'BEGIN {exit !(x > y)}'; then
                why="USE_RESET=0 netlist is larger ($a0 um2) than the default ($a1 um2)"
            fi
        fi
        if [ -z "$why" ]; then
            printf 'PASS %-12s cells=%-4s area_um2=%-8s | USE_RESET=0: cells=%-4s area_um2=%s\n' "$n" "$c1" "$a1" "$c0" "$a0"
        else
            printf 'FAIL %s: %s\n' "$n" "$why"
        fi
    } > "$w/$n.result"
}

if [ "${1:-}" = "--one" ]; then check_one "$2" "$3"; exit 0; fi

WRITE_INDEX=0
if [ "${1:-}" = "--write-index" ]; then WRITE_INDEX=1; shift; fi

for tool in iverilog vvp; do
    command -v "$tool" > /dev/null || { echo "FAIL: $tool not found on PATH"; exit 2; }
done
[ -n "$YOSYS" ] && [ -x "$YOSYS" ] || { echo "FAIL: yosys not found (set YOSYS)"; exit 2; }
[ -r "$LIB" ] || { echo "FAIL: liberty file not found (set LIB): $LIB"; exit 2; }

if [ $# -gt 0 ]; then NAMES="$*"
else NAMES="$(cd "$HERE/templates" && ls *.v | sed 's/\.v$//' | sort)"; fi

WORK="$(mktemp -d "${TMPDIR:-/tmp}/digital_check.XXXXXX")"
export YOSYS LIB
printf '%s\n' $NAMES | xargs -P "$JOBS" -I{} bash "$0" --one {} "$WORK"

fail=0; total=0
for n in $NAMES; do
    total=$((total + 1))
    if [ ! -f "$HERE/templates/$n.v" ]; then echo "FAIL $n: no such template"; fail=$((fail + 1)); continue; fi
    if [ ! -f "$HERE/tb/tb_$n.v" ];    then echo "FAIL $n: no testbench";    fail=$((fail + 1)); continue; fi
    line="$(cat "$WORK/$n.result" 2> /dev/null)"
    [ -n "$line" ] || line="FAIL $n: check did not run"
    echo "$line"
    case "$line" in PASS*) ;; *) fail=$((fail + 1)) ;; esac
done

# index.json must list exactly the templates; with --write-index the measured numbers go in
if command -v python3 > /dev/null && [ -f "$HERE/index.json" ]; then
    python3 - "$HERE" "$WORK" "$WRITE_INDEX" $NAMES <<'PY' || fail=$((fail + 1))
import json, os, re, sys
here, work, write = sys.argv[1], sys.argv[2], sys.argv[3] == "1"
checked = sys.argv[4:]
path = os.path.join(here, "index.json")
idx = json.load(open(path))
names = sorted(f[:-2] for f in os.listdir(os.path.join(here, "templates")) if f.endswith(".v"))
listed = sorted(e["name"] for e in idx)
ok = True
if names != listed:
    print("FAIL index.json: templates and index differ:", sorted(set(names) ^ set(listed)))
    ok = False
text = open(path).read()
changed = False
for e in idx:
    if e["name"] not in checked:
        continue
    try:
        line = open(os.path.join(work, e["name"] + ".result")).read()
    except OSError:
        continue
    m = re.match(r"PASS \S+\s+cells=(\d+)\s+area_um2=([\d.]+)", line)
    if not m:
        continue
    cells, area = int(m.group(1)), float(m.group(2))
    if (e.get("cells_default"), e.get("area_um2_default")) != (cells, area):
        if write:
            # replace the two numbers of this entry in place, the layout of the file stays
            pat = r'("name": "%s".*?"cells_default": )[^,]+(,\s*"area_um2_default": )[-\d.eE+]+' % e["name"]
            text, k = re.subn(pat, lambda mm: "%s%d%s%s" % (mm.group(1), cells, mm.group(2), area), text, 1, re.S)
            changed = changed or k == 1
            if k != 1:
                print("FAIL index.json: cannot find the size fields of", e["name"])
                ok = False
        else:
            print("note  %s: index.json has cells=%s area=%s, measured cells=%d area=%.2f "
                  "(run ./check.sh --write-index)" % (e["name"], e.get("cells_default"),
                                                      e.get("area_um2_default"), cells, area))
if changed:
    json.loads(text)
    open(path, "w").write(text)
    print("index.json updated")
sys.exit(0 if ok else 1)
PY
fi

if [ "$fail" -eq 0 ]; then
    echo "all $total templates pass"
    [ "${KEEP:-0}" = "1" ] && echo "logs kept in $WORK" || rm -rf "$WORK"
    exit 0
fi
echo "$fail of $total checks FAILED; logs kept in $WORK"
exit 1
