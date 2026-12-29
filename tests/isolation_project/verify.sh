#!/bin/sh
# Preliminary check in a disposable Linux engine only. This never authorizes user code.
set -eu
cd "$(dirname "$0")"
image=python@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76
docker image inspect "$image" --format '{{.Id}}'
sha256sum probe.py
cid=
cleanup() {
    if [ -n "$cid" ]; then
        docker rm -f "$cid" >/dev/null
        left=$(docker ps -aq --no-trunc --filter "id=$cid")
        test -z "$left"
        cid=
    fi
}
trap cleanup EXIT
trap 'exit 1' INT TERM
create() {
    cid=$(docker create --pull never --network none --read-only --user 10001:10001 \
        --cap-drop ALL --security-opt no-new-privileges --pids-limit 16 --cpus=.5 \
        --memory=128m --memory-swap=128m --tmpfs /tmp:rw,noexec,nosuid,nodev,size=8m,mode=700,uid=10001,gid=10001 \
        "$image" python -I -S -B -c "$1")
    test "$(docker inspect --format '{{len .Mounts}} {{.HostConfig.NetworkMode}} {{.HostConfig.Privileged}}' "$cid")" = "0 none false"
    docker start "$cid" >/dev/null
}
previous=
for run in 1 2; do
    create "$(cat probe.py)"
    code=$(timeout 15 docker wait "$cid")
    docker logs "$cid"
    test "$code" = 0
    result=$(docker logs "$cid")
    test -n "$result"
    test "$run" = 1 || test "$result" = "$previous"
    previous=$result
    cleanup
done
create 'import time; time.sleep(30)'
status=0
timeout 2 docker wait "$cid" || status=$?
# GNU timeout returns 124, BusyBox returns 128 + SIGTERM.
case "$status" in 124|143) ;; *) exit 1 ;; esac
test "$(docker inspect --format '{{.State.Running}}' "$cid")" = true
cleanup
echo 'PASS repeatability, scratch limit and timeout cleanup'
if ! printf '%s\n' "$result" | grep -qx 'swap 0'; then
    echo 'BLOCKED: cgroup swap limit not enforced' >&2
    exit 2
fi
