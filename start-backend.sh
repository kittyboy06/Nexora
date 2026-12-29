#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

if command -v rustup >/dev/null 2>&1; then
  if ! cargo --version >/dev/null 2>&1; then
    echo "Setting default rustup toolchain to stable..."
    rustup default stable
  fi
fi

if [ ! -d "ui/dist" ]; then
  if command -v npm >/dev/null 2>&1 && [ -f "ui/package.json" ]; then
    echo "Building ui/dist for embedded web assets..."
    (cd ui && ([ -d node_modules ] || npm install) && npm run build)
  else
    echo "Creating empty ui/dist placeholder for backend-only build..."
    mkdir -p ui/dist
  fi
fi

if [ ! -f "bin/cpu/llama-server" ] || [ ! -f "bin/cuda/llama-server" ]; then
  if [ -f "scripts/fetch-llama.sh" ]; then
    echo "Downloading Linux CPU and CUDA llama-server binaries..."
    bash scripts/fetch-llama.sh
  fi
fi

export NEXORA_API_TOKEN="${NEXORA_API_TOKEN:-dev-token}"
export NEXORA_BIND="${NEXORA_BIND:-0.0.0.0:8420}"

echo "============================================"
echo "  NEXORA 2.0 - Starting Linux Backend"
echo "  Bind: $NEXORA_BIND"
echo "============================================"

if [ "${NEXORA_RELEASE:-0}" = "1" ]; then
  exec cargo run --release -p nexora-server --bin nexora-server
else
  exec cargo run -p nexora-server --bin nexora-server
fi
