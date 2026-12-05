#!/usr/bin/env bash
# Step 3 manual validation: backup and restore standalone etcd via CSI snapshot without Kasten.
set -euo pipefail

NS="${ETCD_NAMESPACE:-etcd-test}"
STS="${ETCD_STATEFULSET:-etcd}"
SC="${ETCD_STORAGE_CLASS:-csi-hostpath-sc}"
VSC="${ETCD_SNAPSHOT_CLASS:-csi-hostpath-snapclass}"
IMAGE="${ETCD_IMAGE:-docker.io/bitnamilegacy/etcd:3.5.18-debian-12-r1}"

echo "=== 1. Seed and verify initial data ==="
kubectl exec -n "$NS" "${STS}-0" -- sh -ec '
  etcdctl put /app/config/env "production"
  etcdctl put /app/config/region "eu-west-1"
  etcdctl put /app/users/alice "{\"role\":\"admin\"}"
  etcdctl put /app/users/bob "{\"role\":\"viewer\"}"
  etcdctl get --prefix /app/
'

echo "=== 2. Create staging PVC ==="
kubectl apply -f - <<EOF
apiVersion: v1
kind: PersistentVolumeClaim
metadata:
  name: ${STS}-dump
  namespace: ${NS}
spec:
  accessModes: ["ReadWriteOnce"]
  storageClassName: ${SC}
  resources:
    requests:
      storage: 1Gi
EOF

echo "=== 3. Save online snapshot to staging PVC and sync ==="
kubectl delete pod etcd-manual-dump -n "$NS" --ignore-not-found --wait=true
kubectl apply -f - <<EOF
apiVersion: v1
kind: Pod
metadata:
  name: etcd-manual-dump
  namespace: ${NS}
spec:
  restartPolicy: Never
  securityContext:
    runAsUser: 1001
    runAsGroup: 1001
    fsGroup: 1001
  containers:
    - name: etcd
      image: ${IMAGE}
      command:
        - bash
        - -c
        - |
          set -euo pipefail
          rm -f /backup/etcd-snapshot.db /backup/etcd-snapshot.db.tmp
          etcdctl --endpoints="http://${STS}:2379" snapshot save /backup/etcd-snapshot.db.tmp
          etcdutl snapshot status /backup/etcd-snapshot.db.tmp --write-out=table
          mv /backup/etcd-snapshot.db.tmp /backup/etcd-snapshot.db
          sync
          ls -lh /backup/etcd-snapshot.db
      volumeMounts:
        - name: backup
          mountPath: /backup
  volumes:
    - name: backup
      persistentVolumeClaim:
        claimName: ${STS}-dump
EOF
kubectl wait pod/etcd-manual-dump -n "$NS" --for=jsonpath='{.status.phase}'=Succeeded --timeout=120s
kubectl logs -n "$NS" etcd-manual-dump
kubectl delete pod etcd-manual-dump -n "$NS" --wait=true

echo "=== 4. Create CSI VolumeSnapshot and wait for readyToUse ==="
kubectl delete volumesnapshot etcd-manual-snap -n "$NS" --ignore-not-found --wait=true
kubectl apply -f - <<EOF
apiVersion: snapshot.storage.k8s.io/v1
kind: VolumeSnapshot
metadata:
  name: etcd-manual-snap
  namespace: ${NS}
spec:
  volumeSnapshotClassName: ${VSC}
  source:
    persistentVolumeClaimName: ${STS}-dump
EOF
kubectl wait volumesnapshot/etcd-manual-snap -n "$NS" --for=jsonpath='{.status.readyToUse}'=true --timeout=120s

echo "=== 5. Delete staging PVC (post-snapshot cleanup) ==="
kubectl delete pvc "${STS}-dump" -n "$NS" --wait=true

echo "=== 6. Corrupt/delete live data ==="
kubectl exec -n "$NS" "${STS}-0" -- sh -ec '
  etcdctl del --prefix /app/
  etcdctl put /app/corrupted "yes"
  etcdctl get --prefix /app/
'

echo "=== 7. Restore staging PVC from VolumeSnapshot ==="
kubectl apply -f - <<EOF
apiVersion: v1
kind: PersistentVolumeClaim
metadata:
  name: ${STS}-dump
  namespace: ${NS}
spec:
  accessModes: ["ReadWriteOnce"]
  storageClassName: ${SC}
  dataSource:
    name: etcd-manual-snap
    kind: VolumeSnapshot
    apiGroup: snapshot.storage.k8s.io
  resources:
    requests:
      storage: 1Gi
EOF

echo "=== 8. Scale down StatefulSet and restore snapshot into data PVC ==="
kubectl scale statefulset "${STS}" -n "$NS" --replicas=0
kubectl wait pod/"${STS}-0" -n "$NS" --for=delete --timeout=120s

kubectl delete pod etcd-manual-restore -n "$NS" --ignore-not-found --wait=true
kubectl apply -f - <<EOF
apiVersion: v1
kind: Pod
metadata:
  name: etcd-manual-restore
  namespace: ${NS}
spec:
  restartPolicy: Never
  securityContext:
    runAsUser: 1001
    runAsGroup: 1001
    fsGroup: 1001
  containers:
    - name: etcd
      image: ${IMAGE}
      command:
        - bash
        - -c
        - |
          set -euo pipefail
          etcdutl snapshot status /backup/etcd-snapshot.db --write-out=table
          rm -rf /var/lib/etcd/data
          etcdutl snapshot restore /backup/etcd-snapshot.db \
            --data-dir /var/lib/etcd/data \
            --name "${STS}-0" \
            --initial-cluster "${STS}-0=http://${STS}-0.${STS}-headless.${NS}.svc.cluster.local:2380" \
            --initial-cluster-token "etcd-standalone" \
            --initial-advertise-peer-urls "http://${STS}-0.${STS}-headless.${NS}.svc.cluster.local:2380"
          sync
          ls -la /var/lib/etcd/data
      volumeMounts:
        - name: backup
          mountPath: /backup
        - name: data
          mountPath: /var/lib/etcd
  volumes:
    - name: backup
      persistentVolumeClaim:
        claimName: ${STS}-dump
    - name: data
      persistentVolumeClaim:
        claimName: "data-${STS}-0"
EOF
kubectl wait pod/etcd-manual-restore -n "$NS" --for=jsonpath='{.status.phase}'=Succeeded --timeout=120s
kubectl logs -n "$NS" etcd-manual-restore
kubectl delete pod etcd-manual-restore -n "$NS" --wait=true

echo "=== 9. Delete restored staging PVC and scale StatefulSet back to 1 ==="
kubectl delete pvc "${STS}-dump" -n "$NS" --wait=true
kubectl scale statefulset "${STS}" -n "$NS" --replicas=1
kubectl rollout status statefulset/"${STS}" -n "$NS" --timeout=180s

echo "=== 10. Verify restored keys ==="
out=$(kubectl exec -n "$NS" "${STS}-0" -- etcdctl get --prefix /app/)
echo "$out"
echo "$out" | grep -q '/app/config/env'
echo "$out" | grep -q 'production'
echo "$out" | grep -q '/app/users/alice'
if echo "$out" | grep -q '/app/corrupted'; then
  echo "ERROR: corrupted key still present after restore!" >&2
  exit 1
fi

echo "=== 11. Clean up manual VolumeSnapshot ==="
kubectl delete volumesnapshot etcd-manual-snap -n "$NS" --wait=true
echo "Manual Step 3 validation PASSED."
