"""Exercise structured report routing with synthetic game data and no live session."""
import asyncio
import importlib
from types import SimpleNamespace
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from PIL import Image

from test_cards import load_plugin
from test_query_commands import QQEvent, api_error, send

reports = importlib.import_module(Path(__file__).resolve().parents[1].name + ".reports")


@pytest.fixture
def plugin(monkeypatch, tmp_path):
    try:
        font = reports.find_font()
    except OSError:
        font = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
    portraits = importlib.import_module(reports.__package__ + ".member_avatars")
    monkeypatch.setattr(portraits, "download", AsyncMock(return_value=None))
    return load_plugin(monkeypatch, tmp_path, config={"font_path": font, "image_output": True})


def capture(event):
    sizes = []

    async def save(message):
        kind, path = message
        assert kind == "image"
        with Image.open(path) as im:
            sizes.append((im.format, im.size))
        event.sent.append(message)
    event.send = save
    return sizes


def test_image_guides_and_cleanup(plugin):
    event = QQEvent()
    sizes = capture(event)
    assert send(plugin.help, event) == ""
    assert send(plugin.detailed_help, event) == ""
    assert len(sizes) == 2
    assert sizes[0][0] == "PNG"
    assert sizes[1][1][1] > sizes[0][1][1]
    assert all(not Path(message[1]).exists() for message in event.sent)


def test_rejected_help_image_uses_text(plugin):
    event = QQEvent()
    event.send = AsyncMock(side_effect=ValueError("failed"))
    text = send(plugin.help, event)
    assert "最近结束的一局" in text and "/星趴评分 1" in text and "进行中的合作对局" in text
    assert "/星趴详细帮助" in text and "/星趴排行" in text and "/星趴总排行" in text
    assert not list((plugin.query.data_dir / "renders").glob("*.png"))


def test_match_grid_and_archive(plugin):
    uid = "1234567"
    query = plugin.query
    query.store.bind("qq:12345678", uid)
    query.display = AsyncMock(return_value={"name": "长名字"*22, "lv": 29, "isOnline": False,
        "record": [{"replayId": 987610 + i, "mapType": 2, "players": [
            {"playerId": uid, "name": "查询本人", "heroId": 122, "playerLevel": 29,
             "heroStar": 3, "isWin": i % 2 == 0}]} for i in range(10)]})
    event = QQEvent()
    sizes = capture(event)
    assert send(plugin.player_matches, event) == ""
    total, records = query.store.history(uid, 1)
    assert total == 10 and {r["rank"] for r in records} == {"胜利", "失败"}
    assert records[0]["players"][0]["stars"] == 3
    assert str(records[0]["players"][0]["uid"]) == uid
    assert send(plugin.player_history, event) == ""
    assert len(sizes) == 2 and sizes[0] == sizes[1]


def test_counts_and_podium_scope(plugin):
    query = plugin.query
    store = query.store
    for n in range(6):
        actor, uid = f"qq:{12345678+n}", str(1234567+n)
        store.verify(actor, uid)
        store.touch(actor, "test-qq:group-a" if n < 5 else "test-qq:group-b")
        store.save_counts(actor, uid, f"玩家{n}", {"122": n, "": n})
    assert [row[2] for row in store.podiums("test-qq:group-a")["122"]] == [4, 3, 2]
    assert [row[2] for row in store.podiums("")["122"]] == [5, 4, 3]
    event = QQEvent()
    sizes = capture(event)
    assert send(plugin.group_ranking, event) == ""
    assert len(sizes) == 1
    query.api.login = AsyncMock(return_value={"account": {"playerId": 1234567, "nick": "玩家"},
        "player": {"roleCard": {str(n): {"fightCount": n, "lv": 5} for n in range(101, 130)}}})
    event = QQEvent(group="")
    sizes = capture(event)
    assert send(plugin.player_fights, event) == ""
    assert len(sizes) == 1
    assert event.stopped
    query.api.login.assert_awaited_once_with("qq:12345678")


