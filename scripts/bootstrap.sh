#!/bin/bash
# ===========================================
# Homelab Bootstrap Script
# ===========================================
# Run this script once on a fresh Ubuntu Server
# Usage: sudo ./scripts/bootstrap.sh
#
# This script:
# - Installs Docker and Docker Compose
# - Creates directory structure
# - Sets up users and permissions
# - Configures firewall

set -e  # Exit on error

# -------------------------------------------
# Load TUI library
# -------------------------------------------

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TUI_LIB="$SCRIPT_DIR/lib/tui.sh"

if [[ -f "$TUI_LIB" ]]; then
    source "$TUI_LIB"
else
    # Fallback if tui.sh not found
    echo "[!] Warning: tui.sh not found, using basic output"
    log_info() { echo "[✓] $1"; }
    log_warn() { echo "[!] $1"; }
    log_error() { echo "[✗] $1"; }
    log_step() { echo "[→] $1"; }
fi

# -------------------------------------------
# Helper functions
# -------------------------------------------

check_root() {
    if ! is_root; then
        log_error "This script must be run as root (use sudo)"
        exit 1
    fi
}

# -------------------------------------------
# Load configuration
# -------------------------------------------

PROJECT_DIR="$(dirname "$SCRIPT_DIR")"

if [[ -f "$PROJECT_DIR/.env" ]]; then
    source "$PROJECT_DIR/.env"
    log_info "Loaded configuration from .env"
else
    log_error ".env file not found. Copy .env.example to .env and configure it first."
    log_info "Run: cp .env.example .env"
    exit 1
fi

# Default values if not set
APPDATA_PATH="${APPDATA_PATH:-/opt/homelab/appdata}"
DATA_PATH="${DATA_PATH:-/mnt/data}"
PUID="${PUID:-1000}"
PGID="${PGID:-1000}"

source "$PROJECT_DIR/scripts/lib/config.sh"

# -------------------------------------------
# Install Docker
# -------------------------------------------

install_docker() {
    if has_command docker; then
        log_info "Docker is already installed: $(docker --version)"
        return 0
    fi

    log_info "Installing Docker..."

    # Remove old versions
    apt-get remove -y docker docker-engine docker.io containerd runc 2>/dev/null || true

    # Install prerequisites
    apt-get update
    apt-get install -y \
        ca-certificates \
        curl \
        gnupg \
        lsb-release

    # Add Docker GPG key
    install -m 0755 -d /etc/apt/keyrings
    curl -fsSL https://download.docker.com/linux/ubuntu/gpg | gpg --dearmor -o /etc/apt/keyrings/docker.gpg
    chmod a+r /etc/apt/keyrings/docker.gpg

    # Add Docker repository
    echo \
        "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] https://download.docker.com/linux/ubuntu \
        $(. /etc/os-release && echo "$VERSION_CODENAME") stable" | \
        tee /etc/apt/sources.list.d/docker.list > /dev/null

    # Install Docker
    apt-get update
    apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin

    # Start and enable Docker
    systemctl start docker
    systemctl enable docker

    # Configure log rotation
    cat > /etc/docker/daemon.json <<-'DAEMON'
	{"log-driver":"json-file","log-opts":{"max-size":"50m","max-file":"3"}}
	DAEMON
    systemctl restart docker

    log_info "Docker installed successfully: $(docker --version)"
}

# -------------------------------------------
# Create directory structure
# -------------------------------------------

create_directories() {
    log_info "Creating directory structure..."

    # Appdata directories (for container configs)
    mkdir -p "$APPDATA_PATH"/{traefik,adguard,samba,immich,syncthing,homepage,monitoring}

    # Data directories
    mkdir -p "$DATA_PATH"/public/{movies,tv,music,.torrents-temp}
    mkdir -p "$DATA_PATH"/users/andrew/{files,photos,sync}
    mkdir -p "$DATA_PATH"/users/yuliia/{files,photos,sync}
    mkdir -p "$DATA_PATH"/backups/timemachine/{andrew,yuliia}

    log_info "Directory structure created"
}

