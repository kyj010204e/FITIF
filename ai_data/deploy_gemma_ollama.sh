#!/usr/bin/env bash
set -euo pipefail
if [[ ${1:-} != --deploy-approved || $# != 4 ]]; then
  echo "Usage: bash ai_data/deploy_gemma_ollama.sh --deploy-approved MERGED_GGUF SHA256 fitif-gemma4-pilot:TAG" >&2
  exit 2
fi
[[ $3 =~ ^[a-fA-F0-9]{64}$ && $4 =~ ^fitif-gemma4-pilot:[a-zA-Z0-9_-]+$ ]]
gguf=$(realpath -- "$2")
[[ -f "$gguf" && "$gguf" != *$'\n'* && "$gguf" != *'"'* && $(head -c 4 -- "$gguf") == GGUF ]]
actual=$(sha256sum -- "$gguf")
[[ ${actual:0:64} == "${3,,}" ]]
export OLLAMA_HOST=127.0.0.1:11434
export OLLAMA_NO_CLOUD=1
if ollama show "$4" >/dev/null 2>&1; then
  echo "Pilot tag already exists" >&2
  exit 2
fi
modelfile=$(mktemp)
trap 'rm -f -- "$modelfile"' EXIT
printf 'FROM "%s"\n' "$gguf" > "$modelfile"
ollama create "$4" -f "$modelfile"
ollama show "$4"
