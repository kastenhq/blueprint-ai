#!/usr/bin/env python3
"""Concept deck for etcd-standalone-example. Content only — the slide
machinery lives in the shared toolkit at ../../ppt-tools/veeam_deck.py.

    python3 ppt-tools/build.py etcd-standalone-example
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'ppt-tools'))
from veeam_deck import Deck  # noqa: E402

d = Deck('etcd-standalone', 'etcd-standalone-example')

d.title("STANDALONE ETCD BACKUP\nWITH LATE CAPTURE",
        "Online consistent etcd snapshots on a staging PVC — zero downtime, Kasten as the data mover")

d.agenda([
    "Why standalone etcd needs a snapshot tool",
    "The pattern and its architecture",
    "Blueprint actions",
    "Why the staging PVC must disappear",
    "Offline restore into the data directory",
    "Export deduplication and prerequisites",
])

d.hero(
    "NO ONLINE QUIESCE,", "BUT ONLINE SNAPSHOTS",
    body="etcd has no write-pause command, and copying live bbolt and WAL files while etcd "
         "runs is unsupported.\netcdctl snapshot save streams a consistent point-in-time "
         "bbolt database over gRPC without stopping etcd.",
    pills=["Zero backup downtime", "Verified with etcdutl", "Kasten stays the data mover"],
    icon='database', polarity='pos')

d.cards(
    "Why Pattern 6 — full snapshot on a staging PVC",
    "Late capture fits standalone etcd on Kasten 9.0.11 or later",
    [
        ('server', "NO REPLICA TO FENCE", [
            "Standalone etcd runs a single member, so there is no replica to fence and "
            "quiesce (Pattern 1).",
        ]),
        ('time', "NO BACKUP DOWNTIME", [
            "Stopping etcd at every backup (Pattern 2 stop-and-start) interrupts clients "
            "even though etcdctl snapshot save works online.",
        ]),
        ('folder', "NO IDLE KEEPER PVC", [
            "Each etcd snapshot is a standalone full file rather than an incremental chain, "
            "so no keeper Deployment or persistent backup PVC is needed between runs.",
        ]),
        ('error_warning', "OLDER KASTEN = NO SNAPSHOT", [
            "Before 9.0.11 Kasten ignores the lateCapture declaration. The staging PVC is "
            "created, never snapshotted, deleted — and the backup reports green.",
        ]),
    ],
    body_size=12)

d.flow(
    "Pattern 6 — full etcd snapshot on a staging PVC",
    "Kasten snapshots and exports the staging PVC, while the policy excludes the live etcd data PVC",
    [
        ('database', "backupPrehook",
         "KubeOps creates <sts>-dump.\nPrepareData runs etcdctl\nsnapshot save, etcdutl\n"
         "status, sync. Declares\nlateCapture"),
        ('shield_check', "KASTEN SNAPSHOTS IT",
         "Late capture adds the\nstaging PVC before\nsnapshots. Policy excludes\ndata-<sts>-0"),
        ('delete', "backupPosthook",
         "Deletes <sts>-dump.\nKasten checks it is gone\nand fails the backup if not"),
        ('loop_left', "restorePosthook",
         "Scales etcd to 0, runs\netcdutl snapshot restore,\ndeletes PVC, scales to 1"),
    ],
    note=("Why not Pattern 3 or 4 (permanent PVC)?",
          "etcdctl snapshot save writes a new full bbolt snapshot on every run and does not "
          "append to previous backups. Keeping a permanent PVC or keeper Deployment adds "
          "idle storage and objects with no incremental-chain benefit."))

d.table_slide(
    "Blueprint actions",
    "Every PrepareData phase sets failOnError: true — the default ignores non-zero exit codes",
    ["Action", "What it does"],
    [
        ("backupPrehook",
         "Creates <sts>-dump. PrepareData saves the snapshot via etcdctl, verifies it "
         "with etcdutl snapshot status, flushes with sync, and emits lateCapture."),
        ("backupPosthook",
         "Deletes <sts>-dump. Kasten fails the backup if the staging PVC remains."),
        ("restorePrehook",
         "On Kasten 9.0.10+ during an in-place restore, scales the StatefulSet to 0 "
         "before Kasten replaces resources."),
        ("restorePosthook",
         "Waits for data-<sts>-0 to bind, scales to 0, wipes /var/lib/etcd/data and "
         "runs etcdutl snapshot restore + sync, deletes staging PVC, scales to 1, checks health."),
    ],
    col_widths=[2.6, 9.7],
    row_heights=[0.48, 0.95, 0.65, 0.72, 1.05],
    cards=[
        ('error_warning', "A FAILED SNAPSHOT MUST FAIL THE BACKUP", [
            "With failOnError false, PrepareData reports success even when etcdctl fails. "
            "Kasten would snapshot an empty volume and mark the restore point green."]),
        ('checkbox_multiple', "SYNC BEFORE SNAPSHOT", [
            "A CSI snapshot captures the block device without fsfreeze. Running sync last "
            "flushes the page cache so etcd-snapshot.db is never 0 bytes."]),
    ])

d.two_dark(
    "THE STAGING PVC", "MUST NOT SURVIVE A BACKUP",
    [
        ("1", "WHY KASTEN ENFORCES IT", "A stale snapshot would look valid",
         "A staging PVC left on the cluster is discovered at the next backup and "
         "snapshotted before backupPrehook writes a new snapshot. The restore point "
         "would hold old data. Kasten fails the backup if the PVC still exists after "
         "backupPosthook or already existed at discovery."),
        ("2", "WHAT IT COSTS YOU", "One lost backup after a crash",
         "A crashed or cancelled backup skips backupPosthook and leaves <sts>-dump "
         "behind. The next backup fails once, its own backupPosthook deletes the "
         "leftover by deterministic name, and the backup after that succeeds."),
    ])

d.split_dark(
    "RESTORE MECHANICS",
    "OFFLINE RESTORE", "NEEDS A CLEAN DIRECTORY",
    [
        ("1", "Scale to zero before writing",
         "etcdutl snapshot restore rebuilds a new member directory and cannot run while "
         "etcd holds the volume. restorePosthook scales the StatefulSet to 0 and waits "
         "until the pod is deleted before mounting data-<sts>-0."),
        ("2", "Keep etcd data in a subdirectory",
         "etcdutl refuses to restore into a non-empty directory such as a mountpoint "
         "holding lost+found. Mounting the PVC at /var/lib/etcd with ETCD_DATA_DIR set "
         "to /var/lib/etcd/data lets restorePosthook remove the subdirectory cleanly."),
        ("3", "Export for namespace-loss recovery",
         "Local VolumeSnapshots are deleted with the application namespace. Exporting to "
         "a Location profile preserves the RestorePointContent so a deleted namespace "
         "can be rebuilt from object storage."),
    ],
    left_body="Kasten restores the staging PVC and StatefulSet manifest; restorePosthook "
              "reconstructs the etcd data volume cleanly from the snapshot.")

d.cards(
    "What the restore point holds, and what it does not",
    "The policy excludes the live etcd data PVC and exports the snapshot to object storage",
    [
        ('checkbox_multiple', "PROTECTED", [
            "All etcd keys, revisions, leases, and cluster state at etcdctl snapshot save "
            "time, plus all namespace Kubernetes manifests.",
        ]),
        ('close_circle', "NOT PROTECTED", [
            "Keys written after snapshotEtcd completes, and the live data-<sts>-0 volume, "
            "which is rebuilt cleanly from the snapshot during restorePosthook.",
        ]),
        ('time', "EXPORT INCREMENTALITY", [
            "Measured on 500 random keys (24–25 MiB snapshot): +1% added keys grew the "
            "Kopia repo by 4 MiB (~17%); 1% random key updates grew it by 7 MiB (~28%).",
        ]),
    ],
    body_size=12)

d.table_slide(
    "Versions and prerequisites",
    "Late capture requires Kasten 9.0.11 or later",
    ["Component", "Tested version"],
    [
        ("Kubernetes", "kind v1.35.0 (ARM64)"),
        ("Kasten", "9.0.12 (k10-9.0.12)"),
        ("etcd", "3.5.18 (bitnamilegacy)"),
        ("CSI driver", "hostpath v1.16.1 (dev)"),
    ],
    col_widths=[2.8, 3.2],
    row_heights=[0.55] * 5,
    side=('settings', "BEFORE YOU USE IT",
          "Check Kasten version: helm ls -n kasten-io must be 9.0.11 or later.\n"
          "Use a CSI snapshot-capable storage class (not legacy in-tree classes) with "
          "a VolumeSnapshotClass annotated for Kasten.\n"
          "Use a Location profile with export enabled; policy filters must exclude only "
          "persistentvolumeclaims matching the workload label, never the staging PVC.\n"
          "Ensure the workload uses ETCD_DATA_DIR=/var/lib/etcd/data on PVC data-<sts>-0."))

d.ending("ONLINE ETCD SNAPSHOTS WITH ZERO BACKUP DOWNTIME",
         "Late capture keeps Kasten as the data mover with no keeper Deployment and no idle "
         "backup PVC.\ngithub.com/kastenhq/blueprint-ai — etcd-standalone-example")

d.save()
