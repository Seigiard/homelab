#!/bin/bash
# ===========================================
# Homelab Configuration
# ===========================================
# Shared variables for all setup scripts.
# Source this file before tui.sh:
#   source "$(dirname "$0")/../lib/config.sh"
#   source "$(dirname "$0")/../lib/tui.sh"

# -------------------------------------------
# GitHub
# -------------------------------------------

export GITHUB_USER="seigiard"
export GITHUB_EMAIL="seigiard@gmail.com"
export GITHUB_REPO="homelab"

# -------------------------------------------
# Paths
# -------------------------------------------

export INSTALL_PATH="/opt/homelab"

# -------------------------------------------
# Server
# -------------------------------------------

export HOSTNAME="home"
export TIMEZONE="Europe/Bratislava"
export JOURNALD_SYSTEM_MAX_USE="1G"

# -------------------------------------------
# Network (static IP)
# -------------------------------------------

# Сетевой интерфейс задаётся glob-паттерном для netplan `match`, а не именем
# устройства. Не зависит от железа (eno1, enpXsY и т.д.) — систему можно
# перенести на другой NIC без правки конфигурации сети. nic-tuning резолвит
# активный интерфейс в рантайме (см. bootstrap.sh), тоже без хардкода имени.
export NET_INTERFACE_MATCH="en*"
export NET_IP="192.168.1.41/24"
export NET_GATEWAY="192.168.1.1"
# Единственный основной DNS хоста — локальный AdGuard. НЕ добавлять второй адрес
# в nameservers: systemd-resolved ротирует список и уводит запросы мимо AdGuard
# (ломается split-horizon). Резерв задаётся отдельно через FallbackDNS (см. ниже).
export NET_DNS_PRIMARY="127.0.0.1"
# Строгий fallback в systemd-resolved — используется только когда AdGuard недоступен
export NET_DNS_FALLBACK="1.1.1.1 1.0.0.1"

# -------------------------------------------
# Tailscale (host-сервис — как NUT, не Docker)
# -------------------------------------------

# Имя ноды в tailnet. По умолчанию = system hostname.
export TS_HOSTNAME="${HOSTNAME}"

# accept-dns=false — НЕ позволяем Tailscale переписывать /etc/resolv.conf.
# Иначе host начинает резолвить через MagicDNS (100.100.100.100) в обход
# AdGuard, и ломается split-horizon для *.1218217.xyz (см. NET_DNS_PRIMARY).
# Серверу MagicDNS не нужен — резолв остаётся через локальный AdGuard.
export TS_ACCEPT_DNS="false"

# Tailscale SSH — доступ к серверу по tailnet без проброса портов и SSH-ключей.
export TS_SSH="true"

# Exit node — гнать интернет-трафик клиентов через дом. Выключено.
# При true шаг настраивает IP forwarding (/etc/sysctl.d/99-tailscale.conf);
# дополнительно нужно одобрить exit-node в админке Tailscale (вручную).
export TS_ADVERTISE_EXIT_NODE="false"

# Subnet router — какие маршруты LAN анонсировать в tailnet. ПУСТО (не используем).
# НЕ анонсировать собственный IP сервера: самореферентный маршрут — Tailscale на хосте
# перехватывает трафик к этому IP и ломает локальный доступ LAN-клиентов (см.
# ENVIRONMENT.md → Грабли). Доступ к серверу по tailnet — через его tailnet-IP напрямую
# (нативный WireGuard), subnet-router для этого не нужен. Удалённый доступ к сервисам —
# через Cloudflare. Если когда-нибудь понадобится доступ к ДРУГИМ LAN-устройствам по
# tailnet — анонсировать 192.168.1.0/24 (НЕ свой IP) и не принимать маршрут дома.
export TS_ADVERTISE_ROUTES=""

# MagicDNS-суффикс tailnet: имя хоста в нём — ${TS_HOSTNAME}.${TS_TAILNET_DOMAIN}.
export TS_TAILNET_DOMAIN="tailc9825c.ts.net"

# Tailscale Serve exposes Executor only on the tailnet, on a dedicated HTTPS
# port so it does not take over Traefik's port 443.
export TS_EXECUTOR_SERVE_PORT="4443"
export TS_EXECUTOR_SERVE_TARGET="http://127.0.0.1:4400"

# Infisical (secrets for dev containers) is tailnet-only for the same reason.
export TS_INFISICAL_SERVE_PORT="4444"
export TS_INFISICAL_SERVE_TARGET="http://127.0.0.1:4410"

# -------------------------------------------
# Agent VM (Incus/KVM — песочница для herdr и агентов)
# -------------------------------------------

# VM — граница между агентами и хостом: пользователь хоста состоит в группе
# docker, поэтому любая песочница на самом хосте обходится через docker.sock.
# Дисков хоста у VM нет; содержимое (herdr, nono, скиллы) ставит chezmoi-роль
# из my-mac-setup, а не этот репозиторий.
export AGENT_VM_NAME="agents"
export AGENT_VM_IMAGE="images:ubuntu/24.04/cloud"
export AGENT_VM_CPU="8"
export AGENT_VM_MEMORY="12GiB"
export AGENT_VM_DISK="60GiB"
export AGENT_VM_USER="agent"

