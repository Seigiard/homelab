# Homelab

Automated setup scripts for Ubuntu home server.

## Development checks

Install Lefthook 2.2.1 or newer (`brew install lefthook` on macOS), then run
`make install-git-hooks` once per clone. The pre-commit hook checks staged Bash
syntax with `bash -n` and staged whitespace. These checks parse local files;
they do not run setup scripts or deploy services.

## Quick Install

```bash
curl -fsSL https://raw.githubusercontent.com/seigiard/homelab/main/scripts/setup.sh | bash
```

The script installs git, clones the repository to `/opt/homelab`, then runs the
steps in `scripts/setup/` in numeric order: system update, packages (list in
`scripts/lib/config.sh`), zsh, git, Avahi, dotfiles, Docker, SSH key, NUT,
Tailscale and the rest. The SSH key and Tailscale steps are interactive.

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
│   ├── setup/                # Modular install steps, NN-*.sh
│   └── docker/               # Service management (deploy/stop/rebuild/remove/status)
├── dotfiles/                  # Symlinked to ~
└── services/                  # Docker services (one dir per service)
```

## Running Services

```bash
./scripts/docker/deploy.sh           # Deploy all services
./scripts/docker/deploy.sh traefik   # Deploy single service
./scripts/docker/stop.sh             # Stop all
./scripts/docker/rebuild.sh          # Rebuild (pull/build + restart, then prune dangling images)
./scripts/docker/remove.sh           # Stop + remove containers
./scripts/docker/status.sh           # State, restart count, last exit, image ID and image creation time
```

Before deploying all services, complete [rclone setup](#1-configure-rclone) for Backrest.

After first deployment, containers auto-start on reboot (`restart: unless-stopped`).
With the optional [RAID snapshot setup](docs/raid-snapshots.md), systemd starts
data containers after the mount check. Use the same deploy and rebuild scripts
for running services. If startup or the initial health check fails, systemd restores
the previous container and the update reports failure. This does not undo changes
to shared files or databases. Direct Compose commands bypass this protection. To stop
a managed service, use `sudo systemctl disable --now homelab-data@NAME.service`.
Use `enable --now` to bring it back.

`container-drift-watch.timer` checks every five minutes for a changed container image
or a growing restart count and sends a Home Assistant phone notification.

## Shipping Changes

From the laptop repository root, switch to `main` with the service change
committed there and the local working tree clean. Then run:

```bash
./scripts/local/ship.sh traefik
```

`ship.sh` pushes `main`, checks that the server tree is clean, pulls, and deploys
the named services. Before deploying, it checks that the server HEAD matches the
local commit. After it exits successfully, confirm that the status table lists the
expected containers as running.

To run another command on the server, use `./scripts/local/hl '<command>'`.
Deliver version-controlled service changes through `ship.sh`.

## Services

Each service lives in `services/<name>/docker-compose.yml`. List all services:

```bash
ls services/
```

Services are accessed via two domain patterns:

- **Local HTTP:** `<name>.home.local` (mDNS via Avahi)
- **Local/External HTTPS:** `<name>.1218217.xyz` (Let's Encrypt + Cloudflare Tunnel)
- **Tailnet-only:** Executor at `https://home.tailc9825c.ts.net:4443` and Infisical at `https://home.tailc9825c.ts.net:4444` via Tailscale Serve

> **Note:** Local HTTPS requires split-horizon DNS (AdGuard Home) to resolve `*.1218217.xyz` to local IP.
> External access via Cloudflare Tunnel works independently.

### Hermes Agent

Hermes Agent (Nous Research) runs as a messaging gateway: the bot polls
Telegram. Its dashboard is at `https://hermes.1218217.xyz` (Authelia plus the
Hermes password). First run, in a server session: `docker exec -it hermes
hermes setup` (provider, model, Telegram bot token and allowed user IDs), then
`docker exec -it hermes hermes dashboard password`, then `docker restart hermes`. The `hermes-db-dump`
sidecar copies its SQLite databases to `appdata/hermes/dump` every night for
Backrest. Details: `ENVIRONMENT.md` → "Hermes Agent".

### Open WebUI

A ChatGPT-style web chat for Hermes at `https://chat.1218217.xyz`. Sign-in is
OpenID Connect against Authelia; the Authelia groups `openwebui` and
`openwebui-admin` decide who may sign in and who is admin. Each person talks to
their own Hermes profile. After the first sign-in, the admin grants each user
their model in Admin → Settings → Models. Details: `ENVIRONMENT.md` →
"Open WebUI".

