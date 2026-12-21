#!/bin/bash
# Disposable QEMU guest only. The blank third disk is destroyed.
set -euo pipefail

# given
[[ $(cat /sys/class/dmi/id/sys_vendor) == QEMU ]]
python3 -c 'import json, sys; sys.exit(json.load(open("/var/lib/homelab-raid/state.json"))["lab"] is not True)'
bash "$(dirname "$0")/vm-check.sh" boot
origin=homelab-data
md=/dev/disk/by-id/md-uuid-11111111:22222222:33333333:44444444
cold=/dev/disk/by-id/virtio-TESTCOLD
size=$(blockdev --getsz "$md")
[[ $(dmsetup table "$origin") == "0 $size snapshot-origin $(lsblk -dnro MAJ:MIN "$md")" ]]
phase=${1:?scenario}
check_write() {
    timeout 15 docker exec reader sh -c 'echo "$1" | dd of=/data/marker conv=fsync' sh "$1"
    [[ $(cat /mnt/data/marker) == "$1" ]]
}
if [[ $phase == verify-* ]]; then
    [[ $(docker exec reader cat /data/marker) == "${phase#verify-}" ]]
    sha256sum -c /opt/expected
    grep -F '[UU]' /proc/mdstat
    exit 0
fi
case "$phase" in
    overflow|error|unplug|delay|kill|stall|stall-local) ;;
    *) exit 2 ;;
esac
[[ -b $cold && $(blockdev --getsz "$cold") == 327680 ]]
[[ $(blkid -p "$cold" || echo "empty-$?") == empty-2 ]]
dmsetup create lab-cold --table "0 327680 linear $cold 0"
mkfs.ext4 -q /dev/mapper/lab-cold
mkdir /mnt/cold /mnt/view
mount /dev/mapper/lab-cold /mnt/cold
cow=/mnt/cold/cow
if [[ $phase == stall-local ]]; then cow=/opt/cow; fi
fallocate -l 16M "$cow"
sync "$cow"
loop=$(losetup --find --show --direct-io=on "$cow")
[[ $(losetup -ln --raw -O DIO "$loop") == 1 ]]
dd if=/dev/urandom of=/mnt/data/live bs=1M count=40 conv=fsync status=none
cp /mnt/data/live /opt/reference
sha256sum /mnt/data/live >/opt/original
table="0 $size snapshot $md $loop N 128"
attach() {
    dmsetup suspend "$origin"
    dmsetup create lab-view --readonly --table "$table"
    dmsetup resume "$origin"
}
detach() {
    dmsetup suspend "$origin"
    dmsetup remove lab-view
    dmsetup resume "$origin"
}
snapshot_status() {
    dmsetup status lab-view
}
overwrite() {
    dd if=/dev/zero of=/opt/reference bs=1M count="$1" seek="$2" conv=notrunc status=none
    timeout 25 dd if=/dev/zero of=/mnt/data/live bs=1M count="$1" seek="$2" conv=notrunc,fsync status=none
}
crash() {
    local point=$1 worker writer rc
    rm -f /run/frozen /run/resumed /run/written
    cat >/run/worker <<'WORKER'
set -eu
dmsetup suspend homelab-data
case "$1" in
    created) dmsetup create lab-view --readonly --table "$2" ;;
    removed) dmsetup remove lab-view ;;
esac
echo "$$" >/run/frozen
exec sleep 30
WORKER
    cat >/run/rescue <<'RESCUE'
set -eu
[[ $(dmsetup info -c --noheadings -o suspended homelab-data) == Suspended ]]
dmsetup resume homelab-data
touch /run/resumed
RESCUE
    cat >/run/systemd/system/fault.service <<UNIT
[Service]
Type=simple
ExecStart=/bin/bash /run/worker $point "$table"
ExecStopPost=/bin/bash /run/rescue
UNIT
    systemctl daemon-reload
    if [[ $point == control ]]; then
        bash /run/worker control "$table" &
    else
        systemctl start fault
    fi
    for _ in {1..100}; do
        if [[ -s /run/frozen ]]; then break; fi
        sleep 0.05
    done
    worker=$(cat /run/frozen)
    [[ $(dmsetup info -c --noheadings -o suspended "$origin") == Suspended ]]
    (echo "$point" >/mnt/data/probe && sync /mnt/data/probe && touch /run/written) &
    writer=$!
    sleep 0.3
    [[ ! -e /run/written ]]
    kill -KILL "$worker"
    if [[ $point == control ]]; then
        rc=0
        wait "$worker" || rc=$?
        [[ $rc == 137 ]]
        sleep 1
        [[ ! -e /run/written && ! -e /run/resumed ]]
        [[ $(dmsetup info -c --noheadings -o suspended "$origin") == Suspended ]]
        echo "OBS unguarded write blocked, manual resume"
        dmsetup resume "$origin"
    else
        for _ in {1..100}; do
            if [[ -f /run/resumed && -f /run/written ]]; then break; fi
            sleep 0.05
        done
        [[ -f /run/resumed && -f /run/written ]]
        [[ $(systemctl show fault -p ExecMainStatus --value) == 9 ]]
    fi
    wait "$writer"
    [[ $(cat /mnt/data/probe) == "$point" ]]
    [[ $(dmsetup info -c --noheadings -o suspended "$origin") == Active ]]
    check_write "$point"
    echo "OBS $point writer recovered"
}

