# Roadmap

Планы развития homelab. Работающие сервисы: `ls services/`.

## Планируемые сервисы

- [ ] **Immich** — фото-библиотека. Фото лежат в `/mnt/data/users/*/photos` (External Library, см. `ENVIRONMENT.md`)
- [ ] **Paperless** или [Papra](https://github.com/papra-hq/papra) — управление документами

## Железо и хранилище

- [ ] **Холодная копия зеркала на `sdd`** (8 ТБ), затем автоматизация недельного бэкапа. До неё `/mnt/data/users` живёт только на зеркале: restic бэкапит лишь appdata, а зеркало не спасает от удаления файла. Копия — гейт для удаления `/mnt/data-tmp.DELETE-20260818`.
- [ ] **Вынуть временный диск `sdc`** (Samsung 186 ГБ) — освободит четвёртый отсек.

## Планируемая интеграция

- [ ] **Agent VM + herdr remote** — VM `agents` (Incus/KVM) как SSH-машина для herdr вместо самого сервера. Хост агентов не получает: его пользователь в группе `docker`, и песочница на хосте обходится через `docker.sock`.
  - [x] Коробка — homelab: шаг `scripts/setup/14-setup-agent-vm.sh`. VM работает с 2026-11-30, изоляция от хоста и nono между проектами проверены — `ENVIRONMENT.md` → «Agent VM (Incus)».
  - [x] Содержимое — my-mac-setup: роль `agents` ([PR #686](https://github.com/Seigiard/my-mac-setup/pull/686), слит 2026-11-30) ставит herdr-core, nono, Claude Code, Codex, opencode, pi, плагины и скиллы. `AGENT_VM_CHEZMOI_ROLE="agents"`.
  - [ ] Секреты VM: `make edit-agent-secrets` в my-mac-setup (`CLAUDE_CODE_OAUTH_TOKEN`, `GH_TOKEN`, ключи сервисов), затем `chezmoi update` в VM и разовый `codex login --device-auth`.
  - [ ] `hc machine add agents` на ноутбуке и проверка подключения в Herdr ([#250](https://github.com/Seigiard/my-mac-setup/issues/250)).
  - [ ] Таймер бэкапа VM: перезапустить шаг 14 (нужен sudo).

## Идеи

- [ ] **Алерты backrest** — хуки на неудачный бэкап и на нехватку места в репозитории.
      2026-09-23 квота Dropbox кончилась молча: ночной бэкап упал, и никто об
      этом не узнал. Хуки `ON_ERROR` умеет сам backrest, а свободное место
      придётся проверять отдельной командой (`rclone about dropbox:`), чтобы
      предупреждение приходило до того, как место кончится совсем. Подробности
      инцидента — в `ENVIRONMENT.md`.

## Реализованные планы

Принятые решения — `docs/plans/`, файлы по дате. Сервис без плана (например, `ytpod`) описан комментариями в своём `docker-compose.yml`.
