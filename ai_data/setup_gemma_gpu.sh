#!/usr/bin/env bash
set -euo pipefail
if [[ ${1:-} != --install-approved || $# != 2 || -e $2 ]]; then
  echo "Usage: bash ai_data/setup_gemma_gpu.sh --install-approved NEW_PRIVATE_VENV" >&2
  exit 2
fi
umask 077
command -v uv >/dev/null
uv --version
venv_parent="$(cd "$(dirname "$2")" && pwd -P)"
export UV_CACHE_DIR="${UV_CACHE_DIR:-$venv_parent/cache/uv}"
export UV_PYTHON_INSTALL_DIR="${UV_PYTHON_INSTALL_DIR:-$venv_parent/python}"
uv venv --managed-python --python 3.12.3 "$2"
python="$2/bin/python"
"$python" --version
uv pip install --python "$python" --index https://download.pytorch.org/whl/cu128 \
  'torch==2.10.0+cu128' 'torchvision==0.25.0+cu128' 'triton==3.6.0' \
  'transformers==5.10.0' 'peft==0.22.0' 'trl==1.19.0' 'bitsandbytes==0.50.2' \
  'datasets>=4,<5' 'accelerate>=1,<2' Pillow
uv pip check --python "$python"
uv pip freeze --python "$python" > "$2/requirements-resolved.txt"
