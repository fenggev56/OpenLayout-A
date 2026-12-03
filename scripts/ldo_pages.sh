#!/bin/bash
# The "how it works" page of every FINISHED run of an LDO evaluation pass, into results/debug/ldo_layout.
#   scripts/ldo_pages.sh <tag> [<tag> ...]      (a page that exists is not written again)
cd "$(dirname "$0")/.."; source env.sh >/dev/null 2>&1
out=results/debug/ldo_layout; mkdir -p $out
for tag in "$@"; do
  for model in deepseek qwen; do
    f=logs/$tag/${model}_runs.tsv; [ -f "$f" ] || continue
    tail -n +2 "$f" | while IFS=$'\t' read -r design log rest; do
      [ -f "$log" ] || continue
      grep -q "\] done:\|Traceback\|RuntimeError" "$log" || continue          # finished (or ended with an error)
      run=$(grep -m1 -o "run dir .*" "$log" | sed 's/run dir //'); [ -d "$run" ] || continue
      page=$out/${design}_${model}_${tag}_how_it_works.html
      [ -s "$page" ] && continue
      python3 scripts/trace_html.py "$run" --out "$page" > /dev/null 2>> logs/$tag/pages.err && echo "page $page"
    done
  done
done
echo PAGES_DONE
