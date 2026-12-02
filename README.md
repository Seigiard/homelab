# Homelab

Automated setup scripts for Ubuntu home server.

## Quick Install

```bash
curl -fsSL https://raw.githubusercontent.com/seigiard/homelab/main/scripts/setup.sh | bash
```

The script will:

1. Install git and clone repository to `/opt/homelab`
2. Update system (apt update/upgrade)
3. Install packages (zsh, micro, zoxide, htop, mc, jq, ffmpeg, mediainfo, chafa, etc.)
4. Setup Oh-My-Zsh with plugins
5. Configure git
6. Setup Avahi (mDNS)
7. Apply dotfiles
8. Install Docker
9. Generate SSH key for GitHub (interactive step)

## Project Structure

```
homelab/
├── scripts/
│   ├── setup.sh              # Entry point (curl | bash)
│   ├── bootstrap.sh          # Docker, directories, permissions
│   ├── healthcheck.sh        # Post-install verification
│   ├── lib/
│   │   ├── config.sh         # Shared variables
│   │   └── tui.sh            # TUI library
│   ├── setup/                # Modular install steps (00-08)
│   └── docker/               # Service management (deploy/stop/rebuild/remove/status)
├── dotfiles/                  # Symlinked to ~
├── services/                  # Docker services (one dir per service)
└── docs/plans/                # Implementation decision records
```

## Running Services

```bash
./scripts/docker/deploy.sh           # Deploy all services
./scripts/docker/deploy.sh traefik   # Deploy single service
./scripts/docker/stop.sh             # Stop all
./scripts/docker/rebuild.sh          # Rebuild (pull + restart)
./scripts/docker/remove.sh           # Stop + remove containers
./scripts/docker/status.sh           # Container status
```

After first deployment, containers auto-start on reboot (`restart: unless-stopped`).

## Services

Each service lives in `services/<name>/docker-compose.yml`. List all services:

```bash
ls services/
```

Services are accessed via two domain patterns:

- **Local HTTP:** `<name>.home.local` (mDNS via Avahi)
- **Local/External HTTPS:** `<name>.1218217.xyz` (Let's Encrypt + Cloudflare Tunnel)
- **Tailnet-only:** Executor at `https://home.tailc9825c.ts.net:4443` via Tailscale Serve

> **Note:** Local HTTPS requires split-horizon DNS (AdGuard Home) to resolve `*.1218217.xyz` to local IP.
> External access via Cloudflare Tunnel works independently.

### Executor (tailnet only)

Executor is the self-hosted MCP credentials gateway. It is not connected to
`traefik-net`: Docker publishes its HTTP port on loopback only, and Tailscale
Serve provides HTTPS to tailnet devices at
`https://home.tailc9825c.ts.net:4443`. The server's tailnet HTTPS port `:443`
remains Traefik's.

First start, in this order:

1. `./scripts/docker/deploy.sh executor`
2. `./scripts/setup/10-setup-tailscale.sh` — applies the Serve configuration;
   `deploy.sh` does not, so the URL does not answer before this step.
3. Open `https://home.tailc9825c.ts.net:4443` and finish setup at once. The
   first person to complete setup becomes the owner.

Executor creates its auth and
encryption keys in `/app/data`, bind-mounted at
`appdata/executor/data`; Backrest includes this directory in its appdata
backup. The database and generated encryption key must stay together. To
upgrade the pinned beta image: `./scripts/docker/stop.sh executor`, copy
`appdata/executor/data` while the container is stopped (a copy of a running
database can be inconsistent), change the tag, then
`./scripts/docker/deploy.sh executor`.

## Adding New Services

1. Create `services/myservice/docker-compose.yml`
2. Add Traefik labels for routing
3. Add Homepage labels for auto-discovery
4. Run `./scripts/docker/deploy.sh myservice`

Example labels:

```yaml
labels:
  # Traefik - HTTP (local backup)
  - traefik.enable=true
  - traefik.http.routers.myservice.rule=Host(`myservice.${LOCAL_DOMAIN:-home.local}`)
  - traefik.http.routers.myservice.entrypoints=web
  - traefik.http.services.myservice.loadbalancer.server.port=8080
  # Traefik - HTTPS (local primary)
  - traefik.http.routers.myservice-secure.rule=Host(`myservice.${EXTERNAL_DOMAIN:-1218217.xyz}`)
  - traefik.http.routers.myservice-secure.entrypoints=websecure
  - traefik.http.routers.myservice-secure.tls=true
  - traefik.http.routers.myservice-secure.tls.certresolver=cloudflare
  # Authelia protection (optional - for services requiring auth)
  - traefik.http.routers.myservice-secure.middlewares=authelia@docker
  # Homepage
  - homepage.group=Services
  - homepage.name=My Service
  - homepage.icon=myservice
  - homepage.href=https://myservice.${EXTERNAL_DOMAIN:-1218217.xyz}
```

> **Feed services (OPDS, podcast RSS):** podcast/OPDS clients can't follow
> Authelia's SSO cookie redirect. Use the shared HTTP Basic Auth middleware
> instead — `middlewares=basic-auth@docker` — so clients subscribe with
> `https://user:pass@myservice.1218217.xyz/...`. Credentials live in `.env` as
> `BASIC_AUTH_USERS` (htpasswd format). Wrap the value in single quotes with a
> single `$` — `deploy.sh` sources `.env` via bash, so single quotes stop `$`
> from being mangled: `BASIC_AUTH_USERS='feeds:$2y$05$...'`. Used by `ytpod`,
> `opds`, `opml`. Generate: `htpasswd -nbB feeds 'password'`, then wrap in `'...'`.

## Healthcheck

Verify system state after installation:

```bash
cd ~/homelab
./scripts/healthcheck.sh
```

Checks:

- Installed packages (zsh, git, jq, micro, zoxide, etc.)
- User shell (zsh)
- SSH key
- Git config
- Hostname
- Dotfiles (symlinks)
- Docker (daemon, compose, traefik-net network)

## Re-running Individual Steps

After installation, you can re-run any step:

```bash
cd ~/homelab
./scripts/setup/07-setup-ssh-key.sh
```

## Troubleshooting

### Chrome/Firefox can't open \*.home.local

Safari uses the system mDNS resolver and works immediately. Chrome and Firefox use their own DNS resolvers which may cache failed requests to `.local` domains.

**Solution — clear browser DNS cache:**

**Chrome:**

```
chrome://net-internals/#dns → Clear host cache
```

**Firefox:**

```
about:networking → DNS → Clear DNS Cache
```

After clearing cache, `*.home.local` should work in all browsers.

## Configuration

Main variables in `scripts/lib/config.sh`:

```bash
GITHUB_USER="seigiard"
GITHUB_EMAIL="seigiard@gmail.com"
INSTALL_PATH="/opt/homelab"
HOSTNAME="home"
```

## Backup Setup

### 1. Configure rclone

rclone is installed automatically. Configure a remote for backups:

```bash
rclone config
```

Example: Add Google Drive remote named `gdrive`:

1. Choose `n` (new remote)
2. Name: `gdrive`
3. Storage: `drive` (Google Drive)
4. Follow OAuth flow in browser

Verify configuration:

```bash
rclone listremotes        # Should show: gdrive:
rclone lsd gdrive:        # List folders
```

### 2. Configure Backrest

After deploying Backrest (`./scripts/docker/deploy.sh backrest`):

1. Open http://backup.home.local
2. **Add Repository**:
   - URI: `rclone:gdrive:backups/homelab`
   - Password: create a strong encryption password (save it!)
3. **Add Backup Plans**:
   - Path: `/backup/appdata` → container configs
   - Path: `/backup/users` → user data
   - Schedule: `0 3 * * *` (daily at 3 AM)
4. **Test**: Run backup manually, verify in Google Drive

Backrest uses [restic](https://restic.net/) for encrypted, deduplicated backups.

## SSL Setup (HTTPS for Local Access)

For local HTTPS access to `*.1218217.xyz`, configure Let's Encrypt certificates via Cloudflare DNS challenge.

### 1. Create Cloudflare API Token

1. Go to Cloudflare Dashboard → My Profile → API Tokens
2. Create Token with permissions: `Zone:DNS:Edit` for zone `1218217.xyz`
3. Save the token

### 2. Configure Environment Variables

Add to your `.env`:

```bash
ACME_EMAIL=your-email@example.com
CF_DNS_API_TOKEN=your-cloudflare-api-token
```

### 3. Create acme.json

```bash
touch services/traefik/data/acme.json
chmod 600 services/traefik/data/acme.json
```

### 4. Rebuild Traefik

```bash
./scripts/docker/rebuild.sh traefik
```

### 5. Configure Split-Horizon DNS (AdGuard Home)

In AdGuard Home (http://dns.home.local), add DNS rewrites:

```
*.1218217.xyz → 192.168.1.41  (your server IP)
```

This makes local devices resolve `*.1218217.xyz` to the local server while external access continues via Cloudflare Tunnel.

### 6. Verify

```bash
# Check certificate issuance
docker logs traefik 2>&1 | grep -i "acme\|certificate"

# Test HTTPS locally
curl -v https://traefik.1218217.xyz
```

## Remote Access (Tailscale)

Tailscale (mesh VPN) gives **SSH to the host, device-to-device mesh, and HTTPS access to Executor on port 4443** over a private tailnet — no public port forwarding. Runs on the host (like NUT), not in Docker. Setup: `scripts/setup/10-setup-tailscale.sh` (interactive login on first run). Variables: `TS_*` in `scripts/lib/config.sh`.

- **Tailscale SSH** — `ssh seigiard@home` (or `tailscale ssh seigiard@home`) from any tailnet device, no SSH keys / port forwarding.
- **Mesh** — your devices reach each other over the tailnet.
- **Executor** — `https://home.tailc9825c.ts.net:4443`; Tailscale Serve forwards to a loopback-only container port. Port 443 remains Traefik's.

The tailnet is single-user (trusted zone): SSH to `home` is gated by tailnet membership, independent of the UFW `:22` key-auth rule.

**Remote access to services** (`*.1218217.xyz` from outside) goes through the **Cloudflare Tunnel + Authelia**, independent of Tailscale — see "SSL Setup" and the `cloudflared` service. The server's tailnet IP also serves Traefik directly (`https://<tailnet-ip>` with the right `Host`), but that is a diagnostic/admin path, not the primary route.

> `accept-dns=false` on the server is intentional — it would otherwise break the AdGuard split-horizon. **Never advertise the server's own IP as a Tailscale subnet route** — it is self-referential and breaks local LAN access. Details and pitfalls are in `ENVIRONMENT.md` → "Tailscale".
