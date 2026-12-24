"""AstrBot-facing workflows for Astral Party account and match data."""
import asyncio
import base64
import json
import os
import re
import sqlite3
import time
from collections import Counter
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path

from .astral_api import ApiError, AstralAPI
from .poster import render_query_card
from .reports import Report, level_label, render_report, render_login
from .library import now_cst
from .query_models import (METRICS, account_profile, clean, contribution_scores, detail_match, first,
                           has_pve_potential, merge_match, number, offline_status, player_display,
                           player_info, player_rows, registration_time, profile_likes, like_diagnostic,
                           recent_matches, required_uid, role_cards, role_fight_counts, role_level,
                           room_players, score_diagnostic, friend_diagnostic, friend_is_online,
                           friend_sort_key, time_label)
from .query_store import QueryStore
from .waiting import Waiting
from .weekly import weekly_report, fill_weekly_names
from .member_avatars import MemberAvatars
from .friends import enrich_friends, friend_lines
from .replay import ReplayClient, ReplayError

# Card.defId -> STRCard name, not STRItem (inventory items).
CARD_NAMES = json.loads((Path(__file__).parent / "data" / "card_names.json").read_text(encoding="utf-8"))
PAGE_SIZE = 10
SWITCHES = {
    "UID", "数据", "战绩", "历史战绩", "手牌", "评分", "登录", "小镇", "场次",
    "查公会", "我的公会", "好友", "排行", "总排行", "群战报", "等车", "视奸", "群视奸", "随机", "队伍", "角色", "地图",
}
LOGIN_TIMEOUT = 900
LOGIN_INTERVAL = 5


@dataclass
class LoginRequest:
    group: str
    expires: float
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    task: asyncio.Task | None = None
    receipt: tuple | None = None
    ready: bool = False

    def cancel(self):
        if self.task and not self.task.done() and self.task is not asyncio.current_task():
            self.task.cancel()

    async def recall(self):
        if self.receipt:
            bot, message_id, routing = self.receipt
            self.receipt = None
            with suppress(Exception):
                await asyncio.wait_for(bot.call_action("delete_msg", message_id=message_id, **routing), 5)


HELP = """🌟 星趴详细帮助
地图与阵容｜/星趴随机 [模式] [组合]
UID 绑定｜/UID 游戏UID 保存绑定，/UID 查看资料卡，/UID 解绑
战绩查询｜/星趴战绩 [UID/@] [0–9]
合作观战手牌｜/星趴手牌 [UID/@] 查看进行中的合作对局
群内等车｜/趴等车 加入，满四人自动发车；/趴等车 列表　/趴跑路 退出　/趴发车 提前发车　/趴等车帮助
场次排行｜/星趴排行 本群各角色前三　/星趴总排行 本机器人总场次

单项抽取：/星趴角色　/星趴地图 [模式]　/星趴队伍 2辅2c
资料：/uid?<游戏UID> 仅查玩家资料卡　/星趴数据 [UID/@]
对局：/星趴历史战绩 [UID/@] [页 N]
评分：/星趴评分 查最近结束的一局，有回放时尝试补齐七项统计，贡献评分按队内占比计算；/星趴评分 1 查战绩图中编号 1（0–9）
私聊诊断：/UID 诊断　/星趴评分 诊断 [0–9/实时]　/星趴好友 诊断
群聊或私聊：/星趴登录（二维码和链接）　/星趴登录 链接（仅链接）　/星趴登录 退出　/星趴其他端登录　/星趴场次（含注册时间）
登录自动检测开启后，授权成功自动确认。如无反应，请在原会话发送 /星趴登录 确认
私聊：/星趴小镇 [次数]（需确认）
群战报：/星趴战报 [本周/上周]（同 /星趴群战报）
关注：/星趴视奸 [UID/-UID/好友/页 N]　/星趴群视奸 [页 N]
社交：/星趴查公会 名称或ID　/星趴我的公会（私聊）　/星趴好友 [页码]（群聊可用）
本群总场次：/星趴排行 总场次　指定角色：/星趴排行 角色名
全角色前三：/星趴排行 全角色　/星趴总排行 全角色
群主或管理员：/趴管理 [启用/关闭 指令或全部]
管理员私聊 /星趴Bot登录 [确认]
/星趴图鉴状态　/星趴更新"""


def channel_of(event):
    group = event.get_group_id()
    return f"{event.get_platform_id()}:{group}" if group else ""


def session_id(event, sender=None, appid=""):
    sender = str(event.get_sender_id() if sender is None else sender)
    if event.get_platform_name() == "qq_official":
        if not re.fullmatch(r"[0-9]{5,20}", appid):
            raise ValueError("请管理员先配置 QQ 官机 AppID。")
        if not re.fullmatch(r"[\da-fA-F]{32}", sender, re.ASCII):
            raise ValueError("当前消息没有有效的 QQ 用户 OpenID。")
        return f"openid:{appid}-{sender.upper()}"
    if event.get_platform_name() == "aiocqhttp" and re.fullmatch(r"[1-9][0-9]{4,19}", sender):
        return "qq:" + sender
    raise ValueError("请从 OneBot 或 QQ 官方机器人入口使用此功能。")


def mention_of(event):
    mentions = []
    self_id = str(event.get_self_id())
    for part in event.get_messages():
        part_type = getattr(part, "type", None)
        if getattr(part_type, "value", part_type) == "At":
            qq = str(part.qq)
            if qq not in ("all", self_id):
                mentions.append(qq)
    mentions = list(dict.fromkeys(mentions))
    if len(mentions) > 1:
        raise ValueError("每次只能指定一名群友。")
    return mentions[0] if mentions else None


def take_page(args):
    parts = list(args)
    page = 1
    if len(parts) >= 2 and parts[-2] == "页":
        raw = parts.pop()
        parts.pop()
    elif parts and re.fullmatch(r"[0-9]{1,3}", parts[-1]):
        raw = parts.pop()
    else:
        return parts, page
    page = number(raw)
    if not page or page > 100000:
        raise ValueError("页码必须为正整数。")
    return parts, page


def require_group(event):
    channel = channel_of(event)
    if not channel:
        raise ValueError("请在 QQ 群里使用这个命令。")
    return channel


def require_private(event):
    if not event.is_private_chat():
        raise ValueError("请在私聊里使用此命令。")


def match_args(args):
    parts = list(args)
    index = None
    if parts and re.fullmatch(r"[0-9]", parts[-1]):
        index = int(parts.pop())
    return parts, index


def chunks(rows, size=PAGE_SIZE):
    return [rows[i:i + size] for i in range(0, len(rows), size)] or [[]]