### Librarium

A web UI for the family Obsidian vault at `https://obsidian.1218217.xyz`,
behind Authelia and then Librarium's own login (accounts `andrew`, admin, and
`yuliia`). The vault is the Syncthing folder
`users/andrew/sync/knowledge-base-family`, mounted at
`/vaults/knowledge-base-family`; register a new vault in the UI by such a path. The image
is built from a pinned upstream commit, so the first deploy takes 10–20 minutes.
Details: `ENVIRONMENT.md` → "Librarium".

### Executor (tailnet only)

Executor is the self-hosted MCP credentials gateway. It is not connected to
`traefik-net`: Docker publishes its HTTP port on loopback only, and Tailscale
Serve provides HTTPS to tailnet devices at
`https://home.tailc9825c.ts.net:4443`. The server's tailnet HTTPS port `:443`
remains Traefik's.

First start, from the laptop on `main`, in this order:

1. `./scripts/local/ship.sh executor`
2. `./scripts/local/hl './scripts/setup/10-setup-tailscale.sh'` — applies the
   Serve configuration and asks for the sudo password; `ship.sh` does not, so
   the URL does not answer before this step.
3. Open `https://home.tailc9825c.ts.net:4443` and finish setup at once. The
   first person to complete setup becomes the owner.

Executor creates its auth and
encryption keys in `/app/data`, bind-mounted at
`appdata/executor/data`; Backrest saves the keys there and takes SQLite copies
from `appdata/executor/dump`. It excludes live SQLite files. Restore the database
and its matching encryption key together. To
upgrade the pinned beta image: `./scripts/docker/stop.sh executor`, copy
`appdata/executor/data` while the container is stopped (a copy of a running
database can be inconsistent), change the tag, then
`./scripts/docker/deploy.sh executor`.

### Infisical (tailnet only)

Infisical is the self-hosted secrets server for dev containers. It is published
the same way as Executor: a loopback-only container port (`127.0.0.1:4410`) and
Tailscale Serve at `https://home.tailc9825c.ts.net:4444`.

First start, from the laptop on `main`, in this order:

1. Add `INFISICAL_ENCRYPTION_KEY`, `INFISICAL_AUTH_SECRET` and
   `INFISICAL_DB_PASSWORD` to the server's `.env` (commands in `.env.example`).
   Keep a copy of `INFISICAL_ENCRYPTION_KEY` outside the server: without it the
   database cannot be decrypted.
2. `./scripts/local/ship.sh infisical`
3. `./scripts/local/hl './scripts/setup/10-setup-tailscale.sh'` — applies the
   Serve configuration and asks for the sudo password.
4. Open `https://home.tailc9825c.ts.net:4444` and create the admin account at once.

Data lives in `appdata/infisical/postgres` and `appdata/infisical/redis`.
The `infisical-db-dump` container runs `pg_dump` on startup and at 02:45 daily.
Backrest saves `appdata/infisical/dump/infisical.sql` and excludes the live
PostgreSQL directory. Restore the dump with the original encryption key.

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

Setup installs rclone. Configure both backup remotes on the server:

```bash
rclone config
```

The server currently uses two remotes:

| Remote       | Storage                       | Capacity |
| ------------ | ----------------------------- | -------- |
| `dropbox`    | Dropbox                       | ~10 GB   |
| `ftp-backup` | HostBrr StorageBox (over FTP) | 1 TB     |

Keep the host config in 1Password as "RClone conf". Before deploying
Backrest, run this once as the server user. It copies only the two backup
remotes from the unencrypted host config. It stops if the destination file
already exists.

```bash
(
  set -eu
  umask 077
  dir="$HOME/.config/backrest-rclone"
  mkdir -p "$dir"
  test ! -e "$dir/rclone.conf"
  tmp=$(mktemp "$dir/.seed.XXXXXX")
  trap 'rm -f "$tmp"' EXIT
  awk '/^\[/ { keep = /^\[(dropbox|ftp-backup)\]$/ } keep' \
    "$HOME/.config/rclone/rclone.conf" > "$tmp"
  rclone --config "$tmp" listremotes | grep -Fx 'dropbox:'
  rclone --config "$tmp" listremotes | grep -Fx 'ftp-backup:'
  mv "$tmp" "$dir/rclone.conf"
)
```

Backrest needs a writable directory to replace the config when Dropbox
refreshes its OAuth token. The container runs as root and can take ownership
of its copy. The host keeps its own config and Google Drive credentials.
Keep the separate config outside `appdata` and Git. After changing credentials,
update the corresponding remote with `docker exec -it backrest rclone config`
and keep the recovery copy in 1Password current.

