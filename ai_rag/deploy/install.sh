#!/usr/bin/env bash
# Idempotent host provisioning for the PTPTN RAG knowledge base.
#
# Run on ainux as the service user (ramizal), from the app directory:
#     cd /opt/rag && bash deploy/install.sh
#
# Every block is guarded by a "is it already done?" check, so a re-run is fast and
# never destroys state that only exists on the server: /opt/rag/.env, /opt/rag/storage,
# the downloaded models, and the shared llama.cpp chat router on :8080 (which this
# script must never touch -- the RAG embedding model gets its own unit on :8091).
#
# Environment knobs:
#     SKIP_FRONTEND=1   skip the Angular production build
#     RAG_DB_USER       Postgres role name   (default: rag)
#     RAG_DB_NAME       Postgres database    (default: rag)

set -euo pipefail

APP_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
VENV="${APP_DIR}/.venv"
PY_BIN="${VENV}/bin/python"
PIP_BIN="${VENV}/bin/pip"
ENV_FILE="${APP_DIR}/.env"
EXAMPLE_ENV="${APP_DIR}/deploy/env.example"
MIGRATIONS_DIR="${APP_DIR}/backend/migrations"
TSEARCH_DIR="${APP_DIR}/backend/tsearch"
PG_MAJOR=16
TSEARCH_TARGET="/usr/share/postgresql/${PG_MAJOR}/tsearch_data"
UNITS=(rag-embed rag-api rag-worker)
TORCH_INDEX="https://download.pytorch.org/whl/cpu"

log()  { printf '\n\033[1;36m==> %s\033[0m\n' "$*"; }
info() { printf '    %s\n' "$*"; }
warn() { printf '\033[1;33m    ! %s\033[0m\n' "$*" >&2; }
die()  { printf '\033[1;31m!!! %s\033[0m\n' "$*" >&2; exit 1; }

# ------------------------------------------------------------------- 1. sanity and .env
# Renders `src` into `dst`, single-quoting any value that is not already quoted and needs
# it. env.example ships values with spaces and parentheses (WEB_USER_AGENT); systemd's
# EnvironmentFile parser accepts those bare, `. file` in a shell does not, so every read of
# the file goes through this normalizer. With RAG_ENV_JWT/RAG_ENV_PW set, the three secret
# lines are replaced on the way through (used only when creating a fresh .env).
render_env() {
  local src="$1" dst="$2"
  python3 - "${src}" "${dst}" <<'PY'
import os
import sys

src, dst = sys.argv[1], sys.argv[2]
jwt = os.environ.get("RAG_ENV_JWT", "")
pw = os.environ.get("RAG_ENV_PW", "")
user = os.environ.get("RAG_ENV_DB_USER", "rag")
name = os.environ.get("RAG_ENV_DB_NAME", "rag")
special = set(" \t()$`&|;<>*?#~!{}[]\\\"'")
out: list[str] = []
for line in open(src, encoding="utf-8").read().splitlines():
    if jwt and line.startswith("JWT_SECRET="):
        line = f"JWT_SECRET={jwt}"
    elif pw and line.startswith("RAG_DB_PASSWORD="):
        line = f"RAG_DB_PASSWORD={pw}"
    elif pw and line.startswith("DATABASE_URL="):
        line = f"DATABASE_URL=postgresql://{user}:{pw}@127.0.0.1:5432/{name}"
    stripped = line.strip()
    if stripped and not stripped.startswith("#") and "=" in stripped:
        key, _, value = stripped.partition("=")
        quoted = len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'"
        if value and not quoted and any(ch in special for ch in value):
            if "'" not in value:
                value = "'" + value + "'"
            else:
                value = '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'
            line = f"{key}={value}"
    out.append(line)
open(dst, "w", encoding="utf-8").write("\n".join(out) + "\n")
PY
}

