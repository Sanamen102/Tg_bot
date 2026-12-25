"""Точка входа HomePilot."""

import asyncio
import logging
import sys

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramNetworkError
from aiogram.types import BotCommand

log = logging.getLogger(__name__)

BOT_COMMANDS = [
    BotCommand(command="status", description="Статус сервера"),
    BotCommand(command="smart", description="SMART-здоровье дисков"),
    BotCommand(command="graph", description="График CPU/RAM/°C"),
    BotCommand(command="backup", description="Бэкап конфигов в чат"),
    BotCommand(command="containers", description="Docker-контейнеры"),
    BotCommand(command="logs", description="Логи контейнера"),
    BotCommand(command="restart", description="Перезапустить контейнер"),
    BotCommand(command="immich_status", description="Статус Immich"),
    BotCommand(command="memory", description="Случайное фото"),
    BotCommand(command="memory_today", description="Фото этого дня в прошлом"),
    BotCommand(command="day", description="Все фото за день"),
    BotCommand(command="jellyfin_status", description="Статус Jellyfin"),
    BotCommand(command="movie", description="Случайный фильм на вечер"),
    BotCommand(command="heavy", description="Тяжёлые фильмы: облегчить"),
    BotCommand(command="originals", description="Оригиналы после облегчения"),
    BotCommand(command="torrents", description="Закачки Transmission"),
    BotCommand(command="zapret", description="Обход DPI: статус и управление"),
    BotCommand(command="vpn", description="VPN: статус сервера"),
    BotCommand(command="vpn_users", description="VPN: кто подключён и сколько качает"),
    BotCommand(command="vpn_add", description="VPN: выдать доступ человеку"),
    BotCommand(command="vpn_link", description="VPN: ссылка и QR для человека"),
    BotCommand(command="vpn_del", description="VPN: отозвать доступ"),
    BotCommand(command="vpn_server", description="VPN: сменить адрес сервера"),
    BotCommand(command="cam", description="Камера: что сейчас за окном"),
    BotCommand(command="camstatus", description="Камера: как идёт таймлапс"),
    BotCommand(command="morning", description="Сервер и сеть за сутки"),
    BotCommand(command="net", description="График качества интернета"),
    BotCommand(command="today", description="Сводка на сегодня"),
    BotCommand(command="week", description="Сводка за неделю"),
    BotCommand(command="ping", description="Проверка связи"),
    BotCommand(command="help", description="Справка по командам"),
]


async def _set_commands(bot: Bot) -> None:
    """Выставить меню команд, повторяя до успеха.

    Одной попытки на старте мало: если прокси до Telegram ещё поднимается,
    запрос падает, и в клиентах остаётся старое меню — новых команд не видно.
    Так было с /heavy и /originals после деплоя 14.09.2026.
    """
    delay = 10
    while True:
        try:
            await bot.set_my_commands(BOT_COMMANDS)
            log.info("Меню команд обновлено: %d шт.", len(BOT_COMMANDS))
            return
        except Exception as e:  # ошибки socks-прокси не наследуются от TelegramNetworkError
            log.warning("Не удалось задать меню команд: %s. Повтор через %d с.", e, delay)
            await asyncio.sleep(delay)
            delay = min(delay * 2, 300)


