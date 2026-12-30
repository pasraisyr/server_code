#!/usr/bin/env bash
# Outbound HTTPS reachability from this host for everything MoM needs.
# For the network team: run before and after opening the firewall.
#
#   ./scripts/25-net-check.sh                 # all hosts
#   TENANT=ptptn ./scripts/25-net-check.sh    # include SharePoint for tenant
set -uo pipefail
HOSTS=(
  login.microsoftonline.com graph.microsoft.com
  pypi.org files.pythonhosted.org pypi.nvidia.com download.pytorch.org
  huggingface.co cdn-lfs.hf.co cdn-lfs-us-1.hf.co
  cas-bridge.xethub.hf.co cas-server.xethub.hf.co transfer.xethub.hf.co
)
[[ -n "${TENANT:-}" ]] && HOSTS+=("${TENANT}.sharepoint.com" "${TENANT}-my.sharepoint.com")
for h in "${HOSTS[@]}"; do
  # A name that does not resolve is not a firewall problem (wrong tenant name,
  # or an internal DNS block), so report it separately from BLOCKED.
  if ! getent hosts "$h" >/dev/null; then echo "NO-DNS   (-/3) $h"; continue; fi
  # Three tries: Microsoft hosts resolve to many IPs and a partial allow-list
  # shows up as intermittent failures, not a clean block.
  ok=0
  for _ in 1 2 3; do timeout 8 bash -c "</dev/tcp/$h/443" 2>/dev/null && ok=$((ok + 1)); done
  case $ok in 3) s="OPEN    " ;; 0) s="BLOCKED " ;; *) s="PARTIAL " ;; esac
  echo "$s ($ok/3) $h"
done
