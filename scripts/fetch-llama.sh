#!/usr/bin/env bash
set -euo pipefail

TAG="${1:-b13710}"
OUT_ROOT="$(cd "$(dirname "$0")/.." && pwd)/bin"

install_variant() {
  local variant="$1"
  local subdir="$2"
  local dest="${OUT_ROOT}/${subdir}"
  mkdir -p "$dest"
  local asset="llama-${TAG}-bin-${variant}.tar.gz"
  local url="https://github.com/ggml-org/llama.cpp/releases/download/${TAG}/${asset}"
  local tmp="/tmp/${asset}"

  echo "Downloading ${url} ..."
  curl -fsSL "$url" -o "$tmp"
  tar -xzf "$tmp" -C "$dest"
  rm -f "$tmp"
  chmod +x "${dest}/llama-server" || true
  echo "Installed ${dest}/llama-server"
}

install_variant "ubuntu-x64" "cpu"
install_variant "ubuntu-cuda-12.8-x64" "cuda"