def test_counts_gateway_failure_and_recovery(plugin):
    q = plugin.query
    actor, uid = "qq:12345678", "1234567"
    q.store.verify(actor, uid)
    q.store.save_counts(actor, uid, "玩家", {"122": 7, "": 7})
    q.api.login = AsyncMock(side_effect=[api_error(502), {
        "account": {"playerId": uid, "nick": "玩家", "regTime": 1704067200},
        "player": {"roleCard": {"122": {"fightCount": 11, "lv": 6}}},
    }, api_error(503)])
    event = QQEvent()
    sizes = capture(event)
    assert send(plugin.player_fights, event) == ""
    assert len(sizes) == 1 and event.stopped and not Path(event.sent[0][1]).exists()
    live = asyncio.run(q.counts(QQEvent(), []))
    assert "非实时" not in live.title and "注册时间" in live.footnote
    cached = asyncio.run(q.counts(QQEvent(), []))
    assert "非实时" in cached.title and "503" in cached.footnote
    assert cached.items[0][2] == 11


def test_guild_and_friends_are_scoped(plugin):
    plugin.config["image_output"] = False
    api = plugin.query.api
    api.query = AsyncMock(return_value={"guilds": [{"guildId": 17, "name": "示例公会"}]})
    assert "示例公会" in send(plugin.guild_search, QQEvent(), "示例", "2")
    api.query.assert_awaited_with(plugin.query.bot_id, "SearchGuildC2S", name="示例", page=2)
    assert "ID 17" in send(plugin.guild_search, QQEvent(), "17")
    assert "私聊" in send(plugin.my_guild, QQEvent())
    assert "私聊" in send(plugin.friends, QQEvent())
    owner = QQEvent(group="")
    assert "登录" in send(plugin.my_guild, owner)
    plugin.query.store.verify("qq:12345678", "1234567")
    api.session_request = AsyncMock(return_value={"guild": {"name": "我的公会"}})
    assert "我的公会" in send(plugin.my_guild, owner)
    api.session_request.assert_awaited_once_with("qq:12345678", "/game-api/exec/GetGuildInfoC2S")
    api.friends = AsyncMock(return_value={"friends": []})
    assert "暂无好友" in send(plugin.friends, owner, "2")
    api.friends.assert_awaited_once_with("qq:12345678", 2)


@pytest.mark.parametrize("ratings", [(4.14, 14.62), (None, None)])
def test_scores_use_avatar_report_and_cleanup(plugin, ratings):
    event = QQEvent()
    sizes = capture(event)
    plugin.query.api.record = AsyncMock(return_value={"recordData": [
        {"playerId": str(10001+i), "heroId": 108+i, "name": "很长的昵称" * 8,
         "rating": rating, "gold": 49, "lv": 3, "playerLevel": 29}
        for i, rating in enumerate(ratings)
    ]})
    assert send(plugin.player_scores, event, "10001", "9") == ""
    assert sizes == [("PNG", (1080, 808))]
    assert not Path(event.sent[0][1]).exists()


def test_group_friends_single_image(plugin):
    event = QQEvent()
    sizes = capture(event)
    query = plugin.query
    query.store.verify("qq:12345678", "1234567")
    rows = [{"playerInfo": {"playerId": i, "nick": f"好友{i}", "isOnline": True}}
            for i in range(10001, 10024)]
    query.api.friends = AsyncMock(side_effect=[
        {"friends": rows[:15]}, {"friends": rows[14:], "hasMore": False},
    ])
    assert send(plugin.friends, event) == ""
    assert [call.args for call in query.api.friends.await_args_list] == [
        ("qq:12345678", 1), ("qq:12345678", 2)]
    assert len(sizes) == 1 and sizes[0][1] == (1280, 230 + 64 + 6 * (94 + 29 + 16) + 14 + 94)
    assert not Path(event.sent[0][1]).exists()
    assert "私聊" in send(plugin.watch_players, event, "好友")


