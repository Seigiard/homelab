#!/usr/bin/env python3
"""Keep the three latest accepted trees on the cold disk."""

import datetime
import fcntl
import json
import os
import re
import runpy
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
storage = runpy.run_path(str(HERE / "cold-finish-first.py"))
BASE, MOUNT, SOURCE = (storage[k] for k in ("BASE", "MOUNT", "SOURCE"))
require_device = storage["require_device"]
require = storage["require"]
KEEP = 3
WEBHOOK = "http://127.0.0.1:8123/api/webhook/homelab-container-drift"


def replace(path, text):
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", delete=False) as tmp:
        tmp.write(text + "\n")
        tmp.flush()
        os.fsync(tmp.fileno())
    os.replace(tmp.name, path)
    fd = os.open(path.parent, os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def accepted(base):
    current = (base / "verified").read_text().strip()
    history = base / "previous-versions"
    stamps = history.read_text().splitlines() if history.exists() else []
    # A crash between the history write and the verified update leaves current in both.
    if not stamps or stamps[-1] != current:
        stamps.append(current)
    require(
        stamps == sorted(set(stamps)) and all(re.fullmatch(r"[0-9]{8}T[0-9]{6}Z", s) for s in stamps),
        "Invalid version history",
    )
    return stamps


def record(base, stamp, mode):
    stamps = accepted(base)
    require(stamps[-1] < stamp, "Version out of order")
    replace(base / "previous-versions", "\n".join(stamps))
    replace(base / "verified", stamp)
    if mode in ("full", "full-with-changes"):
        replace(base / "last-full", datetime.date.today().isoformat())


def check_space(source, previous, options):
    stats = subprocess.check_output(
        [*options, "--dry-run", "--stats", "--", str(source) + "/", str(previous) + "/"],
        text=True,
        env={**os.environ, "LC_ALL": "C"},
    )

    def number(field):
        match = re.search("^" + field + r": ([0-9,]+)", stats, re.MULTILINE)
        require(match, "Missing rsync statistics")
        return int(match[1].replace(",", ""))

    fs = os.statvfs(previous)
    needed = number("Total transferred file size")
    require(fs.f_bavail * fs.f_frsize >= needed + 10 * 1024**3, "Insufficient backup disk space")
    require(fs.f_favail >= number("Number of files") + 1024, "Insufficient backup disk inodes")


def copy_version(source, disk, base, stamp):
    prev = (base / "verified").read_text().strip()
    require(re.fullmatch(r"[0-9]{8}T[0-9]{6}Z", prev) and prev < stamp, "Invalid previous version")
    previous = disk / prev
    require(
        previous.resolve() == previous and all((previous / f).is_dir() for f in storage["FOLDERS"]),
        "Missing previous tree",
    )
    target = disk / stamp
    require(not os.path.lexists(target), "Version already exists")
    stage = disk / ("." + stamp)
    stage.mkdir(mode=0o700)
    started = base / (stamp + ".started")
    report = base / (stamp + ".json")
    options = [
        "rsync",
        "-aHAXxS",
        "--numeric-ids",
        "--modify-window=-1",
    ]
    check_space(source, previous, options)
    cmd = [
        *options,
        "--link-dest=" + str(previous),
        "--",
        str(source) + "/",
        str(stage) + "/",
    ]
    replace(started, datetime.datetime.now().astimezone().isoformat())
    print("copy", stamp, flush=True)
    with (base / (stamp + ".log")).open("xb") as log:
        proc = subprocess.run(cmd, check=False, stdout=log, stderr=log)
        require(proc.returncode in (0, 24), f"Copy failed ({proc.returncode})")
        mode = subprocess.check_output(
            [
                sys.executable,
                "-I",
                HERE.parent / "bounded/cold-full-check.py",
                base / "last-full",
                source,
                stage,
                "--previous",
                previous,
                "--live-since",
                started,
                "--report",
                report,
            ],
            text=True,
            stderr=log,
        ).strip()
    require(
        mode in ("full", "incremental", "full-with-changes", "incremental-with-changes"),
        "Unexpected verification result",
    )
    if proc.returncode == 24:
        print("Source files vanished during copy, see protected log", flush=True)
        mode = mode.removesuffix("-with-changes") + "-with-changes"
    storage["restore"](source, stage, base)
    if disk == MOUNT:
        storage["check_source"]()
        require(
            storage["read"]("findmnt", "-rnM", disk, "-o", "UUID") == storage["UUID"], "Mount changed"
        )
    subprocess.run(["sync", "-f", disk], check=True)
    stage.rename(target)
    subprocess.run(["sync", "-f", disk], check=True)
    return mode


def rotate(disk, base, mount):
    stamps = accepted(base)
    if len(stamps) <= KEEP:
        return
    with mount():
        if disk == MOUNT:
            require(
                storage["read"]("findmnt", "-rnR", "-M", disk, "-o", "TARGET") == str(disk),
                "Nested backup mount",
            )
        require(shutil.rmtree.avoids_symlink_attacks, "Unsafe recursive removal")
        for stamp in stamps:
            tree = disk / stamp
            if stamp in stamps[:-KEEP] and not os.path.lexists(tree):
                continue
            require(
                tree.resolve() == tree and tree.is_dir() and tree.stat().st_dev == disk.stat().st_dev,
                "Unsafe version directory",
            )
            if stamp in stamps[-KEEP:]:
                require(
                    all((tree / f).is_dir() and not (tree / f).is_symlink() for f in storage["FOLDERS"]),
                    "Unsafe retained version",
                )
        for stamp in stamps[:-KEEP]:
            tree = disk / stamp
            if tree.exists():
                shutil.rmtree(tree)
                print("removed", stamp, flush=True)
    replace(base / "previous-versions", "\n".join(stamps[-KEEP:-1]))


def publish(source, disk, base, stamp, mount):
    with mount():
        mode = copy_version(source, disk, base, stamp)
    record(base, stamp, mode)
    rotate(disk, base, mount)
    return mode


def backup():
    with (Path("/run/lock") / "homelab-cold.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        stamp = datetime.datetime.now(datetime.UTC).strftime("%Y%m%dT%H%M%SZ")
        mode = publish(SOURCE, MOUNT, BASE, stamp, storage["backup_disk"])
        report = BASE / (stamp + ".json")
        count = len(json.loads(report.read_text())) if report.exists() else 0
        print("verified", stamp, mode, "deferred", count, "unmounted result=0", flush=True)
        if mode.endswith("-with-changes"):
            notify(
                f"Копия сохранена. Изменения во время копирования, отложено путей {count}. См. журнал."
            )


def notify(message):
    data = json.dumps({"container": "RAID backup", "event": "backup", "message": message})
    subprocess.run(
        [
            "curl",
            "-fsS",
            "--max-time",
            "15",
            "--connect-timeout",
            "5",
            "-o",
            "/dev/null",
            "-H",
            "Content-Type: application/json",
            "--data",
            data,
            WEBHOOK,
        ],
        check=True,
    )


if __name__ == "__main__":
    os.umask(0o077)
    if sys.argv[1:] == ["--notify"]:
        if os.environ["SERVICE_RESULT"] != "success":
            notify("Ошибка резервирования RAID. Проверьте диск, свободное место и журнал homelab-cold.")
    elif sys.argv[1:] == ["--test-notification"]:
        notify("Тест оповещений резервного копирования RAID. Расписание — среда, 01:00.")
    elif not sys.argv[1:]:
        backup()
    else:
        sys.exit("Unknown option")
