#!/bin/sh
# Copies every Executor SQLite database from /data to /dump through the SQLite
# backup API, so each copy is consistent while Executor keeps writing. Backrest
# backs up /dump and skips the live *.sqlite* files. Runs on start, then daily
# at 02:45, before the 03:00 Backrest plans; a failed run retries every minute.

dump_all() {
    failed=0
    count=0
    for src in $(find /data/product /data/workerd -type f -name '*.sqlite'); do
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
    done
    # Drop copies of databases Executor has deleted.
    find /dump -type f -name '*.sqlite' | while read -r dst; do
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
