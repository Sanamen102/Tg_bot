"""Команда /graph — график CPU/RAM/температуры за последние N часов."""

import asyncio
import time
from collections import deque
from datetime import datetime

from aiogram import Router
from aiogram.filters import Command, CommandObject
from aiogram.types import BufferedInputFile, Message

from app.config import settings
from app.services import metrics, network

router = Router(name="graph")

MAX_HOURS = 14 * 24


def _smooth(values: list[float], window: int) -> list[float]:
    """Скользящее среднее; NaN пропускаются, но не рвут окно."""
    if window <= 1:
        return values
    out: list[float] = []
    buf: deque[float] = deque(maxlen=window)
    for v in values:
        if v == v:  # не NaN
            buf.append(v)
        out.append(sum(buf) / len(buf) if buf else float("nan"))
    return out


def _render(rows: list[tuple], hours: int) -> bytes:
    # matplotlib импортируем лениво: тяжёлый, нужен только этой команде
    import io

    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.dates as mdates
    import matplotlib.pyplot as plt

    ts = [datetime.fromtimestamp(r[0]) for r in rows]
    cpu = [r[1] for r in rows]
    ram = [r[2] for r in rows]
    temp = [r[3] if r[3] is not None else float("nan") for r in rows]
    has_temp = any(r[3] is not None for r in rows)

    # Точечные 5-минутные замеры дёргаются от фоновых задач — рисуем сырые
    # данные бледной линией, а поверх — скользящее среднее за ~30 минут
    window = max(2, round(30 / max(settings.metrics_interval_minutes, 1)))

    fig, ax = plt.subplots(figsize=(10, 5), dpi=110)
    ax.plot(ts, cpu, color="#1f77b4", linewidth=0.7, alpha=0.3)
    ax.plot(ts, _smooth(cpu, window), label="CPU %", color="#1f77b4", linewidth=1.7)
    ax.plot(ts, ram, label="RAM %", color="#2ca02c", linewidth=1.4)
    ax.set_ylim(0, 100)
    ax.set_ylabel("%")
    ax.grid(alpha=0.3)

    handles, labels = ax.get_legend_handles_labels()
    if has_temp:
        ax2 = ax.twinx()
        ax2.plot(ts, temp, color="#d62728", linewidth=0.7, alpha=0.25)
        ax2.plot(
            ts, _smooth(temp, window), label="CPU °C", color="#d62728", linewidth=1.5
        )
        ax2.set_ylabel("°C")
        top = max(t for t in temp if t == t)  # nan-безопасный максимум
        ax2.set_ylim(20, max(90.0, top + 10))
        h2, l2 = ax2.get_legend_handles_labels()
        handles += h2
        labels += l2

    ax.legend(handles, labels, loc="upper left", ncol=3, framealpha=0.9)
    if hours <= 48:
        ax.xaxis.set_major_formatter(mdates.DateFormatter("%H:%M"))
    else:
        ax.xaxis.set_major_formatter(mdates.DateFormatter("%d.%m %H:%M"))
    fig.autofmt_xdate()
    ax.set_title(f"Сервер за последние {hours} ч")
    fig.tight_layout()

    buf = io.BytesIO()
    fig.savefig(buf, format="png")
    plt.close(fig)
    return buf.getvalue()


@router.message(Command("graph"))
async def cmd_graph(message: Message, command: CommandObject) -> None:
    if settings.metrics_interval_minutes <= 0:
        await message.answer(
            "Сбор метрик выключен (METRICS_INTERVAL_MINUTES=0) — графику не из чего строиться."
        )
        return
    hours = 24
    arg = (command.args or "").strip()
    if arg:
        try:
            hours = max(1, min(MAX_HOURS, int(arg)))
        except ValueError:
            await message.answer(
                "Использование: <code>/graph [часов]</code>, например <code>/graph 48</code>."
            )
            return

    since = int(time.time()) - hours * 3600
    rows = await asyncio.to_thread(metrics.fetch, since)
    if len(rows) < 2:
        await message.answer(
            f"Пока мало данных: собираю метрики раз в {settings.metrics_interval_minutes} мин, "
            "загляните чуть позже."
        )
        return

    png = await asyncio.to_thread(_render, rows, hours)

    cpu_values = [r[1] for r in rows]
    ram_values = [r[2] for r in rows]
    temps = [r[3] for r in rows if r[3] is not None]
    caption = (
        f"📈 За {hours} ч · CPU ср {sum(cpu_values) / len(cpu_values):.0f}% "
        f"(макс {max(cpu_values):.0f}%) · RAM ср {sum(ram_values) / len(ram_values):.0f}%"
    )
    if temps:
        caption += f" · 🌡 макс {max(temps):.0f}°C"
    await message.answer_photo(
        BufferedInputFile(png, filename="server-graph.png"), caption=caption
    )