# -------------------------------------------
# Set permissions
# -------------------------------------------

set_permissions() {
    log_info "Setting permissions..."

    # Appdata - owned by docker user
    chown -R "$PUID:$PGID" "$APPDATA_PATH"
    chmod -R 755 "$APPDATA_PATH"

    # Public - readable by everyone, writable by group
    chown -R "$PUID:$PGID" "$DATA_PATH/public"
    chmod -R 775 "$DATA_PATH/public"

    # User directories - private to each user
    chown -R "$PUID:$PGID" "$DATA_PATH/users/andrew"
    chmod -R 750 "$DATA_PATH/users/andrew"

    chown -R "$PUID:$PGID" "$DATA_PATH/users/yuliia"
    chmod -R 750 "$DATA_PATH/users/yuliia"

    # Backups
    chown -R "$PUID:$PGID" "$DATA_PATH/backups"
    chmod -R 750 "$DATA_PATH/backups"

    log_info "Permissions set"
}

# -------------------------------------------
# Create Docker network
# -------------------------------------------

create_docker_network() {
    # Skip in test mode (no Docker daemon running)
    if [[ "${TEST_MODE:-0}" == "1" ]]; then
        log_info "[TEST] Skipping Docker network creation"
        return 0
    fi

    if docker network inspect traefik-net &> /dev/null; then
        log_info "Docker network 'traefik-net' already exists"
    else
        log_info "Creating Docker network 'traefik-net'..."
        docker network create traefik-net
        log_info "Docker network created"
    fi
}

# -------------------------------------------
# Configure static network
# -------------------------------------------

configure_network() {
    if [[ "${TEST_MODE:-0}" == "1" ]]; then
        log_info "[TEST] Skipping network configuration"
        return 0
    fi

    NETPLAN_FILE="/etc/netplan/01-netcfg.yaml"

    log_step "Disabling cloud-init..."
    touch /etc/cloud/cloud-init.disabled
    rm -f /etc/netplan/50-cloud-init.yaml

    log_step "Configuring static IP ${NET_IP} (interface match: ${NET_INTERFACE_MATCH})..."

    cat > "$NETPLAN_FILE" << EOF
network:
  version: 2
  ethernets:
    lan:
      match:
        name: "${NET_INTERFACE_MATCH}"
      addresses:
        - ${NET_IP}
      routes:
        - to: default
          via: ${NET_GATEWAY}
      accept-ra: false
      nameservers:
        addresses:
          - ${NET_DNS_PRIMARY}
EOF

    chmod 600 "$NETPLAN_FILE"
    netplan apply

    log_step "Configuring DNS fallback (systemd-resolved)..."
    mkdir -p /etc/systemd/resolved.conf.d
    cat > /etc/systemd/resolved.conf.d/fallback.conf << EOF
[Resolve]
FallbackDNS=${NET_DNS_FALLBACK}
EOF
    systemctl restart systemd-resolved

    log_info "Static IP configured: ${NET_IP} via ${NET_GATEWAY}"

    log_step "Disabling NIC energy-efficient ethernet..."

    cat > /usr/local/sbin/homelab-nic-tuning << 'SCRIPT'
#!/bin/sh
# Отключает EEE на активном сетевом интерфейсе. Имя интерфейса резолвится в
# рантайме по дефолтному маршруту — без привязки к железу (eno1, enpXsY и т.д.).
IFACE=$(ip route show default | awk '{for (i = 1; i <= NF; i++) if ($i == "dev") { print $(i + 1); exit }}')
[ -n "$IFACE" ] && exec /sbin/ethtool --set-eee "$IFACE" eee off
SCRIPT
    chmod +x /usr/local/sbin/homelab-nic-tuning

    cat > /etc/systemd/system/nic-tuning.service << EOF
[Unit]
Description=Disable EEE on the active network interface
After=network-online.target
Wants=network-online.target

[Service]
Type=oneshot
ExecStart=/usr/local/sbin/homelab-nic-tuning
RemainAfterExit=yes

[Install]
WantedBy=multi-user.target
EOF

    systemctl daemon-reload
    systemctl enable nic-tuning.service
    /usr/local/sbin/homelab-nic-tuning 2>/dev/null || log_warn "EEE not supported on active interface, skipping"

    log_info "NIC tuning configured"
}