class QueryCommands:
    def __init__(self, data_dir, config, catalog):
        self.data_dir = data_dir
        self.config = config
        self.catalog = catalog
        self.store = QueryStore(data_dir / "player_data.sqlite3")
        self.api = AstralAPI(config)
        self.replays = ReplayClient()
        self.pending = {}
        self.waitlist = Waiting(self)
        self.group_scans = {}
        self.friend_profiles = {}
        self.member_avatars = MemberAvatars()
        self.archiver = None
        self.card_names = {}
        self.map_names = {}
        self.assets_until = 0.0
        self.archive_after = ""

    @property
    def bot_id(self):
        configured = os.environ.get("ASTRAL_PARTY_BOT_ID", "").strip()
        if configured and not re.fullmatch(r"bot:[a-zA-Z0-9_-]{16,80}", configured):
            raise ValueError("ASTRAL_PARTY_BOT_ID 必须是 bot: 加随机 ID。")
        return configured or self.store.bot_id

    def actor(self, event, sender=None):
        return session_id(event, sender, str(self.config.get("qq_official_app_id", "")).strip())

    def hero_name(self, role):
        key = number(role)
        return next((c["name"] for c in self.catalog.data["characters"] if c["id"] == str(key)),
                    f"角色 #{key}" if key else "—")

    def target(self, event, args):
        mention = mention_of(event)
        if len(args) > 1 or mention and args:
            raise ValueError("请指定一个游戏 UID 或 @ 一位已绑定的群友。")
        if args:
            return required_uid(args[0])
        actor = self.actor(event, mention)
        uid = self.store.uid(actor)
        if not uid:
            raise ValueError("该用户还没有绑定游戏 UID。请先发送 /UID 游戏UID。")
        return uid

    def enabled(self, event, command):
        return not self.store.is_disabled(channel_of(event), command)

    def login_hint(self, event, actor):
        pending = self.pending.get(("login", actor, actor))
        if pending:
            return "请先完成授权。如无反应，请在原会话发送 /星趴登录 确认。"
        if self.store.verified_uid(actor):
            return ""
        group_login = (not event.is_private_chat() and self.config.get("group_login", True)
                       and self.enabled(event, "登录"))
        where = "在本群或私聊" if group_login else "私聊"
        return f"该功能需要登录。请先{where}发送 /星趴登录 获取二维码和链接。授权后如无反应，请在原会话发送 /星趴登录 确认，再重试。"

    async def run(self, event, command, args):
        try:
            actor = self.actor(event)
            if self.store.uid(actor):
                self.store.touch(actor, channel_of(event))
            self.cleanup_pending()
            if not self.enabled(event, command) and command != "管理" and not (command == "等车" and args == ["帮助"]):
                yield event.plain_result("该功能已在本群关闭。")
                return
            if command in {"场次", "小镇", "好友", "我的公会"} or (command == "视奸" and args[:1] == ["好友"]):
                if hint := self.login_hint(event, actor):
                    yield event.plain_result(hint)
                    return
            result = await getattr(self, COMMANDS[command])(event, args)
            if isinstance(result, str):
                yield event.plain_result(result)
                return
            if isinstance(result, Report):
                async for message in self.card(event, result.title, result.subtitle, result.fallback, result):
                    yield message
                return
            title, subtitle, rows = result
            for page, items in enumerate(chunks(rows), start=1):
                suffix = f" · {page}/{(len(rows) - 1) // PAGE_SIZE + 1}" if len(rows) > PAGE_SIZE else ""
                async for message in self.card(event, title, subtitle + suffix, items):
                    yield message
        except (ValueError, OSError, sqlite3.Error) as exc:
            message = str(exc) if isinstance(exc, ValueError) else "本地星趴数据暂不可用。"
            yield event.plain_result(message)

    def cleanup_pending(self):
        now = time.monotonic()
        for key, value in list(self.pending.items()):
            if isinstance(value, LoginRequest):
                if value.expires <= now:
                    self.cancel_login(key)
            elif (value[-1] if isinstance(value, tuple) else value) < now:
                self.pending.pop(key)

    async def card(self, event, title, subtitle, rows, report=None):
        if self.config.get("image_output", True):
            path = None
            try:
                if report:
                    await self.member_avatars.populate(report, event, self.store)
                renderer, args = (render_report, (report,)) if report else (render_query_card, (title, subtitle, rows))
                path = await asyncio.to_thread(renderer, *args,
                                               self.data_dir / "renders", self.config.get("font_path", ""))
                await event.send(event.image_result(path))
                return
            except Exception:
                pass
            finally:
                if path:
                    with suppress(OSError):
                        Path(path).unlink(missing_ok=True)
        if report and report.kind == "counts":
            subtitle += "\n" + report.footnote
        text = "\n".join([title, subtitle] + [f"{label}\n{value}" for label, value in rows])
        for i in range(0, len(text), 1200):
            yield event.plain_result(text[i:i + 1200])

    async def diagnose_likes(self, event, actor):
        require_private(event)
        uid = self.store.uid(actor)
        if not uid:
            return "请先发送 /UID 游戏UID 绑定后再诊断。"
        lines = ["UID 点赞数诊断（脱敏，仅检查当前绑定）"]
        profiles = [{}, {}]
        sources = (("玩家资料", self.api.player, player_info), ("玩家名片", self.api.display, player_display))
        for i, (label, fetch, parse) in enumerate(sources):
            try:
                raw = await asyncio.wait_for(fetch(self.bot_id, uid), 5)
                profiles[i] = parse(raw, uid)
            except asyncio.TimeoutError:
                lines.append(label + "：查询超时")
            except ApiError:
                lines.append(label + "：查询失败或资料校验未通过")
            else:
                lines.append(label + "：" + like_diagnostic(raw))
        if profile_likes(*profiles) is not None:
            lines.append("结果：资料卡可读取点赞数。")
        else:
            if any("（有效整数）" in line for line in lines):
                lines.append("发现整数候选，但字段名或位置未匹配玩家点赞计数。")
            lines.append("结果：未读取到有效点赞数，显示 —，不代表 0。")
        return "\n".join(lines)

    async def uid(self, event, args):
        actor, channel = self.actor(event), channel_of(event)
        if args == ["诊断"]:
            return await self.diagnose_likes(event, actor)
        if args == ["解绑"]:
            request = self.cancel_login(("login", actor, actor))
            if request:
                await request.recall()
            self.store.unlink(actor)
            return "已解除机器人中的 UID 绑定、个人登录关联和排行记录。"
        profile_actor = actor
        if not args:
            uid = self.store.uid(actor)
            self.store.touch(actor, channel)
            if not uid:
                return "用法：/UID 游戏UID 绑定，/uid?游戏UID 仅查询。"
            try:
                p = player_info(await self.api.player(self.bot_id, uid), uid)
            except ApiError:
                p = {}
            action = "当前绑定"
        else:
            if len(args) != 1:
                raise ValueError("用法：/UID 游戏UID 或 /uid?游戏UID。")
            query_only = args[0].startswith("?")
            uid = required_uid(args[0].lstrip("?") if query_only else args[0])
            p = player_info(await self.api.player(self.bot_id, uid), uid)
            action = "仅查询" if query_only else "已保存查询绑定"
            if not query_only:
                self.store.bind(actor, uid, channel)
            elif channel:
                # A lookup may target someone else. Only match a unique binding in this group.
                profile_actor = self.store.member_actors([uid], channel, by_binding=True).get(uid, "")
            elif self.store.uid(actor) != uid:
                profile_actor = ""

        # Public card only: querying a UID must never force a game login.
        display = {}
        try:
            raw = await asyncio.wait_for(self.api.display(self.bot_id, uid), timeout=5)
            display = player_display(raw, uid)
        except (ApiError, asyncio.TimeoutError):
            action += " · 名片查询失败"
        stats = first(display, "statistic", "statistics", "playerStatistics", default={})

        def metric(*keys):
            return next((n for src in (stats, display, p) for key in keys
                         if (n := number(first(src, key))) is not None), None)

        total = metric("fightCount", "totalFightCount")
        wins = metric("winFightCount", "winCount")
        rate = f"{wins / total:.2%}" if total and wins is not None and wins <= total else "—"
        role = metric("favoriteHeroId", "commonHeroId", "mostUsedHeroId", "mostFightHeroId",
                      "favoriteRoleId", "commonRoleId", "mostUsedRoleId", "mostFightRoleId")
        if not role:
            with suppress(ApiError):
                counts = role_fight_counts(first(display, "roleCard", default=p.get("roleCard")))
                if any(counts.values()):
                    role = max(counts, key=counts.get)
        if not role:
            role = self.store.favorite_role(actor, uid)
        name = clean(first(p, "name", "nick"), clean(first(display, "name", "nick"), "星趴玩家"))
        status = offline_status({**display, **p})
        fields = [
            ("常用角色", self.hero_name(role)), ("总局数", clean(total)),
            ("胜场", clean(wins)), ("胜率", rate),
            ("角色数", clean(metric("roleCardCount", "roleCount", "heroCount"))),
            ("装扮数", clean(metric("adornCount", "decorationCount", "skinCount"))),
            ("点赞数", clean(profile_likes(p, display))),
        ]
        subtitle = f"UID {uid} · Lv.{clean(metric('lv', 'level', 'playerLevel'))} · {status}"
        return Report("profile", name, subtitle, fields, [("查询状态", action), *fields],
                      action, role=str(role) if role else None, profile_actor=profile_actor)

    async def overview(self, event, args):
        uid = self.target(event, args)
        p = player_info(await self.api.player(self.bot_id, uid), uid)
        try:
            display = await self.display(uid)
        except ApiError:
            display = {}
        stats = first(display, "statistic", "statistics", "playerStatistics", default=display)
        total, wins = number(first(stats, "fightCount")), number(first(stats, "winFightCount"))
        rate = f"{wins / total:.1%}" if total and wins is not None and wins <= total else "—"
        score = first(p, "signalScore")
        self.store.touch(self.actor(event), channel_of(event))
        fields = [
            ("游戏状态", offline_status(p)), ("账号等级", clean(first(p, "lv"))),
            ("注册时间（北京时间）", registration_time(uid, p, display) or "暂无有效时间"),
            ("累计场次", clean(total)), ("胜场 / 胜率", f"{clean(wins)} / {rate}"),
            ("角色 / 皮肤", f"{clean(first(stats, 'roleCardCount'))} / {clean(first(stats, 'skinCount'))}"),
            ("吉星小镇最高分", "本周期未玩" if str(score) == "-1" else clean(score)),
        ]
        return "星趴玩家数据", f"{clean(first(p, 'name'))} · UID {uid}", fields

    async def display(self, uid):
        if self.store.verified_uid(self.bot_id) == uid:
            _, _, player = account_profile(await self.api.login(self.bot_id))
            if number(first(player, "id", default=uid)) != int(uid):
                raise ApiError("后台登录账号已变更，请管理员重新确认。")
            return player_display(first(player, "showPlayer", default={}), uid)
        return player_display(await self.api.display(self.bot_id, uid), uid)

    async def sync_matches(self, uid, *, enrich=False):
        display = await self.display(uid)
        await self.refresh_labels()
        recent = recent_matches(display, self.hero_name, uid, self.map_names)
        cached = self.store.saved_matches(uid, recent)
        for i, row in enumerate(recent):
            previous = cached.get(row["replay"])
            if previous:
                restored = merge_match(previous, row)
                restored["index"] = row["index"]
                if previous["rank"] == "结果未返回" and not previous.get("detail_checked"):
                    restored["refresh_legacy"] = True
                for field in ("owner", "owner_level", "status"):
                    if field in row:
                        restored[field] = row[field]
                recent[i] = restored
        if enrich:
            try:
                await asyncio.wait_for(self.fill_details(uid, recent), timeout=18)
            except asyncio.TimeoutError:
                pass  # Keep successful requests and return the remaining summaries.
        self.store.match_save(uid, recent)
        return recent

    async def fill_details(self, uid, recent):
        # Only interactive requests expand summaries. The API serializes per Bot.
        by_replay = {row["replay"]: row for row in recent if row["replay"]}
        pending = [row for row in recent if not row["players"] or row["rank"] == "结果未返回"
                   or row.get("refresh_legacy") or (row["rank"].startswith("结算码 ") and not row.get("detail_checked"))]
        for row in sorted(pending, key=lambda item: item["time"], reverse=True):
            try:
                raw = await self.api.record(self.bot_id, uid, row["index"])
                detail = detail_match(raw, self.hero_name, uid, self.map_names)
                target = row
                if detail["replay"] and row["replay"]:
                    target = by_replay.get(detail["replay"])
                    if target is None:
                        continue
                elif detail["time"] and row["time"] and detail["time"] != row["time"]:
                    continue
                target.update(merge_match(target, detail))
                target.pop("refresh_legacy", None)
                target["detail_checked"] = True
            except ApiError as exc:
                if str(exc.code) in ("401", "403", "404", "429") or not self.api.configured:
                    break

    @staticmethod
    def summaries(matches, start=0, indexed=False):
        rows = []
        for i, record in enumerate(matches, start):
            label = f"{record['index'] if indexed else i} · {record['map']}"
            value = f"{time_label(record['time'])} · {record['hero']} · {record['rank']}"
            if record["replay"]:
                value += f"\n回放号 {record['replay']}"
            rows.append((label, value))
        return rows

    async def record_detail(self, uid, index):
        try:
            summary = next((r for r in await self.sync_matches(uid) if r["index"] == index), None)
        except ApiError:
            summary = None
        try:
            data = await self.api.record(self.bot_id, uid, index)
            record = detail_match(data, self.hero_name, uid, self.map_names)
        except ApiError:
            if summary is None or (not summary["players"] and summary["rank"] == "结果未返回"):
                raise
            return summary
        if summary:
            record = merge_match(summary, record)
            self.store.match_save(uid, [record])
        return record

    async def matches(self, event, args):
        target, index = match_args(args)
        uid = self.target(event, target)
        self.store.touch(self.actor(event), channel_of(event))
        if index is not None:
            record = await self.record_detail(uid, index)
            details = self.detail_rows(record)
            return "星趴单局战绩", f"UID {uid} · 第 {index} 项", details
        recent = await self.sync_matches(uid, enrich=True)
        profile = recent[0] if recent else {}
        recent.sort(key=lambda row: row["time"], reverse=True)
        subtitle = f"UID {uid} · 最近 {len(recent)} 局"
        if not recent:
            return "星趴战绩", subtitle, [("暂无记录", "游戏未返回近期对局。")]
        own = next((p for r in recent for p in r["players"] if str(p.get("uid")) == uid), {})
        name = profile.get("owner") or own.get("name")
        level = profile.get("owner_level", own.get("level"))
        title = f"{name}  /  近期战绩" if name else "星趴战绩"
        if level is not None:
            subtitle += f" · Lv.{level}"
        if profile.get("status"):
            subtitle += " · " + profile["status"]
        incomplete = sum(not r["players"] or r["rank"] == "结果未返回" for r in recent)
        if incomplete:
            subtitle += f" · {incomplete} 局信息不全，可发 /趴战绩 序号 重试"
        return Report("matches", title, subtitle,
                      [(r["index"], r, uid) for r in recent], self.summaries(recent, indexed=True))

    @staticmethod
    def detail_rows(record):
        rows = [("对局", f"{record['map']} · {record['hero']} · {record['rank']} · {time_label(record['time'])}")]
        if record["replay"]:
            rows.append(("回放号", record["replay"]))
        rows.extend(QueryCommands.player_detail(p) for p in record["players"])
        return rows

    @staticmethod
    def player_detail(p):
        stats = [f"{METRICS[key]} {n}" for key, n in p["stats"].items()]
        stats.extend(f"{label} {p[key]}" for key, label in
                     (("stars", "星级"), ("gold", "星币"), ("level", "等级"))
                     if p.get(key) is not None)
        return (" · ".join(filter(None, (p["name"], p["hero"]))),
                " / ".join(stats) or "仅有队员信息")

    async def history(self, event, args):
        target, page = take_page(args)
        uid = self.target(event, target)
        total, saved = self.store.history(uid, page)
        if page == 1:
            try:
                await self.sync_matches(uid, enrich=True)
                total, saved = self.store.history(uid, page)
            except ApiError:
                if not total:
                    raise
        self.store.touch(self.actor(event), channel_of(event))
        subtitle = f"UID {uid} · 本地已归档 {total} 局 · 第 {page} 页"
        if not saved:
            return "星趴历史战绩", subtitle, [("这一页暂无记录", "历史只包含本机器人已采集的对局。")]
        start = (page - 1) * PAGE_SIZE + 1
        return Report("matches", "星趴历史战绩", subtitle,
                      [(i, r, uid) for i, r in enumerate(saved, start)], self.summaries(saved, start))

    async def snapshot(self, uid, *, scoring=False):
        async def read(stage, fn, *args):
            if scoring:
                return await self.score_read(stage, fn, *args)
            return await fn(*args)

        p = player_info(await read("玩家房间", self.api.player, self.bot_id, uid), uid)
        room_id = number(first(p, "roomId"))
        server_id = number(first(p, "roomServerId", "room_server_id"))
        if not room_id or not server_id:
            raise ApiError("该玩家当前不在可查询的对局房间里。")
        data = await read("实时观战", self.api.room, self.bot_id, room_id, server_id)
        room, players = room_players(data, self.hero_name)
        returned_room = number(first(room, "id", "roomId", "room_id"))
        if returned_room and returned_room != room_id:
            raise ApiError("观战接口返回的房间与查询不符。")
        return room, players

    @staticmethod
    def asset_names(raw):
        labels = {}
        if isinstance(raw, dict):
            for key, value in raw.items():
                code = number(key)
                text = first(value, "zh_CN", "name", "text", default=value)
                if code and isinstance(text, str) and text.strip():
                    labels[code] = clean(text)
        return labels

    async def refresh_labels(self):
        # Text assets are labels only. Never infer map availability from STRMap.
        now = time.monotonic()
        if now < self.assets_until:
            return
        self.assets_until = now + 60
        try:
            result = await self.api.request("/text-asset/STRCard,STRMap", timeout=5)
        except ApiError:
            return
        raw = result.get("data")
        if not isinstance(raw, dict):
            return
        cards = self.asset_names(raw.get("STRCard", raw))
        maps = self.asset_names(raw.get("STRMap"))
        # Ignore numeric placeholders and untranslated resource keys.
        cards = {str(k): v for k, v in cards.items() if re.search(r"[一-鿿]", v)}
        self.card_names.update(cards)
        if maps:
            self.map_names = maps
        if cards and maps:
            self.assets_until = now + 86400

    async def card_labels(self):
        await self.refresh_labels()
        return self.card_names

    async def hands(self, event, args):
        uid = self.target(event, args)
        _, players = await self.snapshot(uid)
        if all(p["hand"] is None for p in players):
            raise ApiError("观战接口没有公开该局的手牌明细。")
        labels = await self.card_labels()
        rows = []
        for p in players:
            title = " · ".join(filter(None, (p["name"], p["hero"])))
            hand = p["hand"]
            if hand is None:
                desc = "手牌未公开"
            elif not hand:
                desc = "空手牌"
            else:
                names = []
                for card, count in Counter(hand).items():
                    name = labels.get(str(card)) or CARD_NAMES.get(str(card)) or "未知卡牌"
                    names.append(f"{name} ×{count}")
                desc = "、".join(names)
            rows.append((title, desc))
        self.store.touch(self.actor(event), channel_of(event))
        stamp = now_cst().strftime("%H:%M:%S")
        return "星趴实时手牌", f"合作观战快照 · {stamp} 查询", rows

    @staticmethod
    async def score_read(stage, fetch, *args):
        # Retry only read-only score lookups, never login or game actions.
        for attempt in range(2):
            try:
                return await fetch(*args)
            except ApiError as exc:
                if str(exc.code) not in {"500", "502", "503", "504"}:
                    raise
                if attempt:
                    hint = ("可用 /星趴战绩 查看序号，再发 /星趴评分 序号 查询已结束的对局。"
                            if stage != "单局战绩" else "请稍后重试，或用 /星趴战绩 核对序号。")
                    raise ApiError(f"{stage}请求失败（{exc.code}），已重试一次。{hint}", exc.code) from None
                await asyncio.sleep(0.6)

    async def latest_match(self, uid):
        display = await self.score_read("近期战绩", self.display, uid)
        recent = recent_matches(display, self.hero_name, uid, self.map_names)
        if not recent:
            raise ApiError("暂无已结束的对局，请在结算后再试。")
        # The API index is a lookup key, not a chronological rank.
        newest = max(recent, key=lambda row: row["time"])
        if len(recent) > 1 and (not all(row["time"] for row in recent) or
                                sum(row["time"] == newest["time"] for row in recent) > 1):
            raise ApiError("战绩时间缺失或并列，请发 /星趴战绩 查看编号，再用 /星趴评分 编号 查询。")
        return newest

    async def fill_score_stats(self, uid, index, detail, latest):
        players = detail["players"]
        if all(p["stats"].keys() >= METRICS.keys() for p in players):
            return ""
        if not all(p["uid"] for p in players):
            return "缺少队员 UID，未匹配回放"
        replay_id = detail["replay"]
        if not replay_id:
            # recordData often contains just a list. Only the recent summary
            # carries the replay ID; look up the API index, not the list offset.
            summary = latest
            if summary is None:
                if len(players) == 1 and not players[0]["hero_id"]:
                    return "单人记录缺少角色与回放号"
                try:
                    display = await self.score_read("近期战绩", self.display, uid)
                    recent = recent_matches(display, self.hero_name, uid, self.map_names)
                except ApiError:
                    return "获取回放号失败，请稍后重试"
                summary = next((row for row in recent if row["index"] == index), None)
            if not summary or not summary["replay"]:
                return "战绩未提供回放号"
            if detail["time"] and summary["time"] and detail["time"] != summary["time"]:
                return "战绩时间已变化，请刷新战绩"
            replay_id = summary["replay"]
        try:
            settlement = await self.replays.get(replay_id)
            settlement.fill(players, uid)
        except ReplayError as exc:
            return str(exc)
        return "回放结算"

    async def scores(self, event, args):
        diagnostic = args[:1] == ["诊断"]
        if diagnostic:
            require_private(event)
            args = args[1:]
        live = diagnostic and args == ["实时"]
        target, index = match_args([] if live else args)
        if diagnostic and (target or mention_of(event)):
            raise ValueError("请私聊发送 /星趴评分 诊断 [0–9/实时]，仅检查自己的绑定。")
        uid = self.target(event, target)
        if live:
            data, _ = await self.snapshot(uid, scoring=True)
            records = player_rows(first(data, "players", "Players"), self.hero_name, data.get("achieve"))
            return score_diagnostic(data, records)

        latest = await self.latest_match(uid) if index is None else None
        if latest:
            index = latest["index"]
        data = await self.score_read("单局战绩", self.api.record, self.bot_id, uid, index)
        detail = detail_match(data, self.hero_name, uid, self.map_names)
        if latest and latest["replay"] and detail["replay"] and latest["replay"] != detail["replay"]:
            raise ApiError("查询期间战绩已更新，请重新发送 /星趴评分。")
        records = detail["players"]
        if not records:
            raise ApiError("接口未返回可用于评分的玩家数据。")
        note = await self.fill_score_stats(uid, index, detail, latest)
        if diagnostic:
            return score_diagnostic(data, records) + (f"\n{note}" if note else "")
        prefix = "最近一局 · " if latest else ""
        subtitle = f"UID {uid} · {prefix}战绩编号 {index}"
        return self.score_report(records, subtitle, uid, note)

    @staticmethod
    def score_report(records, subtitle, uid, note=""):
        scores, criteria = contribution_scores(records)
        if not scores:
            scores = [p["score"] for p in records]
        title = "星趴评分"
        if criteria:
            label = "贡献评分"
            subtitle += " · 队内占比：" + "、".join(criteria)
        elif any(score is not None for score in scores):
            label = "游戏返回评分"
        else:
            title, label = "星趴对局明细", "评分"
            subtitle += " · 本局暂无评分"
            if not note and not any(p["stats"] for p in records):
                subtitle += "（仅识别到基础资料）"

        scores = [round(score, 2) if score is not None else None for score in scores]
        best = None
        if len(scores) > 1 and None not in scores:
            top = max(scores)
            if top > 0 and scores.count(top) == 1:
                best = top

        items, rows = [], []
        for p, score in zip(records, scores):
            mvp = best is not None and score == best
            shown = "—" if score is None else f"{score:.2f}"
            values = [str(p["stats"].get(key, "—")) for key in METRICS]
            info = " / ".join(f"{key} {value}" for key, value in
                              (("星级", p["stars"]), ("星币", p["gold"]), ("等级", p["level"]))
                              if value is not None)
            items.append(dict(player=p, score=shown, label=label, mvp=mvp, values=values,
                              info=info, own=p["uid"] == int(uid)))
            name = " · ".join(filter(None, (p["name"], p["hero"])))
            summary = f"{label} {shown}" + (" / 100" if criteria else "") + (" · MVP" if mvp else "")
            stats = " | ".join(f"{key} {value}" for key, value in zip(METRICS.values(), values))
            rows.append((name, "\n".join(filter(None, (summary, stats, info)))))
        explanation = "— 表示未获取  ·  星币为余额，金币为统计值"
        if note:
            explanation = note + "  ·  " + explanation
        rows.append(("说明", explanation))
        return Report("scores", title, subtitle, items, rows, footnote=explanation)

    async def login(self, event, args, *, bot=False):
        if bot:
            require_private(event)
        group = channel_of(event)
        if not event.is_private_chat() and (not group or not self.config.get("group_login", True)):
            return "群聊登录已关闭，请私聊发送 /星趴登录。"
        actor = self.actor(event)
        channel = ""
        if not bot and len(args) == 1 and args[0].lower() in ("steam", "taptap", "bilibili", "wegame", "安卓"):
            channel = args[0]
            args = []
        if bot and not event.is_admin():
            return "此命令仅限 AstrBot 管理员。"
        user_id = self.bot_id if bot else actor
        key = ("login", actor, user_id)
        if args == ["退出"] and not bot:
            request = self.cancel_login(key)
            if request:
                await request.recall()
            self.pending.pop(("town", actor), None)
            self.store.forget_login(actor)
            return "已解除本机器人中的登录关联。游戏服务的授权请到其登录页管理。"
        if args == ["确认"]:
            request = self.pending.get(key)
            if not request or not request.ready or request.group != group or request.expires <= time.monotonic():
                return "请先获取登录二维码或链接，完成授权后由本人在原会话发送确认。"
            return await self.confirm_login(key, request, bot=bot)
        link_only = not bot and args in (["链接"], ["链接版"])
        if args and not link_only:
            raise ValueError("用法：/星趴Bot登录 [确认]" if bot else "用法：/星趴登录 [链接/确认/退出]")
        self.pending.pop(("town", actor), None)
        previous = self.cancel_login(key)
        request = LoginRequest(group, time.monotonic() + LOGIN_TIMEOUT)
        self.pending[key] = request
        if previous:
            await previous.recall()
        if self.pending.get(key) is not request:
            return "本次请求已变更，请重新发起登录。"
        try:
            url = await self.api.login_url(user_id)
        except ApiError:
            if self.pending.get(key) is request:
                self.cancel_login(key)
            raise
        if self.pending.get(key) is not request:
            return "本次请求已变更，请重新发起登录。"
        # The service only identifies the actor, not the QR. Never accept a pre-existing session.
        auto = False
        reason = ""
        if not bot:
            try:
                await self.api.login(user_id)
                reason = "已有登录会话，本次需手动确认。"
            except ApiError as exc:
                auto = str(exc.code) == "404"
                if not auto:
                    reason = "登录状态检测失败，本次需手动确认。"
        if self.pending.get(key) is not request:
            return "本次请求已变更，请重新发起登录。"
        command = "/星趴Bot登录" if bot else "/星趴登录"
        owner = clean(event.get_sender_name(), "发起人", max_len=32) if group else ""
        path = None
        if not link_only:
            with suppress(Exception):
                path = await asyncio.to_thread(render_login, url, owner, command, self.data_dir / "renders",
                                               self.config.get("font_path", ""), auto)
        # Keep the authorization URL out of normal reply processing. One message
        # lets OneBot recall both the image and the link using the same receipt.
        link = "" if bot and path else f"登录链接（仅限发起人本人授权，勿转发）\n{url}"
        try:
            if self.pending.get(key) is not request:
                return "本次请求已变更，请重新发起登录。"
            sent = await self.send_login_message(event, request, path, link)
            if not sent and path and link and self.pending.get(key) is request:
                # Some platforms reject messages containing external links.
                link = ""
                sent = await self.send_login_message(event, request, path, link)
        finally:
            if path:
                with suppress(OSError):
                    Path(path).unlink(missing_ok=True)
        if self.pending.get(key) is not request:
            await request.recall()
            return "本次请求已变更，请重新发起登录。"
        if not sent:
            self.cancel_login(key)
            return f"登录消息发送失败，请稍后私聊发送 {command} 重试。"
        request.ready = True
        method = "扫码" if path else "打开链接"
        if path and link:
            method = "扫码或打开链接"
        hint = f"请{method}授权。"
        if auto:
            request.task = asyncio.create_task(self.wait_login(event, key, request))
            hint += "已开启登录自动检测，授权成功后自动确认。如无反应，请在原会话发送 /星趴登录 确认。"
        else:
            hint += f"{reason}请回到原会话，授权完成后发送 {command} 确认。"
        if not bot and path:
            hint += "\n只发链接：/星趴登录 链接"
        hint += "\n请在 15 分钟内完成，勿转发二维码或链接。登录可能使当前游戏客户端下线。"
        if channel:
            hint += f"\n请选择 {channel}，渠道可用性以登录页为准。"
        if group:
            hint = f"@{owner} 仅限发起人本人授权，其他群友请勿代扫或打开链接。\n" + hint
        return hint

    def cancel_login(self, key):
        request = self.pending.pop(key, None)
        if request:
            request.cancel()
        return request

    async def clear_pending(self):
        tasks = []
        for request in self.pending.values():
            if isinstance(request, LoginRequest) and request.task and not request.task.done():
                request.cancel()
                tasks.append(request.task)
        self.pending.clear()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    async def wait_login(self, event, key, request):
        delay = LOGIN_INTERVAL
        while self.pending.get(key) is request:
            await asyncio.sleep(min(delay, max(0, request.expires - time.monotonic())))
            if self.pending.get(key) is not request:
                return
            if request.expires <= time.monotonic():
                self.cancel_login(key)
                await request.recall()
                return
            try:
                if not self.enabled(event, "登录") or (request.group and not self.config.get("group_login", True)):
                    self.cancel_login(key)
                    await request.recall()
                    return
                message = await self.confirm_login(key, request, automatic=True)
                if not message:
                    return
            except ApiError as exc:
                if str(exc.code) == "404":
                    delay = min(30, delay * 1.5)
                    continue
                message = "自动确认暂停，请完成授权后在原会话发送 /星趴登录 确认。"
            except (ValueError, OSError, sqlite3.Error):
                message = "自动确认失败，请在原会话发送 /星趴登录 确认。"
            with suppress(Exception):
                await event.send(event.plain_result(message))
            return

    async def confirm_login(self, key, request, *, bot=False, automatic=False):
        _, actor, user_id = key
        stale = "" if automatic else "本次请求已变更，请重新发起登录。"
        async with request.lock:
            if self.pending.get(key) is not request or request.expires <= time.monotonic():
                return stale
            uid, name, profile = account_profile(await self.api.login(user_id))
            if self.pending.get(key) is not request or request.expires <= time.monotonic():
                return stale
            if request.group and not self.config.get("group_login", True):
                self.cancel_login(key)
                await request.recall()
                return "群聊登录已关闭，请私聊发送 /星趴登录。"
            bound = self.store.uid(actor)
            if request.group and bound and bound != uid:
                self.store.forget_login(actor)
                message = "扫码账号与已绑定的 UID 不一致，未更改绑定。请私聊 /星趴登录 核对账号。"
            else:
                self.store.verify(user_id, uid)
                if request.group:
                    self.store.touch(actor, request.group)
                message = f"登录已确认 · {name}（UID {uid}）。"
                if not bot:
                    try:
                        self.save_counts(user_id, uid, name, profile)
                    except ApiError:
                        message += "角色场次暂不可识别。"
            self.cancel_login(key)
            await request.recall()
            return message

    async def bot_login(self, event, args):
        return await self.login(event, args, bot=True)

    @staticmethod
    async def send_login_message(event, request, path, link):
        try:
            # AstrBot's OneBot event.send discards the send receipt.
            bot = getattr(event, "bot", None)
            if event.get_platform_name() == "aiocqhttp" and hasattr(bot, "call_action"):
                raw = event.message_obj.raw_message
                routing = {"self_id": raw["self_id"]} if isinstance(raw, dict) and raw.get("self_id") else {}
                target = ({"group_id": int(event.get_group_id())} if request.group
                          else {"user_id": int(event.get_sender_id())})
                parts = []
                if path:
                    image = base64.b64encode(Path(path).read_bytes()).decode("ascii")
                    parts.append({"type": "image", "data": {"file": "base64://" + image}})
                if link:
                    parts.append({"type": "text", "data": {"text": link}})
                result = await bot.call_action("send_group_msg" if request.group else "send_private_msg",
                                               message=parts, **target, **routing)
                if isinstance(result, dict):
                    if result.get("status") == "failed":
                        return False
                    receipt = result.get("data") or result
                    if isinstance(receipt, dict) and receipt.get("message_id") is not None:
                        request.receipt = (bot, receipt["message_id"], routing)
            else:
                message = event.image_result(path) if path else event.plain_result(link)
                if path and link:
                    message.message(link)
                await event.send(message)
            return True
        except Exception:
            return False

    def save_counts(self, actor, uid, name, player):
        card_data = first(player, "roleCard")
        if card_data is not None:
            counts = role_fight_counts(card_data)
            self.store.save_counts(actor, uid, name, {**counts, "": sum(counts.values())})
            return counts
        return None

    def saved_counts_report(self, actor, uid, code):
        status = f"游戏登录接口返回 {code}"
        saved = self.store.saved_counts(actor, uid)
        if not saved:
            return (f"{status}，暂无本地场次记录。请稍后重试；"
                    "若持续失败，请管理员检查星趴数据服务的游戏登录接口。")
        grid = [(role, self.hero_name(role), games, None, None, False)
                for _, role, games in saved]
        rows = [(hero, f"{games} 场") for _, hero, games, *_ in grid]
        total = sum(games for _, _, games in saved)
        return Report("counts", f"历史场次（非实时） / {saved[0][0]}",
                      f"UID {uid} · 角色场次合计 {total} · {len(grid)} 名角色", grid, rows,
                      f"{status} · 显示上次保存的场次，未更新排行。")

    async def counts(self, event, args):
        if args:
            raise ValueError("用法：/星趴场次")
        actor = self.actor(event)
        uid = self.store.verified_uid(actor)
        if not uid:
            raise ValueError("请先私聊 /星趴登录 并确认授权。")
        self.pending.pop(("town", actor), None)
        try:
            login = await self.api.login(actor)
        except ApiError as exc:
            # A second game login can disconnect an active client.
            if str(exc.code) not in {"502", "503", "504"}:
                raise
            return self.saved_counts_report(actor, uid, exc.code)
        returning_uid, name, player = account_profile(login)
        if returning_uid != uid or self.store.verified_uid(actor) != uid:
            raise ApiError("登录账号已变更，请重新完成确认。")
        counts = self.save_counts(actor, uid, name, player)
        if counts is None:
            raise ApiError("接口未返回角色场次资料。")
        if not counts:
            return "暂无角色场次记录。"
        cards = role_cards(player["roleCard"])
        grid, rows = [], []
        for role, count in sorted(counts.items(), key=lambda p: (-p[1], p[0])):
            card = cards[role]
            hero = self.hero_name(role)
            lv = role_level(card)
            if lv == 0 and count > 0 and number(first(card.get("pveStrengthen"), "level")) is None:
                lv = None  # Played cards can expose a placeholder zero.
            breakthrough = has_pve_potential(card)
            grid.append((role, hero, count, lv, number(first(card, "star", "heroStar")), breakthrough))
            rows.append((hero, f"{count} 场 · {level_label(lv, breakthrough)}"))
        level = number(first(player, "lv", "level"))
        label = name + (f"  Lv.{level}" if level is not None else "")
        subtitle = f"UID {uid} · 角色场次合计 {sum(counts.values())} · {len(grid)} 名角色"
        registered = registration_time(uid, login["account"], player, player.get("showPlayer"), login.get("baseInfo"))

        async def public_time():
            for fetch, parse in ((self.api.player, player_info), (self.api.display, player_display)):
                try:
                    data = parse(await fetch(self.bot_id, uid), uid)
                    if value := registration_time(uid, data):
                        return value
                except ApiError:
                    continue

        if not registered:
            with suppress(asyncio.TimeoutError):
                registered = await asyncio.wait_for(public_time(), timeout=5)
        stamp = f"{registered}（北京时间）" if registered else "接口未返回有效时间"
        return Report("counts", "角色场次  /  " + label, subtitle, grid, rows,
                      "注册时间：" + stamp)

    async def town(self, event, args):
        require_private(event)
        actor = self.actor(event)
        uid = self.store.verified_uid(actor)
        if not uid:
            raise ValueError("请先私聊 /星趴登录 并确认授权。")
        key = ("town", actor)
        if args == ["确认"]:
            pending = self.pending.pop(key, None)
            if not pending or pending[2] < time.monotonic() or pending[0] != uid:
                return "没有待确认的小镇请求，请重新指定次数。"
            count = pending[1]
            try:
                current_uid, _, _ = account_profile(await self.api.login(actor))
                if current_uid != uid or self.store.verified_uid(actor) != uid:
                    return "游戏账号已变更，请重新登录确认。"
                result = await self.api.town(actor, count)
            except ApiError as exc:
                return f"{exc}\n请先在游戏中检查进度，避免重复提交。"
            score = first(result, "score", "bestScore", "signalScore")
            done = number(first(result, "completed", "successCount"))
            return ("小镇请求已完成。"
                    + (f"已完成 {done} 次。" if done is not None else "")
                    + (f"服务端返回分数 {clean(score)}。" if score is not None else ""))
        count = number(args[0]) if len(args) == 1 else 10 if not args else None
        if count is None or not 1 <= count <= 10:
            raise ValueError("小镇次数需为 1–10，默认 10 次。")
        self.pending[key] = (uid, count, time.monotonic() + 60)
        return (f"将使用已授权的 UID {uid} 执行 {count} 次小镇操作，可能使游戏客户端下线。"
                "请在 60 秒内私聊发送 /星趴小镇 确认。")

    async def leaderboard(self, event, args, *, global_board=False):
        channel = "" if global_board else require_group(event)
        if len(args) > 1:
            raise ValueError("排行可附加一个角色名称。")
        scope = "本机器人" if global_board else "本群"
        if args == ["全角色"] or (not args and not global_board):
            self.store.touch(self.actor(event), channel)
            podiums = self.store.podiums(channel)
            if not podiums:
                return "暂无场次，登录用户查询场次后会收录到排行。"
            ids = [h["id"] for h in self.catalog.characters()]
            ids.extend(sorted(podiums.keys() - set(ids)))
            ids.sort(key=lambda key: -podiums[key][0][2] if key in podiums else 0)
            items = [(key, self.hero_name(key), podiums.get(key, [])) for key in ids]
            fallback = [(hero, "  /  ".join(f"{name} {games} 场" for _, name, games in top))
                        for _, hero, top in items if top]
            return Report("ranks", scope + "全角色排行", f"共 {len(items)} 个角色 · 各展示前 3 名", items, fallback, channel=channel)
        role = None
        if args and args != ["总场次"]:
            role = next((c["id"] for c in self.catalog.data["characters"]
                         if args[0] in (c["name"], c["title"], c["id"])), None)
            if role is None:
                raise ValueError("找不到这个角色。")
        self.store.touch(self.actor(event), channel)
        items = self.store.ranking(channel, role)
        rows = [(f"{i}. {name}", f"{count} 场 · UID {uid}")
                for i, (uid, name, count) in enumerate(items, start=1)]
        title = f"{self.hero_name(role)} · 场次排行" if role else f"{scope}总场次排行"
        metric = f"{scope} · 前 20 名" if role else "全部角色场次合计 · 前 20 名"
        if not items:
            return title, metric, [("暂无场次", "登录用户查询场次后会收录到排行。")]
        return Report("ranking", title, metric, items, rows, channel=channel, role=role)

    async def total_board(self, event, args):
        return await self.leaderboard(event, args, global_board=True)

    async def waiting(self, event, args):
        return await self.waitlist.handle(event, require_group(event), self.actor(event), args,
                                          self.can_manage(event))

    async def scan(self, uid_list, page, title):
        uids = uid_list[(page - 1) * PAGE_SIZE:page * PAGE_SIZE]
        rows = []
        for uid in uids:
            try:
                row = player_info(await self.api.player(self.bot_id, uid), uid)
                rows.append((clean(first(row, "name"), f"UID {uid}"), f"UID {uid} · {offline_status(row)}"))
            except ApiError as exc:
                rows.append((f"UID {uid}", str(exc)))
        return title, f"可查询 {len(uid_list)} 人 · 第 {page} 页（每页 10 人）", rows or [
            ("暂无成员", "没有符合条件的 UID，或已翻到最后一页。")]

    async def friends(self, event, args):
        if len(args) > 1:
            raise ValueError("用法：/星趴好友 [页码/诊断]")
        actor = self.actor(event)
        if not self.store.verified_uid(actor):
            raise ValueError("请先发送 /星趴登录。")
        if args == ["诊断"]:
            require_private(event)
            return friend_diagnostic(await self.api.friends(actor, 1))
        _, start = take_page(["页", *args] if args else [])
        rows, seen = [], set()
        note = f"第 {start} 页" if args else "合并列表"
        for page in range(start, start + 12):
            try:
                data = await self.api.friends(actor, page)
                # FriendListC2S marks the last page even when it still contains friends.
                end = str(first(data, "isEnd", "is_end")).strip().lower() in ("true", "1")
                friends = first(data, "friends", default=[] if end else None)
                if not isinstance(friends, list):
                    raise ApiError("好友接口未返回可识别的列表。")
            except ApiError as exc:
                if not rows:
                    raise
                note = f"第 {page} 页：{exc}"
                break
            before = len(rows)
            truncated = False
            for item in friends:
                if not isinstance(item, dict):
                    continue
                info = first(item, "playerInfo", "info")
                row = {**info, **item} if isinstance(info, dict) else item
                uid = number(first(row, "playerId", "id"))
                if uid and uid not in seen:
                    if len(rows) == 120:
                        truncated = True
                        break
                    seen.add(uid)
                    rows.append((uid, row))
            if truncated:
                note = "最多显示 120 人" if args else f"前 120 人 · 续查 /星趴好友 {page}"
                break
            pages = number(first(data, "totalPages", "pageCount"))
            total = number(first(data, "total", "totalCount"))
            if (args or end or len(rows) == before or first(data, "hasMore") is False
                    or (pages and page >= pages) or (total and len(rows) >= total)):
                break
            if len(rows) == 120:
                note = f"前 120 人 · 续查 /星趴好友 {page + 1}"
                break
        else:
            note = "前 12 页 · 续查 /星趴好友 13"
        if not rows:
            return "暂无好友" if not args else f"第 {start} 页暂无好友"
        now = int(time.time())
        rows.sort(key=lambda pair: friend_sort_key(pair[1], now))
        rooms, guilds = {}, {}
        if self.api.configured:
            with suppress(asyncio.TimeoutError, ApiError):
                await asyncio.wait_for(enrich_friends(self.api, self.bot_id, rows, rooms, guilds,
                                                      self.friend_profiles), 8)
        items = []
        fallback = []
        for uid, row in rows:
            name = clean(first(row, "name", "nick"), f"UID {uid}")
            lines = friend_lines(row, uid, now, rooms, guilds, self.hero_name, self.map_names, event.is_private_chat())
            online = friend_is_online(row)
            section = "在线" if online else ("离线" if row.get("isOnline") is False else "状态未知")
            items.append((name, uid, lines, section))
            fallback.append((name, f"UID {uid} · " + " · ".join(lines)))
        count = sum(section == "在线" for _, _, _, section in items)
        return Report("friends", "趴好友", f"{note} · 好友人数（{len(items)}） · 在线 {count} 人", items, fallback)

    @staticmethod
    def guild_rows(data):
        items = first(data, "guilds", "guildInfos", "guildList", "guildInfo", "guild", default=data)
        if isinstance(items, dict):
            items = [items] if "name" in items or "guildName" in items else list(items.values())
        rows = []
        for entry in items[:30] if isinstance(items, list) else []:
            entry = first(entry, "guildInfo", "info", default=entry)
            name = clean(first(entry, "name", "guildName"), "")
            if not name:
                continue
            facts = []
            for label, value in [("ID", first(entry, "guildId", "id")),
                                 ("等级", first(entry, "lv", "level")),
                                 ("成员", first(entry, "memberCount", "memberNum"))]:
                if number(value) is not None:
                    facts.append(f"{label} {value}")
            rows.append((name, " · ".join(facts) or "未返回更多资料"))
        return rows or [("暂无公会资料", "没有匹配结果或服务未返回可识别的公会信息。")]

    async def guild(self, event, args):
        if not args:
            raise ValueError("用法：/星趴查公会 名称 [页码] 或 /星趴查公会 公会ID")
        keyword = args[0].strip()
        if number(keyword):
            if len(args) != 1:
                raise ValueError("按公会 ID 查询时无需页码。")
            data = await self.api.query(self.bot_id, "GetGuildsInfoC2S", guildIds=[keyword])
            subtitle = "公会 ID " + keyword
        else:
            page = number(args[1]) if len(args) == 2 else 1
            if not keyword or len(keyword) > 64 or not page or page > 10000:
                raise ValueError("请检查公会名称和页码。")
            data = await self.api.query(self.bot_id, "SearchGuildC2S", name=keyword, page=page)
            subtitle = f"{keyword} · 第 {page} 页"
        return "公会查询", subtitle, self.guild_rows(data)

    async def my_guild(self, event, args):
        require_private(event)
        actor = self.actor(event)
        if not self.store.verified_uid(actor):
            raise ValueError("请先私聊 /星趴登录 并完成确认。")
        data = await self.api.session_request(actor, "/game-api/exec/GetGuildInfoC2S")
        return "我的公会", "个人授权账号", self.guild_rows(data)

    async def watch(self, event, args):
        actor = self.actor(event)
        rest, page = take_page(args)
        if rest == ["好友"]:
            require_private(event)
            if not self.store.verified_uid(actor):
                raise ValueError("请先私聊 /星趴登录 并完成确认。")
            if not self.enabled(event, "好友"):
                raise ValueError("该功能已在本群关闭。")
            return await self.friends(event, [str(page)] if args[1:] else [])
        if len(rest) > 1:
            raise ValueError("用法：/星趴视奸 [UID/-UID/好友] [页 N]")
        change = None
        if rest:
            add = not rest[0].startswith("-")
            uid = required_uid(rest[0] if add else rest[0][1:])
            if add:
                player_info(await self.api.player(self.bot_id, uid), uid)
            change = uid, add
        uids = self.store.subscriptions(actor, change)
        self.store.touch(actor, channel_of(event))
        title = "星趴关注状态"
        if change:
            title = "星趴关注已添加" if change[1] else "星趴关注已取消"
        return await self.scan(uids, page, title)

    async def group_report(self, event, args):
        channel = require_group(event)
        if args not in ([], ["本周"], ["上周"]):
            raise ValueError("用法：/星趴战报 [本周/上周]（同 /星趴群战报）")
        report = await asyncio.to_thread(weekly_report, self.store, channel, now_cst(), args == ["上周"])
        if isinstance(report, Report):
            missing = {uid for _, rows, _ in report.items for name, _, _, uid in rows
                       if name == f"UID {uid}"}
            names = self.store.group_names(channel, missing)

            async def lookup():
                for uid in sorted(missing - names.keys()):
                    try:
                        profile = player_info(await self.api.player(self.bot_id, uid), uid)
                        name = clean(first(profile, "name", "nick"), "")
                        if name:
                            names[uid] = name
                    except ApiError:
                        continue

            if missing:
                with suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(lookup(), 5)
                fill_weekly_names(report, names)
        return report

    async def group_watch(self, event, args):
        channel = require_group(event)
        actor = self.actor(event)
        rest, page = take_page(args)
        if rest:
            raise ValueError("用法：/星趴群视奸 [页 N]")
        now = time.monotonic()
        if self.group_scans.get(channel, 0) > now:
            raise ValueError("本群刚发起过批量查询，请稍后翻页。")
        self.group_scans[channel] = now + 5
        self.store.touch(actor, channel)
        return await self.scan(self.store.active_uids(channel), page, "星趴群成员状态")

    @staticmethod
    def can_manage(event):
        raw = event.message_obj.raw_message
        role = first(raw, "sender", default=getattr(raw, "sender", None))
        owner = (event.get_platform_name() == "aiocqhttp"
                 and first(role, "role", default=getattr(role, "role", None)) == "owner")
        return owner or event.is_admin()

    async def manage(self, event, args):
        channel = require_group(event)
        if not self.can_manage(event):
            return "仅群主或 AstrBot 管理员可以更改群内命令开关。"
        if not args:
            disabled = self.store.disabled_commands(channel)
            return "本群关闭：" + ("、".join("全部" if x == "*" else x for x in disabled) or "无") + (
                "\n用法：/趴管理 启用或关闭 指令名（可填 全部）")
        if len(args) != 2 or args[0] not in ("启用", "关闭") or args[1] not in SWITCHES | {"全部"}:
            return "可管理指令：" + "、".join(sorted(SWITCHES))
        command = "*" if args[1] == "全部" else args[1]
        self.store.set_enabled(channel, command, args[0] == "启用")
        if args[0] == "关闭" and command in ("*", "等车"):
            self.waitlist.stop(channel)
        return f"本群已{args[0]}{args[1]}。"

    async def archive(self):
        while True:
            try:
                targets = self.store.archive_uids(after=self.archive_after)
                if not targets and self.archive_after:
                    self.archive_after = ""
                    targets = self.store.archive_uids()
                for uid in targets:
                    self.archive_after = uid
                    try:
                        await self.sync_matches(uid)
                    except ApiError:
                        # Stop this batch if the provider is unavailable.
                        break
                    await asyncio.sleep(2)
            except (sqlite3.Error, OSError, ValueError):
                pass
            await asyncio.sleep(3600)

    def start(self):
        if self.archiver is None and self.config.get("auto_archive_matches", False) and self.api.configured:
            self.archiver = asyncio.create_task(self.archive())

    async def stop_archive(self):
        if self.archiver:
            task, self.archiver = self.archiver, None
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    async def close(self):
        await self.waitlist.close()
        await self.stop_archive()
        await self.clear_pending()
        await self.api.close()


