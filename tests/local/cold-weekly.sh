#!/bin/bash
# Linux, rsync 3 and a disposable test directory.
set -euo pipefail
script=$(realpath "$1")
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
mkdir "$tmp/weekly" "$tmp/bounded"
cp "$script" "$(dirname "$script")/cold-finish-first.py" "$tmp/weekly/"
cp "$(dirname "$script")/cold-full-check.py" "$tmp/bounded/"
script="$tmp/weekly/cold-weekly.py"
cd "$tmp"
python3 - "$script" <<'PY'
import datetime, os, runpy, shutil, sys
from pathlib import Path
w = runpy.run_path(sys.argv[1])
root = Path.cwd()
base, disk, src = [root / n for n in ("state", "disk", "raid")]
for p in (base, disk, src):
    p.mkdir()

# given
for name in ("users", "public", "backups", "appdata"):
    (src/name).mkdir()
    (src/name/"sample").write_text(name)
old = "20260101T000000Z"
shutil.copytree(src, disk/old, copy_function=shutil.copy2)
(base/"verified").write_text(old+"\n")
(base/"last-full").write_text(datetime.date.today().isoformat()+"\n")
(src/"users/note").write_text("recover me")
one, two = "20260102T000000Z", "20260103T000000Z"

# when
mode = w["copy_version"](src,disk,base,one)
assert mode == "incremental"
w["record"](base,one,mode)
(src/"users/note").unlink()
(src/"public/sample").write_text("updated")
mode = w["copy_version"](src,disk,base,two)
assert mode == "incremental"
w["record"](base,two,mode)

# then
assert (base/"verified").read_text().strip() == two
assert not (disk/two/"users/note").exists()
shutil.copy2(disk/one/"users/note", root/"recovered")
assert (root/"recovered").read_text() == "recover me"
assert os.path.samefile(disk/one/"backups/sample",disk/two/"backups/sample")
assert (disk/one/"public/sample").read_text() == "public"
assert (disk/two/"public/sample").read_text() == "updated"
print("PASS version reuse and recovery")

# given
missing = root/"missing-device"
empty = root/"unmounted"
empty.mkdir()

# when
try:
    w["require_device"](missing,empty)
except RuntimeError as err:
    assert "backup disk" in str(err)
else:
    raise AssertionError("missing disk accepted")

# then
assert list(empty.iterdir()) == []
print("PASS missing disk rejected")
PY
