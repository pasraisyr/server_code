#!/bin/bash
# Build the committed code and deploy it to myptv2dev as mypt-be/ocr, served at /be/ocr. Dev only.
#
# Needs Docker, JDK 17, the dev cluster SSH key and GITLAB_TOKEN in deploy_script/.env.
# The Secret mypt-be/ocr (ptgpu-api-key, api-key) must exist: see README.md.
set -euo pipefail
cd "$(dirname "$0")/.."

ENV_FILE="${DEPLOY_ENV:-../../../deploy_script/.env}"
REGISTRY=registry.ptptn.gov.my:5050
PORT=8820
export JAVA_HOME="${JAVA17_HOME:-$HOME/.sdkman/candidates/java/17.0.12-oracle}"
kssh() { ssh -i "${KUBE_SSH_KEY:-$HOME/.ssh/mypt_cluster_ed25519}" -o IdentitiesOnly=yes -o BatchMode=yes -o ConnectTimeout=20 javausr@172.73.204.109 "$@"; }

[[ -z "$(git status --porcelain)" ]] || { echo "ERROR: commit first" >&2; exit 1; }
IMAGE="${REGISTRY}/myptdev2/be/ocr:$(git rev-parse --short HEAD)"
kssh kubectl -n mypt-be get secret ocr -o name

mvn -q clean package
set -a; . "$ENV_FILE"; set +a
printf '%s' "$GITLAB_TOKEN" | docker login "$REGISTRY" -u deploy --password-stdin >/dev/null
docker build -q --platform linux/amd64 -t "$IMAGE" .
docker push -q "$IMAGE"

kssh kubectl apply -f - <<EOF
apiVersion: apps/v1
kind: Deployment
metadata: { name: ocr, namespace: mypt-be, labels: { app: ocr, tier: backend } }
spec:
  replicas: 1
  selector: { matchLabels: { app: ocr } }
  strategy: { rollingUpdate: { maxSurge: 1, maxUnavailable: 0 } }
  template:
    metadata: { labels: { app: ocr, tier: backend, ptptn-metrics: "on" } }
    spec:
      terminationGracePeriodSeconds: 45
      imagePullSecrets: [ { name: gitlab-registry-secret } ]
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
    # a scanned letter can take a while
    nginx.ingress.kubernetes.io/proxy-read-timeout: "600"
spec:
  ingressClassName: nginx
  tls: [ { hosts: [ myptv2dev.ptptn.gov.my ], secretName: myptdev-tls-secret } ]
  rules:
  - host: myptv2dev.ptptn.gov.my
    http:
      paths:
      - path: /be/ocr(/|\$)(.*)
        pathType: ImplementationSpecific
        backend: { service: { name: ocr, port: { number: ${PORT} } } }
EOF
kssh kubectl -n mypt-be rollout status deploy/ocr --timeout=240s