step_sanity() {
  log "Sanity checks"
  [[ "$(id -u)" -ne 0 ]] || die "Do not run this script as root; run it as the service user (ramizal)."
  command -v sudo >/dev/null 2>&1 || die "sudo is required."
  sudo -n true 2>/dev/null || die "Passwordless sudo is required for this host."
  command -v psql >/dev/null 2>&1 || die "psql not found; install postgresql-client-${PG_MAJOR}."
  command -v python3 >/dev/null 2>&1 || die "python3 not found."
  command -v openssl >/dev/null 2>&1 || die "openssl not found; needed to generate secrets."
  info "app dir      : ${APP_DIR}"
  info "service user : $(id -un)"

  if [[ ! -f "${ENV_FILE}" ]]; then
    [[ -f "${EXAMPLE_ENV}" ]] || die "Neither ${ENV_FILE} nor ${EXAMPLE_ENV} exists."
    ( umask 077 && : > "${ENV_FILE}" )
    RAG_ENV_JWT="$(openssl rand -hex 32)" \
    RAG_ENV_PW="$(openssl rand -hex 24)" \
    RAG_ENV_DB_USER="${RAG_DB_USER:-rag}" \
    RAG_ENV_DB_NAME="${RAG_DB_NAME:-rag}" \
      render_env "${EXAMPLE_ENV}" "${ENV_FILE}"
    chmod 600 "${ENV_FILE}"
    warn "Created ${ENV_FILE} from env.example with a generated JWT_SECRET and RAG_DB_PASSWORD."
    warn "REVIEW IT NOW (departments, chat models, retrieval tuning) before going to production."
  else
    chmod 600 "${ENV_FILE}"
    info "using existing ${ENV_FILE}"
  fi

  local env_shell
  env_shell="$(mktemp "${TMPDIR:-/tmp}/rag-env.XXXXXX")"
  chmod 600 "${env_shell}"
  render_env "${ENV_FILE}" "${env_shell}"
  set -a
  # shellcheck disable=SC1090
  . "${env_shell}"
  set +a
  rm -f "${env_shell}"

  DB_USER="${RAG_DB_USER:-rag}"
  DB_NAME="${RAG_DB_NAME:-rag}"
  [[ -n "${RAG_DB_PASSWORD:-}" ]] || die "RAG_DB_PASSWORD is empty in ${ENV_FILE}."
  [[ -n "${DATABASE_URL:-}" ]] || die "DATABASE_URL is empty in ${ENV_FILE}."
  [[ -n "${JWT_SECRET:-}" ]] || die "JWT_SECRET is empty in ${ENV_FILE}."
  EMBED_DIM="${EMBED_DIM:-1024}"
  info "database     : ${DB_USER}@${DB_NAME}, EMBED_DIM=${EMBED_DIM}"
}

# --------------------------------------------------------------------------- 2. pgvector
step_pgvector() {
  log "pgvector extension"
  local ext_dir=""
  if command -v pg_config >/dev/null 2>&1; then
    ext_dir="$(pg_config --sharedir)/extension"
  fi
  [[ -d "${ext_dir}" ]] || ext_dir="/usr/share/postgresql/${PG_MAJOR}/extension"
  if [[ -f "${ext_dir}/vector.control" ]]; then
    info "already present in ${ext_dir}"
    return
  fi
  info "installing postgresql-${PG_MAJOR}-pgvector"
  sudo apt-get update -qq
  sudo DEBIAN_FRONTEND=noninteractive apt-get install -y "postgresql-${PG_MAJOR}-pgvector"
  [[ -f "${ext_dir}/vector.control" ]] \
    || die "postgresql-${PG_MAJOR}-pgvector installed but ${ext_dir}/vector.control is missing."
}

# --------------------------------------------------------------------------- 3. node 22
node_major() {
  if command -v node >/dev/null 2>&1; then
    node -v 2>/dev/null | sed 's/^v//; s/\..*$//'
  else
    printf '0'
  fi
}

step_node() {
  log "Node.js 22 (Angular 22 rejects Node 18)"
  local major
  major="$(node_major)"
  if [[ "${major:-0}" -ge 22 ]]; then
    info "node $(node -v) is new enough"
    return
  fi
  info "current node: ${major:-none}; installing Node 22 from deb.nodesource.com"
  curl -fsSL https://deb.nodesource.com/setup_22.x | sudo -E bash -
  sudo DEBIAN_FRONTEND=noninteractive apt-get install -y nodejs
  hash -r
  major="$(node_major)"
  [[ "${major:-0}" -ge 22 ]] || die "Node 22 install failed; node -v reports $(node -v 2>/dev/null || echo none)."
  info "node $(node -v), npm $(npm -v)"
}