def _network_chart(data: network.Series, hours: int, now: int) -> bytes:
    import io
    import matplotlib.dates as mdates
    from matplotlib.figure import Figure

    groups = {
        "HTTPS · до ответа, мс": [],
        "ICMP · задержка, мс": [],
        "Потери ICMP, %": [],
        "Загрузка, Мбит/с": [],
    }
    for name in sorted(data):
        if name == network.LOSS:
            groups["Потери ICMP, %"].append(name)
        elif name in (network.PING, network.GATEWAY):
            groups["ICMP · задержка, мс"].append(name)
        elif name.startswith(network.SPEED):
            groups["Загрузка, Мбит/с"].append(name)
        else:
            groups["HTTPS · до ответа, мс"].append(name)

    panels = [(label, keys) for label, keys in groups.items() if keys]
    fig = Figure(figsize=(11, 2.3 * len(panels) + 1), dpi=110, layout="constrained")
    axes = fig.subplots(len(panels), sharex=True, squeeze=False)[:, 0]
    fig.suptitle(f"Сеть за {hours} ч   ·   × нет ответа или данных", fontsize=15)
    for ax, (label, names) in zip(axes, panels):
        for name in names:
            xs, ys, missed = [], [], []
            interval = 3600 if name.startswith(network.SPEED) else settings.network_interval_minutes * 60
            previous = None
            for ts, value in data[name]:
                x = datetime.fromtimestamp(ts)
                if previous and ts - previous > 1.5 * interval:
                    xs.append(x)
                    ys.append(float("nan"))
                previous = ts
                xs.append(x)
                ys.append(value if value is not None else float("nan"))
                if value is None:
                    missed.append(x)
            line, = ax.plot(xs, ys, ".-", lw=1, ms=4, label=name)
            ax.scatter(missed, [0] * len(missed), color=line.get_color(), marker="x", s=22)
        ax.set_title(label, loc="left", fontsize=11)
        top = 105 if network.LOSS in names else max(1, ax.get_ylim()[1])
        ax.set_ylim(-.06 * top, top)
        ax.grid(alpha=.2)
        if len(names) > 1:
            ax.legend(loc="lower right", bbox_to_anchor=(1, 1), ncol=2, fontsize=8,
                      frameon=False, borderaxespad=0)
    axes[-1].set_xlim(datetime.fromtimestamp(now - hours * 3600), datetime.fromtimestamp(now))
    axes[-1].xaxis.set_major_formatter(mdates.DateFormatter("%H:%M" if hours <= 24 else "%d.%m %H:%M"))
    axes[-1].tick_params(axis="x", labelrotation=25)
    output = io.BytesIO()
    fig.savefig(output, format="png")
    return output.getvalue()


@router.message(Command("net"))
async def cmd_network(message: Message, command: CommandObject) -> None:
    if settings.network_interval_minutes <= 0:
        await message.answer("Мониторинг сети выключен. Для включения задайте NETWORK_INTERVAL_MINUTES=5.")
        return
    try:
        hours = int(command.args or "24")
        if not 1 <= hours <= MAX_HOURS:
            raise ValueError
    except ValueError:
        await message.answer(f"Использование: <code>/net [часов]</code>, от 1 до {MAX_HOURS}.")
        return
    now = int(time.time())
    data = await asyncio.to_thread(network.history, now - hours * 3600)
    summary = network.describe(data, hours)
    if not data:
        await message.answer(summary)
        return
    png = await asyncio.to_thread(_network_chart, data, hours, now)
    await message.answer_photo(BufferedInputFile(png, filename="network.png"), caption=summary)