# -------------------------------------------
# Configure network-online wait
# -------------------------------------------

# netplan генерирует /run/.../10-netplan.conf, который ждёт `degraded` на каждом
# порту под NET_INTERFACE_MATCH. Резервный порт без кабеля его не достигает:
# wait-online падает по таймауту через 2 минуты, и всё, что After=network-online
# (Docker), стартует с этой задержкой. Drop-in сортируется после netplan-ового и
# ждёт любой один routable-линк, без имён портов.
configure_network_wait_online() {
    local drop_in_dir="/etc/systemd/system/systemd-networkd-wait-online.service.d"
    local drop_in_file="$drop_in_dir/90-homelab.conf"

    log_step "Making network-online wait for any one routable link..."
    install -d -m 755 "$drop_in_dir"
    cat > "$drop_in_file" << 'EOF'
[Service]
ExecStart=
ExecStart=/lib/systemd/systemd-networkd-wait-online --any -o routable
EOF
    systemctl daemon-reload
    log_info "network-online waits for any routable link"
}

# -------------------------------------------
# Configure firewall
# -------------------------------------------

configure_firewall() {
    # Skip in test mode (UFW may not work in Docker)
    if [[ "${TEST_MODE:-0}" == "1" ]]; then
        log_info "[TEST] Skipping firewall configuration"
        return 0
    fi

    if ! has_command ufw; then
        log_warn "UFW not installed, skipping firewall configuration"
        return 0
    fi

    log_info "Configuring firewall..."

    # Allow SSH
    ufw allow ssh

    # HTTP/HTTPS for Traefik
    ufw allow 80/tcp
    ufw allow 443/tcp

    # DNS for AdGuard
    ufw allow 53/tcp
    ufw allow 53/udp

    # Samba
    ufw allow 137/udp
    ufw allow 138/udp
    ufw allow 139/tcp
    ufw allow 445/tcp

    # Torrent (Transmission peer ports)
    ufw allow 51413/tcp
    ufw allow 51413/udp
    ufw allow 51414/tcp
    ufw allow 51414/udp

    # Home Assistant (host networking, listens directly on LAN)
    ufw allow 8123/tcp

    # Enable firewall (non-interactive)
    echo "y" | ufw enable

    log_info "Firewall configured"
}

# -------------------------------------------
# Add current user to docker group
# -------------------------------------------

setup_docker_user() {
    # Skip in test mode
    if [[ "${TEST_MODE:-0}" == "1" ]]; then
        log_info "[TEST] Skipping Docker user setup"
        return 0
    fi

    SUDO_USER_NAME="${SUDO_USER:-$USER}"

    if id -nG "$SUDO_USER_NAME" | grep -qw "docker"; then
        log_info "User '$SUDO_USER_NAME' is already in docker group"
    else
        log_info "Adding user '$SUDO_USER_NAME' to docker group..."
        usermod -aG docker "$SUDO_USER_NAME"
        log_info "User added to docker group. Please log out and back in for changes to take effect."
    fi
}

# -------------------------------------------
# Configure SMART monitoring
# -------------------------------------------

