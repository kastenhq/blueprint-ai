#!/usr/bin/env bash
# restorePrehook: stop Cognos before Kasten replaces its volumes. Idempotent: Kasten retries it.
# Runs only when the CAServiceInstance exists in the target namespace.
# Usage: restore-prehook.sh <namespace> <CAServiceInstance name>
source "$(dirname "$0")/common.sh" "$1" "$2"

# "shutdown" is the CP4D way to stop a service: the operator scales every Deployment to 0
# and reports caStatus "shutdown". Scaling the Deployments ourselves would be undone by the operator.
kubectl patch caserviceinstance "${CR}" -n "${NS}" --type merge -p '{"spec":{"shutdown":"true"}}'

for i in $(seq 1 60); do
  n=$(pod_count)
  if [ "${n}" = "0" ]; then
    echo "Cognos is stopped (caStatus: $(ca_status))"
    exit 0
  fi
  echo "waiting for ${n} Cognos pod(s) to stop"
  sleep 10
done
echo "ERROR: Cognos pods still running after 600 s"
exit 1
