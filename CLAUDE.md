# Homelab

Автоматизированное развёртывание и управление домашним сервером на Ubuntu Server: Docker-сервисы за Traefik, Cloudflare Tunnel для внешнего доступа, mDNS для локальной сети.

**Claude Code работает на локальной машине (macOS), сервер — удалённый Ubuntu.** Docker-контейнеры, логи, `docker ps` — всё на сервере; `docker`-команды запускаются там, а вывод `docker ps`/`docker logs` от пользователя — тоже с сервера.

## Документация

- `ENVIRONMENT.md` — справочник по серверу. Читать перед работой с железом, дисками, сетью, DNS, бэкапами, Syncthing: там грабли и что уже пробовали.
- `PLAN.md` — roadmap. Читать, когда задача про новый сервис или незакрытый план.
- `README.md` — установка и первичная настройка для человека (EN).

## Структура проекта

```
scripts/
  setup.sh              # Точка входа (curl | bash)
  bootstrap.sh          # Docker, папки, права, firewall, smartd
  healthcheck.sh        # Проверка состояния после установки
  setup/                # Модульные шаги установки, NN-*.sh
  docker/               # Управление сервисами (deploy/stop/rebuild/remove/status)
  lib/config.sh         # Все переменные (пользователи, пакеты, пути)
  lib/tui.sh            # TUI-библиотека
services/               # Docker-сервисы: ls services/ = полный список
dotfiles/               # Симлинкуются в ~ при установке
```

## Архитектура