configure_smartd() {
    if [[ "${TEST_MODE:-0}" == "1" ]]; then
        log_info "[TEST] Skipping smartd configuration"
        return 0
    fi

    if ! has_command smartctl; then
        log_warn "smartmontools not installed, skipping SMART configuration"
        return 0
    fi

    log_step "Enabling SATA drive temperature sensors (drivetemp)..."

    # Without this module the kernel exposes no temperature for SATA disks, so
    # lm-sensors — and everything downstream of it, Glances and Home Assistant —
    # only ever sees CPU, NVMe and GPU. Reading it does not wake a sleeping
    # disk: a drive in standby keeps its power state and reports its last value.
    echo drivetemp > /etc/modules-load.d/drivetemp.conf
    modprobe drivetemp 2>/dev/null || log_warn "drivetemp module not available on this kernel"

    log_step "Configuring SMART monitoring (smartd)..."

    local SMARTD_CONF="/etc/smartd.conf"
    local BACKUP="${SMARTD_CONF}.bak.$(date +%Y%m%d)"

    if [[ -f "$SMARTD_CONF" ]]; then
        cp "$SMARTD_CONF" "$BACKUP"
        log_info "Backed up existing config to $BACKUP"
    fi

    cat > "$SMARTD_CONF" << 'EOF'
# Homelab smartd configuration
# NVMe (Kingston DC2000B) excluded: firmware generates false "Invalid Field in Command" errors
# Only HDDs are monitored explicitly — no DEVICESCAN
#
# Addressed by /dev/disk/by-id, never /dev/sdX: letters are handed out in
# discovery order, so pulling one drive renames the others and monitoring
# would silently follow a different disk.
#
# -d removable: a missing disk is not a startup error (the backup disk lives
#               unplugged between weekly runs)
# -n standby:   never spin a sleeping disk up just to poll it

# RAID1 mirror, member 1
/dev/disk/by-id/ata-ST6000VN006-2ZM186_WVX10XE1 -d removable -n standby -a -o on -S on -s (S/../.././01|L/../../6/02) -W 4,45,55 -m root -M exec /usr/share/smartmontools/smartd-runner

# RAID1 mirror, member 2 — long test one day after member 1, so the two halves
# of the mirror are never both busy scanning
/dev/disk/by-id/ata-ST6000VN006-2ZM186_WVX14BCK -d removable -n standby -a -o on -S on -s (S/../.././03|L/../../7/02) -W 4,45,55 -m root -M exec /usr/share/smartmontools/smartd-runner

# Cold backup disk (8 TB), mounted by hand once a week
/dev/disk/by-id/ata-ST8000VN002-2ZM188_WPV3L1K8 -d removable -n standby -a -o on -S on -s (S/../.././05|L/../../1/05) -W 4,45,55 -m root -M exec /usr/share/smartmontools/smartd-runner
EOF

    systemctl restart smartd
    log_info "smartd configured: both mirror members + backup disk, NVMe excluded"

    log_step "Disabling udisks2 (not needed on headless server, generates NVMe errors)..."
    systemctl stop udisks2 2>/dev/null || true
    systemctl mask udisks2
    log_info "udisks2 disabled"
}

# -------------------------------------------
# Configure system journal
# -------------------------------------------

configure_journald() {
    local drop_in_dir="/etc/systemd/journald.conf.d"
    local drop_in_file="$drop_in_dir/90-homelab.conf"

    log_step "Capping systemd journal usage at $JOURNALD_SYSTEM_MAX_USE..."
    install -d -m 755 "$drop_in_dir"
    cat > "$drop_in_file" << EOF
[Journal]
SystemMaxUse=$JOURNALD_SYSTEM_MAX_USE
EOF
    systemctl restart systemd-journald
    log_info "systemd journal capped at $JOURNALD_SYSTEM_MAX_USE"
}

# -------------------------------------------
# Main
# -------------------------------------------

main() {
    print_box "HOMELAB BOOTSTRAP"

    check_root

    log_step "Starting bootstrap process..."

    print_header "Installing Docker"
    install_docker

    print_header "Creating directories"
    create_directories

    print_header "Setting permissions"
    set_permissions

    print_header "Creating Docker network"
    create_docker_network

    print_header "Configuring network"
    configure_network
    configure_network_wait_online

    print_header "Configuring firewall"
    configure_firewall

    print_header "Setting up Docker user"
    setup_docker_user

    print_header "Configuring SMART monitoring"
    configure_smartd

    print_header "Configuring system journal"
    configure_journald

    print_footer "Bootstrap completed!"

    log_info "Next steps:"
    echo "      1. Log out and back in (for docker group)"
    echo "      2. Run: ./scripts/deploy.sh"
    echo ""
}

main "$@"
