#!/usr/bin/env python3
"""Finish the existing first copy only after the legacy comparison found differences."""

import argparse
import datetime
import fcntl
import hashlib
import os
import runpy
import shutil
import stat
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path

BASE = Path("/var/lib/homelab-cold")
MOUNT = BASE / "disk"
SOURCE = Path("/mnt/data")
PART = Path("/dev/disk/by-id/ata-ST8000VN002-2ZM188_WPV3L1K8-part1")
UUID = "740f1f9d-0bff-4540-9a64-14d27bc85e07"
FOLDERS = ("users", "public", "backups", "appdata")


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def read(*cmd):
    return subprocess.check_output(cmd, text=True).strip()


def completed_report(base, service):
    # This particular script uses set -e and exits 1 on a nonempty comparison.
    require(
        service.get("InvocationID") == "9f6d028ee1384454a913d663f25b8ce7"
        and service.get("ActiveState") == "failed"
        and service.get("Result") == "exit-code"
        and service.get("ExecMainStatus") == "1",
        "Unexpected first-copy result",
    )
    require(
        hashlib.sha256((base / "first").read_bytes()).hexdigest()
        == "3b423dc3210df75ee8e687f87ef5592771ea1d36ed7d3eb33bcaf84d83aad83e",
        "Review changed first-copy script",
    )
    require(not (base / "verified").exists(), "Already accepted")
    report = base / "recheck.diff"
    final = base / "final.diff"
    require(report.stat().st_mtime_ns >= (base / "started").stat().st_mtime_ns, "Stale comparison")
    if report.stat().st_size:
        require(not final.exists(), "Conflicting reports")
    else:
        require(
            final.stat().st_size and final.stat().st_mtime_ns >= report.stat().st_mtime_ns,
            "No completed comparison with differences",
        )
    require(
        hashlib.sha256((base / "rsync.log").read_bytes()).hexdigest()
        == "7e3fe9b77509764fe9e0ccd9f2ed55e7f4f7a6ec9a7a7d5af29b822d3af46759",
        "Review rsync diagnostics",
    )
    return report.read_bytes()


def metadata(file):
    s = file.lstat()
    return (
        s.st_mode,
        s.st_uid,
        s.st_gid,
        s.st_mtime_ns,
        {k: os.getxattr(file, k) for k in os.listxattr(file)},
    )


def restore(source, stage, base):
    for folder in FOLDERS:
        limit = shutil.disk_usage(base).free - 8 * 1024**3
        with tempfile.TemporaryDirectory(dir=base) as tmp:
            out = Path(tmp) / folder
            for root, _, names in os.walk(stage / folder):
                for name in names:
                    file = Path(root) / name
                    info = file.lstat()
                    if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= limit:
                        continue
                    src = source / file.relative_to(stage)
                    if src.resolve() != src or not src.is_file() or metadata(src) != metadata(file):
                        continue
                    subprocess.run(["rsync", "-aAXS", "--numeric-ids", "--", file, out], check=True)
                    subprocess.run(["cmp", "--", src, out], check=True)
                    require(metadata(src) == metadata(out), "Restore metadata mismatch")
                    print("restored", folder, flush=True)
                    break
                else:
                    continue
                break
            else:
                raise RuntimeError(f"No stable restore sample for {folder}")


def check_source():
    require(
        set(read("findmnt", "-rnM", SOURCE, "-o", "SOURCE,UUID").splitlines())
        == {"/dev/md0 a79a98a0-9b7d-4749-8508-1c0e68006b3d"},
        "Unexpected source",
    )
    require(
        set(read("findmnt", "-RnM", SOURCE, "-o", "TARGET").splitlines()) == {str(SOURCE)},
        "Nested mounts",
    )
    require(
        "[2/2] [UU]" in Path("/proc/mdstat").read_text()
        and Path("/sys/block/md0/md/degraded").read_text().strip() == "0",
        "Degraded mirror",
    )
    require(all((SOURCE / f).is_dir() for f in FOLDERS), "Missing source tree")


def require_device(part, mount):
    require(
        part.is_block_device()
        and read("blkid", "-s", "UUID", "-o", "value", part) == UUID
        and read("lsblk", "-dnro", "PKNAME", part) == part.with_name(part.name[:-6]).resolve().name
        and not read("lsblk", "-dnro", "MOUNTPOINTS", part)
        and not mount.is_mount()
        and mount.resolve() == mount,
        "Unexpected backup disk",
    )


@contextmanager
def backup_disk():
    check_source()
    require_device(PART, MOUNT)
    subprocess.run(["mount", "-t", "ext4", "-o", "nodev,nosuid,noexec", PART, MOUNT], check=True)
    try:
        require(read("findmnt", "-rnM", MOUNT, "-o", "UUID") == UUID, "Wrong mount")
        yield
    finally:
        subprocess.run(["umount", MOUNT], check=True)
    require(not MOUNT.is_mount(), "Backup disk still mounted")


def restore_checkpoint():
    invocation = "f535f7f3fa674857ae83af15cd0c97de"
    stamp = "20261221T203644Z"
    log = read("journalctl", "_SYSTEMD_INVOCATION_ID=" + invocation, "-o", "cat", "--no-pager")
    require(
        "RuntimeError: No stable restore sample for backups" in log
        and "WARNING: 2 paths deferred" in log
        and hashlib.sha256((BASE / (stamp + ".json")).read_bytes()).hexdigest()
        == "cbafc7e88a7b4b5a689ee489ec381d32da1e85afcf0d73a8bfb7dec8316f694e",
        "No matching completed verification",
    )
    return stamp


def finish(restore_only):
    state = read(
        "systemctl",
        "show",
        "homelab-cold-first.service",
        "-p",
        "InvocationID,ActiveState,Result,ExecMainStatus",
    )
    completed = completed_report(BASE, dict(line.split("=", 1) for line in state.splitlines()))
    stamp = (
        restore_checkpoint()
        if restore_only
        else datetime.datetime.now(datetime.UTC).strftime("%Y%m%dT%H%M%SZ")
    )
    stage = MOUNT / ".first"
    dest = MOUNT / stamp
    with backup_disk():
        require(
            stage.resolve() == stage
            and not stage.is_mount()
            and all((stage / f).is_dir() and not (stage / f).is_symlink() for f in FOLDERS)
            and not os.path.lexists(dest),
            "Unexpected staging directory",
        )
        deferred = True
        if not restore_only:
            verify = runpy.run_path(str(Path(__file__).with_name("cold-full-check.py")))["check_live"]
            deferred = verify(SOURCE, stage, None, BASE / "started", BASE / (stamp + ".json"), completed)
        restore(SOURCE, stage, BASE)
        check_source()
        subprocess.run(["sync", "-f", MOUNT], check=True)
        stage.rename(dest)
        subprocess.run(["sync", "-f", MOUNT], check=True)
    with (BASE / "verified").open("x") as receipt:
        receipt.write(stamp + "\n")
    print("verified-with-changes" if deferred else "verified", stamp)
    print("unmounted result=0")


if __name__ == "__main__":
    os.umask(0o077)
    with open("/run/lock/homelab-cold.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        parser = argparse.ArgumentParser()
        parser.add_argument("--restore-only", action="store_true")
        finish(parser.parse_args().restore_only)
