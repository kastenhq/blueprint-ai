#!/usr/bin/env python3
"""Destructive manual CSI validation in the redis-test namespace; no Kasten required."""
import json
from pathlib import Path
import subprocess
import time

HERE = Path(__file__).resolve().parent

def k(*args, stdin=None, check=True):
    p = subprocess.run(['kubectl', '-n', 'redis-test', *args], input=stdin,
                       text=True, capture_output=True)
    if check and p.returncode:
        raise RuntimeError(p.stdout + p.stderr)
    return p

def redis(*args, pod='redis-0'):
    return k('exec', pod, '--', 'redis-cli', '--raw', '-e', *args).stdout.strip()

def hook(name, check=True):
    return k('exec', '-i', 'redis-0', '--', 'bash', '-s',
             stdin=(HERE / name).read_text(), check=check)

def apply(obj):
    k('apply', '-f', '-', stdin=json.dumps(obj))

for round_number in range(1, 4):
    name = f'manual-{round_number}'
    redis('FLUSHALL')
    assert redis('SET', 'greeting', 'hello') == 'OK'
    assert redis('HSET', 'person', 'name', 'Ada', 'role', 'engineer') == '2'
    assert redis('RPUSH', 'queue', 'one', 'two') == '2'
    # Record every acknowledged write before the pause.
    for i in range(20):
        assert redis('SET', f'ack:{i}', f'value:{i}') == 'OK'
    print(hook('quiesce.sh').stdout, end='', flush=True)
    writer = subprocess.Popen(['kubectl', '-n', 'redis-test', 'exec', 'redis-0',
                              '--', 'redis-cli', '-e', 'SET', 'after', 'snapshot'],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        time.sleep(1)
        assert writer.poll() is None, 'write was not paused'
        assert redis('GET', 'greeting') == 'hello', 'reads unavailable during pause'
        apply({'apiVersion': 'snapshot.storage.k8s.io/v1', 'kind': 'VolumeSnapshot',
               'metadata': {'name': name}, 'spec': {'volumeSnapshotClassName': 'csi-hostpath-snapclass',
               'source': {'persistentVolumeClaimName': 'data-redis-0'}}})
        k('wait', f'volumesnapshot/{name}', '--for=jsonpath={.status.readyToUse}=true', '--timeout=120s')
    finally:
        print(hook('unquiesce.sh').stdout, end='', flush=True)
    out, err = writer.communicate(timeout=10)
    assert writer.returncode == 0 and out.strip() == 'OK', (out, err)
    redis('FLUSHALL')
    apply({'apiVersion': 'v1', 'kind': 'PersistentVolumeClaim', 'metadata': {'name': name},
           'spec': {'accessModes': ['ReadWriteOnce'], 'storageClassName': 'csi-hostpath-sc',
                    'resources': {'requests': {'storage': '1Gi'}}, 'dataSource': {
                    'apiGroup': 'snapshot.storage.k8s.io', 'kind': 'VolumeSnapshot', 'name': name}}})
    apply({'apiVersion': 'v1', 'kind': 'Pod', 'metadata': {'name': name}, 'spec': {
        'containers': [{'name': 'redis', 'image': 'redis:8.2.3', 'command': ['redis-server',
          '--appendonly', 'yes', '--dir', '/data', '--bind', '127.0.0.1'],
          'volumeMounts': [{'name': 'data', 'mountPath': '/data'}]}],
        'volumes': [{'name': 'data', 'persistentVolumeClaim': {'claimName': name}}]}})
    k('wait', f'pod/{name}', '--for=condition=Ready', '--timeout=120s')
    assert redis('GET', 'greeting', pod=name) == 'hello'
    assert redis('HGET', 'person', 'name', pod=name) == 'Ada'
    assert redis('LRANGE', 'queue', '0', '-1', pod=name) == 'one\ntwo'
    assert redis('EXISTS', 'after', pod=name) == '0'
    for i in range(20):
        assert redis('GET', f'ack:{i}', pod=name) == f'value:{i}'
    logs = k('logs', name).stdout
    assert 'Ready to accept connections' in logs
    assert 'Bad file format' not in logs and 'Fatal error' not in logs
    k('delete', 'pod', name, '--wait=true')
    k('delete', 'pvc', name)
    k('delete', 'volumesnapshot', name)
    print(f'PASS round {round_number}: reads, blocked writer, 20 acknowledged keys, hash, list, restore', flush=True)

hook('quiesce.sh')
k('exec', 'redis-0', '--', 'sh', '-c', 'echo 0 > /tmp/kasten-redis-pause/start')
assert hook('unquiesce.sh', check=False).returncode != 0
assert redis('SET', 'after-timeout', 'ok') == 'OK'
print('PASS expired deadline rejects backup and resumes writes', flush=True)
hook('quiesce.sh')
k('exec', 'redis-0', '--', 'sh', '-c', 'echo changed > /tmp/kasten-redis-pause/run-id')
assert hook('unquiesce.sh', check=False).returncode != 0
assert redis('SET', 'after-restart-check', 'ok') == 'OK'
print('PASS changed Redis identity rejects backup and resumes writes', flush=True)
redis('FLUSHALL')
redis('MSET', 'greeting', 'hello', 'counter', '42')
