# Серверное окружение

Детали серверного железа, хранилища и сетевой архитектуры. Список сервисов: `ls services/`.

## Железо

**AOOSTAR WTR Pro** — 4-bay NAS-платформа. Система перенесена с HP ProDesk 600 G3 вместе с NVMe (2026-06), поэтому в ней встречаются остатки Intel-платформы.

| Компонент | Характеристики                                              |
| --------- | ----------------------------------------------------------- |
| CPU       | AMD Ryzen 7 5825U with Radeon Graphics — 8 ядер / 16 потоков (Zen3 «Barcelo») |
| RAM       | 32 GB DDR4 (≈30 GiB доступно)                                |
| NVMe      | Kingston SEDC2000BM8240G 240 GB (система; перенесён с HP)    |
| HDD данные | 2× Seagate ST6000VN006 6 TB — зеркало RAID1 (`/dev/md0`) → `/mnt/data`, 5.4 TiB |
| HDD бэкап  | Seagate ST8000VN002 8 TB (`sdd`) — диск резервных копий RAID, ext4 `raid-cold` |
| GPU       | AMD Radeon Vega 8 (iGPU Ryzen 5825U), драйвер `amdgpu` (in-kernel) |
| Сеть      | 2× 2.5GbE onboard: `eno1` (активный) + `enp2s0` (резерв)     |
| Отсеки    | 4× hot-swap bay (3.5"/2.5")                                 |

**Load average:** при 8 ядрах load < 8.0 — норма.

### Известные проблемы железа

**Kingston DC2000B NVMe (прошивка EIEK51.3):**
- `smartctl` непригоден — генерирует ложные ошибки `Invalid Field in Command` при любом SMART-запросе
- Для проверки здоровья: `nvme smart-log /dev/nvme0n1`
- Sensor 2 (Temperature) зафиксирован на ~82°C — фейковый датчик прошивки, игнорировать
- smartd мониторит только HDD, NVMe исключён (`/etc/smartd.conf`)
- Glances скрывает Sensor 2 (`services/glances/glances.conf`)
- `lm-sensors`: фейк виден как `Sensor 2` (`temp3` чипа `nvme-pci-*`, ~82°C), и его `temp3_min/max` сыплют `I/O error` в выводе `sensors`. Реальная температура — `Composite` (`temp1`). Оба прячутся `/etc/sensors.d/kingston-nvme.conf` → `ignore temp3` для `nvme-pci-*`
- **`udisks2` замаскирован** (`bootstrap.sh` → `systemctl mask udisks2`): служба периодически опрашивает диски и засоряет журнал теми же ложными NVMe-ошибками. Побочный эффект — предупреждение fwupd, см. ниже

### fwupd: «UEFI ESP partition not detected»

`fwupdmgr get-upgrades` печатает предупреждение и не может применить обновления Secure Boot:

```
WARNING: UEFI ESP partition not detected or configured
Update Error: Not updatable as UEFI ESP partition not detected
```

**Это не поломка, а следствие маскировки `udisks2`.** ESP на месте (`nvme0n1p1`, 1 GB, vfat, смонтирован в `/boot/efi`), но fwupd перечисляет разделы только через D-Bus API udisks2, а не через `/etc/fstab`. Диагностика упирается в `fwupdtool esp-list` → `Unit udisks2.service is masked`.

Цепочка: `udisks2 замаскирован` → fwupd не видит ESP → dbx/db-обновления показываются, но не ставятся.

**Действий не требуется.** Secure Boot на этой машине **выключен** (`mokutil --sb-state` → `SecureBoot disabled`), поэтому предлагаемые dbx/db — списки ключей UEFI, которые никто не читает. Обновлений прошивки самого железа fwupd не находит вообще (все устройства в «no available firmware updates»). Размаскировать udisks2 ради этого = вернуть спам NVMe-ошибок в журнал без выигрыша.

**Что уже пробовали и что не работает** (чтобы не повторять):

- `EspLocation=/boot/efi` в секции `[fwupd]` файла `/etc/fwupd/fwupd.conf` — **не помогает** (проверено на fwupd 2.0.20, Ubuntu 24.04). Предупреждение и `Update Error` остаются: явный путь к ESP не снимает зависимость от udisks2, она нужна fwupd и дальше по коду. Настройку откатили.
- `apt install udisks2` — пакет и так установлен (`2.10.1`), дело именно в маске службы, а не в отсутствии пакета.

Единственный работающий способ убрать предупреждение — `sudo systemctl unmask udisks2 && sudo systemctl enable --now udisks2`, что возвращает спам ложных NVMe-ошибок в журнал. **Не делаем.**

**Прочее из вывода fwupd:** `OEMCOMPUTER PK` / `OEMCOMPUTER KEK CA` / `OWN CA` — Secure Boot ключи, прошитые производителем AOOSTAR вместо стандартных Microsoft. Нормально для этой платы, на выключенном Secure Boot роли не играет.

### Платформа AMD

- **GPU:** `amdgpu` из ядра Ubuntu 24.04 (6.8), проприетарные драйверы не нужны.
- **CPU-микрокод:** `amd64-microcode`. Пакет `intel-microcode` тоже установлен и на AMD не загружается. Оставить: от него зависит `linux-image-generic`, и `apt purge` снимет вместе с ним метапакеты ядра — обновления ядра перестанут приходить.
- **VAAPI-транскодинг** (Jellyfin, stash, в перспективе Immich): на AMD — `mesa-va-drivers` (radeonsi), **не** Intel `intel-media-va-driver`. Образ `jellyfin/jellyfin` несёт свои драйверы внутри, на хосте пакет нужен только для диагностики через `vainfo`. Контейнеру пробрасывается весь `/dev/dri` (нумерация `cardN` на amdgpu плавает между загрузками), а доступ к нему даёт `group_add` с GID группы `render` — он в `.env` как `RENDER_GROUP_ID`. Не совпал GID — сервис молча уходит в софтверный транскодинг. Драйвер для stash ставит его собственный образ — см. «stash: VAAPI и поток по умолчанию».
- **Сенсоры:** температуры CPU читает `k10temp`.

### stash: VAAPI и поток по умолчанию

- **Драйвер:** образ `stashapp/stash` не несёт драйвер AMD, `services/stash/Dockerfile` ставит `mesa-va-gallium`.
- **Обновление Stash.** Меняй тег стадии `upstream` в `services/stash/Dockerfile`. Финальная стадия берёт среду Alpine 3.23 из `v0.31.1` и обновляет пакеты. В Alpine 3.25 драйвер Mesa 26.3 требует DRM 3.59, а ядро хоста 6.8 даёт 3.57. До смены ядра оставь финальную стадию на Alpine 3.23.
- **ffmpeg:** в `config.yml` заданы `ffmpeg_path: /usr/bin/ffmpeg` и `ffprobe_path: /usr/bin/ffprobe` — ffmpeg из образа. При пустых значениях stash берёт статический `appdata/stash/config/ffmpeg` (6.1), собранный без VAAPI.
- **Проверка:** `docker logs stash 2>&1 | grep -A1 InitHWSupport` показывает `H264 VAAPI - h264_vaapi`. HEVC в этом списке нет, хотя GPU его кодирует.
- **Какой поток идёт через GPU:** `stream.m3u8` (HLS, `h264_vaapi`). `stream.mp4` кодируется на CPU (`libx264`) — это норма.
- **Поток по умолчанию:** плеер берёт первый поток из `sceneStreams`, настройки в stash нет. Поэтому Custom Javascript (Settings → Interface; код в `appdata/stash/config/custom.js`, выключатель `javascriptenabled` в `config.yml`, оба вне git) оборачивает `fetch` и ставит `HLS HD (720p)` первым. Сцены ниже 720p стартуют с Direct, а без Direct (например, `.wmv`) — с `HLS` в исходном размере. Откат — выключить Custom Javascript.
- Видео подвисает при работающем VAAPI → «Домашний доступ к `*.1218217.xyz`».

### Управление вентиляторами (Super-I/O IT8613E)

Платой управляет Super-I/O чип **ITE IT8613E** (`sensors-detect` находит его на `0xa30`). **Штатное ядро Ubuntu 24.04 (6.8) его не поддерживает** — chip ID `0x8613` нет в in-kernel `it87`, поэтому по умолчанию `/sys/class/hwmon` показывает только `nvme`/`k10temp`/`amdgpu`, обороты/PWM не видны.

**Вентилятором рулит EC/BIOS** (автоматическая кривая по температуре). Управление **оставлено за EC**, своя кривая не настраивается (manual mode рискует «застывшими оборотами», если управляющий процесс упадёт).

