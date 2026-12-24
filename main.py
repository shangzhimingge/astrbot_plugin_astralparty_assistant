import asyncio
from contextlib import suppress
from pathlib import Path

from astrbot.api import AstrBotConfig, logger
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.star import Context, Star, StarTools, register

from .command_aliases import CommandAliases, prefixes
from .draft import CatalogError, plan
from .library import CatalogStore
from .poster import AvatarCache, TEMPLATE_PATH, prepare_card, render_card
from .config_view import SCHEMA, PLUGIN_ID, PRIVATE_KEY_PATH, import_private_key, register_settings_page
from .reports import guide
from .query_commands import HELP as QUERY_HELP, QueryCommands, send_qq_help


@register(PLUGIN_ID, "shangzhimingge", "《吉星派对》地图与阵容抽取、UID 绑定、战绩查询、合作观战手牌、群内等车、场次排行与群战报。", "1.18.1")
class MyPlugin(Star):
    def __init__(self, context: Context, config: AstrBotConfig):
        super().__init__(context)
        self.config = config
        self.aliases = CommandAliases(__name__)
        data_dir = StarTools.get_data_dir(PLUGIN_ID)
        self.catalog = CatalogStore(data_dir / "catalog.json", config)
        self.query = QueryCommands(data_dir, config, self.catalog)
        self.query.waitlist.send = getattr(context, "send_message", None)
        self._update_task = None
        self._catalog_settings_changed = asyncio.Event()
        self.avatars = AvatarCache(data_dir / "avatars")
        self._card_template = TEMPLATE_PATH.read_text(encoding="utf-8")
        register_settings_page(context, config, self.query, self.apply_settings)

    async def _publish(self, event, result):
        model = await prepare_card(result.heroes, result.board, result.kind, self.avatars, result.difficulty)
        try:
            path = await asyncio.to_thread(render_card, model, self.query.data_dir / "renders",
                                           self.config.get("font_path", ""))
        except Exception as exc:
            logger.warning("本地制图失败，尝试 HTML：%s", exc)
            fallback = self.html_render(self._card_template, model,
                                        options={"full_page": True, "type": "png",
                                                 "viewport": {"width": 960, "height": 360}})
            await event.send(event.image_result(await asyncio.wait_for(fallback, 45)))
        else:
            try:
                await event.send(event.image_result(path))
            finally:
                with suppress(OSError):
                    Path(path).unlink(missing_ok=True)

    async def _draw(self, event, kind, *args):
        switch = {"character": "角色", "map": "地图", "team": "队伍", "random": "随机"}[kind]
        if not self.query.enabled(event, switch):
            yield event.plain_result("该功能已在本群关闭。")
            return
        try:
            result = plan(self.catalog, kind, *args)
        except CatalogError as exc:
            yield event.plain_result(str(exc))
            return
        if self.config.get("image_output", True):
            try:
                await self._publish(event, result)
                return
            except Exception as exc:
                logger.warning("发送抽取图片失败，使用文字：%s", exc)
        yield event.plain_result(result.text())

    def _sync_aliases(self):
        try:
            names = prefixes(self.config.get("command_aliases", SCHEMA["command_aliases"]["default"]))
        except ValueError as exc:
            logger.warning("星趴别名设置无效：%s", exc)
            names = []
        try:
            skipped = self.aliases.apply(names)
        except (ImportError, AttributeError):
            logger.warning("当前 AstrBot 未提供兼容的指令过滤器，保留内置指令。")
            return
        if skipped:
            logger.warning("星趴已跳过冲突的指令别名：%s", "、".join(sorted(skipped)))

    async def initialize(self):
        self._sync_aliases()
        try:
            import_private_key(self.config, PRIVATE_KEY_PATH)
        except (OSError, ValueError):
            logger.warning("星趴预配置导入失败，请在插件设置中检查 API Key 与数据目录权限。")
        self.query.start()
        # Never delay plugin loading or draws while the wiki is unreachable.
        self._update_task = asyncio.create_task(self._auto_update())

    async def apply_settings(self, changes):
        if "command_aliases" in changes:
            self._sync_aliases()
        if changes.keys() & {"auto_update", "update_interval_hours"}:
            self._catalog_settings_changed.set()
        credentials_changed = changes.keys() & {"api_base_url", "api_key"}
        if credentials_changed:
            await self.query.clear_pending()
            self.query.api.retry_at = 0.0
            self.query.friend_profiles = {}
            self.query.assets_until = 0.0
        if credentials_changed or "auto_archive_matches" in changes:
            await self.query.stop_archive()
            self.query.start()

    async def _refresh(self):
        message = await self.catalog.refresh()
        log = logger.warning if self.catalog.last_error or self.catalog.last_role_error else logger.info
        log("%s", message)
        return message

    async def _auto_update(self):
        changed = self._catalog_settings_changed
        last_run = None
        clock = asyncio.get_running_loop().time
        while True:
            changed.clear()
            if not self.config.get("auto_update", True):
                last_run = None
                await changed.wait()
                continue
            hours = self.config.get("update_interval_hours", 24)
            interval = hours * 3600 if type(hours) is int and 1 <= hours <= 720 else 86400
            remaining = 0 if last_run is None else last_run + interval - clock()
            if remaining > 0:
                try:
                    await asyncio.wait_for(changed.wait(), remaining)
                except asyncio.TimeoutError:
                    pass
                continue
            await self._refresh()
            last_run = clock()

    @filter.command("星趴角色")
    async def random_character(self, event: AstrMessageEvent):
        """从已上线角色中抽一名。"""
        async for reply in self._draw(event, "character"):
            yield reply

    @filter.command("星趴地图")
    async def random_map(self, event: AstrMessageEvent, mode: str = ""):
        """按合作、对战、限时或全部筛选开放地图。"""
        async for reply in self._draw(event, "map", mode):
            yield reply

    @filter.command("星趴队伍")
    async def random_team(self, event: AstrMessageEvent, composition: str = "", extra: str = ""):
        """抽四名不同角色，支持指定阵容，例如 2辅2c。"""
        async for reply in self._draw(event, "team", composition, extra):
            yield reply

    @filter.command("星趴随机", alias={"趴随机"})
    async def random(self, event: AstrMessageEvent, mode: str = "", composition: str = ""):
        """一次抽取地图与四人阵容，常驻合作图附带难度。"""
        async for reply in self._draw(event, "random", mode, composition):
            yield reply

    @filter.command("星趴更新")
    @filter.permission_type(filter.PermissionType.ADMIN)
    async def update_catalog(self, event: AstrMessageEvent):
        """管理员：立即同步图鉴"""
        yield event.plain_result(await self._refresh())

    @filter.command("星趴图鉴状态")
    async def catalog_status(self, event: AstrMessageEvent):
        """查看数据时间、角色与地图数量。"""
        yield event.plain_result(self.catalog.status())

    @filter.command("星趴帮助", alias={"趴帮助"})
    async def help(self, event: AstrMessageEvent):
        """发送常用指令图片。"""
        if self.config.get("qq_help_buttons", False) and await send_qq_help(event):
            return
        if not self.config.get("image_output", True):
            yield event.plain_result(QUERY_HELP)
            return
        report = guide()
        async for reply in self.query.card(event, report.title, report.subtitle, report.fallback, report):
            yield reply

    @filter.command("星趴详细帮助", alias={"趴详细帮助"})
    async def detailed_help(self, event: AstrMessageEvent):
        """按权限和使用场景展示参数说明。"""
        report = guide(True)
        async for reply in self.query.card(event, report.title, report.subtitle, report.fallback, report):
            yield reply

    @filter.command("星趴查公会", alias={"趴查公会"})
    async def guild_search(self, event: AstrMessageEvent, keyword: str = "", page: str = ""):
        """按名称搜索或按公会 ID 查询。"""
        async for reply in self.query.run(event, "查公会", [v for v in (keyword, page) if v]):
            yield reply

    @filter.command("星趴我的公会", alias={"趴我的公会"})
    async def my_guild(self, event: AstrMessageEvent):
        """私聊查询本人已授权账号的公会。"""
        async for reply in self.query.run(event, "我的公会", []):
            yield reply

    @filter.command("星趴好友", alias={"趴好友"})
    async def friends(self, event: AstrMessageEvent, page: str = ""):
        """按在线与离线分区展示好友资料、合作房间与下线时间。私聊加“诊断”查看下线时间异常、脱敏时间格式和字段结构。"""
        async for reply in self.query.run(event, "好友", [page] if page else []):
            yield reply

    @filter.regex(r"(?i)^/?uid\?[1-9][0-9]{0,19}$")
    async def compact_uid_query(self, event: AstrMessageEvent):
        value = event.get_message_str().strip().partition("?")[2]
        async for result in self.query.run(event, "UID", ["?" + value]):
            yield result

    @filter.command("UID", alias={'uid', '星趴UID'})
    async def uid_command(self, event: AstrMessageEvent, first: str = ""):
        """绑定或查询游戏 UID，显示玩家资料卡。"""
        async for result in self.query.run(event, "UID", [v for v in [first] if v]):
            yield result

    @filter.command("星趴数据", alias={"趴数据"})
    async def player_data(self, event: AstrMessageEvent, first: str = ""):
        """查询玩家数据。"""
        async for result in self.query.run(event, "数据", [v for v in [first] if v]):
            yield result

    @filter.command("星趴战绩", alias={"趴战绩"})
    async def player_matches(self, event: AstrMessageEvent, first: str = "", second: str = ""):
        """最近十局或指定单局战绩。"""
        async for result in self.query.run(event, "战绩", [v for v in [first, second] if v]):
            yield result

    @filter.command("星趴历史战绩", alias={"趴历史战绩"})
    async def player_history(self, event: AstrMessageEvent, first: str = "", second: str = "", third: str = ""):
        """分页查看本地历史战绩。"""
        async for result in self.query.run(event, "历史战绩", [v for v in [first, second, third] if v]):
            yield result

    @filter.command("星趴手牌", alias={"趴手牌"})
    async def player_hands(self, event: AstrMessageEvent, first: str = ""):
        """查看合作观战公开手牌。"""
        async for result in self.query.run(event, "手牌", [v for v in [first] if v]):
            yield result

    @filter.command("星趴评分", alias={"趴评分"})
    async def player_scores(self, event: AstrMessageEvent, first: str = "", second: str = ""):
        """查询最近结束的一局或战绩图编号 0–9，自动从回放补齐七项统计。"""
        async for result in self.query.run(event, "评分", [v for v in [first, second] if v]):
            yield result

    @filter.command("星趴登录", alias={'星趴其他端登录', '趴登录', '趴其他端登录'})
    async def user_login(self, event: AstrMessageEvent, first: str = ""):
        """获取个人登录二维码和链接，追加「链接」只发链接，支持自动检测及原会话手动确认。"""
        async for result in self.query.run(event, "登录", [v for v in [first] if v]):
            yield result

    @filter.command("星趴Bot登录", alias={'星趴bot登录'})
    async def query_bot_login(self, event: AstrMessageEvent, first: str = ""):
        """管理员私聊授权后台查询账号。"""
        async for result in self.query.run(event, "Bot登录", [v for v in [first] if v]):
            yield result

    @filter.command("星趴小镇", alias={"趴小镇"})
    async def play_town(self, event: AstrMessageEvent, first: str = ""):
        """在已授权账号执行小镇操作。"""
        async for result in self.query.run(event, "小镇", [v for v in [first] if v]):
            yield result

    @filter.command("星趴场次", alias={"趴场次"}, priority=1)
    async def player_fights(self, event: AstrMessageEvent):
        """查询已授权账号角色场次。"""
        logger.debug("星趴场次：已匹配指令")
        failure = "场次查询失败，请稍后重试。若持续失败，请管理员查看「星趴场次」日志。"
        try:
            # card() already sends the image. Only text replies reach this list.
            replies = [reply async for reply in self.query.run(event, "场次", [])]
        except Exception as exc:
            logger.warning("星趴场次：查询异常（%s）", type(exc).__name__)
            replies = [event.plain_result(failure)]

        for reply in replies:
            if not reply.get_plain_text().strip():
                logger.warning("星趴场次：查询返回空文本")
                reply = event.plain_result(failure)
            try:
                # Use the same direct delivery as the card so text cannot be
                # emptied by reply formatting and leave the default LLM to answer.
                await event.send(reply)
            except Exception as exc:
                logger.warning("星趴场次：直发失败，改用常规回复（%s）", type(exc).__name__)
                yield reply
        # Stop only after AstrBot has processed any fallback yield.
        event.stop_event()

    @filter.command("星趴群战报", alias={"星趴战报", "趴战报", "趴群战报", "群战报"})
    async def group_report(self, event: AstrMessageEvent, period: str = ""):
        """按本群归档生成本周或上周战报。"""
        async for result in self.query.run(event, "群战报", [period] if period else []):
            yield result

    @filter.command("星趴排行", alias={"趴排行"})
    async def group_ranking(self, event: AstrMessageEvent, first: str = ""):
        """默认展示本群全角色前三名，可指定角色或总场次。"""
        async for result in self.query.run(event, "排行", [v for v in [first] if v]):
            yield result

    @filter.command("星趴总排行", alias={"趴总排行"})
    async def bot_ranking(self, event: AstrMessageEvent, first: str = ""):
        """默认展示本机器人总场次前 20 名，可指定角色或全角色。"""
        async for result in self.query.run(event, "总排行", [v for v in [first] if v]):
            yield result

    @filter.command("趴等车", alias={'星趴等车'})
    async def team_queue(self, event: AstrMessageEvent, first: str = "", minutes: str = ""):
        """加入本群等车，或查看列表、退出、发车及调整时间。"""
        async for result in self.query.run(event, "等车", [v for v in (first, minutes) if v]):
            yield result

    @filter.command("趴跑路", alias={"星趴跑路"})
    async def queue_leave(self, event: AstrMessageEvent):
        """退出本群等车队伍。"""
        async for result in self.team_queue(event, "退出"):
            yield result

    @filter.command("趴发车", alias={"星趴发车"})
    async def queue_depart(self, event: AstrMessageEvent):
        """按等车权限提前发车。"""
        async for result in self.team_queue(event, "发车"):
            yield result

    @filter.command("趴等车帮助", alias={"星趴等车帮助"})
    async def queue_help(self, event: AstrMessageEvent):
        """查看本群等车设置和用法。"""
        async for result in self.query.run(event, "等车", ["帮助"]):
            yield result

    @filter.command("星趴视奸", alias={'星趴关注'})
    async def watch_players(self, event: AstrMessageEvent, first: str = "", second: str = "", third: str = ""):
        """关注玩家状态。"""
        async for result in self.query.run(event, "视奸", [v for v in [first, second, third] if v]):
            yield result

    @filter.command("星趴群视奸", alias={'星趴群关注'})
    async def watch_group(self, event: AstrMessageEvent, first: str = "", second: str = ""):
        """查询本群近期活跃的绑定玩家。"""
        async for result in self.query.run(event, "群视奸", [v for v in [first, second] if v]):
            yield result

    @filter.command("趴管理", alias={'星趴管理'})
    async def group_settings(self, event: AstrMessageEvent, first: str = "", second: str = ""):
        """群内命令开关。"""
        async for result in self.query.run(event, "管理", [v for v in [first, second] if v]):
            yield result

    async def terminate(self):
        await self.query.close()
        if self._update_task:
            self._update_task.cancel()
            with suppress(asyncio.CancelledError):
                await self._update_task


