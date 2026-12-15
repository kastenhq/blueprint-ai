#!/usr/bin/env bash
# backupPrehook: IBM's precheck, then flush every volume Kasten is about to snapshot.
# Usage: backup-prehook.sh <namespace> <CAServiceInstance name>
source "$(dirname "$0")/common.sh" "$1" "$2"

# 1. IBM's own precheck (cognos-analytics-<id>-ckpt-cm, precheck-meta, on-error: Propagate).
STATUS=$(ca_status)
if [ "${STATUS}" != "Completed" ]; then
  echo "ERROR: caStatus is '${STATUS}', IBM requires 'Completed' before a backup"
  exit 1
fi

# 2. The CR reports Completed several minutes before the pods are ready (observed on 28.0.0),
#    so check the Deployments too. A Cognos that is shut down or starting is not backed up.
if ! all_ready; then
  echo "ERROR: not every Deployment of the instance is ready:"
  deploy_status
  exit 1
fi

# 3. Flush. A CSI snapshot copies the block device; data still in the page cache is not in it.
mapfile -t PVCS < <(kubectl get pvc -n "${NS}" -l "${SEL}" -o jsonpath='{range .items[*]}{.metadata.name}{"\n"}{end}')
if [ "${#PVCS[@]}" -eq 0 ]; then
  echo "WARNING: no PVC matches ${SEL}: the backup will capture no Cognos volume"
  exit 0
fi
echo "PVCs selected: ${PVCS[*]}"

declare -A FLUSHED=()
# For each running pod of the instance: the PVCs it mounts read-write, and its containers.
while read -r POD CLAIMS; do
  [ -n "${POD}" ] || continue
  WRITES=""
  for c in ${CLAIMS//,/ }; do
    for p in "${PVCS[@]}"; do [ "${c}" = "${p}" ] && WRITES="${WRITES} ${c}"; done
  done
  [ -n "${WRITES}" ] || continue
  CONTAINER=$(kubectl get pod "${POD}" -n "${NS}" -o jsonpath='{.spec.containers[0].name}')
  echo "sync in ${POD} (${CONTAINER}), writes:${WRITES}"
  kubectl exec -n "${NS}" "${POD}" -c "${CONTAINER}" -- sync
  for w in ${WRITES}; do FLUSHED["${w}"]=1; done
done < <(kubectl get pods -n "${NS}" -l "${SEL}" --field-selector=status.phase=Running -o json \
  | jq -r '.items[] | .metadata.name as $n
      | ([.spec.volumes[] | select(.persistentVolumeClaim) | {(.name): .persistentVolumeClaim.claimName}] | add // {}) as $v
      | [.spec.containers[].volumeMounts[]? | select((.readOnly // false) | not) | $v[.name] | select(.)] | unique
      | "\($n) \(join(","))"')

for p in "${PVCS[@]}"; do
  [ -n "${FLUSHED[${p}]:-}" ] || echo "WARNING: ${p} is selected but no running pod mounts it read-write: not flushed"
done
echo "backupPrehook done"
