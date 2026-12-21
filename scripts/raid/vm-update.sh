#!/bin/bash
# Disposable QEMU guest only. Preload busybox:latest and alpine:3.23.
set -euo pipefail

# given
[[ $(cat /sys/class/dmi/id/sys_vendor) == QEMU ]]
[[ -b /dev/disk/by-id/md-uuid-11111111:22222222:33333333:44444444 ]]
python3 -c 'import json, sys; sys.exit(json.load(open("/var/lib/homelab-raid/state.json"))["lab"] is not True)'
here=$(cd "$(dirname "$0")" && pwd)
bash "$here/vm-check.sh" boot
docker image inspect alpine:3.23 >/dev/null
fixture=$(mktemp -d)
trap 'rm -rf -- "$fixture"' EXIT
cd "$fixture"
mkdir -p scripts/docker scripts/lib services/reader
cp "$here"/../docker/{deploy.sh,rebuild.sh,_lib.sh} scripts/docker/
cp "$here/../lib/tui.sh" scripts/lib/
echo DATA_PATH=/mnt/data >.env
compose=services/reader/docker-compose.yml
cat >"$compose" <<'COMPOSE'
services:
  reader:
    container_name: reader
    image: alpine:3.23
    network_mode: none
    restart: unless-stopped
    pull_policy: never
    command: ["sh", "-c", "trap 'exit 0' TERM; while :; do sleep 0.3; done"]
    volumes:
      - /mnt/data:/data
COMPOSE

container_id() {
    docker inspect -f '{{.Id}}' reader
}

# when
original=$(container_id)
bash scripts/docker/deploy.sh reader
updated=$(container_id)

# then
[[ $updated != "$original" ]]
[[ $(docker exec reader cat /etc/alpine-release) == 3.23.* ]]
[[ $(docker exec reader cat /data/after) == after ]]
[[ $(docker inspect -f '{{.HostConfig.RestartPolicy.Name}}' reader) == no ]]
bash scripts/docker/deploy.sh reader
[[ $(container_id) == "$updated" ]]

# given
cat >>"$compose" <<'COMPOSE'
    healthcheck:
      test: ["CMD", "cat", "/data/before"]
      interval: 1s
      timeout: 1s
      retries: 5
COMPOSE

# when
bash scripts/docker/rebuild.sh reader
rebuilt=$(container_id)

# then
[[ $rebuilt != "$updated" ]]
[[ $(docker inspect -f '{{.State.Health.Status}}' reader) == healthy ]]
[[ $(docker inspect -f '{{.HostConfig.RestartPolicy.Name}}' reader) == no ]]

# given
cp "$compose" valid.yml
sed -i 's|alpine:3.23|127.0.0.1:5999/unavailable:latest|;s/pull_policy: never/pull_policy: always/' "$compose"

# when
if bash scripts/docker/rebuild.sh reader >pull.log 2>&1; then exit 1; fi

# then
grep -i 'connection refused' pull.log
[[ $(container_id) == "$rebuilt" ]]
[[ $(docker exec reader cat /data/before) == before ]]

# given
sed 's|/mnt/data:|/mnt/data/unexpected:|' valid.yml >"$compose"

# when
if bash scripts/docker/deploy.sh reader >bind.log 2>&1; then exit 1; fi

# then
grep -F 'Review RAID bindings' bind.log
[[ ! -e /mnt/data/unexpected ]]
[[ $(container_id) == "$rebuilt" ]]
[[ $(docker exec reader cat /data/after) == after ]]

# given
docker exec reader sh -c 'echo original >/tmp/rollback-marker'
for failure in missing exit unhealthy timeout; do
    sed 's|alpine:3.23|busybox:latest|' valid.yml >"$compose"
    command=deploy
    case "$failure" in
        missing) sed -i 's|^    command:.*|    command: ["/missing-program"]|' "$compose" ;;
        exit) sed -i 's|^    command:.*|    command: ["sh", "-c", "sleep 1; exit 42"]|' "$compose" ;;
        timeout)
            sed -i 's|^      test:.*|      test: ["CMD", "false"]|;s/retries: 5/retries: 120/' "$compose"
            ;;
        unhealthy)
            sed -i 's|^      test:.*|      test: ["CMD", "false"]|;s/retries: 5/retries: 2/' "$compose"
            command=rebuild
            ;;
    esac

    # when
    if bash "scripts/docker/$command.sh" reader >"$failure.log" 2>&1; then exit 1; fi

    # then
    grep -F "previous container ${rebuilt:0:12} restored" "$failure.log"
    [[ $(container_id) == "$rebuilt" ]]
    [[ $(docker inspect -f '{{.State.Health.Status}}' reader) == healthy ]]
    [[ $(docker exec reader cat /tmp/rollback-marker) == original ]]
    [[ $(docker exec reader cat /data/after) == after ]]
    [[ $(docker ps -a --filter 'name=^/reader' --format '{{.Names}}') == reader ]]
    systemctl is-active --quiet homelab-data@reader.service
done
journalctl -u homelab-data@reader -o cat | grep -F 'reader startup timed out'