COMMANDS = {
    "UID": "uid", "数据": "overview", "战绩": "matches", "历史战绩": "history",
    "手牌": "hands", "评分": "scores", "登录": "login", "Bot登录": "bot_login",
    "小镇": "town", "场次": "counts", "排行": "leaderboard", "总排行": "total_board",
    "查公会": "guild", "我的公会": "my_guild", "好友": "friends",
    "群战报": "group_report", "等车": "waiting", "视奸": "watch", "群视奸": "group_watch", "管理": "manage",
}


async def send_qq_help(event):
    if event.get_platform_name() != "qq_official":
        return False
    source = event.message_obj.raw_message
    message_id = getattr(source, "id", None)
    if not message_id:
        return False
    commands = [
        (("地图与阵容", "/星趴随机"), ("绑定 UID", "/UID "), ("战绩查询", "/星趴战绩")),
        (("观战手牌", "/星趴手牌"), ("群内等车", "/趴等车"), ("场次排行", "/星趴排行")),
        (("数据", "/星趴数据"), ("历史战绩", "/星趴历史战绩"), ("评分", "/星趴评分")),
        (("登录", "/星趴登录"), ("小镇", "/星趴小镇 "), ("场次", "/星趴场次")),
        (("关注", "/星趴视奸 "), ("群关注", "/星趴群视奸"), ("总排行", "/星趴总排行"), ("管理", "/趴管理 ")),
    ]
    rows = []
    for i, controls in enumerate(commands):
        buttons = []
        for j, (label, command) in enumerate(controls):
            buttons.append({
                "id": f"ap{i}{j}",
                "render_data": {"label": label, "visited_label": label, "style": 1},
                "action": {"type": 2, "data": command, "enter": False,
                           "permission": {"type": 2}, "unsupport_tips": "请手动输入星趴指令"},
            })
        rows.append({"buttons": buttons})
    payload = {
        "msg_type": 2, "msg_id": message_id, "msg_seq": 1,
        "markdown": {"content": "🌟 **星趴详细帮助**\n" + HELP.partition("\n")[2]},
        "keyboard": {"content": {"rows": rows}},
    }
    try:
        group_openid = getattr(source, "group_openid", None)
        if group_openid:
            sent = await event.bot.api.post_group_message(group_openid=group_openid, **payload)
        elif event.is_private_chat():
            sent = await event.post_c2c_message(openid=event.get_sender_id(), **payload)
        else:
            return False
        return sent is not None
    except Exception:
        return False
