# Cognos for Maximo — install note: the environment this blueprint was validated against

> ## ⚠️ This is not installation documentation — use IBM's
>
> **To install Maximo, Cloud Pak for Data or Cognos Analytics, follow IBM's documentation, not this
> file.**
>
> - MAS CLI: <https://ibm-mas.github.io/cli/>
> - Cognos Analytics on IBM Software Hub 5.2: <https://www.ibm.com/docs/en/SSNFH6_5.2.x/svc-cognos/ca-svc-install.html>
> - Cognos for Maximo Manage: <https://www.ibm.com/docs/en/masv-and-l/maximo-manage/cd?topic=integrating-installing-configuring-cognos-analytics-cloud-pak-data>
>
> The commands below are **a record of one install on one cluster on one date**. Storage classes,
> namespaces and sizes are specific to our test environment.
>
> ### So why keep the file?
>
> **Because the scope of the backup follows from what the install creates.** The install of the
> Cognos *service* creates almost nothing worth protecting. The instance, its content store and the
> Manage configuration are created by later steps, and each one lands in a different place. This
> file records those places.

---

## 1. The MAS CLI install — the part that installs Cognos

The whole suite (MAS core, Manage, Db2, MongoDB, CP4D and the Cognos service) was installed with one
`mas install` command, run from the MAS CLI container (`quay.io/ibmmas/cli`). Below are only the
flags that decide where Cognos goes. Credentials, the entitlement key, the license file and the
contact details are left out on purpose.

```bash
mas install \
  --mas-channel 9.2.x --mas-instance-id maxtrain --mas-workspace-id maxtrainws \
  --manage-channel 9.2.x --manage-components "base=latest,health=latest" \
  --db2-manage --db2-namespace db2u --db2-type db2wh \
  --cp4d-version "5.3.1" \
  --cp4d-install-cognos \
  --storage-class-rwo managed-csi --storage-class-rwx azurefile-csi-nfs \
  ...                       # other Manage, Db2, MongoDB and Grafana flags, credentials and license
```

> **Storage classes.** The command we were given names OpenShift Data Foundation classes
> (`ocs-storagecluster-ceph-rbd`, `ocs-storagecluster-cephfs`). On this ARO cluster the install used
> `managed-csi` (Azure Disk) and `azurefile-csi-nfs` (Azure Files NFS), as the PVCs show, so the
> block above shows those. Replace them
> with CSI storage classes that support snapshots on your cluster, with a `VolumeSnapshotClass`
> registered with Kasten (annotation `k10.kasten.io/is-snapshot-class: "true"`).

What `--cp4d-install-cognos` did, as recorded by the MAS install pipeline in
`mas-<instance>-pipelines`: a task named `<run>-cognos` ran the MAS DevOps task
`mas-devops-cp4d-service` with `cpd_service_name = ca`. It installed the **Cognos Analytics service**
(the CR `CAService ca-addon-cr`) into the CP4D instance namespace `ibm-cpd`. It did **not** create a
Cognos instance, and it did **not** configure Manage.

> **Version.** The command asked for `--cp4d-version 5.3.1`, but the cluster runs **CP4D 5.2.0**
> (`ibmcpd-cr` reports `5.2.0`, `ZenService` reports `6.2.0`), and the pipeline task received
> `cpd_product_version = 5.2.0`. Read the version from the cluster, not from the command.

### What the cluster held after `mas install`

| Namespace | What | Relevant to Cognos |
|---|---|---|
| `ibm-cpd` | CP4D control plane, Common Core Services, Watson Studio, the Cognos add-on | `CAService ca-addon-cr` (28.0.0), the pod `ibm-cognos-addon-sp-deployment`, two **empty** RWX PVCs (`cognos-service-provider-data-pvc`, `<uid>-addon-data-pvc`) |
| `ibm-cpd-operators` | CP4D operators | the Cognos operator |
| `db2u` | Db2u operator, Manage database (`Db2uCluster mas-maxtrain-maxtrainws-manage`, type `db2wh`) | **cannot** be the Cognos content store: IBM does not support Db2 Warehouse for it |
| `mas-maxtrain-manage` | Manage | Cognos system properties and the `MXCOGNOS` end point exist, **all empty** |

The add-on pod only creates instances: its two volumes stay empty until an instance is requested.

---

## 2. The steps after `mas install` — done for this example

These steps are not done by the MAS CLI. They follow IBM's documentation, using the API instead of
the web client so that they can be repeated.

### 2.1 A dedicated Db2 for the content store

The content store must be Db2 (not Db2 Warehouse), SQL Server or Oracle. We used the Db2u operator
already in `db2u`, with a second, small `Db2uCluster` of type `db2oltp`:
[manifests/db2-cognos-cs.yaml](manifests/db2-cognos-cs.yaml).

