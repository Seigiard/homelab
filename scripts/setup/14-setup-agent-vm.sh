#!/bin/bash
# ===========================================
# Step 14: Create the agent VM (Incus/KVM)
# ===========================================
# VM для herdr и агентов. Шаг отвечает за коробку: Incus, сеть без доступа к
# хосту и LAN, сама VM, бинарь chezmoi. Содержимое VM (herdr, nono, скиллы)
# ставит chezmoi-роль из my-mac-setup — см. AGENT_VM_CHEZMOI_ROLE в config.sh.
#
# Изоляция от хоста держится на двух слоях: UFW на хосте и ACL сети Incus.
# Шаг заканчивается проверкой из VM и падает, если хост или LAN достижимы.
#
# Запуск: ./scripts/setup/14-setup-agent-vm.sh (нужен sudo с паролем).

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$SCRIPT_DIR/../lib/config.sh"
source "$SCRIPT_DIR/../lib/tui.sh"

print_header "Step 14: Creating the agent VM"

if [[ "${TEST_MODE:-0}" == "1" ]]; then
    log_info "[TEST] Skipping agent VM setup"
    exit 0
fi

[[ -e /dev/kvm ]] || die "/dev/kvm not found: enable AMD-V/SVM in the BIOS"

ACL_NAME="${AGENT_VM_NAME}-egress"
BRIDGE_IP="${AGENT_VM_BRIDGE_ADDR%/*}"
# -T: без pty stderr команды остаётся отдельным потоком и глушится редиректом.
vm() { sudo incus exec -T "$AGENT_VM_NAME" -- "$@"; }

# --- Install Incus (idempotent) ---
if has_command incus; then
    log_info "Incus already installed: $(incus --version)"
else
    log_step "Installing Incus and QEMU..."
    sudo apt-get update -qq
    sudo apt-get install -y incus qemu-system-x86
fi

if ! id -nG "$USER" | grep -qw incus-admin; then
    log_step "Adding $USER to incus-admin (applies after re-login)..."
    sudo usermod -aG incus-admin "$USER"
fi

# --- Storage, bridge, default profile ---
# port=0 выключает DNS в dnsmasq моста: порт 53 хоста занят AdGuard, и без этого
# dnsmasq не стартует. Одного dns.mode=none в Incus 6.0 для этого мало.
if sudo incus storage show default > /dev/null 2>&1; then
    log_info "Incus storage pool default already exists"
else
    log_step "Creating Incus storage pool (dir)..."
    sudo incus storage create default dir
fi

if sudo incus network show "$AGENT_VM_BRIDGE" > /dev/null 2>&1; then
    log_info "Incus network $AGENT_VM_BRIDGE already exists"
else
    log_step "Creating bridge $AGENT_VM_BRIDGE ($AGENT_VM_BRIDGE_ADDR)..."
    sudo incus network create "$AGENT_VM_BRIDGE" \
        ipv4.address="$AGENT_VM_BRIDGE_ADDR" \
        ipv4.nat=true \
        ipv6.address=none \
        dns.mode=none \
        raw.dnsmasq="$(printf 'dhcp-option=option:dns-server,%s\nport=0\n' "$AGENT_VM_DNS")"
fi

profile_devices="$(sudo incus profile device list default)"
grep -qx root <<< "$profile_devices" \
    || sudo incus profile device add default root disk path=/ pool=default
grep -qx eth0 <<< "$profile_devices" \
    || sudo incus profile device add default eth0 nic network="$AGENT_VM_BRIDGE" name=eth0

# --- Layer 1: UFW on the host ---
# prepend: правила bootstrap (allow ssh/80/445 отовсюду) стоят раньше и иначе
# открыли бы хост для VM. Порядок вызовов обратный итоговому.
log_step "Configuring UFW for $AGENT_VM_BRIDGE..."
sudo ufw route prepend allow in on "$AGENT_VM_BRIDGE" > /dev/null
for cidr in "${AGENT_VM_BLOCKED_CIDRS[@]}"; do
    sudo ufw route prepend deny in on "$AGENT_VM_BRIDGE" to "$cidr" > /dev/null
