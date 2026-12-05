#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
kubectl create namespace etcd-backup-store --dry-run=client -o yaml | kubectl apply -f -
if ! kubectl get secret minio-auth -n etcd-backup-store >/dev/null 2>&1; then
  password=$(openssl rand -hex 24)
  kubectl create secret generic minio-auth -n etcd-backup-store \
    --from-literal=MINIO_ROOT_USER=etcd-test --from-literal=MINIO_ROOT_PASSWORD="$password"
fi
password=$(kubectl get secret minio-auth -n etcd-backup-store -o jsonpath='{.data.MINIO_ROOT_PASSWORD}' | base64 --decode)
kubectl create secret generic etcd-s3 -n kasten-io --type=secrets.kanister.io/aws \
  --from-literal=aws_access_key_id=etcd-test --from-literal=aws_secret_access_key="$password" \
  --dry-run=client -o yaml | kubectl apply -f -
unset password
kubectl apply -f object-store.yaml
kubectl wait -n etcd-backup-store job/create-bucket --for=condition=Complete --timeout=180s
kubectl apply -f profile.yaml
kubectl wait -n kasten-io profile/etcd-test-s3 --for=jsonpath='{.status.validation}'=Success --timeout=180s