def test_group_weekly_image(plugin):
    event = QQEvent()
    store = plugin.query.store
    store.bind("qq:12345678", "10001", "test-qq:group-a")
    store.match_save("10001", [{"time": int(reports.now_cst().timestamp()), "replay": "123",
                                "rank": "胜利", "hero_id": 101, "owner": "长昵称" * 12}])
    sizes = capture(event)
    assert send(plugin.group_report, event) == ""
    assert sizes == [("PNG", (1800, 1680))]
    assert not Path(event.sent[0][1]).exists()


def test_member_portraits_follow_scope_and_never_use_game_uid(plugin):
    api = importlib.import_module(reports.__package__ + ".member_avatars")
    q = plugin.query
    event = QQEvent(group="98765")
    event.bot = SimpleNamespace(call_action=AsyncMock(return_value=[
        {"user_id": 12345678, "card": "测试名片"}, {"user_id": 87654321, "card": "其他人"},
        {"user_id": 12345678, "card": "其他群名片", "group_id": 45678}]))
    for actor, group in [("qq:12345678", "98765"), ("qq:87654321", "54321")]:
        q.store.verify(actor, "10001")
        q.store.touch(actor, "test-qq:" + group)
        q.store.save_counts(actor, "10001", "星星", {"122": 17, "101": 8, "": 25})
    color = (33, 99, 177)
    api.download.return_value = Image.new("RGB", (100, 100), color)

    async def run():
        report = await q.leaderboard(event, ["122"])
        await q.member_avatars.populate(report, event, q.store)
        assert report.cards == {"10001": "测试名片"}
        assert report.role == "122" and report.items == [("10001", "星星", 17)]
        font = plugin.config["font_path"]
        assert reports.draw_ranking(font, report).image.getpixel((146, 272)) == color
        podium = await q.leaderboard(event, [])
        await q.member_avatars.populate(podium, event, q.store)
        assert reports.draw_ranks(font, podium).image.getpixel((137, 331)) == color
        total = await q.total_board(event, [])
        await q.member_avatars.populate(total, event, q.store)
        assert not total.photos and not total.cards
        q.store.match_save("10001", [{"time": int(reports.now_cst().timestamp()),
            "replay": str(i), "rank": "已放弃", "hero_id": 122, "balance": 30} for i in range(3)])
        weekly = await q.group_report(event, [])
        await q.member_avatars.populate(weekly, event, q.store)
        image = reports.draw_weekly(font, weekly).image
        for point in ((206, 432), (1050, 432), (206, 1116), (1050, 1116)):
            assert image.getpixel(point) == color
        api.download.assert_awaited_once()
        assert "dst_uin=12345678&" in api.download.await_args.args[1]
        assert event.bot.call_action.await_count == 2
        q.store.touch("qq:87654321", "test-qq:98765")
        assert not q.store.member_actors(["10001"], "test-qq:98765", by_binding=True)

    asyncio.run(run())


def test_role_ranking_one_image_on_download_failure(plugin):
    api = importlib.import_module(reports.__package__ + ".member_avatars")
    api.download.side_effect = asyncio.TimeoutError()
    event = QQEvent()
    sizes = capture(event)
    for n in range(21):
        actor, uid = f"qq:{12345678+n}", str(10001+n)
        plugin.query.store.verify(actor, uid)
        plugin.query.store.touch(actor, "test-qq:group-a")
        plugin.query.store.save_counts(actor, uid, "玩家" * 30, {"122": 10000+n})
    assert send(plugin.group_ranking, event, "122") == ""
    assert sizes == [("PNG", (1040, 288+20*116))]
    assert api.download.await_count == 20
    assert not Path(event.sent[0][1]).exists()


def test_member_avatar_url_validation():
    api = importlib.import_module(reports.__package__ + ".member_avatars")
    assert api.avatar_url("10001") is None
    assert api.avatar_url("qq:12345/path") is None
    assert api.avatar_url("openid:123456-" + "A"*32) == "https://thirdqq.qlogo.cn/qqapp/123456/" + "A"*32 + "/100"


