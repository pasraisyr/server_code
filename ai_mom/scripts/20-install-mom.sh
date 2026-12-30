#!/usr/bin/env bash
# Create /AI-DATA/venvs/mom-env on ptgpu2 from requirements.lock.
#
# Separate from speech-env so MoM's packages (pyannote, lightning, ...) can
# never disturb the running voice_chat stack.
#
# Offline by default: ptgpu2 cannot reach PyPI or pypi.nvidia.com, so every
# wheel comes from the wheelhouse scripts/19-lock-and-wheels.sh builds on a
# machine with internet. When the network team opens pypi.org,
# files.pythonhosted.org and pypi.nvidia.com, set USE_PYPI=1 and the
# wheelhouse is no longer needed.
set -euo pipefail
cd "$(dirname "$0")/.."

VENV="${VENV:-/AI-DATA/venvs/mom-env}"
PYTHON="${PYTHON:-/usr/bin/python3.12}"
WHEELS="${WHEELS:-/AI-DATA/mom/wheels}"
TORCH_INDEX="${TORCH_INDEX:-https://download.pytorch.org/whl/cu130}"
export PIP_CACHE_DIR="${PIP_CACHE_DIR:-/AI-DATA/pipcache}"

if [[ ! -x "$VENV/bin/python" ]]; then
  "$PYTHON" -m venv "$VENV"
fi

if [[ "${USE_PYPI:-0}" == 1 ]]; then
  SOURCES=(--index-url https://pypi.org/simple --extra-index-url "$TORCH_INDEX")
else
  [[ -d "$WHEELS" ]] || { echo "no wheelhouse at $WHEELS (run scripts/19-lock-and-wheels.sh elsewhere)"; exit 1; }
  SOURCES=(--no-index --find-links "$WHEELS")
fi
"$VENV/bin/pip" install --disable-pip-version-check "${SOURCES[@]}" -r requirements.lock

"$VENV/bin/python" scripts/21-mom-check.py
