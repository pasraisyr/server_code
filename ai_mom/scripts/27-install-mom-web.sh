#!/usr/bin/env bash
# systemd user units for the web app (mom-api), the GPU worker (mom-worker)
# and the Teams poller (mom-graph).
#
#   mom-api     uvicorn on 127.0.0.1:8010; nginx publishes it at /mom/
#   mom-worker  one job at a time; loads Whisper/pyannote per job and frees them
#   mom-graph   imports new Teams recordings every 5 min; needs
#               ~/.config/mom/graph.env (GRAPH_TENANT_ID, GRAPH_CLIENT_ID,
#               GRAPH_CLIENT_SECRET, mode 600) and is skipped without it
#
# Both start after mom-llm but do not require it: the UI stays up while the
# LLM restarts, and a minutes job that meets a down LLM fails visibly.
set -euo pipefail
cd "$(dirname "$0")/.."
APP="$PWD"
VENV="${VENV:-/AI-DATA/venvs/mom-env}"
DATA="${MOM_DATA:-/AI-DATA/mom/data}"
LOGS=/AI-DATA/logs/mom
UNITS="$HOME/.config/systemd/user"
mkdir -p "$UNITS" "$LOGS" "$DATA"
chmod 700 "$DATA"

ENV_LINES="Environment=MOM_DATA=$DATA
Environment=MOM_GLOSSARY=$DATA/glossary.txt
Environment=HF_HOME=/AI-DATA/hf-cache
Environment=HF_HUB_OFFLINE=1
Environment=TRANSFORMERS_OFFLINE=1
Environment=PYTHONUNBUFFERED=1"

cat > "$UNITS/mom-api.service" <<UNIT
[Unit]
Description=MoM web app (FastAPI, 127.0.0.1:8010)
After=network.target mom-llm.service

[Service]
WorkingDirectory=$APP
$ENV_LINES
# Users reach the app only through nginx TLS (https://ai2.ptptn.gov.my/mom/);
# MOM_COOKIE_SECURE=0 only for a plain-HTTP test.
Environment=MOM_COOKIE_SECURE=${MOM_COOKIE_SECURE:-1}
ExecStart=$VENV/bin/uvicorn server.app:app --host 127.0.0.1 --port 8010 --proxy-headers --forwarded-allow-ips 127.0.0.1
Restart=on-failure
RestartSec=5
StandardOutput=append:$LOGS/mom-api.log
StandardError=append:$LOGS/mom-api.log

[Install]
WantedBy=default.target
UNIT

cat > "$UNITS/mom-worker.service" <<UNIT
[Unit]
Description=MoM GPU worker (transcription + minutes jobs)
After=network.target mom-llm.service voice-speech.service

[Service]
WorkingDirectory=$APP
$ENV_LINES
ExecStart=$VENV/bin/python -m server.worker
# Finish the current step rather than kill mid-write; jobs left running are
# marked failed on the next start.
KillSignal=SIGTERM
TimeoutStopSec=60
Restart=on-failure
RestartSec=10
StandardOutput=append:$LOGS/mom-worker.log
StandardError=append:$LOGS/mom-worker.log

[Install]
WantedBy=default.target
UNIT

GRAPH_ENV="$HOME/.config/mom/graph.env"
UNITS_ON="mom-api mom-worker"
if [ -f "$GRAPH_ENV" ]; then
  chmod 600 "$GRAPH_ENV"
  cat > "$UNITS/mom-graph.service" <<UNIT
[Unit]
Description=MoM Teams poller (imports meeting recordings via Microsoft Graph)
After=network-online.target

[Service]
WorkingDirectory=$APP
$ENV_LINES
EnvironmentFile=$GRAPH_ENV
ExecStart=$VENV/bin/python -m server.teams
Restart=on-failure
RestartSec=60
StandardOutput=append:$LOGS/mom-graph.log
StandardError=append:$LOGS/mom-graph.log

[Install]
WantedBy=default.target
UNIT
  UNITS_ON="$UNITS_ON mom-graph"
else
  echo "no $GRAPH_ENV: Teams import (mom-graph) not installed"
fi

systemctl --user daemon-reload
systemctl --user enable $UNITS_ON
systemctl --user restart $UNITS_ON
sleep 3
systemctl --user --no-pager --lines=0 status $UNITS_ON | grep -E "●|Active:"
