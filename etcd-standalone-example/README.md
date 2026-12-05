# Standalone etcd — Kasten Blueprint (Late Capture)

> ⚠️ **Kasten `9.0.11` or later.**
>
> ```bash
> # Helm install
> helm ls -n kasten-io
>
> # OpenShift OLM (CSV)
> kubectl get csv -n kasten-io -o jsonpath='{.items[?(@.spec.displayName=="Kasten K10")].spec.version}'
> ```
>
> **On an older Kasten, the backup succeeds and holds no etcd snapshot.** Kasten ignores the
> `lateCapture` artifact: the staging PVC is created, never snapshotted, then deleted by
> `backupPosthook`. Check the Kasten version before relying on this blueprint.

An example blueprint for a **single-member standalone etcd** deployed as a Kubernetes
`StatefulSet` with one data PVC. On backup, `backupPrehook` runs `etcdctl snapshot save`
online against the running etcd endpoint and writes a verified point-in-time snapshot to a
temporary staging PVC, which Kasten captures via late capture and exports. etcd stays online
with zero downtime during every backup.

This example covers a single-member standalone etcd `StatefulSet` using unauthenticated HTTP
client/peer endpoints as defined in [workload.yaml](workload.yaml). It does not cover
multi-member etcd clusters, TLS client/peer auth, RBAC-enabled etcd, or OpenShift
control-plane etcd (see [ocp-etcd-backup-example](../ocp-etcd-backup-example/)). Copy, adapt,
and re-run Steps 2–5 before using it in another environment.

---

## Pattern

**Pattern 6 — Full database snapshot on a staging PVC (late capture).**

Why it fits:

- **Online, zero-downtime backups**: `etcdctl snapshot save` reads a consistent point-in-time
  bbolt snapshot over gRPC while etcd continues serving reads and writes.
- **No idle keeper or persistent backup storage**: each `etcdctl snapshot save` produces a
  standalone full snapshot file rather than an incremental chain on disk. A temporary staging PVC
  exists only during the backup and is deleted in `backupPosthook`.
- **Resource-bound (SRP/OCP)**: bound to the etcd `StatefulSet` via `BlueprintBinding`, so
  other workloads can share the same namespace without sharing a namespace-level hook blueprint.
- **Kasten is the data mover**: Kasten snapshots and exports the staging PVC and manages
  snapshot expiration without `backup` or `delete` actions in the blueprint.

Patterns considered and ruled out:

| Pattern | Why ruled out |
|---|---|
| 1 — Fence and quiesce a replica | Standalone etcd has a single member; there is no replica to fence. |
| 2 — Quiesce (online or stop-and-start) | etcd has no online write-pause command (copying live `member/` files is unsupported), and stop-and-start causes downtime at every backup even though `etcdctl snapshot save` runs online. |
| 3 — Permanent workload backup PVC | Requires modifying the workload `StatefulSet` to mount a second permanent PVC, with no incremental-chain benefit for full etcd snapshots. |
| 4 — Permanent keeper PVC | Requires an extra `Deployment` and persistent PVC between backups when `etcdctl snapshot save` does not need prior snapshots on disk. |
| 5 — Local MinIO keeper | etcd has no native S3 backup/restore protocol. |
| 7 — Snapshot on etcd data PVC | Risks filling the database volume and mixes snapshot files with live `member/` data. |
| 8–10 — Action hooks (`BackupAction` `preHook`) | Replaced by Pattern 6 on Kasten `9.0.11+`, avoiding namespace-only context and single-workload-per-namespace limits. |
| 11–12 — Managed DB / operator data mover | Standalone etcd is self-managed without a cloud backup service or operator backup API. |

### What the backup protects

| Protected | Not protected |
|---|---|
| All etcd key-value pairs, revisions, leases, and cluster metadata captured at `etcdctl snapshot save` | Keys written after `snapshotEtcd` completes |
| Namespace Kubernetes manifests (`StatefulSet`, `Service`s, and so on) | The live `data-<sts>-0` PVC (excluded by [policy.yaml](policy.yaml); rebuilt cleanly on restore via `etcdutl snapshot restore`) |

---

## Versions

| Component | Tested version |
|---|---|
| Kubernetes | kind `v1.35.0` (ARM64) |
| Kasten | `9.0.12` (Helm chart `k10-9.0.12`) |
| etcd | `3.5.18` (`docker.io/bitnamilegacy/etcd:3.5.18-debian-12-r1`) |
| CSI hostpath | Driver `v1.16.1`, manifests `v1.17.0` |
| External snapshotter | `v8.2.0` |
| Test S3 server / client | `pgsty/silo` / `pgsty/mc` `RELEASE.2026-11-12T00-00-00Z` |

