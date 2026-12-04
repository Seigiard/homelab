#!/bin/sh
# Copies every Hermes SQLite database (*.db) from /data to /dump through the
# SQLite backup API, so each copy is consistent while Hermes keeps writing.
# Backrest backs up /dump and skips the live *.db* files. Runs on start, then
# daily at 02:45, before the 03:00 Backrest plans; a failed run retries every
# minute.
#
# The pruned directories are the ones `hermes backup` skips: caches, runtime
# downloads, earlier backups and browser profiles. Chromium holds the browser
# profile databases locked, so a copy of them would wait and then fail.

list_dbs() {
    find /data \
        \( -name cache -o -name .cache -o -name installs -o -name tools \
           -o -name backups -o -name state-snapshots -o -name checkpoints \
           -o -name browser-profiles -o -name browser-profile -o -name browser_profiles \
           -o -name node_modules -o -name .venv -o -name venv -o -name .git \) -prune \
        -o -type f -name '*.db' -print
}

dump_all() {
    list_dbs > /tmp/dbs
    failed=0
    count=0
    while IFS= read -r src; do
        rel=${src#/data/}
        dst=/dump/$rel
        mkdir -p "$(dirname "$dst")"
        rm -f "$dst.tmp"
        if sqlite3 "$src" ".timeout 30000" ".backup '$dst.tmp'" \
            && [ "$(sqlite3 "$dst.tmp" 'pragma integrity_check')" = ok ]; then
            mv "$dst.tmp" "$dst"
            count=$((count + 1))
        else
            rm -f "$dst.tmp"
            echo "$(date -Iseconds) copy FAILED: $rel" >&2
            failed=1
        fi
    done < /tmp/dbs
    # Drop copies of databases Hermes has deleted.
    find /dump -type f -name '*.db' | while IFS= read -r dst; do
        [ -e "/data/${dst#/dump/}" ] || rm -f "$dst"
    done
    [ "$failed" = 0 ] || return 1
    touch /dump/.last-ok
    echo "$(date -Iseconds) copied $count databases, $(du -sh /dump | cut -f1)"
}

last=""
while :; do
    if [ "$(date +%H%M)" -ge 245 ] && [ "$last" != "$(date +%F)" ]; then
        dump_all && last=$(date +%F)
    elif [ -z "$last" ]; then
        dump_all && last=startup
    fi
    sleep 60
done
