# Cognos for Maximo in one sitting — enough to design a backup for it

> ## ⚠️ This is not Cognos documentation — use IBM's
>
> **To learn or use Cognos Analytics, go to IBM's documentation, not this file.**
>
> - Cognos Analytics on IBM Software Hub 5.2: <https://www.ibm.com/docs/en/SSNFH6_5.2.x/svc-cognos/ca-instance.html>
> - Cognos for Maximo Manage: <https://www.ibm.com/docs/en/masv-and-l/maximo-manage/cd?topic=integrating-installing-configuring-cognos-analytics-cloud-pak-data>
>
> This is the crash course written *while developing this blueprint*, by someone who did not know
> Cognos and had to protect it. It covers what a backup designer needs: what Cognos stores, and
> where. Everything here was observed on CP4D 5.2.0, Cognos Analytics service 28.0.0 and Manage 9.2,
> on one cluster, in December 2026.

---

## 1. What Cognos Analytics is

Cognos Analytics is IBM's **business intelligence** (BI) product. People use it to build **reports**
(paginated, printable documents such as a list of overdue work orders), **dashboards** (interactive
pages of charts) and **data modules** (a business view of database tables: friendly names,
joins, calculations). Cognos does not hold the business data. It queries the databases where the
data lives and renders the result.

Four words appear everywhere:

| Term | What it is |
|---|---|
| **Content store** | A relational database that holds **everything Cognos knows**: reports, dashboards, packages, folders, schedules, saved outputs, data source definitions and their sign-ons, security settings. Losing it means losing Cognos, even if every pod is fine |
| **Content Manager** (CM) | The Cognos service that reads and writes the content store. It also keeps the **encryption keys** that protect the secrets stored in the content store, such as database passwords in sign-ons |
| **Data server connection** (data source) | How Cognos reaches a business database: a JDBC URL plus a **sign-on** (user and password, encrypted with the CM keys) |
| **Package** | A published, read-only metadata model that reports are written against. Manage publishes its object structures to Cognos as packages |

## 2. How Cognos fits into Cloud Pak for Data

On CP4D (IBM Software Hub) Cognos is a **service**, installed in two steps:

```
  cpd-cli / mas install            CP4D web client or Zen API            Cognos operator
 ┌────────────────────────┐      ┌──────────────────────────────┐      ┌──────────────────────────────┐
 │ CAService ca-addon-cr  │ ───▶ │ "New instance" request with  │ ───▶ │ CAServiceInstance ca<id>-cr  │
 │ + add-on pod           │      │ a content store connection   │      │ 5 Deployments, 4 PVCs        │
 └────────────────────────┘      └──────────────────────────────┘      └──────────────────────────────┘
      the service                     the instance request                  the instance
```

1. **The service** (`CAService ca-addon-cr`): installs the Cognos operator and an add-on pod. It
   runs no Cognos and stores nothing.
2. **An instance**: created from the CP4D web client (*Services → Instances → New instance*) or the
   Zen API. You must give it a **content store**: a CP4D *platform connection* to a database that
   already exists. IBM supports Db2, SQL Server and Oracle, and says plainly that *"IBM Db2
   Warehouse database is not a supported data source"*. The add-on pod turns the request into a
   `CAServiceInstance` CR, and the operator starts the instance.

Users sign in to Cognos with their CP4D identity: Cognos trusts CP4D through OIDC, in a Cognos
namespace called `jwt`. A user needs a role on the instance (*Analytics Administrators*, *Analytics
Users*, *Analytics Explorers*, *Analytics Viewer*) to use it.

### What one instance runs — measured

| Deployment | Mounts | Writes |
|---|---|---|
| `ca<id>-artifacts` | `artifacts-pvc`, `artifacts-config-pvc`, `artifacts-config-data-pvc` (all RWX) | **yes**: JDBC drivers, fonts, images, CSS, deployment archives that an administrator uploads |
| `ca<id>-ca-cpd-cm` (Content Manager) | `artifacts-pvc` at `/data/deployment` (rw) and read-only paths; `cm-data-pvc` (RWO, 1 Gi) at `/opt/ibm/cognos/cmcerts` | **yes**: deployment archives; the CM keystores `csk/CSKKeystore` and `certs/CAMKeystore` |
| `ca<id>-ca-cpd-reporting` | `artifacts-pvc`, read-only | no |
| `ca<id>-ca-cpd-rest` | `artifacts-pvc`, read-only | no |
| `ca<id>-ca-cpd-smarts` | `artifacts-pvc`, read-only | no |

