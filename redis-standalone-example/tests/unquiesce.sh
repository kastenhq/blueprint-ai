#!/usr/bin/env bash
set -euo pipefail
r() { redis-cli --no-auth-warning --raw -e "$@"; }
valid=true
if ! test -f /tmp/kasten-redis-pause/start || ! test -f /tmp/kasten-redis-pause/run-id; then
  valid=false
else
  test "$(r INFO server | tr -d '\r' | sed -n 's/^run_id://p')" = "$(cat /tmp/kasten-redis-pause/run-id)" || valid=false
  test "$(( $(date +%s) - $(cat /tmp/kasten-redis-pause/start) ))" -lt 890 || valid=false
fi
r CLIENT UNPAUSE
if test -f /tmp/kasten-redis-pause/rewrite; then
  r CONFIG SET auto-aof-rewrite-percentage "$(cat /tmp/kasten-redis-pause/rewrite)"
fi
rm -rf /tmp/kasten-redis-pause
if ! "$valid"; then
  echo 'Quiesce state lost or pause deadline exceeded; reject this backup' >&2
  exit 1
fi
echo 'Redis writes resumed within the pause deadline'
