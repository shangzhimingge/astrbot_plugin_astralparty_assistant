import asyncio
import random as rng
from contextlib import suppress
from pathlib import Path

from astrbot.api import AstrBotConfig, logger
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.star import Context, Star, StarTools, register

from .catalog import CatalogError, CatalogStore, MODE_ALIASES, character_label, map_label
from .cards import AvatarCache, TEMPLATE_PATH, prepare_card
from .card_renderer import render_card
from .config_view import PRIVATE_KEY_PATH, import_private_key, register_settings_page
from .roles import CompositionError, parse_composition
from .query_commands import HELP as QUERY_HELP, QueryCommands, send_qq_help

COOP_DIFFICULTIES = ("普通", "困难", "噩梦", "疯狂")
# Regular difficulty for these bundled maps, independent of event-only Extreme modes.
COOP_DIFFICULTY_MAPS = frozenset({
    "星趴·梦想号", "御魂庆典", "水乡古镇", "魔法学院", "龙宫游乐园",
    "幽魂暗巷", "园林中庭", "森秋幻境",
})


def parse_draw_args(first="", second="", allow_mode=True):
    mode, composition = None, []
    for token in (first + " " + second).split():
        if token.lower() in MODE_ALIASES:
            if not allow_mode or mode is not None:
                raise CompositionError("地图模式只能指定一次；队伍命令不需要地图模式")
            mode = MODE_ALIASES[token.lower()]
        else:
            composition.append(token)
    composition = "".join(composition)
    parse_composition(composition)
    return mode or "pve", composition


