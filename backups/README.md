# Backups — архивы appdata stash и transmission-omg

Два архива конфигов, снятые 2026-06-20. Это запасная копия на случай, когда
умер SSD и restic-репозитории недоступны. В остальных случаях источник —
живой `appdata` или свежий снапшот restic: `ENVIRONMENT.md` → «Бэкапы
(Backrest/restic)».

**Поверх живого `appdata` не распаковывать:** архивы старше и затрут его.

## Что в архивах

| Файл | Сервис | Что внутри | Размер |
|------|--------|-----------|--------|
| `stash-config.tar.gz` | stash | БД `stash-go.sqlite` (сцены, теги, метаданные), `config.yml`, `custom.css`, `icon.png`, `plugins/`, `scrapers/` | ~2 MB |
| `transmission-omg.tar.gz` | transmission-omg | `settings.json`, список торрентов (`torrents/*.torrent`), `resume/`, `stats.json`, `dht.dat` | ~15 MB |

В архивах нет того, что сервис пересоздаёт сам: stash `generated`/`blobs`/`cache`
(превью, обложки) и `ffmpeg`/`ffprobe`. Медиафайлов и скачанных раздач тоже нет.

## Восстановление

Предусловия: `/mnt/data` смонтирован, оба контейнера остановлены
(`./scripts/docker/stop.sh stash transmission-omg`).

1. Распаковать. У архивов разная корневая структура, поэтому цели разные:

   ```bash
   # stash: файлы лежат в корне архива
   sudo tar xzf stash-config.tar.gz -C /opt/homelab/appdata/stash/config/
   # transmission-omg: внутри архива каталог transmission-omg/
   sudo tar xzf transmission-omg.tar.gz -C /opt/homelab/appdata/
   ```

2. Запустить: `./scripts/docker/deploy.sh stash transmission-omg`.
3. **transmission-omg:** проверить путь загрузок в настройках и запустить «Verify
   Local Data». Раздачи без файлов качаются заново.
4. **stash:** Settings → Library → Scan по `/data`. Сцены без файлов помечены
   missing и находят свои файлы после скана; превью генерируются заново.

## Права доступа

Архивы созданы под `sudo` и хранят исходных владельцев, `sudo tar xzf` их
восстанавливает. Контейнер не видит файлы → проверить владельца: stash работает
от root, transmission-omg — от `PUID`/`PGID` из `.env` (по умолчанию `1000:1000`):

```bash
sudo chown -R 1000:1000 /opt/homelab/appdata/transmission-omg
```
