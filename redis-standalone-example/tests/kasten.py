#!/usr/bin/env python3
"""Destructive Kasten verification; deletes and restores redis-test.
Requires workload, blueprint, binding, policy and a working export profile.
"""
import json
import subprocess
import time


def k(*args, obj=None):
    p = subprocess.run(['kubectl', *args], input=json.dumps(obj) if obj else None,
                       capture_output=True, text=True, check=True)
    return p.stdout


def get(kind, namespace, name=None):
    return json.loads(k('get', kind, *([name] if name else []), '-n', namespace, '-o', 'json'))


def create(kind, namespace, spec, prefix):
    obj = {'apiVersion': 'actions.kio.kasten.io/v1alpha1', 'kind': kind,
           'metadata': {'generateName': prefix, 'namespace': namespace}, 'spec': spec}
    return json.loads(k('create', '-f', '-', '-o', 'json', obj=obj))['metadata']['name']


def wait(kind, namespace, name):
    deadline = time.monotonic() + 600
    while time.monotonic() < deadline:
        obj = get(kind, namespace, name)
        state = obj.get('status', {}).get('state')
        if state == 'Complete':
            print(f'PASS {kind}/{name}: Complete', flush=True)
            return obj
        if state in ('Failed', 'Cancelled'):
            raise RuntimeError(f'{kind}/{name}: {state}; inspect its status.error')
        time.sleep(3)
    raise TimeoutError(name)


def redis(*args):
    return k('exec', '-n', 'redis-test', 'redis-0', '--', 'redis-cli', '--raw', '-e', *args).strip()


def verify():
    assert redis('MGET', 'greeting', 'counter') == 'hello\n42'
    assert redis('CONFIG', 'GET', 'auto-aof-rewrite-percentage').splitlines()[-1] == '100'
    print('PASS restored values and automatic rewrite setting', flush=True)


def backup():
    before = k('logs', '-n', 'kasten-io', 'deployment/kanister-svc', '--tail=10000')
    name = create('RunAction', 'kasten-io', {'subject': {
        'apiVersion': 'config.kio.kasten.io/v1alpha1', 'kind': 'Policy',
        'name': 'redis-backup', 'namespace': 'kasten-io'}}, 'redis-e2e-')
    wait('runaction', 'kasten-io', name)
    after = k('logs', '-n', 'kasten-io', 'deployment/kanister-svc', '--tail=10000')
    for message in ('Executing phase quiesceRedis', 'Executing phase resumeRedis'):
        assert after.count(message) > before.count(message), 'Hook did not run: ' + message
    print('PASS this backup invoked both hooks', flush=True)
    points = [p for p in get('restorepoints', 'redis-test')['items']
              if p['metadata'].get('labels', {}).get('k10.kasten.io/runActionName') == name]
    local = next(p for p in points if 'k10.kasten.io/exportType' not in p['metadata'].get('labels', {}))
    exported = next(p for p in points if p['metadata'].get('labels', {}).get('k10.kasten.io/exportType') == 'portableAppData')
    return local, exported


def restore(point):
    name = create('RestoreAction', 'redis-test', {'subject': {
        'apiVersion': 'apps.kio.kasten.io/v1alpha1', 'kind': 'RestorePoint',
        'name': point, 'namespace': 'redis-test'}, 'targetNamespace': 'redis-test'}, 'redis-e2e-')
    wait('restoreaction', 'redis-test', name)
    verify()


if __name__ == '__main__':
    redis('MSET', 'greeting', 'hello', 'counter', '42')
    local, exported = backup()
    for _ in range(2):
        redis('DEL', 'greeting', 'counter')
        restore(local['metadata']['name'])
    backup()  # The restored StatefulSet must still invoke its bound hooks.
    content = exported['spec']['restorePointContentRef']['name']
    k('delete', 'namespace', 'redis-test', '--wait=true', '--timeout=180s')
    k('create', 'namespace', 'redis-test')
    k('create', '-f', '-', obj={'apiVersion': 'apps.kio.kasten.io/v1alpha1',
      'kind': 'RestorePoint', 'metadata': {'name': 'redis-recovery', 'namespace': 'redis-test'},
      'spec': {'restorePointContentRef': {'name': content}}})
    restore('redis-recovery')
    backup()
    logs = k('logs', '-n', 'kasten-io', 'deployment/kanister-svc', '--tail=10000')
    for message in ('Redis writes paused; AOF healthy; flushing filesystem',
                    'Redis writes resumed within the pause deadline', 'Redis restored and writable'):
        assert message in logs, message
    print('PASS backup/export, two in-place restores, namespace-loss restore, backup after recovery, hook logs', flush=True)