@register("astral_party_random", "aurora4123", "《吉星派对》随机开局与游戏数据查询", "1.5.0")
class MyPlugin(Star):
    def __init__(self, context: Context, config: AstrBotConfig):
        super().__init__(context)
        self.config = config
        self.catalog = CatalogStore(
            StarTools.get_data_dir("astrbot_plugin_astralparty") / "catalog.json"
        )
        self.query = QueryCommands(self.catalog.cache_path.parent, config, self.catalog)
        self._update_task = None
        self._catalog_settings_changed = asyncio.Event()
        self.avatars = AvatarCache(self.catalog.cache_path.parent / "avatars")
        self._card_template = TEMPLATE_PATH.read_text(encoding="utf-8")
        register_settings_page(context, config, self.query.api, self.apply_settings)

    async def _reply_draw(self, event, text, characters=(), game_map=None, kind="random", difficulty=""):
        if self.config.get("image_output", True):
            local_image = None
            try:
                data = await prepare_card(characters, game_map, kind, self.avatars)
                if difficulty:
                    data["metadata"].insert(2, ("难度", difficulty))
                try:
                    local_image = await asyncio.to_thread(
                        render_card, data, self.catalog.cache_path.parent / "renders",
                        self.config.get("font_path", ""),
                    )
                    image = local_image
                except Exception as exc:
                    logger.warning("星趴本地图片渲染失败，尝试 AstrBot 渲染服务: %s", exc)
                    image = await asyncio.wait_for(
                        self.html_render(
                            self._card_template, data,
                            options={"full_page": True, "type": "png",
                                     "viewport": {"width": 960, "height": 720}},
                        ), timeout=45,
                    )
                # Sending directly lets us fall back if an adapter rejects images.
                await event.send(event.image_result(image))
                return
            except Exception as exc:
                logger.warning("星趴结果图片生成或发送失败，回退文字: %s", exc)
            finally:
                if local_image:
                    with suppress(OSError):
                        Path(local_image).unlink()
        yield event.plain_result(text)

    async def initialize(self):
        try:
            import_private_key(self.config, PRIVATE_KEY_PATH)
        except (OSError, ValueError):
            logger.warning("星趴预配置导入失败，请在插件设置中检查 API Key 与数据目录权限。")
        self.query.start()
        # Never delay plugin loading or draws while the wiki is unreachable.
        self._update_task = asyncio.create_task(self._auto_update())

    async def apply_settings(self, changes):
        if changes.keys() & {"auto_update", "update_interval_hours"}:
            self._catalog_settings_changed.set()
        if changes.keys() & {"api_key", "auto_archive_matches"}:
            if not self.config.get("auto_archive_matches") or not self.query.api.api_key:
                await self.query.stop_archive()
            self.query.start()

    async def _refresh(self):
        result = await self.catalog.refresh()
        if self.catalog.last_error:
            logger.warning("星趴数据同步失败: %s", self.catalog.last_error)
        else:
            logger.info(result)
        if self.catalog.last_role_error:
            logger.warning("星趴定位同步失败，沿用已有分类: %s", self.catalog.last_role_error)
        return result

    async def _auto_update(self):
        settings_changed = self._catalog_settings_changed
        while True:
            settings_changed.clear()
            if not self.config.get("auto_update", True):
                await settings_changed.wait()
                continue
            await self._refresh()
            while self.config.get("auto_update", True):
                settings_changed.clear()
                hours = self.config.get("update_interval_hours", 24)
                if type(hours) is not int or not 1 <= hours <= 720:
                    hours = 24
                try:
                    await asyncio.wait_for(settings_changed.wait(), timeout=hours * 3600)
                except asyncio.TimeoutError:
                    break

    @filter.command("星趴角色")
    async def random_character(self, event: AstrMessageEvent):
        """随机一个已上线角色"""
        if not self.query.enabled(event, "角色"):
            yield event.plain_result("该功能已在本群关闭。")
            return
        try:
            character = self.catalog.random_character()
            text = f"你抽取到的角色是：{character_label(character)}"
            async for result in self._reply_draw(event, text, [character], kind="character"):
                yield result
        except CatalogError as exc:
            yield event.plain_result(str(exc))

    @filter.command("星趴地图")
    async def random_map(self, event: AstrMessageEvent, mode: str = ""):
        """随机地图，可选：合作 / 对战 / 限时 / 全部"""
        if not self.query.enabled(event, "地图"):
            yield event.plain_result("该功能已在本群关闭。")
            return
        try:
            game_map = self.catalog.random_map(
                mode or "合作"
            )
            text = f"你抽取到的地图是：{map_label(game_map)}"
            async for result in self._reply_draw(event, text, game_map=game_map, kind="map"):
                yield result
        except CatalogError as exc:
            yield event.plain_result(str(exc))

    @filter.command("星趴队伍")
    async def random_team(self, event: AstrMessageEvent, composition: str = "", extra: str = ""):
        """随机四人队伍，可选：2辅2c / 1辅3c"""
        if not self.query.enabled(event, "队伍"):
            yield event.plain_result("该功能已在本群关闭。")
            return
        try:
            _, composition = parse_draw_args(composition, extra, allow_mode=False)
            team = self.catalog.team(composition=composition)
            names = "\n".join(character_label(c) for c in team)
            async for result in self._reply_draw(
                event, f"你抽取到的队伍是：\n{names}", team, kind="team"
            ):
                yield result
        except (CatalogError, CompositionError) as exc:
            yield event.plain_result(str(exc))

    @filter.command("星趴随机", alias={"趴随机"})
    async def random(self, event: AstrMessageEvent, mode: str = "", composition: str = ""):
        """随机地图、合作难度和队伍，例如 2辅2c 或 合作 1辅3c。"""
        if not self.query.enabled(event, "随机"):
            yield event.plain_result("该功能已在本群关闭。")
            return
        try:
            mode, composition = parse_draw_args(mode, composition)
            game_map = self.catalog.random_map(mode)
            team = self.catalog.team(composition=composition)
            names = "\n".join(character_label(c) for c in team)
            difficulty = ""
            if game_map["mode"] == "pve" and game_map["name"] in COOP_DIFFICULTY_MAPS:
                difficulty = rng.choice(COOP_DIFFICULTIES)
            difficulty_line = f"\n难度：{difficulty}" if difficulty else ""
            text = f"你抽取到的地图是：{map_label(game_map)}{difficulty_line}\n队伍：\n{names}"
            async for result in self._reply_draw(event, text, team, game_map, difficulty=difficulty):
                yield result
        except (CatalogError, CompositionError) as exc:
            yield event.plain_result(str(exc))

    @filter.command("星趴更新")
    @filter.permission_type(filter.PermissionType.ADMIN)
    async def update_catalog(self, event: AstrMessageEvent):
        """管理员：立即同步图鉴"""
        yield event.plain_result(await self._refresh())

    @filter.command("星趴图鉴状态")
    async def catalog_status(self, event: AstrMessageEvent):
        """查看数据时间、角色与地图数量。"""
        yield event.plain_result(self.catalog.status())

    @filter.command("星趴帮助", alias={"星趴详细帮助"})
    async def help(self, event: AstrMessageEvent):
        """查看星趴命令。"""
        if self.config.get("qq_help_buttons", False) and await send_qq_help(event):
            return
        yield event.plain_result(QUERY_HELP)

    @filter.regex(r"(?i)^/?uid\?[1-9][0-9]{0,19}$")
    async def compact_uid_query(self, event: AstrMessageEvent):
        value = event.get_message_str().strip().partition("?")[2]
        async for result in self.query.run(event, "UID", ["?" + value]):
            yield result

    @filter.command("UID", alias={'uid', '星趴UID'})
    async def uid_command(self, event: AstrMessageEvent, first: str = ""):
        """绑定或查询游戏 UID。"""
        async for result in self.query.run(event, "UID", [v for v in [first] if v]):
            yield result

    @filter.command("星趴数据")
    async def player_data(self, event: AstrMessageEvent, first: str = ""):
        """查询玩家数据。"""
        async for result in self.query.run(event, "数据", [v for v in [first] if v]):
            yield result

    @filter.command("星趴战绩")
    async def player_matches(self, event: AstrMessageEvent, first: str = "", second: str = ""):
        """最近十局或指定单局战绩。"""
        async for result in self.query.run(event, "战绩", [v for v in [first, second] if v]):
            yield result

    @filter.command("星趴历史战绩")
    async def player_history(self, event: AstrMessageEvent, first: str = "", second: str = "", third: str = ""):
        """分页查看本地历史战绩。"""
        async for result in self.query.run(event, "历史战绩", [v for v in [first, second, third] if v]):
            yield result

    @filter.command("星趴手牌")
    async def player_hands(self, event: AstrMessageEvent, first: str = ""):
        """查看合作观战公开手牌。"""
        async for result in self.query.run(event, "手牌", [v for v in [first] if v]):
            yield result

    @filter.command("星趴评分")
    async def player_scores(self, event: AstrMessageEvent, first: str = "", second: str = ""):
        """查询当前或指定单局评分。"""
        async for result in self.query.run(event, "评分", [v for v in [first, second] if v]):
            yield result

    @filter.command("星趴登录", alias={'星趴其他端登录'})
    async def user_login(self, event: AstrMessageEvent, first: str = ""):
        """私聊授权游戏账户。"""
        async for result in self.query.run(event, "登录", [v for v in [first] if v]):
            yield result

    @filter.command("星趴Bot登录", alias={'星趴bot登录'})
    async def query_bot_login(self, event: AstrMessageEvent, first: str = ""):
        """管理员私聊授权后台查询账号。"""
        async for result in self.query.run(event, "Bot登录", [v for v in [first] if v]):
            yield result

    @filter.command("星趴小镇")
    async def play_town(self, event: AstrMessageEvent, first: str = ""):
        """在已授权账号执行小镇操作。"""
        async for result in self.query.run(event, "小镇", [v for v in [first] if v]):
            yield result

    @filter.command("星趴场次")
    async def player_fights(self, event: AstrMessageEvent):
        """私聊查询已授权账号角色场次。"""
        async for result in self.query.run(event, "场次", [v for v in [] if v]):
            yield result

    @filter.command("星趴排行")
    async def group_ranking(self, event: AstrMessageEvent, first: str = ""):
        """查询本群场次排行。"""
        async for result in self.query.run(event, "排行", [v for v in [first] if v]):
            yield result

    @filter.command("星趴总排行")
    async def bot_ranking(self, event: AstrMessageEvent, first: str = ""):
        """查询本机器人收录的场次排行。"""
        async for result in self.query.run(event, "总排行", [v for v in [first] if v]):
            yield result

    @filter.command("趴等车", alias={'星趴等车'})
    async def team_queue(self, event: AstrMessageEvent, first: str = ""):
        """四人拼车队列。"""
        async for result in self.query.run(event, "等车", [v for v in [first] if v]):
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


