#!/usr/bin/env python3
import argparse
import calendar
import datetime
import json
import os
import re
import subprocess
import sys
from pathlib import Path


def due_date(last):
    year, month = divmod(last.year * 12 + last.month - 1 + 3, 12)
    month += 1
    return datetime.date(year, month, min(last.day, calendar.monthrange(year, month)[1]))


class LiveCopy:
    def __init__(self, source, stage, started):
        self.source = source
        self.stage = stage
        self.started = started
        self.deferred = set()

    def subsecond_edit(self, name):
        relative = Path(os.fsdecode(name))
        src, dst = self.source / relative, self.stage / relative
        if src.resolve() != src or dst.resolve() != dst:
            return False
        current = src.stat()
        return current.st_ctime_ns >= self.started and current.st_mtime_ns != dst.stat().st_mtime_ns

    def defer(self, name, deleted):
        relative = Path(os.fsdecode(name))
        src, dst = self.source / relative, self.stage / relative
        if src.resolve() != src or dst.resolve() != dst:
            sys.exit("Symlink in changed path, staging retained")
        if deleted:
            if src.exists() or not dst.exists():
                sys.exit("Unexplained extra path in staging")
            src = src.parent
            while not src.exists() and src != self.source:
                src = src.parent
        if src.stat().st_ctime_ns < self.started:
            sys.exit("Unexplained difference predates backup, staging retained")
        self.deferred.add(os.fsdecode(name))


def changes(output, live=None, final=False, legacy=False):
    paths = set()
    for line in output.split(b"\n"):
        if not line:
            continue
        flags = line[:11]
        deleted = flags == b"*deleting  "
        if (
            len(line) < 13
            or line[11:12] != b" "
            or not (flags[1:2] in (b"f", b"d") or (live and deleted))
        ):
            sys.exit("Unexpected change or deletion, staging retained for inspection")
        name = re.sub(rb"\\#([0-7]{3})", lambda m: bytes([int(m[1], 8)]), line[12:])
        name = name.rstrip(b"/")
        if not name or name.startswith(b"/") or b".." in name.split(b"/") or b"\0" in name:
            sys.exit("Invalid path in rsync report")
        # The first rsync compared whole seconds. A real subsecond edit still needs a retry.
        if flags[2:5] == b"c.." and not (legacy and live and live.subsecond_edit(name)):
            sys.exit("Checksum mismatch without size or time change, inspect before retry")
        if live and (deleted or final):
            if not deleted and flags[3:5] == b".." and flags[2:3] != b"+":
                sys.exit("Unexplained metadata difference, staging retained")
            live.defer(name, deleted)
        else:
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


def verify(source, stage, previous, live=None, completed=None):
    def run(*options, paths=None):
        cmd = ["rsync", "-aHAXx", "--numeric-ids", "--modify-window=-1", "--out-format=%i %n", *options]
        payload = None
        if paths is not None:
            if not paths:
                return b""
            cmd.extend(["--files-from=-", "--from0", "--no-recursive", "--dirs"])
            if live:
                cmd.append("--ignore-missing-args")
            payload = b"".join(name + b"\0" for name in sorted(paths))
        cmd.extend(["--", f"{source}/", f"{stage}/"])
        return subprocess.run(
            cmd, input=payload, stdout=subprocess.PIPE, env={**os.environ, "LC_ALL": "C"}, check=True
        ).stdout

    if completed is not None:
        retry = changes(completed, live, legacy=True)
    elif previous is None:
        retry = changes(run("-nic", "--delete"), live)
    else:
        retry = changes(run("-nic", paths=set(new_files(stage, previous))), live)

    # A file can change after the checksum scan passes its directory.
    retry.update(changes(run("-ni", "--delete"), live))
    if not retry:
        return
    print(f"Retrying {len(retry)} changed paths once", file=sys.stderr)
    # A trailing slash or dot in --files-from also selects directory contents.
    retry.discard(b".")
    for item in retry:
        relative = Path(os.fsdecode(item))
        for root in (source, stage):
            target = root / relative
            if target.resolve() != target:
                sys.exit("Symlink in retry path, staging retained")
    # Replace files rather than changing metadata on a previous snapshot's inode.
    run("-IS", paths=retry)
    # Renames during the retry can change directory timestamps in staging.
    parents = {
        os.fsencode(p) for name in retry for p in Path(os.fsdecode(name)).parents if p != Path(".")
    }
    run("--existing", "--include=*/", "--exclude=*", paths=parents)
    run("--exclude=/*")
    checksums = run("-nic", paths=retry)
    metadata = run("-ni", "--delete")
    if live:
        changes(checksums, live, final=True)
        changes(metadata, live, final=True)
    elif checksums or metadata:
        sys.exit("Changes remain after one retry, staging retained")


def check_live(source, stage, previous, since, report, completed=None):
    started = datetime.datetime.fromisoformat(since.read_text().strip())
    if started.tzinfo is None or started > datetime.datetime.now(started.tzinfo):
        sys.exit("Expected a past copy start time with time zone")
    # Filesystem ctime can lag the wall clock within the first second of the copy.
    live = LiveCopy(source, stage, int(started.timestamp()) * 1_000_000_000)
    verify(source, stage, previous, live, completed)
    if live.deferred:
        with os.fdopen(os.open(report, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as out:
            json.dump(sorted(live.deferred), out, ensure_ascii=True)
            out.flush()
            os.fsync(out.fileno())
        print(f"WARNING: {len(live.deferred)} paths deferred, see {report}", file=sys.stderr)
    return bool(live.deferred)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("last_success", type=Path)
    parser.add_argument("source", type=Path)
    parser.add_argument("staging", type=Path)
    parser.add_argument("--previous", type=Path)
    parser.add_argument("--live-since", type=Path)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    if bool(args.live_since) != bool(args.report):
        parser.error("--live-since and --report must be used together")
    today = datetime.date.today()
    try:
        last = datetime.date.fromisoformat(args.last_success.read_text().strip())
    except FileNotFoundError:
        last = None
    if last and last > today:
        sys.exit("Last full verification is in the future")
    source = args.source.resolve(strict=True)
    stage = args.staging.resolve(strict=True)
    if (
        not source.is_dir()
        or not stage.is_dir()
        or source.samefile(stage)
        or source.is_relative_to(stage)
        or stage.is_relative_to(source)
    ):
        sys.exit("Expected separate source and staging directories")
    previous = None
    if args.previous:
        previous = args.previous.resolve(strict=True)
        if (
            not previous.is_dir()
            or previous.samefile(stage)
            or previous.is_relative_to(stage)
            or stage.is_relative_to(previous)
        ):
            sys.exit("Invalid previous snapshot")
    if last is None or today >= due_date(last):
        previous = None
    elif previous is None:
        sys.exit("Incremental verification requires --previous")
    mode = "incremental" if previous else "full"
    if args.live_since:
        if check_live(source, stage, previous, args.live_since, args.report):
            mode += "-with-changes"
    else:
        verify(source, stage, previous)
    print(mode)


if __name__ == "__main__":
    main()