There is no operator — etcd is deployed as a plain `StatefulSet`. Hostpath CSI is a development
driver: these tests establish functional backup and recovery, not production block-snapshot
performance.

---

## Files and prerequisites

| File | Purpose |
|---|---|
| [workload.yaml](workload.yaml) | Sample standalone etcd `StatefulSet`, headless and client `Service`s, and `data` PVC template |
| [blueprint.yaml](blueprint.yaml) | Kanister `Blueprint` (`backupPrehook`, `backupPosthook`, `restorePrehook`, `restorePosthook`) |
| [blueprintbinding.yaml](blueprintbinding.yaml) | Binds the blueprint to `StatefulSet`s labeled `blueprint-ai/etcd-standalone: "true"` |
| [policy.yaml](policy.yaml) | On-demand backup and export policy excluding the live etcd data PVC |
| [tests/](tests/) | Disposable kind cluster setup (`setup-kind.sh`), S3 test store (`setup-object-store.sh`), and manual CSI test (`manual.sh`) |

Prerequisites:

1. **Kasten `9.0.11` or later** (detected via `helm ls -n kasten-io`).
2. **CSI storage class with snapshot support** and a matching `VolumeSnapshotClass` annotated
   with `k10.kasten.io/is-snapshot-class=true`.
3. **A `Location` profile** (not an `Infra` profile): `lateCapture` passes artifacts from
   `backupPrehook` to `restorePosthook`, which requires a `Location` profile.
4. **Workload layout assumptions** in [blueprint.yaml](blueprint.yaml):
   - Container image `docker.io/bitnamilegacy/etcd:3.5.18-debian-12-r1` is used directly for
     `PrepareData` (includes `etcdctl`, `etcdutl`, `bash`, and `sync` — no custom image needed).
   - Client `Service` named `<statefulset-name>` on port `2379`; headless `Service` named
     `<statefulset-name>-headless` on port `2380`.
   - `volumeClaimTemplates` entry named `data` (producing PVC `data-<statefulset-name>-0`)
     mounted at `/var/lib/etcd`, with `ETCD_DATA_DIR=/var/lib/etcd/data`. Keeping etcd data in
     a subdirectory lets `restorePosthook` remove `/var/lib/etcd/data` and run
     `etcdutl snapshot restore` cleanly without colliding with mountpoint directories such as
     `lost+found`.
   - Update `storageClassName` (`csi-hostpath-sc`) and staging PVC size (`1Gi`) in
     [blueprint.yaml](blueprint.yaml) to match your cluster and maximum expected etcd DB size.

> **Storage class**: `csi-hostpath-sc` is the CSI hostpath storage class used in our disposable
> kind test cluster. Replace it (in both [workload.yaml](workload.yaml) and
> [blueprint.yaml](blueprint.yaml)) with a storage class that supports CSI snapshots on your
> cluster (for example, `gp3` on AWS EBS CSI, `managed-csi` on AKS, or `standard-rwo` on GKE),
> with a matching `VolumeSnapshotClass` registered with Kasten. Do **not** use legacy in-tree
> classes (for example, `gp2` on AWS) — they do not support CSI snapshots.

---

## Step 2 — Deploy workload and create test data

To create a disposable kind cluster with CSI hostpath snapshots, Kasten `9.0.12`, and an
in-cluster S3 test store (requires Docker, kind, kubectl, Helm, Git, and network access):

```bash
bash etcd-standalone-example/tests/setup-kind.sh
export KUBECONFIG=/tmp/etcd-blueprint-kubeconfig
bash etcd-standalone-example/tests/setup-object-store.sh
```

Deploy standalone etcd and wait for `etcd-0` to become ready:

```bash
kubectl apply -f etcd-standalone-example/workload.yaml
kubectl rollout status statefulset/etcd -n etcd-test --timeout=180s
```

Seed a small representative dataset (< 5 KB):

```bash
kubectl exec -n etcd-test etcd-0 -- sh -ec '
  etcdctl put /app/config/env "production"
  etcdctl put /app/config/region "eu-west-1"
  etcdctl put /app/users/alice "{\"role\":\"admin\"}"
  etcdctl put /app/users/bob "{\"role\":\"viewer\"}"
  etcdctl get --prefix /app/
'
```

### Removing the workload and restore point data

