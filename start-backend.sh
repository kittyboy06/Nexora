#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

if command -v rustup >/dev/null 2>&1; then
  if ! rustup show active-toolchain >/dev/null 2>&1; then
    echo "Setting default rustup toolchain to stable..."
    rustup default stable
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
