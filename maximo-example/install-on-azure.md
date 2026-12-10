# Install a Maximo test environment on a single-node OpenShift on Azure

This guide builds a small Maximo environment to test the Kasten backup of Maximo and the
[full DR](./full-dr/full-dr.md) procedure: one single-node OpenShift cluster (SNO) on Azure, LVM
Storage (TopoLVM) for the volumes, MAS Core and Manage with DB2u, and Kasten that exports to Azure
Blob storage.

> **This is a test environment, not a production design.** A single node has no high
> availability. Use it to validate the backup and the DR procedure quickly, then apply them to
> your own deployment.

> ⚠️ **Status:** steps 1 to 6 (install and backup) were run in December 2026. The restore on a
> new cluster ([full DR](./full-dr/full-dr.md)) is not yet tested with this environment.

## Why a single node with LVM Storage

Partners often use this setup to test Maximo quickly. The storage choice is the important part:

| Storage class | Problem for this test |
|---|---|
| Azure Files over NFS | No CSI snapshots, so Kasten cannot snapshot the volumes |
| Azure Files over SMB | Snapshots work, but SMB is not fully POSIX compliant, and the Maximo install fails on it |
| Azure Disk (`managed-csi`) | Snapshots work, but RWO only |
| **LVM Storage (TopoLVM)** on a data disk attached to the node | **Snapshots work**, and the volumes are local to the node |