done
sudo ufw prepend deny in on "$AGENT_VM_BRIDGE" > /dev/null
sudo ufw prepend allow in on "$AGENT_VM_BRIDGE" to any port 67 proto udp > /dev/null

# --- Layer 2: Incus network ACL ---
if sudo incus network acl show "$ACL_NAME" > /dev/null 2>&1; then
    log_info "Incus ACL $ACL_NAME already exists"
else
    log_step "Creating Incus ACL $ACL_NAME..."
    sudo incus network acl create "$ACL_NAME"
    blocked="$(IFS=,; echo "${AGENT_VM_BLOCKED_CIDRS[*]}")"
    sudo incus network acl rule add "$ACL_NAME" egress action=reject destination="$blocked"
fi
sudo incus network set "$AGENT_VM_BRIDGE" \
    security.acls="$ACL_NAME" \
    security.acls.default.egress.action=allow \
    security.acls.default.ingress.action=allow

# --- The VM ---
if sudo incus info "$AGENT_VM_NAME" > /dev/null 2>&1; then
    log_info "VM $AGENT_VM_NAME already exists"
else
    log_step "Creating VM $AGENT_VM_NAME ($AGENT_VM_CPU vCPU, $AGENT_VM_MEMORY RAM, $AGENT_VM_DISK disk)..."
    USER_DATA="$(mktemp)"
    cat > "$USER_DATA" << EOF
#cloud-config
package_update: true
packages: [git, curl, zsh, tmux, jq, build-essential, openssh-server, ca-certificates]
users:
  - name: ${AGENT_VM_USER}
    shell: /bin/bash
    groups: [sudo]
    sudo: "ALL=(ALL) NOPASSWD:ALL"
    lock_passwd: true
runcmd:
  - sh -c 'curl -fsSL --retry 3 https://get.chezmoi.io | sh -s -- -b /usr/local/bin'
EOF
    # < /dev/null: без терминала incus init ждёт YAML-конфиг из stdin и висит.
    sudo incus init "$AGENT_VM_IMAGE" "$AGENT_VM_NAME" --vm \
        -c limits.cpu="$AGENT_VM_CPU" \
        -c limits.memory="$AGENT_VM_MEMORY" \
        -c boot.autostart=true \
        -d root,size="$AGENT_VM_DISK" < /dev/null
    sudo incus config set "$AGENT_VM_NAME" cloud-init.user-data - < "$USER_DATA"
    rm -f "$USER_DATA"
    sudo incus config device override "$AGENT_VM_NAME" eth0 ipv4.address="$AGENT_VM_ADDR"
fi

if [[ "$(sudo incus list "$AGENT_VM_NAME" -f csv -c s)" != "RUNNING" ]]; then
    log_step "Starting VM..."
    sudo incus start "$AGENT_VM_NAME"
fi

log_step "Waiting for the VM agent and cloud-init (first boot installs packages)..."
for _ in $(seq 1 60); do
    vm true 2> /dev/null && break
    sleep 5
done
vm true || die "VM agent did not come up in 5 minutes: sudo incus console $AGENT_VM_NAME --show-log"
vm cloud-init status --wait > /dev/null || die "cloud-init failed: sudo incus exec $AGENT_VM_NAME -- cloud-init status --long"

# --- Tailnet: the VM's own tagged node ---
# A tagged node gets only what the tailnet policy grants its tag. The bridge
# rules above stay: they keep the VM from using the host's tailnet identity.
TS_HOST_FQDN="${TS_HOSTNAME}.${TS_TAILNET_DOMAIN}"
if [[ -n "$AGENT_VM_TS_TAG" ]]; then
    TS_HOST_IP="$(tailscale ip -4 | head -1)"
    [[ -n "$TS_HOST_IP" ]] || die "Host has no tailnet IP: run 10-setup-tailscale.sh first"

    if ! vm bash -c 'command -v tailscale' > /dev/null 2>&1; then
        log_step "Installing Tailscale in the VM..."
        vm bash -c 'curl -fsSL https://tailscale.com/install.sh | sh' > /dev/null \
            || die "Tailscale install failed in the VM"
    fi

    # accept-dns=false keeps the VM on public DNS, so the host name comes from /etc/hosts.
    vm bash -c "sed -i '/ ${TS_HOST_FQDN}\$/d' /etc/hosts && echo '${TS_HOST_IP} ${TS_HOST_FQDN}' >> /etc/hosts"

    log_step "Joining the tailnet as $AGENT_VM_TS_TAG (first run prints a login URL)..."
    vm tailscale up --advertise-tags="$AGENT_VM_TS_TAG" --hostname="$AGENT_VM_NAME" \
        --ssh=false --accept-dns=false --accept-routes=false \
        || die "tailscale up failed in the VM: is $AGENT_VM_TS_TAG declared in tagOwners?"
