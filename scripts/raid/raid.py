#!/usr/bin/python3
"""Switch the homelab ext4 mount to a snapshot origin or restore direct access."""

import errno
import fcntl
import grp
import http.client
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

STATE = Path("/var/lib/homelab-raid")
MANAGED = STATE / "managed"
PARENT = "xyz.1218217.homelab.raid-parent"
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
    parent = os.open(dest.parent, os.O_DIRECTORY)
    try:
        os.fsync(parent)
    finally:
        os.close(parent)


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
            try:
                mounts = info.read_bytes()
            except OSError as error:
                if error.errno != errno.EINVAL:
                    raise
                # A task can lose its mount namespace during exit before /proc/PID disappears.
                # If it still has a namespace, require a successful second read.
                os.readlink(info.parent / "ns/mnt")
                mounts = info.read_bytes()
            require(
                all(line.split()[2] != key.encode() for line in mounts.splitlines()),
                f"{device} still mounted in {info}",
            )
        except (FileNotFoundError, ProcessLookupError):
            continue


def check_mountpoint(device):
    require(
        run("findmnt", "-rnM", "/mnt/data", "-o", "MAJ:MIN,FSTYPE,FSROOT") == f"{devno(device)} ext4 /",
        "Wrong /mnt/data mount",
    )
    require("rw" in run("findmnt", "-rnM", "/mnt/data", "-o", "OPTIONS").split(","), "Read-only RAID")


def mounted(device):
    check_mountpoint(device)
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


def data_binds(items):
    result = []
    for item in items:
        if item.get("Type", item.get("type")) != "bind":
            continue
        src = Path(item.get("Source", item.get("source"))).resolve()
        if src in (Path("/"), Path("/mnt")) or src.is_relative_to("/mnt/data"):
            result.append(
                [
                    str(src),
                    item.get("Destination", item.get("target")),
                    item.get("RW", not item.get("read_only", False)),
                ]
            )
    return sorted(result)


def inspect_container(name):
    return json.loads(run("docker", "container", "inspect", name))[0]


def check_identity(c, name, previous):
    labels = c["Config"]["Labels"] or {}
    require(
        c["Name"] == "/" + name and c["HostConfig"]["RestartPolicy"]["Name"] == "no",
        f"Wrong name or restart policy for {name}",
    )
    if c["Id"] != previous:
        require(
            labels.get(PARENT) == previous
            and labels.get("com.docker.compose.project") == name
            and labels.get("com.docker.compose.service") == name,
            f"Untracked replacement of {name}",
        )


def parked(name, previous):
    return f"{name}-previous-{previous[:12]}"


def verify_parked(name, previous):
    old = inspect_container(previous)
    require(
        old["Name"] == "/" + parked(name, previous)
        and not old["State"]["Running"]
        and old["HostConfig"]["RestartPolicy"]["Name"] == "no",
        "Previous container changed",
    )
    return old


def accept_container(name, saved):
    receipt = STATE / (name + ".id")
    previous = receipt.read_text().strip()
    c = inspect_container(name)
    check_identity(c, name, previous)
    require(data_binds(c["Mounts"]) == saved["binds"], f"Changed RAID bindings for {name}")
    if previous != c["Id"]:
        old = verify_parked(name, previous)
        require(data_binds(old["Mounts"]) == saved["binds"], "Previous RAID bindings changed")
        write(
            STATE / (name + ".trial"),
            json.dumps({"invocation": os.environ["INVOCATION_ID"], "old": previous, "new": c["Id"]}),
        )
    return c["Id"]


