# Standalone Redis: quiesce AOF, snapshot the data PVC

An example for **one Redis primary, one StatefulSet replica, and one data PVC**.
The blueprint pauses writes, flushes the filesystem, and lets Kasten snapshot the
existing volume. Redis stays running. Reads remain available; writes wait until
the snapshots are ready and the posthook resumes them.

This example requires **AOF enabled with `appendfsync always`**. It does not cover
RDB-only persistence, `appendfsync everysec`, Sentinel, Redis Cluster, replicas,
Redis Enterprise, or operator-managed deployments. Copy, adapt, and rerun the
validation before using it elsewhere. See the repository's [ownership disclaimer](../README.md#disclaimer--ownership-and-responsibility).

## Versions

| Component | Tested version |
|---|---|
| Kubernetes | kind, `v1.35.0`, ARM64 |
| Kasten | `9.0.12` (Helm chart `k10-9.0.12`) |
| Redis | Official image `redis:8.2.3` |
| CSI hostpath | Driver image `v1.16.1`; manifests from repository tag `v1.17.0` |
| Snapshot controller / snapshotter | `v8.2.0` |
| Test S3 server / client | `pgsty/silo` / `pgsty/mc`, `RELEASE.2026-11-12T00-00-00Z` |

Detect your installed Kasten version with `helm ls -n kasten-io`.
Hostpath CSI is a development driver. These tests establish functional recovery,
not production block-snapshot behavior, durability, or incremental performance.

## Pattern choice

**Pattern 2 — quiesce the database volume** was approved for this standalone deployment.
Redis can pause client writes while remaining available for reads. With AOF
`appendfsync always`, acknowledged writes are persisted before the pause; `sync`
then flushes the filesystem before Kasten takes the snapshot.

- Pattern 1: there is no replica to fence.
- Patterns 3–7: an extra snapshot or dump is unnecessary for this validated AOF layout.
  Full RDB generation would rewrite the dataset; a new staging volume would also
  require a full local copy. No export deduplication claim is made for those alternatives.
- Patterns 8–10: namespace action hooks and temporary dump volumes are unnecessary.
- Stop and start: Redis has an online write-pause command, so the process need not stop.

