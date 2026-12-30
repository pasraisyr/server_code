#!/usr/bin/env bash
# Run on a machine WITH internet (e.g. a Mac), not on ptgpu2.
#
# 1. Compiles requirements.in → requirements.lock for linux x86_64 / CPython 3.12.
# 2. Downloads every pin as a Linux wheel into ./wheels (~2.7 GB, mostly CUDA).
#
# ptgpu2 reaches download.pytorch.org, but that index redirects the CUDA
# wheels to pypi.nvidia.com, which is blocked, and PyPI is blocked too. So
# everything travels in the wheelhouse and the install is fully offline:
#
#   rsync -a wheels/ ptgpu2:/AI-DATA/mom/wheels/
#
# Once the network team opens pypi.org / files.pythonhosted.org, this script
# is only needed to refresh the lock.
set -euo pipefail
cd "$(dirname "$0")/.."
WH="${WHEELS:-wheels}"
PIP="${PIP:-python3 -m pip}"

uv pip compile requirements.in -o requirements.lock \
  --python-version 3.12 --python-platform x86_64-manylinux_2_28 \
  --index-url https://pypi.org/simple \
  --extra-index-url https://download.pytorch.org/whl/cu130 \
  --index-strategy unsafe-best-match --emit-index-annotation --no-header -q

pins=$(grep -oE '^[A-Za-z0-9_.-]+==[^ ]+' requirements.lock)

mkdir -p "$WH"
# pip does not expand --platform to older glibc tags, so list them all; the
# CUDA wheels use odd ones (nccl: manylinux_2_18, cupti: manylinux_2_25).
# RHEL 9 is glibc 2.34.
PLAT=(--platform manylinux2014_x86_64 --platform manylinux1_x86_64)
for g in $(seq 5 34); do PLAT+=(--platform "manylinux_2_${g}_x86_64"); done
INDEXES=(--index-url https://download.pytorch.org/whl/cu130
         --extra-index-url https://pypi.org/simple
         --extra-index-url https://pypi.nvidia.com)
for pin in $pins; do
  $PIP download -q --no-deps --only-binary=:all: "${PLAT[@]}" "${INDEXES[@]}" \
    --python-version 3.12 --implementation cp -d "$WH" "$pin" \
    || $PIP wheel -q --no-deps -w "$WH" "$pin"   # sdist-only: build (pure Python)
done
echo "$(echo "$pins" | wc -w | tr -d ' ') pins →$(ls "$WH" | wc -l | tr -d ' ') wheels in $WH ($(du -sh "$WH" | cut -f1))"
