#!/usr/bin/env python3
"""Concept deck for cognos-maximo-example. Content only — the slide machinery lives in
the shared toolkit at ../../ppt-tools/veeam_deck.py.

    python3 ppt-tools/build.py cognos-maximo-example
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'ppt-tools'))
from veeam_deck import Deck  # noqa: E402

d = Deck('cognos-maximo', 'cognos-maximo-example')

d.title("COGNOS ANALYTICS FOR MAXIMO\nON CLOUD PAK FOR DATA",
        "Protect the instance and its content store, together")

d.agenda([
    "What Cognos is, and what it does for Maximo",
    "Where Cognos stores what",
    "Two blueprints: a reused Db2 backup and a light instance hook",
    "What IBM's own backup hooks ask for",
    "Azure Files: why the export is mandatory",
    "Restore: order matters",
    "Blueprint actions and what is not protected",
])

d.cards(
    "What Cognos is, and what it does for Maximo",
    "A reporting engine that holds no business data, but everything about the reports",
    [
        ('file_list', "COGNOS ANALYTICS ON CP4D", [
            "IBM's business intelligence product: reports, dashboards and data modules "
            "that query the databases where the data lives.",
            "",
            "On CP4D it is a service plus instances. An instance is five Deployments and "
            "four PVCs, and it needs a content store: a Db2, SQL Server or Oracle "
            "database that the customer provides.",
        ]),
        ('contract_agreement', "WHAT MAXIMO MANAGE USES IT FOR", [
            "Manage publishes its object structures to Cognos as packages, copies its "
            "COGNOSUSERS group to Cognos, and Cognos reads the Manage database through a "
            "data source to run the reports.",
            "",
            "Everything Manage knows about Cognos (system properties, the MXCOGNOS end "
            "point) is stored in the Manage database, already protected by maximo-example.",
        ]),
    ])

d.table_slide(
    "Where Cognos stores what",
    "Measured on the cluster: the value is in the content store, the keys are on a volume",
    ["What", "Where", "Protected by"],
    [
        ("Reports, dashboards, packages, folders, schedules, data sources and sign-ons",
         "Content store: a Db2 database, CM* tables",
         "Db2u blueprint: online db2 backup"),
        ("Keys that decrypt the sign-ons",
         "cm-data-pvc, 1 GiB, mounted by Content Manager",
         "Instance blueprint: snapshot"),
        ("Drivers, fonts, images, uploaded deployment archives",
         "Three artifacts PVCs, RWX",
         "Instance blueprint: snapshot"),
        ("Instance definition",
         "CAServiceInstance CR and its Deployments",
         "Policy"),
        ("Manage side of the integration, CP4D users",
         "Manage database; CP4D metadata",
         "maximo-example; cp4d-example"),
    ],
    col_widths=[4.6, 4.4, 3.3],
    body_size=10.5)

d.hero(
    "THE CONTENT STORE AND ITS KEYS", "COME BACK TOGETHER",
    body="A data source password in the content store is encrypted with keys stored on "
         "cm-data-pvc.\nRestore one without the other, and the connection cannot be "
         "decrypted. One policy covers both.",
    pills=["Content store", "cm-data-pvc", "One policy"],
    icon='error_warning', polarity='neg')

d.cards(
    "Two blueprints, each on its own resource",
    "No new database logic: the content store is just another Db2u database",
    [
        ('scan_target', "CONTENT STORE: REUSE THE DB2U BLUEPRINT", [
            "The Db2u blueprint of maximo-example is bound to every Db2uCluster. Its "
            "backupPrehook runs an online db2 backup with the logs to the backup PVC, "
            "exports the keystore and syncs; Kasten snapshots that PVC.",
            "",
            "Snapshots of the Db2 data volumes alone were ruled out: one database spans "
            "several volumes, and their snapshots are not taken at the same moment.",
        ]),
        ('file_list', "INSTANCE: A LIGHT HOOK ON THE CR", [
            "Bound to the CAServiceInstance, which owns every Deployment. backupPrehook "
            "checks the instance is Completed and ready, then runs sync in every pod "
            "that writes to a volume of the instance.",
            "",
            "The volumes are found with the same label the policy uses, "
            "icpdsupport/serviceInstanceId, so the flushed set and the snapshotted set "
            "cannot drift apart.",
        ]),
    ])

d.split_dark(
    "What IBM's own backup hooks ask for",
    "IBM does not quiesce\n", "Cognos.",
    [
        ("01", "A PRECHECK, AND EMPTY HOOKS",
         "The Cognos ConfigMaps for IBM's backup tool have empty pre and post hooks. "
         "The only rule is caStatus == Completed on the instance, and a failed check "
         "stops the backup. The blueprint does the same, plus the sync."),
        ("02", "COMPLETED IS NOT READY",
         "The CR reports Completed minutes before the pods are ready. The blueprint also "
         "requires every Deployment to be ready."),
        ("03", "THE CONTENT STORE IS LEFT TO THE CUSTOMER",
         "IBM's Cognos hooks do not touch the content store: it is a database the "
         "customer provides. That is the job of the Db2u blueprint."),
    ],
    left_body="Read the ConfigMaps cognos-analytics-*-ckpt-cm and -br-cm on your own "
              "cluster before you adapt anything: they are IBM's specification.")

d.hero(
    "ON AZURE FILES,", "A LOCAL SNAPSHOT DIES WITH THE PVC",
    body="An Azure Files snapshot lives inside the file share. A Kasten in-place restore "
         "deletes the PVC first,\nand the share and its snapshot go with it. The local "
         "restore hung; the exported one took two minutes.",
    pills=["Export every backup", "Restore from the export", "Tested on 9.0.12"],
    icon='error_warning', polarity='neg')

d.split_dark(
    "Restore: order matters",
    "Cognos must not see\n", "its database change.",
    [
        ("01", "STOP COGNOS",
         "spec.shutdown: \"true\" on the instance. The operator scales every Deployment "
         "to 0 in about two minutes."),
        ("02", "RESTORE THE CONTENT STORE",
         "Pause the Db2u operator, restore the backup PVC from the exported restore "
         "point, give the files back to db2inst1, db2 restore, then roll forward to the "
         "end of the backup, not to the end of the logs."),
        ("03", "RESTORE THE INSTANCE",
         "Kasten restores the CR, the Deployments and the four PVCs. restorePrehook makes "
         "sure Cognos is stopped, restorePosthook starts it and waits until it is ready, "
         "about ten minutes."),
    ],
    left_body="\"To end of logs\" replays the live log volume too, deletions included: "
              "the first manual test restored the data loss it was meant to undo.")

d.table_slide(
    "Blueprint actions",
    "cognos-instance-blueprint, bound to every CAServiceInstance",
    ["Action", "What it does"],
    [
        ("backupPrehook",
         "Fails unless caStatus is Completed and every Deployment is ready. Lists the "
         "PVCs with the policy's label, runs sync in every running pod that mounts one "
         "read-write, and warns about a PVC that no pod flushes."),
        ("restorePrehook",
         "Sets spec.shutdown: \"true\" and waits until no pod of the instance is left. "
         "Runs only when the instance exists in the target namespace."),
        ("restorePosthook",
         "Sets spec.shutdown: \"false\" and waits up to 1800 seconds for Completed and "
         "every Deployment ready."),
    ],
    col_widths=[2.6, 9.7],
    body_size=10.5,
    cards=[
        ('file_list', "TESTED VERSIONS", [
            "Kasten 9.0.12, OpenShift 4.21.22 on Azure, CP4D 5.2.0, Cognos Analytics "
            "28.0.0, Db2u 12.1.4.0, MAS 9.2. The scripts are in a ConfigMap, and every "
            "run logs their fingerprint."]),
        ('close_circle', "NOT PROTECTED HERE", [
            "The CP4D platform, its users and the content store credentials: "
            "cp4d-example. The Manage side of the integration: maximo-example. The "
            "project folder on the reporting pod is not on a volume: recreate it."]),
    ])

d.ending("PROTECT THE CONTENT STORE AND ITS KEYS, TOGETHER",
         "The instance hook is light because IBM's is empty; the value is in the "
         "database.\ngithub.com/kastenhq/blueprint-ai — cognos-maximo-example")

d.save()