> ⚠️ **Do not set `LOGARCHMETH1` in the `Db2uCluster` you create.** We did, pointing it at
> `/mnt/backup/archivelog/`, as the Manage Db2 blueprint asks. The first start failed with
> `SQL5099N The value "/mnt/backup/archivelog/" indicated by the database configuration parameter
> "LOGARCHMETH1" is not valid, reason code "2"`: the directory does not exist yet on a new backup
> volume. The database was left half-created (`SQL0290N Table space access is not allowed`) and we
> had to delete it. Create the cluster without it, then enable archive logging (§2.2).

### 2.2 Archive logging, for the online backup

The blueprint takes an **online** Db2 backup, which Db2 refuses with circular logging. Once the
cluster is `Ready`:

```bash
kubectl exec -n db2u c-cognos-cs-db2u-0 -c db2u -- su - db2inst1 -c "mkdir -p /mnt/backup/archivelog"
kubectl patch db2ucluster cognos-cs -n db2u --type=merge \
  -p '{"spec":{"environment":{"database":{"dbConfig":{"LOGARCHMETH1":"DISK:/mnt/backup/archivelog/"}}}}}'
# after about a minute:
kubectl exec -n db2u c-cognos-cs-db2u-0 -c db2u -- su - db2inst1 -c \
  "db2 get db cfg for BLUDB | grep -iE 'LOGARCHMETH1|Backup pending'"
```

On Db2 `12.1.4.0` the operator applied the value from the CR within a minute, and the database did
not go into *backup pending*.

### 2.3 The content store objects

IBM's DDL for a Db2 content store, run as `db2inst1` after `db2 connect to BLUDB`
(from the [content store page](https://www.ibm.com/docs/en/SSNFH6_5.2.x/svc-cognos/ca-content-store.html)):

```bash
db2 UPDATE DATABASE CONFIGURATION USING APPLHEAPSZ 1024 DEFERRED
db2 UPDATE DATABASE CONFIGURATION USING LOCKTIMEOUT 240 DEFERRED
db2 CREATE BUFFERPOOL CMDB_08KBP IMMEDIATE SIZE 1000 PAGESIZE 8K
db2 CREATE BUFFERPOOL CMDB_32KBP IMMEDIATE SIZE 1000 PAGESIZE 32K
db2 CREATE SYSTEM TEMPORARY TABLESPACE TSN_SYS_CMDB IN DATABASE PARTITION GROUP IBMTEMPGROUP PAGESIZE 32K BUFFERPOOL CMDB_32KBP
db2 CREATE USER TEMPORARY TABLESPACE TSN_USR_CMDB IN DATABASE PARTITION GROUP IBMDEFAULTGROUP PAGESIZE 8K BUFFERPOOL CMDB_08KBP
db2 CREATE REGULAR TABLESPACE TSN_REG_CMDB IN DATABASE PARTITION GROUP IBMDEFAULTGROUP PAGESIZE 8K BUFFERPOOL CMDB_08KBP
db2 CREATE SCHEMA db2COGNOS AUTHORIZATION db2inst1
db2 ALTER BUFFERPOOL ibmdefaultbp size 49800
```

> **The schema the tables land in.** Cognos created its 121 `CM*` tables in the schema of the
> connecting user, `DB2INST1`, not in `db2COGNOS`. The `db2COGNOS` schema stays empty. This matters
> only if you check the content store with SQL: look in `DB2INST1`.

### 2.4 The platform connection

Cognos finds its content store through a CP4D **platform connection**, referenced **by name** when
the instance is created. Created with the CP4D API in the *Platform assets catalog*:

| Property | Value |
|---|---|
| Name | `cognos-content-store` |
| Type | IBM Db2 (`datasource_type` `db2`) |
| Host / port / database | `c-cognos-cs-db2u-engn-svc.db2u.svc` / `50000` / `BLUDB` |
| User | `db2inst1` (password in the secret `c-cognos-cs-instancepassword`, namespace `db2u`) |
| Security mechanism | **Clear text** (`username_password_security: clear_text`), which IBM requires for the content store |

```bash
curl -k -X POST "https://${CPD_ROUTE}/v2/connections?catalog_id=${PLATFORM_CATALOG_ID}&test=true" \
  -H "Authorization: Bearer ${TOKEN}" -H 'Content-Type: application/json' -d @connection.json
```

The password is stored in the CP4D connection (in the CP4D metadata databases), and the add-on pod
copies it into the secret `ca<id>-cs-creds` in `ibm-cpd` when it creates the instance. See the
README for what this means for a restore.

### 2.5 The Cognos instance

Created with the Zen API and IBM's documented payload
([manifests/ca-instance-payload.json](manifests/ca-instance-payload.json)): plan `fixedminimum`, the
content store connection also used as the audit database.

```bash
curl -k -X POST "https://${CPD_ROUTE}/zen-data/v3/service_instances" \
  -H "Authorization: Bearer ${TOKEN}" -H 'Content-Type: application/json' \
  -d @manifests/ca-instance-payload.json
# {"id":"<zen instance id>"}   HTTP 202
```

The add-on pod turns the request into a `CAServiceInstance` named `ca<zen instance id>-cr` in
`ibm-cpd`, and the Cognos operator starts the instance pods.
