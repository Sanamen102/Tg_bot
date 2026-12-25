"""Без Telegram, SSH, Docker и внешней сети."""

import os
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import AsyncMock, patch

os.environ.update(BOT_TOKEN="test", ALLOWED_USER_IDS="123")

from app import actions, monitor, scheduler
from app.config import Settings
from app.handlers.graph import _network_chart, cmd_network
from app.services import metrics, network as net
from app.services.jellyfin import _parse_dt
from app.services.smart import SmartInfo


class HomePilot(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.settings = Settings(
            _env_file=None, metrics_db_path=str(self.tmp / "db"),
            network_interval_minutes=5, morning_time="08:30",
            admin_chat_id=123, telegram_proxy="", network_gateway="",
            network_download_url="", smart_devices="", watch_urls="",
            vpn_ssh_host="", immich_url="", jellyfin_url="",
            photo_backup_status=str(self.tmp / "backup.json"),
        )
        for module in (metrics, net, actions, monitor, scheduler):
            self.enterContext(patch.object(module, "settings", self.settings))
        self.enterContext(patch("app.handlers.graph.settings", self.settings))
        self.bot = AsyncMock()

    def test_ping(self):
        output = (b"4 packets transmitted, 3 received, 25% packet loss, time 3000ms\n"
                  b"rtt min/avg/max/mdev = 10.000/12.345/14.000/1.200 ms")
        self.assertEqual(net.parse_ping(output), (12.345, 25))
        self.assertEqual(net.parse_ping(b"4 packets transmitted, 0 received"), (None, 100))
        self.assertEqual(net.parse_ping(b"permission denied"), (None, None))

    async def test_paths(self):
        self.settings.telegram_proxy = "socks5://example.invalid:1080"
        self.settings.network_gateway = "192.0.2.1"
        with patch.object(net, "request", AsyncMock(side_effect=[None, 120, 12, 80])) as get, \
                patch.object(net, "ping", AsyncMock(side_effect=[(50, 25), (1, 0)])):
            sample = await net.probe()
        self.assertEqual(sample[net.GATEWAY], 1)
        self.assertEqual(sample[net.LOSS], 25)
        self.assertEqual(sample["YouTube · прокси"], 120)
        self.assertIsNone(sample["YouTube · напрямую"])
        self.assertEqual(get.await_args_list[0].args[1], "")
        self.assertEqual(get.await_args_list[1].args[1], self.settings.telegram_proxy)

    async def test_alerts(self):
        alerts = net.Alerts()
        for i, delay in enumerate([None, None, 20, None, None, None, None, 10, 10, 10]):
            await alerts.update(self.bot, {"YouTube · напрямую": delay}, i * 300)
        self.assertEqual(self.bot.send_message.await_count, 2)
        self.assertIn("восстановилось", self.bot.send_message.await_args.args[1])

    async def test_gap_and_retry(self):
        alerts = net.Alerts()
        for ts in [0, 300, 1800, 2100]:
            await alerts.update(self.bot, {net.LOSS: 50}, ts)
        self.bot.send_message.assert_not_awaited()
        self.bot.send_message.side_effect = OSError
        with self.assertRaises(OSError):
            await alerts.update(self.bot, {net.LOSS: 50}, 2400)
        self.assertFalse(alerts.active)
        self.bot.send_message.side_effect = None
        await alerts.update(self.bot, {net.LOSS: 50}, 2700)
        self.assertIn(net.LOSS, alerts.active)

    def test_storage_and_render(self):
        self.settings.metrics_retention_days = 1
        now = 1800000000
        net.record({net.PING: 10}, now - 90000)
        net.record({net.PING: 30, net.LOSS: 0, "Discord · прокси": None}, now - 300)
        net.record({net.PING: 50, net.LOSS: 25, "Discord · прокси": 100}, now)
        net.record({"Загрузка · напрямую": 45}, now)
        data = net.history(0)
        summary = net.describe(data)
        self.assertEqual(len(data[net.PING]), 2)
        self.assertIn("40 мс · p95 50", summary)
        self.assertIn("12.5%", summary)
        self.assertIn("1/2", summary)
        self.assertTrue(_network_chart(data, 1, now).startswith(b"\x89PNG"))

    async def test_outage_count(self):
        for name, initial in [("_net_outage_start", None), ("_net_fail_count", 0)]:
            self.enterContext(patch.object(monitor, name, initial))
        with patch.object(monitor, "_internet_ok", AsyncMock(side_effect=[False, True, False, False, False, True])):
            for _ in range(6):
                await monitor.internet_check(self.bot)
        self.assertEqual(metrics.count_outages(0), 1)
        self.bot.send_message.assert_awaited_once()

    async def test_schedule(self):
        def names():
            return {j.name for j in scheduler.setup_scheduler(self.bot).get_jobs()}
        self.assertTrue({"morning_report", "network"} <= names())
        self.assertNotIn("network_speed", names())
        self.settings.network_download_url = "https://example.invalid/file"
        self.assertIn("network_speed", names())
        self.settings.network_interval_minutes = 0
        self.settings.morning_time = ""
        self.assertFalse({"morning_report", "network", "network_speed"} & names())
        self.assertIsNone(scheduler._parse_hhmm("24:60"))

    async def test_report_partial_failure(self):
        self.settings.smart_devices = "/dev/test"
        with patch.object(actions, "_server_summary", AsyncMock(return_value="CPU 10%")), \
                patch.object(actions, "_docker_summary", AsyncMock(side_effect=OSError("secret"))), \
                patch.object(actions.smart, "read_all", AsyncMock(return_value=[SmartInfo("/dev/test")])), \
                patch.object(actions, "_updates", return_value=""):
            await scheduler._morning_report(self.bot)
        dest, text = self.bot.send_message.await_args.args
        self.assertEqual(dest, 123)
        self.assertIn("CPU 10%", text)
        self.assertIn("Docker · нет данных", text)
        self.assertIn("проверьте /smart", text)
        self.assertNotIn("secret", text)

    def test_updates_and_timezone(self):
        self.assertEqual(actions._updates(self.tmp), "")
        cache = self.tmp / "var/lib/update-notifier/updates-available"
        cache.parent.mkdir(parents=True)
        cache.write_text("23 updates can be applied immediately.")
        self.assertIn("23", actions._updates(self.tmp))
        os.utime(cache, (0, 0))
        self.assertEqual(actions._updates(self.tmp), "")
        self.assertEqual(_parse_dt("2026-12-25T10:20:30.0000000Z"),
                         datetime.fromisoformat("2026-12-25T10:20:30Z").astimezone().replace(tzinfo=None))

    async def test_net_usage(self):
        message, cmd = AsyncMock(), AsyncMock()
        for arg in ("abc", "0", "337", "12"):
            cmd.args = arg
            await cmd_network(message, cmd)
        self.assertEqual(message.answer.await_count, 4)
        message.answer_photo.assert_not_awaited()

    def test_route_hint_needs_matching_recent_samples(self):
        with patch("app.services.network.time.time", return_value=1000):
            data = {"YouTube · напрямую": [(300, None), (600, None), (900, None)],
                    "YouTube · прокси": [(300, 15), (600, 100), (900, 20)]}
            self.assertIn("только через прокси", net.describe(data))
            data["YouTube · прокси"].pop()
            self.assertEqual(net.hints(data), [])

    async def test_download_limit_and_short_response(self):
        from aiohttp import web
        from aiohttp.test_utils import TestServer

        async def serve(req):
            return web.Response(body=b"x" * int(req.match_info["size"]))

        app = web.Application()
        app.router.add_get("/{size}", serve)
        async with TestServer(app) as server:
            url = str(server.make_url("/"))
            self.assertIsNone(await net.request(url + "100", "", 204))
            self.assertIsNone(await net.request(url + "100", "", 200, download=True))
            self.assertGreater(await net.request(url + str(net.LIMIT), "", 200, download=True), 0)