attach
mount -o ro,noload,nodev,nosuid,noexec /dev/mapper/lab-view /mnt/view
overwrite 1 0
[[ $(sha256sum /mnt/view/live | cut -d' ' -f1) == "$(cut -d' ' -f1 /opt/original)" ]]
echo "OBS healthy $(snapshot_status)"

# when
case "$phase" in
    overflow)
        overwrite 11 1
        used=$(snapshot_status | awk '{print $4}')
        echo "OBS threshold $used"
        [[ $used == */* ]]
        (( 100 * ${used%/*} >= 70 * ${used#*/} ))
        overwrite 24 12
        ;;
    error)
        dmsetup load lab-cold --table '0 327680 error'
        dmsetup resume lab-cold
        overwrite 2 4
        ;;
    unplug)
        echo EJECT-NOW
        for _ in {1..100}; do
            if [[ ! -b $cold ]]; then break; fi
            sleep 0.1
        done
        [[ ! -b $cold ]]
        overwrite 2 4
        ;;
    delay)
        dmsetup load lab-cold --table "0 327680 delay $cold 0 0 $cold 0 400"
        dmsetup resume lab-cold
        start=$(date +%s%N)
        overwrite 1 4
        elapsed=$(( ($(date +%s%N) - start) / 1000000 ))
        echo "OBS delayed write ms=$elapsed"
        (( elapsed >= 400 ))
        dmsetup load lab-cold --table "0 327680 linear $cold 0"
        dmsetup resume lab-cold
        ;;
    stall|stall-local)
        # Queue I/O below the backup filesystem, leaving the RAID itself active.
        dmsetup suspend --nolockfs lab-cold
        trap 'dmsetup resume lab-cold' EXIT
        (dd if=/dev/zero of=/mnt/cold/target bs=4096 count=1 conv=fsync status=none && touch /run/copied) &
        backup=$!
        (set -e; overwrite 1 4; touch /run/finished) &
        pending=$!
        sleep 0.3
        (sync && touch /run/all-synced) &
        global_sync=$!
        sleep 3
        [[ ! -e /run/all-synced ]]
        kill -0 "$global_sync"
        echo "OBS global sync blocked"
        [[ ! -e /run/copied ]]
        kill -0 "$backup"
        echo "OBS $phase $(snapshot_status)"
        if [[ $phase == stall ]]; then
            [[ ! -e /run/finished ]]
            kill -0 "$pending"
            echo "OBS RAID write still blocked after 3s"
        else
            [[ -f /run/finished ]]
            check_write isolated
            echo "OBS RAID write completed while backup stalled"
        fi
        dmsetup resume lab-cold
        trap - EXIT
        wait "$global_sync"
        [[ -e /run/all-synced ]]
        wait "$backup"
        wait "$pending"
        [[ -f /run/copied && -f /run/finished ]]
        ;;
    kill)
        umount /mnt/view
        detach
        crash control
        crash before-create
        [[ ! -b /dev/mapper/lab-view ]]
        crash created
        snapshot_status
        crash before-remove
        snapshot_status
        crash removed
        [[ ! -b /dev/mapper/lab-view ]]
        attach
        ;;
esac

# then
result=$(snapshot_status)
echo "OBS $phase $result"
case "$phase" in
    overflow|error|unplug)
        [[ $result == "0 $size snapshot Invalid" ]]
        if dd if=/mnt/view/live iflag=direct bs=4096 count=1 of=/dev/null 2>/run/read-error; then exit 1; fi
        grep -F 'Input/output error' /run/read-error
        ;;
    stall|stall-local|delay|kill) [[ $result == "0 $size snapshot "*/* ]] ;;
esac
if [[ $phase != kill ]]; then umount /mnt/view; fi
cmp /opt/reference /mnt/data/live
check_write during
detach
losetup -d "$loop"
umount /mnt/cold
dmsetup remove lab-cold
check_write "$phase"
cmp /opt/reference /mnt/data/live
sha256sum /mnt/data/live >/opt/expected
echo "PASS $phase"