Every Deployment is **owned by the `CAServiceInstance`**, and every PVC, Deployment and pod carries
the label `icpdsupport/serviceInstanceId=<id>`. The smallest plan (`fixedminimum`) reserved
4.2 CPU and 40 GiB of memory on our cluster. A start after a shutdown took 570 to 590 seconds
until every Deployment was ready.

Two details matter for a restore:

- The CR reports `caStatus: Completed` **minutes before** the pods are ready. Do not take
  `Completed` alone as "Cognos is up": also check that every Deployment is ready.
- `spec.shutdown: "true"` on the `CAServiceInstance` stops the instance: the operator scales every
  Deployment to 0 and reports `caStatus: shutdown`. `"false"` starts it again.

## 3. What Cognos does for Maximo

From Manage 8.6, Manage can use a Cognos instance on CP4D for reporting. The integration:

- **copies Manage security groups to Cognos** (users in the `COGNOSUSERS` security group, through the
  cron task `CognosUserSyncCronTask`), so that a Manage user can open Cognos;
- **publishes Manage object structures as Cognos packages**, into a Team Content folder, so that
  reports can be written against Manage data;
- **reads the Manage database** through a Cognos data source (by convention `MXDB`) to run those
  reports.

```
          Maximo Manage                                    Cognos instance (ibm-cpd)
 ┌────────────────────────────────┐   publish packages   ┌────────────────────────────┐
 │ system properties              │ ───────────────────▶ │ Team Content / Maximo      │
 │   mxe.report.cognos.*          │   sync users/groups  │ users and groups (jwt)     │
 │ end point MXCOGNOS             │ ───────────────────▶ │                            │
 │ security group COGNOSUSERS     │                      │ data source MXDB ──────┐   │
 └───────────────┬────────────────┘                      └────────────────────────┼───┘
                 │ JDBC                                                           │ JDBC
                 ▼                                                                ▼
        Manage Db2 (db2u, BLUDB, schema MAXIMO)  ◀────────────────────────────────┘
                                                   Content store Db2 (db2u, cognos-cs)
                                                   ◀── Content Manager
```

**All the Manage side of the integration is stored in the Manage database**: the system
properties (`MAXPROPVALUE`), the end point (`MAXENDPOINTDTL`), the security group and the cron task.
They are protected by the Manage Db2 backup of [maximo-example](../../maximo-example/manage/db2u/),
not by this blueprint.

What the MAS install had prepared, before anyone configured anything (read from the Manage
database):

| Object | State after `mas install` |
|---|---|
| The `mxe.report.cognos.*` system properties listed by IBM | present, **empty** |
| End point `MXCOGNOS` (handler `COGNOS`) | present, eight properties **empty**, `MULTISERVER_ENABLED = 0` |
| Security group `COGNOSUSERS` | present |
| Cron task `CognosUserSyncCronTask` | present, **inactive** |

## 4. Hands-on: connecting Manage to Cognos

The full install record is in [install-note.md](install-note.md). Here are the steps that connect
the two, in the order IBM gives them. We used the APIs; the IBM pages describe the same steps in the
web clients.

### 4.1 Talk to the Cognos REST API through CP4D

Cognos signs users in through CP4D, so its API needs a CP4D session, not a Bearer header:

```bash
CPD=https://<cpd-route>
TOKEN=$(curl -sk -X POST $CPD/icp4d-api/v1/authorize -H 'Content-Type: application/json' \
  -d '{"username":"admin","password":"<admin password>"}' | jq -r .token)
B=$CPD/cognosanalytics/ibm-cpd                  # ibm-cpd: the namespace of the instance
curl -sk "$B/bi/v1/login" -c cookies -b "ibm-private-cloud-session=$TOKEN" -o /dev/null
XSRF=$(awk '$6=="XSRF-TOKEN"{print $7}' cookies)
curl -sk "$B/api/v1/content" -b cookies -b "ibm-private-cloud-session=$TOKEN" -H "X-XSRF-Token: $XSRF"
```

The login returns a Cognos passport (`cam_passport`) and an `XSRF-TOKEN` cookie. Every later call
sends both, and the XSRF token again as a header; without it Cognos answers `403`.

### 4.2 On the Cognos side

