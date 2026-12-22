#!/bin/bash
set -Eeuo pipefail
export PATH=/usr/bin:/bin LC_ALL=C
umask 077

mode=${1:---check}
case "$mode" in
    --check|--test-notification|--clean) ;;
    *) exit 64 ;;
esac
[[ $# -le 1 ]] || exit 64
tag=homelab-docker-maintenance

log() {
    logger -t "$tag" -- "$1"
    if [[ $mode != --clean ]]; then printf '%s\n' "$1"; fi
}

notify() {
    local body
    body=$(jq -cn --arg message "$1" '{container:"Docker", event:"maintenance", message:$message}') || return 1
    curl -fsS --connect-timeout 5 --max-time 15 -o /dev/null \
        -H 'Content-Type: application/json' --data "$body" \
        http://127.0.0.1:8123/api/webhook/homelab-container-drift
}

finish() {
    local rc=$?
    trap - EXIT
    if (( rc != 0 )); then
        message="Ошибка обслуживания Docker ($step, код $rc). См. journalctl -t $tag"
    fi
    log "$message"
    if [[ $mode != --check ]] && ! notify "$message"; then
        logger -p user.err -t "$tag" 'Home Assistant notification failed'
        exit 1
    fi
    exit "$rc"
}

free_space() {
    df -B1 --output=avail / | awk 'NR==2 {printf "%.2f GiB", $1/1073741824}'
}

step=lock
trap finish EXIT
mkdir -p "$HOME/.local/state"
exec 9>"$HOME/.local/state/$tag.lock"
flock -n 9
step=inventory
before=$(free_space)
log "$mode SSD free: $before"
docker system df 2>&1 | logger -t "$tag"
if [[ $mode == --clean ]]; then
    step=images
    docker image prune -f --filter until=168h 2>&1 | logger -t "$tag"
    step=cache
    docker builder prune -af --filter until=336h 2>&1 | logger -t "$tag"
    step=report
    docker system df 2>&1 | logger -t "$tag"
    after=$(free_space)
    message="Очистка Docker завершена. Свободно на SSD до $before, после $after."
else
    message="Проверка Docker без удаления. Свободно на SSD $before."
fi
