"""Group queues: transient rosters, persistent per-group timing preferences."""
import asyncio
import logging
import time
from contextlib import suppress
from pathlib import Path

from .astral_api import ApiError
from .library import now_cst
from .query_models import clean, first, number, offline_status, player_display, player_info
from .reports import Report, render_report


def timing(ttl, interval):
    expiry = f"{ttl} 分钟" if ttl else "关闭"
    broadcast = f"每 {interval} 分钟" if interval else "关闭"
    return f"自动清理：{expiry}   ·   定时广播：{broadcast}"


def queue_help(ttl, interval, enabled):
    groups = [
        ("01", "本群组队 · 无需登录", [
            ("/趴等车", "加入一次，重复发送不重排"),
            ("/趴等车 列表", "只看名单，不加入"),
            ("/趴等车 退出  ·  /趴跑路", "退出当前队伍"),
            ("/趴等车 发车  ·  /趴发车", "队首提前发车，满四人自动发车"),
            ("发车后清空本群队列", "仅提醒，请自行在游戏内组队")]),
        ("02", "群主或 AstrBot 管理员", [
            ("/趴等车 清理 90", "按入队时间计，至少 10 分钟"),
            ("/趴等车 广播 10", "仅 OneBot，间隔 10–180 分钟"),
            ("清理或广播设为 0 即关闭", "队列为空时停止广播"),
            ("/趴管理 启用 等车", "关闭等车时清空队列")]),
    ]
    rows = [(title, "\n".join(f"{cmd}　{desc}" for cmd, desc in items))
            for _, title, items in groups]
    return Report("guide", "趴等车帮助  /  " + ("已启用" if enabled else "已关闭"),
                  timing(ttl, interval), groups, rows)