### 2. Configure Backrest

Deploy with `./scripts/docker/deploy.sh backrest` and verify both remotes:

```bash
docker exec backrest rclone listremotes
docker exec backrest rclone about dropbox:
docker exec backrest rclone lsd ftp-backup:
```

Open http://backup.home.local and add both repositories. Use
`rclone:dropbox:backups` and `rclone:ftp-backup:domains/949745329.xyz/public_ftp/backup/`.
Keep the restic passwords in a password manager. When restoring, use the
existing passwords.

Create two daily plans per repository. Use server local time.

| Plans | Time | Paths |
| --- | --- | --- |
| `Dropbox`, `FtpBackup` | 03:00 | `/backup/appdata` |
| `Vaults-Dropbox`, `Vaults-FtpBackup` | 03:20 | `/backup/users/andrew/sync/knowledge-base`, `/backup/users/andrew/sync/knowledge-base-family`, `/backup/users/andrew/sync/ttrpg` |

Keep 7 daily and 4 weekly snapshots per plan, plus 2 monthly on Dropbox
and 6 monthly on StorageBox. Apply the separate exclusions in
`ENVIRONMENT.md` before the first backup. Verify a snapshot for each plan.
Backrest covers only these three Obsidian vaults under `/mnt/data/users`.

Backrest uses [restic](https://restic.net/) for encrypted, deduplicated backups.
The plan config (repos, excludes, retention) lives in
`appdata/backrest/config/config.json` on the server, not in this repo.

### 3. Keep the backup set small

Dropbox only holds ~10 GB, so anything large and regenerable must be excluded
or it eats the quota and takes the repo with it. The current excludes, sizes and
the 2026-09-23 quota incident are in `ENVIRONMENT.md` → "Бэкапы (Backrest/restic)".

Two rules worth remembering:

- **A full repo cannot clean itself.** restic needs to write a lock file before
  it can prune, so once the remote is at quota every operation fails with
  `path/insufficient_space` and unused data stays forever. Keep headroom.
- **Retention pins mistakes.** One snapshot that accidentally caught 3 GB of
  Ollama model weights landed in the monthly bucket, where it would have sat for
  six months. Check the size column: `restic snapshots --no-lock --compact`
  should stay roughly level within each plan. Investigate sudden increases.

## Weekly RAID backup

On the home server, `homelab-cold.timer` runs on Wednesdays at 01:00 Europe/Bratislava.
The [backup job](scripts/cold-weekly.py) copies the live RAID tree to the dedicated
Seagate disk. Unchanged files share storage across the three latest accepted versions.
The job verifies new files each week and runs a full checksum comparison every three
calendar months. Check `systemctl list-timers homelab-cold.timer` and
`journalctl -u homelab-cold.service` for the schedule and results.
The [operating notes](PLAN.md#еженедельная-копия) cover the required disk and state files.

## Weekly Docker maintenance

On Sundays at 06:00 Europe/Bratislava, the server user's cron job runs
[Docker maintenance](scripts/docker/weekly-maintenance.sh) with `--clean`.
It prunes dangling images created over seven days ago and unused build cache older
than fourteen days. It leaves containers, volumes and networks intact.
Run `~/.local/bin/homelab-docker-maintenance --check` for a read-only inventory.
See [installation and logging](ENVIRONMENT.md#еженедельная-очистка-docker).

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

- **Tailscale SSH** — `tailscale ssh seigiard@home` from any tailnet device, no SSH keys / port forwarding.
- **Mesh** — your devices reach each other over the tailnet.
- **Executor** — `https://home.tailc9825c.ts.net:4443`; Tailscale Serve forwards to a loopback-only container port. Port 443 remains Traefik's.

The tailnet is single-user (trusted zone): SSH to `home` is gated by tailnet membership, independent of the UFW `:22` key-auth rule.

**Remote access to services** (`*.1218217.xyz` from outside) goes through the **Cloudflare Tunnel + Authelia**, independent of Tailscale — see "SSL Setup" and the `cloudflared` service. The server's tailnet IP also serves Traefik directly (`https://<tailnet-ip>` with the right `Host`), but that is a diagnostic/admin path, not the primary route.

> `accept-dns=false` on the server is intentional — it would otherwise break the AdGuard split-horizon. **Never advertise the server's own IP as a Tailscale subnet route** — it is self-referential and breaks local LAN access. Details and pitfalls are in `ENVIRONMENT.md` → "Tailscale".
