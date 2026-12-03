#!/usr/bin/env bash
# A clean copy of the project for a public or private git repository:  release/OpenLayout-A/
#   scripts/export_github.sh            (run it again after changes; the .git folder of the copy is kept)
# Copied: the code, the skills and rules, three example designs (the files the agents get), the development log, the two
# READMEs of docs/github/, the demo video and three pictures. Left out: runs, logs, results, caches, every key file, and
# all other designs. Paths with a user name are replaced by /home/USER and /data/USER. The script stops if anything that
# looks like a key, or the user name, is still in the copy.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUT="$ROOT/release/OpenLayout-A"
DESIGNS="${DESIGNS:-opamp_miller pll_shi2007 adc_prefasi2009}"
VIDEO="${VIDEO:-$ROOT/results/demo_video/pll_shi2007_demo_github.mp4}"
mkdir -p "$OUT"
find "$OUT" -mindepth 1 -maxdepth 1 ! -name .git ! -name LICENSE -exec rm -rf {} +      # the licence was added on GitHub: it stays
cd "$ROOT"
for d in ola scripts tests skills principles pdk knowledge constraints_pll serve; do
  rsync -a --exclude '__pycache__' --exclude '*.pyc' --exclude '.tmp_*' --exclude '*.key' --exclude '.env*' "$d" "$OUT/"
done
cp env.sh run.py run_pll.py evaluate.py "$OUT/"
mkdir -p "$OUT/designs" "$OUT/docs" "$OUT/demo"
for d in $DESIGNS; do rsync -aL --exclude '__pycache__' "designs/$d" "$OUT/designs/"; done       # -L: the designs are links into the evaluation set
cp README.md "$OUT/docs/DEVELOPMENT_LOG.md"
cp docs/github/README.md docs/github/README_zh.md "$OUT/"
[ -f "$VIDEO" ] && cp "$VIDEO" "$OUT/demo/pll_shi2007_demo.mp4"
ANIM="${ANIM:-$ROOT/results/demo_video/pll_shi2007_demo_anim.webp}"      # the animated picture the README shows (scripts/demo_animation.py)
[ -f "$ANIM" ] && cp "$ANIM" "$OUT/demo/pll_shi2007_demo.webp"
S="$ROOT/results/demo_video/stills"
[ -f "$S/12_signoff.png" ] && cp "$S/12_signoff.png" "$OUT/demo/signoff.png"
[ -f "$S/07_block_routing.png" ] && cp "$S/07_block_routing.png" "$OUT/demo/block_routing.png"
[ -f "$S/10_top_floorplan.png" ] && cp "$S/10_top_floorplan.png" "$OUT/demo/top_floorplan.png"
cat > "$OUT/.gitignore" <<'EOG'
runs/
logs/
results/
release/
__pycache__/
*.pyc
*.key
.env*
EOG
# user names in paths -> placeholders (text files only)
U="$(id -un)"
grep -rIlZ -e "$U" -e "/data/USER" "$OUT" --exclude-dir=.git | xargs -0 -r sed -i "s#/data/USER#/data/USER#g; s#$U#USER#g"
# other people's user names that appear in paths of import scripts
OTHERS="${OTHERS:-OTHERUSER}"
for n in $OTHERS; do grep -rIlZ -e "$n" "$OUT" --exclude-dir=.git | xargs -0 -r sed -i "s#$n#OTHERUSER#g"; done
# the checks: nothing that looks like a key, no user name, no file over GitHub's limit
bad=0
if grep -rIlE "sk-[A-Za-z0-9_-]{20,}|hf_[A-Za-z0-9]{20,}|gh[pousr]_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY" "$OUT" --exclude-dir=.git; then echo "STOP: the files above contain something that looks like a key"; bad=1; fi
if grep -rIl -e "$U" "$OUT" --exclude-dir=.git; then echo "STOP: the files above still contain the user name"; bad=1; fi
left=$(grep -rIhoE "/home/[A-Za-z0-9_.-]+" "$OUT" --exclude-dir=.git | sort -u | grep -vE "^/home/(USER|OTHERUSER|user|someone)$" || true)
if [ -n "$left" ]; then echo "STOP: home folders of real users are still named: $left"; bad=1; fi
if find "$OUT" -name '*.key' -o -name '.env*' | grep -v "/.git/" | grep .; then echo "STOP: key or environment files in the copy"; bad=1; fi
big=$(find "$OUT" -path "$OUT/.git" -prune -o -type f -size +95M -print)
if [ -n "$big" ]; then echo "STOP: over GitHub's 100 MB file limit: $big"; bad=1; fi
[ $bad -eq 0 ] || exit 1
echo "export ready: $OUT  ($(du -sh --exclude=.git "$OUT" | cut -f1), $(find "$OUT" -path "$OUT/.git" -prune -o -type f -print | wc -l) files)"
