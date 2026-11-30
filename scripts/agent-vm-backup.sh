#!/bin/bash
# Бэкап VM агентов, две части:
#   state — ключи и входы агентов архивом в appdata; оттуда их забирает Backrest
#           и отправляет вне дома. Это то, что нельзя воссоздать.
#   image — VM целиком на RAID. Снапшоты Incus лежат на том же SSD, что и VM,
#           и от его отказа не спасают. Восстановление: incus import <файл>.
# Без аргумента выполняются обе; аргумент state или image — только одна.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$SCRIPT_DIR/lib/config.sh"

backup_state() {
    local archive="$AGENT_VM_STATE_DIR/state.tar.gz"
    umask 077
    mkdir -p "$AGENT_VM_STATE_DIR"

    # Список собирается внутри VM: tar падает на отсутствующем пути, а вход
    # агента, который ещё не выполнен, — это норма.
    incus exec -T "$AGENT_VM_NAME" -- sh -c '
        cd "$1" && shift
        for p in "$@"; do [ -e "$p" ] && printf "%s\0" "$p"; done | tar -czf - --null -T -
    ' _ "/home/$AGENT_VM_USER" "${AGENT_VM_STATE_PATHS[@]}" < /dev/null > "$archive.partial"

    # Пустой архив вместо ключей — тихая потеря: старый в этом случае остаётся.
    local count
    count="$(tar -tzf "$archive.partial" | wc -l)"
    if [[ "$count" -eq 0 ]]; then
        rm -f "$archive.partial"
        echo "No state files found in $AGENT_VM_NAME, keeping the previous archive" >&2
        return 1
    fi
    mv "$archive.partial" "$archive"
    echo "State: $count files in $archive"
}

backup_image() {
    # Без массива /mnt/data — каталог на корневом SSD: экспорт туда его переполнит.
    mountpoint -q "$AGENT_VM_BACKUP_MOUNT" || { echo "$AGENT_VM_BACKUP_MOUNT is not mounted, skipping export" >&2; return 1; }

    mkdir -p "$AGENT_VM_BACKUP_DIR"
    local target
    target="$AGENT_VM_BACKUP_DIR/$AGENT_VM_NAME-$(date +%Y%m%d-%H%M).tar.gz"

    # .partial: оборванный экспорт не выглядит готовой копией и не вытесняет старые.
    incus export "$AGENT_VM_NAME" "$target.partial" --instance-only < /dev/null > /dev/null
    mv "$target.partial" "$target"

    find "$AGENT_VM_BACKUP_DIR" -maxdepth 1 -name "$AGENT_VM_NAME-*.tar.gz" -printf '%T@ %p\n' \
        | sort -rn | tail -n +"$((AGENT_VM_BACKUP_KEEP + 1))" | cut -d' ' -f2- \
        | xargs -r rm -f --

    echo "Image: $target ($(du -h "$target" | cut -f1)), keeping last $AGENT_VM_BACKUP_KEEP"
}

case "${1:-all}" in
    state) backup_state ;;
    image) backup_image ;;
    all)
        # Сбой одной части не отменяет другую; код выхода сообщает о любом.
        rc=0
        backup_state || rc=1
        backup_image || rc=1
        exit "$rc"
        ;;
    *) echo "Usage: $0 [state|image]" >&2; exit 2 ;;
esac