# --------------------------------------------------------------------------- 4. dirs
step_dirs() {
  log "Runtime directories"
  local d
  for d in storage storage/.trash storage/web models docling-models hf logs; do
    if [[ -d "${APP_DIR}/${d}" ]]; then
      info "exists: ${d}"
    else
      mkdir -p "${APP_DIR}/${d}"
      info "created: ${d}"
    fi
  done
  chmod 750 "${APP_DIR}/storage"
}

# --------------------------------------------------------------------------- 5. postgres
sql_quote() { printf "%s" "${1//\'/\'\'}"; }

step_database() {
  log "Postgres role and database"
  local pw role_exists db_exists
  pw="$(sql_quote "${RAG_DB_PASSWORD}")"

  role_exists="$(sudo -u postgres psql -XtAc "SELECT 1 FROM pg_roles WHERE rolname = '$(sql_quote "${DB_USER}")'")"
  if [[ "${role_exists}" == "1" ]]; then
    # Keep the role password in sync with .env so DATABASE_URL always authenticates.
    sudo -u postgres psql -Xq -v ON_ERROR_STOP=1 \
      -c "ALTER ROLE \"${DB_USER}\" WITH LOGIN PASSWORD '${pw}'"
    info "role ${DB_USER} exists; password re-synced from .env"
  else
    sudo -u postgres psql -Xq -v ON_ERROR_STOP=1 \
      -c "CREATE ROLE \"${DB_USER}\" LOGIN PASSWORD '${pw}'"
    info "role ${DB_USER} created"
  fi

  db_exists="$(sudo -u postgres psql -XtAc "SELECT 1 FROM pg_database WHERE datname = '$(sql_quote "${DB_NAME}")'")"
  if [[ "${db_exists}" == "1" ]]; then
    info "database ${DB_NAME} exists"
  else
    sudo -u postgres psql -Xq -v ON_ERROR_STOP=1 \
      -c "CREATE DATABASE \"${DB_NAME}\" OWNER \"${DB_USER}\""
    info "database ${DB_NAME} created (owner ${DB_USER})"
  fi
  # Extensions must be created by a superuser: the `rag` role owns the database but
  # `CREATE EXTENSION` on vector/citext/... is refused for a non-superuser. Migration 001
  # keeps its `CREATE EXTENSION IF NOT EXISTS` statements, which then no-op with a NOTICE.
  sudo -u postgres psql -Xq -v ON_ERROR_STOP=1 -d "${DB_NAME}" \
    -c "CREATE EXTENSION IF NOT EXISTS vector" \
    -c "CREATE EXTENSION IF NOT EXISTS pg_trgm" \
    -c "CREATE EXTENSION IF NOT EXISTS unaccent" \
    -c "CREATE EXTENSION IF NOT EXISTS citext" \
    -c "CREATE EXTENSION IF NOT EXISTS btree_gin"
  info "extensions present in ${DB_NAME} (vector, pg_trgm, unaccent, citext, btree_gin)"


  psql -X "${DATABASE_URL}" -tAc "SELECT 1" >/dev/null \
    || die "Cannot connect with DATABASE_URL from .env; check pg_hba.conf (host 127.0.0.1 scram-sha-256)."
  info "DATABASE_URL authenticates"
}

# --------------------------------------------------------------------------- 6. venv
step_venv() {
  log "Python virtualenv and dependencies"
  if [[ -x "${PY_BIN}" ]]; then
    info "venv exists: ${VENV}"
  else
    python3 -m venv "${VENV}"
    info "venv created: ${VENV}"
  fi

  local req="${APP_DIR}/backend/requirements.txt"
  [[ -f "${req}" ]] || die "${req} is missing."
  local want stamp="${VENV}/.requirements.sha256"
  want="$(sha256sum "${req}" | cut -d' ' -f1)"
  if [[ -f "${stamp}" && "$(cat "${stamp}")" == "${want}" ]]; then
    info "requirements unchanged; skipping pip install"
    return
  fi
  # The plain PyPI torch wheel pulls multi-GB CUDA runtime packages that are useless on
  # this Vulkan/CPU box, hence the CPU-only extra index.
  "${PIP_BIN}" install --upgrade pip wheel
  "${PIP_BIN}" install -r "${req}" --extra-index-url "${TORCH_INDEX}"
  printf '%s\n' "${want}" > "${stamp}"
  info "dependencies installed"
}

