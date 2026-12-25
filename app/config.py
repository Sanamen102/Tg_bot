"""Конфигурация HomePilot: все настройки читаются из переменных окружения / .env."""

from functools import cached_property

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # --- Telegram ---
    bot_token: str
    # Список разрешённых Telegram user_id через запятую: "123456,789012"
    allowed_user_ids: str
    # Куда слать плановые уведомления (по умолчанию — первый из allowed_user_ids)
    admin_chat_id: int | None = None
    # Прокси для доступа к Telegram API, если провайдер его блокирует.
    # Примеры: socks5://user:pass@host:1080, http://host:3128
    telegram_proxy: str = ""

    # --- Docker ---
    # Контейнеры, которые бот имеет право перезапускать: "immich_server,jellyfin"
    docker_restart_whitelist: str = ""

    # --- Диски ---
    # Формат: "метка:/путь,метка2:/путь2". Если метка не нужна — просто путь.
    # В docker-compose корень хоста примонтирован в /host/root.
    disk_paths: str = "root:/host/root"
    disk_alert_threshold: int = 90  # процент заполнения для предупреждения

    # --- Immich ---
    immich_url: str = ""
    immich_api_key: str = ""

    # --- Jellyfin ---
    jellyfin_url: str = ""
    jellyfin_api_key: str = ""
    jellyfin_user_id: str = ""

    # --- Transmission ---
    transmission_url: str = ""
    transmission_user: str = ""
    transmission_password: str = ""
    # Категории для выбора папки при добавлении торрента.
    # Формат: "Метка:/путь/внутри/контейнера/transmission" через запятую.
    # Пример: 🎬 Фильм:/downloads/movie,📺 Сериал:/downloads/show
    torrent_dirs: str = ""

    # --- Zapret (обход DPI на хосте) ---
    # Бот управляет systemd-сервисом zapret по SSH с forced command:
    # ключ позволяет выполнить только start/stop/restart/status.
    # Пустой zapret_ssh_user выключает функцию целиком.
    zapret_ssh_host: str = "host.docker.internal"
    zapret_ssh_port: int = 22
    zapret_ssh_user: str = ""
    zapret_ssh_key_path: str = "/app/ssh/id_ed25519"

    # --- Управление VPN (mieru на VPS) ---
    # Бот ходит на VPS по SSH с forced command: ключ прибит к обёртке
    # vpn-bot-ctl и ничего кроме неё выполнить не может.
    # Пустой vpn_ssh_host выключает функцию целиком.
    vpn_ssh_host: str = ""
    vpn_ssh_port: int = 22
    vpn_ssh_user: str = "root"
    vpn_ssh_key_path: str = "/app/ssh/id_ed25519_vpn"
    # Запомненный ключ VPS. VPS в чужой сети, и без проверки ключа кто угодно
    # на пути мог бы выдать себя за сервер и подсунуть боту свои ссылки для
    # людей. Файл пишет deploy/vps-migrate.sh; если его нет — проверки нет.
    vpn_ssh_known_hosts: str = "/app/ssh/vpn_known_hosts"
    # Проверка «а видно ли VPN из дома»: бот TCP-стучится на порт mieru
    # и на порт подписок. Именно так блокировка IP и обнаруживается —
    # раньше, чем начнут жаловаться люди. 0 = не проверять.
    vpn_check_port: int = 0
    vpn_sub_port: int = 8080
    # Сколько циклов мониторинга подряд порт должен молчать перед алертом
    vpn_confirm_fails: int = 2

    # --- Расписание ---
    morning_time: str = ""

    # --- История сети и оповещения ---
    network_interval_minutes: int = 0
    network_gateway: str = ""
    network_download_url: str = ""
    network_alerts: bool = True
    network_ping_alert_ms: int = 200
    network_http_alert_ms: int = 3000

    # --- Рассылка и проверки ---
    daily_memory_time: str = "09:00"   # "HH:MM", пустая строка отключает
    weekly_report_day: str = "sun"      # mon/tue/wed/thu/fri/sat/sun
    weekly_report_time: str = "18:00"  # "HH:MM", пустая строка отключает
    monitor_interval_minutes: int = 15  # 0 отключает фоновый мониторинг
    # Проверка питания (сеть/аккумулятор) — для ноутбука-сервера это детектор
    # отключения света. Проверяем часто, алерт только при смене состояния.
    power_check_interval_seconds: int = 60  # 0 отключает
    battery_low_threshold: int = 25  # % заряда для критического алерта
    # Проверка завершённых закачек Transmission, секунды (0 отключает)
    torrent_check_interval_seconds: int = 120
    # Порог температуры CPU для алерта о перегреве, °C
    temp_alert_threshold: int = 85
    # Проверка доступности интернета для отчёта «интернет падал», сек (0 отключает)
    internet_check_interval_seconds: int = 60

    # --- Здоровье диска (SMART) ---
    # Диски через запятую, как их видит хост: /dev/nvme0n1 или /dev/sda.
    # Требует проброса устройств в docker-compose.yml (см. README). Пусто = выкл.
    smart_devices: str = ""

    # --- Лимит заряда батареи ---
    # Ноутбук 24/7 на зарядке убивает батарею; лимит 80% сильно продлевает ей жизнь.
    # Требует поддержки charge_control_end_threshold ноутбуком. 0 = не трогать.
    battery_charge_limit: int = 0

    # --- Вотчер веб-сервисов ---
    # "Метка:URL" через запятую, например "Navidrome:http://192.168.1.10:4533".
    # Бот следит за доступностью и алертит; статус виден в /today.
    watch_urls: str = ""

    # --- Мониторинг AWG-туннеля до VPS ---
    # ICMP-ping адреса, достижимого ТОЛЬКО через туннель (обычно внутренний
    # IP VPS в VPN-сети, например 10.8.1.1). Пусто = выкл.
    awg_check_host: str = ""
    # Сколько циклов мониторинга подряд туннель должен молчать, прежде чем
    # алертить (защита от коротких морганий; при интервале 15 мин 2 = ~30 мин)
    awg_confirm_fails: int = 2

    # --- История метрик и /graph ---
    metrics_interval_minutes: int = 5   # период записи CPU/RAM/°C (0 = выкл)
    metrics_retention_days: int = 14    # сколько дней хранить
    metrics_db_path: str = "data/metrics.db"

    # --- Библиотека книг (Kavita) ---
    # Куда складывать книги, присланные файлом в чат (путь внутри контейнера).
    # Пусто = приём книг выключен.
    books_dir: str = "/media/books"

    # --- Таймлапс-камера (старый телефон с Android IP Camera у окна) ---
    # Адрес камеры в локалке, например https://192.168.101.11:4444. Пусто = /cam выключен.
    camera_url: str = ""
    # Папка скрипта таймлапса на хосте (через /host/root): оттуда берутся
    # camera.env с логином камеры, state.json и журнал съёмки.
    timelapse_dir: str = ""
    # Где лежат снятые кадры (через /host/root), раскладка ГГГГ/ММ/ДД/*.jpg.
    timelapse_frames_dir: str = ""

    # --- Скачивание видео по ссылке (yt-dlp) ---
    # Куда сохранять при выборе «В медиатеку» (путь внутри контейнера бота,
    # смонтирован из ~/media). Пусто = кнопка не показывается.
    ytdl_library_dir: str = "/media/youtube"
    # Прокси для yt-dlp, если сайт блокируется провайдером.
    # Например socks5://mieru:1080 (тот же, что для Telegram). Пусто = напрямую.
    ytdl_proxy: str = ""

    # --- Облегчение тяжёлых фильмов (/heavy) ---
    # Папки медиатеки ВНУТРИ контейнера через запятую: /media/movie,/media/show.
    # Пусто = функция выключена.
    lighten_dirs: str = ""
    # Рабочая папка пересборки внутри контейнера. На хосте её стоит держать на
    # ДРУГОМ физическом диске, чем медиатека (LIGHTEN_WORK_PATH в docker-compose.yml).
    lighten_work_dir: str = "/work"
    # С какого размера файл вообще проверять и с какой экономии предлагать, ГБ
    lighten_min_file_gb: float = 8.0
    lighten_min_savings_gb: float = 5.0
    # Метка «идёт пересборка»: её видит ytdl-update.sh на хосте и не
    # перезапускает бота посреди работы. Путь относительно /app (data/ — том).
    lighten_lock_path: str = "data/lighten.lock"
    # Резервная копия фото на USB-диск: файл состояния пишет хост
    # (server/sbin/photo-backup.py), бот по нему алертит и показывает сводку.
    # Пока файла нет — бэкап не настроен, и бот молчит.
    photo_backup_status: str = "data/photo-backup.json"
    # Сколько дней без удачной копии терпеть, если диск просто отключён
    photo_backup_max_age_days: int = 3
    # Как пути Transmission соотносятся с путями бота, «от:к». Transmission видит
    # медиатеку как /downloads, бот — как /media.
    torrent_path_map: str = "/downloads:/media"

    # --- Бэкап конфигов в Telegram (/backup) ---
    # Каталоги ХОСТА через запятую, откуда собирать конфиги
    # (бот читает их через ро-монтирование /host/root). Пусто = выкл.
    backup_paths: str = ""
    # Расписание еженедельного бэкапа (пустое время = только вручную)
    backup_day: str = "sun"
    backup_time: str = ""

    @cached_property
    def allowed_ids(self) -> set[int]:
        return {int(x.strip()) for x in self.allowed_user_ids.split(",") if x.strip()}

    @cached_property
    def restart_whitelist(self) -> list[str]:
        return [x.strip() for x in self.docker_restart_whitelist.split(",") if x.strip()]

    @cached_property
    def disks(self) -> list[tuple[str, str]]:
        """Список (метка, путь) для контроля дисков."""
        result: list[tuple[str, str]] = []
        for item in self.disk_paths.split(","):
            item = item.strip()
            if not item:
                continue
            if ":" in item and not item.startswith("/"):
                label, path = item.split(":", 1)
                result.append((label.strip(), path.strip()))
            else:
                result.append((item, item))
        return result

    @cached_property
    def torrent_categories(self) -> list[tuple[str, str]]:
        """Список (метка, путь в контейнере transmission) для выбора папки закачки."""
        result: list[tuple[str, str]] = []
        for item in self.torrent_dirs.split(","):
            item = item.strip()
            if not item or ":" not in item:
                continue
            label, path = item.split(":", 1)
            if label.strip() and path.strip().startswith("/"):
                result.append((label.strip(), path.strip()))
        return result

    @cached_property
    def backup_path_list(self) -> list[str]:
        return [x.strip() for x in self.backup_paths.split(",") if x.strip()]

    @cached_property
    def smart_device_list(self) -> list[str]:
        return [x.strip() for x in self.smart_devices.split(",") if x.strip()]

    @cached_property
    def watch_services(self) -> list[tuple[str, str]]:
        """Список (метка, URL) для вотчера веб-сервисов."""
        result: list[tuple[str, str]] = []
        for item in self.watch_urls.split(","):
            item = item.strip()
            if not item or ":" not in item:
                continue
            label, url = item.split(":", 1)
            if label.strip() and url.strip().startswith(("http://", "https://")):
                result.append((label.strip(), url.strip()))
        return result

    @cached_property
    def lighten_dir_list(self) -> list[str]:
        return [x.strip().rstrip("/") for x in self.lighten_dirs.split(",") if x.strip()]

    @property
    def lighten_enabled(self) -> bool:
        return bool(self.lighten_dir_list)

    @cached_property
    def torrent_path_pair(self) -> tuple[str, str] | None:
        """(путь у Transmission, путь у бота) из TORRENT_PATH_MAP или None."""
        if ":" not in self.torrent_path_map:
            return None
        src, dst = (part.strip().rstrip("/") for part in self.torrent_path_map.split(":", 1))
        if src.startswith("/") and dst.startswith("/"):
            return src, dst
        return None

    @property
    def zapret_enabled(self) -> bool:
        return bool(self.zapret_ssh_user)

    @property
    def vpn_enabled(self) -> bool:
        return bool(self.vpn_ssh_host and self.vpn_ssh_user)

    @cached_property
    def notify_chat_id(self) -> int | None:
        if self.admin_chat_id:
            return self.admin_chat_id
        ids = sorted(self.allowed_ids)
        return ids[0] if ids else None


settings = Settings()