class Waiting:
    def __init__(self, query):
        self.query = query
        self.rooms = {}
        self.tasks = {}
        self.send = None

    def stop(self, channel):
        self.rooms.pop(channel, None)
        task = self.tasks.pop(channel, None)
        if task:
            task.cancel()

    async def close(self):
        tasks = list(self.tasks.values())
        for channel in list(self.rooms):
            self.stop(channel)
        await asyncio.gather(*tasks, return_exceptions=True)

    @staticmethod
    def expire(room, ttl):
        if ttl:
            now = time.monotonic()
            for actor, (joined, _, _) in list(room.items()):
                if now - joined >= ttl * 60:
                    del room[actor]

    async def handle(self, event, channel, actor, args, admin):
        store = self.query.store
        ttl, interval = store.queue_times(channel)
        previous_ttl = ttl
        action = args[0] if args else "加入"
        if action == "帮助":
            return queue_help(ttl, interval, not store.is_disabled(channel, "等车"))
        if action in ("清理", "广播"):
            if not admin:
                return "仅群主或 AstrBot 管理员可调整等车设置。"
            minutes = number(args[1]) if len(args) == 2 else None
            if minutes is None or (minutes and minutes < 10) or minutes > 999999:
                return "请填写分钟数（10–999999），0 表示关闭；广播最多 180 分钟。"
            if action == "广播":
                if minutes > 180:
                    return "广播间隔为 10–180 分钟，0 表示关闭。"
                if minutes and event.get_platform_name() != "aiocqhttp":
                    return "当前平台不支持定时广播，请用 /趴等车 列表 查看。"
                interval = minutes
            else:
                ttl = minutes
            store.queue_times(channel, (ttl, interval))
        elif len(args) > 1 or action not in ("加入", "列表", "退出", "发车"):
            return "用法：/趴等车 [加入/退出/列表/发车]，详见 /趴等车帮助。"

        room = self.rooms.setdefault(channel, {})
        self.expire(room, previous_ttl)
        self.expire(room, ttl)
        notice = "当前等车列表"
        if action == "加入":
            if actor in room:
                notice = "已在队中"
            else:
                room[actor] = (time.monotonic(), now_cst().strftime("%H:%M"),
                               clean(event.get_sender_name(), "群友"))
                notice = "加入成功"
        elif action == "退出":
            notice = "已退出" if room.pop(actor, None) else "你未在队中"
        elif action == "发车":
            if not room:
                self.stop(channel)
                return "当前无人等车，请先发送 /趴等车。"
            if actor != next(iter(room)) and not admin:
                return "仅队首、群主或 AstrBot 管理员可以提前发车。"
            notice = "已发车"
        elif action in ("清理", "广播"):
            notice = "设置已保存"

        snapshot = room.copy()
        if len(room) == 4:
            notice = "四人到齐，发车！"
        if not room or len(room) == 4 or action == "发车":
            self.stop(channel)
        elif action in ("清理", "广播") or channel not in self.tasks or self.tasks[channel].done():
            if old := self.tasks.pop(channel, None):
                old.cancel()
            origin = getattr(event, "unified_msg_origin", None)
            if ttl or interval:
                self.tasks[channel] = asyncio.create_task(self.timer(channel, origin, ttl, interval))
        return await self.report(snapshot, notice, ttl, interval)

    async def timer(self, channel, origin, ttl, interval):
        room = self.rooms.get(channel)
        due = time.monotonic() + interval * 60
        while room:
            expiry = next(iter(room.values()))[0] + ttl * 60 if ttl else float("inf")
            wake = min(expiry, due) if interval else expiry
            await asyncio.sleep(max(0, wake - time.monotonic()))
            self.expire(room, ttl)
            if not room or self.query.store.is_disabled(channel, "等车"):
                self.rooms.pop(channel, None)
                self.tasks.pop(channel, None)
                return
            if interval and time.monotonic() >= due:
                due = time.monotonic() + interval * 60
                if origin and self.send:
                    try:
                        await self.broadcast(channel, origin, room, ttl, interval)
                    except Exception as exc:
                        logging.getLogger(__name__).warning("等车广播失败：%s", type(exc).__name__)

    async def broadcast(self, channel, origin, room, ttl, interval):
        from astrbot.api.event import MessageChain
        snapshot = room.copy()
        report = await self.report(snapshot, "等车提醒", ttl, interval)
        path = None
        try:
            if self.query.config.get("image_output", True):
                await self.query.member_avatars.populate(report, None, self.query.store)
                with suppress(OSError, ValueError):
                    path = await asyncio.to_thread(render_report, report, self.query.data_dir / "renders",
                                                   self.query.config.get("font_path", ""))
            if (self.rooms.get(channel) is not room or snapshot != room
                    or self.query.store.is_disabled(channel, "等车")):
                return
            text = "\n".join([report.title, report.subtitle] + [f"{a}　{b}" for a, b in report.fallback])
            chain = MessageChain().file_image(path) if path else MessageChain().message(text)
            await asyncio.wait_for(self.send(origin, chain), 15)
        finally:
            if path:
                Path(path).unlink(missing_ok=True)

    async def report(self, room, notice, ttl, interval):
        entries = []
        for actor, (_, stamp, name) in room.items():
            entries.append([actor, name, stamp, "未绑定 UID", "—", "—"])

        async def enrich(entry):
            uid = self.query.store.uid(entry[0])
            if not uid:
                return
            entry[3] = "资料暂缺"
            if not self.query.api.configured:
                return
            api = self.query.api
            with suppress(ApiError, asyncio.TimeoutError):
                p = player_info(await api.player(self.query.bot_id, uid), uid)
                entry[3] = offline_status(p)
                entry[4] = f"{clean(first(p, 'name', 'nick'))}  Lv.{clean(first(p, 'lv', 'level'))}"
            with suppress(ApiError, asyncio.TimeoutError):
                display = player_display(await api.display(self.query.bot_id, uid), uid)
                stats = first(display, "statistic", "statistics", "playerStatistics", default=display)
                games = number(first(stats, "fightCount"))
                wins = number(first(stats, "winFightCount"))
                if games and wins is not None and wins <= games:
                    entry[5] = f"{wins/games:.0%}"

        with suppress(asyncio.TimeoutError):
            await asyncio.wait_for(asyncio.gather(*(enrich(row) for row in entries)), 5)
        rows = [(f"{name} · {stamp}", f"{status} | {game} | 胜率 {rate}")
                for _, name, stamp, status, game, rate in entries]
        if notice != "当前等车列表":
            notice = "趴等车  /  " + notice
        rows.append(("/趴等车 · 加入", "/趴等车 列表　·　/趴跑路　·　/趴发车　·　/趴等车帮助"))
        return Report("waiting", f"{notice}  ·  {len(room)}/4", timing(ttl, interval), entries, rows)
