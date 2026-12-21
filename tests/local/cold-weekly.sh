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
from contextlib import contextmanager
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

@contextmanager
def mounted():
    yield

three, four = "20260105T000000Z", "20260106T000000Z"
orphan = disk/"20260101T120000Z"
shutil.copytree(disk/old,orphan)
assert all((disk/name).is_dir() for name in (old,one,two))
(src/"appdata/sample").unlink()
failed = "20260104T000000Z"
try:
    w["publish"](src,disk,base,failed,mounted)
except RuntimeError as err:
    assert "No stable restore sample" in str(err)
else:
    raise AssertionError("failed restore accepted")
assert (base/"verified").read_text().strip() == two
assert all((disk/name/"appdata/sample").is_file() for name in (old,one,two))
(src/"appdata/sample").write_text("appdata")

@contextmanager
def failed_unmount():
    yield
    raise RuntimeError("unmount failed")

try:
    w["publish"](src,disk,base,"20260104T120000Z",failed_unmount)
except RuntimeError as err:
    assert "unmount failed" in str(err)
else:
    raise AssertionError("failed unmount accepted")
assert (base/"verified").read_text().strip() == two
assert (disk/old).exists()
w["publish"](src,disk,base,three,mounted)
assert not (disk/old).exists()
assert (disk/one/"users/note").read_text() == "recover me"
assert os.path.samefile(disk/one/"backups/sample",disk/three/"backups/sample")
(disk/two).rename(root/"outside")
(disk/two).symlink_to(root/"outside")
try:
    w["publish"](src,disk,base,four,mounted)
except RuntimeError as err:
    assert "Unsafe" in str(err)
else:
    raise AssertionError("retained symlink accepted")
assert (disk/one).exists() and (root/"outside/public/sample").exists()
(disk/two).unlink()
(root/"outside").rename(disk/two)
w["rotate"](disk,base,mounted)
assert not (disk/one).exists()
assert all((disk/name/"public/sample").read_text()=="updated" for name in (two,three,four))
assert orphan.is_dir() and (disk/("."+failed)).is_dir() and (disk/"20260104T120000Z").is_dir()
print("PASS three accepted versions, failed restore/unmount, symlink and unrelated paths")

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