LVM Storage only provides RWO volumes. On a single node this is usually enough: every pod runs on
the same node, and several pods on one node can mount the same RWO volume. A PVC that explicitly
requests `ReadWriteMany` is not provisioned by LVM Storage: it stays `Pending` with
`unsupported access mode: MULTI_NODE_MULTI_WRITER`. The MAS CLI detects a single-node cluster and
requests RWO for every volume, see [step 5](#5-install-mas-core-and-manage-with-db2u-and-attachments).

## Versions

| Component | Version |
|---|---|
| OpenShift | `4.20.49` |
| Azure VM | one `Standard_D32s_v5` (32 vCPU, 128 GiB), region `westeurope` |
| Disks | OS disk 1024 GiB Premium SSD, data disk 1024 GiB Premium SSD for LVM Storage |
| LVM Storage | `lvms-operator.v4.20.3` (channel `stable-4.20`) |
| Kasten | `9.0.12` (Helm chart `kasten/k10`) |
| MAS CLI | `v23.21.0` (`quay.io/ibmmas/cli:latest`), catalog `v9-261105-amd64` |
| MAS Core / Manage | channel `9.1.x`: MAS `9.1.29`, Manage `9.1.27` |
| Db2u | channel `v120105.0`: Db2 `12.1.5.0` |
| MongoDB (installed by the MAS CLI) | `8.0.32`, one replica |

Choose the OpenShift version from the MAS catalog, not from the installer you have. The catalog
`v9-261105` supports OpenShift `4.18` to `4.22`. To see the list for the catalog you will install:

```bash
docker run --rm --entrypoint bash quay.io/ibmmas/cli:latest -c \
  'grep -A8 ocp_compatibility /opt/app-root/lib/python3.12/site-packages/mas/devops/data/catalogs/v9-261105-amd64.yaml'
```

An old installer can also fail on Azure for another reason: the `4.16.0` installer failed during
`create cluster` with `Parameter 'galleryImageVersion.properties.storageProfile.osDiskImage.source.id'
is not allowed`, because the Azure API no longer accepts the request it sends. `4.20.49` works.

## Prerequisites

| What | Where it comes from |
|---|---|
| Azure service principal with the roles **Contributor** and **User Access Administrator** on the subscription | Saved in `~/.azure/osServicePrincipal.json`, which `openshift-install` reads. Check that its secret has not expired: an expired secret fails with `AADSTS7000222` |
| A public Azure DNS zone, delegated from its parent domain | `baseDomain` in the install config |
| Red Hat pull secret | https://console.redhat.com/openshift/install/pull-secret |
| IBM entitlement key | IBM Container Library (https://myibm.ibm.com/products-services/containerlibrary). It lets the cluster pull the Maximo images from `cp.icr.io` |
| MAS license file `license.dat` | IBM License Key Center, see below. It is **not** the entitlement key |
| vCPU quota | 32 vCPU in the `standardDSv5Family` of the region |

**Check the DNS delegation before you start.** The Azure zone must be reachable from the
internet, not only exist in Azure. Ask a name server of the **parent** zone directly:

```bash
ZONE=<your Azure DNS zone>                       # for example cluster.example.com
PARENT_NS=$(dig +short NS "${ZONE#*.}" | head -1)
dig +norec NS "$ZONE" @"$PARENT_NS"              # must list the ns*.azure-dns.* servers
```

If the answer is `NXDOMAIN`, the parent zone has no NS records for your zone. The installer then
creates the cluster and its DNS records in Azure, but nobody can resolve
`api.<cluster>.<zone>`, and `create cluster` fails after about 20 minutes with
`lookup api.<cluster>.<zone>: no such host`. Add the NS records in the parent zone. If the cluster
was already created, you do not need to start again: once the name resolves, run
`openshift-install wait-for bootstrap-complete`, `openshift-install destroy bootstrap` and
`openshift-install wait-for install-complete` with the same `--dir`.

Keep every secret file in a working folder that git ignores. In this repository,
`maximo-example/install-maximo-sno/` is ignored for this purpose.

### Get the MAS license file

1. Open the **IBM Support - Licensing** page (search for "IBM License Key Center") and click
   **Log in to the License Key Center**.
2. **Get Keys**, then choose **IBM Maximo Application Suite AppPoints**.
3. Host ID type **Ethernet Address**, with any 12 hexadecimal characters as the host ID, and any
   host name. The host ID becomes the license ID of the Suite License Service (SLS).
4. Generate the key and download `license.dat`.

The host ID is not tied to a real machine, so the same file serves the source cluster and the DR
cluster. Check what the file contains:

```bash
grep -E "^(SERVER|INCREMENT AppPoints)" license.dat
# SERVER <hostname> <host ID> 27000
# INCREMENT AppPoints ibmratl 1.0 <expiry date> <number of AppPoints>
```

## 1. Prepare the export target

Kasten exports the restore points to Azure Blob storage. The storage account must be **outside the
cluster resource group**: `openshift-install destroy cluster` deletes that group, and the DR test
needs the exports after the cluster is gone.

```bash
RG=mas-sno-backup-rg
SA=<storage account name, unique in Azure>
az group create -n $RG -l westeurope
az storage account create -n $SA -g $RG -l westeurope --sku Standard_LRS --kind StorageV2 \
  --min-tls-version TLS1_2 --allow-blob-public-access false
KEY=$(az storage account keys list -n $SA -g $RG --query "[0].value" -o tsv)
az storage container create -n kasten-maximo --account-name $SA --account-key "$KEY"
```

## 2. Create the single-node cluster

Download the installer and the client of the version you chose:

```bash
mkdir -p bin && cd bin
curl -sSLO https://mirror.openshift.com/pub/openshift-v4/clients/ocp/stable-4.20/openshift-install-mac-arm64.tar.gz
curl -sSLO https://mirror.openshift.com/pub/openshift-v4/clients/ocp/stable-4.20/openshift-client-mac-arm64.tar.gz
tar xzf openshift-install-mac-arm64.tar.gz openshift-install
tar xzf openshift-client-mac-arm64.tar.gz oc
cd ..
```

(Replace `mac-arm64` with `linux` or `mac` for another workstation.)

Write `install-config.yaml`. One control plane node and zero workers makes a single-node cluster:

```yaml
apiVersion: v1
baseDomain: <your Azure DNS zone>
metadata:
  name: mas-sno
controlPlane:
  name: master
  replicas: 1
  platform:
    azure:
      type: Standard_D32s_v5
      osDisk:
        diskSizeGB: 1024
        diskType: Premium_LRS
compute:
- name: worker
  replicas: 0
  platform: {}
networking:
  networkType: OVNKubernetes
  clusterNetwork:
  - cidr: 10.128.0.0/14
    hostPrefix: 23
  machineNetwork:
  - cidr: 10.0.0.0/16
  serviceNetwork:
  - 172.30.0.0/16
platform:
  azure:
    baseDomainResourceGroupName: <resource group of the DNS zone>
    cloudName: AzurePublicCloud
    outboundType: Loadbalancer
    region: westeurope
publish: External
pullSecret: '<Red Hat pull secret, one line>'
sshKey: '<your public SSH key>'
```

Keep `diskSizeGB: 1024`, the default for control plane nodes on Azure. On Azure, the speed of a
Premium disk depends on its size: 256 GiB (P15) gives 1100 IOPS, 1024 GiB (P30) gives 5000 IOPS.
etcd writes to this disk, and on a single node every operator starts on it at the same time. In a
first attempt with 256 GiB, etcd failed on the node after the bootstrap (`[-]etcd failed` in
`/readyz?verbose`), and the install never completed. The disk size is the likely cause, but it was
not confirmed.

`openshift-install` consumes the file, so keep a copy, then create the cluster (about 45 to 60
minutes):

```bash
mkdir install && cp install-config.yaml install/
./bin/openshift-install create cluster --dir install
```

Keep the `install` folder: it holds the `kubeconfig`, the `kubeadmin` password, and the metadata
that `destroy cluster` needs.

## 3. Add a data disk and install LVM Storage

Attach a new Premium SSD to the node. Use the cluster resource group, so that `destroy cluster`
deletes the disk with the cluster:

```bash
export KUBECONFIG=$PWD/install/auth/kubeconfig
RG=$(az group list --query "[?starts_with(name,'mas-sno-')&&name!='mas-sno-backup-rg'].name" -o tsv)
VM=$(az vm list -g $RG --query "[0].name" -o tsv)
az vm disk attach -g $RG --vm-name $VM --name $VM-lvms-data --new --size-gb 1024 --sku Premium_LRS --lun 0
```

On Azure, a data disk at LUN 0 has the stable path `/dev/disk/azure/scsi1/lun0` on the node. Use
this path rather than `/dev/sdb`, which can change after a reboot:

```bash
oc debug node/$(oc get node -o name | cut -d/ -f2) -q -- chroot /host ls -l /dev/disk/azure/scsi1/
# lun0 -> ../../../sdb
```

Install the LVM Storage operator:

```bash
cat <<EOF | oc apply -f -
apiVersion: v1
kind: Namespace
metadata:
  name: openshift-storage
  labels:
    openshift.io/cluster-monitoring: "true"
---
apiVersion: operators.coreos.com/v1
kind: OperatorGroup
metadata:
  name: openshift-storage
  namespace: openshift-storage
spec:
  targetNamespaces:
  - openshift-storage
---
apiVersion: operators.coreos.com/v1alpha1
kind: Subscription
metadata:
  name: lvms-operator
  namespace: openshift-storage
spec:
  channel: stable-4.20
  name: lvms-operator
  source: redhat-operators
  sourceNamespace: openshift-marketplace
  installPlanApproval: Automatic
EOF
oc get csv -n openshift-storage    # wait for PHASE Succeeded
```

Create the volume group on the data disk. The thin pool is needed for snapshots:

```bash
cat <<EOF | oc apply -f -
apiVersion: lvm.topolvm.io/v1alpha1
kind: LVMCluster
metadata:
  name: lvmcluster
  namespace: openshift-storage
spec:
  storage:
    deviceClasses:
    - name: vg1
      default: true
      fstype: xfs
      deviceSelector:
        paths:
        - /dev/disk/azure/scsi1/lun0
      thinPoolConfig:
        name: thin-pool-1
        sizePercent: 90
        overprovisionRatio: 10
EOF
oc get lvmcluster -n openshift-storage    # wait for STATUS Ready
```

The operator creates the storage class `lvms-vg1` and the VolumeSnapshotClass `lvms-vg1`. Make the
storage class the default, and mark the snapshot class for Kasten:

```bash
oc annotate sc managed-csi storageclass.kubernetes.io/is-default-class=false --overwrite
oc annotate sc lvms-vg1 storageclass.kubernetes.io/is-default-class=true --overwrite
oc annotate volumesnapshotclass lvms-vg1 k10.kasten.io/is-snapshot-class=true --overwrite
```

Tested: a file written on an RWO volume of `lvms-vg1` was found on a new volume created from its
snapshot. An RWX volume stayed `Pending`, as expected.

## 4. Install Kasten and the Azure Blob location profile

On OpenShift, Kasten needs its SecurityContextConstraints and a route. Token authentication is the
simplest way to log in to the dashboard on a test cluster:

```bash
cat > k10-values.yaml <<EOF
scc:
  create: true
route:
  enabled: true
  tls:
    enabled: true
auth:
  tokenAuth:
    enabled: true
EOF
helm repo add kasten https://charts.kasten.io/ && helm repo update kasten
helm install k10 kasten/k10 -n kasten-io --create-namespace --version 9.0.12 -f k10-values.yaml
oc get pods -n kasten-io    # wait until all pods are Running
oc get route -n kasten-io   # the dashboard is https://<host>/k10/
```

To log in to the dashboard, create a service account and a token for it. On this throwaway test
cluster the account gets `cluster-admin`; on a real cluster, bind the Kasten roles instead (see
https://docs.kasten.io/latest/access/rbac):

```bash
oc create sa k10-dashboard -n kasten-io
oc create clusterrolebinding k10-dashboard-cluster-admin --clusterrole=cluster-admin \
  --serviceaccount=kasten-io:k10-dashboard
oc create token k10-dashboard -n kasten-io --duration=24h
```

Create the location profile on the storage account of [step 1](#1-prepare-the-export-target):

```bash
KEY=$(az storage account keys list -n $SA -g mas-sno-backup-rg --query "[0].value" -o tsv)
oc create secret generic k10-azure-blob -n kasten-io --type secrets.kanister.io/azure \
  --from-literal=azure_storage_account_id=$SA \
  --from-literal=azure_storage_key="$KEY" \
  --from-literal=azure_storage_environment=AzurePublicCloud
cat <<EOF | oc apply -f -
apiVersion: config.kio.kasten.io/v1alpha1
kind: Profile
metadata:
  name: azure-blob
  namespace: kasten-io
spec:
  type: Location
  locationSpec:
    type: ObjectStore
    objectStore:
      objectStoreType: AZ
      name: kasten-maximo
      region: westeurope
    credential:
      secretType: AzStorageAccount
      secret:
        apiVersion: v1
        kind: Secret
        name: k10-azure-blob
        namespace: kasten-io
EOF
oc get profile azure-blob -n kasten-io -o jsonpath='{.status.validation}'   # Success
```

## 5. Install MAS Core and Manage with DB2u and attachments

The MAS CLI runs in a container. It reads the cluster's kubeconfig and the license file from a
folder mounted at `/mnt/work`:

```bash
cd <working folder>                 # holds license.dat and the install folder
cp install/auth/kubeconfig kubeconfig-mas && chmod 644 kubeconfig-mas
export IBM_ENTITLEMENT_KEY=<IBM entitlement key>
docker run --rm -v $PWD:/mnt/work -e KUBECONFIG=/mnt/work/kubeconfig-mas -e TERM=xterm \
  quay.io/ibmmas/cli:latest mas install \
  --mas-catalog-version v9-261105-amd64 --mas-channel 9.1.x \
  --mas-instance-id instance1 --mas-workspace-id workspace1 --mas-workspace-name workspace1 \
  --ibm-entitlement-key "$IBM_ENTITLEMENT_KEY" --license-file /mnt/work/license.dat \
  --storage-class-rwo lvms-vg1 --storage-class-rwx lvms-vg1 --storage-pipeline lvms-vg1 \
  --storage-accessmode ReadWriteOnce \
  --contact-email <email> --contact-firstname <first name> --contact-lastname <last name> \
  --manage-channel 9.1.x --manage-components base=latest --manage-jdbc workspace-application \
  --db2-manage --db2-data-storage 50Gi --db2-backup-storage 50Gi \
  --manage-server-bundle-size dev --manage-persistent-volumes \
  --manage-attachments-provider filestorage --manage-attachments-mode cr \
  --non-prod --accept-license --no-confirm
```

The CLI accepts the command without the next two options, but the install is then not usable for
this test:

| Option | Without it |
|---|---|
| `--manage-components base=latest` | Only **Manage Foundation** is installed: no Assets application, nothing to put test data in |
| `--manage-jdbc workspace-application` | The workspace is bound to `jdbc: system`, but the pipeline creates only the workspace database configuration. The workspace fails on every attempt with `AIUI1001E: The requested resource could not be found: jdbccfg/instance1-jdbc-system` |

`--manage-persistent-volumes` with `--manage-attachments-provider filestorage` creates the PVC
`instance1-workspace1-doclinks`, mounted at `/DOCLINKS`, for the attachments. Kasten backs it up
with the `mas-instance1-manage` namespace.

The command starts a Tekton pipeline in `mas-instance1-pipelines` and returns. Follow it in the
console (**Pipelines → PipelineRuns**). The pipeline ends when it has applied the
`ManageWorkspace`. The Manage operator then builds the Manage images (OpenShift builds in
`mas-instance1-manage`), creates the Manage tables in Db2 and starts the server. Manage is ready
when the workspace is:

```bash
oc get manageworkspace instance1-workspace1 -n mas-instance1-manage \
  -o jsonpath='{.status.conditions[?(@.type=="Ready")].status}'     # True
```

In this test, the whole install took about 4 hours. The installed versions are in the
[versions](#versions) table: MAS `9.1.29`, Manage `9.1.27`, Db2 `12.1.5.0`, MongoDB `8.0.32` with
one replica.

**Log in.** The superuser is in the secret `instance1-credentials-superuser` of
`mas-instance1-core` (keys `username` and `password`). The administration page is
`https://admin.instance1.apps.<cluster domain>`. The superuser administers the **suite** (users,
licenses), but it is not a Manage user. To work in Manage, use the user **MAXADMIN**, which is in
the Manage security group `MAXADMIN`. As the superuser, open **Users → MAXADMIN → Identity &
authentication → Edit → Set password**. Then log in as MAXADMIN at
`https://home.instance1.apps.<cluster domain>`.

### 5.1 Give the MAXADMIN group its rights

After an install with no demo data, the `MAXADMIN` group could open (right `READ`) only 162 of the
518 Manage applications. The menu then shows almost nothing: no Organizations, no Chart of
Accounts. Give the group every right that exists, in Db2:

```bash
DB2POD=c-mas-instance1-workspace1-manage-db2u-0
cat > /tmp/maxadmin.sql <<'SQL'
connect to BLUDB;
insert into maximo.applicationauth (groupname, app, optionname, applicationauthid)
  select 'MAXADMIN', s.app, s.optionname, next value for maximo.applicationauthseq
  from maximo.sigoption s
  where not exists (select 1 from maximo.applicationauth a
                    where a.groupname='MAXADMIN' and a.app=s.app and a.optionname=s.optionname);
select count(*) from maximo.applicationauth where groupname='MAXADMIN' and optionname='READ';
SQL
oc cp /tmp/maxadmin.sql db2u/$DB2POD:/tmp/maxadmin.sql -c db2u
oc exec -n db2u $DB2POD -c db2u -- su - db2inst1 -c 'db2 -tf /tmp/maxadmin.sql'
oc rollout restart deploy/instance1-workspace1-all -n mas-instance1-manage
```

Restart Manage, then log out and log in again to see the full menu.

### 5.2 Fix the attachment paths

The Manage options above create the attachment PVC, but they do not change the attachment
settings in the database, which are Windows paths (`\DOCLINKS\ATTACHMENTS`). On Linux, Manage then
writes each attached file in a folder named `\DOCLINKS\ATTACHMENTS` **inside the container**
(`/opt/ibm/wlp/output/defaultServer/`), not on the PVC. The file is not backed up, and it is lost
when the pod restarts. Check where your files go:

```bash
P=$(oc get pod -n mas-instance1-manage -o name | grep workspace1-all | head -1)
oc exec -n mas-instance1-manage $P -c all -- ls /opt/ibm/wlp/output/defaultServer/ | grep -i doclinks
```

If this lists a folder, fix the settings in Db2, create the folders on the PVC, and restart Manage:

```bash
cat > /tmp/doclinks.sql <<'SQL'
connect to BLUDB;
update maximo.doctypes set defaultfilepath = replace(defaultfilepath, '\', '/')
  where defaultfilepath like '\DOCLINKS%';
update maximo.maxpropvalue set propvalue='/DOCLINKS' where propname='mxe.doclink.doctypes.topLevelPaths';
update maximo.maxpropvalue set propvalue='/DOCLINKS/default' where propname='mxe.doclink.doctypes.defpath';
update maximo.maxpropvalue set propvalue='/DOCLINKS=default' where propname='mxe.doclink.path01';
SQL
oc cp /tmp/doclinks.sql db2u/$DB2POD:/tmp/doclinks.sql -c db2u
oc exec -n db2u $DB2POD -c db2u -- su - db2inst1 -c 'db2 -tf /tmp/doclinks.sql'
oc exec -n mas-instance1-manage $P -c all -- \
  mkdir -p /DOCLINKS/ATTACHMENTS /DOCLINKS/DIAGRAMS /DOCLINKS/IMAGES /DOCLINKS/ASSIST /DOCLINKS/default
oc rollout restart deploy/instance1-workspace1-all -n mas-instance1-manage
```

A file attached before the fix is lost at the restart. To keep it, copy it to
`/DOCLINKS/ATTACHMENTS/` before the restart, and update its path in `maximo.docinfo.urlname`.
After the fix, a new attachment is written in `/DOCLINKS/ATTACHMENTS/`. These settings are in the
Manage database, so the Db2 restore brings them back.

### 5.3 Create the test data

An asset needs a site, a site needs an active organization, and an organization needs a clearing
account in the chart of accounts. Log in as MAXADMIN. To open an application, use the **☰ menu →
Find navigation item**:

1. **Organizations → New**: organization `K10ORG`, with a base currency, an item set and a
   company set. Save it **inactive** for now: its clearing account does not exist yet.
2. **Chart of Accounts**, select `K10ORG`, **More Actions → GL Component Maintenance**: add the
   value `100`. Then add the GL account `100` in the chart of accounts. In this install, the GL
   account format has one component.
3. **Organizations → K10ORG**: set **Clearing Account** to `100`, check **Active**, and save.
4. **Organizations → K10ORG → Sites → New Row**: site `KSITE`. A site can only be active in an
   active organization, so activate it after step 3.
5. **Users** (in Manage) **→ MAXADMIN**: set **Default Insert Site** to `KSITE`. Then **log out
   and log in again**. Manage reads the default site at login; until then, a new record fails
   with `BMXAA0012E`.
6. **Assets → New**: asset `1001`, description `Fire Extinguisher`, site `KSITE`. Then
   **Attachments → Add New Attachment**, and attach a picture.

Check the data in Db2 and the file on the PVC:

```bash
oc exec -n db2u $DB2POD -c db2u -- su - db2inst1 -c 'db2 connect to BLUDB >/dev/null;
  db2 "select assetnum, siteid, description from maximo.asset";
  db2 "select varchar(urlname,80) from maximo.docinfo"'
oc exec -n mas-instance1-manage $P -c all -- ls -l /DOCLINKS/ATTACHMENTS
```

## 6. Back up Maximo with Kasten

Every policy below exports to the `azure-blob` profile of
[step 4](#4-install-kasten-and-the-azure-blob-location-profile). Do not use a profile inside the
cluster: the DR test destroys the cluster.

### 6.1 Prepare Db2 and MongoDB

**Db2u.** Enable archive logging and take the one-time offline backup, as described in
[the DB2u guide](./manage/db2u/README.md#one-time-prerequisite--enabling-archive-logging). On
this install (Db2 `12.1.5`), the patch of the `Db2uCluster` CR did not reach the database, so
`db2 update db cfg` was needed too; the guide shows both. The offline backup of this almost empty
Manage database took 33 seconds (2.3 GB). Then deploy the blueprint and its binding:

```bash
oc apply -f manage/db2u/blueprint.yaml -f manage/db2u/blueprintbinding.yaml
```

**MongoDB.** The blueprint reads the MAS instance ID from a ConfigMap, see the
[MongoDB guide](./mongoce/README.md):

```bash
oc create configmap -n mongoce mas-instance-id --from-literal mas-instance-id=instance1
oc apply -f mongoce/mongoce-blueprint.yaml
```

The backup pod uses the image of the MongoDB server (`quay.io/ibmmas/mongo` in this install), so
it needs no pull secret.

### 6.2 Create the policies

One policy per guide: [Core](./mascore/README.md) (with cert-manager, SLS and Grafana),
[Manage](./manage/manage/README.md), [Db2u](./manage/db2u/README.md) and
[MongoDB](./mongoce/README.md). They run on demand here; give them a schedule for a longer test.

```bash
cat <<'EOF' | oc apply -f -
apiVersion: config.kio.kasten.io/v1alpha1
kind: Policy
metadata:
  name: maximo-mas-instance1-core-backup
  namespace: kasten-io
spec:
  frequency: '@onDemand'
  selector:
    matchExpressions:
    - key: k10.kasten.io/appNamespace
      operator: In
      values: [mas-instance1-core, cert-manager, cert-manager-operator, ibm-sls, grafana5]
  actions:
  - action: backup
    backupParameters:
      profile: {name: azure-blob, namespace: kasten-io}
      filters:
        excludeResources:
        - {group: cert-manager.io, resource: certificaterequests}
  - action: export
    exportParameters:
      profile: {name: azure-blob, namespace: kasten-io}
      exportData: {enabled: true}
---
apiVersion: config.kio.kasten.io/v1alpha1
kind: Policy
metadata:
  name: maximo-mas-instance1-manage-backup
  namespace: kasten-io
spec:
  frequency: '@onDemand'
  selector:
    matchExpressions:
    - key: k10.kasten.io/appNamespace
      operator: In
      values: [mas-instance1-manage]
  actions:
  - action: backup
    backupParameters:
      profile: {name: azure-blob, namespace: kasten-io}
      filters:
        excludeResources:
        - {group: cert-manager.io, resource: certificaterequests}
  - action: export
    exportParameters:
      profile: {name: azure-blob, namespace: kasten-io}
      exportData: {enabled: true}
---
apiVersion: config.kio.kasten.io/v1alpha1
kind: Policy
metadata:
  name: maximo-db2u-backup
  namespace: kasten-io
spec:
  frequency: '@onDemand'
  selector:
    matchExpressions:
    - key: k10.kasten.io/appNamespace
      operator: In
      values: [db2u]
  actions:
  - action: backup
    backupParameters:
      profile: {name: azure-blob, namespace: kasten-io}
  - action: export
    exportParameters:
      profile: {name: azure-blob, namespace: kasten-io}
      exportData: {enabled: true}
---
apiVersion: config.kio.kasten.io/v1alpha1
kind: Policy
metadata:
  name: maximo-mongoce-backup
  namespace: kasten-io
spec:
  frequency: '@onDemand'
  selector:
    matchExpressions:
    - key: k10.kasten.io/appNamespace
      operator: In
      values: [mongoce]
  actions:
  - action: backup
    backupParameters:
      profile: {name: azure-blob, namespace: kasten-io}
      hooks:
        preHook: {blueprint: mongoce-blueprint, actionName: preBackupHook}
  - action: export
    exportParameters:
      profile: {name: azure-blob, namespace: kasten-io}
      exportData: {enabled: true}
      hooks:
        onSuccess: {blueprint: mongoce-blueprint, actionName: postBackupHook}
        onFailure: {blueprint: mongoce-blueprint, actionName: postBackupHook}
EOF
```

### 6.3 Run the policies

Create the `RunAction` of a policy in `kasten-io`; Kasten refuses it in another namespace:

```bash
for p in maximo-mas-instance1-core-backup maximo-mas-instance1-manage-backup \
         maximo-db2u-backup maximo-mongoce-backup; do
cat <<EOF | oc create -f -
apiVersion: actions.kio.kasten.io/v1alpha1
kind: RunAction
metadata:
  generateName: run-$p-
  namespace: kasten-io
spec:
  subject: {kind: Policy, name: $p, namespace: kasten-io}
EOF
done
oc get runaction -n kasten-io -o custom-columns=NAME:.metadata.name,STATE:.status.state
```

Result of this test with Kasten `9.0.12`: every run `Complete`, with a local and an exported
restore point for each namespace.

| Policy | What the restore point holds |
|---|---|
| Core | The five namespaces and their volumes |
| Manage | The namespace, with the `doclinks` PVC that holds the attachments |
| Db2u | The five Db2 PVCs. The blueprint ran an online backup with logs (2.3 GB) on the backup PVC, and exported the master key next to it (`BLUDB-source.raw`) |
| MongoDB | The data and logs PVCs and `mongoce-backup-pvc`, with the dumps of `mas_instance1_core` and `mas_instance1_catalog`. The post hook then deleted the backup pod and its PVC |

If a hook fails and you change the blueprint, cancel the run and start a new one: when Kasten
retries a hook, it uses the blueprint as it was when the run started.

### 6.4 Protect the Kasten catalog for the DR

The [full DR](./full-dr/full-dr.md) starts by restoring the Kasten catalog on the new cluster.
Enable Kasten DR with an exported catalog snapshot. Keep two values **outside the cluster**: the
passphrase and the ID of the source cluster (the UID of the `default` namespace).

```bash
openssl rand -base64 24 | tr -d '\n' > k10-dr-passphrase
oc get ns default -o jsonpath='{.metadata.uid}' > k10-source-cluster-id
oc create secret generic k10-dr-secret -n kasten-io --from-literal key="$(cat k10-dr-passphrase)"
cat <<'EOF' | oc apply -f -
apiVersion: config.kio.kasten.io/v1alpha1
kind: Policy
metadata:
  name: k10-disaster-recovery-policy
  namespace: kasten-io
spec:
  frequency: '@hourly'
  retention: {hourly: 4, daily: 1, weekly: 1, monthly: 1, yearly: 1}
  selector:
    matchExpressions:
    - {key: k10.kasten.io/appNamespace, operator: In, values: [kasten-io]}
  kdrSnapshotConfiguration:
    takeLocalCatalogSnapshot: true
    exportCatalogSnapshot: true
  actions:
  - action: backup
    backupParameters:
      profile: {name: azure-blob, namespace: kasten-io}
  - action: export
    exportParameters:
      profile: {name: azure-blob, namespace: kasten-io}
      exportData: {enabled: true}
EOF
```

Run it once after the Maximo backups, so that the catalog snapshot holds their restore points.

## Cost

With the prices of Azure `westeurope` in December 2026, before any discount, the environment
costs about **55 USD a day**:

| Resource | Price | Per day |
|---|---|---|
| VM `Standard_D32s_v5` (Linux) | 1.84 USD an hour | 44.2 USD |
| Two Premium SSD P30 disks (OS and LVM Storage) | 148.7 USD a month each | 9.8 USD |
| Two Standard load balancers, three public IPs | about 0.065 USD an hour | 1.6 USD |
| Blob storage for the exports (about 4 GB) | 0.02 USD per GB a month | less than 0.01 USD |

The OpenShift subscription is not in this table: a self-managed cluster with a trial or
partner subscription is not billed by Azure. Deleting the cluster stops everything except the
export storage account.

## Delete the environment

```bash
./bin/openshift-install destroy cluster --dir install
```

This deletes the cluster resource group. The export storage account is in another resource group
and is kept, so you can restore on the next cluster. Delete it when you no longer need the restore
points:

```bash
az group delete -n mas-sno-backup-rg
```
