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