# Фиксированная подсеть: адрес VM стоит в SSH-конфиге ноутбука (ProxyJump через хост).
export AGENT_VM_BRIDGE="incusbr0"
export AGENT_VM_BRIDGE_ADDR="10.218.0.1/24"
export AGENT_VM_ADDR="10.218.0.10"

# DNS раздаётся публичный: порт 53 хоста занят AdGuard, и VM не должна видеть
# split-horizon ответы с LAN-адресами.
export AGENT_VM_DNS="1.1.1.1,1.0.0.1"

# Куда VM не ходит. 100.64.0.0/10 обязателен: хост маскарадит трафик VM, и без
# запрета VM выходила бы в tailnet под адресом хоста.
AGENT_VM_BLOCKED_CIDRS=(
    "10.0.0.0/8"
    "172.16.0.0/12"
    "192.168.0.0/16"
    "100.64.0.0/10"
    "169.254.0.0/16"
)

# Собственный узел VM в tailnet под этим тегом. Пусто = VM в tailnet не входит.
# Что тегу доступно, решает политика tailnet (админка Tailscale → Access
# controls): там ему открыт один порт Infisical. При политике «всем можно всё»
# тег получил бы весь tailnet, поэтому шаг 14 проверяет закрытые порты пробой.
export AGENT_VM_TS_TAG="tag:agents"

# Еженедельный экспорт VM на RAID (scripts/agent-vm-backup.sh). Хранятся
# последние AGENT_VM_BACKUP_KEEP файлов.
export AGENT_VM_BACKUP_MOUNT="/mnt/data"
export AGENT_VM_BACKUP_DIR="/mnt/data/backups/incus"
export AGENT_VM_BACKUP_KEEP="3"

# Невосстановимое состояние VM: ключи и входы агентов. Тот же скрипт кладёт их
# архивом в appdata, откуда их забирают планы Backrest (Dropbox, StorageBox).
# Пути — относительно дома AGENT_VM_USER; отсутствующие пропускаются.
export AGENT_VM_STATE_DIR="/opt/homelab/appdata/agent-vm"
AGENT_VM_STATE_PATHS=(
    ".ssh/agents"
    ".config/chezmoi/key.txt"
    ".codex/auth.json"
    ".claude/.credentials.json"
    ".claude.json"
    ".local/share/opencode/auth.json"
    ".pi/agent/auth.json"
)

# chezmoi-роль my-mac-setup для VM (Seigiard/my-mac-setup#250). С пустым
# значением шаг ставит только бинарь chezmoi.
export AGENT_VM_CHEZMOI_ROLE="agents"
export AGENT_VM_CHEZMOI_REPO="Seigiard/my-mac-setup"

# -------------------------------------------
# Fan sensors (AOOSTAR WTR Pro — Super-I/O IT8613E)
# -------------------------------------------

# Плата AOOSTAR использует Super-I/O ITE IT8613E, который штатное ядро Ubuntu не
# поддерживает (chip ID 0x8613 нет в in-kernel it87) — обороты вентиляторов не видны.
# Ставим out-of-tree DKMS-драйвер frankcrawford/it87 ТОЛЬКО для чтения оборотов.
# Управление вентилятором оставлено EC/BIOS (manual PWM не трогаем — если процесс
# управления упадёт, обороты застынут). См. ENVIRONMENT.md → «Управление вентиляторами».
# Шаг 11 hardware-guarded: на железе без IT8613E он no-op.
export IT87_CHIP="IT8613E"                                    # строка детекта в sensors-detect
export IT87_REPO="https://github.com/frankcrawford/it87.git"
export IT87_COMMIT="20f2f2f4c92c14fcdd26f60d050e693ad2c30bf8" # пиннинг для детерминизма сборки
export IT87_FORCE_ID="0x8613"                                 # автодетект не срабатывает
# ignore_resource_conflict=1 — вместо системного acpi_enforce_resources=lax (тот ломает загрузку)
export IT87_MODOPTS="force_id=${IT87_FORCE_ID} ignore_resource_conflict=1"

# -------------------------------------------
# Packages
# -------------------------------------------

# APT packages to install
APT_PACKAGES=(
    # Essential
    curl
    wget
    build-essential
    # Editors
    micro
    # Terminal tools
    btop       # htop replacement with graphs
    mc
    tree
    ncdu
    duf        # df replacement with nice table (Go, muesli/duf — крейт `duf` это другая программа)
    jq
    fd-find    # fast find alternative
    ripgrep    # fast grep alternative
    fzf        # fuzzy finder
    # Media
    ffmpeg
    mediainfo
    imagemagick
    chafa      # terminal image viewer (fallback for non-Kitty terminals)
    # UPS
    nut
    # Network
    ethtool
    openssh-server
    avahi-daemon
    avahi-utils
    # Sensors / fan (IT8613E DKMS-драйвер собирается в 11-setup-fan-sensors.sh)
    lm-sensors
    dkms
    # Shell
    zsh
)

# Cargo packages (cross-platform CLI tools)
CARGO_PACKAGES=(
    eza        # ls replacement with icons/colors
    bat        # cat with syntax highlighting
    procs      # ps replacement with tree view
    du-dust    # du replacement with visual tree
    rgrc       # colorizes terminal output
    zoxide     # smarter cd command
)
# Note: yazi installed separately (requires yazi-build)

# -------------------------------------------
# Environment fixes (Docker compatibility)
# -------------------------------------------

# USER may not be set in Docker
export USER="${USER:-$(whoami)}"
