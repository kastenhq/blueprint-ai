#!/usr/bin/env bash
# Creates a disposable kind cluster with CSI hostpath snapshots and Kasten K10.
set -euo pipefail
export KUBECONFIG="${ETCD_TEST_KUBECONFIG:-/tmp/etcd-blueprint-kubeconfig}"
kind create cluster --name etcd-blueprint --image kindest/node:v1.35.0 --kubeconfig "$KUBECONFIG" --wait 120s
checkout=$(mktemp -d)
trap 'rm -rf "$checkout"' EXIT
git clone --depth 1 --branch v1.17.0 https://github.com/kubernetes-csi/csi-driver-host-path.git "$checkout/hostpath"
for resource in volumesnapshotclasses volumesnapshotcontents volumesnapshots; do
  kubectl apply -f "https://raw.githubusercontent.com/kubernetes-csi/external-snapshotter/v8.2.0/client/config/crd/snapshot.storage.k8s.io_${resource}.yaml"
done
kubectl apply -f https://raw.githubusercontent.com/kubernetes-csi/external-snapshotter/v8.2.0/deploy/kubernetes/snapshot-controller/rbac-snapshot-controller.yaml
kubectl apply -f https://raw.githubusercontent.com/kubernetes-csi/external-snapshotter/v8.2.0/deploy/kubernetes/snapshot-controller/setup-snapshot-controller.yaml
"$checkout/hostpath/deploy/kubernetes-latest/deploy.sh"
kubectl apply -f "$checkout/hostpath/examples/csi-storageclass.yaml"
helm repo add kasten https://charts.kasten.io/ || true
helm repo update kasten
helm upgrade --install k10 kasten/k10 --version 9.0.12 --namespace kasten-io --create-namespace \
  --set global.persistence.storageClass=csi-hostpath-sc \
  --set prometheus.server.persistentVolume.storageClass=csi-hostpath-sc \
  --set auth.tokenAuth.enabled=true --set cluster.domain=cluster.local
kubectl annotate volumesnapshotclass csi-hostpath-snapclass k10.kasten.io/is-snapshot-class=true --overwrite