**Чтение оборотов под Linux** — через out-of-tree DKMS-драйвер [`frankcrawford/it87`](https://github.com/frankcrawford/it87). Драйвер, параметры модуля и автозагрузку ставит шаг `11-setup-fan-sensors.sh`. Под новое ядро модуль пересобирает DKMS; проверка — `dkms status`.

- **Параметры модуля** (`/etc/modprobe.d/it87.conf`): `force_id=0x8613` обязателен (автодетект не срабатывает); `ignore_resource_conflict=1` — вместо системного `acpi_enforce_resources=lax` (тот ломает загрузку).
- **Маппинг:** `fan2`/`pwm2` (≈CPU, низкий duty ~16%) и `fan3`/`pwm3` (≈HDD-корзина, ~51%); `fan4` не подключён. Оба `pwmX_enable = 2` (авто).
- **Шум в `sensors` — игнорировать:** вольтажные `ALARM` (`in0`, `3VSB`…) и абсурдные пороги температур — мусорные дефолты generic-драйвера, не настоящие тревоги. Реальные данные — только `fanX` (RPM) и `temp2`/`temp3`. Прячется через `/etc/sensors.d/aoostar-it8613.conf` (`ignore` напряжений / `fan1,4,5` / `temp1` / `intrusion0`). После фильтра вывод `it8613` полностью чистый: `fan2`/`fan3` + `temp2`/`temp3`. Конфиг пишет шаг `11-setup-fan-sensors.sh`. _Две строки `temp3_min/max I/O error` в общем выводе `sensors` относятся к **NVMe Kingston** (фейковый Sensor 2), а не к it8613 — см. «Известные проблемы железа»._
- **Мониторинг в Home Assistant:** температуры (CPU/NVMe/GPU) и обороты `it8613 0/1` выведены в HA через интеграцию Glances — графики + алерты (перегрев, отказ вентилятора). Подробности: `services/homeassistant/README.md` → «Server hardware monitoring». Board-температуры it8613 в HA недоступны (коллизия лейблов Glances).

## UPS

**Eaton Ellipse ECO 900 USB** — подключён по USB к серверу.

| Параметр          | Значение                       |
| ----------------- | ------------------------------ |
| Модель            | Eaton Ellipse ECO 900          |
| Подключение       | USB (usbhid-ups driver)        |
| Мощность          | 900 VA / 500 W                 |
| Мониторинг        | NUT на хосте (standalone mode) |
| Web UI            | PeaNUT (Docker)                |
| Auto-shutdown     | nut-monitor → shutdown при OB  |

**Архитектура:** NUT (`nut-server` + `nut-monitor`) работает на хосте — Docker не может выключить хост. PeaNUT в Docker подключается к хосту через `host.docker.internal:3493`.

**Конфигурация:** `/etc/nut/` (5 файлов, setup-скрипт `09-setup-nut.sh`)

**Проверка:**
```bash
sudo upsc eaton@localhost              # все данные UPS
sudo upsc eaton@localhost ups.status   # OL = online, OB = on battery
sudo upsc eaton@localhost battery.charge
```

## Хранилище

Разделение по принципу **"Appdata vs Data"**:

- **Appdata** (NVMe SSD) — конфиги, БД, метаданные контейнеров
- **Data** (HDD) — медиа, документы, загрузки, бэкапы

### Диски

| Устройство | Диск                        | Роль |
| ---------- | --------------------------- | ---- |
| `sda`+`sdb` | 2× Seagate ST6000VN006 6 TB | RAID1 `md0` → `/mnt/data` |
| `sdd`      | Seagate ST8000VN002 8 TB    | Раздел `raid-cold` для копий RAID, обычно не смонтирован |
| `sdc`      | Samsung SP2004C 186 GB      | **Временный**, с него стягивали старые данные. `sdc1` (FAT32) не смонтирован, диск ничем не занят — вынуть. Папка `Yulia` (66 ГБ) скопирована в `users/yuliia` 2026-12-23, сверена по именам и размерам |
| `nvme0n1`  | Kingston SEDC2000BM8240G 240 GB | Система + appdata |

Инвентаризация: `lsblk -d -o NAME,SIZE,MODEL,SERIAL,ROTA,TRAN` (`ROTA=1` — HDD, `0` — SSD/NVMe).

**Корень `/` на LVM.** `ubuntu-lv` занимает 180 ГБ из 220 ГБ раздела `nvme0n1p3`, ~40 ГБ свободно в `ubuntu-vg` (`sudo vgs` → `VFree`). Расширить онлайн: `sudo lvextend -r -L +NG /dev/ubuntu-vg/ubuntu-lv`. Уменьшить ext4 онлайн нельзя.

**SMART на SATA-дисках работает нормально** — запрет `smartctl` касается только NVMe Kingston (см. «Известные проблемы железа»). Приёмка новых дисков: `sudo smartctl -x /dev/sdX` (интересуют `Power_On_Hours`, `Reallocated_Sector_Ct`, `Current_Pending_Sector`, `Offline_Uncorrectable`, `UDMA_CRC_Error_Count` — все нули у нового диска), затем `sudo smartctl -t long /dev/sdX` (≈10–13 ч на 6–8 ТБ, идёт в прошивке диска, обрыв SSH не мешает, перезагрузка прерывает) и `sudo smartctl -l selftest /dev/sdX` → ждём `Extended offline  Completed without error`.

### Контроль свободного места

- `bootstrap.sh` создаёт `/etc/systemd/journald.conf.d/90-homelab.conf` с `SystemMaxUse=1G` и перезапускает `systemd-journald`. Проверка: `journalctl --disk-usage`.
- После обработки всех сервисов `scripts/docker/rebuild.sh` запускает `docker image prune -f`. Удаляются только dangling images; образы остановленных сервисов остаются.
- Home Assistant шлёт push при заполнении SSD `/` выше 85% или RAID1 `/mnt/data` выше 90% в течение 10 минут. Те же rootfs-сенсоры показаны в группе «Место» вида «Сервер»; `snap_*` не используются, так как loop mounts всегда заполнены на 100%.

### Еженедельная очистка Docker

На сервере в crontab пользователя `seigiard` установлено задание на воскресенье, 06:00 (Europe/Bratislava).

```cron
0 6 * * 0 /home/seigiard/.local/bin/homelab-docker-maintenance --clean
```

Скрипт установлен отдельно от дерева сервера. Для обновления на сервере выполнить
`install -m 700 scripts/docker/weekly-maintenance.sh ~/.local/bin/homelab-docker-maintenance`
после доставки исходника. При запуске без аргументов скрипт только проверяет место.
Режим `--test-notification` также отправляет тестовое сообщение через webhook
`homelab-container-drift` в Home Assistant.

Режим `--clean` запускает `docker image prune -f --filter until=168h`
для образов без тегов и ссылок из контейнеров. Возраст считается от даты
создания образа. Затем `docker builder prune -af --filter until=336h`
очищает неиспользуемый кэш сборки. Тома, контейнеры и сети задание не удаляет.
Сводка и ошибки уходят в Home Assistant. Подробности доступны через
`journalctl -t homelab-docker-maintenance`. Для отключения удалить только эту
строку через `crontab -e`. Отдельная очистка после пересборки сохраняется.

### RAID1 (`/dev/md0`)

Зеркало на **целых дисках, без разделов** (`mdadm --create /dev/md0 --level=1 --raid-devices=2 --bitmap=internal /dev/sda /dev/sdb`) — оба диска одной модели, возни с выравниванием разделов нет. `--bitmap=internal` (write-intent bitmap): после аварийного выключения пересинхронизируются только изменённые участки, а не все 5.5 ТБ.

- ФС: `mkfs.ext4 -L data -m 1` — резерв под root снижен 5% → 1%, это ~220 ГБ обратно в доступное место. `/mnt/data` не корневая ФС, её заполнение систему не валит.
- Монтирование по UUID в `/etc/fstab`: `defaults,noatime,nofail,x-systemd.device-timeout=30 0 2`. `nofail` обязателен — иначе неподнявшийся массив уронит загрузку в аварийную консоль на сервере без монитора.
- **`ARRAY`-строка в `/etc/mdadm/mdadm.conf` + `update-initramfs -u` обязательны** (`sudo mdadm --detail --scan | sudo tee -a /etc/mdadm/mdadm.conf`). Без этого массив после перезагрузки поднимается как `/dev/md127`.

Проверка состояния:

```bash
cat /proc/mdstat                    # [2/2] [UU] — оба диска в строю; [U_] — деградация
sudo mdadm --detail /dev/md0
```

Первичная синхронизация после создания — ~8.5 часа (186 МБ/с), массив при этом уже пригоден к работе.

**Замена сбойного диска:** `sudo mdadm --manage /dev/md0 --fail /dev/sdX --remove /dev/sdX`, физически заменить, затем `sudo mdadm --manage /dev/md0 --add /dev/sdY` и следить за `resync` в `/proc/mdstat`. Зеркало ≠ бэкап: удаление файла удаляет его с обоих дисков, поэтому холодная копия на `sdd` нужна отдельно.

**Диск резервных копий RAID.** 2026-12-20 на Seagate `WPV3L1K8` создан один раздел GPT, ext4 `raid-cold`, UUID `740f1f9d-0bff-4540-9a64-14d27bc85e07`. Путь к разделу — `/dev/disk/by-id/ata-ST8000VN002-2ZM188_WPV3L1K8-part1`. При повторном запуске копирования диск не форматировать.

Первая версия `20261221T203644Z` принята 21 декабря 2026 года. Восстановлены четыре образца.
Два пути отложены до следующей версии. Успешный результат в журнале `homelab-cold-restore-first`.
Старые одноразовые службы инициализации и копирования не запускать повторно.
[Еженедельная копия](PLAN.md#еженедельная-копия) включена по средам в 01:00 Europe/Bratislava.
Состояние — `systemctl list-timers homelab-cold.timer`, журнал — `journalctl -u homelab-cold.service`.
Служба монтирует диск в отдельном пространстве. На хосте `lsblk` может не показывать это монтирование.
Каждые три календарных месяца тот же таймер выполняет полную сверку.
Служба хранит три последние принятые версии. Ротация выполняется после успешного размонтирования.

**Архив до перехода на RAID** хранится в `/mnt/data/backups/archive-20260818/data`. 22 декабря 2026 года архив перенесён с SSD из `/mnt/data-tmp.DELETE-20260818`. Проверены контрольные суммы и метаданные 4 054 файлов, 279 каталогов и одной символьной ссылки. Родительский каталог имеет режим `0700`. Архив входит в область еженедельной холодной копии.

**SMART-наблюдение** (`/etc/smartd.conf`, генерится из `scripts/bootstrap.sh`) покрывает оба диска зеркала и диск холодного бэкапа. Диски адресуются через `/dev/disk/by-id/` — буквы `sdX` раздаются в порядке обнаружения, поэтому изъятие любого диска переименовало бы остальные и наблюдение молча переехало бы на чужое устройство. Длинный тест у второго диска зеркала стоит на сутки позже, чем у первого: одновременное сканирование обеих половин упирается в диски и тормозит массив. Флаг `-n standby` не даёт будить спящий диск ради опроса, `-d removable` позволяет диску холодного бэкапа отсутствовать без ошибки при старте. Добавить новый диск = дописать строку с его `by-id`-именем; после этого нужен только `sudo systemctl restart smartd`, **не** прогон `bootstrap.sh` целиком (он делает рекурсивный `chown`, см. ниже). Имена: `ls -l /dev/disk/by-id/ata-* | grep -v part`.

Служба называется **`smartmontools.service`**, `smartd` — только алиас: перезапуск по алиасу работает, а `journalctl -u smartd` молча возвращает `No entries`. Проверка: `systemctl status smartd`, журнал — `sudo journalctl -u smartmontools`. Признак исправной работы — строка `Monitoring 3 ATA/SATA, 0 SCSI/SAS and 0 NVMe devices`. Записи вида `Raw_Read_Error_Rate changed` у Seagate — колебания нормализованного значения, а не ошибки; тревожны только атрибуты 5, 197 и 198. `not found in smartd database` означает лишь отсутствие пресета имён атрибутов для модели.

### Защита от незамонтированного массива

В fstab у массива стоит `nofail`, чтобы мёртвый массив не ронял загрузку headless-сервера. Обратная сторона: если массив не соберётся, `/mnt/data` окажется пустым каталогом на корневой ФС, Docker создаст там точки монтирования и сервисы будут работать на пустышке, наливая данные на системный диск. Закрыто двумя способами:

- **Каталог под точкой монтирования сделан неизменяемым** (`chattr +i /mnt/data`, выставлено на пустом каталоге при отмонтированном массиве). Docker при незамонтированном массиве падает громко. Снять при необходимости: `sudo umount /mnt/data && sudo chattr -i /mnt/data`.
- **`do_deploy`/`do_rebuild` в `scripts/docker/_lib.sh` проверяют монтирование** (`check_data_mount`) перед подъёмом сервиса, чей compose ссылается на `DATA_PATH`, если этот путь описан в `/etc/fstab`.

**Каталоги под тома** создаёт `ensure_service_dirs` (там же). Каталоги под `DATA_PATH`, появившиеся до 2026-08-19, заводил dockerd — у них может остаться владелец `root:root`. Системные пути (`/`, `/etc`, `/run`, `/var/run`, `/proc`, `/sys`, `/dev`) в белый список не входят — их сервисы монтируют только на чтение, и подсунуть контейнеру пустой каталог вместо отсутствующего файла хуже, чем упасть.

**Не «чинить» права запуском `scripts/bootstrap.sh` на заполненном дереве.** Его `set_permissions` делает рекурсивные `chown -R 1000:1000` и `chmod -R 775/750` — chmod без режима `X` навесит бит исполнения на каждый файл, а chown затрёт `root:root`, который Syncthing проставляет осознанно (см. раздел Syncthing).

Реальный путь любого тома: `docker inspect <svc> --format '{{range .Mounts}}{{.Source}} -> {{.Destination}}{{"\n"}}{{end}}'`.

### Структура на сервере

```
/opt/homelab/                 # Репозиторий (SSD)
/opt/homelab/appdata/         # Конфиги контейнеров (SSD)

/mnt/data/                    # RAID1 md0 (2× 6 TB HDD), 5.4 TiB
  public/                     # Общий доступ (Samba guest)
    movies/
    tv/
    music/
    .torrents-temp/           # Недокачанные файлы
  users/                      # Приватные данные (Samba auth)
    andrew/
      files/
      photos/                 # Immich External Library
      sync/                   # Syncthing
    yuliia/
      files/
      photos/
  backups/                    # Бэкапы контейнеров и БД
  appdata/                    # Тяжёлые генерируемые данные сервисов (не в restic)
    ttrpg-map-viewer/         # Каталог карт: превью, thumbnails, index (~5–6 ГБ)
```

**Тяжёлое восстановимое appdata — на HDD, в `/mnt/data/appdata/<svc>`.** Сюда идут данные, которые сервис пересобирает сам из исходников (превью, кэши каталогов). На SSD остаются только конфиги. Restic этот путь не бэкапит, и это намеренно. `ttrpg-map-viewer` владеет своим каталогом целиком: генератор удаляет всё, что не узнаёт, поэтому туда ничего своего не класть. Ручные обложки — `appdata/ttrpg-map-viewer/config/overrides.json` на SSD (файл необязателен).

**Классификация карт (Claude vision).** Включается ключом `ANTHROPIC_API_KEY` в корневом `.env`; без ключа сервис работает как раньше. Переменные `CLASSIFY_MAX_CALLS` (лимит вызовов API за запуск процесса) и `CLASSIFY_MODEL` (по умолчанию `claude-haiku-5-5`) передаются в контейнер pass-through: **пустое значение роняет контейнер на старте** (`Invalid CLASSIFY_MAX_CALLS`), поэтому ненужную строку удалять, а не обнулять. Классификация стартует после прохода обложек. Кэш ответов — `/mnt/data/appdata/ttrpg-map-viewer/.classification/`, живёт в томе и повторно те же карты не оплачивает; смена модели без поднятия версии промпта в коде viewer-а отдаст старые ответы из кэша. Статус (в образе нет curl):

```bash
docker exec ttrpg-map-viewer bun -e 'fetch("http://127.0.0.1:3000/internal/status").then(r=>r.json()).then(j=>console.log(JSON.stringify(j.classification,null,2)))'
```

Ожидаемо `state: "enabled"`, `calls` растёт до лимита, `stoppedReason: null`; при `state: "stopped"` в `stoppedReason` текст ошибки API. Ключ выпущен в отдельном workspace Anthropic Console со spend limit.

### Бэкапы (Backrest/restic)

| Репозиторий | rclone remote                                         | Объём  | Retention                      | Prune        |
| ----------- | ----------------------------------------------------- | ------ | ------------------------------ | ------------ |
| Dropbox     | `dropbox:backups`                                     | ~10 ГБ | daily 7 / weekly 4 / monthly 2 | раз в неделю |
| StorageBox  | `ftp-backup:domains/949745329.xyz/public_ftp/backup/` | 1 ТБ   | daily 7 / weekly 4 / monthly 6 | раз в месяц  |

В каждом репозитории два ежедневных плана. Время местное. Размеры указаны
для снимков 20 декабря 2026 года после исключений.

| Планы | Время | Источники в контейнере | Размер |
| --- | --- | --- | --- |
| `Dropbox`, `FtpBackup` | 03:00 | `/backup/appdata` | 324 МиБ |
| `Vaults-Dropbox`, `Vaults-FtpBackup` | 03:20 | `/backup/users/andrew/sync/{knowledge-base,knowledge-base-family,ttrpg}` | 739 МиБ |

В обоих планах `Vaults-*` исключены `**/.obsidian/plugins/text-extractor/cache`,
`**/.stfolder`, `**/.stversions`, `**/.syncthing.*.tmp` и `**/~syncthing~*`.
Общие исключения appdata (`logs`, `cache`, `tmp`, `*.log`) могли бы пропустить
заметки и историю `.git/logs`. Поэтому у баз отдельные планы.

**Остальное в `/mnt/data/users` не бэкапится ни одним планом**, включая
`andrew/sync/documents`. Новая база Obsidian → дописать её путь в оба плана
`Vaults-*`, сначала проверив размер: `du -sh`.

Actual Budget (`appdata/actual-budget`: `server-files/account.sqlite` и
`user-files/`) и Open WebUI (`appdata/open-webui/webui.db`) входят в оба плана
appdata. Backrest читает SQLite работающего приложения. Перед восстановлением
проверь целостность копии. Для восстановления останови контейнер и верни
каталог целиком.

Конфиг планов — `appdata/backrest/config/config.json` (в git не лежит, при правке
снаружи: `docker stop backrest` → `docker cp` → `docker start`; backrest сам
складывает прошлые версии в `config.json.bak.*`).

**Дропбоксовые 10 ГБ — узкое место.** Полный репозиторий сам себя не чистит:
restic не может записать даже lock-файл, всё падает с `path/insufficient_space`,
и prune не проходит. Лечение — пересоздать репо: `rclone purge dropbox:backups` +
`restic init`, затем прописать GUID нового репо в конфиг; история остаётся на
StorageBox. Так квота кончилась 2026-09-23. Её съели два источника: веса моделей
Ollama (3.1 ГБ, залипли в monthly-снапшоте) и `home-assistant_v2.db` (326 МБ,
целиком переписывается каждый день). Отсюда excludes ниже, monthly 2 и
еженедельный prune.

Что в excludes и почему: `stash/config/generated` + `blobs` (превью и спрайты,
3.4 ГБ), `stash/config/{ffmpeg,ffprobe,*.zip}` (206 МБ — stash качает их сам при
старте), `homeassistant/home-assistant_v2.db*` (recorder-телеметрия; копия с живой
sqlite всё равно несогласованная, конфиг HA лежит в `.storage` и yaml),
`transmission-omg/resume`, `jellyfin` metadata/cache, `adguard/work`,
`opds-generator`, кэши и логи, `infisical/postgres` (вместо файлов работающей
базы в бэкап идёт дамп `infisical/dump/infisical.sql`, см. «Infisical»),
`executor/data/**/*.sqlite*` (вместо них — копии в `executor/dump/`, см.
«Executor»), `hermes/data/**/*.db*` (вместо них — копии в `hermes/dump/`) и
служебные каталоги Hermes, см. «Hermes Agent».

**Настройки rclone.** Backrest монтирует `~/.config/backrest-rclone` пользователя
сервера в `/root/.config/rclone` с правом записи. Первичное заполнение описано
в `README.md` → Backup Setup. Каталог содержит только `dropbox` и `ftp-backup`
и не входит в бэкапы. Исходный конфиг хоста хранится отдельно в
`~/.config/rclone`, копия в 1Password — «RClone conf». После смены пароля или
повторной авторизации обнови нужное подключение в контейнере через
`docker exec -it backrest rclone config`. Изменения хоста туда не копируются.

При обновлении токена Dropbox rclone создаёт временный файл рядом с
`rclone.conf` и заменяет старый файл. Монтирование одного файла или каталога
только для чтения мешает замене. При ошибке `Failed to save config` проверь
права на каталог и сообщения в stderr, даже если команда показала квоту.
Контейнер может записать файл от root с режимом 600. Данные в
`/backup/appdata` и `/backup/users` остаются доступны только для чтения.

Проверяй подключения из контейнера. Для прямого запуска restic нужны пароль и
URI репозитория из конфига Backrest. Передай их через переменные окружения
без значений в командной строке.

```bash
docker exec backrest rclone listremotes
docker exec backrest rclone about dropbox:
# Export RESTIC_PASSWORD and RESTIC_REPOSITORY in the host shell first.
docker exec -e RESTIC_PASSWORD -e RESTIC_REPOSITORY backrest restic snapshots --no-lock --compact
```

Сравнивай размеры снимков одного плана. При резком росте проверь файлы
командой `restic ls -l --no-lock <id>`. Запускай проверку вне времени бэкапов
и обслуживания репозитория. При заполненной квоте `--no-lock` позволяет
читать снимки без создания файла блокировки.

### Оповещения Backrest

[Проверка](scripts/backrest-alerts.py) запускается из crontab пользователя `seigiard` на сервере.
Установка и обновление — `install -m 700 scripts/backrest-alerts.py ~/.local/bin/homelab-backrest-alerts`.
Для отключения удалить только эту строку из crontab:

```cron
*/5 * * * * /home/seigiard/.local/bin/homelab-backrest-alerts --run
```

- Каждые пять минут проверяется контейнер и читается `appdata/backrest/data/oplog.sqlite` в режиме
  `mode=ro`. Ошибки, отмены и предупреждения за последние сутки отправляются через локальный
  webhook Home Assistant `homelab-container-drift` на Nothing Phone. При недоступности webhook
  следующая проверка повторит отправку. Постоянные проблемы напоминают о себе раз в сутки.
- С 05:00 до полуночи по Братиславе проверяются успешные операции с ID снимка с 03:00
  для всех четырёх планов. При переименовании планов обновить `PLANS`. После обновления Backrest
  проверить схему журнала и коды [OperationStatus](https://github.com/garethgeorge/backrest/blob/528cd166e7529e32f0d82f5c1882160c52d2a082/proto/v1/operations.proto).
- Раз в час проверяется `docker exec backrest rclone about dropbox: --json`.
  Порог — менее 2 ГиБ свободного места. Ошибки запроса тоже вызывают оповещение.
  FTP StorageBox не поддерживает `about`. Состояние хранится в `~/.local/state/homelab-backrest-alerts/`.
- Для проверки без отправки использовать `~/.local/bin/homelab-backrest-alerts --check`,
  для тестового сообщения — `--test-notification`. Журнал — `journalctl -t homelab-backrest-alerts`.

### Сетевые шары (Samba)

| Путь                | Адрес Samba                | Web-домен            | Доступ |
| ------------------- | -------------------------- | -------------------- | ------ |
| public/             | `smb://home.local/public`  | files.home.local     | guest  |
| users/andrew/       | `smb://andrew@home.local/andrew` | files.home.local | auth |
| users/andrew/photos |                            | a.photos.home.local  | auth   |
| users/yuliia/       | `smb://yuliia@home.local/yuliia` | files.home.local | auth |
| users/yuliia/photos |                            | y.photos.home.local  | auth   |
| backups/timemachine/andrew | home.local → `TimeMachine-andrew` |  | auth, Time Machine |
| backups/timemachine/yuliia | home.local → `TimeMachine-yuliia` |  | auth, Time Machine |

- **Адрес Samba — `home.local` или `192.168.1.41`.** Имя `home.local` объявляет Avahi, его видит любое устройство в LAN. Имена `*.home.local` (в том числе Web-домены в таблице) отдаёт только AdGuard — см. «Доменная модель».
- **Логин в адресе обязателен: `smb://yuliia@home.local/yuliia`.** Пока на Mac смонтирована `public` под гостем, он открывает и остальные шары сервера гостем и пароль не спрашивает. Личная шара отвечает гостю отказом, а Finder показывает «There was a problem connecting to the server». В `docker logs samba` это строка `guest user (from session setup) not permitted to access this share`. Лечение на Mac: `diskutil unmount force /Volumes/public`, затем адрес с логином.
- **Неизвестное имя пользователя Samba молча превращает в гостя** (`map to guest = Bad User` в `smb.conf`): так открывается `public` без пароля. Опечатка в логине даёт гостевую сессию без ошибки.
- **`server multi channel support = no` в `smb.conf` не убирать.** smbd в контейнере видит только адрес моста Docker (`172.18.0.x`) и объявляет его клиентам как свой интерфейс. Mac после сна переподключается по этому адресу и показывает «Server connections interrupted» (2026-12-26). Проверка на Mac: `smbutil multichannel -a` → `Multichannel ON: no`.

### Time Machine (SMB)

Бэкапы макбуков идут в тот же контейнер `samba`, отдельных сервисов нет. Три части:

- **Шары** — секции `TimeMachine-*` в `services/samba/smb.conf`. Шара на пользователя, `valid users` совпадает с `SAMBA_USER_*` из `.env`. `fruit:time machine max size = 1T` — квота: Time Machine видит её как размер диска и без неё заполняет весь RAID, прежде чем начнёт удалять старые копии.
- **mDNS-анонс** — `scripts/avahi/timemachine.service`, ставится в `/etc/avahi/services/` шагом `04-setup-avahi.sh` (Avahi — хостовый сервис). Записи `_adisk._tcp` с `adVN=<имя шары>` показывают диски в System Settings → Time Machine без ручного монтирования; `_smb._tcp` показывает сервер в Finder → Network; `_device-info` даёт иконку Time Capsule. Переименовал шару — поправь `adVN=` и перезапусти шаг.
- **Данные** — `/mnt/data/backups/timemachine/<user>/<Mac>.sparsebundle`, владелец `1000:1000`. В restic не входят и не должны: это сами бэкапы.

Образ — `dockurr/samba`. До 2026-12-23 работал `dperson/samba` с Samba 4.12.2: `smbd` падал с `Signal 11`, когда Time Machine удалял свой пробный файл `.com.apple.TimeMachine.iotest.*`, и Mac подключал диск только с повторных попыток.

Пользователей создаёт `services/samba/entrypoint.sh` при каждом старте: `smbuser` (`PUID:PGID`, без пароля) и по одному на `SAMBA_USER_*`. Все шары пишут от `smbuser` (`force user`), поэтому файлы на диске принадлежат `1000:1000`, кто бы ни вошёл. База паролей живёт в контейнере и пересобирается из `.env`; смена пароля — правка `.env` и `deploy.sh samba`.

Проверка с мака: `dns-sd -L home _adisk._tcp local` показывает `dk0=`/`dk1=`; с сервера `docker exec samba smbclient -L localhost -U andrew%<пароль>` показывает `TimeMachine-andrew`. Подключение: System Settings → Time Machine → Add Backup Disk → `TimeMachine-<user> on home`, логин — пользователь Samba. Или из терминала: `sudo tmutil setdestination -a 'smb://andrew:<пароль>@home.local/TimeMachine-andrew'`.

### Syncthing

- **Receive Only папки должны иметь `Ignore Permissions = on`.** Файлы пишутся внутри контейнера от `root:root` (PUID/PGID из compose эта сборка не применяет), а permission-биты приходят с macOS-источника и не совпадают. Без Ignore Permissions Syncthing помечает каждый файл как «Locally Changed» (видно по сотням items с суммарным размером ~0 B) и в режиме Receive Only **застревает на полпути**, не докачивая остальное.
- Фикс застрявшей папки: Edit → Advanced → `Ignore Permissions` → Save → **Revert Local Changes** → дождаться, пока Local State догонит Global State.
- **Папки и партнёры настраиваются вручную в UI** — актуальный список смотреть на сервере: `docker exec syncthing grep -o '<folder id=[^>]*>' /var/syncthing/config/config.xml`. Перед правкой проверь тип папки. Семейная база `knowledge-base-family` работает в режиме **Send & Receive** и передаёт удаления другим устройствам. Остальные папки на 20 декабря 2026 года работают в режиме **Receive Only**. Каталог, который не входит ни в одну папку, Syncthing не трогает, и сервер может писать в него сам.
- **`.stignore` для точки монтирования `rpg-guides`.** `opds-generator` монтирует `public/ttrpg/rpg-guides` внутрь `/books/rpg-guides`, то есть внутрь смонтированной только для чтения `public/library`. Каталог-приёмник обязан физически существовать в `library`, иначе контейнер не стартует (`error mounting ... read-only file system`). Но для Syncthing он чужеродный: 2026-08-18 папка BookLibrary его удалила, и сервис перестал подниматься. Решение — `/mnt/data/public/library/.stignore` со строкой `/rpg-guides`: Syncthing перестаёт видеть каталог (в панели папки появляется «Reduced by ignore patterns»), метка `Local Additions` не возникает, а `Revert Local Changes` его не сносит. Файл `.stignore` не синхронизируется и локален для этой машины.
- **`Revert Local Changes` в Receive Only-папке уничтожает всё, чего нет у партнёра** — включая каталоги, созданные на сервере под точки монтирования. Не нажимать, не убедившись, что в папке нет ничего только-локального.

## Наблюдение за контейнерами

`container-drift-watch.timer` запускает `scripts/container-drift-watch.sh` каждые
пять минут. Скрипт хранит предыдущие image ID и `RestartCount` в
`/var/lib/container-drift-watch/state.json`. Рост счётчика или смена image ID
посылает POST в локальный Home Assistant webhook; автоматизация
`container_drift.yaml` отправляет push через `notify.mobile_app_nothingphone`.
Один рестарт уже считается событием. Запись контейнера, которого нет в
`docker ps -a`, хранится 24 часа с последним временем наблюдения. TTL считается
только пока watcher видит контейнер отсутствующим: присутствующий контейнер всегда
сравнивается с сохранённым состоянием, даже после паузы watcher дольше 24 часов.
Если отсутствующий контейнер не вернётся за 24 часа, запись удаляется, и его позднее
возвращение становится новой тихой базой.

Проверка: `systemctl status container-drift-watch.timer`; журнал:
`journalctl -t container-drift-watch -f`. Для разового обзора всех контейнеров:
`./scripts/docker/status.sh` — там есть `STATE`, `RestartCount`, последний exit code,
короткий image ID и время создания image.

Timer ставит шаг `./scripts/setup/13-setup-container-drift-watch.sh`; автоматизация
приходит с деплоем `homeassistant`. Проверка push вручную:
`curl -X POST -H 'Content-Type: application/json' -d '{"container":"manual-test","event":"image","message":"Container drift test"}' http://127.0.0.1:8123/api/webhook/homelab-container-drift`.
Home Assistant отвечает `200` даже для незарегистрированного webhook, поэтому
подтверждение — уведомление на телефоне. Чтобы начать тихую базу заново,
выполните `sudo rm /var/lib/container-drift-watch/state.json`; следующий tick не
посылает уведомления.

Dozzle alerts не используются. Docker events могут сообщить о `die`, но не отличают
обычный recreate от смены image, не имеют cooldown для crash loop и требуют
сохраняемого `/data` для правил. Timer покрывает оба сигнала одним state file.

## Hermes Agent

Персональный агент Nous Research (`nousresearch/hermes-agent`, тег закреплён в
compose). Работает как gateway мессенджеров: бот сам опрашивает Telegram, для
ботов входящих портов нет.

- **Профили.** `default` — Андрей (Telegram, dashboard), `yuliia` — Юлия (только
  через Open WebUI). У профиля своя память, сессии, навыки и `SOUL.md`
  (`data/profiles/yuliia/`); вход в Codex общий, лимит подписки тоже.
  `gateway.multiplex_profiles: true`: один gateway обслуживает все профили.
  Команда для профиля: `docker exec -it hermes hermes -p yuliia …`.
- **API (`8642`)** включён в `data/.env` (`API_SERVER_*`, хост `0.0.0.0`) и
  доступен только из сети `hermes-api`, общей с Open WebUI; на хост порт не
  публикуется. Профиль `default` — `/v1`, `yuliia` — `/p/yuliia/v1`, у каждого
  свой `API_SERVER_KEY` (у `yuliia` — в `data/profiles/yuliia/.env`). Те же ключи
  лежат в серверном `.env` как `OPEN_WEBUI_HERMES_KEY_*`. Смена ключа: поменять
  в обоих местах и в Open WebUI (Admin → Connections), `docker restart hermes`.

- **Dashboard:** `https://hermes.1218217.xyz` (Authelia + пароль Hermes) и
  `http://hermes.home.local` (только пароль Hermes). Контейнер публикует `9119`
  только на мосту Docker `172.17.0.1`, Traefik ходит к нему через
  `host.docker.internal` — маршрут в `services/traefik/config/dynamic/hermes.yml`,
  как у Home Assistant. В `traefik-net` Hermes не подключать: у агента есть shell,
  а там лежат `authelia-redis` (SSO-сессии) и `ytpod-redis` без пароля.
- **Пароль dashboard** хранится scrypt-хэшем в `config.yaml`
  (`dashboard.basic_auth`). Без него dashboard отказывается стартовать (в
  `docker logs hermes`: `Refusing to bind dashboard to 0.0.0.0`) и не
  перезапускается сам. Задать или сменить: `docker exec -it hermes hermes
  dashboard password`, затем `docker restart hermes`.

- **Данные:** `appdata/hermes/data` → `/opt/data`. Там `.env` (ключи провайдеров и
  токен бота открытым текстом, `600`), `config.yaml`, `SOUL.md`, `memories/`,
  `skills/`, `cron/` и SQLite-базы `state.db` (сессии и сообщения), `kanban.db`,
  `response_store.db`, `runs_idempotency.db`, `cron/executions.db`. Права на
  каталог выставляет сам образ: стартует root, переназначает пользователя
  `hermes` на `PUID:PGID` и делает `chown`.
- **Граница.** Команды агента (`terminal.backend: local`) выполняются внутри
  контейнера; `docker.sock` не смонтирован. Изоляция слабее, чем у VM `agents`:
  контейнер в обычной docker-сети и видит LAN, хост и сервисы на `*.home.local`
  без Authelia. Доступ к боту — только по allowlist `TELEGRAM_ALLOWED_USERS` или
  DM-pairing; `GATEWAY_ALLOW_ALL_USERS` не включать.
- **Первая настройка** (интерактивно, запускает пользователь в серверной сессии):
  `docker exec -it hermes hermes setup` — провайдер, модель, Telegram; затем
  `docker exec -it hermes hermes dashboard password` и `docker restart hermes`. `docker exec` сам переключается на пользователя
  `hermes`. Pairing тоже через `docker exec`: от root одобрение молча
  игнорируется.
- **Бэкап.** Базы в режиме WAL, поэтому в бэкап идут копии. Sidecar
  `hermes-db-dump` (`services/hermes/db-dump/`, та же схема, что
  `executor-db-dump`) при старте и каждый день в 02:45 копирует все `*.db` из
  `data/` в `appdata/hermes/dump/` через SQLite backup API с `integrity_check`.
  Каталоги, которые пропускает `hermes backup` (кэши, `installs`, `backups`,
  `state-snapshots`, браузерные профили), sidecar не обходит. В обоих планах
  Backrest исключены `hermes/data/**/*.db*`, `backups`, `state-snapshots`,
  `checkpoints`, `installs`, `tools`, `runtime/provider-plugins`, браузерные
  профили, `.venv`/`venv`, `__pycache__`; кэши и логи режут общие `iexcludes`.
  На 2026-12-04 Hermes занимает в снапшоте 3.5 МиБ. `unhealthy` у sidecar —
  последняя полная копия старше 25 ч, причина в `docker logs hermes-db-dump`.
- **Восстановление:** `./scripts/docker/stop.sh hermes` → вернуть каталог
  `data/` из снапшота → разложить файлы из `dump/` на их места в `data/` →
  удалить рядом с ними `*.db-wal` и `*.db-shm` → `./scripts/docker/deploy.sh hermes`.
  Два gateway на одном каталоге данных запускать нельзя.
- **Обновление:** сменить тег в compose → `./scripts/local/ship.sh hermes`.
  Пересборка sidecar — `rebuild.sh hermes` (перезапускает и сам Hermes).

## Open WebUI

Веб-чат для Hermes: `https://chat.1218217.xyz`, только через Authelia (роутера
`*.home.local` нет). Образ закреплён в compose. Данные — `appdata/open-webui`
(`webui.db`, загрузки, `vector_db`); `cache/` (~900 МБ моделей для поиска по
документам, качаются при первом старте) исключён общим `iexcludes`.

- **Вход — OIDC через Authelia**, без своих паролей (`ENABLE_LOGIN_FORM=false`).
  Клиент `open-webui` описан в `services/authelia/config/configuration.yml`
  (`identity_providers.oidc`; файл вне git), секрет клиента — в серверном `.env`
  (`OPEN_WEBUI_OIDC_CLIENT_SECRET`), в Authelia — его pbkdf2-хэш. Доступ дают
  группы Authelia: `openwebui` (Андрей, Юлия) и `openwebui-admin` (Андрей).
  Группа `admins` здесь ни при чём: она открывает чужие файлы.
- **Вход через заголовок (`WEBUI_AUTH_TRUSTED_*`) не включать.** Hermes — агент с
  shell — в одной сети с Open WebUI и мог бы сам прислать `Remote-Email` и
  войти кем угодно.
- **Модели.** Подключения к Hermes (`hermes-andrew` → `/v1`, `yuliia` →
  `/p/yuliia/v1`) заданы переменными, но Open WebUI читает их только при первом
  запуске, дальше они в его базе. Обычный пользователь не видит модель, пока
  админ не выдаст доступ: Admin → Settings → Models → модель → доступ
  пользователю. Админ видит все модели.
- **Картинки Hermes.** API Hermes превращает `MEDIA:<путь>` в картинку только
  без потоковой передачи (hermes-agent #94177, фикс — открытый PR #103239). Вместо
  этого работает фильтр `services/open-webui/functions/hermes_media.py` (по
  мотивам Hermify, MIT): после ответа он берёт файл из смонтированного только на
  чтение `cache/generated` профиля (`/hermes-media/<профиль>`), сохраняет его в
  Open WebUI от имени пользователя и ставит картинку или ссылку. Профиль
  определяется по URL подключения модели, доступ — правами модели в Open WebUI,
  поэтому чужой файл не достать подменой пути или модели. Фильтр живёт в базе
  Open WebUI: после правки файла вставить его заново в Admin Panel → Functions
  (включён, Global). Новый профиль Hermes = ещё один монтаж в compose.
- **Первый вход в Open WebUI проверку групп пропускает**: так появляется админ.
  Первым вошёл Authelia-пользователь `admin`, поэтому он тоже в группе
  `openwebui-admin`.
- **Генерация заголовков, тегов, подсказок выключена**: каждый такой запрос —
  полный прогон агента с инструментами и лишняя сессия в Hermes.
- **Бэкап:** `webui.db` (WAL) копируется вживую, как у Actual Budget: в 03:00
  чатов нет. Восстановление — вернуть каталог при остановленном контейнере.

## Librarium (семейная база Obsidian)

Веб-интерфейс к общей базе Obsidian Андрея и Юлии:
`https://obsidian.1218217.xyz`, только через Authelia (роутера `*.home.local`
нет: Authelia пропускает локальную сеть без входа).

- **Источник истины — Markdown-файлы** в
  `/mnt/data/users/andrew/sync/knowledge-base-family` (папка Syncthing
  `kbfam-6tevd`, тип Send & Receive). В контейнере это
  `/vaults/knowledge-base-family`. Vault принадлежит `andrew`, у `yuliia` роль
  editor. Новый vault: смонтировать в compose под `/vaults/…` и добавить в
  интерфейсе по этому пути. Правки из Librarium Syncthing разносит по
  устройствам.
- **Два входа: Authelia, затем свой логин Librarium.** Без своего логина
  (`auth.enabled = false`) Librarium не работает: избранное, настройки и группы
  отвечают 401, и интерфейс выкидывает на форму входа без аккаунтов. Аккаунты:
  `andrew` (admin) и `yuliia`. Сессии подписывает `LIBRARIUM_JWT_SECRET` из
  серверного `.env`. Забытый пароль: `docker exec -it librarium /app/librarium
  --config /app/config.toml admin set-password <имя>` (нужен TTY, запускать в
  серверной сессии).
- **Только Traefik видит Librarium.** Он живёт не в `traefik-net`, а в своей
  сети `librarium-net` (`internal`, без выхода в интернет). Её создаёт compose
  Traefik; кроме Traefik туда никого не подключать. Новый сервер — сначала
  `deploy.sh traefik`, потом `librarium`.
- **`.obsidian` смонтирован только на чтение.** Плагин, записанный туда через
  API, Syncthing разнёс бы по устройствам, и Obsidian выполнил бы его код.
- **Контейнер работает от root.** Syncthing тоже работает от root и создаёт
  файлы как `root:root`; от пользователя 1000 Librarium не сможет их править.
  Root урезан: из capabilities только `DAC_OVERRIDE` и `FOWNER`,
  `no-new-privileges`, корневая ФС только на чтение.
- **Образа у автора нет** — собирается из закреплённого коммита
  (`LIBRARIUM_REF` в `services/librarium/Dockerfile`), сборка Rust ~10–20 мин.
  Обновление: сменить `LIBRARIUM_REF` → `./scripts/local/ship.sh librarium` →
  `./scripts/local/hl './scripts/docker/rebuild.sh librarium'`.
- **OIDC через Authelia не работает**: сервер его умеет, но в интерфейсе нет ни
  кнопки входа, ни страницы возврата (проверено на `f230bc1`).
- **Данные:** `appdata/librarium` — `librarium.db` (SQLite: аккаунты, vault-ы,
  доступы, настройки), поисковый индекс, `logs/`, `.plugins_config.json`.
  Индекс пересобирается из файлов, аккаунты и доступы — нет. Сами заметки лежат в
  `/mnt/data/users`; в restic они идут планами `Vaults-*`, см. «Бэкапы
  (Backrest/restic)».

## Сеть

### Доменная модель

| Уровень    | Домен              | Протокол | Механизм                       |
| ---------- | ------------------ | -------- | ------------------------------ |
| Локальный  | `home.local`       | HTTP, SMB | mDNS через Avahi (системный). Видит любое устройство в LAN |
| Локальный  | `*.home.local`     | HTTP     | Wildcard в AdGuard Home → `192.168.1.41`. Avahi поддомены не объявляет, DNS роутера их не знает. Резолвят только клиенты AdGuard: сам сервер и устройства с включённым Tailscale (проверено 2026-12-23: `100.100.100.100` отвечает, `192.168.1.1` — нет) |
| Локальный  | `*.1218217.xyz`    | HTTPS    | Split-horizon DNS (AdGuard Home) + Let's Encrypt (Cloudflare DNS challenge). Только для клиентов AdGuard, сейчас это сам сервер; остальные домашние устройства идут через Cloudflare — см. «Домашний доступ к `*.1218217.xyz`» |
| Внешний    | `*.1218217.xyz`    | HTTPS    | Cloudflare Tunnel → Authelia    |

### Инфраструктурные компоненты

- **Traefik v3** — reverse proxy, auto-discovery сервисов через Docker labels
- **Authelia** — SSO аутентификация (forwardAuth middleware `authelia@docker` для Traefik)
- **HTTP Basic Auth** — общий middleware `basic-auth@docker` (определён на контейнере traefik, креды в `.env` → `BASIC_AUTH_USERS`). Для feed-клиентов (OPDS/подкасты: `opds`, `opml`, `ytpod`), которые не проходят SSO-редирект Authelia — подписка через `user:pass@host`
- **Cloudflared** — Cloudflare Tunnel для внешнего доступа. В Cloudflare: SSL mode = Flexible, Always Use HTTPS = ON
- **AdGuard Home** — DNS + блокировка рекламы + split-horizon для локального HTTPS
- **Avahi** — mDNS для имени `home.local` и анонсов сервисов (системный сервис, не Docker). Поддомены `*.home.local` — в AdGuard
- **Tailscale** — mesh VPN (WireGuard) для удалённого SSH-доступа к хосту. Host-сервис, не Docker (как NUT). См. раздел «Tailscale» ниже

### Домашний доступ к `*.1218217.xyz`

- **Дома ноутбук ходит на `*.1218217.xyz` через Cloudflare.** Его DNS — Tailscale (NextDNS) и роутер, оба отдают IP Cloudflare. Трафик упирается в отдачу домашнего канала (замер 2026-11-05: 4–5 Мбит/с). Видео в stash из-за этого подвисает на HLS 720p (`qp 20`, до 7 Мбит/с). Через `http://stash.home.local` тот же поток идёт без простоев, сегмент качается ~0,3 с.
- **Редирект домашних браузеров на `*.home.local`.** Контейнер `home-redirect-watch` узнаёт публичный IP сервера и пишет `services/traefik/config/dynamic/home-redirect.yml` (вне git). Traefik редиректит запрос, когда `Cf-Connecting-Ip` равен этому IP и браузер открывает страницу (`Sec-Fetch-Dest: document`). Интервал обновления и список сервисов (`HOME_REDIRECT_SERVICES`) заданы в `services/traefik/docker-compose.yml`. Добавлять только сервисы, которые открывают в браузере. `auth` держать вне списка: редирект может сломать вход через Authelia (не проверялось).
- **Редирект загрузок эпизодов ytpod.** Второй роутер `home-redirect-downloads` уводит запросы `/transcode_media/` с `ytpod.1218217.xyz` на `http://192.168.1.41` (`HOME_REDIRECT_DOWNLOADS_HOST`; роутер `ytpod-lan` в compose ytpod принимает этот Host) для домашнего IP, без условия `Sec-Fetch-Dest` (подкаст-приложение его не шлёт). Список сервисов — `HOME_REDIRECT_DOWNLOADS`. Через Cloudflare загрузка упирается в ~500 КБ/с. Адрес — IP, а не `.home.local`: Android-приложения не резолвят `.local` (AntennaPod: `Unable to resolve host`). Приложение обязано пройти редирект с HTTPS на HTTP; загрузка дома перестала стартовать → убрать `ytpod` из `HOME_REDIRECT_DOWNLOADS`.
- **Откат редиректа.** До следующего деплоя `traefik`: `docker stop home-redirect-watch` и удалить файл. Насовсем: убрать сервис `home-redirect-watch` из compose, `docker rm -f home-redirect-watch` и удалить файл.

### DNS хоста (netplan + systemd-resolved)

Хост резолвит **только через локальный AdGuard Home** (`127.0.0.1:53`), иначе ломается split-horizon для `*.1218217.xyz` и запросы не попадают в фильтры/статистику AdGuard.

`/etc/netplan/01-netcfg.yaml` (генерируется `bootstrap.sh` из `NET_INTERFACE_MATCH` в `config.sh`):

```yaml
network:
  version: 2
  ethernets:
    lan:
      match:
        name: "en*"           # wildcard, не имя устройства — не зависит от железа (eno1, enpXsY, 2.5GbE NAS)
      addresses:
        - 192.168.1.41/24
      routes:
        - to: default
          via: 192.168.1.1
      accept-ra: false        # отключает IPv6 RA-DNS от роутера (fe80::...) в обход AdGuard
      nameservers:
        addresses:
          - 127.0.0.1         # единственный основной DNS — локальный AdGuard
```

- **Почему wildcard, а не имя интерфейса:** при миграции на другое железо имя меняется (`eno1` → `enpXsY` и т.п.), хардкод имени оставил бы сервер без статики и DNS. `match: name: "en*"` совпадает с любым Ethernet-именем Ubuntu 24.04.
- **Двойной NIC на AOOSTAR.** Под `en*` подпадают оба onboard 2.5GbE: `eno1` (активный, кабель здесь) и `enp2s0` (резерв, без линка). Любой USB-Ethernet (`enxXXXX`) тоже совпал бы. `.41` пропишется на все совпавшие порты — пока кабель воткнут в **один** порт, конфликта нет (осознанный компромисс). Держать линк в одном onboard-порту.
- **`network-online` ждёт любой один порт.** Netplan пишет `/run/systemd/system/systemd-networkd-wait-online.service.d/10-netplan.conf`, который требует линк на каждом совпавшем порту. `enp2s0` без кабеля его не получает: wait-online падал по таймауту через 2 минуты, и Docker стартовал на 2 минуты позже загрузки. `bootstrap.sh` (`configure_network_wait_online`) кладёт `/etc/systemd/system/systemd-networkd-wait-online.service.d/90-homelab.conf` с `--any -o routable`. Проверка после перезагрузки: `systemd-analyze critical-chain docker.service` — `network-online.target` в первые секунды, не `@2min`.
- **EEE-off** (`nic-tuning.service`) резолвит активный интерфейс в рантайме по дефолтному маршруту (`ip route show default`) — тоже без привязки к имени.

`1.1.1.1` — fallback, задаётся через drop-in `/etc/systemd/resolved.conf.d/fallback.conf`:

```ini
[Resolve]
FallbackDNS=1.1.1.1 1.0.0.1
```

- **Fallback не спасает от остановленного AdGuard.** systemd-resolved берёт `FallbackDNS` только когда DNS-серверов не задано вообще, а не когда `127.0.0.1` не отвечает. Пока контейнер `adguard` остановлен, на хосте не работает резолв, в том числе `git pull` внутри `ship.sh`. Поэтому `stop.sh adguard` перед `ship.sh adguard` не делать; если остановлен — сначала `./scripts/docker/deploy.sh adguard` на сервере.
- **Не добавлять `1.1.1.1` в `nameservers.addresses`** — systemd-resolved считает все адреса списка равноправными и ротирует их, из-за чего часть запросов уходит мимо AdGuard (split-horizon ломается непредсказуемо).
- **`accept-ra: false`** убирает третий DNS-сервер (`fe80::...`), который роутер навязывает по IPv6 Router Advertisement. Без него `resolvectl status` показывает на интерфейсе 3 DNS вместо одного.
- Применение: `sudo netplan apply && sudo systemctl restart systemd-resolved`.
- Проверка: `resolvectl status` → на активном Link (имя зависит от железа, см. `ip -br addr`) должно быть `DNS Servers: 127.0.0.1`, в Global — `Fallback DNS Servers: 1.1.1.1 1.0.0.1`. `resolvectl query dns.1218217.xyz` должен вернуть локальный `192.168.1.41`. Офлайн (без линка) локальный резолв проверяется напрямую: `dig @127.0.0.1 dns.1218217.xyz +short` → `192.168.1.41`.

### AdGuard Home: клиенты и списки фильтров

- **Клиент — только сам сервер.** Роутер не раздаёт `192.168.1.41`: с ним не работают приложения Kaufland и Tesco, а второй DNS роутер задать не позволяет. Поэтому остальные домашние устройства ходят на `*.1218217.xyz` через Cloudflare — см. «Домашний доступ к `*.1218217.xyz`».
- **OOM при обновлении фильтров.** Во время ежесуточного обновления старый и новый наборы правил лежат в памяти одновременно. Лимит памяти контейнера — 1G (`services/adguard/docker-compose.yml`); при 512M контейнер убивался (exit 137, 10.2026). Проверка: `journalctl -k | grep -i "Killed process.*AdGuardHome"`.
- **Выбор списков (10.2026):** OISD Big почти целиком покрыт HaGeZi Pro + TIF. Steven Black и PhishTank/OpenPhish дают мало уникальных доменов. Полный HaGeZi TIF (~2,2 млн правил, 75% всех) заменён на TIF Medium ради памяти. Текущий набор: `docker exec adguard sed -n "/^filters:/,/^whitelist_filters:/p" /opt/adguardhome/conf/AdGuardHome.yaml` или веб-интерфейс.
- **Регион SK/CZ:** DNS-списка нет. Встроенную рекламу на сайтах убирает только uBlock Origin + «EasyList Czech and Slovak».
- **Правка конфига без sudo:** `AdGuardHome.yaml` принадлежит root, и AdGuard перезаписывает его при остановке. Порядок: остановить контейнер, править через временный контейнер с томом `appdata/adguard` (`docker run --rm --entrypoint sh -v /opt/homelab/appdata/adguard:/a adguard/adguardhome:latest ...`), сразу запустить `deploy.sh adguard`.

### Tailscale (mesh VPN)

**SSH к хосту, mesh между устройствами и HTTPS к Executor на порту 4443** по приватной сети tailnet (WireGuard), без проброса портов наружу. Работает на хосте, не в Docker (как NUT). Setup: `scripts/setup/10-setup-tailscale.sh`, переменные — в `config.sh` (`TS_*`). Executor доступен по `https://home.tailc9825c.ts.net:4443`; Tailscale Serve проксирует запросы на `127.0.0.1:4400`. Tailnet-порт 443 остаётся за Traefik.

| Параметр       | Значение | Зачем |
| -------------- | -------- | ----- |
| Имя ноды       | `home` (`100.78.130.93`) | hostname в tailnet |
| Tailscale SSH  | вкл (`--ssh`) | `tailscale ssh seigiard@home` — без проброса портов и SSH-ключей; доступ по tailnet-идентичности |
| `accept-dns`   | **`false`** | критично, см. ниже |
| Subnet router  | **выкл** (`TS_ADVERTISE_ROUTES=""`) | НЕ анонсируем — см. Грабли |
| Exit node      | выкл | `TS_ADVERTISE_EXIT_NODE=false` |

- **`accept-dns=false` обязательно.** С `accept-dns=true` Tailscale перехватывает `/etc/resolv.conf` (`nameserver 100.100.100.100`, MagicDNS) и хост начинает резолвить в обход AdGuard → ломается split-horizon для `*.1218217.xyz` (всё, что читает resolv.conf напрямую — приложения, Docker-контейнеры — получает публичный IP вместо `192.168.1.41`). Серверу MagicDNS не нужен. При `false` `/etc/resolv.conf` остаётся managed by systemd-resolved (`nameserver 127.0.0.1`).
- **Tailscale SSH и ACL.** Подключение управляется политикой tailnet (Access Controls), а не файлами на хосте. Дефолтная политика содержит `ssh` с `action: "check"` — при входе бывает разовая браузер-проверка. `scripts/local/hl` ограничивает время предварительной проверки подключения; при её сбое выводит ошибки SSH и указывает браузерную проверку как возможную причину. Если доступ отклоняется — нужно добавить `ssh`-правило в админке (https://login.tailscale.com/admin/acls); серверным скриптом это не воспроизводится.
- **Аутентификация интерактивная** (без auth-key): при первом `tailscale up` печатается URL для входа в браузере. Auth-key намеренно не используем — нет секрета в репо и нечему протухать.
- Проверка: `tailscale status`; `sudo tailscale debug prefs | grep -E '"RunSSH"|"CorpDNS"|"AdvertiseRoutes"'` → `RunSSH: true`, `CorpDNS: false`, `AdvertiseRoutes: null`.

**Граница доверия.** tailnet — single-user (только свои устройства, без shared nodes), это **доверенная зона**. Поэтому: SSH к `home` гарантируется членством в tailnet (не зависит от UFW `:22` key-auth); прямой доступ к Traefik по tailnet-IP `100.78.130.93` (включая `:80` без Authelia) приемлем как diagnostic/admin путь. Executor доступен только из tailnet: контейнер слушает на loopback `127.0.0.1:4400`, без Traefik и Cloudflare; Tailscale Serve принимает tailnet HTTPS на `:4443`. Основной удалённый доступ к остальным сервисам — через Cloudflare (`*.1218217.xyz`).

#### Executor

- **Данные:** весь `/app/data` хранится в `appdata/executor/data` и бэкапится Backrest вместе со сгенерированным `encryption.key`. Потеря ключа делает сохранённые credentials нечитаемыми.
- **Базы в бэкапе — копии, не живые файлы.** Sidecar `executor-db-dump` (образ `homelab/executor-db-dump:local`, `alpine` + `sqlite`, собирается на сервере из `services/executor/db-dump/`) при старте и каждый день в 02:45 копирует все `*.sqlite` из `data/product` и `data/workerd` в `appdata/executor/dump/` с теми же относительными путями: через SQLite backup API, с `integrity_check`. Живые `data/**/*.sqlite*` исключены из обоих планов appdata. Основная база — Postgres Executor, хранимый блоками внутри SQLite (`executor_pg_files`, `executor_pg_blocks`): копия согласована как снимок диска, Postgres поднимается с неё через обычное восстановление после сбоя.
- **Пересборка `executor-db-dump`:** `ship.sh` и `deploy.sh` готовый образ не пересобирают. После правки `dump.sh` или `Dockerfile`, а также чтобы обновить `alpine` и `sqlite`: `./scripts/local/hl './scripts/docker/rebuild.sh executor'`. Команда перезапускает и сам Executor.
- **`executor-db-dump` в состоянии `unhealthy`** — последняя полная копия старше 25 ч. Причина — в `docker logs executor-db-dump`.
- **Восстановление:** `./scripts/docker/stop.sh executor` → скопировать файлы из `dump/` на их места в `data/` → удалить рядом с ними `*.sqlite-wal` и `*.sqlite-shm` → `./scripts/docker/deploy.sh executor`. Проверено 2026-12-04: 14 баз, у основной число строк во всех таблицах совпало с живой. Запуск Executor на копии не проверялся: второй экземпляр выполнил бы фоновые задачи приложений.
- **Обновление beta-образа:** `./scripts/docker/stop.sh executor` → скопировать `appdata/executor/data` при остановленном контейнере (копия работающей базы может быть несогласованной) → сменить pinned tag → `./scripts/docker/deploy.sh executor`.
- **Установка с нуля**, с ноутбука, строго по порядку: `./scripts/local/ship.sh executor` → `./scripts/local/hl './scripts/setup/10-setup-tailscale.sh'` (настраивает Serve, спрашивает пароль sudo; `ship.sh` этого не делает, без шага URL не отвечает) → сразу открыть `https://home.tailc9825c.ts.net:4443` и завершить настройку: первый пользователь, завершивший setup, становится owner.

#### Infisical

Сервер секретов для dev-контейнеров, опубликован так же, как Executor: контейнер слушает `127.0.0.1:4410`, Tailscale Serve принимает tailnet HTTPS на `:4444` (`https://home.tailc9825c.ts.net:4444`), без Traefik и Cloudflare. VM `agents` ходит к нему как узел `tag:agents` — см. «Agent VM (Incus)».

- **`INFISICAL_ENCRYPTION_KEY` хранить ещё и вне сервера:** без него база не расшифровывается, а смена ключа останавливает контейнер на старте.
- **Данные:** `appdata/infisical/postgres` и `appdata/infisical/redis`.
- **База в бэкапе — дамп, не файлы.** Sidecar `infisical-db-dump` при старте и каждый день в 02:45 пишет `pg_dump` в `appdata/infisical/dump/infisical.sql`, Backrest в 03:00 забирает его. `infisical/postgres` исключён из обоих планов: копия файлов работающего Postgres может не восстановиться.
- **`infisical-db-dump` в состоянии `unhealthy`** — дамп старше 25 ч. Неудачный дамп оставляет прошлый файл и повторяется каждую минуту; причина — в `docker logs infisical-db-dump`.
- **Восстановление:** остановить `infisical` → поднять `infisical-db` на пустом каталоге `postgres` (образ создаст пустую базу) → `docker exec -i infisical-db psql -v ON_ERROR_STOP=1 -U infisical -d infisical < appdata/infisical/dump/infisical.sql` → запустить `infisical` с тем же `INFISICAL_ENCRYPTION_KEY`. Проверено 2026-12-04 на чистом Postgres: 795 таблиц, число пользователей, проектов и секретов совпало.
- **Установка с нуля.** Добавить в серверный `.env` три значения: `INFISICAL_ENCRYPTION_KEY` и `INFISICAL_AUTH_SECRET` (`openssl rand -base64 32`), `INFISICAL_DB_PASSWORD` (`openssl rand -hex 24`: пароль попадает в URI базы). Без них compose останавливается с именем недостающей переменной. Затем `./scripts/local/ship.sh infisical` → `./scripts/local/hl './scripts/setup/10-setup-tailscale.sh'` → открыть URL и сразу создать администратора.

#### Грабли Tailscale

- **НЕ анонсировать маршрут, содержащий собственный IP сервера** (`--advertise-routes=192.168.1.41/32` и т.п.). Самореферентный subnet-route: Tailscale на хосте перехватывает трафик к этому IP и **ломает локальный доступ LAN-клиентов** (TCP-коннект есть, ответы сервера не доходят — `:443` виснет на ServerHello). Доступ к серверу по tailnet берётся через его tailnet-IP напрямую — subnet-router для этого не нужен. Если когда-нибудь понадобится доступ к **другим** LAN-устройствам — анонсировать `192.168.1.0/24` (НЕ свой IP) и не принимать маршрут на домашних устройствах.
- **macOS: `tailscale down` не выгружает сетевое расширение.** Остаточный extension может глотать входящий TLS к LAN-серверу (симптом: `:443` к `192.168.1.41` виснет на ServerHello, при этом `:80` и `ping` работают). Полный сброс — Quit приложения Tailscale + перезагрузка мака.
- Терминология: «Tailscale split-DNS» (роутинг домена на nameserver в админке tailnet) ≠ «AdGuard split-horizon» (LAN-резолв `*.1218217.xyz` → `192.168.1.41`). Последний живёт в AdGuard и этим разделом не управляется.

## Agent VM (Incus)

**VM `agents` — место для herdr и агентов.** Агенты работают в VM, а не на хосте: пользователь хоста состоит в группе `docker`, и песочница на самом хосте обходится через `docker.sock`. Setup: `scripts/setup/14-setup-agent-vm.sh`, переменные `AGENT_VM_*` в `config.sh`.

| Параметр | Значение |
| -------- | -------- |
| Гипервизор | Incus 6.0 (apt), QEMU/KVM, storage pool `default` (dir, на SSD) |
| VM | `agents`: Ubuntu 24.04, 8 vCPU, 12 ГБ RAM, 60 ГБ, автозапуск |
| Сеть | мост `incusbr0` `10.218.0.1/24`, NAT; VM — `10.218.0.10` |
| Пользователь в VM | `agent` (sudo без пароля), shell `zsh` |
| Диски хоста в VM | нет |

- **Команда в VM:** `incus exec agents -- sudo -iu agent <команда>` (группа `incus-admin`, sudo на хосте не нужен). Многострочный скрипт подаётся через stdin: `./scripts/local/hl 'incus exec agents -- sudo -iu agent bash -s' < script.sh` — `hl` склеивает переводы строк в аргументе.
- **Кто что ставит:** homelab отвечает за коробку (Incus, сеть, VM, бинарь `chezmoi`). Содержимое — herdr, nono, плагины, скиллы — ставит chezmoi-роль из my-mac-setup ([#250](https://github.com/Seigiard/my-mac-setup/issues/250)), шаг применяет её при непустом `AGENT_VM_CHEZMOI_ROLE`.
- **Изоляция от хоста — два слоя.** UFW: `deny in on incusbr0` перед общими `allow` из `bootstrap.sh` и `route deny` на приватные сети. Incus: ACL `agents-egress` на мосту. Закрыты `10/8`, `172.16/12`, `192.168/16`, `169.254/16` и `100.64/10`. Последний обязателен: хост маскарадит трафик VM, и без запрета VM выходила бы в tailnet под адресом `home`.
- **Tailnet — свой узел с тегом `tag:agents`** (`AGENT_VM_TS_TAG`). Tailscale стоит внутри VM, поэтому в tailnet она выходит под своим именем, а не под именем `home`; запрет `100.64/10` на мосту остаётся. Политика tailnet (админка → Access controls) даёт тегу один порт: Infisical `home:4444`. `home` тегом не помечать: правило Tailscale SSH `autogroup:self` перестанет на него действовать, и `hl` потеряет доступ. В VM `accept-dns=false`, имя `home.tailc9825c.ts.net` прописано в `/etc/hosts`. Проба шага 14 требует ответ Infisical и закрытые `22`, `80`, `443`, `4443` на tailnet-адресе хоста.
- **Исключение из «хост закрыт»: UDP `41641`.** Tailscale в VM соединяется с хостом напрямую через мост (`direct 10.218.0.1:41641`), правила Tailscale на хосте пропускают этот порт раньше UFW. Идёт только зашифрованный трафик tailnet, доступ внутри него решает политика tailnet.
- **Docker в VM — проба dev-контейнеров (2026-12-03), поставлен вручную** (`apt install docker.io`, 29.1.3), в роли my-mac-setup его ещё нет. **`agent` в группу `docker` не добавлять:** nono не закрывает unix-сокеты вне проекта (проверено: `nc -U` из `nono run --allow .` достаёт сокет в соседнем каталоге), сокет Docker дал бы агенту в песочнице root в VM. Сейчас сокет `root:docker 660`, а `sudo` в песочнице nono не запускается. Контейнеры поднимает root: `sudo env "PATH=$PATH" npx -y @devcontainers/cli up --workspace-folder <каталог>` — первый запуск 65 с вместе с загрузкой образа.
- **Контейнер не видит `/etc/hosts` VM.** Без `"runArgs": ["--add-host=home.tailc9825c.ts.net:100.78.130.93"]` в `devcontainer.json` имя Infisical не резолвится. С ним контейнер получает `200` от Infisical, а `22`, `80`, `443`, `4443` на tailnet-адресе хоста и мост остаются закрыты: контейнер выходит наружу под узлом VM и наследует его права в tailnet.
- **`devcontainer exec` читает stdin.** В скрипте, поданном через `bash -s`, он съедает остаток скрипта — добавлять `< /dev/null`.
- **Изоляция проектов внутри VM — nono** (Landlock). Проверено на nono 0.82.0 (2026-11-30): агент, запущенный через `nono run --allow .`, читает свой каталог и получает `Permission denied` на соседний проект и `~/.ssh`.
- **Проверка:** шаг 14 идемпотентен и заканчивается пробой из VM. `Isolation OK` = интернет есть, порты 22/53/80/445 хоста, LAN-адреса и роутера закрыты. `Connection refused` в пробе — ответ `reject` файрвола: на этих портах хост слушает.
- **Бэкап — две части**, обе делает `scripts/agent-vm-backup.sh` по таймеру `agent-vm-backup.timer` (вс 04:30); аргумент `state` или `image` запускает одну.
  - **`image`:** VM целиком в `/mnt/data/backups/incus/`, 3 последних файла (`AGENT_VM_BACKUP_*`). 3.8 ГБ, 8 минут (2026-11-30). Копия только дома, на RAID: в Dropbox-репозиторий (10 ГБ) она не помещается. Восстановление: `incus import <файл>`.
  - **`state`:** ключи VM и входы агентов (`AGENT_VM_STATE_PATHS`) архивом в `appdata/agent-vm/state.tar.gz`. Планы `Dropbox` и `FtpBackup` бэкапят `appdata`, поэтому архив уходит в Dropbox и StorageBox без правки конфига Backrest. После нового входа агента в VM запустить `./scripts/agent-vm-backup.sh state` вручную, иначе он попадёт в архив только в воскресенье.
- **Снапшоты** лежат на том же SSD, что и VM, и от его отказа не спасают. `base` — чистая VM сразу после установки. Перед рискованной работой: `incus snapshot create agents <имя>`, откат: `incus snapshot restore agents <имя>`.

**Грабли:**

- **DNS моста выключен (`port=0` в `raw.dnsmasq`).** Порт 53 хоста занят AdGuard, и dnsmasq моста иначе не стартует (`failed to create listening socket … Address already in use`); одного `dns.mode=none` в Incus 6.0 мало. VM получает `1.1.1.1` по DHCP и поэтому видит `*.1218217.xyz` снаружи, через Cloudflare.
- **Login-shell `agent` — zsh, а не bash.** PATH brew (`gh` и др.) и `GH_TOKEN` грузит `~/.zshenv` из роли my-mac-setup. Cloud-init создаёт пользователя до установки zsh, поэтому шаг 14 меняет shell после `chezmoi apply`. С bash `gh` в VM «не найден».
- **`incus init` без терминала ждёт YAML из stdin и висит** — в скриптах и через `hl` добавлять `< /dev/null`.
- **Без правил UFW у VM нет интернета** (`DEFAULT_FORWARD_POLICY="DROP"`). Сброс UFW (`ufw reset`) → перезапустить шаг 14.