def trial_result(name, confirm):
    trial = STATE / (name + ".trial")
    if not trial.exists():
        return
    record = json.loads(trial.read_text())
    if record["invocation"] != os.environ["INVOCATION_ID"]:
        return
    previous, candidate = record["old"], record["new"]
    receipt = STATE / (name + ".id")
    if receipt.read_text().strip() != previous:
        return
    verify_parked(name, previous)
    if confirm:
        deadline = time.monotonic() + 60
        stable_since = None
        while time.monotonic() < deadline:
            current = inspect_container(name)
            require(current["Id"] == candidate, "Container changed during probation")
            state = current["State"]
            require(
                not state.get("Error") and state["Status"] in ("created", "running"),
                f"{name} exited during startup",
            )
            health = state.get("Health", {}).get("Status")
            require(health != "unhealthy", f"{name} failed its healthcheck")
            if state["Running"]:
                if stable_since is None:
                    stable_since = time.monotonic()
                if time.monotonic() - stable_since >= 5 and health in (None, "healthy"):
                    mounted(DM)
                    write(receipt, candidate + "\n")
                    trial.unlink()
                    run("docker", "rm", previous)
                    return
            time.sleep(0.5)
        raise RuntimeError(f"{name} startup timed out")

    # A failed ExecStartPost skips ExecStop. Never allow two writers on the same data.
    current = inspect_container(name)
    require(current["Id"] == candidate, "Refusing to stop a different container")
    if current["State"]["Running"]:
        run("docker", "stop", "-t", "60", candidate)
    run("docker", "rm", candidate)
    run("docker", "rename", previous, name)
    trial.unlink()
    print(f"Restored {name} {previous[:12]} after startup failure", flush=True)


class DockerSocket(http.client.HTTPConnection):
    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(30)
        self.sock.connect("/var/run/docker.sock")


def create_candidate(name, temporary, config_hash, old):
    # Compose removes its predecessor during recreate. Ask it to resolve a separate,
    # never-started template, then create the real service with its original project labels.
    config = temporary["Config"]
    labels = config["Labels"]
    labels["com.docker.compose.project"] = name
    labels["com.docker.compose.config-hash"] = config_hash
    if config["Hostname"] == temporary["Id"][:12]:
        config["Hostname"] = ""
    host = temporary["HostConfig"]
    networks = temporary["NetworkSettings"]["Networks"]
    for endpoint in networks.values():
        if endpoint.get("Aliases"):
            endpoint["Aliases"] = [
                alias for alias in endpoint["Aliases"] if alias != temporary["Name"][1:]
            ]
    # Image-declared anonymous volumes must follow the service across upgrades.
    volumes = {m["Destination"] for m in temporary["Mounts"] if m["Type"] == "volume"}
    for mount in old["Mounts"]:
        if mount["Type"] == "volume" and mount["Destination"] in volumes:
            host["Binds"] = (host.get("Binds") or []) + [
                mount["Name"] + ":" + mount["Destination"] + ("" if mount["RW"] else ":ro")
            ]
    payload = {**config, "HostConfig": host, "NetworkingConfig": {"EndpointsConfig": networks}}
    version = run("docker", "version", "--format", "{{.Server.APIVersion}}")
    conn = DockerSocket("localhost")
    try:
        conn.request(
            "POST",
            f"/v{version}/containers/create?name={name}-next-{old['Id'][:12]}",
            json.dumps(payload),
            {"Content-Type": "application/json"},
        )
        response = conn.getresponse()
        result = json.loads(response.read())
        require(response.status == 201, f"Cannot prepare {name}: {result.get('message')}")
        return result["Id"]
    finally:
        conn.close()


def switch(name, previous, candidate):
    try:
        run("docker", "stop", "-t", "60", previous)
        run("docker", "rename", previous, parked(name, previous))
        try:
            run("docker", "rename", candidate, name)
        except subprocess.CalledProcessError:
            run("docker", "rename", previous, name)
            raise
    except subprocess.CalledProcessError:
        if inspect_container(candidate)["Name"] != "/" + name:
            run("docker", "rm", candidate)
        raise


def wait_for_result(name, previous, candidate):
    deadline = time.monotonic() + 165
    while time.monotonic() < deadline:
        ids = run("docker", "ps", "-aq", "--no-trunc", "--filter", f"name=^/{name}$").split()
        if not ids:
            time.sleep(0.5)
            continue
        require(ids in ([previous], [candidate]), "Unexpected container during startup")
        try:
            current = inspect_container(ids[0])
        except subprocess.CalledProcessError:
            if ids == [candidate] and not run("docker", "ps", "-aq", "--filter", f"id={candidate}"):
                continue
            raise
        state = current["State"]
        if state["Running"] and state.get("Health", {}).get("Status", "healthy") == "healthy":
            accepted = (STATE / (name + ".id")).read_text().strip()
            if (
                accepted == current["Id"]
                and run("systemctl", "show", unit(name), "-p", "ActiveState", "--value") == "active"
            ):
                if accepted == previous:
                    raise RuntimeError(
                        f"{name} update failed, previous container {previous[:12]} restored"
                    )
                print(f"{name} started under systemd ({accepted[:12]})")
                return
        time.sleep(0.5)
    raise RuntimeError(f"Could not verify {name} after update, inspect {unit(name)}")


