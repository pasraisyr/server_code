#!/bin/bash
# Put the OCR service on prod (myptptn.ptptn.gov.my/be/ocr). Creates or updates only the objects named "ocr" and
# "ocr-ingress" in mypt-be.
#
#   DRY_RUN=1    deploy/deploy-prod.sh     checks everything, changes nothing
#   CONFIRM=PROD deploy/deploy-prod.sh     deploys
#
# Promotes the image dev is running now; nothing is rebuilt. Run deploy-dev.sh and test there first.
# First time only (see README.md): the DBA adds agihan_ppn.ocrscore, and the Secret mypt-be/ocr is created.
# Undo: kubectl -n mypt-be rollout undo deploy/ocr
# Remove: kubectl -n mypt-be delete deploy/ocr svc/ocr ingress/ocr-ingress
set -euo pipefail
cd "$(dirname "$0")/.."

DRY_RUN="${DRY_RUN:-}"
[[ -n "$DRY_RUN" || "${CONFIRM:-}" == PROD ]] || { echo "ERROR: needs CONFIRM=PROD (or DRY_RUN=1)" >&2; exit 1; }

ENV_FILE="${DEPLOY_ENV:-../../../deploy_script/.env}"
KEY="${KUBE_SSH_KEY:-$HOME/.ssh/mypt_cluster_ed25519}"
DEV=javausr@172.73.204.109
PROD=javausr@172.17.214.40
REGISTRY=gitlab.ptptn.gov.my:5050
HOST=myptptn.ptptn.gov.my
INTERNAL=172.16.0.0/12,10.0.0.0/8   # the answers hold names and ICs: the public gets 403
PORT=8820
on() { ssh -i "$KEY" -o IdentitiesOnly=yes -o BatchMode=yes -o LogLevel=ERROR -o ConnectTimeout=20 "$@"; }

RUNNING=$(on "$DEV" "kubectl -n mypt-be get deploy ocr -o jsonpath='{.spec.template.spec.containers[0].image}'")
IMAGE="${REGISTRY}/myptptnv2/be/ocr:${RUNNING##*:}"
echo "dev runs:  $RUNNING"
echo "prod gets: $IMAGE"
echo "prod runs: $(on "$PROD" "kubectl -n mypt-be get deploy ocr --ignore-not-found -o jsonpath='{.spec.template.spec.containers[0].image}'")"

# Both keys must be there, or the pods would not start.
KEYS=$(on "$PROD" "kubectl -n mypt-be get secret ocr --ignore-not-found -o go-template='{{range \$k, \$v := .data}}{{\$k}} {{end}}'")
if [[ "$KEYS" != *"api-key "*"ptgpu-api-key "* ]]; then
  echo "MISSING: Secret mypt-be/ocr on prod with api-key and ptgpu-api-key (see README.md)" >&2
  [[ -n "$DRY_RUN" ]] || exit 1
fi

APPLY="kubectl apply -f -"
if [[ -n "$DRY_RUN" ]]; then
  APPLY="kubectl apply --dry-run=server -f -"
else
  set -a; . "$ENV_FILE"; set +a
  for r in "${RUNNING%%/*}" "$REGISTRY"; do
    printf '%s' "$GITLAB_TOKEN" | docker login "$r" -u deploy --password-stdin >/dev/null
  done
  docker pull -q --platform linux/amd64 "$RUNNING"
  docker tag "$RUNNING" "$IMAGE"
  docker push -q "$IMAGE"
fi

# Two pods reading two letters each: four at a time in total, the load ptgpu was tested with.
on "$PROD" "$APPLY" <<EOF
apiVersion: apps/v1
kind: Deployment
metadata: { name: ocr, namespace: mypt-be, labels: { app: ocr, tier: backend } }
spec:
  replicas: 2
  selector: { matchLabels: { app: ocr } }
  strategy: { rollingUpdate: { maxSurge: 1, maxUnavailable: 0 } }
  template:
    metadata: { labels: { app: ocr, tier: backend, ptptn-metrics: "on" } }
    spec:
      terminationGracePeriodSeconds: 45
      imagePullSecrets: [ { name: gitlab-registry-secret } ]
      affinity:
        podAntiAffinity:
          preferredDuringSchedulingIgnoredDuringExecution:
          - { weight: 100, podAffinityTerm: { topologyKey: kubernetes.io/hostname, labelSelector: { matchLabels: { app: ocr } } } }
      volumes: [ { name: myptv2-host, hostPath: { path: /opt/myptv2.0, type: Directory } } ]
      containers:
      - name: ocr
        image: ${IMAGE}
        ports: [ { containerPort: ${PORT} }, { name: metrics, containerPort: 18820 } ]
        volumeMounts: [ { name: myptv2-host, mountPath: /opt/myptv2.0, readOnly: true } ]
        lifecycle: { preStop: { exec: { command: ["sleep", "10"] } } }
        resources:
          requests: { cpu: 150m, memory: 384Mi }
          limits: { cpu: 1500m, memory: 1Gi }
        startupProbe: { tcpSocket: { port: ${PORT} }, periodSeconds: 5, failureThreshold: 36 }
        readinessProbe: { tcpSocket: { port: ${PORT} }, periodSeconds: 10 }
        livenessProbe: { tcpSocket: { port: ${PORT} }, periodSeconds: 20 }
        env:
        - { name: SERVER_PORT, value: "${PORT}" }
        - { name: TZ, value: Asia/Kuala_Lumpur }
        # half for the heap: pdftoppm needs the rest
        - { name: JAVA_TOOL_OPTIONS, value: "-XX:MaxRAMPercentage=50" }
        - { name: OCR_MAX_PARALLEL, value: "2" }
        - { name: PTPTN_DB_POOL_MAXIMUM_POOL_SIZE, value: "5" }
        - { name: PTPTN_METRICS_PORT, value: "18820" }
        - { name: SERVER_TOMCAT_MBEANREGISTRY_ENABLED, value: "true" }
        - { name: PTGPU_API_KEY, valueFrom: { secretKeyRef: { name: ocr, key: ptgpu-api-key } } }
        - { name: OCR_API_KEY, valueFrom: { secretKeyRef: { name: ocr, key: api-key } } }
---
apiVersion: v1
kind: Service
metadata: { name: ocr, namespace: mypt-be }
spec:
  selector: { app: ocr }
  ports: [ { port: ${PORT}, targetPort: ${PORT} } ]
---
apiVersion: networking.k8s.io/v1
kind: Ingress
metadata:
  name: ocr-ingress
  namespace: mypt-be
  annotations:
    nginx.ingress.kubernetes.io/use-regex: "true"
    nginx.ingress.kubernetes.io/rewrite-target: /\$2
    nginx.ingress.kubernetes.io/force-ssl-redirect: "true"
    nginx.ingress.kubernetes.io/whitelist-source-range: "${INTERNAL}"
    # a scanned letter can take a while
    nginx.ingress.kubernetes.io/proxy-read-timeout: "600"
spec:
  ingressClassName: nginx
  tls: [ { hosts: [ ${HOST} ], secretName: myptptnv2-tls-secret } ]
  rules:
  - host: ${HOST}
    http:
      paths:
      - path: /be/ocr(/|\$)(.*)
        pathType: ImplementationSpecific
        backend: { service: { name: ocr, port: { number: ${PORT} } } }
EOF

if [[ -n "$DRY_RUN" ]]; then
  echo "Dry run: nothing was changed."
else
  on "$PROD" kubectl -n mypt-be rollout status deploy/ocr --timeout=300s
fi