async def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    # Конфиг валидируем до импорта остальных модулей, чтобы ошибка .env
    # выводилась понятным сообщением, а не трейсбеком из недр импортов.
    try:
        from app.config import settings
    except Exception as e:
        log.error("Ошибка конфигурации: %s", e)
        log.error("Проверьте .env — обязательны BOT_TOKEN и ALLOWED_USER_IDS.")
        sys.exit(1)

    if not settings.allowed_ids:
        log.error("ALLOWED_USER_IDS пуст — бот никому не будет отвечать. Задайте свой user_id.")
        sys.exit(1)

    from app.auth import AuthMiddleware
    from app.handlers import (
        backup,
        basic,
        books,
        camera,
        containers,
        digest,
        graph,
        immich,
        jellyfin,
        lighten,
        system,
        torrents,
        vpn,
        ytdl,
        zapret,
    )
    from app.scheduler import setup_scheduler
    from app.services import metrics

    session = None
    if settings.telegram_proxy:
        from aiogram.client.session.aiohttp import AiohttpSession

        session = AiohttpSession(proxy=settings.telegram_proxy)
        log.info("Telegram API через прокси (адрес скрыт из логов).")

    bot = Bot(
        settings.bot_token,
        session=session,
        default=DefaultBotProperties(
            parse_mode=ParseMode.HTML,
            # Иначе Telegram рисует превью-карточку для ссылок в тексте,
            # например для ghcr.io/... в именах docker-образов (/containers)
            link_preview_is_disabled=True,
        ),
    )
    dp = Dispatcher()

    # Авторизация на все входящие сообщения и нажатия кнопок
    dp.message.outer_middleware(AuthMiddleware())
    dp.callback_query.outer_middleware(AuthMiddleware())

    dp.include_routers(
        basic.router,
        system.router,
        containers.router,
        immich.router,
        jellyfin.router,
        torrents.router,
        zapret.router,
        vpn.router,
        graph.router,
        backup.router,
        books.router,
        camera.router,
        digest.router,
        lighten.router,
        # ytdl последним: он ловит любые сообщения со ссылками,
        # поэтому команды и magnet должны разбираться раньше
        ytdl.router,
    )

    # Меню команд выставляется в фоне с повторами: запуск не ждёт Telegram,
    # но и старое меню не остаётся навсегда из-за одной неудачной попытки.
    menu_task = asyncio.create_task(_set_commands(bot))  # noqa: F841 — держим ссылку

    # Лимит заряда батареи применяем сразу при старте (и далее его
    # поддерживает power_check — на случай перезагрузки хоста)
    if settings.battery_charge_limit:
        from app.monitor import _ensure_charge_limit

        await _ensure_charge_limit()

    # Отчёт о простое — до планировщика: разрыв в метриках надо измерить
    # раньше, чем планировщик запишет первую новую точку. Сама отправка
    # идёт в фоне с повторами: после отключения света сеть до Telegram
    # обычно поднимается позже бота, и ждать её здесь — значит не стартовать.
    from app.monitor import downtime_report

    def _log_failure(task: asyncio.Task) -> None:
        if not task.cancelled() and task.exception():
            log.error("Не удалось отчитаться о простое", exc_info=task.exception())

    downtime_task = asyncio.create_task(downtime_report(bot))
    downtime_task.add_done_callback(_log_failure)

    # Прерванная перезапуском пересборка фильма не продолжится — убираем её следы
    if settings.lighten_enabled:
        try:
            from app.services import lighten as lighten_service

            await asyncio.to_thread(lighten_service.startup_cleanup)
        except Exception:
            log.exception("Не удалось прибрать следы облегчения фильмов")

    scheduler = setup_scheduler(bot)
    scheduler.start()

    log.info("HomePilot запущен. Разрешённые пользователи: %d шт.", len(settings.allowed_ids))
    try:
        # start_polling первым делом дергает bot.me() — если Telegram сейчас
        # недоступен (сеть, блокировка, лежащий прокси), не падаем, а повторяем.
        # Ловим не только TelegramNetworkError: ошибки socks-прокси (aiohttp-socks)
        # не наследуются от aiohttp.ClientError и пролетают мимо обёрток aiogram.
        while True:
            try:
                await dp.start_polling(bot)
                break  # штатная остановка polling
            except TelegramNetworkError as e:
                log.warning(
                    "Нет связи с Telegram API: %s. Повторная попытка через 30 с. "
                    "Если провайдер блокирует Telegram — задайте TELEGRAM_PROXY в .env.",
                    e,
                )
                await asyncio.sleep(30)
            except Exception:
                log.exception(
                    "Polling упал с неожиданной ошибкой. Повторная попытка через 30 с."
                )
                await asyncio.sleep(30)
    finally:
        scheduler.shutdown(wait=False)
        # Штатная остановка: если следом выключают хост, при следующем
        # запуске это не сойдёт за пропавший свет
        try:
            await asyncio.to_thread(metrics.beat, True)
        except Exception:
            log.exception("Не удалось отметить штатную остановку")
        await bot.session.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        pass
