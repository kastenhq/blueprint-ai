#!/usr/bin/env bash
# restorePosthook: start Cognos again and wait until it is usable.
# Usage: restore-posthook.sh <namespace> <CAServiceInstance name>
source "$(dirname "$0")/common.sh" "$1" "$2"

# The restorePrehook set shutdown=true. The restored CR may or may not carry it, depending on
# the order Kasten applies resources, so set it explicitly.
kubectl patch caserviceinstance "${CR}" -n "${NS}" --type merge -p '{"spec":{"shutdown":"false"}}'

# 1800 s is the time IBM gives the Cognos check in its restore plan (timeout: 3600 for the
# whole check). A start took about 10 minutes on our cluster, most of it in the reporting pod.
for i in $(seq 1 180); do
  if [ "$(ca_status)" = "Completed" ] && all_ready; then
    echo "Cognos is running:"
    deploy_status
    exit 0
  fi
  sleep 10
done
echo "ERROR: Cognos not ready after 1800 s (caStatus: $(ca_status))"
deploy_status
exit 1
