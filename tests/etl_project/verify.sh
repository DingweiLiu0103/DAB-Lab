#!/bin/sh
# Run from the repository root on a disposable Linux Docker engine.
set -eu
docker build -t dataforge-web-tests:local .
docker build -t dataforge-trainer-tests:cpu -f Dockerfile.trainer .
docker build --target dolphin -t dataforge-phase-74-dolphin provision/etl-demo
docker build -t dataforge-selection:test provision/etl-selection
docker build -t dataforge-orders-check:test tests/etl_project

dc() { docker compose -p "$project" -f tests/etl_project/compose.yaml "$@"; }
(
  project=dab-orders-$(cat /proc/sys/kernel/random/uuid)
  trap 'dc down --volumes' EXIT
  dc run --rm -T init
  dc up -d --wait --wait-timeout 190 dsalpha dsbeta sales buyers
  for worker in dsalpha dsbeta; do
    cid=$(dc ps -q "$worker")
    test "$(docker inspect --format '{{.Config.User}} {{.HostConfig.Privileged}}' "$cid")" = "10001:10001 false"
    actual=$(docker inspect --format '{{range .Mounts}}{{println .Type .Destination .RW .Name}}{{end}}' "$cid" | sed '/^$/d' | sort)
    case $worker in
      dsalpha) expected=$(printf 'volume /exchange true %s_out-a\nvolume /inputs false %s_a-in\nvolume /run/dab-readers false %s_readers' "$project" "$project" "$project");;
      dsbeta) expected=$(printf 'volume /exchange true %s_out-b\nvolume /inputs false %s_b-in' "$project" "$project");;
    esac
    test "$actual" = "$expected"
    dc exec -T "$worker" sh -ec 'test ! -e /var/run/docker.sock && test ! -w /inputs && test -w /exchange'
  done
  dc exec -T dsalpha sh -ec 'test ! -w /run/dab-readers'
  dc exec -T dsbeta sh -ec 'test ! -e /run/dab-readers && ! getent hosts sales && ! getent hosts dsalpha'
  dc run --rm -T check
)

(
  project=dab-recovery-$(cat /proc/sys/kernel/random/uuid)
  recovery() { dc -f tests/etl_project/recovery.yaml "$@"; }
  trap 'recovery down --volumes' EXIT
  recovery run --rm -T init
  recovery up -d --wait --wait-timeout 190 dsbeta
  recovery run --rm -T check source
  recovery stop dsbeta
  recovery run --rm -T offline
  recovery up -d --wait --wait-timeout 190 restored
  recovery run --rm -T check verify
)
