# Cognos Analytics for Maximo on Cloud Pak for Data — protection with Kasten

> **CP4D 5.2.** This is the 5.2 version of the example. Other versions are listed in
> [../README.md](../README.md).

> ⚠️ **On Azure Files, export is not optional.** A local restore point of an `azurefile-csi-nfs`
> PVC cannot be restored in place: Kasten deletes the PVC first, Azure deletes the file share with
> it, and the share snapshot goes with the share. Restore from the **exported** restore point. See
> [Azure Files: why the export is mandatory](#azure-files-why-the-export-is-mandatory).

Protect one **Cognos Analytics** instance of Cloud Pak for Data (IBM Software Hub) that Maximo
Manage uses for its reports, together with its **content store**, the Db2 database where Cognos keeps
every report, dashboard, package, folder, schedule and data source.

New to Cognos? Read [minimal-tutorial.md](minimal-tutorial.md) first: what Cognos is, how it fits
into CP4D, what it does for Maximo, and where it stores what. How the test environment was built is
in [install-note.md](install-note.md).

---

## Architecture

```
   namespace ibm-cpd (CP4D instance)                         namespace db2u
 ┌────────────────────────────────────────────────┐   ┌────────────────────────────────────────┐
 │ CAServiceInstance ca<id>-cr ◀── blueprint A    │   │ Db2uCluster cognos-cs ◀── blueprint B  │
 │   artifacts       ─┐                           │   │   c-cognos-cs-db2u-0                   │
 │   ca-cpd-cm (CM) ──┼─ JDBC ────────────────────┼──▶│   BLUDB, schema DB2INST1, CM* tables   │
 │   ca-cpd-reporting │                           │   │   data / meta / activelogs / tempts    │
 │   ca-cpd-rest      │                           │   │   backup PVC  ◀── online db2 backup    │
 │   ca-cpd-smarts   ─┘                           │   │                                        │
 │   PVCs: artifacts, artifacts-config,           │   │ Db2uCluster mas-…-manage (Maximo DB)   │
 │         artifacts-config-data, cm-data (keys)  │   │   NOT in this policy (maximo-example)  │
 └────────────────────────────────────────────────┘   └────────────────────────────────────────┘
          │ backupPrehook: precheck + sync                       │ backupPrehook: db2 backup + sync
          ▼                                                      ▼
                 Kasten policy cognos-maximo: both namespaces, filtered, then EXPORT
```

| | What | Blueprint | Pattern |
|---|---|---|---|
| A | Cognos instance: its CR, Deployments and 4 PVCs | [blueprint.yaml](blueprint.yaml) (`cognos-instance-blueprint`), **new** | 2, quiesce, in the light form IBM specifies: precheck and `sync` |
| B | Content store Db2 `cognos-cs` | [maximo-example db2u blueprint](../../maximo-example/manage/db2u/blueprint.yaml) (`db2u-maximo-blueprint`), **reused unchanged** | 3, online `db2 backup` to the backup PVC that the Db2u operator already mounts |

### Why these patterns

**The content store is where the value is.** A Cognos instance without its content store is an
empty Cognos. The content store is an ordinary Db2 database, so it gets the same treatment as the
Manage database: the Db2u blueprint of maximo-example runs `db2 backup … online … include logs` to
the backup PVC, and Kasten snapshots that PVC. Its BlueprintBinding matches **every** Db2uCluster,
so a content store created in `db2u` is covered as soon as that blueprint is installed. Snapshotting
the Db2 data volumes alone (pattern 2) was ruled out: Db2 spreads one database over several volumes
(data, metadata, active logs), and the snapshots of different volumes are not taken at the same
moment.

**The instance needs only a light hook.** IBM ships its own backup hooks for Cognos in ConfigMaps
(`cognos-analytics-online-ckpt-cm`, `cognos-analytics-<id>-ckpt-cm`, `…-br-cm`). Their pre and post
hooks are **empty**: IBM does not quiesce Cognos for an online backup. The only rule is a precheck,
`caStatus == Completed`. The volumes of the instance hold files that change rarely (drivers, fonts,
uploaded deployment archives) and the CM keystores. So the blueprint does what IBM does, plus the
`sync` that every snapshot of a written volume needs:

| IBM rule (ConfigMap) | This example |
|---|---|
| `precheck-meta`: `caStatus` of the instance is `Completed`, `on-error: Propagate` | `backupPrehook` fails unless `caStatus` is `Completed` **and** every Deployment is ready (the CR says `Completed` minutes before the pods are ready) |
| `pre-hooks` / `post-hooks`: empty | `sync` in every running pod that mounts a selected PVC read-write, then nothing |
| Restore: put back secrets, ConfigMaps, roles, cronjobs and the CR; then a check that `caStatus` is `Completed` | The policy keeps the CR, the Deployments and the PVCs. `restorePrehook` shuts the instance down, `restorePosthook` starts it and waits until it is `Completed` and ready |
| Content store | Not in IBM's Cognos hooks at all: a customer-provided database is the customer's job. Here, blueprint B |

Ruled out:

| Option | Why not |
|---|---|
| Cognos *Export entire content store* (a deployment archive written to `/data/deployment`) | Needs a password, an API call that runs for minutes, and it is not a full copy: it does not carry the encryption keys, and IBM documents it as a migration tool. The Db2 backup is a complete copy and needs no Cognos-specific logic. Not tested |
| Stop Cognos for every backup (`spec.shutdown`) | 10 minutes of downtime per backup (measured, see below) to protect files that IBM itself does not quiesce |
| Back up the whole `ibm-cpd` namespace | That is a CP4D platform backup (Postgres, CouchDB, OpenSearch…). It is [cp4d-example](../../cp4d-example/)'s job, not this example's |

### What is protected, and what is not

| What | Protected | How |
|---|---|---|
| Reports, dashboards, packages, folders, schedules, data sources and sign-ons | **yes** | blueprint B: Db2 backup image of `cognos-cs` |
| CM encryption keys (`cm-data-pvc`) that decrypt the sign-ons | **yes** | blueprint A: snapshot |
| Drivers, fonts, images, deployment archives (`artifacts*` PVCs) | **yes** | blueprint A: snapshot |
| The `CAServiceInstance` CR and its Deployments | **yes** | policy |
| The content store credentials (secret `ca<id>-cs-creds`, CP4D platform connection) | **no** | they live with the instance and in CP4D. An in-place restore does not change them. See [Restore after losing the namespace](#restore-after-losing-a-namespace) |
| The Manage side of the integration (`mxe.report.cognos.*`, end point `MXCOGNOS`, `COGNOSUSERS`) | **no**, not by this policy | they are rows in the Manage database: [maximo-example](../../maximo-example/manage/db2u/) |
| CP4D users and their roles on the instance (for example the publishing user) | **no** | CP4D platform metadata: [cp4d-example](../../cp4d-example/) |
| The Manage project folder on the reporting pod (`/opt/ibm/cognos/analytics/projects`) | **no** | it is not on a volume; recreate it after every restart |

> **The content store and `cm-data-pvc` must come from the same backup.** The sign-ons in the
> content store (for example the password of the `MXDB` data source) are encrypted with keys stored
> on `cm-data-pvc`. That is why this example puts both in **one** policy, and why the restore runbook
> restores both.

---

## Versions

Kasten version, read from the cluster (OLM install):

```bash
kubectl get csv -n kasten-io -o jsonpath='{.items[?(@.spec.displayName=="Kasten K10")].spec.version}'
```

| Component | Version |
|---|---|
| OpenShift | `4.21.22` (Azure Red Hat OpenShift), Kubernetes `1.34.8` |
| Kasten | `9.0.12` (OLM, certified operator) |
| IBM Maximo Application Suite | `9.2` (instance `maxtrain`, Manage workspace `maxtrainws`) |
| CP4D / IBM Software Hub | `5.2.0` (`ibmcpd-cr`), Zen `6.2.0` |
| Cognos Analytics service | `CAService` `28.0.0`, instance add-on version `28.0.0`, plan `fixedminimum` |
| Db2 (content store and Manage) | Db2u `s12.1.4.0` |
| Tools image | `ghcr.io/kastenhq/blueprint-ai/kasten-tools:9.0.12` ([Dockerfile](../../images/kasten-tools/Dockerfile)) |

> **The tools image during the test.** The blueprint references `kasten-tools:9.0.12`, the tag that
> matches the Kasten version. It was not published yet when the test ran, so the test ran with
> `kasten-tools:9.0.11` (the same `kubectl` and `jq`; the scripts use nothing else). CI publishes
> `9.0.12` from the reference in this folder.

## Repository layout

| File | Purpose |
|---|---|
| [blueprint.yaml](blueprint.yaml) | `cognos-instance-blueprint`: precheck and sync, shutdown before a restore, start after |
| [blueprintbinding.yaml](blueprintbinding.yaml) | binds it to every `CAServiceInstance` without a `kanister.kasten.io/blueprint` annotation |
| [scripts/](scripts/) | the hook logic, shipped as the ConfigMap `cognos-instance-scripts` |
| [policy.yaml](policy.yaml) | `cognos-maximo`: the instance in `ibm-cpd` and the content store in `db2u`, with export |
| [manifests/db2-cognos-cs.yaml](manifests/db2-cognos-cs.yaml) | the content store Db2uCluster used for the test |
| [manifests/ca-instance-payload.json](manifests/ca-instance-payload.json) | the Zen API request that created the instance |
| [install-note.md](install-note.md) | how the test environment was built |
| [minimal-tutorial.md](minimal-tutorial.md) | Cognos, CP4D and Maximo in one sitting |

---

## Azure Files: why the export is mandatory

The `artifacts*` PVCs of Cognos and the backup and metadata PVCs of Db2u are RWX, on
`azurefile-csi-nfs` in this test. On Azure Files, a CSI snapshot is a **share snapshot**: it lives
inside the file share of the PVC. Two things follow, both observed on this cluster:

1. **Deleting the PVC deletes the share, and every snapshot of it.** The `VolumeSnapshot` still
   reports `readyToUse: true`, but a PVC created from it never binds: the CSI driver reports
   `The specified share does not exist`.
2. **A Kasten in-place restore deletes the PVC first.** Restoring the Db2 backup PVC from a
   **local** restore point (Kasten 9.0.12) deleted the live PVC, then the temporary PVC Kasten
   creates from the snapshot reported `The specified share does not exist`. The executor log
   repeated `Failed to restore exported PVCs`, `Cannot place PVCs` and `failed waiting for pod
   ready`, and the action stayed `Running` at 11% for 20 minutes until it was cancelled.

The same restore from the **exported** restore point completed in under 2 minutes. So:

- the policy exports every backup, and the restore runbook always uses the exported restore point
  (its name ends with a suffix, for example `scheduled-zlgnvp4gjv` next to `scheduled-zlgnv`);
- the Azure Disk PVCs (`managed-csi`: `cm-data-pvc`, the Db2 data volume) do not have this problem,
  but a restore that mixes them must use one restore point, so use the exported one for everything.

Two smaller effects of an Azure Files restore:

- **Restored files belong to `root`.** The Db2 backup image came back as `root:root`, and `db2inst1`
  could not write to `/mnt/backup`. The runbook runs a `chown` before the Db2 restore.
- **A restored Azure Files NFS PVC is 100 GiB** even if the original asked for 20 GiB: 100 GiB is
  the smallest Azure Files NFS share.

---

## Prerequisites

### 1. A content store that Kasten can back up online

The content store must be a Db2uCluster with **archive logging** (an online `db2 backup` needs it).
See [install-note.md §2.1–2.3](install-note.md#21-a-dedicated-db2-for-the-content-store) for the Db2uCluster, the
archive log settings and IBM's DDL. A content store outside the cluster (Db2 on a VM, Oracle, SQL
Server) is not covered by this example: protect it with that database's own tools, at the same time
as the Kasten backup of the instance.

> **Storage class**: `managed-csi` (Azure Disk) and `azurefile-csi-nfs` (Azure Files NFS) are the
> storage classes of our ARO test cluster. Replace them with storage classes that support CSI
> snapshots on your cluster (for example, `ocs-storagecluster-ceph-rbd` and
> `ocs-storagecluster-cephfs` with ODF, `ebs-sc` on AWS, your custom class on bare metal, and so on).
> Each class must have a matching `VolumeSnapshotClass` registered with Kasten
> (`k10.kasten.io/is-snapshot-class: "true"`). Do **not** use legacy in-tree classes: they do not
> support CSI snapshots.

### 2. The Db2u blueprint of maximo-example

```bash
kubectl apply -f ../../maximo-example/manage/db2u/blueprint.yaml
kubectl apply -f ../../maximo-example/manage/db2u/blueprintbinding.yaml
```

If you already protect Maximo with it, there is nothing to do.

### 3. A Location profile

The policy uses a profile named `rustfs` (an in-cluster RustFS S3 endpoint in the test). Change it
to yours in [policy.yaml](policy.yaml), twice.

## The policy: why it is filtered, and where the blueprints come in

### The policy does not name a blueprint, by design

A Kasten policy says **which namespaces and resources** to back up. It never names a blueprint.
The link between a resource and a blueprint is made apart from any policy, by a
**BlueprintBinding** (or by the annotation `kanister.kasten.io/blueprint` on the resource):

| Binding | Matches | Blueprint |
|---|---|---|
| `cognos-instance-binding` ([blueprintbinding.yaml](blueprintbinding.yaml)) | every `CAServiceInstance` (`ca.cpd.ibm.com/caserviceinstances`) | `cognos-instance-blueprint` |
| `db2u-maximo-blueprintbinding` ([maximo-example](../../maximo-example/manage/db2u/blueprintbinding.yaml)) | every `Db2uCluster` | `db2u-maximo-blueprint` |

When **any** policy backs up a resource that a binding matches, Kasten runs that blueprint's
`backupPrehook` before the snapshots and `backupPosthook` after them. At restore time it runs
`restorePrehook` and `restorePosthook` for the bound resources it restores (observed in the
[validation](#validation): the restore of the `CAServiceInstance` shut Cognos down and started it). So, for the blueprints
to run, the policy must **include the bound resources**. That is why the filter lists the
`CAServiceInstance` and the `Db2uCluster`, although neither has a volume.

The PVCs are included by their **own** filter entries. `includeResources` entries add up: Kasten
backs up everything that matches any entry, and no entry removes what another one brought in. So the
filter holds the bound resources (for the hooks) **and** the PVCs, Deployments, StatefulSets and
Formation (for the data and for the restore). A filter with only the two CRs was not tested.

This is the advantage of a binding over a blueprint called from a policy: the same blueprint runs
for every policy that protects a Cognos instance or a Db2 database, and adding a new workload type
never means editing an existing policy or blueprint.

To check on your cluster which blueprint is bound, and that it ran:

```bash
kubectl get blueprintbinding -n kasten-io
kubectl logs -n kasten-io -l run=kanister-svc --tail=500 | grep -E 'fingerprint|backupPrehook done|DB20000I'
```

In the [validation](#validation), the hook output (script fingerprint, the `sync` lines, the Db2
backup image on the backup PVC) is the evidence that both blueprints ran from this policy.

> ⚠️ **Keep the bound resources in the filter if you change it.** A resource that is not in the
> backup has no hook to run: no `sync` for Cognos, no fresh `db2 backup` image for Db2. In
> [datastage-example](../../datastage-example/4.8/README.md#three-things-about-kasten-filters-that-will-cost-you-a-backup),
> a bound workload left out of the filter was worse: Kasten took **no snapshot** of the PVC it
> attributed to that workload. Not tested with this example.

### Why the policy selects a few resources and not the whole namespaces

The two namespaces are shared with other workloads:

| Namespace | What else is in it | What a namespace-wide backup would mean |
|---|---|---|
| `ibm-cpd` | the whole CP4D control plane (Zen, its Postgres, CouchDB, OpenSearch, the other CP4D services and their volumes) | a CP4D platform backup, with IBM's own ordering rules. That is [cp4d-example](../../cp4d-example/)'s job. A restore of the namespace would roll back the whole platform to restore one Cognos instance |
| `db2u` | the **Manage database** of Maximo | Manage is backed up a second time (it already has its own policy in [maximo-example](../../maximo-example/manage/db2u/)), and a restore of the namespace rolls back Maximo to restore Cognos reports |

So the policy takes only what this example protects, the Cognos instance and its content store,
and both can be restored without touching CP4D or Maximo. Every entry selects by a label or a name
that the IBM operators set, not by a list written by hand:

| Filter entry | Selects |
|---|---|
| `caserviceinstances` | the Cognos instance CR, **the resource the Cognos blueprint is bound to** |
| Deployments and PVCs with `icpdsupport/serviceInstanceId=<id>` | the 5 Deployments and 4 PVCs of that instance. `backupPrehook` flushes the PVCs it finds with **the same label**, so what is flushed and what is snapshotted cannot differ |
| `db2uclusters` named `cognos-cs` | the content store CR, **the resource the Db2u blueprint is bound to** |
| `formations` named `cognos-cs`, StatefulSets and PVCs with `formation_id=cognos-cs` | the Db2u objects and the 5 PVCs of the content store, including the backup PVC that holds the `db2 backup` image |

**If you already back up the whole namespaces** (a CP4D platform policy on `ibm-cpd`, a Maximo
policy on `db2u`), you may not need this policy at all. The bindings do not depend on the policy:
those policies include the `CAServiceInstance` and the `Db2uCluster` `cognos-cs`, so the same two
blueprints run. What you lose is the separate restore point. To restore Cognos you then filter the
restore instead of the backup, as in [Restore](#restore). Keep the content store and the instance
in policies that run at the same time: `cm-data-pvc` must match the content store.

## Deploy

```bash
# the hook logic
kubectl create configmap cognos-instance-scripts -n kasten-io --from-file=scripts/ \
  --dry-run=client -o yaml | kubectl apply -f -

kubectl apply -f blueprint.yaml -f blueprintbinding.yaml

# the policy: first replace the instance id and the profile name
kubectl get caserviceinstance -n ibm-cpd -o jsonpath='{.items[*].spec.zen_service_instance_id}'
kubectl apply -f policy.yaml
```

Run a backup and read the hook output (the `Pod_Out` field of the `kanister-svc` log):

```bash
kubectl create -f - <<'EOF'
apiVersion: actions.kio.kasten.io/v1alpha1
kind: RunAction
metadata: {generateName: run-cognos-maximo-, namespace: kasten-io}
spec:
  subject: {apiVersion: config.kio.kasten.io/v1alpha1, kind: Policy, name: cognos-maximo, namespace: kasten-io}
EOF
kubectl logs -n kasten-io -l run=kanister-svc --tail=500 | grep -E 'fingerprint|sync in|WARNING|backupPrehook done|DB20000I'
```

Expected for the Cognos instance (one line per writing pod, no `WARNING`):

```
scripts fingerprint: 264bb7c1ea32
instance ibm-cpd/ca1797320517403746-cr, selector icpdsupport/serviceInstanceId=1797320517403746
PVCs selected: ca…-artifacts-config-data-pvc ca…-artifacts-config-pvc ca…-artifacts-pvc ca…-cm-data-pvc
sync in ca…-artifacts-… (artifacts), writes: ca…-artifacts-config-data-pvc ca…-artifacts-config-pvc ca…-artifacts-pvc
sync in ca…-ca-cpd-cm-… (…), writes: ca…-artifacts-pvc ca…-cm-data-pvc
backupPrehook done
```

The restore point in `ibm-cpd` must hold the `CAServiceInstance`, its 5 Deployments and its 4 PVCs;
the one in `db2u` must hold the Db2uCluster `cognos-cs`, its Formation, its 2 StatefulSets and its
5 PVCs.

## Blueprint actions

`cognos-instance-blueprint` ([blueprint.yaml](blueprint.yaml)), bound to the `CAServiceInstance`:

| Action | Phase | What it does |
|---|---|---|
| `backupPrehook` | `precheckAndSync` | Fails unless `caStatus` is `Completed` and every Deployment of the instance is ready. Lists the PVCs with `icpdsupport/serviceInstanceId=<id>` (the policy's selector), runs `sync` in every running pod that mounts one of them read-write, and warns if a PVC is selected but not flushed, or if nothing is selected |
| `restorePrehook` | `shutdownCognos` | Sets `spec.shutdown: "true"` and waits (600 s at most) until no pod of the instance is left. Runs only when the `CAServiceInstance` exists in the target namespace |
| `restorePosthook` | `startCognos` | Sets `spec.shutdown: "false"` and waits (1800 s at most) until `caStatus` is `Completed` and every Deployment is ready |

`db2u-maximo-blueprint` (reused, bound to every Db2uCluster): see its
[README](../../maximo-example/manage/db2u/README.md). In short, `backupPrehook` runs an online
`db2 backup … include logs` to `/mnt/backup/backup`, exports the encryption keystore next to it and
runs `sync`; `backupPosthook` checks the image and the keystore.

---

## Restore

The order matters: **Cognos must be stopped while its content store is restored**, and it must
start only when the content store is back. Content Manager keeps a connection and a cache, and it
must not see the database change under it.

### Step 1 — stop Cognos

```bash
CR=$(kubectl get caserviceinstance -n ibm-cpd -o jsonpath='{.items[0].metadata.name}')
kubectl patch caserviceinstance -n ibm-cpd "$CR" --type merge -p '{"spec":{"shutdown":"true"}}'
kubectl get pods -n ibm-cpd -l icpdsupport/serviceInstanceId=<id>   # wait until none is left
```

This is what `restorePrehook` does, but Kasten runs it only when it restores the instance, which is
the last step here.

### Step 2 — restore the content store

The Db2 restore is an in-place `db2 restore` from the image on the backup PVC; Kasten only brings the
backup PVC back.

```bash
# a. pause the Db2u operator and stop Db2
kubectl annotate db2ucluster -n db2u cognos-cs db2u.databases.ibm.com/maintenance-pause-reconcile=true --overwrite
kubectl scale sts -n db2u c-cognos-cs-db2u --replicas=0

# b. Kasten: restore ONLY the backup PVC, from the EXPORTED restore point
kubectl get restorepoint -n db2u
kubectl create -f - <<'EOF'
apiVersion: actions.kio.kasten.io/v1alpha1
kind: RestoreAction
metadata: {generateName: restore-cs-, namespace: db2u}
spec:
  subject: {apiVersion: apps.kio.kasten.io/v1alpha1, kind: RestorePoint, name: <EXPORTED RESTORE POINT>, namespace: db2u}
  targetNamespace: db2u
  filters: {includeResources: [{resource: persistentvolumeclaims, name: c-cognos-cs-backup}]}
EOF

# c. start Db2, give the files back to db2inst1 (an Azure Files restore leaves them to root)
kubectl scale sts -n db2u c-cognos-cs-db2u --replicas=1
kubectl wait -n db2u pod/c-cognos-cs-db2u-0 --for=condition=Ready --timeout=600s
kubectl exec -n db2u c-cognos-cs-db2u-0 -c db2u -- sudo -n chown -R db2inst1:db2iadm1 /mnt/backup
kubectl exec -n db2u c-cognos-cs-db2u-0 -c db2u -- su - db2inst1 -c \
  'mkdir -p /mnt/backup/archivelog /mnt/backup/restore-logs; ls /mnt/backup/backup'
# -> BLUDB.0.db2inst1.DBPART000.<TIMESTAMP>.001

# d. restore the image, then roll forward to the END OF THE BACKUP
kubectl exec -n db2u c-cognos-cs-db2u-0 -c db2u -- su - db2inst1 -c '
  db2 force applications all; db2 deactivate db bludb
  db2 restore db bludb from /mnt/backup/backup taken at <TIMESTAMP> \
     on /mnt/blumeta0/db2/databases dbpath on /mnt/blumeta0/db2/databases \
     logtarget /mnt/backup/restore-logs replace existing without prompting
  db2 "rollforward db bludb to end of backup and complete overflow log path (/mnt/backup/restore-logs) noretrieve"
  db2 activate db bludb'
# expect: Last committed transaction = <time of the backup>; DB20000I ... completed successfully

# e. give the database back to the operator
kubectl annotate db2ucluster -n db2u cognos-cs db2u.databases.ibm.com/maintenance-pause-reconcile-
```

> ⚠️ **`to end of backup … noretrieve`, not `to end of logs`.** The restore keeps the live active
> log volume. `to end of logs` replays it too, including everything done **after** the backup — the
> deletions you are trying to undo. In our first test it did exactly that: the restored content
> store was missing the same folders as before the restore. `to end of backup` stops at the end of
> the image, and `noretrieve` stops Db2 from fetching newer logs from the archive.

> **`restore-logs` must belong to `db2inst1`.** Create it with `su - db2inst1` after the `chown`, as
> above. A directory created as root makes the restore fail with `SQL2581N … Reason code "2"`, and
> the database is left unchanged.

### Step 3 — restore the Cognos instance and start it

Restore the instance from the **exported** restore point of `ibm-cpd`. Kasten runs
`restorePrehook` (Cognos is already stopped: nothing to do), replaces the four PVCs, puts back the CR
and the Deployments, then runs `restorePosthook`, which starts Cognos and waits until it is ready
(about 10 minutes):

```bash
kubectl get restorepoint -n ibm-cpd
kubectl create -f - <<'EOF'
apiVersion: actions.kio.kasten.io/v1alpha1
kind: RestoreAction
metadata: {generateName: restore-ca-, namespace: ibm-cpd}
spec:
  subject: {apiVersion: apps.kio.kasten.io/v1alpha1, kind: RestorePoint, name: <EXPORTED RESTORE POINT>, namespace: ibm-cpd}
  targetNamespace: ibm-cpd
  filters:
    includeResources:
      - {group: ca.cpd.ibm.com, resource: caserviceinstances}
      - {group: apps, resource: deployments, matchLabels: {icpdsupport/serviceInstanceId: "<id>"}}
      - {resource: persistentvolumeclaims, matchLabels: {icpdsupport/serviceInstanceId: "<id>"}}
EOF
```

**Always filter the restore of `ibm-cpd`.** The restore point holds only Cognos objects, but an
unfiltered restore also brings back the CRD and the storage classes it captured with them.

If only the content store was damaged and the instance volumes are fine, Step 3 can be replaced by
`kubectl patch caserviceinstance … '{"spec":{"shutdown":"false"}}'`. Restore `cm-data-pvc` anyway
if it may have changed since the backup: see
[What is protected](#what-is-protected-and-what-is-not).

### Step 4 — check

- Sign in to Cognos (`https://<cpd-route>/cognosanalytics/ibm-cpd/bi`) and open Team Content: the
  folders of the backup are there, the later ones are not.
- *Manage → Data server connections → MXDB → test the connection*. A sign-on that cannot be
  decrypted fails here: it means the content store and `cm-data-pvc` come from different backups.
- On the reporting pod, recreate the Manage project folder:
  `kubectl exec -n ibm-cpd deploy/ca<id>-ca-cpd-reporting -- mkdir -p /opt/ibm/cognos/analytics/projects`.

### Restore after losing a namespace

Not tested. What to expect:

- **`db2u` lost**: restore the whole content store (Db2uCluster, Formation, StatefulSets, PVCs) from
  the exported restore point into `db2u`, then follow Step 2 c–e. `restorePrehook` of the Cognos
  blueprint is not involved. Check with IBM's Db2u documentation that the operator accepts the
  restored objects; [maximo-example](../../maximo-example/manage/db2u/) has the same question for
  the Manage database.
- **`ibm-cpd` lost**: this is a CP4D platform loss. Restore CP4D first
  ([cp4d-example](../../cp4d-example/)); the Cognos instance needs its platform connection, the
  `ca<id>-cs-creds` secret and the CP4D service instance record, none of which is in this policy.

---

## Create the example data

The test data is the integration with Manage ([minimal-tutorial.md §4](minimal-tutorial.md#4-hands-on-connecting-manage-to-cognos))
plus one marker folder:

| Object | Created with | Why |
|---|---|---|
| Team Content folders `Maximo` and `kasten-test` | Cognos REST API, `POST /api/v1/content/team_folders/items` | content store rows |
| Data source `MXDB` with sign-on `MXDB` | `POST /api/v1/datasources` | a content store row **encrypted with the CM keys**: it proves that the content store and `cm-data-pvc` came back together |

The check after a restore: the folder list is `['Maximo', 'kasten-test']`, and listing the schemas
through the `MXDB` sign-on returns `MAXIMO`. To simulate data loss after the backup, delete
`kasten-test` and `MXDB`, and create a folder `after-backup`: a good restore brings the first two
back and removes the third.

---

## Validation

### 2026-12-15 — Kasten 9.0.12, CP4D 5.2.0, Cognos 28.0.0, ARO 4.21.22

**Step 3 (manual, no Kasten).** CSI snapshots of the 4 Cognos PVCs and the Db2 backup PVC, data
loss, restore of the PVCs from the snapshots, `db2 restore` with `to end of backup … noretrieve`.
Result: the folders and `MXDB` came back, and the `MXDB` sign-on decrypted and connected. The first
round used `to end of logs` and restored the deletions too (see the warning in Step 2).

**Step 5 (Kasten).**

| Check | Result |
|---|---|
| Backup (`RunAction` on the policy) | `Complete`; backups and exports of `ibm-cpd` and `db2u` `Complete` |
| Cognos `backupPrehook` | fingerprint `264bb7c1ea32`, 4 PVCs selected, `sync` in `artifacts` (3 PVCs) and `ca-cpd-cm` (2 PVCs), no warning |
| Db2 `backupPrehook` | image `20261215105513` on the backup PVC |
| Hook before snapshot | Db2 hook done 10:55:30, `db2u` snapshots 10:55:33. Cognos hook done 10:55:38, `ibm-cpd` snapshots 10:55:48 |
| Restore of the Db2 backup PVC from the **local** restore point | **failed**: see [Azure Files](#azure-files-why-the-export-is-mandatory) |
| Restore of the Db2 backup PVC from the **exported** restore point | `Complete`; `db2 restore` + `rollforward to end of backup`: last committed transaction 10:55:17, the time of the backup |
| Cognos after the content store restore | folders `['Maximo', 'kasten-test']`, no `after-backup`, `MXDB` sign-on works |
| Restore of the Cognos instance from the **exported** restore point, Cognos running before it | `Complete` in 13.5 minutes. `restorePrehook`: shutdown, 5 pods stopped in about 2 minutes. `restorePosthook`: `Cognos is running`, every Deployment ready |
| Cognos after the instance restore | folders `['Maximo', 'kasten-test']`, `MXDB` sign-on works (restored `cm-data-pvc` and restored content store match) |
| Deployments after the restore | all 5 still owned by the `CAServiceInstance` (the operator put the `ownerReference` back) |
| Backup after the restore | `Complete`; the Cognos hook flushed the same 2 pods, the Db2 hook wrote image `20261215115453`: Kasten still calls both blueprints |

> **One hook, shared volumes.** The `artifacts-pvc` is mounted by all five Deployments. In
> [datastage-example](../../datastage-example/README.md), a hook bound to one of several workloads
> that share a volume did not always run before that volume's snapshot. Here the hook is bound to
> the CR that owns all five Deployments, and the timestamps above show the hook finished before the
> snapshots, in the one backup we measured. The exposure is small anyway: the Cognos volumes change
> only when an administrator uploads a file, and the data that changes every day is in the content
> store, which has its own Db2 backup.

### Stop and start times

| Operation | Time |
|---|---|
| `shutdown: "true"`, until no pod is left | about 2 minutes |
| `shutdown: "false"`, until every Deployment is ready | 570 to 590 s |

### Why there is no deduplication measurement

The Cognos volumes hold about 250 MiB that barely change (the sample deployment archives make most
of it), and the content store image is a full `db2 backup … compress` image, the same design as
maximo-example. Step 6 of [AGENTS.md](../../AGENTS.md) was not run for this example.

---

## Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `backupPrehook` fails: `caStatus is '…', IBM requires 'Completed'` | the instance is starting, shut down or failed | wait, or fix the instance; IBM's own precheck refuses the same state |
| `backupPrehook` fails: `not every Deployment of the instance is ready` | the CR says `Completed` but a pod is still starting | wait 10 minutes and back up again |
| `WARNING: … is selected but no running pod mounts it read-write` | a PVC with the instance label that no writing pod uses | check that the PVC belongs to the instance; it is snapshotted without a flush |
| Restore of an `azurefile-csi-nfs` PVC stays `Running`, temporary PVC `k10restore-…` reports `The specified share does not exist` | restore from a **local** restore point; the share and its snapshot were deleted with the PVC | cancel the action (`CancelAction` in the application namespace); restore from the exported restore point |
| `SQL2581N … Reason code "2"` on `db2 restore` | `logtarget` directory not writable by `db2inst1` | create it as `db2inst1`, after the `chown` |
| The restored content store misses data that was there at backup time, or has the deletions | `rollforward … to end of logs` replayed the live logs | restore again with `to end of backup … noretrieve` |
| `MXDB` exists but its connection test fails after a restore | the content store and `cm-data-pvc` come from different backups | restore both from the same restore point pair |
| Manage cannot publish packages after a restore | the project folder on the reporting pod is gone | `mkdir -p /opt/ibm/cognos/analytics/projects` in the reporting container |
| Cognos API returns `401` or `403` | Cognos needs the CP4D session cookie and the XSRF header, not a Bearer token | see [minimal-tutorial.md §4.1](minimal-tutorial.md#41-talk-to-the-cognos-rest-api-through-cp4d) |

Logs: the hook output is in `kubectl logs -n kasten-io -l run=kanister-svc` (field `Pod_Out`); a
failed action's cause is in `kubectl get <action> -n <ns> -o jsonpath='{.status.error}'`.

## Remove everything

```bash
kubectl delete policy -n kasten-io cognos-maximo
kubectl delete blueprintbinding -n kasten-io cognos-instance-binding
kubectl delete blueprint -n kasten-io cognos-instance-blueprint
kubectl delete configmap -n kasten-io cognos-instance-scripts
# keep the Db2u blueprint and binding if maximo-example uses them

kubectl delete restorepointcontent -l k10.kasten.io/appNamespace=ibm-cpd
kubectl delete restorepointcontent -l k10.kasten.io/appNamespace=db2u
```

Deleting the Cognos instance and the content store is a CP4D operation (*Services → Instances →
Delete*, then `kubectl delete db2ucluster -n db2u cognos-cs`): see IBM's documentation. Do not run
the `restorepointcontent` commands if other policies protect `ibm-cpd` or `db2u`: they remove every
restore point of those namespaces.

---

## Initial prompt

> My colleague has installed Maximo with Cognos (hence including CP4D) on this cluster and asks me
> how we should back up Cognos. I'd like the approach of datastage or cp4ba: first what Cognos is
> and what it does in CP4D, then what it does with Maximo, a mini tutorial and finally a blueprint.