```bash
kubectl delete policy etcd-standalone-backup -n kasten-io
kubectl delete blueprintbinding etcd-standalone-binding -n kasten-io
kubectl delete blueprint etcd-standalone-blueprint -n kasten-io
kubectl delete restorepointcontent -l k10.kasten.io/appNamespace=etcd-test --wait=false
kubectl delete namespace etcd-test
```

---

## Step 3 — Manual CSI validation (without blueprint)

Run [tests/manual.sh](tests/manual.sh) to validate the backup and restore primitives using a
raw `VolumeSnapshot` before installing the blueprint:

```bash
bash etcd-standalone-example/tests/manual.sh
```

The script creates `etcd-dump`, runs `etcdctl snapshot save` + `etcdutl snapshot status` +
`sync`, takes a CSI `VolumeSnapshot` and waits for `readyToUse=true`, deletes `etcd-dump`,
corrupts the live keys (`/app/corrupted`), restores `etcd-dump` from the snapshot, scales
`statefulset/etcd` to `0`, restores `/var/lib/etcd/data` with `etcdutl snapshot restore` +
`sync`, deletes `etcd-dump`, scales `statefulset/etcd` back to `1`, and verifies all 4 original
keys are present and `/app/corrupted` is gone.

---

## Step 4 — Install the blueprint

| Action | Behavior |
|---|---|
| `backupPrehook` | Creates deterministic staging PVC `<sts>-dump` (`KubeOps`), runs `etcdctl snapshot save` + `etcdutl snapshot status` + `sync` in a `PrepareData` pod (`failOnError: true`), and declares the PVC in the `lateCapture` output artifact. |
| `backupPosthook` | Deletes `<sts>-dump` (`KubeOps`) after Kasten completes the snapshot. |
| `restorePrehook` | On Kasten `9.0.10+` during an in-place restore (when `<sts>` already exists), scales `<sts>` to `0` (`ScaleWorkload`) before Kasten modifies resources. On Kasten before `9.0.10`, this hook is ignored (scale `<sts>` to `0` manually before an in-place restore if you want to stop client writes first). |
| `restorePosthook` | Waits for `data-<sts>-0` to be `Bound` (`WaitV2`), scales `<sts>` to `0` (`ScaleWorkload`), verifies the restored snapshot and runs `etcdutl snapshot restore` into `/var/lib/etcd/data` + `sync` (`PrepareData`, `failOnError: true`), deletes the restored staging PVC (`KubeOps`), scales `<sts>` to `1` (`ScaleWorkload`), and verifies health (`KubeExec` `etcdctl endpoint health`). |

Install the blueprint, binding, and policy:

```bash
kubectl apply -f etcd-standalone-example/blueprint.yaml
kubectl apply -f etcd-standalone-example/blueprintbinding.yaml
kubectl apply -f etcd-standalone-example/policy.yaml
```

> Note: [policy.yaml](policy.yaml) references the test Location profile `etcd-test-s3` created by
> `tests/setup-object-store.sh`. Replace `etcd-test-s3` with your own `Location` profile name
> when running on another cluster.

---

## Step 5 — End-to-end test through Kasten

1. **Run a backup and export**:

   ```bash
   kubectl create -f - --validate=false <<EOF
   apiVersion: actions.kio.kasten.io/v1alpha1
   kind: RunAction
   metadata:
     generateName: run-etcd-backup-
     namespace: kasten-io
   spec:
     subject:
       apiVersion: config.kio.kasten.io/v1alpha1
       kind: Policy
       name: etcd-standalone-backup
       namespace: kasten-io
   EOF
   ```

   Wait for the `RunAction` to reach `Complete`, check `kubectl logs -n kasten-io -l run=kanister-svc --tail=100`
   to confirm `backupPrehook` (`createStagingPVC`, `snapshotEtcd`) and `backupPosthook`
   (`deleteStagingPVC`) ran, and confirm `kubectl get pvc -n etcd-test` shows only `data-etcd-0`.

2. **Corrupt live data and test an in-place restore**:

   ```bash
   kubectl exec -n etcd-test etcd-0 -- sh -ec '
     etcdctl del --prefix /app/
     etcdctl put /app/corrupted "yes"
   '

   kubectl get restorepoint -n etcd-test
   kubectl create -f - --validate=false <<EOF
   apiVersion: actions.kio.kasten.io/v1alpha1
   kind: RestoreAction
   metadata:
     generateName: restore-inplace-
     namespace: etcd-test
   spec:
     subject:
       apiVersion: apps.kio.kasten.io/v1alpha1
       kind: RestorePoint
       name: <LOCAL_RESTORE_POINT_NAME>
       namespace: etcd-test
     targetNamespace: etcd-test
   EOF
   ```

   Verified on Kasten `9.0.12`: two consecutive in-place restores completed cleanly (`Complete`),
   restored all 4 keys without `/app/corrupted`, removed `etcd-dump`, and a subsequent backup
   after the restore executed `backupPrehook` and `backupPosthook` normally.