Redis documents [CLIENT PAUSE WRITE](https://redis.io/docs/latest/commands/client-pause/)
and [AOF persistence](https://redis.io/docs/latest/operate/oss_and_stack/management/persistence/).
The pause also suspends expiration/eviction. Absolute expiration times still apply
after restore: a key whose expiry is in the past may disappear on recovery.

### Cost and operating assumptions

`appendfsync always` adds a durability cost to **every application write**. Do not
change an existing production configuration to this mode without measuring its
latency. The hook rejects `everysec`; it does not silently change that setting.

The hook temporarily disables automatic AOF rewrites and waits for existing RDB
saves and AOF rewrites to finish. The posthook restores the previous rewrite
threshold. Do not run manual rewrites, change persistence settings, unpause Redis,
or roll out/restart the pod during a backup. Run only one backup/restore operation
for this instance at a time, including across policies.

Writes can wait for the full snapshot-ready interval. Clients must tolerate this
or retry appropriately; an expired client request may still execute later. The
pause expires after 900 seconds as emergency recovery. The posthook rejects the
backup if 890 seconds have elapsed, its state is missing, or the Redis server
identity changed. The 10-second margin conservatively rejects near-deadline runs.
A failed backup must not be used as an application-consistent recovery point.

Existing-volume snapshots can benefit from unchanged blocks, but AOF rewrites
replace files and hostpath snapshots do not measure production incrementality.
**Snapshot/export savings and production-size pause duration were not measured.**
This is not a dump pattern; Step 6's dump-deduplication test does not apply.

## Files and prerequisites

- [workload.yaml](workload.yaml): sample StatefulSet, ConfigMap, Service, and PVC template.
- [blueprint.yaml](blueprint.yaml): three actions, all executed in the Redis container.
- [blueprintbinding.yaml](blueprintbinding.yaml): matches StatefulSets labelled
  `blueprint-ai/redis-standalone: "true"`, unless they already have a blueprint annotation.
- [policy.yaml](policy.yaml): on-demand namespace backup and export; replace the test profile.
- [tests/](tests/): disposable cluster setup and manual CSI verification.

The container must be named `redis`, the pod must be `<statefulset>-0`, and `/data`
must contain the complete AOF directory and manifest on the snapshotted PVC.
The official Redis image supplies Bash, `redis-cli`, and `sync`; no custom image
or operator is required. The CLI uses `REDISCLI_AUTH` from the workload Secret.
For another deployment, adapt authentication/ACL/TLS and paths explicitly. Kasten
must have permission to exec into the pod. Use a CSI class with snapshot support
and register its matching `VolumeSnapshotClass` with Kasten.

## Step 2 — deploy and seed

To reproduce the disposable kind environment (requires Docker, kind, kubectl,
Helm, Git, and network access):

```bash
bash redis-standalone-example/tests/setup-kind.sh
export KUBECONFIG=/tmp/redis-blueprint-kubeconfig
```

The remaining commands run from `redis-standalone-example/`:

```bash
kubectl apply -f workload.yaml
kubectl create secret generic redis-auth -n redis-test \
  --from-literal=password="$(openssl rand -hex 24)"
kubectl rollout status statefulset/redis -n redis-test --timeout=180s
kubectl exec -n redis-test redis-0 -- redis-cli MSET greeting hello counter 42
```

> **Storage class:** `workload.yaml` uses `csi-hostpath-sc` for the disposable kind
> test. Replace it with a CSI storage class supporting snapshots on your cluster,
> such as `managed-csi` on AKS or `standard-rwo` on GKE. Its matching
> `VolumeSnapshotClass` must be registered with Kasten. Legacy in-tree classes
> such as AWS `gp2` do not support CSI snapshots. The same replacement applies
> to the test object-store PVC if you use it outside kind.

The test data is below 5 KB. The generated password is not stored in this repository.
The sample does not expose Redis outside the cluster and is not a production
security configuration.

## Step 3 — manual CSI validation

```bash
python3 tests/manual.py
```

This **deletes data in `redis-test`**. It runs the shell primitives from
[quiesce.sh](tests/quiesce.sh) and [unquiesce.sh](tests/unquiesce.sh), without a
Blueprint or Kasten policy. For each of three rounds it:

1. Creates a string, hash, list, and 20 individually acknowledged records.
2. Pauses writes and flushes AOF; starts a writer and verifies that it blocks while reads work.
3. Creates a CSI snapshot and waits for `readyToUse` before unpausing.
4. Confirms the queued write completes, then deletes the source data.
5. Starts an isolated Redis process on a PVC cloned from the snapshot. Its server
   listens only on loopback and has no replication configuration.
6. Verifies all acknowledged records and data structures, and verifies that the
   write queued during the pause is absent from the snapshot.
7. Checks startup logs and removes the clone.

All three rounds passed with the final rewrite-handling logic. Simulated expired
deadline and changed-server-identity checks both failed the posthook and restored
write access. These simulate the detection paths; they do not simulate every
possible node failure or controller crash.

## Step 4 — install the blueprint

| Action | Behavior |
|---|---|
| `backupPrehook` | Require one primary with AOF/always; save rewrite setting, disable automatic rewrites, record server identity and pause start, pause writes, wait for persistence activity to finish, run `sync` last. |
| `backupPosthook` | Check identity and deadline; unpause, restore rewrite setting, remove temporary state; fail if the pause cannot be trusted. |
| `restorePosthook` | Wait for the pod, verify persistence settings, and test a temporary key write/read/delete. |

Kasten owns all data movement. There is no `backup` or `restore` data-transfer
action. Kasten handles the plain StatefulSet/PVC replacement; no operator needs
pausing and there is no separate `restorePrehook`.

```bash
kubectl apply -f blueprint.yaml -f blueprintbinding.yaml
```

## Step 5 — Kasten backup and recovery

Use an existing Location profile, or create the disposable S3 target:

```bash
bash tests/setup-object-store.sh
kubectl apply -f policy.yaml
```

The test store is in another namespace. It survives deletion of `redis-test`, but
**does not survive deletion of the kind cluster**. Use external object storage
for real disaster recovery. Replace both `redis-test-s3` references in the policy
with your own profile. See the [Kasten profile API](https://docs.kasten.io/latest/api/profiles/).

Trigger through Kasten, never by creating a Kanister ActionSet directly:

```bash
kubectl create -f - <<'YAML'
apiVersion: actions.kio.kasten.io/v1alpha1
kind: RunAction
metadata:
  generateName: redis-backup-
  namespace: kasten-io
spec:
  subject:
    apiVersion: config.kio.kasten.io/v1alpha1
    kind: Policy
    name: redis-backup
    namespace: kasten-io
YAML
kubectl get runactions -n kasten-io
kubectl logs -n kasten-io deployment/kanister-svc --tail=1000
kubectl get restorepoints -n redis-test
```

Wait for `Complete`, including export, and confirm the logs show the pause,
filesystem flush, and resume messages. Delete data, then restore a named restore point:

```bash
kubectl exec -n redis-test redis-0 -- redis-cli DEL greeting counter
RESTORE_POINT='<restore-point-name>'
kubectl create -f - <<YAML
apiVersion: actions.kio.kasten.io/v1alpha1
kind: RestoreAction
metadata:
  generateName: redis-restore-
  namespace: redis-test
spec:
  subject:
    apiVersion: apps.kio.kasten.io/v1alpha1
    kind: RestorePoint
    name: ${RESTORE_POINT}
    namespace: redis-test
  targetNamespace: redis-test
YAML
kubectl get restoreactions -n redis-test
# After the RestoreAction is Complete:
kubectl exec -n redis-test redis-0 -- redis-cli MGET greeting counter
```

Expect `hello` and `42`. The restore posthook checks that Redis is writable;
application-specific recovery verification remains your responsibility.

### Recovery after deleting the namespace

Select an **exported** restore point (label `k10.kasten.io/exportType=portableAppData`)
and save its content reference before deleting the namespace:

```bash
kubectl get restorepoints -n redis-test -l k10.kasten.io/exportType=portableAppData
EXPORTED_POINT='<exported-restore-point-name>'
CONTENT=$(kubectl get restorepoint "$EXPORTED_POINT" -n redis-test \
  -o jsonpath='{.spec.restorePointContentRef.name}')
kubectl delete namespace redis-test --wait=true
kubectl create namespace redis-test
kubectl create -f - <<YAML
apiVersion: apps.kio.kasten.io/v1alpha1
kind: RestorePoint
metadata:
  name: redis-recovery
  namespace: redis-test
spec:
  restorePointContentRef:
    name: ${CONTENT}
YAML
```

Run the RestoreAction command above with `RESTORE_POINT=redis-recovery`, then
verify the keys. Do not redeploy the workload or manually recreate its Secret;
those resources must come from the recovery point. See the
[RestorePoint API](https://docs.kasten.io/latest/api/restorepoints/).

The automated equivalent performs a fresh backup/export, two in-place restores,
a backup after restore, namespace deletion and recovery from export, and a final
backup. It checks data and hook invocation:

```bash
python3 tests/kasten.py
# Separately, after that script finishes, inject an expired pause in the posthook:
python3 tests/failure.py
```

Both scripts are destructive tests for this disposable namespace. The failure
script temporarily patches the cluster's Blueprint and restores it in `finally`;
if the process is killed, reapply `blueprint.yaml` before running another backup.

### Validation results

Tested on the versions above with a dataset below 5 KB:

| Test | Result |
|---|---|
| Manual CSI snapshot and clone restore | 3/3 rounds passed; every acknowledged record recovered |
| Kasten policy backup and export | Complete; both backup hooks observed in controller logs |
| Two consecutive in-place restores | Both Complete; values and rewrite threshold recovered |
| Backup after in-place restore | Complete; both hooks invoked again |
| Namespace deletion, restore from exported copy | Complete; Secret, workload, PVC, and values recovered |
| Backup after namespace recovery | Complete; both hooks invoked again |
| Expired pause injected into the Kasten posthook | BackupAction and RunAction Failed; export skipped; Redis writable and rewrite setting restored |
| Normal backup after the injected failure | Complete, including export; both hooks invoked |

The tiny-data write pause was about 3 seconds on this kind cluster. This is not a
production-size measurement or a backup-window guarantee. The first attempted
policy run failed because the S3 profile had been validated before its test
server was ready; revalidating the ready profile resolved that setup failure.

## Troubleshooting and cleanup

An interrupted backup may leave writes paused until the 15-minute timeout. Its
rewrite threshold may remain zero if the posthook never executes. Once you have
confirmed no backup is still running, recover explicitly:

```bash
kubectl exec -n redis-test redis-0 -- redis-cli CLIENT UNPAUSE
# Restore the captured value, or the configured default if the pod lost its state.
kubectl exec -n redis-test redis-0 -- bash -ec '
  value=$(cat /tmp/kasten-redis-pause/rewrite 2>/dev/null || echo 100)
  redis-cli -e CONFIG SET auto-aof-rewrite-percentage "$value"
  rm -rf /tmp/kasten-redis-pause'
```

Do not overlap policies or manually unpause during an active backup. A restart
loses the pause; the posthook detects a changed server identity or missing state
and rejects the backup. Authentication or persistence checks fail closed.

Delete the test recovery points before removing the S3 test store:

```bash
kubectl delete policy redis-backup -n kasten-io
kubectl delete restorepointcontent -l k10.kasten.io/appNamespace=redis-test
kubectl delete namespace redis-test
kubectl delete blueprintbinding redis-standalone -n kasten-io
kubectl delete blueprint redis-standalone -n kasten-io
kubectl delete profile redis-test-s3 -n kasten-io
kubectl delete secret redis-s3 -n kasten-io
kubectl delete namespace redis-backup-store
# Or remove the entire disposable test cluster, including its CSI/Kasten installation:
kind delete cluster --name redis-blueprint
```

## Initial prompt

> can you make a blueprint for redis