| Step | How we did it |
|---|---|
| A CP4D user that Manage publishes with, role *User* and *Administrator* | `POST /usermgmt/v1/user`, user `cognospub` (IBM's documented call) |
| Give it the *Analytics Administrators* role on the instance | `POST /zen-data/v2/serviceInstance/users` with `"role": "Analytics Administrators"` |
| A Team Content folder for the packages | `POST /api/v1/content/team_folders/items`, folder `Maximo` |
| The data source `MXDB` to the Manage database, with a sign-on of the same name | `POST /api/v1/datasources`, JDBC URL `jdbc:db2://c-mas-<inst>-<ws>-manage-db2u-engn-svc.db2u.svc:50000/BLUDB`, user and password from the secret `jdbc-mas-<inst>-<ws>-manage-credentials` in `mas-<inst>-core` |
| A project folder on the reporting pod | `mkdir -p /opt/ibm/cognos/analytics/projects` in the `ca-cpd-reporting` container |

Check that the data source works by listing the schemas through its sign-on: `MAXIMO` must be in the
list. This is also how [README.md](README.md) checks a restore.

> **The project folder is not on a volume.** `/opt/ibm/cognos/analytics` is in the container's own
> file system, so the folder IBM asks you to create disappears whenever the reporting pod restarts,
> including after every restore. Create it again before you publish packages.

> **We used the plain-text port 50000 of the Manage database**, to avoid importing the Db2
> certificate into Cognos. Use the TLS port in production.

### 4.3 On the Manage side

| Step | How |
|---|---|
| End point `MXCOGNOS` | *Integration → End Points*. Values we used: `AUTHENTICATION_METHOD=CPD`, `CONTENT_STORE_PACKAGE_LOCATION=Maximo`, `DATA_SOURCE_NAME=MXDB`, `MULTISERVER_ENABLED=0`, `NAMESPACE_ID=jwt`, `USERNAME=cognospub`, `PASSWORD=<its password>`, `PROJECT_BASE_DIR=/opt/ibm/cognos/analytics/projects`, `URL=https://<cpd-route>/cognosanalytics/ibm-cpd/bi` |
| System properties | *System Configuration → Platform Configuration → System Properties*, then *Live Refresh*: `mxe.report.cognos.serverURL` (the same URL), `cpdnamespace=ibm-cpd`, `content.store.package.location=Maximo`, `datasource=MXDB`, `db.schemaName=MAXIMO`, `db.type=DB2`, `namespace=jwt` |
| User synchronisation | add users to the `COGNOSUSERS` security group; activate `CognosUserSyncCronTask` |
| Publish | publish an object structure to Cognos from Manage |

We set the end point through the Manage REST API (object structure `MXAPIENDPOINT`, signed in as the
MAS superuser through `https://auth.<mas-domain>/js/j_security_check`). Two observations:

- Written through the API, the end point password is stored encrypted in `MAXENDPOINTDTL.PASSWORD`
  **and in clear text in `MAXENDPOINTDTL.VALUE`**. Set it in the End Points application instead.
- The superuser maps to the Manage user `MXINTADM`, which may read but not save system properties:
  `MXAPIPROP` answers `BMXAA0024E - The action SAVE is not allowed on object MXAPIPROP`, `MXPROP`
  answers `BMXAA9301E ... not authorized for Object Structure MXPROP`. The system properties, the
  user synchronisation and the publishing are therefore **not done** in this test: they need a Manage
  administrator in the web client. None of them changes the backup design, because all of them are
  stored in the Manage database (§3).

## 5. Where everything is stored — the table the backup is designed from

| What | Where | Protected by |
|---|---|---|
| Reports, dashboards, packages, folders, schedules, data sources and their sign-ons | **Content store** Db2 `cognos-cs` (namespace `db2u`), schema `DB2INST1`, tables `CM*` | Db2u blueprint (online `db2 backup` to the `c-cognos-cs-backup` PVC) + this example's policy |
| Keys that decrypt the sign-ons and other secrets in the content store | `cm-data-pvc` (`/opt/ibm/cognos/cmcerts`) | this blueprint (snapshot, flushed by `backupPrehook`) |
| JDBC drivers, fonts, images, CSS, deployment archives | `artifacts-pvc` and the two `artifacts-config*` PVCs | this blueprint |
| The instance definition, content store host/port, plan size | `CAServiceInstance ca<id>-cr` | this example's policy (as a resource) |
| Content store user and password | Secret `ca<id>-cs-creds` (created by the add-on pod) and the CP4D platform connection | **not** in the policy: the instance already has them, see README |
| Manage side: system properties, `MXCOGNOS`, `COGNOSUSERS`, cron task | Manage Db2 (`MAXIMO` schema) | [maximo-example](../../maximo-example/manage/db2u/) |
| The publishing user `cognospub` and its role on the instance | CP4D user management (CP4D metadata databases) | CP4D platform backup, not this example |
| The project folder on the reporting pod | container file system | nothing: recreate it |

The rule that comes out of this table, and that the restore test confirmed: **the content store and
`cm-data-pvc` belong together**. The sign-on of `MXDB` is stored in the content store, encrypted
with keys that live on `cm-data-pvc`. A content store restored next to other keys cannot decrypt it.
