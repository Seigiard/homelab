#!/usr/bin/env python3
import argparse
import calendar
import datetime
import os
import re
import subprocess
import sys
from pathlib import Path


def due_date(last):
    year, month = divmod(last.year * 12 + last.month - 1 + 3, 12)
    month += 1
    return datetime.date(year, month, min(last.day, calendar.monthrange(year, month)[1]))


def changes(output):
    paths = set()
    for line in output.split(b"\n"):
        if not line:
            continue
        flags = line[:11]
        if len(line) < 13 or line[11:12] != b" " or flags[1:2] not in (b"f", b"d"):
            sys.exit("Unexpected change or deletion, staging retained for inspection")
        if flags[2:5] == b"c..":
            sys.exit("Checksum mismatch without size or time change, inspect before retry")
        name = re.sub(rb"\\#([0-7]{3})", lambda m: bytes([int(m[1], 8)]), line[12:])
        name = name.rstrip(b"/")
        if not name or name.startswith(b"/") or b".." in name.split(b"/") or b"\0" in name:
            sys.exit("Invalid path in rsync report")
        paths.add(name)
    return paths


def new_files(stage, previous):
    def fail(error):
        raise error

    for folder, _, names in os.walk(stage, onerror=fail):
        for name in names:
            file = Path(folder) / name
            relative = file.relative_to(stage)
            if file.is_symlink() or not file.is_file():
                continue
            try:
                if os.path.samestat(file.lstat(), (previous / relative).lstat()):
                    continue
            except FileNotFoundError:
                pass
            yield os.fsencode(relative)


def verify(source, stage, previous):
    def run(*options, paths=None):
        cmd = ["rsync", "-aHAXx", "--numeric-ids", "--modify-window=-1",
               "--out-format=%i %n", *options]
        payload = None
        if paths is not None:
            if not paths:
                return b""
            cmd.extend(["--files-from=-", "--from0", "--no-recursive", "--dirs"])
            payload = b"".join(name + b"\0" for name in sorted(paths))
        cmd.extend(["--", f"{source}/", f"{stage}/"])
        return subprocess.run(cmd, input=payload, stdout=subprocess.PIPE,
                              env={**os.environ, "LC_ALL": "C"}, check=True).stdout

    if previous is None:
        retry = changes(run("-nic", "--delete"))
    else:
        retry = changes(run("-nic", paths=set(new_files(stage, previous))))

    # A file can change after the checksum scan passes its directory.
    retry.update(changes(run("-ni", "--delete")))
    if not retry:
        return
    print(f"Retrying {len(retry)} changed paths once", file=sys.stderr)
    # A trailing slash or dot in --files-from also selects directory contents.
    if b"." in retry:
        retry.remove(b".")
        run("--exclude=/*")
    for item in retry:
        relative = Path(os.fsdecode(item))
        for root in (source, stage):
            target = root / relative
            if target.resolve() != target:
                sys.exit("Symlink in retry path, staging retained")
    # Replace files rather than changing metadata on a previous snapshot's inode.
    run("-IS", paths=retry)
    if run("-nic", paths=retry) or run("-ni", "--delete"):
        sys.exit("Changes remain after one retry, staging retained")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("last_success", type=Path)
    parser.add_argument("source", type=Path)
    parser.add_argument("staging", type=Path)
    parser.add_argument("--previous", type=Path)
    args = parser.parse_args()
    today = datetime.date.today()
    try:
        last = datetime.date.fromisoformat(args.last_success.read_text().strip())
    except FileNotFoundError:
        last = None
    if last and last > today:
        sys.exit("Last full verification is in the future")
    source = args.source.resolve(strict=True)
    stage = args.staging.resolve(strict=True)
    if (not source.is_dir() or not stage.is_dir() or source.samefile(stage)
            or source.is_relative_to(stage) or stage.is_relative_to(source)):
        sys.exit("Expected separate source and staging directories")
    previous = None
    if args.previous:
        previous = args.previous.resolve(strict=True)
        if (not previous.is_dir() or previous.samefile(stage)
                or previous.is_relative_to(stage) or stage.is_relative_to(previous)):
            sys.exit("Invalid previous snapshot")
    if last is None or today >= due_date(last):
        previous = None
    elif previous is None:
        sys.exit("Incremental verification requires --previous")
    verify(source, stage, previous)
    print("incremental" if previous else "full")


if __name__ == "__main__":
    main()