# --------------------------------------------------------------------------- 7. tsearch
step_tsearch() {
  log "Malay text-search dictionary files"
  local f src
  for f in ms_my.affix ms_my.dict malay.stop; do
    src="${TSEARCH_DIR}/${f}"
    [[ -f "${src}" ]] || die "${src} is missing; migration 002_textsearch_malay.sql cannot load without it."
    if sudo cmp -s "${src}" "${TSEARCH_TARGET}/${f}"; then
      info "up to date: ${f}"
    else
      sudo install -m 644 "${src}" "${TSEARCH_TARGET}/${f}"
      info "installed: ${TSEARCH_TARGET}/${f}"
    fi
  done
}

# --------------------------------------------------------------------------- 8. models
hf_cli() {
  if [[ -x "${VENV}/bin/hf" ]]; then
    printf '%s' "${VENV}/bin/hf"
  elif [[ -x "${VENV}/bin/huggingface-cli" ]]; then
    printf '%s' "${VENV}/bin/huggingface-cli"
  elif command -v hf >/dev/null 2>&1; then
    command -v hf
  elif command -v huggingface-cli >/dev/null 2>&1; then
    command -v huggingface-cli
  else
    printf ''
  fi
}

step_models() {
  log "Model weights"
  local hf gguf="${APP_DIR}/models/Qwen3-Embedding-0.6B-Q8_0.gguf"
  local tok_dir="${APP_DIR}/models/qwen3-emb-tokenizer"
  hf="$(hf_cli)"

  if [[ -s "${gguf}" ]]; then
    info "embedding GGUF present ($(du -h "${gguf}" | cut -f1))"
  else
    [[ -n "${hf}" ]] || die "Neither hf nor huggingface-cli is available; cannot download the embedding model."
    info "downloading Qwen3-Embedding-0.6B-Q8_0.gguf (609 MiB)"
    HF_HOME="${APP_DIR}/hf" "${hf}" download Qwen/Qwen3-Embedding-0.6B-GGUF \
      Qwen3-Embedding-0.6B-Q8_0.gguf --local-dir "${APP_DIR}/models"
    [[ -s "${gguf}" ]] || die "Download finished but ${gguf} is missing."
  fi

  if [[ -f "${tok_dir}/tokenizer.json" ]]; then
    info "chunking tokenizer present"
  else
    [[ -n "${hf}" ]] || die "Neither hf nor huggingface-cli is available; cannot download the tokenizer."
    info "downloading Qwen3-Embedding-0.6B tokenizer files (~16 MB)"
    HF_HOME="${APP_DIR}/hf" "${hf}" download Qwen/Qwen3-Embedding-0.6B \
      tokenizer.json tokenizer_config.json vocab.json merges.txt \
      --local-dir "${tok_dir}"
    [[ -f "${tok_dir}/tokenizer.json" ]] || die "Download finished but ${tok_dir}/tokenizer.json is missing."
  fi

  local docling_dir="${APP_DIR}/docling-models"
  if [[ -n "$(ls -A "${docling_dir}" 2>/dev/null)" ]]; then
    info "docling artifacts present in ${docling_dir}"
  elif [[ -x "${VENV}/bin/docling-tools" ]]; then
    info "downloading docling layout + tableformer + easyocr weights (~530 MB)"
    DOCLING_ARTIFACTS_PATH="${docling_dir}" HF_HOME="${APP_DIR}/hf" \
      "${VENV}/bin/docling-tools" models download -o "${docling_dir}" \
      layout tableformer easyocr --easyocr-lang en --easyocr-lang ms
  else
    die "${VENV}/bin/docling-tools is missing; the docling dependency did not install."
  fi
}

