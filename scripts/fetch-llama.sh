#!/usr/bin/env bash
set -euo pipefail

TAG="${1:-}"
if [ -z "$TAG" ]; then
  TAG="$(curl -fsSL "https://api.github.com/repos/ggml-org/llama.cpp/releases?per_page=10" 2>/dev/null \
    | sed -n 's/.*"tag_name": *"\(b[0-9]*\)".*/\1/p' | head -n1 || true)"
  TAG="${TAG:-b13793}"
fi

OUT_ROOT="$(cd "$(dirname "$0")/.." && pwd)/bin"

flatten_bin_dir() {
  local dest="$1"
  if [ ! -f "${dest}/llama-server" ]; then
    local found
    found="$(find "$dest" -type f -name "llama-server" | head -n1 || true)"
    if [ -n "$found" ]; then
      local srcdir
      srcdir="$(dirname "$found")"
      cp -af "${srcdir}/." "$dest/" 2>/dev/null || true
    fi
  fi
  find "$dest" -type f -name "*.so*" -exec cp -af {} "$dest/" \; 2>/dev/null || true
  chmod +x "${dest}/llama-server" || true
}

download_extract() {
  local asset="$1"
  local dest="$2"
  local url="https://github.com/ggml-org/llama.cpp/releases/download/${TAG}/${asset}"
  local tmp="/tmp/${asset}"
  echo "Downloading ${url} ..."
  curl -fsSL "$url" -o "$tmp"
  tar -xzf "$tmp" -C "$dest"
  rm -f "$tmp"
}

# 1. Non-CUDA (CPU)
CPU_DIR="${OUT_ROOT}/cpu"
mkdir -p "$CPU_DIR"
download_extract "llama-${TAG}-bin-ubuntu-x64.tar.gz" "$CPU_DIR"
flatten_bin_dir "$CPU_DIR"
if [ ! -f "${CPU_DIR}/llama-server" ]; then
  echo "ERROR: CPU llama-server not found in ${CPU_DIR}" >&2
  exit 1
fi
echo "Installed CPU: ${CPU_DIR}/llama-server"

# 2. CUDA (llama-server + cudart shared libraries)
CUDA_DIR="${OUT_ROOT}/cuda"
mkdir -p "$CUDA_DIR"
CUDA_VARIANT=""
for v in "ubuntu-cuda-12.8-x64" "ubuntu-cuda-13.5-x64" "ubuntu-cuda-12.4-x64"; do
  if download_extract "llama-${TAG}-bin-${v}.tar.gz" "$CUDA_DIR" 2>/dev/null; then
    CUDA_VARIANT="$v"
    download_extract "cudart-llama-${TAG}-bin-${v}.tar.gz" "$CUDA_DIR" || true
    break
  fi
done

if [ -z "$CUDA_VARIANT" ]; then
  echo "ERROR: Failed to download CUDA llama-server for tag ${TAG}" >&2
  exit 1
fi

flatten_bin_dir "$CUDA_DIR"
if [ ! -f "${CUDA_DIR}/llama-server" ]; then
  echo "ERROR: CUDA llama-server not found in ${CUDA_DIR}" >&2
  exit 1
fi
echo "Installed CUDA (${CUDA_VARIANT}): ${CUDA_DIR}/llama-server"
