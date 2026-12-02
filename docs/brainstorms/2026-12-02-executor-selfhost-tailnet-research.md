# Research: self-hosted Executor, reachable only from the tailnet

Date: 2026-12-02. Kind: change. Status: research, no decision yet.

Task (user): add Executor (https://executor.sh/docs/run/self-host) to the homelab. It must work only inside the Tailscale network.

Grades: **read** = read in a doc or file; **ran** = command output; **inferred** = reasoning, not checked.

## Facts about Executor

| # | Fact | Source | Grade |
|---|------|--------|-------|
| E1 | Executor keeps service credentials as "accounts", exposes "tools" to agents through one MCP endpoint; the agent never sees the credential. | https://executor.sh/docs | read |
| E2 | Self-host is one container: API, MCP, auth, dashboard, app runtime, embedded PGlite DB. No Postgres, no worker, no required env vars. | https://executor.sh/docs/run/self-host | read |
| E3 | Image `ghcr.io/usefulsoftwareco/executor-selfhost:2.0.0-beta.79`, multi-arch (amd64, arm64), built 2026-11-25. Only beta tags exist. | registry manifest via ghcr.io API | ran |
| E4 | Image config: `User 0` (root), port `4400`, `HOST=0.0.0.0`, `VOLUME /app/data`, built-in HEALTHCHECK `executor-host health` (start period 120 s). | registry config blob | ran |
| E5 | Image env bakes `EXECUTOR_POSTHOG_HOST=https://us.i.posthog.com` and a PostHog key: analytics on by default. Off with `DO_NOT_TRACK=1` or `EXECUTOR_DISABLE_ANALYTICS=1`. | registry config blob; https://executor.sh/docs/reference/self-host-env | ran + read |
| E6 | `/app/data` holds the DB, apps, and generated `auth-secret.key` + `encryption.key`. Losing the key makes stored credentials unreadable. Back up the whole volume. `/app/motel-data` (telemetry) is ephemeral. | https://executor.sh/docs/run/self-host/storage-and-updates | read |
| E7 | One replica per `/app/data` volume. | https://executor.sh/docs/run/self-host | read |
| E8 | Own login: email+password, optional OIDC SSO. The first person who completes setup at `BETTER_AUTH_URL` becomes owner, no setup secret. | https://executor.sh/docs/run/self-host/sign-in-and-sso, /deploy | read |
| E9 | `BETTER_AUTH_URL` must match the exact scheme, host and port users open. | https://executor.sh/docs/reference/self-host-env | read |
| E10 | Documented private options: Tailscale Serve (`BETTER_AUTH_URL=https://<host>.<tailnet>.ts.net:4443`) and plain HTTP on a trusted LAN. | https://executor.sh/docs/run/self-host/deploy | read |
| E11 | On a tailnet-only setup, OAuth to providers works: the browser on the tailnet handles the `/api/oauth/callback` redirect. Only `EXECUTOR_OAUTH_CLIENT_METADATA_URL` needs a public HTTPS URL, and it is optional. | https://executor.sh/docs/run/self-host/oauth-clients, /deploy | read |
| E12 | MCP: streamable HTTP at `<origin>/mcp`. Auth by browser OAuth or a personal access token (`Authorization: Bearer`). | https://executor.sh/docs/mcp-clients | read |
| E13 | Outbound calls: update check to npm (off: `EXECUTOR_NO_UPDATE_CHECK=1`), app catalog `catalog.executor.sh` (off: `EXECUTOR_CATALOG_URL=off`), registry `api.executor.sh`, npm registry. | https://executor.sh/docs/run/self-host/deploy, /storage-and-updates | read |
| E14 | No data migrates from Executor Local or Executor 1: the server starts empty. | https://executor.sh/docs/run/self-host/storage-and-updates | read |
| E15 | License MIT, ~4.7k stars, last push 2026-12-01. | `gh api repos/UsefulSoftwareCo/executor` | ran |
| E16 | Docs give no CPU/RAM figures and no compose file for the published image. | docs pages above | read |

## Facts about the homelab

| # | Fact | Source | Grade |
|---|------|--------|-------|
| H1 | Today Executor on this Mac is **Executor Local**, stdio MCP: `~/.local/bin/executor mcp`. | `~/.claude.json`, `claude mcp list` | ran |
| H2 | Tailscale runs on the host, node `home` = `100.78.130.93`, `home.tailc9825c.ts.net`. MagicDNS on. HTTPS certs on in the tailnet (CertDomains present on the Mac). | local `tailscale status --json` | ran |
| H3 | Tailscale role today is SSH + mesh only; services go out through Cloudflare Tunnel + Authelia. Tailnet is single-user, a trusted zone. | `ENVIRONMENT.md:282-299`, `README.md:262-273` | read |
| H4 | Traefik publishes `0.0.0.0:80/443/8080`; tailnet IP reaches Traefik directly (diagnostic path). | `services/traefik/docker-compose.yml`, `ENVIRONMENT.md:299` | read |
| H5 | Services follow one pattern: `services/<name>/docker-compose.yml`, `traefik-net`, Traefik labels for `*.home.local` and `*.1218217.xyz`, Homepage labels, resource limits. | `services/dozzle/docker-compose.yml` | read |
| H6 | `*.1218217.xyz` is reachable from the internet through cloudflared → Traefik. The tunnel routes are in the Cloudflare dashboard (token only in repo). | `services/cloudflared/docker-compose.yml` | read |
| H7 | Restic (backrest) backs up all of `appdata` (`/backup/appdata`). | `services/backrest/docker-compose.yml:4-5,28` | read |
| H8 | Images that declare `VOLUME` need a bind on the volume root, or anonymous volumes pile up. | `CLAUDE.md` (project) | read |
| H9 | Server: 32 GB RAM. | `ENVIRONMENT.md:12` | read |
| H10 | `10-setup-tailscale.sh` sets prefs with `tailscale set`; it has no Serve config. | `scripts/setup/10-setup-tailscale.sh` | read |
| H11 | PLAN: server as a herdr remote machine with an agent stack synced from my-mac-setup. Server-side agents would also need Executor. | `PLAN.md:12` | read |
| H12 | SSH to `home` from this session failed: `Host key verification failed`. Server state (serve status, ports) not observed. | `ssh -o BatchMode=yes seigiard@home` | ran |

## Inferences

| # | Claim | Grade |
|---|-------|-------|
| I1 | Tailscale Serve on tailnet `:443` would take over that port from Traefik for tailnet clients and break the diagnostic path (H4). Use another port, e.g. `:4443` as the docs do. | inferred (tailscaled intercepts serve ports on the tailnet IP) |
| I2 | Binding Docker to the tailnet IP (`100.78.130.93:4400:4400`) fails container start when tailscaled is not up before Docker after reboot. | inferred |
| I3 | Plain HTTP origin may break MCP OAuth in clients: the MCP auth spec requires HTTPS for auth endpoints except localhost. A PAT avoids OAuth. | inferred, not tested |
| I4 | A Traefik route on `executor.1218217.xyz` with an IP allowlist works on the LAN, but off-LAN tailnet clients resolve the name publicly to Cloudflare and are blocked; needs Tailscale split-DNS to AdGuard or a separate name. | inferred |
| I5 | A Serve cert puts `home.tailc9825c.ts.net` in public Certificate Transparency logs. The name is already there for the Mac (CertDomains). | inferred from H2 |
| I6 | Agents on the server can reach `127.0.0.1:4400`, but `BETTER_AUTH_URL` mismatch matters for browser login and OAuth only; MCP with a PAT should work. | inferred |

## Verdicts on the task's claims

| Claim | Verdict |
|-------|---------|
| Executor can be self-hosted per the linked page. | **True** (E2, E3). Single container, beta only. |
| It can work only inside the tailnet. | **True**, and the docs document this exact path: Tailscale Serve (E10). OAuth to providers works without a public URL (E11). |

## Options

### A. Container on loopback + Tailscale Serve (HTTPS on `home.tailc9825c.ts.net:4443`)
- Does: `services/executor/docker-compose.yml`, ports `127.0.0.1:4400:4400`, bind `appdata/executor/data:/app/data`, `BETTER_AUTH_URL=https://home.tailc9825c.ts.net:4443`, `DO_NOT_TRACK=1`, pinned beta tag. Not on `traefik-net`, no Traefik labels. `tailscale serve --bg --https=4443 http://127.0.0.1:4400` once, or as a step in `10-setup-tailscale.sh`.
- Leaves unsolved: no `*.home.local` / Homepage link via Traefik (a Homepage label with an `href` still works); Serve config lives in tailscaled state, outside the repo, unless a setup step applies it.
- Could break: nothing in Traefik or Cloudflare. Port 443 on the tailnet stays Traefik's (I1).
- Size: small. One compose file, one setup line, docs.

### B. Container on the tailnet IP, plain HTTP (`http://home:4400`)
- Does: ports `100.78.130.93:4400:4400`, `BETTER_AUTH_URL=http://home.tailc9825c.ts.net:4400`.
- Leaves unsolved: no TLS (WireGuard still encrypts the link); MCP OAuth over HTTP is uncertain (I3).
- Could break: container fails to start after reboot when Tailscale comes up late (I2).
- Size: smallest.

### C. Traefik route on `executor.1218217.xyz` + IP allowlist (tailnet + LAN)
- Does: the usual service pattern with an `ipAllowList` middleware for `100.64.0.0/10` (and the LAN if wanted), no Cloudflare hostname.
- Leaves unsolved: off-LAN tailnet clients resolve the name to Cloudflare (I4); needs Tailscale split-DNS to AdGuard, which the project avoided so far.
- Could break: a mistake in the allowlist or a wildcard tunnel route exposes the owner-claim setup page (E8) to the internet.
- Size: medium, plus DNS work.

### D. Leave it: keep Executor Local on the Mac
- Does: nothing.
- Leaves unsolved: credentials and tools stay on one Mac; server agents (H11) and other devices cannot use them.
- Could break: nothing.
- Size: none.

## Recommendation

A. It is the path the Executor docs give for a tailnet, it does not touch Traefik, Cloudflare or AdGuard, and the tailnet already has MagicDNS and HTTPS certs on (H2). Bind `/app/data` into `appdata` so restic backs up the DB and the encryption key (H7, H8).

## Not verified
- Server-side: `tailscale serve status`, free port 4443, tailscaled version — SSH failed (H12).
- Whether Claude Code / Codex MCP OAuth works against the Serve origin; the docs show it for Codex (E10).
- RAM/CPU use of the container (E16).
- Whether `/app/motel-data` growth matters if left ephemeral.
- Whether a beta upgrade breaks data; the docs require a backup before each upgrade.

---

# Round 2 (2026-12-02): SSH check; Phase and Infisical as a source of env values for Executor

## SSH

| # | Fact | Source | Grade |
|---|------|--------|-------|
| S1 | `~/.ssh/config` has no `Host home`. The server alias is `server` (`HostName home.tailc9825c.ts.net`, `User seigiard`, key `~/.ssh/mbp2026`). | `~/.ssh/config:21-27`, `ssh -G home` | ran |
| S2 | `ssh home` falls to defaults (user `andrew.b`, host `home`); `known_hosts` has no entry for `home`, so `BatchMode=yes` gives `Host key verification failed`. The round-1 failure (H12) was my wrong alias, not a server fault. | `ssh-keygen -F home` (empty), `ssh-keygen -F home.tailc9825c.ts.net` (ed25519 entry) | ran |
| S3 | `ssh server` works: hostname `home`, Tailscale 1.104.7, `No serve config`, ports 4400/4443/8443 free (443 taken by Traefik), 15 GiB RAM available, 26 containers. | `ssh server '...'` | ran |
| S4 | Side note: `appdata` has dirs without a `services/` entry (`agent-vm`, `immich`, `monitoring`, `qbittorrent`, `ttrpg-map-viewer`, `peanut`). Not in scope. | `ls /opt/homelab/appdata` | ran |

H12 is now answered: Serve is unused and port 4443 is free, so option A has no conflict on the server.

## What Executor can take from env

| # | Fact | Source | Grade |
|---|------|--------|-------|
| X1 | Account credentials (the API keys agents use) are entered in the dashboard or a browser connect link and stored AES-256-GCM in Executor's DB. No external secret provider, no `op://`/`env:` reference syntax, no import. | https://executor.sh/docs/security/credentials, /docs/connect-an-account, /docs/build/accounts | read |
| X2 | REST API with a PAT is read-only inventory; no documented call creates accounts with secret values. CLI has no account-create command (apps CLI pages not read). | https://executor.sh/docs/api-keys, /docs/reference/cli/tools | read |
| X3 | Secret env vars of self-host: `BETTER_AUTH_SECRET`, `EXECUTOR_ENCRYPTION_KEY` (both auto-generated into `/app/data` if unset), `EXECUTOR_OAUTH_{GOOGLE,GITHUB,SLACK}_CLIENT_SECRET` (+ `_CLIENT_ID`), `SSO_CLIENT_SECRET`, `EXECUTOR_ANALYTICS_SECRET`. No SMTP. | https://executor.sh/docs/reference/self-host-env | read |

Conclusion: a secrets manager can feed Executor only its own 2–8 operational values, not the service credentials it manages. **read**

## Phase (self-host)

| # | Fact | Source | Grade |
|---|------|--------|-------|
| P1 | Stack: nginx (built locally), frontend, backend, worker, one-shot migrations, postgres 15, redis. Images `:latest`. Min 2 CPU / 2 GB, rec. 8 CPU / 16 GB. | https://docs.phase.dev/self-hosting/docker-compose, https://docs.phase.dev/self-hosting | read |
| P2 | Needs HTTPS (self-signed allowed). Tailnet variant adds a `tailscale/tailscale` container as its own node `phase`, needs `TS_AUTHKEY`; ports can be removed for tailnet-only. | https://docs.phase.dev/self-hosting/tailscale | read |
| P3 | Password login without SSO/SMTP (`ENABLE_PASSWORD_AUTH=true`, `SSO_PROVIDERS=`). | `.env.example`, envars page | read |
| P4 | Delivery: `phase run`, `phase secrets export` (dotenv), service token `PHASE_SERVICE_TOKEN` + `PHASE_HOST`. Docs show only images you build; no recipe for a foreign image. No watch/hot reload. | https://docs.phase.dev/cli/commands, /integrations/platforms/docker | read |
| P5 | End-to-end encryption (libsodium); server cannot decrypt, except service accounts created via API (server-side keys). | https://docs.phase.dev/security/architecture | read |
| P6 | MIT core + `ee/`. Self-host Free: no telemetry, 3 environments. Rotation, RBAC = Pro; dynamic secrets, OIDC SSO = Enterprise. Lists "Phase Agents Relay" (AI egress credential proxy) as included — overlaps Executor's role; not read. | https://phase.dev/pricing | read |

## Infisical (self-host)

| # | Fact | Source | Grade |
|---|------|--------|-------|
| N1 | Stack: backend, postgres (14+), redis (required). Min 2 CPU / 4 GB; requirements page says 4–8 GB for backend alone. | https://infisical.com/docs/self-hosting/deployment-options/docker-compose, /configuration/requirements | read |
| N2 | Required: `ENCRYPTION_KEY`, `AUTH_SECRET`, `DB_CONNECTION_URI`, `REDIS_URL`, `SITE_URL`. Losing `ENCRYPTION_KEY` = secrets unrecoverable. Server reads plaintext (no E2EE). | envars page, compose page | read |
| N3 | Private `SITE_URL` (ts.net) not documented; no HTTPS = secure cookies dropped (FAQ workaround `HTTPS_ENABLED=false`). | FAQ | read |
| N4 | Delivery: `infisical sm run -- cmd` (with `--watch`), `secrets export` (dotenv), Agent renders templates to files (systemd, no Docker sidecar doc). Universal Auth machine identity; 3 failed logins lock it for 5 min. | /docs/cli/reference-agents, /integrations/platforms/docker, /identities/universal-auth | read |
| N5 | `TELEMETRY_ENABLED` default `true`; update check weekly. MIT core + `ee`; SAML SSO, IP allowlists = paid. | envars, README | read |

## Inferences

| # | Claim | Grade |
|---|-------|-------|
| I7 | "Secret zero" stays: Phase/Infisical need their own keys plus a service token on the host to fetch values. The token lands in a `.env` or the deploy script — the same place the Executor values would live today. | inferred |
| I8 | Executor's image is not ours: delivery means either `export` → env file at `deploy.sh` time, or mounting the CLI and overriding the entrypoint. Values become container env, visible via `docker inspect`. | inferred |
| I9 | Phase tailnet variant uses `TS_AUTHKEY`, which `ENVIRONMENT.md` deliberately avoids. Alternative: Phase nginx on loopback + host Tailscale Serve on another port (e.g. 8443) — not in Phase docs. | inferred |
| I10 | For Executor alone (2 values that it generates itself) either manager is 3–7 extra containers for no gain. They pay off only as a replacement of the homelab `.env` across all services. | inferred |

## Options (round 2)

- **A2. No manager: Executor generates its keys into `appdata/executor`, restic backs them up.** Leaves: secrets stay in `.env` / `appdata` as today. Breaks: nothing. Size: none on top of option A.
- **B2. Phase, tailnet-only, `phase secrets export` at deploy.** Leaves: account credentials still live in Executor (X1); secret zero (I7). Breaks: adds 7 containers, `:latest` images, auth-key or a new Serve port. Size: medium–large.
- **C2. Infisical, tailnet-only, `export`/`run` at deploy.** Leaves: same as B2; private-hostname HTTPS untested. Breaks: telemetry on by default, identity lockout on crash loop. Size: medium–large.
- **D2. Secrets manager as a separate homelab project for all `.env` values.** Leaves: Executor unaffected. Size: large; needs its own research.

Recommendation: A2 now; decide D2 separately if the goal is the whole `.env`. Between Phase and Infisical for D2, Phase fits better (E2EE, no telemetry, documented Tailscale variant); Infisical has `--watch` and a template agent.
