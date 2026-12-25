"""Лёгкие проверки сети из контейнера HomePilot. В историю не пишем URL и ошибки."""

import asyncio
import logging
import math
import os
import re
import time
from collections import defaultdict
from contextlib import closing
from datetime import datetime
from statistics import median

import aiohttp
from aiohttp_socks import ProxyConnector

from app.config import settings
from app.services import metrics

log = logging.getLogger(__name__)

ENDPOINTS = {
    "YouTube": ("https://www.youtube.com/generate_204", 204),
    "Discord": ("https://discord.com/api/v10/gateway", 200),
}
PING = "Ping 1.1.1.1"
GATEWAY = "Ping роутера"
LOSS = "Потери ICMP"
SPEED = "Загрузка"
LIMIT = 4 * 1024 * 1024
Sample = dict[str, float | None]
Series = dict[str, list[tuple[int, float | None]]]


def routes() -> dict[str, str]:
    paths = {"напрямую": ""}
    if settings.telegram_proxy:
        paths["прокси"] = settings.telegram_proxy
    return paths


def parse_ping(output: bytes) -> tuple[float | None, float | None]:
    # iputils, LC_ALL=C. Ошибка запуска/прав — нет данных, а не 100% потерь.
    counts = re.search(rb"(\d+) packets transmitted, (\d+) received", output)
    if not counts or not int(counts[1]):
        return None, None
    loss = 100 * (1 - int(counts[2]) / int(counts[1]))
    times = re.search(rb"min/avg/max/[a-z]+ = [\d.]+/([\d.]+)/", output)
    return float(times[1]) if times else None, loss


async def ping(host: str) -> tuple[float | None, float | None]:
    try:
        proc = await asyncio.create_subprocess_exec(
            "ping", "-n", "-c", "4", "-w", "7", "-W", "2", "--", host,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
            env={**os.environ, "LC_ALL": "C"},
        )
    except OSError:
        return None, None
    try:
        output, _ = await asyncio.wait_for(proc.communicate(), 9)
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
    return parse_ping(output)


async def request(url: str, proxy: str, status: int, download: bool = False) -> float | None:
    """Время до заголовков HTTPS или скорость получения фиксированных 4 МиБ."""
    try:
        async with asyncio.timeout(20 if download else 8):
            connector = ProxyConnector.from_url(proxy) if proxy else None
            async with aiohttp.ClientSession(connector=connector, auto_decompress=False) as client:
                start = time.monotonic()
                async with client.get(
                    url, allow_redirects=False, headers={"Accept-Encoding": "identity"}
                ) as response:
                    if response.status != status:
                        return None
                    if download:
                        await response.content.readexactly(LIMIT)
                        return LIMIT * 8 / 1e6 / (time.monotonic() - start)
                    return (time.monotonic() - start) * 1000
    except Exception as exc:
        # Не выводим адрес прокси с учётными данными даже в журнал.
        log.debug("Сетевая проба: %s", type(exc).__name__)
        return None


async def probe() -> Sample:
    checks = {
        f"{name} · {route}": request(url, proxy, status)
        for name, (url, status) in ENDPOINTS.items()
        for route, proxy in routes().items()
    }
    hosts = {PING: "1.1.1.1"}
    if settings.network_gateway:
        hosts[GATEWAY] = settings.network_gateway
    http_results, ping_results = await asyncio.gather(
        asyncio.gather(*checks.values()), asyncio.gather(*(ping(h) for h in hosts.values()))
    )
    sample = dict(zip(checks, http_results, strict=True))
    for name, (rtt, loss) in zip(hosts, ping_results, strict=True):
        sample[name] = rtt
        if name == PING:
            sample[LOSS] = loss
    return sample


def record(sample: Sample, ts: int) -> None:
    with closing(metrics._connect()) as db, db:
        db.executemany(
            "INSERT OR REPLACE INTO network VALUES (?, ?, ?)",
            [(ts, key, value) for key, value in sample.items()],
        )
        db.execute("DELETE FROM network WHERE ts < ?",
                   (ts - settings.metrics_retention_days * 86400,))


def history(since: int) -> Series:
    data = defaultdict(list)
    with closing(metrics._connect()) as db:
        for ts, name, value in db.execute(
            "SELECT ts, name, value FROM network WHERE ts >= ? ORDER BY ts", (since,)
        ):
            data[name].append((ts, value))
    return dict(data)


