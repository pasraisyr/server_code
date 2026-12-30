#!/usr/bin/env bash
# Install and start mom-llm.service: a second vLLM instance (Malaysian-Qwen2.5-32B
# FP8) on 127.0.0.1:8002, reusing voice_chat's vllm-env. Mirrors
# voice_chat/scripts/14-install-services.sh.
#
# Requires voice-llm to have been cut to gpu-memory-utilization 0.36 first,
# or this instance will not find 43 GiB free.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VLLM_VENV="${VLLM_VENV:-/AI-DATA/venvs/vllm-env}"
LOG_DIR="${LOG_DIR:-/AI-DATA/logs/mom}"
UNIT_DIR="$HOME/.config/systemd/user"
mkdir -p "$LOG_DIR" "$UNIT_DIR"

cat > "$UNIT_DIR/mom-llm.service" <<EOF
[Unit]
Description=MoM minutes vLLM (Malaysian-Qwen2.5-32B-Instruct-FP8)
# Order only, no Requires: MoM must never take voice chat down with it, but
# it must start after voice-llm has claimed its share of the GPU.
After=voice-llm.service voice-speech.service
[Service]
Type=simple
TimeoutStartSec=900
Environment="HF_HOME=/AI-DATA/hf-cache"
Environment="HF_HUB_OFFLINE=1"
Environment="VLLM_CACHE_ROOT=/AI-DATA/vllm-cache"
# Venv first on PATH: calling bin/vllm by absolute path alone breaks torch.compile.
Environment="PATH=${VLLM_VENV}/bin:/usr/local/bin:/usr/bin:/bin"
ExecStart=${VLLM_VENV}/bin/vllm serve --config ${ROOT}/configs/mom-llm.yaml
Restart=on-failure
RestartSec=30
StandardOutput=append:${LOG_DIR}/mom-llm.log
StandardError=append:${LOG_DIR}/mom-llm.log
[Install]
WantedBy=default.target
EOF

systemctl --user daemon-reload
systemctl --user enable mom-llm.service
systemctl --user restart mom-llm.service
echo "mom-llm starting; follow with: tail -f $LOG_DIR/mom-llm.log"
