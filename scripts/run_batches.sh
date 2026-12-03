#!/usr/bin/env bash
# Run many designs with the agents, spread over several model servers.
#   scripts/run_batches.sh <port> <batch> [<batch> ...]      a batch is a comma-separated list of designs run at the same time;
#                                                            the batches of one call run one after another on that server
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$HERE/../env.sh"
PORT=$1; shift
export OLA_API_BASE=http://127.0.0.1:$PORT/v1 OLA_REVIEW_API_BASE=http://127.0.0.1:$PORT/v1
cd "$HERE/.."
for b in "$@"; do
  echo "== $(date +%T) port $PORT batch $b"
  $OLA_PY run.py ${b//,/ }
done
echo "== $(date +%T) port $PORT ALL BATCHES DONE"