async def measure_speed() -> None:
    # Последовательно, чтобы две загрузки не делили канал между собой.
    sample = {}
    for route, proxy in routes().items():
        sample[f"{SPEED} · {route}"] = await request(
            settings.network_download_url, proxy, 200, download=True
        )
    await asyncio.to_thread(record, sample, int(time.time()))


def hints(data: Series) -> list[str]:
    """Сравниваем только три последних одновременных замера без пропусков."""
    notes = []
    gap = settings.network_interval_minutes * 90
    for name in ENDPOINTS:
        direct = data.get(f"{name} · напрямую", [])[-3:]
        proxy = data.get(f"{name} · прокси", [])[-3:]
        if len(direct) != 3 or len(proxy) != 3:
            continue
        if time.time() - direct[-1][0] > gap:
            continue
        if any(b[0] - a[0] > gap for a, b in zip(direct, direct[1:])):
            continue
        if any(a[0] != b[0] for a, b in zip(direct, proxy)):
            continue
        for route, good, bad in [("напрямую", direct, proxy), ("через прокси", proxy, direct)]:
            if all(v is not None for _, v in good) and all(v is None for _, v in bad):
                notes.append(f"⚠️ {name} отвечает только {route} (3 замера подряд)")
    return notes


def describe(data: Series, hours: int = 24) -> str:
    if not data:
        return "🌐 Сеть · пока нет замеров"
    last = max(points[-1][0] for points in data.values())
    stamp = datetime.fromtimestamp(last).strftime("%d.%m %H:%M")
    lines = [f"🌐 <b>Сеть за {hours} ч</b> · последний замер {stamp}"]
    lines.extend(hints(data))
    for name, points in sorted(data.items()):
        values = sorted(v for _, v in points if v is not None)
        total = len(points)
        if not values:
            result = f"нет данных ({total} проб)" if name in (PING, LOSS, GATEWAY) else f"0/{total} успешно"
        elif name == LOSS:
            result = f"{sum(values) / len(values):.1f}% в среднем ({len(values)} проб)"
        elif name.startswith(SPEED):
            result = f"{median(values):.1f} Мбит/с · {len(values)}/{total}"
        else:
            p95 = values[math.ceil(.95 * len(values)) - 1]
            result = f"{median(values):.0f} мс · p95 {p95:.0f} · {len(values)}/{total}"
        lines.append(f"{name} — {result}")
    return "\n".join(lines)


def problems(sample: Sample) -> dict[str, bool]:
    failures = {}
    for name, value in sample.items():
        if name == LOSS:
            if value is not None:
                failures[name] = value >= 25
        elif name == PING:
            if value is not None:
                failures[name] = value >= settings.network_ping_alert_ms
        elif name != GATEWAY:
            failures[name] = value is None or value >= settings.network_http_alert_ms
    return failures


class Alerts:
    """Три плохих замера до тревоги, два хороших до отбоя."""

    def __init__(self):
        self.active: set[str] = set()
        self.streak: dict[str, int] = {}
        self.last = 0

    async def update(self, bot, sample: Sample, ts: int) -> None:
        if ts - self.last > settings.network_interval_minutes * 90:
            self.streak.clear()
        self.last = ts
        states = problems(sample)
        pending = set(self.active)
        for name in sample:
            if name not in states or states[name] == (name in self.active):
                self.streak.pop(name, None)
                continue
            self.streak[name] = self.streak.get(name, 0) + 1
            if states[name] and self.streak[name] >= 3:
                pending.add(name)
            elif not states[name] and self.streak[name] >= 2:
                pending.discard(name)
        lines = []
        for name in sorted(pending - self.active):
            value = sample[name]
            unit = "%" if name == LOSS else " мс"
            detail = "нет ожидаемого ответа" if value is None else f"{value:.0f}{unit}"
            lines.append(f"⚠️ {name} — {detail}")
        for name in sorted(self.active - pending):
            lines.append(f"✅ {name} — восстановилось")
        if lines:
            await bot.send_message(settings.notify_chat_id, "\n".join([*lines, "/net 6"]))
            for name in self.active ^ pending:
                self.streak.pop(name, None)
            self.active = pending


async def collect(bot, alerts: Alerts) -> None:
    sample = await probe()
    ts = int(time.time())
    await asyncio.to_thread(record, sample, ts)
    if settings.notify_chat_id and settings.network_alerts:
        await alerts.update(bot, sample, ts)
