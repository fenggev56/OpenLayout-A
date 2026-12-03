# OpenLayout-A environment: source this before running anything.
export OLA_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export PDK_ROOT=/home/USER/PV_agent/opensource/pdks
export PDK=sky130A
export PDKPATH=$PDK_ROOT/$PDK
export KLAYOUT_PATH=$PDKPATH/libs.tech/klayout
export EDA_BIN=/home/USER/PV_agent/opensource/eda/bin
export PATH=$EDA_BIN:$PATH
export OLA_MODEL_PATH=${OLA_MODEL_PATH:-/data/USER/Qwen/Qwen3.5-9B}      # a value already set by the caller is kept
export OLA_MODEL_NAME=${OLA_MODEL_NAME:-qwen3.5-9b}
export OLA_API_BASE=${OLA_API_BASE:-http://127.0.0.1:8111/v1}
export OLA_EVAL_SET=/home/USER/Analog_layout/eval_set
export OLA_TEST_DATA=$OLA_EVAL_SET/tools          # reference flows, scorer and reference data of the evaluation set (ola/config.py)
export OLA_PY=/home/USER/miniforge3/envs/vllm_serve/bin/python
export OLA_NGSPICE=/home/USER/miniforge3/envs/ngspice/bin/ngspice
