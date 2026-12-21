#!/usr/bin/python3
"""Switch the homelab ext4 mount to a snapshot origin or restore direct access."""

import fcntl
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

STATE = Path("/var/lib/homelab-raid")
FSTAB = Path("/etc/fstab")
UNITS = Path("/etc/systemd/system")
NAME = "homelab-data"
DM = Path("/dev/mapper") / NAME
MOUNT = "mnt-data.mount"
ORIGIN = "homelab-origin.service"
TEMPLATE = "homelab-data@.service"
HELPER = STATE / "raid.py"
FSCK_DIR = r"systemd-fsck@dev-mapper-homelab\x2ddata.service.d"
FSCK_CONF = FSCK_DIR + "/homelab.conf"
MD_UUID = "41e941cc:8a8b9ec8:5a1a63ac:781fef32"
FS_UUID = "a79a98a0-9b7d-4749-8508-1c0e68006b3d"
SERIALS = {"WVX10XE1", "WVX14BCK"}
EXPECTED = {
    "backrest",
    "filebrowser",
    "homepage",
    "jellyfin",
    "librarium",
    "navidrome",
    "opds-generator",
    "opml-generator",
    "samba",
    "stash",
    "syncthing",
    "transmission",
    "transmission-omg",
    "ttrpg-map-viewer",
    "glances",
}


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def run(*args):
    return subprocess.check_output(args, text=True).strip()


def write(dest, content):
    with tempfile.NamedTemporaryFile(dir=dest.parent, mode="w", delete=False) as tmp:
        tmp.write(content)
        tmp.flush()
        os.fchmod(tmp.fileno(), dest.stat().st_mode & 0o777 if dest.exists() else 0o644)
        os.fsync(tmp.fileno())
    os.replace(tmp.name, dest)
    os.sync()


def devno(device):
    n = device.stat().st_rdev
    return f"{os.major(n)}:{os.minor(n)}"


def check_fs(device):
    for field, value in (("TYPE", "ext4"), ("UUID", FS_UUID)):
        require(
            run("blkid", "-p", "-s", field, "-o", "value", device) == value,
            f"Unexpected {field} on {device}",
        )


def array(maintenance=False):
    disk = Path("/dev/disk/by-id/md-uuid-" + MD_UUID).resolve(strict=True)
    root = Path("/sys/block") / disk.name
    md = root / "md"
    require(
        (md / "uuid").read_text().strip().replace("-", "") == MD_UUID.replace(":", ""), "Wrong RAID UUID"
    )
    require(
        (md / "level").read_text().strip() == "raid1" and (md / "raid_disks").read_text().strip() == "2",
        "Unexpected RAID layout",
    )
    serials = {run("lsblk", "-dnro", "SERIAL", "/dev/" + d.name) for d in (root / "slaves").iterdir()}
    require(
        serials == SERIALS and (md / "degraded").read_text().strip() == "0",
        "Wrong members or degraded RAID",
    )
    if maintenance:
        require((md / "sync_action").read_text().strip() == "idle", "RAID busy")
    return disk


def check_table(disk):
    table = ["0", run("blockdev", "--getsz", disk), "snapshot-origin", devno(disk)]
    require(run("dmsetup", "table", NAME).split() == table, "Unexpected origin table")
    require(
        run("dmsetup", "info", "-c", "--noheadings", "-o", "suspended", NAME) == "Active",
        "Origin suspended",
    )


def unused(device):
    key = devno(device)
    require(not any((Path("/sys/dev/block") / key / "holders").iterdir()), "Device has holders")
    for info in Path("/proc").glob("[0-9]*/mountinfo"):
        try:
            require(
                all(
                    line.split()[2] != key
                    for line in info.read_bytes().decode(errors="replace").splitlines()
                ),
                f"{device} still mounted in {info}",
            )
        except (FileNotFoundError, ProcessLookupError):
            continue


def mounted(device):
    require(
        run("findmnt", "-rnM", "/mnt/data", "-o", "MAJ:MIN,FSTYPE,FSROOT") == f"{devno(device)} ext4 /",
        "Wrong /mnt/data mount",
    )
    require("rw" in run("findmnt", "-rnM", "/mnt/data", "-o", "OPTIONS").split(","), "Read-only RAID")
    check_fs(device)


