#!/bin/bash
# Run only inside the disposable QEMU guest described in docs/raid-snapshots.md.
set -euo pipefail

# given
[[ $(cat /sys/class/dmi/id/sys_vendor) == QEMU ]]
disk=/dev/disk/by-id/md-uuid-11111111:22222222:33333333:44444444
tool=/var/lib/homelab-raid/raid.py
here=$(dirname "$0")

wait_reader() {
    for _ in {1..40}; do
        if [[ $(docker inspect -f '{{.State.Running}}' reader) == true ]]; then
            return 0
        fi
        sleep 0.25
    done
    return 1
}

case "${1:-}" in
    install)
        [[ -b $disk && ! -e $tool ]]
        systemctl start mnt-data.mount
        wait_reader
        [[ $(docker exec reader cat /data/before) == before ]]
        # when
        python3 "$here/raid.py" install --vm
        # then
        [[ $(findmnt -rnM /mnt/data -o SOURCE) == /dev/mapper/homelab-data ]]
        docker exec reader sh -c 'echo after > /data/after'
        [[ $(cat /mnt/data/after) == after ]]
        ;;
    boot)
        # when
        systemctl is-active mnt-data.mount
        wait_reader
        # then
        [[ $(findmnt -rnM /mnt/data -o SOURCE) == /dev/mapper/homelab-data ]]
        [[ $(docker exec reader cat /data/after) == after ]]
        [[ $(docker exec reader cat /data/before) == before ]]
        systemctl show 'systemd-fsck@dev-mapper-homelab\x2ddata.service' -p After | grep -F homelab-origin.service
        ;;
    missing)
        # when
        for _ in {1..40}; do
            if systemctl is-failed --quiet homelab-origin.service; then break; fi
            sleep 1
        done
        # then
        systemctl is-failed homelab-origin.service
        [[ ! -e /dev/mapper/homelab-data ]]
        [[ $(docker inspect -f '{{.State.Running}}' reader) == false ]]
        [[ $(docker inspect -f '{{.State.Running}}' dns) == true ]]
        if mountpoint -q /mnt/data; then exit 1; fi
        ;;
    rollback)
        [[ -b $disk && -f $tool ]]
        python3 -c 'import json, sys; sys.exit(json.load(open("/var/lib/homelab-raid/state.json"))["lab"] is not True)'
        wait_reader
        # when
        python3 "$tool" rollback --maintenance
        # then
        [[ ! -e $tool ]]
        bash "$0" direct
        ;;
    direct)
        # when
        wait_reader
        # then
        [[ ! -e /dev/mapper/homelab-data ]]
        expected=$(lsblk -dnro MAJ:MIN "$disk")
        [[ -n $expected && $(findmnt -rnM /mnt/data -o MAJ:MIN) == "$expected" ]]
        checksum=$(sha256sum </opt/before)
        [[ $(sha256sum </etc/fstab) == "$checksum" ]]
        [[ $(docker inspect -f '{{.HostConfig.RestartPolicy.Name}}' reader) == unless-stopped ]]
        [[ $(docker exec reader cat /data/before) == before ]]
        [[ $(docker exec reader cat /data/after) == after ]]
        ;;
    *) exit 2 ;;
esac
