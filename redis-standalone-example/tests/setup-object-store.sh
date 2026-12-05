#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
kubectl create namespace redis-backup-store --dry-run=client -o yaml | kubectl apply -f -
# Preserve credentials on rerun. This is a disposable local test store only.
if ! kubectl get secret minio-auth -n redis-backup-store >/dev/null 2>&1; then
  password=$(openssl rand -hex 24)
  kubectl create secret generic minio-auth -n redis-backup-store \
    --from-literal=MINIO_ROOT_USER=redis-test --from-literal=MINIO_ROOT_PASSWORD="$password"
fi
password=$(kubectl get secret minio-auth -n redis-backup-store -o jsonpath='{.data.MINIO_ROOT_PASSWORD}' | base64 --decode)
kubectl create secret generic redis-s3 -n kasten-io --type=secrets.kanister.io/aws \
  --from-literal=aws_access_key_id=redis-test --from-literal=aws_secret_access_key="$password" \
  --dry-run=client -o yaml | kubectl apply -f -
unset password
kubectl apply -f object-store.yaml
kubectl wait -n redis-backup-store job/create-bucket --for=condition=Complete --timeout=180s
kubectl apply -f profile.yaml
kubectl wait -n kasten-io profile/redis-test-s3 --for=jsonpath='{.status.validation}'=Success --timeout=180s
