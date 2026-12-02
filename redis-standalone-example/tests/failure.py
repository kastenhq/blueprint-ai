#!/usr/bin/env python3
"""Inject an expired pause in the Kasten posthook; restore the real blueprint afterwards.
Run only after tests/kasten.py has finished, on the disposable test cluster.
"""
import json
import time
from kasten import k, get, create, redis, backup

original = get('blueprint', 'kasten-io', 'redis-standalone')
command = original['actions']['backupPosthook']['phases'][0]['args']['command'][-1]
injected = command.replace('set -euo pipefail',
    'set -euo pipefail\nif test -d /tmp/kasten-redis-pause; then echo 0 > /tmp/kasten-redis-pause/start; fi', 1)
try:
    k('patch', 'blueprint', 'redis-standalone', '-n', 'kasten-io', '--type=json', '-p',
      json.dumps([{'op': 'replace', 'path': '/actions/backupPosthook/phases/0/args/command/2', 'value': injected}]))
    name = create('RunAction', 'kasten-io', {'subject': {
        'apiVersion': 'config.kio.kasten.io/v1alpha1', 'kind': 'Policy',
        'name': 'redis-backup', 'namespace': 'kasten-io'}}, 'redis-expired-pause-')
    deadline = time.monotonic() + 300
    while time.monotonic() < deadline:
        state = get('runaction', 'kasten-io', name).get('status', {}).get('state')
        if state in ('Complete', 'Failed', 'Cancelled'):
            break
        time.sleep(3)
    assert state == 'Failed', f'Expected Failed, got {state}'
    assert redis('SET', 'failure-cleanup-check', 'ok') == 'OK'
    redis('DEL', 'failure-cleanup-check')
    assert redis('CONFIG', 'GET', 'auto-aof-rewrite-percentage').splitlines()[-1] == '100'
    print('PASS Kasten rejects expired pause; Redis writable and rewrite setting restored', flush=True)
finally:
    k('patch', 'blueprint', 'redis-standalone', '-n', 'kasten-io', '--type=json', '-p',
      json.dumps([{'op': 'replace', 'path': '/actions/backupPosthook/phases/0/args/command/2', 'value': command}]))
backup()
print('PASS normal backup after failure and both hooks ran', flush=True)