def check_update_mount(name):
    check_mountpoint(DM)
    for service in (MOUNT, ORIGIN, unit(name)):
        run("systemctl", "is-active", service)
    run("systemctl", "is-enabled", unit(name))


def update(name, mode, project):
    with MANAGED.open() as lock:
        fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
        require(
            name in lock.read().splitlines() and mode in ("deploy", "rebuild"), "Unknown RAID service"
        )
        check_update_mount(name)
        endpoint = run("docker", "context", "inspect", "--format", "{{.Endpoints.docker.Host}}")
        require(
            endpoint in ("unix:///var/run/docker.sock", "unix:///run/docker.sock"), "Use local Docker"
        )
        old = inspect_container(name)
        require(
            old["State"]["Running"]
            and old["State"].get("Health", {}).get("Status", "healthy") == "healthy",
            f"{name} must be running and healthy before update",
        )
        previous = (STATE / (name + ".id")).read_text().strip()
        require(previous == old["Id"], f"Unexpected current container for {name}")
        check_identity(old, name, previous)
        labels = old["Config"]["Labels"] or {}
        require(
            labels.get("com.docker.compose.project") == name
            and labels.get("com.docker.compose.service") == name,
            "Wrong Compose project",
        )
        compose_files = [
            "-f",
            project / "services" / name / "docker-compose.yml",
            "-f",
            "-",
            "--env-file",
            project / ".env",
        ]

        def invoke(*args, capture=False, parent=previous, stage=None):
            override = {"restart": "no", "labels": {PARENT: parent}}
            if stage:
                override["container_name"] = stage
            return subprocess.run(
                ["docker", "compose", "-p", stage or name, *compose_files, *args],
                input=json.dumps({"services": {name: override}}),
                text=True,
                check=True,
                stdout=subprocess.PIPE if capture else None,
            ).stdout

        resolved = json.loads(invoke("config", "--format", "json", capture=True))
        services = resolved["services"]
        require(
            all(n.get("external") for n in resolved.get("networks", {}).values())
            and not resolved.get("volumes"),
            "Review project-scoped networks and volumes",
        )
        require(set(services) == {name}, "Expected one Compose service")
        spec = services[name]
        require(
            spec.get("container_name") == name
            and spec.get("restart") == "no"
            and "restart_policy" not in spec.get("deploy", {}),
            "Review container startup settings",
        )
        binds = data_binds(old["Mounts"])
        require(binds and data_binds(spec.get("volumes", [])) == binds, "Review RAID bindings")
        # Compare with the label used for the last creation, before advancing the chain.
        if (
            mode == "deploy"
            and PARENT in labels
            and spec.get("image")
            and spec.get("pull_policy") != "always"
        ):
            desired = invoke("config", "--hash", name, capture=True, parent=labels[PARENT]).split()
            images = run("docker", "image", "ls", "--no-trunc", "--quiet", spec["image"]).split()
            same_config = desired == [name, labels.get("com.docker.compose.config-hash")]
            if same_config and images == [old["Image"]]:
                print(f"{name} already current")
                return
        prepared = []
        if mode == "rebuild":
            invoke("pull", "--ignore-buildable")
            invoke("build", "--pull")
            # A second pull could resolve a moved tag after preparation.
            prepared = ["--pull", "never", "--no-build"]
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        require(os.path.samestat(os.fstat(lock.fileno()), MANAGED.stat()), "RAID installation changed")
        check_update_mount(name)
        require(inspect_container(name)["Id"] == previous, "Container changed during preparation")
        require(
            json.loads(invoke("config", "--format", "json", capture=True))["services"] == services,
            "Compose configuration changed during preparation",
        )
        stage = f"{name}-stage-{os.urandom(6).hex()}"
        config_hash = invoke("config", "--hash", name, capture=True).split()[1]
        invoke("up", "--no-start", "--no-deps", *prepared, name, stage=stage)
        template = inspect_container(stage)
        labels = template["Config"]["Labels"]
        require(
            labels.get("com.docker.compose.project") == stage
            and labels.get("com.docker.compose.service") == name
            and template["State"]["Status"] == "created",
            "Unexpected staging container",
        )
        try:
            require(
                template["Config"]["Labels"].get(PARENT) == previous
                and template["HostConfig"]["RestartPolicy"]["Name"] == "no"
                and data_binds(template["Mounts"]) == binds,
                "Unexpected Compose template",
            )
            candidate = create_candidate(name, template, config_hash, old)
        finally:
            run("docker", "rm", "-v", template["Id"])
        try:
            new = inspect_container(candidate)
            require(
                new["Name"] == f"/{name}-next-{previous[:12]}"
                and new["Image"] == template["Image"]
                and new["State"]["Status"] == "created"
                and new["HostConfig"]["RestartPolicy"]["Name"] == "no"
                and new["Config"]["Labels"].get(PARENT) == previous
                and data_binds(new["Mounts"]) == binds,
                "Unexpected replacement",
            )
            check_update_mount(name)
            require(inspect_container(name)["Id"] == previous, "Previous container changed")
        except Exception:
            run("docker", "rm", candidate)
            raise
        switch(name, previous, candidate)
    wait_for_result(name, previous, candidate)