def test_uid_single_profile_image(plugin):
    q = plugin.query
    q.api.player = AsyncMock(return_value={"PlayerInfo": {"playerId": "1234567", "name": "示例",
                                                         "lv": 29, "isOnline": False}})
    q.api.display = AsyncMock(return_value={"showData": {"statistics": {
        "fightCount": 886, "winFightCount": 717, "roleCardCount": 38,
        "adornCount": 440, "likeCount": 1635, "favoriteHeroId": 122}}})
    event = QQEvent()
    sizes = capture(event)
    assert send(plugin.uid_command, event, "?1234567") == ""
    assert sizes == [("PNG", (960, 740))]
    report = asyncio.run(q.uid(event, ["?1234567"]))
    assert "离线" in report.subtitle and report.role == "122"
    assert [v for _, v in report.items[1:]] == ["886", "717", "80.93%", "38", "440", "1635"]


def test_uid_portrait_uses_bound_member_in_this_group(plugin):
    api = importlib.import_module(reports.__package__ + ".member_avatars")
    q = plugin.query
    q.api.player = AsyncMock(return_value={"PlayerInfo": {"playerId": "1234567", "name": "长昵称" * 10}})
    q.api.display = AsyncMock(return_value={"showData": {"favoriteHeroId": 122}})
    color = (21, 110, 185)
    api.download.return_value = Image.new("RGB", (100, 100), color)
    owner = QQEvent(group="98765")
    viewer = QQEvent("87654321", group="98765")
    private = QQEvent("87654321", group="")
    viewer.bot = SimpleNamespace(call_action=AsyncMock())
    q.store.bind("qq:99887766", "1234567", "test-qq:11111")

    async def profile(event, *args):
        report = await q.uid(event, list(args))
        await q.member_avatars.populate(report, event, q.store)
        return report

    async def run():
        assert not (await profile(viewer, "?1234567")).photos  # only bound elsewhere
        api.download.assert_not_awaited()
        for report in (await profile(owner, "1234567"), await profile(owner),
                       await profile(viewer, "?1234567")):
            image = reports.draw_profile(plugin.config["font_path"], report).image
            assert image.getpixel((103, 103)) == color
            assert report.role == "122" and image.getpixel((103, 268)) != color
        api.download.assert_awaited_once()
        assert "dst_uin=12345678&" in api.download.await_args.args[1]
        viewer.bot.call_action.assert_not_awaited()
        assert q.store.uid("qq:87654321") is None
        q.store.touch("qq:99887766", "test-qq:98765")
        assert not (await profile(viewer, "?1234567")).photos  # ambiguous binding
        assert not (await profile(private, "?1234567")).photos

    asyncio.run(run())


def test_uid_portrait_timeout_still_sends_image(plugin):
    api = importlib.import_module(reports.__package__ + ".member_avatars")
    api.download.side_effect = asyncio.TimeoutError()
    q = plugin.query
    q.api.player = AsyncMock(return_value={"PlayerInfo": {"playerId": "1234567", "name": "测试"}})
    q.api.display = AsyncMock(return_value={"showData": {"likeCount": 0}})
    event = QQEvent()
    sizes = capture(event)
    assert send(plugin.uid_command, event, "1234567") == ""
    api.download.assert_awaited_once()
    assert sizes == [("PNG", (960, 740))]


def test_waiting_cards_and_help(plugin):
    event = QQEvent()
    sizes = capture(event)
    assert send(plugin.team_queue, event) == ""
    assert send(plugin.team_queue, event, "列表") == ""
    assert send(plugin.team_queue, event, "退出") == ""
    assert send(plugin.queue_help, event) == ""
    assert len(sizes) == 4 and sizes[0][1][0] == 960
    assert all(not Path(message[1]).exists() for message in event.sent)


