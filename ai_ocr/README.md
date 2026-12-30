# ocr

Reads the IPT offer letter of a loan application with the model on ptgpu, compares it with what the
application says, and saves the result in `agihan_ppn.ocrscore`.

    POST /be/ocr?application_id=12345678          (inside the cluster: http://ocr.mypt-be:8820/ocr?application_id=...)
    X-Api-Key: <api-key from Secret mypt-be/ocr>

The call waits for the result. At most four letters are read at a time (`OCR_MAX_PARALLEL`, per pod).

## The score

The percentage of comparable fields that the letter supports, e.g. `100` or `87.5`: institution, IC, name,
programme, level, study mode, duration and intake. A field the letter does not show is left out. If nothing can be
compared, or anything fails, `ocrscore` is not changed. A new run overwrites the old score.

The rules are a port of `ptai/ocr/extract_ocr.py`; the application's values are built as in `ptai/ocr/query.md`.

| status | meaning |
|---|---|
| 401 | missing or wrong `X-Api-Key` |
| 404 | not in `agihan_ppn`, no course details, no letter, or the file is not on the file server |
| 422 | the letter is not a readable PDF |
| 502 | the file server or ptgpu failed |
| 503 | busy |

## Logs (Grafana, Loki)

    {namespace="mypt-be", app="ocr"} |= "application_id=12345678"

Each run logs `step=start` (path and application data), `step=letter`, `step=extracted` (what was read from the
letter) and `step=done` (score and per-field result), or `step=failed`. **These lines hold names and IC numbers.**

## Test

See [TESTING.md](TESTING.md).

## Deploy

| | |
|---|---|
| dev | commit, then `deploy/deploy-dev.sh`: builds, runs the tests and deploys |
| prod, check only | `DRY_RUN=1 deploy/deploy-prod.sh` |
| prod | `CONFIRM=PROD deploy/deploy-prod.sh`: promotes the image dev is running; internal network only |

Both need Docker, the cluster SSH key (`KUBE_SSH_KEY`, default `~/.ssh/mypt_cluster_ed25519`) and a file with
`GITLAB_TOKEN` (`DEPLOY_ENV`, default `../../../deploy_script/.env`).

### Before the first prod deploy

1. The DBA adds the column on `myptptn@mypt1`. Without it every call fails when it saves the score:

       ALTER TABLE agihan_ppn ADD (ocrscore VARCHAR(4) BEFORE result);

2. Create the Secret on the prod master (172.17.214.40). It asks for the service's own ptgpu key and makes a new
   caller key, different from dev:

       read -rs K && kubectl -n mypt-be create secret generic ocr \
         --from-literal=ptgpu-api-key="$K" --from-literal=api-key="$(openssl rand -hex 32)"; unset K
