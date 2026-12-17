#!/usr/bin/env bash
# Shared by the hooks of cognos-instance-blueprint.
# Usage (sourced): common.sh <namespace> <CAServiceInstance name>
set -euo pipefail

NS="$1"
CR="$2"

# Tie this run to a version of scripts/ in git: the ConfigMap is not frozen like an image tag.
echo "scripts fingerprint: $(cat /scripts/*.sh | sha256sum | cut -c1-12)"

ID=$(kubectl get caserviceinstance "${CR}" -n "${NS}" -o jsonpath='{.spec.zen_service_instance_id}')
if [ -z "${ID}" ]; then
  echo "ERROR: CAServiceInstance ${NS}/${CR} has no spec.zen_service_instance_id"
  exit 1
fi

# The SAME selector as the Kasten policy filter. Every PVC, Deployment and pod of the instance
# carries it, so what the hooks flush and what Kasten snapshots cannot drift apart.
SEL="icpdsupport/serviceInstanceId=${ID}"
echo "instance ${NS}/${CR}, selector ${SEL}"

ca_status() {
  kubectl get caserviceinstance "${CR}" -n "${NS}" -o jsonpath='{.status.caStatus}'
}

# Prints "<deployment> <ready>/<desired>" for every Deployment of the instance.
deploy_status() {
  kubectl get deploy -n "${NS}" -l "${SEL}" \
    -o jsonpath='{range .items[*]}{.metadata.name} {.status.readyReplicas}/{.spec.replicas}{"\n"}{end}'
}

# True when every Deployment of the instance wants at least one replica and has them all ready.
all_ready() {
  local out
  out=$(deploy_status)
  [ -n "${out}" ] || return 1
  ! echo "${out}" | awk '{split($2,a,"/"); if (a[1]=="" || a[1]!=a[2] || a[2]==0) bad=1} END{exit !bad}'
}

pod_count() {
  kubectl get pods -n "${NS}" -l "${SEL}" --no-headers 2>/dev/null | wc -l | tr -d ' '
}
