#!/usr/bin/env bash
set -euo pipefail
if [[ ${1:-} != --deploy-approved || $# != 4 ]]; then
  echo "Usage: bash ai_data/deploy_gemma_ollama.sh --deploy-approved MERGED_GGUF SHA256 fitif-gemma4-12b:TAG" >&2
  exit 2
fi
[[ $3 =~ ^[a-fA-F0-9]{64}$ && $4 =~ ^fitif-gemma4-12b:[a-z0-9_-]+$ ]]
gguf=$(realpath -- "$2")
[[ -f "$gguf" && "$gguf" != *[[:cntrl:]]* && "$gguf" != *'"'* && "$gguf" != *'\'* ]]
[[ $(head -c 4 -- "$gguf") == GGUF ]]
actual=$(sha256sum -- "$gguf")
[[ ${actual:0:64} == "${3,,}" ]]
export OLLAMA_HOST=127.0.0.1:11434
export OLLAMA_NO_CLOUD=1
# Serialize registrations made by this script. Keep the lock in the caller's private directory.
exec 9>".fitif-ollama-registration.lock"
flock -n 9
models=$(ollama list)
[[ $models == NAME[[:space:]]* ]]
if awk -v tag="$4" 'NR > 1 && tolower($1) == tag { found=1 } END { exit !found }' <<< "$models"; then
  echo "Candidate tag already exists" >&2
  exit 2
fi
modelfile=$(mktemp)
trap 'rm -f -- "$modelfile"' EXIT
printf 'FROM "%s"\n' "$gguf" > "$modelfile"
ollama create "$4" -f "$modelfile"
ollama show "$4"