def test_waiting_settings_and_early_start(plugin):
    q = plugin.query
    a, b = QQEvent(), QQEvent("87654321")
    plugin.config["image_output"] = False
    assert "私聊" not in send(plugin.queue_help, a)
    assert "群里" in send(plugin.team_queue, QQEvent(group=""))
    assert "仅群主" in send(plugin.team_queue, b, "广播", "10")
    a.admin = True
    assert "180" in send(plugin.team_queue, a, "广播", "181")
    assert "10" in send(plugin.team_queue, a, "清理", "9")
    assert "设置已保存" in send(plugin.team_queue, a, "清理", "0")
    assert "每 10 分钟" in send(plugin.team_queue, a, "广播", "10")
    assert q.store.queue_times("test-qq:group-a") == (0, 10)
    assert q.store.queue_times("test-qq:group-b") == (90, 0)
    assert "加入成功" in send(plugin.team_queue, a)
    assert "已在队中" in send(plugin.team_queue, a)
    assert "2/4" in send(plugin.team_queue, b)
    assert "仅队首" in send(plugin.team_queue, b, "发车")
    assert "已发车" in send(plugin.team_queue, a, "发车")
    assert "0/4" in send(plugin.team_queue, b, "列表")
    send(plugin.team_queue, b)
    send(plugin.group_settings, a, "关闭", "等车")
    assert "已关闭" in send(plugin.queue_help, b)
    assert not q.waitlist.rooms


def test_waiting_enrichment_and_broadcast(plugin, monkeypatch):
    import sys
    from unittest.mock import Mock
    q = plugin.query
    event = QQEvent()
    q.store.bind(q.actor(event), "1234567", "test-qq:group-a")
    monkeypatch.setattr(type(q.api), "configured", True)
    q.api.player = AsyncMock(return_value={"PlayerInfo": {
        "playerId": "1234567", "isOnline": False, "name": "测试", "lv": 34}})
    q.api.display = AsyncMock(return_value={"showData": {"statistics": {"fightCount": 100, "winFightCount": 97}}})
    chain = Mock()
    monkeypatch.setattr(sys.modules["astrbot.api.event"], "MessageChain", lambda: chain, raising=False)
    q.waitlist.send = AsyncMock()
    channel = "test-qq:group-a"

    async def run():
        report = await q.waiting(event, [])
        assert report.items[0][3:] == ["离线", "测试  Lv.34", "97%"]
        room = q.waitlist.rooms[channel]
        await q.waitlist.broadcast(channel, "mock-origin", room, 90, 10)
        q.waitlist.send.assert_awaited_once_with("mock-origin", chain.file_image.return_value)
        assert not Path(chain.file_image.call_args.args[0]).exists()
        q.api.display.side_effect = asyncio.TimeoutError()
        report = await q.waiting(event, ["列表"])
        assert report.items[0][-1] == "—"
        actor = q.actor(event)
        joined, stamp, name = room[actor]
        room[actor] = (joined-5401, stamp, name)
        assert not (await q.waiting(event, ["列表"])).items
        await q.waitlist.close()
        assert not q.waitlist.tasks

    asyncio.run(run())


def test_waiting_timer_stops_at_expiry(plugin, monkeypatch):
    module = importlib.import_module(reports.__package__ + ".waiting")
    queue = plugin.query.waitlist
    queue.rooms["room"] = {"member": (0, "08:00", "队员")}
    queue.send = AsyncMock()
    queue.broadcast = AsyncMock()
    clock = [0]

    async def tick(seconds):
        assert seconds == 600
        clock[0] += seconds
        assert clock[0] <= 1200

    monkeypatch.setattr(module, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(module, "asyncio", SimpleNamespace(sleep=tick))
    asyncio.run(queue.timer("room", "origin", 20, 10))
    queue.broadcast.assert_awaited_once()
    assert queue.broadcast.await_args.args[:2] == ("room", "origin")
    assert not queue.rooms