3. **Test restore after namespace deletion (from the exported restore point)**:

   > Local `VolumeSnapshot`s live in the application namespace and are deleted when the namespace
   > is deleted. Always export the restore point to object storage so you can recover after
   > namespace loss.

   ```bash
   # Record the exported RestorePointContent name first (<ns>-scheduled-<id><suffix>):
   kubectl get restorepointcontent -l k10.kasten.io/appNamespace=etcd-test

   kubectl delete namespace etcd-test --wait=true
   kubectl create namespace etcd-test

   kubectl create -f - <<EOF
   apiVersion: apps.kio.kasten.io/v1alpha1
   kind: RestorePoint
   metadata:
     name: etcd-exported-restored
     namespace: etcd-test
   spec:
     restorePointContentRef:
       name: <EXPORTED_RESTORE_POINT_CONTENT_NAME>
   EOF

   kubectl create -f - --validate=false <<EOF
   apiVersion: actions.kio.kasten.io/v1alpha1
   kind: RestoreAction
   metadata:
     generateName: restore-nsloss-
     namespace: etcd-test
   spec:
     subject:
       apiVersion: apps.kio.kasten.io/v1alpha1
       kind: RestorePoint
       name: etcd-exported-restored
       namespace: etcd-test
     targetNamespace: etcd-test
   EOF
   ```

   Verified on Kasten `9.0.12`: after deleting `etcd-test`, restoring from the exported
   `RestorePointContent` recreated `data-etcd-0`, replayed the snapshot via `etcdutl snapshot
   restore`, deleted `etcd-dump`, brought `etcd-0` up healthy, and recovered all 4 keys.

---

## Step 6 — Export deduplication measurement

With late capture, each local snapshot captures a brand-new staging PVC (`etcd-dump`). Only the
export to object storage deduplicates via Kopia. To measure real export growth, we loaded **500
random keys** (`head -c 30720 /dev/urandom | base64 -w 0`, ~40 KiB each, 25 MB etcd DB size)
into a clean `etcd-test` namespace with an empty `etcd-blueprint` S3 prefix, then measured
object-store repository size (`migration/repo/<ns-uid>/` + `migration/etcd-standalone-backup/kopia/`)
across three exports on Kasten `9.0.12` (where `ExportAction.status.progressDetails` is not
populated):

| Measurement | Snapshot size (`etcd-snapshot.db`) | S3 repo total (`repo` + `kopia` meta) | Export growth |
|---|---|---|---|
| 1. First export (500 random keys) | `24 MiB` | `20 MiB` (`+ 42 KiB` meta) | Baseline |
| 2. After adding 5 new keys (`+1%`) | `24 MiB` | `24 MiB` (`+ 66 KiB` meta) | **`+4 MiB` (~17% of snapshot)** |
| 3. After updating 5 random keys (`1%` random update) | `25 MiB` | `31 MiB` (`+ 91 KiB` meta) | **`+7 MiB` (~28% of snapshot)** |

Because etcd stores data in a copy-on-write bbolt B+tree, adding or updating keys rewrites the
touched leaf, branch, and freelist pages while leaving untouched key pages byte-identical.
Kopia deduplicates the unchanged regions (~72–83% savings per export in this test), though
scattered key updates change more B+tree pages than sequential appends.

---

## Troubleshooting

- **Leftover staging PVC after a crashed or cancelled backup**: because the staging PVC uses a
  deterministic name (`<sts>-dump`), a leftover left behind by an aborted run is noticed on the
  next backup: that backup fails once because the PVC existed before `backupPrehook`, its
  `backupPosthook` deletes `<sts>-dump`, and the following backup succeeds normally (one
  scheduled backup is lost).
- **Reading a failed action's error**:
  ```bash
  kubectl get restoreaction <name> -n etcd-test -o jsonpath='{.status.error}'
  ```
- **Kanister and executor logs**:
  ```bash
  kubectl logs -n kasten-io -l run=kanister-svc --tail=100
  kubectl logs -n kasten-io -l component=executor --tail=1000 -f
  ```
- **Canceling a running action**: create a `CancelAction` in `kasten-io` (for `RunAction`) or in
  `etcd-test` (for `RestoreAction`).

---

## Initial prompt

> can you create a blueprint for a standalone etcd blueprint. Create a kind cluster for testing your blueprint.
