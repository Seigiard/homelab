#!/bin/bash
# Экспортирует VM агентов целиком на RAID. Снапшоты Incus лежат на том же SSD,
# что и VM, и от его отказа не спасают; экспорт на /mnt/data — спасает.
# Восстановление: incus import <файл>.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$SCRIPT_DIR/lib/config.sh"

# Без массива /mnt/data — каталог на корневом SSD: экспорт туда его переполнит.
mountpoint -q "$AGENT_VM_BACKUP_MOUNT" || { echo "$AGENT_VM_BACKUP_MOUNT is not mounted, skipping export" >&2; exit 1; }

mkdir -p "$AGENT_VM_BACKUP_DIR"
target="$AGENT_VM_BACKUP_DIR/$AGENT_VM_NAME-$(date +%Y%m%d-%H%M).tar.gz"

# .partial: оборванный экспорт не выглядит готовой копией и не вытесняет старые.
incus export "$AGENT_VM_NAME" "$target.partial" --instance-only < /dev/null > /dev/null
mv "$target.partial" "$target"

find "$AGENT_VM_BACKUP_DIR" -maxdepth 1 -name "$AGENT_VM_NAME-*.tar.gz" -printf '%T@ %p\n' \
    | sort -rn | tail -n +"$((AGENT_VM_BACKUP_KEEP + 1))" | cut -d' ' -f2- \
    | xargs -r rm -f --

echo "Exported $target ($(du -h "$target" | cut -f1)), keeping last $AGENT_VM_BACKUP_KEEP"