- **Локальная сеть:** `home.local` — mDNS через Avahi; `*.home.local` (HTTP) — wildcard в AdGuard, резолвится только у его клиентов (сервер, устройства с Tailscale)
- **Внешний доступ:** `*.1218217.xyz` (HTTPS через Cloudflare Tunnel + Let's Encrypt)
- **Reverse Proxy:** Traefik v3, auto-discovery через Docker labels, общая сеть `traefik-net`
- **Dashboard:** Homepage с Docker auto-discovery
- **Хранилище:** SSD для appdata, HDD (RAID1) для данных

## Ключевые пути на сервере

```
/opt/homelab/           # Репозиторий (symlink ~/homelab)
/opt/homelab/appdata/   # Конфиги контейнеров (SSD)
/mnt/data/public/       # Общие файлы (HDD)
/mnt/data/users/        # Приватные данные пользователей
/mnt/data/backups/      # Бэкапы
```

<important if="you need to run a command on the server">

С ноутбука серверная команда запускается через `./scripts/local/hl '<command>'` (выполняется в `/opt/homelab`). Если `hl` пишет `No connection to the server` — показать вывод пользователю: возможно, Tailscale ждёт браузер-проверку (`ENVIRONMENT.md` → Tailscale).

</important>

<important if="you need to deploy, stop, rebuild, remove, or check the status of services, or rerun an install step">

С ноутбука изменения сервисов доставляются через git: закоммитить в `main`, затем `./scripts/local/ship.sh svc1 svc2` (push, pull на сервере, deploy, status). Если `ship.sh` отказывает из-за грязного дерева на сервере — показать вывод пользователю, сброс решает он.

На сервере (через `hl` или в серверной сессии):

```bash
./scripts/docker/deploy.sh svc1 svc2    # деплой (без аргументов — все)
./scripts/docker/stop.sh svc1 svc2      # остановка
./scripts/docker/rebuild.sh svc1        # pull/build + restart, then prune dangling images
./scripts/docker/remove.sh svc1         # остановка + удаление контейнеров
./scripts/docker/status.sh              # статус всех
./scripts/setup/07-setup-ssh-key.sh     # любой шаг установки запускается отдельно
```

**Образ с `build:` в compose (stash, librarium, sidecars `executor-db-dump` и `hermes-db-dump`) `ship.sh` и `deploy.sh` не пересобирают**, если он уже есть на сервере. После правки его `Dockerfile` или скрипта: `./scripts/local/ship.sh svc`, затем `./scripts/local/hl './scripts/docker/rebuild.sh svc'`. `rebuild.sh` собирает с `--pull` (свежий базовый образ) и перезапускает все контейнеры сервиса: у `executor` — и сам Executor.
</important>

<important if="you are working with disk space, journald, or Home Assistant hardware alerts">

- `bootstrap.sh` ограничивает постоянное хранилище журнала через `/etc/systemd/journald.conf.d/90-homelab.conf`; значение `SystemMaxUse` задано переменной `JOURNALD_SYSTEM_MAX_USE` в `scripts/lib/config.sh`.
- `rebuild.sh` удаляет висячие образы Docker после обработки всех запрошенных сервисов, включая запуск с упавшим сервисом. Команда всегда `docker image prune -f`, без `-a`.
- Home Assistant присылает уведомления при заполнении корневого SSD выше 85% и RAID `/mnt/data` выше 90%. В виде «Сервер» их значения показаны в группе «Место»; используй реальные rootfs-сенсоры, а не `snap_*`.

</important>

<important if="you are adding a new service or editing a service's docker-compose.yml">

1. Создать `services/myservice/docker-compose.yml`, сеть `traefik-net`.
2. Добавить Traefik + Homepage labels — пример в любом существующем сервисе.
3. Закоммитить в `main` и выкатить с ноутбука: `./scripts/local/ship.sh myservice`.

- Homepage с Docker socket требует `user: root`.
- **Образ объявляет `VOLUME` → биндить корень тома.** Иначе docker создаёт анонимный том и при каждом пересоздании контейнера бросает предыдущий. Пример починки: `opml-generator` (`/audiobooks` → `appdata/opml-generator/shelves`). Чистка: `docker volume prune -f`.
</important>

<important if="you are choosing or changing the auth middleware of a service">

- По умолчанию снаружи — `authelia@docker` (cookie-редирект SSO).
- **Feed-клиенты** (подкасты, OPDS) редирект не проходят → общий middleware `basic-auth@docker` (определён на контейнере traefik). Используют `opds`, `opml`, `ytpod`. Подписка: `https://user:pass@host/...`.
- **Jellyfin и Navidrome снаружи без middleware** — телевизоры и мобильные плееры не проходят редирект; защищает собственный логин сервиса.
- **Вход приложения по заголовку `Remote-*` от Authelia не использовать**: любой контейнер в той же сети пришлёт заголовок сам. Нужен SSO внутри приложения — OIDC-клиент в Authelia, как у `open-webui` (`ENVIRONMENT.md` → «Open WebUI»).
</important>

<important if="you are working on Time Machine, the Samba shares, or Avahi service announcements">

- Все шары контейнера `samba` (`dockurr/samba`), включая Time Machine, описаны в `services/samba/smb.conf`. Пользователей при старте создаёт `services/samba/entrypoint.sh` из `SAMBA_*` в `.env`; пароль с `:` роняет контейнер на старте. mDNS-анонс — `scripts/avahi/timemachine.service`, ставится хостовым шагом `04-setup-avahi.sh` (нужен sudo с паролем — запускает пользователь).
- Имя шары Time Machine в `smb.conf` и `adVN=` в avahi-файле должны совпадать. Квота `fruit:time machine max size` и `fruit:time machine = yes` только per-share: в `[global]` квота подменит свободное место у всех шар.
- Подробности и проверка — `ENVIRONMENT.md` → «Time Machine (SMB)».
</important>

<important if="you are editing a value in .env that contains `$`, such as BASIC_AUTH_USERS">

Значение — в одинарных кавычках с одинарным `$`: `BASIC_AUTH_USERS='feeds:$2y$05$...'`. `deploy.sh` делает `source .env` в bash, и без кавычек `$$` раскроется в PID. Генерация: `htpasswd -nbB feeds 'pass'`, результат обернуть в `'...'`.
</important>

<important if="you are working on NUT/UPS, PeaNUT, Tailscale, or Executor">

NUT и Tailscale работают на хосте, вне Docker.

- **NUT:** хост даёт надёжный shutdown. Конфиг `/etc/nut/`, setup `09-setup-nut.sh`. PeaNUT (web UI, Docker) ходит к хосту через `host.docker.internal:3493`.
- **Tailscale:** setup `10-setup-tailscale.sh`, переменные `TS_*` в `config.sh`, аутентификация интерактивная. Доступ с ноутбука: `./scripts/local/hl` (обёртка над `tailscale ssh seigiard@home`). **`accept-dns=false` обязательно** — с `true` Tailscale переписывает `/etc/resolv.conf` на MagicDNS и ломает split-horizon AdGuard.
- **Executor** — только из tailnet: Tailscale Serve `https://home.tailc9825c.ts.net:4443` → `127.0.0.1:4400`, без Traefik и Cloudflare. Serve настраивает `10-setup-tailscale.sh`, не `ship.sh`; шагу нужен sudo с паролем — запускает пользователь. Первый, кто завершит setup, становится owner. DNS контейнера — `1.1.1.1`, мимо AdGuard: его списки трекеров блокировали `mcp.posthog.com` и ломали OAuth PostHog. `appdata/executor/data` хранит базу и ключ шифрования; перед обновлением beta-образа остановить контейнер (`stop.sh executor`), скопировать каталог, потом менять тег.
- **Infisical** — сервер секретов для dev-контейнеров, опубликован как Executor: Serve `https://home.tailc9825c.ts.net:4444` → `127.0.0.1:4410`. Ключи `INFISICAL_*` — в серверном `.env`; потеря `INFISICAL_ENCRYPTION_KEY` делает базу нечитаемой. Первый запуск и бэкап — `ENVIRONMENT.md` → Tailscale → «Infisical».
</important>

<important if="you are working on Hermes Agent (the `hermes` service)">

- Команды `hermes` (setup, pairing, config) — через `docker exec -it hermes hermes …`: шим переключает на пользователя `hermes`; от root одобрение pairing молча игнорируется.
- Живые `*.db` в бэкап не идут: Backrest берёт копии sidecar `hermes-db-dump` из `appdata/hermes/dump`. Новый крупный каталог в `appdata/hermes/data` → проверить, не нужен ли он в excludes.
- Профиль на человека (`default`, `yuliia`); API `8642` только в сети `hermes-api` для Open WebUI. Hermes не подключать к `traefik-net`.
- Подробности, граница изоляции, восстановление — `ENVIRONMENT.md` → «Hermes Agent».
</important>

<important if="you are working on the agent VM or Incus, or need to run a command inside the VM">

Агенты и herdr живут в VM `agents` (Incus/KVM, `10.218.0.10`), хост их не получает: его пользователь в группе `docker`.

- Команда в VM: `./scripts/local/hl 'incus exec agents -- sudo -iu agent <команда>'`. Скрипт в несколько строк — через stdin: `hl 'incus exec agents -- sudo -iu agent bash -s' < script.sh`.
- homelab владеет коробкой (`14-setup-agent-vm.sh`, `AGENT_VM_*` в `config.sh`); содержимое VM ставит chezmoi-роль my-mac-setup.
- VM закрыты хост, LAN и сети Docker; диски хоста в неё не подключаются. В tailnet VM — отдельный узел `tag:agents`, которому политика tailnet открывает только Infisical `home:4444`; `home` тегом не помечать, иначе `hl` потеряет SSH. Изменение сети или дисков VM заканчивается пробой изоляции — повторным запуском шага 14.
- Грабли (DNS моста, `incus init` и stdin, UFW) — `ENVIRONMENT.md` → «Agent VM (Incus)».
</important>

<important if="you are touching Cloudflare, the tunnel, TLS, or HTTPS redirects">

Cloudflare: SSL mode = Flexible, Always Use HTTPS = ON.

Роутер `home-redirect` (файл вне git) уводит домашние браузеры с `stash.1218217.xyz` на `http://stash.home.local` — `ENVIRONMENT.md` → «Домашний доступ к `*.1218217.xyz`».
</important>

<important if="you are debugging ytpod, or YouTube playback returns 403 or 520">

**YouTube ломает клиент yt-dlp по умолчанию** (последний раз 2026-08-18, `android_vr`, yt-dlp#17456). Сначала `rebuild.sh ytpod` — образ `beta` приносит свежий yt-dlp. Не помогло → временно задать клиент в compose: `YOUTUBE_YT_DLP_GET_URL_EXTRA_ARGS=["--extractor-args","youtube:player_client=<клиент>"]`, и убрать, когда фикс дойдёт до образа.

- **`ffmpeg` в контейнере — обёртка** `services/ytpod/ffmpeg-ranged.py`, смонтированная в `/usr/local/bin/ffmpeg`; причина — в её docstring. Эпизод снова качается на ~50 КБ/с вместо 1–2 МБ/с → обёртка не подхватилась или YouTube сменил схему URL.
- Симптом возврата: 520 через Cloudflare, 403 на `googlevideo.com` в `docker logs ytpod`.
- vod2pod кэширует stream URL в Redis → после смены клиента `docker exec ytpod-redis redis-cli FLUSHALL`.
- Подбор живого клиента: `docker exec ytpod yt-dlp -q -f bestaudio --get-url --extractor-args "youtube:player_client=<клиент>" <video-url>`, затем curl полученного URL.
</important>

<important if="you are working on Backrest/restic backups, retention, excludes, or the Dropbox quota">

- **Dropbox-репо ~10 ГБ, держать запас.** Всё крупное и восстановимое — в excludes (веса моделей, `home-assistant_v2.db*`, бинарники). Полный репо не лечится prune: restic не пишет даже lock (`path/insufficient_space`) → только `rclone purge dropbox:backups` + `restic init` и новый GUID в конфиге.
- Конфиг планов — `appdata/backrest/config/config.json`, в git не лежит. Правка: `docker cp` + рестарт, старый сохранить как `config.json.bak.*`.
- Проверяй квоту через `docker exec backrest rclone about dropbox:`. У контейнера свой конфиг rclone. В `restic snapshots --no-lock --compact` сравнивай размеры снимков внутри одного плана.
- Текущие excludes, retention и разбор переполнения репо — `ENVIRONMENT.md` → «Бэкапы (Backrest/restic)».
</important>

<important if="you are checking disk health, SMART, NVMe, or firmware updates">

- **NVMe Kingston DC2000B:** проверять через `nvme smart-log /dev/nvme0n1`; `smartctl` даёт ложные ошибки. Sensor 2 (~82°C) — фейковый датчик прошивки.
- **`udisks2` замаскирован намеренно** (`bootstrap.sh`). Поэтому `fwupdmgr` пишет `UEFI ESP partition not detected` — это ожидаемо, Secure Boot выключен, чинить нечего (`EspLocation` в `fwupd.conf` проверен, не помогает).
- Подробности — `ENVIRONMENT.md`.
</important>

<important if="you are working with /mnt/data, the RAID array, DATA_PATH, or deleting old data directories">

- **`/mnt/data` = RAID1 `/dev/md0`** (2× 6 ТБ, ext4, UUID в fstab). Норма: `cat /proc/mdstat` → `[2/2] [UU]`.
- Архив до переезда на зеркало хранится на RAID в `/mnt/data/backups/archive-20260818/data`. Из `/mnt/data/users` в restic идут только три базы Obsidian (планы `Vaults-*`).
- При незамонтированном массиве деплой сервисов с данными прерывается (`check_data_mount` в `scripts/docker/_lib.sh`), каталог под точкой монтирования защищён `chattr +i`.
- Подробности — `ENVIRONMENT.md` → «RAID1».
</important>

<important if="you are restoring appdata, or working on stash, transmission, transmission-omg, jellyfin, or navidrome">

- **Источник истины — живой appdata** на SSD. При его потере — снапшот restic: `ENVIRONMENT.md` → «Бэкапы (Backrest/restic)».
- Медиафайлы после переезда на зеркало не вернулись: stash показывает каталог как missing, transmission-omg качает раздачи заново.
- **VAAPI на AMD Vega 8:** пробрасывается весь `/dev/dri`, доступ даёт `group_add` с GID группы `render` из `.env` → `RENDER_GROUP_ID` (`getent group render`). Неверный GID = молчаливый софтверный транскодинг без ошибок в логах.
- **stash собирается локально** (`services/stash/Dockerfile`), пересборка — как у любого образа с `build:` (блок про деплой). Обновление stash — `./scripts/local/hl './scripts/docker/rebuild.sh stash'`.
- Транскодинг stash идёт на CPU или плеер стартует не с HLS 720p → `ENVIRONMENT.md` → «stash: VAAPI и поток по умолчанию». Видео подвисает или `stash.1218217.xyz` уводит на `stash.home.local` → `ENVIRONMENT.md` → «Домашний доступ к `*.1218217.xyz`».
</important>

<important if="you are working on ttrpg-map-viewer classification, ANTHROPIC_API_KEY, or the map tags and summaries">

- Ключ и лимиты живут в корневом `.env` на сервере (`ANTHROPIC_API_KEY`, `CLASSIFY_MAX_CALLS`, `CLASSIFY_MODEL`), compose передаёт их pass-through. **Пустое значение `CLASSIFY_MAX_CALLS=`/`CLASSIFY_MODEL=` роняет контейнер на старте** — лишнюю строку удалять, не обнулять.
- Статус: в образе нет curl, запрос через `bun -e 'fetch(...)'` — команда в `ENVIRONMENT.md` → «Классификация карт».
- Кэш ответов в `/mnt/data/appdata/ttrpg-map-viewer/.classification/`; смена модели требует поднять версию промпта в коде viewer-а, иначе кэш отдаст старые ответы.

</important>

<important if="you are adding an install package or a dotfile">

- Пакеты: массивы `APT_PACKAGES`, `CARGO_PACKAGES` в `scripts/lib/config.sh`.
- Dotfile: файл в `dotfiles/` (для `.config/*` — `dotfiles/.config/<app>/`), `05-apply-dotfiles.sh` симлинкует автоматически.
</important>

<important if="you have finished a change to services, setup, hardware, or the roadmap">

Обновить `PLAN.md`, `README.md`, `ENVIRONMENT.md`, `CLAUDE.md` — те, которые затрагивает изменение.
</important>

<important if="you are creating, reading, or triaging issues, writing specs or tickets, or editing GLOSSARY.md or ADRs">

## Agent skills

### Issue tracker

Issues live in GitHub Issues of `Seigiard/homelab`, managed through the `gh` CLI. See `docs/agents/issue-tracker.md`.

### Triage labels

Default vocabulary: `needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`. See `docs/agents/triage-labels.md`.

### Domain docs

Single-context: one `GLOSSARY.md` and `docs/adr/` at the repo root. See `docs/agents/domain.md`.

</important>
