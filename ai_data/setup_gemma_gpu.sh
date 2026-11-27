#!/usr/bin/env bash
set -euo pipefail
if [[ ${1:-} != --install-approved || $# != 2 || -e $2 ]]; then
  echo "Usage: bash ai_data/setup_gemma_gpu.sh --install-approved NEW_PRIVATE_VENV" >&2
  exit 2
fi
umask 077
python3.12 -m venv "$2"
python="$2/bin/python"
"$python" -m pip install --index-url https://download.pytorch.org/whl/cu128 'torch==2.10.0'
"$python" -m pip install 'torch==2.10.0' 'transformers==5.10.0' 'trl>=0.29,<2' 'peft>=0.18,<1' \
  'bitsandbytes>=0.49,<1' 'datasets>=4,<5' 'accelerate>=1,<2'
"$python" -m pip check
"$python" -m pip freeze > "$2/requirements-resolved.txt"
