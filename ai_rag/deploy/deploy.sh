#!/usr/bin/env bash
# Deploy the PTPTN RAG knowledge base from the workstation to ainux.
#
#     bash deploy/deploy.sh [--host HOST] [--dir DIR] [--no-build]
#
# rsync mirrors the repo to ${RAG_HOST:-ainux}:${RAG_DIR:-/opt/rag}, then install.sh runs
# on the host and the Python units are restarted.
#
# --delete is deliberate but the exclude list is load-bearing: everything that exists only
# on the server (.env, storage/, models/, docling-models/, hf/, the venv, node_modules and
# the built bundle) must be excluded or --delete would wipe it. Nothing here touches the
# shared llama.cpp chat router on :8080.

set -euo pipefail

HOST="${RAG_HOST:-ainux}"
DIR="${RAG_DIR:-/opt/rag}"
NO_BUILD=0

usage() {
  cat <<'USAGE'
usage: deploy.sh [--host HOST] [--dir DIR] [--no-build]

  --host HOST   ssh target (default: $RAG_HOST or ainux)
  --dir  DIR    app directory on the host (default: $RAG_DIR or /opt/rag)
  --no-build    skip the Angular production build on the host (SKIP_FRONTEND=1)
USAGE
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --host) [[ $# -ge 2 ]] || { usage >&2; exit 2; }; HOST="$2"; shift 2 ;;
    --host=*) HOST="${1#*=}"; shift ;;
    --dir) [[ $# -ge 2 ]] || { usage >&2; exit 2; }; DIR="$2"; shift 2 ;;
    --dir=*) DIR="${1#*=}"; shift ;;
    --no-build) NO_BUILD=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) printf 'unknown argument: %s\n' "$1" >&2; usage >&2; exit 2 ;;
  esac
done

REPO_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${REPO_ROOT}"

EXCLUDES=(
  --exclude '.git'
  --exclude '.venv'
  --exclude 'node_modules'
  --exclude 'frontend/dist'
  --exclude '.angular'
  --exclude 'storage'
  --exclude 'models'
  --exclude 'docling-models'
  --exclude 'hf'
  --exclude 'logs'
  --exclude '__pycache__'
  --exclude '.env'
  # The eval baseline is written on the host by app.scripts.eval; --delete would wipe it.
  --exclude 'backend/eval/history.csv'
  --exclude '.DS_Store'
)

printf '==> rsync %s/ -> %s:%s/\n' "${REPO_ROOT}" "${HOST}" "${DIR}"
ssh "${HOST}" "mkdir -p ${DIR}"
rsync -az --delete "${EXCLUDES[@]}" ./ "${HOST}:${DIR}/"

# Stamp the deployed revision: the host has no .git, and app.scripts.eval reads this file so
# every row in backend/eval/history.csv can be attributed to a commit.
COMMIT="$(git rev-parse --short HEAD 2>/dev/null || echo unknown)"
printf '%s\n' "${COMMIT}" | ssh "${HOST}" "cat > ${DIR}/.git-commit"
printf '==> deployed revision %s\n' "${COMMIT}"

REMOTE_ENV=""
if [[ "${NO_BUILD}" -eq 1 ]]; then
  REMOTE_ENV="SKIP_FRONTEND=1 "
  printf '==> frontend build skipped on the host (--no-build)\n'
fi

printf '==> running deploy/install.sh on %s\n' "${HOST}"
ssh "${HOST}" "cd ${DIR} && ${REMOTE_ENV}bash deploy/install.sh"

printf '==> restarting rag-api rag-worker on %s\n' "${HOST}"
ssh "${HOST}" 'sudo systemctl restart rag-api rag-worker'

printf '==> waiting for the API\n'
ssh "${HOST}" 'for i in $(seq 1 60); do curl -sf -o /dev/null http://127.0.0.1:8088/api/health && exit 0; sleep 1; done; exit 1' \
  || printf '    ! /api/health did not come up in 60s; check journalctl -u rag-api -n 80\n' >&2

printf '==> GET /api/health\n'
if ! curl -s --max-time 15 "http://${HOST}:8088/api/health"; then
  ssh "${HOST}" 'curl -s --max-time 15 http://127.0.0.1:8088/api/health' || true
fi
printf '\n==> deploy.sh finished (%s:%s)\n' "${HOST}" "${DIR}"
