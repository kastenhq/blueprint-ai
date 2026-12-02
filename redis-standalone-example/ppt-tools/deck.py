#!/usr/bin/env python3
"""Redis concept content; rendering uses the repository's shared toolkit."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'ppt-tools'))
from veeam_deck import Deck

d = Deck('redis-standalone', 'redis-standalone-example')
d.title('STANDALONE REDIS WITH KASTEN',
        'Pause writes, flush AOF, snapshot the existing data volume')
d.agenda(['The supported workload', 'Why quiesce the data volume',
          'Backup actions and failure handling', 'Restore and validation limits'])
d.cards('One Redis primary with persistent AOF',
        'This example encodes a specific deployment, not every Redis installation', [
    ('database', 'ONE INSTANCE', ['One StatefulSet replica and one data PVC. Redis 8.2.3; no operator or Sentinel.']),
    ('file', 'AOF WITH ALWAYS', ['appendonly yes and appendfsync always. The complete AOF directory and manifest live on the PVC.']),
    ('time', 'WRITES WAIT', ['Reads remain available. Client writes wait until the snapshot is ready and the posthook resumes them.']),
])
d.table_slide('Pattern 2 — quiesce the data volume',
              'The user approved this pattern for standalone Redis',
              ['Candidate', 'Decision'], [
    ('1. Fence a replica', 'No replica exists in the standalone deployment.'),
    ('2. Quiesce', 'Chosen: Redis can pause writes while the existing AOF volume is captured.'),
    ('3–7. Extra snapshot or dump', 'Not needed for the validated AOF layout; adds storage or dataset rewrites.'),
    ('8–10. Action-hook dump', 'Temporary volumes and namespace hooks add no benefit here.'),
    ('Stop and start', 'An online write pause exists; the Redis process stays running.'),
], col_widths=[3.5, 8.8])
d.flow('Backup sequence', 'Kasten owns the snapshot and export; the blueprint controls Redis', [
    ('settings', 'PREPARE', 'Check AOF settings.\nSuspend automatic rewrites.\nRecord server identity.'),
    ('lock', 'PAUSE AND FLUSH', 'Pause client writes.\nWait for persistence work.\nRun sync last.'),
    ('folder', 'CSI SNAPSHOT', 'Capture the existing PVC.\nWait until ready.\nNo new dump volume.'),
    ('loop', 'RESUME', 'Check identity and deadline.\nUnpause writes.\nRestore rewrite threshold.'),
])
d.table_slide('Blueprint actions', 'Binding selects explicitly labelled StatefulSets',
              ['Action', 'Responsibility'], [
    ('backupPrehook', 'Validate AOF/always, pause writes, wait for persistence activity, flush the filesystem.'),
    ('backupPosthook', 'Resume writes and restore the rewrite threshold. Reject a lost or expired pause.'),
    ('restorePosthook', 'Wait for readiness, check persistence settings, test a temporary key write/read/delete.'),
], col_widths=[3.3, 9.0])
d.cards('A bounded pause with explicit failure checks',
        'Do not overlap policies or perform maintenance during a backup', [
    ('time', 'TIMEOUT', ['Redis automatically resumes after 900 seconds. The posthook rejects runs reaching 890 seconds.']),
    ('server', 'RESTART', ['A changed server identity or missing temporary state fails the posthook. Do not treat that backup as consistent.']),
    ('settings', 'INTERRUPTION', ['If cleanup never runs, the rewrite threshold can remain zero. Recover it after confirming the backup has stopped.']),
], style='negative')
d.two_dark('RECOVERY', 'Restore the volume and Kubernetes resources', [
    ('01', 'IN PLACE', 'Replace the existing data',
     'Kasten handles the plain StatefulSet and PVC replacement. Redis loads AOF. The posthook verifies that it can read and write.'),
    ('02', 'NAMESPACE LOSS', 'Use the exported copy',
     'Restore from the exported restore point. Local CSI snapshots disappear with the namespace; the external copy must remain available.'),
])
d.cards('Protection and limits', 'Adapt and validate before using this example elsewhere', [
    ('shield', 'PROTECTED', ['The AOF data volume and Kubernetes configuration and Secret resources selected by the policy.']),
    ('error', 'OUT OF SCOPE', ['RDB-only, AOF everysec, Cluster, Sentinel, replicas, operators, and managed Redis. Expired keys may disappear after restore.']),
    ('speed', 'COST TO MEASURE', ['AOF always affects every write. Snapshot pause duration and export savings need production-scale measurement.']),
])
d.table_slide('Validation environment', 'Functional checks on a disposable ARM64 kind cluster',
              ['Check', 'Evidence'], [
    ('Stack', 'Kubernetes 1.35.0; Kasten 9.0.12; Redis 8.2.3; hostpath CSI driver 1.16.1.'),
    ('Manual CSI restore', 'Three rounds: all acknowledged keys, hash, and list recovered after source deletion.'),
    ('Pause behavior', 'Writes blocked while reads worked; queued writes were absent from the snapshot.'),
    ('Failure detection', 'Expired pause rejected by Kasten, with export skipped. Identity detection also tested manually; writes resumed.'),
    ('Kasten recovery', 'Backup/export, two consecutive in-place restores, namespace-loss recovery, and backups after recovery passed.'),
    ('Performance limit', 'Hostpath is a test driver. No production durability or incrementality claim.'),
], col_widths=[3.1, 9.2])
d.ending('QUIESCE, SNAPSHOT, RESUME',
         'A focused AOF example. Read the prerequisites and repeat recovery tests on your deployment.\n'
         'github.com/kastenhq/blueprint-ai — redis-standalone-example')
d.save()