def origin_up():
    for _ in range(100):
        if Path("/dev/disk/by-id/md-uuid-" + MD_UUID).is_block_device():
            break
        time.sleep(0.2)
    disk = array()
    if not DM.exists():
        unused(disk)
        check_fs(disk)
        run(
            "dmsetup",
            "create",
            NAME,
            "--table",
            f"0 {run('blockdev', '--getsz', disk)} snapshot-origin {devno(disk)}",
        )
    check_table(disk)
    check_fs(DM)


def only_origin(disk):
    holders = {p.name for p in (Path("/sys/block") / disk.name / "holders").iterdir()}
    require(holders == {DM.resolve().name}, "Unexpected RAID holder, check snapshots")


def origin_down():
    if DM.exists():
        disk = array()
        check_table(disk)
        only_origin(disk)
        unused(DM)
        run("dmsetup", "remove", NAME)


def inventory():
    ids = run("docker", "ps", "-aq").split()
    require(ids, "No containers found")
    result = {}
    for c in json.loads(run("docker", "inspect", *ids)):
        if not any(
            Path(m["Source"]).resolve() in (Path("/"), Path("/mnt"))
            or Path(m["Source"]).resolve().is_relative_to("/mnt/data")
            for m in c["Mounts"]
            if m.get("Source")
        ):
            continue
        name = c["Name"].lstrip("/")
        require(
            name in EXPECTED and c["State"]["Status"] in ("running", "exited"),
            f"Review container {name}",
        )
        result[name] = {
            "id": c["Id"],
            "running": c["State"]["Running"],
            "policy": c["HostConfig"]["RestartPolicy"]["Name"],
        }
    require(result.keys() == EXPECTED, f"Inventory changed: {result.keys() ^ EXPECTED}")
    return result


def unit(name):
    return f"homelab-data@{name}.service"


def check_idle():
    for name in (
        "homelab-cold-first.service",
        "homelab-cold.service",
        "homelab-cold.timer",
        "agent-vm-backup.service",
        "agent-vm-backup.timer",
    ):
        require(
            run("systemctl", "show", "-p", "ActiveState", "--value", name) in ("inactive", "failed"),
            f"Pause {name} before maintenance",
        )


def changed_fstab(original):
    lines = original.splitlines(keepends=True)
    targets = [i for i, line in enumerate(lines) if line.split("#")[0].split()[1:2] == ["/mnt/data"]]
    require(len(targets) == 1, "Expected one data mount")
    i = targets[0]
    require(
        lines[i].split()
        == [
            "UUID=" + FS_UUID,
            "/mnt/data",
            "ext4",
            "defaults,noatime,nofail,x-systemd.device-timeout=30",
            "0",
            "2",
        ],
        "Review fstab",
    )
    lines[i] = (
        f"{DM} /mnt/data ext4 defaults,noatime,nofail,x-systemd.device-timeout=30,x-systemd.requires={ORIGIN} 0 2\n"
    )
    return "".join(lines)


def start_mount(device):
    run("systemctl", "daemon-reload")
    run("systemctl", "start", MOUNT)
    mounted(device)


def install(lab):
    require(not os.path.lexists(STATE) and not os.path.lexists(DM), "Existing installation or mapper")
    require(not FSTAB.is_symlink() and FSTAB.is_file(), "Expected a regular fstab")
    require(STATE.parent.stat().st_dev != Path("/mnt/data").stat().st_dev, "Recovery must be off RAID")
    check_idle()
    disk = array(True)
    mounted(disk)
    require(not any((Path("/sys/block") / disk.name / "holders").iterdir()), "Unexpected holder")
    require(
        run("docker", "info", "--format", "{{.LiveRestoreEnabled}}") == "false", "Live restore enabled"
    )
    containers = inventory()
    require(all(c["policy"] == "unless-stopped" for c in containers.values()), "Review restart policies")
    original = FSTAB.read_text()
    updated = changed_fstab(original)
    files = {name: Path(__file__).with_name(name).read_text() for name in (ORIGIN, TEMPLATE)}
    for name in files:
        require(
            not os.path.lexists(UNITS / name) and not (UNITS / (name + ".d")).exists(),
            f"Unit already exists: {name}",
        )
    require(not os.path.lexists(UNITS / FSCK_DIR), "Review existing fsck overrides")
    files[FSCK_CONF] = f"[Unit]\nRequires={ORIGIN}\nAfter={ORIGIN}\n"
    run("modprobe", "dm_snapshot")
    STATE.mkdir(mode=0o700)
    write(HELPER, Path(__file__).read_text())
    write(STATE / "fstab", original)
    write(STATE / "state.json", json.dumps({"lab": lab, "containers": containers, "files": files}))
    print("Recovery files saved in", STATE, flush=True)
    for c in containers.values():
        run("docker", "update", "--restart=no", c["id"])
    active = [name for name, c in containers.items() if c["running"]]
    if active:
        run("docker", "stop", "-t", "60", *active)
    run("systemctl", "stop", MOUNT)
    unused(disk)
    (UNITS / FSCK_DIR).mkdir()
    for name, content in files.items():
        write(UNITS / name, content)
    write(FSTAB, updated)
    start_mount(DM)
    check_table(disk)
    run("findmnt", "--verify")
    run(
        "systemd-analyze",
        "verify",
        "--man=no",
        "/run/systemd/generator/mnt-data.mount",
        UNITS / ORIGIN,
        UNITS / TEMPLATE,
    )
    if active:
        run("systemctl", "enable", "--now", *map(unit, active))
    for _ in range(40):
        if {k for k, v in inventory().items() if v["running"]} == set(active):
            return
        time.sleep(0.25)
    raise RuntimeError("Verify container startup")


