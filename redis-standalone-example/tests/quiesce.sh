#!/usr/bin/env bash
set -euo pipefail
r() { redis-cli --no-auth-warning --raw -e "$@"; }
test "$(r INFO replication | tr -d '\r' | sed -n 's/^role://p')" = master
test "$(r CONFIG GET appendonly | tail -1)" = yes
test "$(r CONFIG GET appendfsync | tail -1)" = always
mkdir /tmp/kasten-redis-pause
trap 'rc=$?; if [ "$rc" -ne 0 ]; then r CLIENT UNPAUSE; if test -f /tmp/kasten-redis-pause/rewrite; then r CONFIG SET auto-aof-rewrite-percentage "$(cat /tmp/kasten-redis-pause/rewrite)"; fi; rm -rf /tmp/kasten-redis-pause; fi' EXIT
r CONFIG GET auto-aof-rewrite-percentage | tail -1 > /tmp/kasten-redis-pause/rewrite
r CONFIG SET auto-aof-rewrite-percentage 0
r INFO server | tr -d '\r' | sed -n 's/^run_id://p' > /tmp/kasten-redis-pause/run-id
date +%s > /tmp/kasten-redis-pause/start
r CLIENT PAUSE 900000 WRITE
for attempt in $(seq 1 60); do
  info=$(r INFO persistence | tr -d '\r')
  if echo "$info" | grep -qx 'aof_rewrite_in_progress:0' &&
     echo "$info" | grep -qx 'aof_rewrite_scheduled:0' &&
     echo "$info" | grep -qx 'rdb_bgsave_in_progress:0' &&
     echo "$info" | grep -qx 'aof_last_write_status:ok'; then
    echo 'Redis writes paused; AOF healthy; flushing filesystem'
    sync
    exit 0
  fi
  sleep 1
done
echo 'Redis persistence did not become ready' >&2
exit 1
