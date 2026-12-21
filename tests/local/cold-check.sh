#!/bin/bash
set -euo pipefail
script=$(realpath "$1")
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
cd "$tmp"
mkdir -p src/Планы
note='Планы/Wishlist.md'
echo old > "src/$note"
echo same > src/Планы/stable
cp -a src previous
cp -al previous stage
echo changed > "src/$note"
touch -d yesterday src/Планы
check() {
    strace -f -qq -yy -e read,mmap -s 0 -o trace python3 "$script" last src stage "$@"
}
test "$(check)" = full
cmp "src/$note" "stage/$note"
test "$(cat "previous/$note")" = old
test "$(grep -c '/stable>' trace)" = 2
test "$(grep -c '/Wishlist.md>' trace)" -ge 3
echo "full and targeted retry passed"
date +%F >last
echo 'changed again' > "src/$note"
extra=$'Планы/new\nfile'
echo 'new' > "src/$extra"
test "$(check --previous previous)" = incremental
cmp "src/$note" "stage/$note"
cmp "src/$extra" "stage/$extra"
if grep -q '/stable>' trace; then exit 1; fi
echo 'incremental passed'
echo 2000-01-01 >last
echo 'bad' > "stage/$extra"
touch -r "src/$extra" "stage/$extra"
if check --previous previous 2>err; then exit 1; fi
grep -F 'Checksum mismatch' err
test "$(cat "stage/$extra")" = bad
mv src missing
if check 2>err; then exit 1; fi
grep -q FileNotFoundError err
echo 'missing source rejected'
mv missing src
if check --previous stage 2>err; then exit 1; fi
grep -q 'Invalid previous snapshot' err
echo 'previous snapshot protected'
cp -p "src/$extra" "stage/$extra"
touch -d yesterday src
touch -d yesterday "src/$note"
date +%F >last
test "$(check --previous previous)" = incremental
test "$(stat -c %y src)" = "$(stat -c %y stage)"
if grep -q '/stable>' trace; then exit 1; fi
echo 'root timestamp and targeted check passed'

# given
date -Ins >started
cp -a src live
echo 'before' >live/removed
echo 'before' >src/removed
rm src/removed
echo 'during' >"src/$note"
echo 2000-01-01 >last
live_check() {
    strace -f -qq -yy -e read,mmap -s 0 -o trace python3 "$script" last src live \
        --live-since started --report "$1"
}

# when
result=$(live_check report)

# then
test "$result" = full-with-changes
test "$(cat live/removed)" = before
cmp "src/$note" "live/$note"
test "$(grep -c '/stable>' trace)" = 2
test "$(stat -c %a report)" = 600
python3 -c 'import json; assert "removed" in json.load(open("report"))'
echo 'deletion during backup retained and reported'

# given
printf 'X' | dd of="live/$note" conv=notrunc status=none
touch -r "src/$note" "live/$note"

# when
if live_check corrupt 2>err; then exit 1; fi

# then
grep -F 'Checksum mismatch' err
test ! -e corrupt
echo 'live mode rejected corruption'

# given
mkdir active saved
echo initial >active/note
echo unchanged >active/archive
cp -a active/. saved/
date -Ins >active-start
echo "second revision" >active/note
cat >edit.py <<'PY'
import ctypes, os, struct
from pathlib import Path
lib = ctypes.CDLL(None, use_errno=True)
fd = lib.inotify_init()
assert fd >= 0 and lib.inotify_add_watch(fd, b"saved", 128) >= 0
Path("ready").touch()
while True:
    events = os.read(fd, 4096)
    while events:
        size = struct.unpack_from("iIII", events)[3]
        if events[16:16+size].rstrip(b"\0") == b"note":
            Path("active/note").write_text("third revision after the retry\n")
            raise SystemExit
        events = events[16+size:]
PY
timeout 15 python3 edit.py &
editor=$!
for _ in {1..100}; do if [[ -f ready ]]; then break; fi; sleep .02; done
test -f ready

# when
result=$(strace -f -qq -yy -e read,mmap -s 0 -o trace python3 "$script" last active saved \
    --live-since active-start --report outstanding)
wait "$editor"

# then
test "$result" = full-with-changes
test "$(cat saved/note)" = 'second revision'
test "$(cat active/note)" = 'third revision after the retry'
test "$(grep -c '/archive>' trace)" = 2
python3 -c 'import json; assert json.load(open("outstanding")) == ["note"]'
echo 'concurrent edit deferred without rereading archive'

# given
mkdir -p origin/{users,appdata,backups,public}
for folder in users appdata backups public; do echo "$folder" >"origin/$folder/sample"; done
truncate -s 1073741825 origin/backups/sample
echo unchanged >origin/untouched
touch -d @1700000000.1 origin/users/sample
cp -a origin .first
date -Ins >first-start
echo "newer" >origin/users/sample
touch -d @1700000000.2 origin/users/sample
LC_ALL=C rsync -aHAXxnic --numeric-ids --delete origin/ .first/ >recheck.diff
test -s recheck.diff

# when
strace -f -qq -yy -e read,mmap -s 0 -o trace python3 - "$script" <<'PY'
import runpy, sys
from pathlib import Path
helper = Path(sys.argv[1])
verify = runpy.run_path(str(helper))["check_live"]
finish = runpy.run_path(str(helper.with_name("cold-finish-first.py")))
src, stage = Path("origin").resolve(), Path(".first").resolve()
assert not verify(src, stage, None, Path("first-start"), Path("deferred"), Path("recheck.diff").read_bytes())
finish["restore"](src, stage, Path.cwd())
PY

# then
cmp origin/users/sample .first/users/sample
if grep -q '/untouched>' trace; then exit 1; fi
echo 'completed checksum report reused and four samples restored'