# --------------------------------------------------------------------------- 9. migrations
step_migrations() {
  log "Database migrations"
  [[ -d "${MIGRATIONS_DIR}" ]] || die "${MIGRATIONS_DIR} does not exist."
  psql -X "${DATABASE_URL}" -q -v ON_ERROR_STOP=1 -c \
    "CREATE TABLE IF NOT EXISTS schema_migrations (
       filename text PRIMARY KEY,
       applied_at timestamptz NOT NULL DEFAULT now())"

  local applied file name count=0
  applied="$(psql -X "${DATABASE_URL}" -tAc "SELECT filename FROM schema_migrations")"
  while IFS= read -r file; do
    [[ -n "${file}" ]] || continue
    name="$(basename "${file}")"
    if printf '%s\n' "${applied}" | grep -Fxq "${name}"; then
      info "skip (applied): ${name}"
      continue
    fi
    info "applying ${name}"
    psql -X "${DATABASE_URL}" -q -v ON_ERROR_STOP=1 -v "dim=${EMBED_DIM}" -f "${file}" \
      || die "Migration ${name} failed; nothing was recorded, fix it and re-run."
    psql -X "${DATABASE_URL}" -q -v ON_ERROR_STOP=1 \
      -c "INSERT INTO schema_migrations (filename) VALUES ('$(sql_quote "${name}")')"
    count=$((count + 1))
  done < <(find "${MIGRATIONS_DIR}" -maxdepth 1 -name '*.sql' -type f | LC_ALL=C sort)
  info "${count} migration(s) applied this run (EMBED_DIM=${EMBED_DIM})"

  # The ispell dictionary parses a word's affix flag set lazily, on first lookup of that
  # word, so a malformed entry surfaces during ingestion rather than at CREATE DICTIONARY
  # time. Exercise the whole ASCII alphabet plus a bilingual sample here: it is cheap and
  # it turns a future "document stuck in failed" report into an install-time failure.
  info "probing the malay configuration"
  local probe_words="a b c d e f g h i j k l m n o p q r s t u v w x y z"
  psql -X "${DATABASE_URL}" -q -v ON_ERROR_STOP=1 \
    -c "SELECT to_tsvector('malay', '${probe_words}')" \
    -c "SELECT to_tsvector('malay', 'pembiayaan pendidikan yang ditawarkan kepada pelajar')" \
    -c "SELECT to_tsvector('malay', 'Borrowers repay a PTPTN education loan through salary deduction')" \
    -c "SELECT to_tsvector('english', 'the loan repayments were deferred')" >/dev/null \
    || die "to_tsvector('malay', ...) failed. The vendored hunspell pair in backend/tsearch is rejected by this cluster. Either repair the dictionary (see backend/tsearch/NOTICE) or take the documented fallback: replace the body of migrations/002_textsearch_malay.sql with the stopword-only 'simple' branch, keeping the configuration NAME 'malay', delete its schema_migrations row, drop the malay configuration and re-run this script."
  info "malay configuration answers for the ASCII alphabet and for bilingual text"
}

# --------------------------------------------------------------------------- 10. frontend
step_frontend() {
  log "Angular production build"
  if [[ "${SKIP_FRONTEND:-0}" == "1" ]]; then
    info "SKIP_FRONTEND=1; leaving the existing bundle in place"
    return
  fi
  if [[ ! -f "${APP_DIR}/frontend/package.json" ]]; then
    info "frontend/package.json not found; skipping the frontend build"
    return
  fi
  (
    cd "${APP_DIR}/frontend"
    local stamp=".npm-install.sha256" want=""
    if [[ -f package-lock.json ]]; then
      want="$(sha256sum package-lock.json | cut -d' ' -f1)"
    else
      want="$(sha256sum package.json | cut -d' ' -f1)"
    fi
    if [[ -d node_modules && -f "${stamp}" && "$(cat "${stamp}")" == "${want}" ]]; then
      info "node_modules up to date"
    elif [[ -f package-lock.json ]]; then
      npm ci
      printf '%s\n' "${want}" > "${stamp}"
    else
      npm install
      printf '%s\n' "${want}" > "${stamp}"
    fi
    npx ng build --configuration production
  )
  info "bundle: ${APP_DIR}/frontend/dist/rag-web/browser"
}