def rollback(state):
    check_idle()
    disk = array(True)
    original = (STATE / "fstab").read_text()
    require(FSTAB.read_text() in (original, changed_fstab(original)), "fstab drift, review manually")
    for name, content in state["files"].items():
        dest = UNITS / name
        require(
            not os.path.lexists(dest) or (not dest.is_symlink() and dest.read_text() == content),
            f"Unit changed: {name}",
        )
    saved = state["containers"]
    current = inventory()
    require(all(current[n]["id"] == c["id"] for n, c in saved.items()), "Container replaced")
    if DM.exists():
        check_table(disk)
        require(
            not any((Path("/sys/block") / DM.resolve().name / "holders").iterdir()),
            "Close the snapshot before rollback",
        )
        only_origin(disk)
    if (UNITS / TEMPLATE).exists():
        run("systemctl", "disable", "--now", *map(unit, saved))
    if DM.exists():
        if os.path.ismount("/mnt/data"):
            mounted(DM)
            run("systemctl", "stop", MOUNT)
        run("systemctl", "stop", ORIGIN)
        origin_down()
    if not os.path.ismount("/mnt/data"):
        unused(disk)
        check_fs(disk)
    else:
        mounted(disk)
    write(FSTAB, original)
    for name in state["files"]:
        (UNITS / name).unlink(missing_ok=True)
    if (UNITS / FSCK_DIR).is_dir():
        (UNITS / FSCK_DIR).rmdir()
    start_mount(disk)
    for c in saved.values():
        run("docker", "update", "--restart=" + c["policy"], c["id"])
        if c["running"]:
            run("docker", "start", c["id"])
    require(inventory() == saved, "Review restored Docker state")
    STATE.rename(STATE.with_name("homelab-raid.saved-" + str(time.time_ns())))


def main():
    args = sys.argv[1:]
    require(os.geteuid() == 0, "root required")
    require(
        args
        in (
            ["install", "--maintenance"],
            ["install", "--vm"],
            ["rollback", "--maintenance"],
            ["up"],
            ["down"],
            ["check"],
        ),
        "Use install --maintenance, install --vm or rollback --maintenance",
    )
    action = args[0]
    if action in ("install", "rollback"):
        with Path("/run/homelab-raid.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            execute(action, args)
    else:
        execute(action, args)


def execute(action, args):
    global MD_UUID, FS_UUID, SERIALS, EXPECTED
    state = None if action == "install" else json.loads((STATE / "state.json").read_text())
    lab = args[-1] == "--vm" if state is None else state["lab"]
    if lab:
        require(Path("/sys/class/dmi/id/sys_vendor").read_text().strip() == "QEMU", "VM only")
        MD_UUID = "11111111:22222222:33333333:44444444"
        FS_UUID = "11111111-2222-3333-4444-555555555555"
        SERIALS = {"TESTONE", "TESTTWO"}
        EXPECTED = {"reader"}
    if action == "install":
        install(lab)
    elif action == "rollback":
        rollback(state)
    elif action == "up":
        origin_up()
    elif action == "down":
        origin_down()
    else:
        check_table(array())
        mounted(DM)


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, subprocess.CalledProcessError) as error:
        sys.exit(f"Stopped: {error}. Check mount and saved state in {STATE} before continuing.")