fi

# --- Verify isolation from inside the VM ---
log_step "Verifying network isolation..."
vm curl -fsS -m 15 -o /dev/null https://github.com \
    || die "VM has no internet access (DNS or forwarding)"

for target in "$BRIDGE_IP" "${NET_IP%/*}" "$NET_GATEWAY"; do
    for port in 22 53 80 445; do
        if vm timeout 4 bash -c "exec 3<>/dev/tcp/$target/$port" > /dev/null 2>&1 < /dev/null; then
            die "ISOLATION BROKEN: VM reaches $target:$port"
        fi
    done
done
log_info "Isolation OK: internet reachable; host, LAN and router are not"

if [[ -n "$AGENT_VM_TS_TAG" ]]; then
    vm curl -fsS -m 20 -o /dev/null "https://${TS_HOST_FQDN}:${TS_INFISICAL_SERVE_PORT}/api/status" \
        || die "VM does not reach Infisical over the tailnet: check the grant for $AGENT_VM_TS_TAG"

    for port in 22 80 443 "$TS_EXECUTOR_SERVE_PORT"; do
        if vm timeout 4 bash -c "exec 3<>/dev/tcp/$TS_HOST_IP/$port" > /dev/null 2>&1 < /dev/null; then
            die "ISOLATION BROKEN: VM reaches $TS_HOST_IP:$port over the tailnet"
        fi
    done
    log_info "Tailnet OK: VM reaches Infisical :${TS_INFISICAL_SERVE_PORT} and nothing else on the host"
fi

# --- Weekly export to the RAID ---
log_step "Installing the weekly VM export timer..."
PROJECT_DIR="$(dirname "$(dirname "$SCRIPT_DIR")")"
sed -e "s|__PROJECT_DIR__|$PROJECT_DIR|g" -e "s|__USER__|$USER|g" \
    "$PROJECT_DIR/scripts/systemd/agent-vm-backup.service" \
    | sudo tee /etc/systemd/system/agent-vm-backup.service > /dev/null
sudo install -m 644 "$PROJECT_DIR/scripts/systemd/agent-vm-backup.timer" \
    /etc/systemd/system/agent-vm-backup.timer
sudo systemctl daemon-reload
sudo systemctl enable --now agent-vm-backup.timer

# --- Contents: my-mac-setup role ---
if [[ -n "$AGENT_VM_CHEZMOI_ROLE" ]]; then
    log_step "Applying chezmoi role $AGENT_VM_CHEZMOI_ROLE from $AGENT_VM_CHEZMOI_REPO..."
    vm sudo -iu "$AGENT_VM_USER" env MMS_MACHINE_ROLE="$AGENT_VM_CHEZMOI_ROLE" \
        chezmoi init --apply "$AGENT_VM_CHEZMOI_REPO"
    # The role installs zsh and loads PATH and GH_TOKEN from ~/.zshenv.
    # cloud-init creates the user before zsh exists, so the shell is set here.
    if vm test -x /usr/bin/zsh; then
        vm usermod -s /usr/bin/zsh "$AGENT_VM_USER"
    fi
else
    log_warn "AGENT_VM_CHEZMOI_ROLE is empty: VM has no herdr, nono or agents yet (Seigiard/my-mac-setup#250)"
fi

log_info "Agent VM ready: $AGENT_VM_NAME at $AGENT_VM_ADDR"
log_info "Shell from the host: sudo incus exec $AGENT_VM_NAME -- sudo -iu $AGENT_VM_USER"
log_info "Snapshot before risky work: sudo incus snapshot create $AGENT_VM_NAME <name>"