def inventory(allow_created=False):
    ids = run("docker", "ps", "-aq").split()
    require(ids, "No containers found")
    result = {}
    for c in json.loads(run("docker", "inspect", *ids)):
        binds = data_binds(c["Mounts"])
        if not binds:
            continue
        name = c["Name"].lstrip("/")
        require(
            name in EXPECTED
            and (
                c["State"]["Status"] in ("running", "exited")
                or (allow_created and c["State"]["Status"] == "created")
            ),
            f"Review container {name}",
        )
        result[name] = {
            "id": c["Id"],
            "binds": binds,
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
    for private in ("fstab", "state.json"):
        (STATE / private).chmod(0o600)
    write(MANAGED, "\n".join(sorted(containers)) + "\n")
    for name, item in containers.items():
        write(STATE / (name + ".id"), item["id"] + "\n")
    os.chown(STATE, 0, grp.getgrnam("docker").gr_gid)
    STATE.chmod(0o710)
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
    current = inventory(allow_created=True)
    for name, item in saved.items():
        if current[name]["id"] != item["id"]:
            item["id"] = (STATE / (name + ".id")).read_text().strip()
            require(
                current[name]["id"] == item["id"] and current[name]["binds"] == item["binds"],
                "Untracked replacement or pending update",
            )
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
    STATE.chmod(0o700)
    STATE.rename(STATE.with_name("homelab-raid.saved-" + str(time.time_ns())))


def main():
    args = sys.argv[1:]
    if len(args) == 4 and args[0] == "update":
        update(args[1], args[2], Path(args[3]).resolve())
        return
    require(os.geteuid() == 0, "root required")
    if len(args) == 2 and args[0] in ("confirm", "recover", "stop"):
        require(args[1] in MANAGED.read_text().splitlines(), "Unknown RAID consumer")
        execute(args[0], args)
        return
    if len(args) == 2 and args[0] == "check":
        with MANAGED.open() as lock:
            fcntl.flock(lock, fcntl.LOCK_SH)
            execute("check", args)
        return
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
            if action == "rollback":
                with MANAGED.open() as gate:
                    fcntl.flock(gate, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    execute(action, args)
            else:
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
    if action == "stop":
        run("docker", "stop", "-t", "60", (STATE / (args[1] + ".id")).read_text().strip())
    elif action in ("confirm", "recover"):
        trial_result(args[1], action == "confirm")
    elif action == "install":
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
        if len(args) == 2:
            require(args[1] in state["containers"], "Unknown RAID consumer")
            accept_container(args[1], state["containers"][args[1]])


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, subprocess.CalledProcessError) as error:
        sys.exit(f"Stopped: {error}. Check mount and saved state in {STATE} before continuing.")