# --------------------------------------------------------------------------- 11. units
step_units() {
  log "systemd units"
  local unit was_active=" "
  for unit in "${UNITS[@]}"; do
    if systemctl is-active --quiet "${unit}"; then
      was_active="${was_active}${unit} "
    fi
  done

  sudo install -m 644 "${APP_DIR}"/deploy/*.service /etc/systemd/system/
  sudo systemctl daemon-reload
  sudo systemctl enable --now "${UNITS[@]}"
  info "enabled: ${UNITS[*]}"

  # Only restart the Python units that were already running, so a first install does not
  # start them twice. rag-embed is never restarted here: it only depends on the GGUF.
  local restart=""
  for unit in rag-api rag-worker; do
    case "${was_active}" in
      *" ${unit} "*) restart="${restart}${unit} " ;;
    esac
  done
  if [[ -n "${restart}" ]]; then
    # shellcheck disable=SC2086
    sudo systemctl restart ${restart}
    info "restarted (were already running): ${restart}"
  else
    info "fresh start; no restart needed"
  fi
}

# ------------------------------------------------------------------ 12. probes + summary
wait_for_port() {
  local host="$1" port="$2" tries="${3:-60}" i
  for ((i = 0; i < tries; i++)); do
    if (printf '' >"/dev/tcp/${host}/${port}") 2>/dev/null; then
      return 0
    fi
    sleep 1
  done
  return 1
}

# Step 5.2 EOS probe. Qwen3-Embedding uses last-token pooling, so the vectors are wrong
# unless <|endoftext|> terminates the input. Report, never rewrite .env.
probe_eos() {
  log "Embedding EOS probe (plan Step 5.2)"
  if ! systemctl is-active --quiet rag-embed; then
    warn "rag-embed is not active; skipping the EOS probe. Run 'journalctl -u rag-embed -n 50'."
    return
  fi
  if ! wait_for_port 127.0.0.1 8091 60; then
    warn "127.0.0.1:8091 never accepted a connection; skipping the EOS probe."
    return
  fi
  local body last
  body="$(curl -s --max-time 30 http://127.0.0.1:8091/tokenize \
    -H 'content-type: application/json' \
    -d '{"content":"test","add_special":true,"with_pieces":true}' || true)"
  if [[ -z "${body}" ]]; then
    warn "/tokenize returned nothing; probe EOS manually before indexing anything."
    return
  fi
  last="$(PROBE_BODY="${body}" python3 - <<'PY'
import json
import os

try:
    payload = json.loads(os.environ["PROBE_BODY"])
except ValueError:
    print("")
    raise SystemExit
tokens = payload.get("tokens") or []
if not tokens:
    print("")
    raise SystemExit
tail = tokens[-1]
print(tail.get("piece", "") if isinstance(tail, dict) else str(tail))
PY
)"
  info "last token piece: ${last:-<unparseable>}"
  local current="${EMBED_APPEND_EOS:-false}"
  if [[ "${last}" == "<|endoftext|>" ]]; then
    info "The server already appends <|endoftext|>: keep EMBED_APPEND_EOS=false (currently ${current})."
    if [[ "${current}" == "true" ]]; then
      warn "EMBED_APPEND_EOS is true in .env; set it to false to avoid a duplicated EOS token."
    fi
  else
    warn "The server does NOT append <|endoftext|>."
    warn "ACTION: set EMBED_APPEND_EOS=true in ${ENV_FILE} (currently ${current}) and restart rag-api rag-worker,"
    warn "        then re-run the Step 5.4 cosine check (expect ~0.7646) before indexing anything."
  fi
  info "Record the observed piece in docs/operations.md."
}

step_summary() {
  log "Summary"
  local unit
  for unit in "${UNITS[@]}"; do
    printf '    %-12s %-10s %s\n' "${unit}" \
      "$(systemctl is-active "${unit}" 2>/dev/null || true)" \
      "$(systemctl is-enabled "${unit}" 2>/dev/null || true)"
  done

  local health="unreachable"
  if wait_for_port 127.0.0.1 8088 60; then
    health="$(curl -s --max-time 15 http://127.0.0.1:8088/api/health || true)"
  fi
  info "GET /api/health -> ${health:-<empty>}"

  local admins=""
  admins="$(psql -X "${DATABASE_URL}" -tAc "SELECT count(*) FROM users WHERE role = 'admin'" 2>/dev/null || true)"
  if [[ "${admins}" == "0" || -z "${admins}" ]]; then
    warn "No admin account yet. Create the first one:"
    warn "  cd ${APP_DIR}/backend && ${PY_BIN} -m app.scripts.create_admin \\"
    warn "    --username admin --full-name 'Administrator' --password '<choose-one>'"
  else
    info "admin accounts: ${admins}"
  fi
  info "UI: http://$(hostname):8088/   logs: journalctl -u rag-api -u rag-worker -u rag-embed -f"
}

main() {
  step_sanity
  step_pgvector
  step_node
  step_dirs
  step_database
  step_venv
  step_tsearch
  step_models
  step_migrations
  step_frontend
  step_units
  probe_eos
  step_summary
  log "install.sh finished"
}

main "$@"
