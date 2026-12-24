"""Exercise command entry points with documented response envelopes."""
import asyncio
import sys
from types import SimpleNamespace
from pathlib import Path
from unittest.mock import AsyncMock

from test_cards import Event, collect, load_plugin

import pytest


class QQEvent(Event):
    def __init__(self, sender="12345678", group="group-a", mentions=(), platform="aiocqhttp"):
        super().__init__()
        self.sender, self.group, self.platform = sender, group, platform
        self.message_obj = SimpleNamespace(raw_message={"sender": {"role": "member"}})
        self.messages = [SimpleNamespace(type="At", qq=sender_id) for sender_id in mentions]
        self.admin = False

    def get_group_id(self):
        return self.group

    def get_platform_id(self):
        return "test-qq"

    def get_platform_name(self):
        return self.platform

    def get_sender_id(self):
        return self.sender

    def get_sender_name(self):
        return "群友 " + self.sender

    def get_self_id(self):
        return "22222222"

    def get_messages(self):
        return self.messages

    def is_private_chat(self):
        return not bool(self.group)

    def is_admin(self):
        return self.admin


@pytest.fixture
def plugin(monkeypatch, tmp_path):
    p = load_plugin(monkeypatch, tmp_path)
    p.config["image_output"] = False
    return p


def send(handler, event, *args):
    start = len(event.sent)
    yielded = asyncio.run(collect(handler(event, *args)))
    return "\n".join(result[1] for result in [*event.sent[start:], *yielded] if result[0] == "text")


def player(uid="1234567", **kwargs):
    return {"PlayerInfo": {"playerId": uid, "name": "示例玩家", "lv": 17, **kwargs}}


def test_uid_query_does_not_bind_and_mention_checks_target(plugin):
    plugin.query.api.player = AsyncMock(return_value=player(registerTime="1704067200"))
    plugin.query.api.display = AsyncMock(return_value={
        "showData": {"player_id": "1234567", "statistics": {"fightCount": 20, "winFightCount": 15}}
    })
    owner = QQEvent()
    card = send(plugin.uid_command, owner, "?1234567")
    assert "示例玩家" in card and "75.00%" in card
    plugin.query.api.display.assert_awaited_once_with(plugin.query.bot_id, "1234567")
    plugin.query.api.display.reset_mock()
    assert plugin.query.store.uid("qq:12345678") is None
    assert "已保存" in send(plugin.uid_command, owner, "1234567")
    plugin.query.api.display.reset_mock()
    other = QQEvent("98765432", mentions=["22222222", "12345678"])
    assert "75.0%" in send(plugin.player_data, other)
    plugin.query.api.display.assert_awaited_once_with(plugin.query.bot_id, "1234567")
    assert "只能指定一名" in send(plugin.player_data, QQEvent(mentions=["98765432", "12345678"]))


def test_confirm_login_town_and_rank_are_scoped_to_requester(plugin):
    owner = QQEvent(group="")
    other = QQEvent(sender="98765432", group="")
    api = plugin.query.api
    api.login_url = AsyncMock(return_value="https://example.invalid/?token=demo")
    api.login = AsyncMock(return_value={
        "account": {"playerId": "1234567", "nick": "小镇玩家"},
        "player": {"roleCard": {"122": {"defId": 122, "fightCount": 8}}},
    })
    api.town = AsyncMock(return_value={"completed": 2, "score": 80})
    assert "请在私聊" in send(plugin.query_bot_login, QQEvent())
    assert "完成后发送" in send(plugin.user_login, owner)
    assert len(owner.sent) == 1 and not Path(owner.sent[0][1]).exists()
    assert api.login_url.return_value in owner.sent[0].caption
    assert "先获取" in send(plugin.user_login, other, "确认")
    assert "登录已确认" in send(plugin.user_login, owner, "确认")
    assert "确认" in send(plugin.play_town, owner, "2")
    api.town.assert_not_awaited()
    assert "先私聊" in send(plugin.play_town, other, "确认")
    assert "已完成 2 次" in send(plugin.play_town, owner, "确认")
    assert "没有待确认" in send(plugin.play_town, owner, "确认")
    api.town.assert_awaited_once_with("qq:12345678", 2)
    assert "梅加斯" in send(plugin.player_fights, owner)
    assert "8 场" in send(plugin.bot_ranking, owner, "梅加斯")
    assert "解除" in send(plugin.user_login, owner, "退出")
    assert "先私聊" in send(plugin.player_fights, owner)


def test_recent_records_archive_across_refresh_and_paginate(plugin):
    owner = QQEvent()
    store = plugin.query.store
    store.bind("qq:12345678", "1234567")
    batches = []
    for start in (1, 2):
        batches.append({"showData": {"player_id": "1234567", "record": [
            {"replayId": str(9100000000000000 + i), "time": 1700000000 + i, "heroId": 122,
             "mapType": 2, "index": n} for n, i in enumerate(range(start + 9, start - 1, -1))
        ]}})
    plugin.query.api.display = AsyncMock(side_effect=[*batches, batches[-1]])
    assert "最近 10 局" in send(plugin.player_matches, owner)
    assert "最近 10 局" in send(plugin.player_matches, owner)
    assert "已归档 11 局" in send(plugin.player_history, owner, "页", "2")
    assert "9100000000000001" in send(plugin.player_history, owner, "2")
    plugin.query.api.record = AsyncMock(return_value={"recordData": {
        "playerId": "1234567", "name": "示例玩家", "heroId": 122, "gold": 101, "mapType": 2
    }})
    single = send(plugin.player_matches, owner, "0")
    assert "9100000000000011" in single and "星币 101" in single
    plugin.query.api.record.assert_awaited_once_with(plugin.query.bot_id, "1234567", 0)


def test_hands_only_show_public_running_coop_and_preserve_missing_cards(plugin):
    plugin.query.store.bind("qq:12345678", "1234567")
    plugin.query.api.player = AsyncMock(return_value=player(roomId="1000001", roomServerId=203))
    room = {
        "id": "1000001", "mapType": 2, "state": "running", "players": [
            {"nick": "A", "slot": 1, "hero": {"hero_id": 122, "cards": [{"cardId": 10003}, {"cardId": 10003}]}},
            {"nick": "B", "slot": 2, "hero": {}},
            {"nick": "C", "slot": 3, "hero": {"cards": []}},
            {"nick": "D", "slot": 4, "hero": {"cards": [{"cardId": 10004}]}},
        ]
    }
    plugin.query.api.room = AsyncMock(return_value={"room": room})
    plugin.query.api.request = AsyncMock(return_value={"data": {"STRCard": {"10003": "示例牌"}}})
    answer = send(plugin.player_hands, QQEvent())
    assert "示例牌 ×2" in answer and "梅加斯" in answer
    assert "手牌未公开" in answer and "空手牌" in answer
    plugin.query.api.room.assert_awaited_once_with(plugin.query.bot_id, 1000001, 203)
    room["mapType"] = 1
    assert "未确认" in send(plugin.player_hands, QQEvent())
    room["mapType"] = 2
    room["state"] = "finish"
    assert "没有进行中的对局" in send(plugin.player_hands, QQEvent())


def test_queue_shortcuts_share_state_permissions_and_switch(plugin):
    leader, other = QQEvent(), QQEvent("87654321")
    send(plugin.team_queue, leader)
    send(plugin.team_queue, other)
    assert "仅队首" in send(plugin.queue_depart, other)
    assert "已退出" in send(plugin.queue_leave, other)
    assert "1/4" in send(plugin.team_queue, leader, "列表")
    assert "已发车" in send(plugin.queue_depart, leader)
    assert "0/4" in send(plugin.team_queue, other, "列表")
    leader.admin = True
    send(plugin.group_settings, leader, "关闭", "等车")
    for command in (plugin.queue_leave, plugin.queue_depart):
        assert "已在本群关闭" in send(command, other)


def test_four_unique_players_dispatch_once_and_owner_controls_group(plugin):
    events = [QQEvent(str(10000000 + i)) for i in range(4)]
    assert "1/4" in send(plugin.team_queue, events[0])
    assert "1/4" in send(plugin.team_queue, events[0])
    assert "2/4" in send(plugin.team_queue, events[1])
    assert "3/4" in send(plugin.team_queue, events[2])
    assert "发车" in send(plugin.team_queue, events[3])
    assert "0/4" in send(plugin.team_queue, events[0], "列表")
    assert "仅群主" in send(plugin.group_settings, events[0], "关闭", "等车")
    events[0].message_obj.raw_message["sender"]["role"] = "owner"
    assert "已关闭" in send(plugin.group_settings, events[0], "关闭", "等车")
    assert "已在本群关闭" in send(plugin.team_queue, events[1])
    assert "1/4" in send(plugin.team_queue, QQEvent(group="group-b"))


def test_official_qq_login_identity_and_help_prefill(plugin):
    openid = "0123456789ABCDEF0123456789ABCDEF"
    event = QQEvent(openid, platform="qq_official")
    plugin.config.update({"qq_official_app_id": "1234567890", "qq_help_buttons": True})
    assert plugin.query.actor(event) == "openid:1234567890-" + openid
    event.message_obj.raw_message = SimpleNamespace(id="message-1", group_openid="g-1")
    send_mock = AsyncMock(return_value={"id": "sent"})
    event.bot = SimpleNamespace(api=SimpleNamespace(post_group_message=send_mock))
    assert send(plugin.help, event) == ""
    rows = send_mock.call_args.kwargs["keyboard"]["content"]["rows"]
    first = rows[0]["buttons"][0]
    commands = [b["action"]["data"].strip() for row in rows[:2] for b in row["buttons"]]
    assert commands == ["/星趴随机", "/UID", "/星趴战绩", "/星趴手牌", "/趴等车", "/星趴排行"]
    assert first["action"]["type"] == 2 and first["action"]["enter"] is False
    send_mock.side_effect = RuntimeError("feature unavailable")
    help_text = send(plugin.help, event)
    assert "星趴详细帮助" in help_text
    assert all(command in line for command, line in zip(commands, help_text.splitlines()[1:7], strict=True))


def test_combined_text_assets_reused_by_records_and_hands(plugin):
    query = plugin.query
    query.api.request = AsyncMock(return_value={"data": {
        "STRMap": {"89001": {"zh_CN": "测试新图"}, "89002": {"name": "次选名"}},
        "STRCard": {"102": {"text": "测试卡牌"}},
    }})
    query.display = AsyncMock(return_value={"record": [
        {"mapId": 89001, "replayId": 123}, {"mapId": 89002, "mapName": "局内名", "replayId": 124}
    ]})
    before = query.catalog.draw_maps("all")
    records = asyncio.run(query.sync_matches("1234567"))
    assert [item["map"] for item in records] == ["测试新图", "局内名"]
    assert asyncio.run(query.card_labels()) == {"102": "测试卡牌"}
    query.api.request.assert_awaited_once_with("/text-asset/STRCard,STRMap", timeout=5)
    assert query.catalog.draw_maps("all") == before


@pytest.mark.parametrize("data", [None, [], {"STRMap": {"82007": []}}, {"STRCard": None}])
def test_bad_assets_keep_local_names(plugin, data):
    query = plugin.query
    query.api.request = AsyncMock(return_value={"data": data})
    query.display = AsyncMock(return_value={"record": [{"mapId": 82007, "replayId": 123}]})
    assert asyncio.run(query.sync_matches("1234567"))[0]["map"] == "星趴·梦想号"
    assert asyncio.run(query.card_labels()) == {}
    query.api.request.assert_awaited_once()
@pytest.mark.parametrize("handler,args", [
    ("player_fights", ()), ("friends", ()), ("my_guild", ()), ("play_town", ("2",)),
    ("watch_players", ("好友",)),
])
def test_guest_gets_login_instructions_before_api(plugin, handler, args):
    plugin.query.api.request = AsyncMock()
    event = QQEvent()
    result = send(getattr(plugin, handler), event, *args)
    assert "/星趴登录" in result and "/星趴登录 确认" in result
    plugin.query.api.request.assert_not_awaited()
    assert len(event.sent) == (1 if handler == "player_fights" else 0)


def test_group_login_limited_to_same_sender_and_group(plugin):
    api = plugin.query.api
    api.login_url = AsyncMock(return_value="https://example.invalid/login?token=demo")
    api.login = AsyncMock(return_value={"account": {"playerId": 1234567, "nick": "玩家"},
                                       "player": {"roleCard": {"122": {"fightCount": 12}}}})
    owner = QQEvent()
    assert "本人授权" in send(plugin.user_login, owner)
    assert "原会话" in send(plugin.player_fights, owner)
    for other in [QQEvent(sender="98765432"), QQEvent(group="other"), QQEvent(group="")]:
        assert "原会话" in send(plugin.user_login, other, "确认")
    # An existing session before the QR is sent must not be accepted automatically.
    api.login.assert_awaited_once_with("qq:12345678")
    assert not plugin.query.store.verified_uid("qq:12345678")
    api.login.reset_mock()
    assert "登录已确认" in send(plugin.user_login, owner, "确认")
    api.login.assert_awaited_once_with("qq:12345678")
    assert "12 场" in send(plugin.player_fights, owner)
    assert "12 场" in send(plugin.group_ranking, owner, "全角色")
    assert "请先获取" in send(plugin.user_login, owner, "确认")


def test_group_login_disabled_and_uid_mismatch(plugin):
    owner = QQEvent()
    api = plugin.query.api
    api.login_url = AsyncMock(return_value="https://example.invalid/login")
    plugin.config["group_login"] = False
    assert "私聊" in send(plugin.user_login, owner)
    api.login_url.assert_not_awaited()
    plugin.config["group_login"] = True
    plugin.query.store.bind("qq:12345678", "1234567")
    api.login = AsyncMock(return_value={"account": {"playerId": 8888888}, "player": {}})
    send(plugin.user_login, owner)
    assert "未更改绑定" in send(plugin.user_login, owner, "确认")
    assert plugin.query.store.uid("qq:12345678") == "1234567"
    assert plugin.query.store.verified_uid("qq:12345678") is None


def test_summary_only_matches_fetch_details_cache_and_keep_source_indices(plugin):
    query = plugin.query
    uid = "1234567"
    query.store.bind("qq:12345678", uid)
    query.display = AsyncMock(return_value={"record": [
        {"time": 1700000000 + i, "heroId": 122, "mapType": 2, "replayId": 8100 + i}
        for i in range(10)]})

    async def record(bot, target, index):
        assert target == uid
        return {"recordData": {"replayId": str(8100 + index), "playerId": uid,
                "data": [{"playerId": 77777, "name": "队友", "heroId": 101},
                         {"playerId": uid, "name": "本人", "heroId": 122, "isWin": str(index % 2)}]}}

    query.api.record = AsyncMock(side_effect=record)
    first = asyncio.run(query.matches(QQEvent(), []))
    assert [row[0] for row in first.items] == list(reversed(range(10)))
    for idx, row, target in first.items:
        assert target == uid and len(row["players"]) == 2
        assert row["rank"] == ("胜利" if idx % 2 else "失败")
        assert row["replay"] == str(8100 + idx)
    asyncio.run(query.sync_matches(uid))
    second = asyncio.run(query.matches(QQEvent(), []))
    assert query.api.record.await_count == 10
    assert second.items == first.items


def test_mismatched_details_are_not_attached_and_no_background_fanout(plugin):
    query = plugin.query
    query.display = AsyncMock(return_value={"record": [{"replayId": "1000", "mapType": 2}]})
    query.api.record = AsyncMock(return_value={"record": {"replayId": 2000, "win": True}})
    asyncio.run(query.sync_matches("1234567"))
    query.api.record.assert_not_awaited()
    row = asyncio.run(query.sync_matches("1234567", enrich=True))[0]
    assert row["rank"] == "结果未返回" and not row["players"]


def test_level_zero_does_not_override_role_specific_level(plugin):
    query = plugin.query
    query.store.verify("qq:12345678", "1234567")
    query.api.login = AsyncMock(return_value={"account": {"playerId": 1234567}, "player": {"roleCard": {
        "302": {"level": 0, "lv": 6, "fightCount": 149},
        "303": {"level": 0, "heroLevel": 5, "fightCount": 3},
        "101": {"level": 0, "fightCount": 0},
        "102": {"level": 5, "fightCount": 1},
        "103": {"fightCount": 2},
        "307": {"level": 0, "fightCount": 9},
    }}})
    report = asyncio.run(query.counts(QQEvent(), []))
    levels = {key: lv for key, _, _, lv, _, _ in report.items}
    assert levels == {"302": 6, "303": 5, "101": 0, "102": 5, "103": None, "307": None}
    assert any("等级待确认" in value for _, value in report.fallback)


def test_diagnostic_pve_levels_take_priority(plugin):
    query = plugin.query
    query.store.verify("qq:12345678", "1234567")
    query.api.login = AsyncMock(return_value={"account": {"playerId": 1234567}, "player": {"roleCard": [
        {"defId": 302, "isBreakThrough": True, "lv": 0, "fightCount": 149, "pveStrengthen": {"level": 6, "talent": [1]}},
        {"defId": 101, "isBreakThrough": False, "lv": 6, "fightCount": 0, "pveStrengthen": {"level": 6}},
        {"defId": 102, "lv": 6, "fightCount": 5, "pveStrengthen": {"level": 0}},
        {"defId": 103, "lv": 6, "fightCount": 9, "pveStrengthen": {"level": "4"}},
    ]}})
    report = asyncio.run(query.counts(QQEvent(), []))
    assert {r[0]: r[3] for r in report.items} == {"302": 6, "101": 6, "102": 0, "103": 4}
    assert report.fallback[0][1] == "149 场 · Lv.6★"
    assert report.fallback[-1][1] == "0 场 · Lv.6"
    assert sum(row[-1] for row in report.items) == 1


@pytest.mark.parametrize("mode,rank,gave_up,explicit,expected", [
    (4, 1, False, None, "胜利"),
    (4, 1, True, None, "已放弃"),
    (4, 1, False, False, "失败"),
    (4, 2, False, None, "失败"),
    (4, 2, False, True, "胜利"),
    (4, 2, True, None, "已放弃"),
    (4, 3, False, None, "结算码 3"),
    (1, 2, False, None, "第 2 名"),
    (1, 1, False, None, "第 1 名"),
])
def test_diagnostic_record_data_array(plugin, mode, rank, gave_up, explicit, expected):
    q = plugin.query
    q.store.bind("qq:12345678", "1234567")
    summary = {"time": "1797175000", "rank": rank, "heroId": 122, "index": 7,
               "mapType": mode, "replayId": "80111222", "version": "test"}
    q.display = AsyncMock(return_value={"record": [summary]})
    own = {"playerId": "1234567", "lv": 3, "gold": 10, "heroId": 122, "slot": 2,
           "rank": rank, "mapType": mode, "isGiveUp": gave_up, "playerLevel": 16}
    if explicit is not None:
        own["isWin"] = explicit
    q.api.record = AsyncMock(return_value={"recordData": [dict(own, playerId="88888", isGiveUp=True), own]})
    for _ in range(2):
        report = asyncio.run(q.matches(QQEvent(), []))
        idx, row, uid = report.items[0]
        assert idx == 7 and uid == "1234567" and row["rank"] == expected
        assert row["players"][1]["stars"] == 3 and row["players"][1]["level"] == 16
    q.api.record.assert_awaited_once_with(q.bot_id, "1234567", 7)


@pytest.mark.parametrize("role,flag,talents,expected", [
    (302, False, [30201], True),
    (129, True, [], False),
    (101, True, [10101], True),
    (115, True, [11501], True),
    (127, True, [], False),
    (302, False, ["30201"], True),
    (129, True, [0, False, None, "bad"], False),
    (129, True, None, False),
    (129, True, "[]", False),
])
def test_pve_potential_drives_frame_and_text(plugin, role, flag, talents, expected):
    query = plugin.query
    query.store.verify("qq:12345678", "1234567")
    card = {"defId": role, "lv": 0 if role == 302 else 6, "fightCount": 10,
            "isBreakThrough": flag, "pveStrengthen": {"level": 6, "exp": 0, "talent": talents}}
    query.api.login = AsyncMock(return_value={"account": {"playerId": 1234567},
                                              "player": {"roleCard": [card]}})
    report = asyncio.run(query.counts(QQEvent(), []))
    assert report.items[0][-1] is expected
    assert report.fallback[0][1] == ("10 场 · Lv.6★" if expected else "10 场 · Lv.6")


@pytest.mark.parametrize("online", [True, False])
def test_hand_snapshot_chinese_offline(plugin, online):
    q = plugin.query
    q.api.player = AsyncMock(return_value=player(roomId=123, roomServerId=2))
    hands = [[21005, 10006, 21003, 21003], [10004, 20005, 20005, 20011, 21003],
             [21012, 10002, 10002, 20002], [21002, 10014, 10006, 20010, 999999]]
    q.api.room = AsyncMock(return_value={"mapType": 4, "players": [
        {"hero": {"cards": hand}} for hand in hands]})
    if online:
        q.api.request = AsyncMock(return_value={"data": {
            "STRCard": {"21005": "21005", "21003": "STRCard_21003"},
            "STRItem": {"10006": "错误道具名"},
        }})
    else:
        q.api.request = AsyncMock(side_effect=api_error(503))
    result = send(plugin.player_hands, QQEvent(), "1234567")
    for name in ("岿然不动", "防御(特大)", "加急加快 ×2", "防御(大)", "遥控骰子 ×2",
                 "方向抉择", "对怪激光", "防御(中) ×2", "巧克力蛋糕", "你有我有",
                 "闪避反击", "路障", "未知卡牌"):
        assert name in result
    assert "卡牌 #" not in result and "999999" not in result


def api_error(code):
    from test_cards import cards
    from importlib import import_module
    return import_module(cards.__package__ + ".astral_api").ApiError("请求错误", code)


def test_score_latest_uses_time_not_index_or_room_and_retries_only_record(plugin):
    q = plugin.query
    q.store.bind("qq:12345678", "1234567")
    q.api.player = AsyncMock()
    q.api.room = AsyncMock()
    q.api.display = AsyncMock(return_value={"showData": {"player_id": "1234567", "record": [
        {"time": "1797100000000", "index": 9}, {"time": "1797200000", "index": 3},
        {"time": "1797150000", "index": 0}]}})
    q.api.record = AsyncMock(side_effect=[api_error(502), {"recordData": [
        {"nick": "A", "hero": {"achieve": {"totalDamage": 30}}},
        {"nick": "B", "hero": {"stats": {"totalDamage": 70}}},
    ]}])
    result = send(plugin.player_scores, QQEvent())
    assert "最近一局" in result and "战绩编号 3" in result
    assert "贡献评分 30.0" in result and "贡献评分 70.0" in result
    q.api.display.assert_awaited_once_with(q.bot_id, "1234567")
    assert [c.args for c in q.api.record.await_args_list] == [(q.bot_id, "1234567", 3)] * 2
    q.api.player.assert_not_awaited()
    q.api.room.assert_not_awaited()


@pytest.mark.parametrize("code,attempts", [(503, 2), (429, 1), (401, 1)])
def test_score_failure_no_room_substitution(plugin, code, attempts):
    q = plugin.query
    q.api.display = AsyncMock(side_effect=api_error(code))
    q.api.record = AsyncMock()
    q.api.player = AsyncMock()
    result = send(plugin.player_scores, QQEvent(), "1234567")
    assert q.api.display.await_count == attempts
    q.api.record.assert_not_awaited()
    q.api.player.assert_not_awaited()
    if attempts == 2:
        assert "近期战绩" in result and "503" in result and "星趴评分 序号" in result
    else:
        assert "请求错误" in result


@pytest.mark.parametrize("records,expected", [
    ([], "暂无已结束"),
    ([{"time": 1}, {"time": 1}], "时间缺失或并列"),
    ([{"time": 1}, {}], "时间缺失或并列"),
])
def test_latest_score_no_guess(plugin, records, expected):
    q = plugin.query
    q.api.display = AsyncMock(return_value={"record": records})
    q.api.record = AsyncMock()
    assert expected in send(plugin.player_scores, QQEvent(), "1234567")
    q.api.record.assert_not_awaited()


def test_latest_score_rejects_changed_replay_and_respects_mention(plugin):
    q = plugin.query
    q.store.bind("qq:98765432", "1234567")
    q.api.display = AsyncMock(return_value={"record": [{"index": 0, "replayId": "111"}]})
    q.api.record = AsyncMock(return_value={"replayId": "222", "players": [{"name": "A", "rating": 7}]})
    assert "战绩已更新" in send(plugin.player_scores, QQEvent(mentions=["98765432"]))
    q.api.record.assert_awaited_once_with(q.bot_id, "1234567", 0)


def test_default_score_diagnostic_uses_latest(plugin):
    q = plugin.query
    q.store.bind("qq:12345678", "1234567")
    q.api.display = AsyncMock(return_value={"record": [{"time": 1}, {"time": 2}]})
    q.api.record = AsyncMock(return_value={"recordData": [{"playerId": "1234567"}]})
    assert "评分诊断" in send(plugin.player_scores, QQEvent(group=""), "诊断")
    q.api.record.assert_awaited_once_with(q.bot_id, "1234567", 1)


def test_score_by_index_direct_record(plugin):
    q = plugin.query
    q.store.bind("qq:12345678", "1234567")
    q.api.record = AsyncMock(return_value={"recordData": [{"playerId": "1234567", "rating": 0}]})
    q.api.display = AsyncMock()
    result = send(plugin.player_scores, QQEvent(), "0")
    assert "游戏返回评分 0" in result
    q.api.display.assert_not_awaited()
    q.api.record.assert_awaited_once_with(q.bot_id, "1234567", 0)


def test_record_without_metrics_shows_details_once(plugin):
    q = plugin.query
    q.store.bind("qq:12345678", "1234567")
    q.api.record = AsyncMock(return_value={"recordData": [
        {"playerId": str(1234567 + i), "nick": f"队员{i}", "heroId": 122,
         "lv": i, "playerLevel": 29, "gold": i * 10, "rank": 1, "mapType": 4}
        for i in range(4)
    ]})
    result = send(plugin.player_scores, QQEvent(), "9")
    assert "星趴对局明细" in result and result.count("本局暂无评分") == 1
    assert "贡献评分" not in result and "游戏返回评分" not in result
    assert "星级 0 / 星币 0 / 等级 29" in result and "星级 3 / 星币 30" in result
    assert result.count("梅加斯") == 4


def test_legacy_coop_defeat_in_archive(plugin):
    q = plugin.query
    row = {"rank": "结算码 2", "outcome_source": "coop_rank", "replay": "123", "time": 100}
    q.store.match_save("1234567", [row])
    assert q.store.history("1234567", 1)[1][0]["rank"] == "失败"
    assert q.store.saved_matches("1234567", [row])["123"]["rank"] == "失败"


def test_score_seven_metrics_decimal_rating_and_mvp(plugin):
    q = plugin.query
    q.api.record = AsyncMock(return_value={"recordData": {"data": [
        {"playerId": "10001", "heroId": 108, "rating": "6.07", "gold": 18, "lv": 2,
         "playerLevel": 29, "achieve": {"killCount": 0, "totalDie": 0, "totalDamage": 38,
         "totalInjured": 4, "treatmentScore": 26, "totalGold": 83, "pveTransferGold": 30}},
        {"playerId": "10002", "heroId": 109, "evaluationScore": 14.62},
    ]}, "achieve": {"10002": {"total_die": 1, "total_damage": 419}}})
    result = send(plugin.player_scores, QQEvent(), "10001", "9")
    assert "战绩编号 9" in result and "游戏返回评分 6.07" in result
    assert "星币 18" in result and "金币 83" in result
    assert "击杀 0 | 死亡 0 | 输出 38 | 承伤 4 | 治疗 26 | 金币 83 | 转账 30" in result
    assert "击杀 — | 死亡 1 | 输出 419" in result
    assert result.count("MVP") == 1 and "14.62 · MVP" in result


@pytest.mark.parametrize("rating", [None, False, "NaN", float("inf"), 4.14, 4.141])
def test_scores_do_not_mix_scales_or_pick_tied_mvp(plugin, rating):
    q = plugin.query
    q.api.record = AsyncMock(return_value={"recordData": [
        {"playerId": "10001", "rating": 4.14, "totalDamage": 12},
        {"playerId": "10002", "rating": rating, "totalDamage": 32, "gold": 20},
    ], "achieve": {"10002": {"playerId": "10001", "killCount": 77}}})
    result = send(plugin.player_scores, QQEvent(), "10001", "9")
    assert "4.14" in result and "贡献评分" not in result and "MVP" not in result
    assert "击杀 77" not in result and "金币 20" not in result
    if rating not in (4.14, 4.141):
        assert "游戏返回评分 —" in result


def test_hero_cond_fields_and_no_invented_gold(plugin):
    q = plugin.query
    q.api.record = AsyncMock(return_value={"recordData": [
        {"nick": "A", "hero": {"hero_id": 108, "gold": 18, "cond": {
            "kill_count": 0, "total_die": 0, "total_damage": 38, "total_injured": 4,
            "treatment_score": 26, "gold": 83, "transfer_gold": 30}}},
        {"nick": "B", "hero": {"hero_id": 109, "gold": 49, "cond": {"totalDamage": 62}}},
    ]})
    result = send(plugin.player_scores, QQEvent(), "1234567", "1")
    assert "贡献评分 62.00 / 100 · MVP" in result
    assert "击杀 0 | 死亡 0 | 输出 38 | 承伤 4 | 治疗 26 | 金币 83 | 转账 30" in result
    assert "金币 —" in result and "金币 49" not in result


def test_score_diagnostic_requires_private_bound_target(plugin):
    q = plugin.query
    q.api.record = AsyncMock()
    q.api.player = AsyncMock()
    assert "私聊" in send(plugin.player_scores, QQEvent(), "诊断", "9")
    private = QQEvent(group="")
    assert "绑定" in send(plugin.player_scores, private, "诊断", "9")
    q.store.bind("qq:12345678", "1234567")
    for arg in ("10", "-1", "9876543"):
        assert "仅检查自己的绑定" in send(plugin.player_scores, private, "诊断", arg)
    other = QQEvent(group="", mentions=["87654321"])
    assert "仅检查自己的绑定" in send(plugin.player_scores, other, "诊断")
    q.api.record.assert_not_awaited()
    q.api.player.assert_not_awaited()


def test_score_diagnostic_no_stats_then_unknown_path(plugin):
    q = plugin.query
    q.store.bind("qq:12345678", "1234567")
    row = {"playerId": "1234567", "name": "私密昵称", "gold": 26, "lv": 1, "playerLevel": 29}
    q.api.record = AsyncMock(return_value={"recordData": [row]})
    event = QQEvent(group="")
    result = send(plugin.player_scores, event, "诊断", "9")
    q.api.record.assert_awaited_once_with(q.bot_id, "1234567", 9)
    assert "未发现已知" in result and "金币 0/1" in result and "个人评分 0/1" in result
    row["SecretKey"] = {"1234567": {"totalDamage": 99182, "rating": "secret-value"}}
    result = send(plugin.player_scores, event, "诊断", "9")
    assert "发现候选字段" in result and "recordData[].*.*.totalDamage:int" in result
    for private in ("私密昵称", "1234567", "99182", "SecretKey", "secret-value"):
        assert private not in result
    row["playerId"] = "999999"
    assert "UID 不符" in send(plugin.player_scores, event, "诊断", "9")


def test_live_score_diagnostic_counts_zero_and_omits_values(plugin):
    q = plugin.query
    q.store.bind("qq:12345678", "1234567")
    q.api.player = AsyncMock(return_value=player(roomId=123, roomServerId=2))
    q.api.room = AsyncMock(return_value={"mapType": 4, "players": [
        {"nick": "私密昵称", "hero": {"cond": {"totalDie": 0, "totalDamage": 91234}}},
        {"nick": "其他队员", "rating": 7.65},
    ]})
    result = send(plugin.player_scores, QQEvent(group=""), "诊断", "实时")
    assert "个人评分 1/2" in result and "死亡 1/2" in result and "输出 1/2" in result
    assert "players[].hero.cond.totalDamage:int" in result
    assert all(value not in result for value in ("私密昵称", "91234", "7.65", "其他队员"))


@pytest.mark.parametrize("group", ["12345", ""])
@pytest.mark.parametrize("args", [[], ["链接"]])
def test_auto_login_recalls_own_entry(plugin, monkeypatch, group, args):
    query = plugin.query
    module = sys.modules[type(query).__module__]
    monkeypatch.setattr(module, "LOGIN_INTERVAL", 0.001)
    owner = QQEvent(group=group)
    owner.bot = SimpleNamespace(call_action=AsyncMock(return_value={"message_id": 42}))
    query.api.login_url = AsyncMock(return_value="https://example.invalid/?token=private")
    query.api.login = AsyncMock(side_effect=[
        module.ApiError("missing", 404), module.ApiError("missing", "404"),
        {"account": {"playerId": 1234567, "nick": "玩家"}, "player": {}},
    ])

    async def run():
        hint = await query.login(owner, args)
        assert "自动检测" in hint and "自动确认" in hint and "token" not in hint
        assert "如无反应" in hint and "/星趴登录 确认" in hint
        request = next(iter(query.pending.values()))
        await asyncio.wait_for(request.task, 2)
        assert not query.pending

    asyncio.run(run())
    assert query.store.verified_uid("qq:12345678") == "1234567"
    assert len(owner.sent) == 1 and "登录已确认" in owner.sent[0][1]
    sent, recalled = owner.bot.call_action.await_args_list
    assert sent.args == ("send_group_msg" if group else "send_private_msg",)
    assert sent.kwargs["group_id" if group else "user_id"] == int(group or owner.sender)
    parts = sent.kwargs["message"]
    assert [p["type"] for p in parts] == (["text"] if args else ["image", "text"])
    assert parts[-1]["data"]["text"].endswith(query.api.login_url.return_value)
    query.api.login_url.assert_awaited_once_with("qq:12345678")
    assert recalled.args == ("delete_msg",) and recalled.kwargs == {"message_id": 42}


def test_group_login_link_respects_switch_scope_and_manual_confirmation(plugin):
    q = plugin.query
    owner = QQEvent(group="12345")
    owner.bot = SimpleNamespace(call_action=AsyncMock(return_value={"data": {"message_id": 99}}))
    q.api.login_url = AsyncMock(return_value="https://example.invalid/login?token=demo")
    q.api.login = AsyncMock(side_effect=[api_error(502), {"account": {"playerId": 1234567}, "player": {}}])
    plugin.config["group_login"] = False
    assert "群聊登录已关闭" in send(plugin.user_login, owner, "链接")
    q.api.login_url.assert_not_awaited()
    plugin.config["group_login"] = True
    hint = send(plugin.user_login, owner, "链接版")
    assert "检测失败" in hint and "手动确认" in hint and "自动检测已开启" not in hint
    assert "token" not in hint and "/星趴登录 确认" in hint
    assert "先获取" in send(plugin.user_login, QQEvent(group=""), "确认")
    assert "先获取" in send(plugin.user_login, QQEvent(sender="98765432", group="12345"), "确认")
    assert "登录已确认" in send(plugin.user_login, owner, "确认")
    owner.bot.call_action.assert_awaited_with("delete_msg", message_id=99)


def test_login_group_qr_render_failure_uses_same_public_link(plugin, monkeypatch):
    q = plugin.query
    event = QQEvent(group="12345")
    event.bot = SimpleNamespace(call_action=AsyncMock(return_value={"message_id": 22}))
    q.api.login_url = AsyncMock(return_value="https://example.invalid/login?token=sample")
    q.api.login = AsyncMock(return_value={})
    def fail_render(*args):
        raise OSError("no image")
    monkeypatch.setattr(sys.modules[type(q).__module__], "render_login", fail_render)
    hint = send(plugin.user_login, event)
    assert "请打开链接授权" in hint and "token" not in hint
    sent = event.bot.call_action.await_args
    assert sent.args == ("send_group_msg",) and sent.kwargs["group_id"] == 12345
    parts = sent.kwargs["message"]
    assert len(parts) == 1 and parts[0]["type"] == "text"
    assert q.api.login_url.return_value in parts[0]["data"]["text"]
    q.api.login_url.assert_awaited_once()
    send(plugin.user_login, event, "退出")
    event.bot.call_action.assert_awaited_with("delete_msg", message_id=22)


def test_login_link_rejected_keeps_qr_and_bot_login_private(plugin):
    q = plugin.query
    owner = QQEvent(group="12345")
    owner.bot = SimpleNamespace(call_action=AsyncMock(side_effect=[
        {"status": "failed"}, {"message_id": 8}, None,
    ]))
    q.api.login_url = AsyncMock(return_value="https://example.invalid/?token=test")
    q.api.login = AsyncMock(return_value={"account": {"playerId": 1234567}, "player": {}})
    hint = send(plugin.user_login, owner)
    assert "已有登录会话" in hint and "请扫码授权" in hint and "token" not in hint
    assert [p["type"] for p in owner.bot.call_action.await_args.kwargs["message"]] == ["image"]
    q.api.login_url.assert_awaited_once()
    assert "登录已确认" in send(plugin.user_login, owner, "确认")
    owner.bot.call_action.assert_awaited_with("delete_msg", message_id=8)
    owner.admin = True
    assert "私聊" in send(plugin.query_bot_login, owner, "链接")
    q.api.login_url.assert_awaited_once()


def test_official_qq_group_login_link_and_failure(plugin):
    q = plugin.query
    plugin.config["qq_official_app_id"] = "1234567890"
    event = QQEvent("a"*32, platform="qq_official")
    q.api.login_url = AsyncMock(return_value="https://example.invalid/login?token=demo")
    q.api.login = AsyncMock(return_value={})
    hint = send(plugin.user_login, event)
    assert "本人授权" in hint and "链接" in hint and "token" not in hint
    assert q.api.login_url.return_value in event.sent[0].caption
    event.fail_send = True
    hint = send(plugin.user_login, event, "链接")
    assert "发送失败" in hint and "token" not in hint and not q.pending


def test_login_cancel_stops_polling(plugin):
    query = plugin.query
    module = sys.modules[type(query).__module__]
    owner = QQEvent()
    query.api.login_url = AsyncMock(return_value="https://example.invalid/login")
    query.api.login = AsyncMock(side_effect=module.ApiError("missing", 404))

    async def run():
        await query.login(owner, [])
        task = next(iter(query.pending.values())).task
        await query.login(owner, ["退出"])
        await asyncio.gather(task, return_exceptions=True)
        assert task.cancelled() and not query.pending

    asyncio.run(run())
    query.api.login.assert_awaited_once()


def test_manual_login_recall_failure_keeps_verified_uid(plugin):
    query = plugin.query
    owner = QQEvent(group="12345")
    owner.bot = SimpleNamespace(call_action=AsyncMock(side_effect=[
        {"data": {"message_id": 88}}, RuntimeError("recall unavailable"),
    ]))
    query.api.login_url = AsyncMock(return_value="https://example.invalid/?token=private")
    query.api.login = AsyncMock(return_value={"account": {"playerId": 1234567}, "player": {}})
    assert "完成后发送" in send(plugin.user_login, owner)
    assert "登录已确认" in send(plugin.user_login, owner, "确认")
    assert query.store.verified_uid("qq:12345678") == "1234567"
    assert owner.bot.call_action.await_args.kwargs == {"message_id": 88}


@pytest.mark.parametrize("end", [True, 1, "true"])
def test_friends_nonempty_last_page_stops_immediately(plugin, end):
    query = plugin.query
    query.store.verify("qq:12345678", "1234567")
    query.api.friends = AsyncMock(return_value={
        "friends": [{"playerId": 101, "name": "小星"}], "isEnd": end,
    })
    assert "小星" in send(plugin.friends, QQEvent())
    query.api.friends.assert_awaited_once_with("qq:12345678", 1)


def test_friends_reads_through_last_page(plugin):
    query = plugin.query
    query.store.verify("qq:12345678", "1234567")
    query.api.friends = AsyncMock(side_effect=[
        {"friends": [{"playerId": 101}], "isEnd": False},
        {"friends": [{"playerId": 102}], "isEnd": True},
    ])
    result = send(plugin.friends, QQEvent())
    assert "UID 101" in result and "UID 102" in result
    assert [call.args[1] for call in query.api.friends.await_args_list] == [1, 2]


def test_friends_real_error_keeps_first_page(plugin):
    query = plugin.query
    query.store.verify("qq:12345678", "1234567")
    module = sys.modules[type(query).__module__]
    query.api.friends = AsyncMock(side_effect=[
        {"friends": [{"playerId": 101}], "isEnd": False},
        module.ApiError("游戏接口暂时限流，请稍后重试。", 429),
    ])
    result = send(plugin.friends, QQEvent())
    assert "UID 101" in result and "第 2 页" in result and "限流" in result


@pytest.mark.parametrize("count, next_page", [(60, ""), (61, "/星趴好友 2")])
def test_friends_last_page_at_image_limit(plugin, count, next_page):
    query = plugin.query
    query.store.verify("qq:12345678", "1234567")
    query.api.friends = AsyncMock(side_effect=[
        {"friends": [{"playerId": i} for i in range(1, 61)], "isEnd": False},
        {"friends": [{"playerId": i} for i in range(61, 61 + count)], "isEnd": True},
    ])
    report = asyncio.run(query.friends(QQEvent(), []))
    assert len(report.items) == 120
    assert next_page in report.subtitle if next_page else "续查" not in report.subtitle


def test_friend_diagnostic_private_redacted(plugin):
    query = plugin.query
    owner = QQEvent(group="")
    query.api.friends = AsyncMock(return_value={
        "friends": [
            {"playerInfo": {"playerId": 778899, "nick": "示例昵称", "isOnline": True}},
            {"playerInfo": {"lastLoginTime": 1799999999, "isOnline": False},
             "token": "sensitive", "998877": {"last_offline_at": "secret-date"},
             "PrivateNickname": "private", "loginToken": "hidden"},
        ], "isEnd": False,
    })
    assert "登录" in send(plugin.friends, owner, "诊断")
    query.store.verify("qq:12345678", "1234567")
    assert "私聊" in send(plugin.friends, QQEvent(), "诊断")
    query.api.friends.assert_not_awaited()
    result = send(plugin.friends, owner, "诊断")
    query.api.friends.assert_awaited_once_with("qq:12345678", 1)
    assert "friends[].playerInfo.lastLoginTime: int" in result
    assert "friends[].*.last_offline_at: str" in result
    assert result.count("friends[].playerInfo.isOnline: bool") == 1
    for value in ("示例昵称", "778899", "998877", "1799999999", "sensitive", "token",
                  "secret-date", "private", "PrivateNickname", "loginToken", "hidden", "True", "False"):
        assert value not in result


def test_friend_diagnostic_empty_and_status_only(plugin):
    query = plugin.query
    query.store.verify("qq:12345678", "1234567")
    query.api.friends = AsyncMock(side_effect=[
        {"friends": []}, {"friends": [{"isOnline": False, "offline": True}]},
        {"friends": [{"lastOnlineTime": None}] + [{}] * 5000},
    ])
    owner = QQEvent(group="")
    assert "没有可检查" in send(plugin.friends, owner, "诊断")
    assert "未识别" in send(plugin.friends, owner, "诊断")
    result = send(plugin.friends, owner, "诊断")
    assert "lastOnlineTime: NoneType" in result and "部分结构" in result
    assert len(result) < 1200


def test_friend_time_diagnostic_groups_and_hides_values(plugin):
    query = plugin.query
    query.store.verify("qq:12345678", "1234567")
    query.api.friends = AsyncMock(return_value={"friends": [
        {"name": "测试昵称", "playerId": "998877", "isOnline": True,
         "loginTime": "1799999999", "offlineTime": "0"},
        {"playerInfo": {"isOnline": True, "loginTime": 1788888888, "offlineTime": 0}},
        {"isOnline": False, "loginTime": "1799999999123", "offlineTime": "2026-12-17T03:14:15.123Z"},
        {"loginTime": "secret-token", "offlineTime": None},
        {"isOnline": "false", "offlineTime": ""},
    ]})
    result = send(plugin.friends, QQEvent(group=""), "诊断")
    assert "在线 × 2 | 10 位（Unix 秒） | 零值" in result
    assert "离线 × 1 | 13 位（Unix 毫秒） | YYYY-MM-DDThh:mm:ss.fffZ" in result
    assert "状态未知 × 1 | 未知格式 | 空值" in result
    assert "状态未知 × 1 | 缺失 | 空串" in result
    assert "friends[].loginTime: str" in result
    for raw in ("测试昵称", "998877", "1799999999", "1788888888", "2026", "03:14", "secret-token"):
        assert raw not in result
    query.api.friends.assert_awaited_once_with("qq:12345678", 1)


@pytest.mark.parametrize("value, label", [
    ("1799999999.123", "10 位 + 3 位小数（Unix 秒）"),
    ("1799999999123456", "16 位（Unix 微秒）"),
    ("1799999999123456789", "19 位（Unix 纳秒）"),
    ("9999999999999", "13 位数字（单位未知）"),
    ("20261217031415", "YYYYMMDDhhmmss"),
    ("2026/12/17 03:14:15", "YYYY/MM/DD hh:mm:ss（无时区）"),
    ("2026-12-17T03:14:15+08:00", "YYYY-MM-DDThh:mm:ss±hh:mm"),
    ("2026-02-30 03:14:15", "无效日期"),
    (False, "未知格式"),
])
def test_friend_timestamp_units(plugin, value, label):
    query = plugin.query
    query.store.verify("qq:12345678", "1234567")
    query.api.friends = AsyncMock(return_value={"friends": [{"loginTime": value}]})
    result = send(plugin.friends, QQEvent(group=""), "诊断")
    assert label in result and str(value) not in result


def test_friend_offline_times_in_report(plugin, monkeypatch):
    query = plugin.query
    module = sys.modules[type(query).__module__]
    now = 1799999999
    monkeypatch.setattr(module, "time", SimpleNamespace(time=lambda: now))
    query.store.verify("qq:12345678", "1234567")
    query.api.friends = AsyncMock(return_value={"isEnd": True, "friends": [
        {"playerId": str(i), "isOnline": False, "loginTime": "0", "offlineTime": stamp}
        for i, stamp in enumerate([str(now - 5), str(now - 60), now - 7200, str(now - 259200),
                                   "0", "-1", "unknown", None, now + 1, now * 1000], 1)
    ] + [
        {"playerInfo": {"playerId": "11", "isOnline": False}, "offlineTime": str(now - 600)},
        {"playerId": "12", "isOnline": True, "offlineTime": str(now - 7200)},
        {"playerId": "13", "isOnline": True, "roomId": "123", "offlineTime": "-1"},
    ]})
    report = asyncio.run(query.friends(QQEvent(), []))
    assert report.fallback == [(name, f"UID {uid} · " + " · ".join(lines)) for name, uid, lines, _ in report.items]
    labels = [lines[0] for _, _, lines, _ in report.items]
    assert labels[:2] == ["在线", "在房间"]
    assert labels[2:7] == ["离线时间: " + module.time_label(now - delay)
                           for delay in (5, 60, 600, 7200, 259200)]
    assert labels[7:] == ["离线 · 暂无记录"] * 6


def test_offline_diagnostic_only_counts_offline_anomalies(plugin):
    query = plugin.query
    query.store.verify("qq:12345678", "1234567")
    friends = [{"isOnline": False, "loginTime": "0", "offlineTime": "1699999999"}] * 69
    friends += [{"isOnline": False, "loginTime": "0", "offlineTime": "-1",
                 "name": "隐藏昵称", "playerId": "778899"}] * 8
    friends += [{"isOnline": True, "loginTime": "0", "offlineTime": "-1"}]
    query.api.friends = AsyncMock(return_value={"friends": friends})
    result = send(plugin.friends, QQEvent(group=""), "诊断")
    assert "离线且下线时间未知：8 人" in result
    assert "offlineTime · str · 疑似占位值（负一） × 8" in result
    assert "在线 × 1" in result and "离线 × 69" in result
    assert not any(value in result for value in ("1699999999", "隐藏昵称", "778899", "-1"))
    query.api.friends.assert_awaited_once_with("qq:12345678", 1)


def test_offline_diagnostic_shape_only(plugin):
    query = plugin.query
    query.store.verify("qq:12345678", "1234567")
    raw = ["-62135596800", "-876543", "1699999999123", "3999999999",
           "nUll", "secret-84723", "1.234e+09", "18:31:56"]
    friends = [{"playerInfo": {"isOnline": False}, "offlineTime": value} for value in raw]
    friends.append({"offlineTime": "statusUnknown"})
    query.api.friends = AsyncMock(return_value={"friends": friends})
    result = send(plugin.friends, QQEvent(group=""), "诊断")
    assert "离线且下线时间未知：8 人" in result
    for label in ("默认日期", "负整数（6 位）", "Unix 毫秒", "晚于当前时间",
                  "文本占位符", "12 字符（数字、字母、分隔符）", "科学计数法", "仅时分秒"):
        assert label in result
    assert all(value not in result for value in raw + ["statusUnknown", "secret", "84723"])
    assert len(result) < 1200


def test_friend_order_across_pages_uses_exact_timestamps(plugin, monkeypatch):
    query = plugin.query
    now = 1799999999
    monkeypatch.setattr(sys.modules[type(query).__module__], "time", SimpleNamespace(time=lambda: now))
    query.store.verify("qq:12345678", "1234567")
    query.api.friends = AsyncMock(side_effect=[
        {"friends": [
            {"playerId": 1, "isOnline": False, "offlineTime": "-1"},
            {"playerId": 2, "isOnline": False, "offlineTime": str(now - 3690)},
            {"playerId": 3, "isOnline": True, "isBusy": True},
        ], "isEnd": False},
        {"friends": [
            {"playerId": 4, "isOnline": False, "offlineTime": str(now - 3610)},
            {"playerId": 5, "isOnline": True, "roomId": 23, "playerCount": 4},
            {"playerId": 6, "isOnline": False, "offlineTime": str(now - 3610)},
            {"playerId": 7, "isOnline": False},
        ], "isEnd": True},
    ])
    report = asyncio.run(query.friends(QQEvent(), []))
    assert [row[1] for row in report.items] == [3, 5, 4, 6, 2, 1, 7]
    assert "在线 2 人" in report.subtitle
    assert report.items[1][2:] == (["在房间 · 4 人", "暂未获取观战详情"], "在线")
    assert report.items[-1][2:] == (["离线 · 暂无记录"], "离线")


def test_group_weekly_uses_bound_unique_player_games(plugin, monkeypatch):
    from datetime import datetime, timedelta
    query = plugin.query
    module = sys.modules[type(query).__module__]
    monday = datetime(2026, 12, 14, tzinfo=module.now_cst().tzinfo)
    monkeypatch.setattr(module, "now_cst", lambda: monday + timedelta(days=6))
    t = int(monday.timestamp())
    group = "test-qq:group-a"
    for actor, uid in [("qq:12345678", "10001"), ("qq:77777777", "10001"), ("qq:22222222", "10002")]:
        query.store.bind(actor, uid, group)
    query.store.bind("qq:33333333", "10003", "test-qq:group-b")
    rows = []
    for i in range(3):
        record = module.detail_match({"replayId": 100+i, "time": t+i, "mapType": 4, "rank": 1,
            "recordData": [{"playerId": 10002, "gold": 9000, "isGiveUp": True},
                           {"playerId": 10001, "name": "小星", "gold": 100+i, "isGiveUp": i == 2,
                            "heroId": 101}]}, query.hero_name, "10001")
        rows.append(record)
    query.store.match_save("10001", rows + [dict(rows[0], time=t-1, replay="90", owner="上周玩家"),
                                            dict(rows[0], time=t+604800, replay="91", owner="下周玩家")])
    query.store.match_save("10002", [dict(rows[0], players=[], balance=None, owner="小月", rank="失败")])
    query.store.match_save("10003", [dict(rows[0], owner="其他群")])
    assert "群里" in send(plugin.group_report, QQEvent(group=""))
    text = send(plugin.group_report, QQEvent())
    assert "12-14 ~ 12-20" in text and "2 人" in text and "4 人次" in text
    assert "66.7%" in text and "102 币" in text and "1 次" in text and "33.3%" in text
    assert all(key not in text for key in ("上周玩家", "下周玩家", "其他群", "9000"))
    assert "上周玩家" in send(plugin.group_report, QQEvent(), "上周")
    query.store.set_enabled(group, "群战报", False)
    assert "关闭" in send(plugin.group_report, QQEvent())


def test_friends_shared_room_and_guild(plugin, monkeypatch):
    query = plugin.query
    query.store.verify("qq:12345678", "1234567")
    monkeypatch.setattr(type(query.api), "configured", property(lambda self: True))
    query.api.friends = AsyncMock(return_value={"isEnd": True, "friends": [
        {"playerId": uid, "name": str(uid), "roomId": 77, "roomServerId": 4, "lv": 28,
         "note": "私聊备注", "guildId": "17", "signalScore": 0, "isOnline": True} for uid in (123, 456)]})
    query.api.query = AsyncMock(return_value={"guilds": [{"guildId": "17", "name": "群星"}]})
    query.api.room = AsyncMock(return_value={"room": {"roomId": 77, "mapType": 4, "round": 3,
        "maxRound": 8, "watchCode": "C123", "mapName": "庭院", "players": [
            {"playerId": 456, "hero": {"hero_id": 102, "gold": 28, "star": 3}},
            {"playerId": 123, "hero": {"hero_id": 101, "gold": 0, "star": 1}}]}})
    text = send(plugin.friends, QQEvent())
    assert "私聊备注" not in text and "公会: 群星" in text and "小镇最高分 0" in text
    assert "C123" in text and "3/8" in text and "星币: 0" in text and "星币: 28" in text
    assert text.index("星币: 0") < text.index("星币: 28")
    query.api.room.assert_awaited_once()
    query.api.query.assert_awaited_once()


def test_friend_profile_cache_and_hidden_notes(plugin, monkeypatch):
    q = plugin.query
    q.store.verify("qq:12345678", "1234567")
    monkeypatch.setattr(type(q.api), "configured", property(lambda self: True))
    q.api.friends = AsyncMock(side_effect=[{"friends": [
        {"playerId": "1234567", "note": "私人备注", "isOnline": False, "offlineTime": "-1"}
    ], "isEnd": True} for _ in range(2)])
    q.api.player = AsyncMock(return_value=player(guildId="0", signalScore=99))
    assert "私人备注" in send(plugin.friends, QQEvent(group=""))
    text = send(plugin.friends, QQEvent())
    assert "私人备注" not in text and "无公会" in text and "小镇最高分 99" in text
    q.api.player.assert_awaited_once()


def test_weekly_unknown_results_and_no_sample(plugin):
    q = plugin.query
    q.store.bind("qq:12345678", "1234567", "test-qq:group-a")
    event = QQEvent()
    assert "暂无已归档" in send(plugin.group_report, event)
    module = sys.modules[type(q).__module__]
    q.store.match_save("1234567", [{"time": int(module.now_cst().timestamp()), "replay": str(i),
                                    "rank": "结果未返回"} for i in range(3)])
    text = send(plugin.group_report, event)
    assert "3 人次" in text and "胜负未返回" in text and "暂无满 3 局" in text
    assert "暂无星币结算明细" in text and "暂无主动放弃记录" in text


def test_ranking_defaults_and_explicit_modes(plugin):
    q = plugin.query
    event = QQEvent()
    for i, counts in enumerate([(9, 0), (7, 5), (6, 2), (5, 3), (20, 0)]):
        actor, uid = f"qq:{12345678+i}", str(10001+i)
        q.store.verify(actor, uid)
        q.store.touch(actor, "test-qq:group-a" if i < 4 else "test-qq:group-b")
        q.save_counts(actor, uid, f"玩家{i}", {"roleCard": {
            "122": {"defId": 122, "fightCount": counts[0]},
            "101": {"defId": 101, "fightCount": counts[1]}}})
    default = send(plugin.group_ranking, event)
    assert default == send(plugin.group_ranking, event, "全角色")
    assert "本群全角色排行" in default and "玩家4" not in default
    report = asyncio.run(q.leaderboard(event, []))
    tops = {key: rows for key, _, rows in report.items}
    assert [r[2] for r in tops["122"]] == [9, 7, 6]
    assert [r[2] for r in tops["101"]] == [5, 3, 2]
    total = send(plugin.bot_ranking, event)
    assert "本机器人总场次排行" in total and "12 场" in total
    assert total.index("玩家4") < total.index("玩家1") < total.index("玩家0")
    local = send(plugin.group_ranking, event, "总场次")
    assert "本群总场次排行" in local and "玩家4" not in local
    assert "玩家4" in send(plugin.bot_ranking, event, "全角色")
    assert "玩家4" not in send(plugin.group_ranking, event, "122")
    assert "群里" in send(plugin.group_ranking, QQEvent(group=""))
    assert total == send(plugin.bot_ranking, QQEvent(group=""))


@pytest.mark.parametrize("stamp", ["1704067200", 1704067200000, "2024-01-01T00:00:00Z",
                                   "2024-01-01T08:00:00+08:00", "2024/01/01 08:00:00"])
def test_counts_registration_from_login(plugin, stamp):
    q = plugin.query
    q.store.verify("qq:12345678", "1234567")
    q.api.login = AsyncMock(return_value={"account": {"playerId": 1234567, "registerTime": stamp},
                                         "player": {"roleCard": {"122": {"fightCount": 1}}}})
    q.api.player = AsyncMock()
    q.api.display = AsyncMock()
    report = asyncio.run(q.counts(QQEvent(), []))
    assert "2024-01-01 08:00:00（北京时间）" in report.footnote
    q.api.player.assert_not_awaited()
    q.api.display.assert_not_awaited()


def test_uid_card_fallback_does_not_bind_or_login(plugin):
    q = plugin.query
    q.api.login = AsyncMock()
    q.api.player = AsyncMock(return_value=player(loginTime=1704067200, registerTime="0"))
    q.api.display = AsyncMock(return_value={"showData": {
        "playerId": "1234567", "baseInfo": {"create_time": 1704067200000}}})
    event = QQEvent()
    event.get_message_str = lambda: "/uid?1234567"
    assert "示例玩家" in send(plugin.compact_uid_query, event)
    assert q.store.uid("qq:12345678") is None
    assert "2024-01-01 08:00:00" in send(plugin.player_data, event, "1234567")
    q.api.display.return_value = {"showPlayer": {"playerId": 777777, "regTime": 1704067200}}
    assert "名片查询失败" in send(plugin.uid_command, event, "?1234567")
    q.api.display.return_value = {"showData": {"regTime": "-1", "guild": {"createTime": 1704067200}}}
    assert "注册时间" not in send(plugin.uid_command, event, "?1234567")
    q.api.display.side_effect = asyncio.TimeoutError()
    assert "已保存查询绑定" in send(plugin.uid_command, event, "1234567")
    assert q.store.uid("qq:12345678") == "1234567"
    q.api.login.assert_not_awaited()


def test_weekly_command_aliases_share_handler(plugin):
    import ast
    import inspect
    import textwrap
    fn = ast.parse(textwrap.dedent(inspect.getsource(plugin.group_report))).body[0]
    cmd = fn.decorator_list[0]
    assert ast.literal_eval(cmd.args[0]) == "星趴群战报"
    assert {"星趴战报", "趴战报", "趴群战报", "群战报"} <= ast.literal_eval(cmd.keywords[0].value)


def test_weekly_missing_owner_resolves_once(plugin):
    q = plugin.query
    q.store.bind("qq:12345678", "1234567", "test-qq:group-a")
    module = sys.modules[type(q).__module__]
    q.store.match_save("1234567", [{"time": int(module.now_cst().timestamp()), "replay": str(i),
                                    "rank": "胜利"} for i in range(3)])
    q.api.player = AsyncMock(return_value=player())
    report = asyncio.run(q.group_report(QQEvent(), []))
    assert report.items[0][1][0][0] == report.items[1][1][0][0] == "示例玩家"
    assert "示例玩家" in report.fallback[0][1]
    q.api.player.assert_awaited_once_with(q.bot_id, "1234567")
    q.api.player.side_effect = asyncio.TimeoutError()
    assert "UID 1234567" in send(plugin.group_report, QQEvent())


@pytest.mark.parametrize("message", ["/趴场次", "/星趴场次"])
def test_counts_command_before_chat(plugin, message):
    command = message.removeprefix("/")
    handlers = [fn for fn in vars(type(plugin)).values()
                if command in getattr(fn, "command_names", ())]
    assert handlers == [type(plugin).player_fights]
    assert handlers[0].priority > 0
    event = QQEvent()
    plugin.query.api.login = AsyncMock()
    assert asyncio.run(collect(handlers[0](plugin, event))) == []
    assert len(event.sent) == 1 and "/星趴登录" in event.sent[0][1]
    assert event.stopped
    plugin.query.api.login.assert_not_awaited()


def test_counts_blank_response_is_not_sent_to_chat(plugin):
    q = plugin.query
    q.store.verify("qq:12345678", "1234567")
    q.api.login = AsyncMock(side_effect=ValueError())
    event = QQEvent()
    assert asyncio.run(collect(plugin.player_fights(event))) == []
    assert len(event.sent) == 1 and "场次查询失败" in event.sent[0][1]
    assert event.stopped
    q.api.login.assert_awaited_once_with("qq:12345678")


def test_counts_send_failure_yields_before_stopping(plugin):
    event = QQEvent()
    event.fail_send = True

    async def dispatch():
        replies = []
        async for result in plugin.player_fights(event):
            assert not event.stopped  # Otherwise AstrBot discards the yielded reply.
            replies.append(result)
        assert event.stopped
        return replies

    replies = asyncio.run(dispatch())
    assert len(replies) == 1 and "/星趴登录" in replies[0][1]


def test_counts_disabled_and_unexpected_error_do_not_fall_through(plugin, caplog):
    q = plugin.query
    q.store.verify("qq:12345678", "1234567")
    q.api.login = AsyncMock(side_effect=RuntimeError("private-error-detail"))
    q.store.set_enabled("test-qq:group-a", "场次", False)
    event = QQEvent()
    assert "已在本群关闭" in send(plugin.player_fights, event)
    assert event.stopped
    q.api.login.assert_not_awaited()

    event = QQEvent(group="")
    text = send(plugin.player_fights, event)
    assert event.stopped and "场次查询失败" in text
    assert "RuntimeError" in caplog.text
    assert "private-error-detail" not in text + caplog.text
    q.api.login.assert_awaited_once_with("qq:12345678")


def test_counts_http_502_serves_last_saved_roles_without_relogin(plugin):
    from aiohttp import web

    q = plugin.query
    actor, uid = "qq:12345678", "1234567"
    q.store.verify(actor, uid)
    q.save_counts(actor, uid, "示例玩家", {"roleCard": {
        "122": {"fightCount": 12}, "101": {"fightCount": 0}, "102": {"fightCount": 7},
    }})
    requests = []

    async def gateway(request):
        requests.append((request.path, await request.json()))
        return web.Response(status=502, text="private gateway details")

    async def exercise():
        app = web.Application()
        app.router.add_post("/{path:.*}", gateway)
        runner = web.AppRunner(app)
        await runner.setup()
        try:
            await web.TCPSite(runner, "127.0.0.1", 0).start()
            plugin.config.update(api_key="test", api_base_url=f"http://127.0.0.1:{runner.addresses[0][1]}")
            event = QQEvent()
            assert await collect(plugin.player_fights(event)) == []
            assert event.stopped and len(event.sent) == 1
            return event.sent[0][1]
        finally:
            await q.api.close()
            await runner.cleanup()

    text = asyncio.run(exercise())
    assert requests == [("/api/v1/user/game-login", {"user_id": actor})]
    assert "502" in text and "非实时" in text and "示例玩家" in text
    assert "合计 19" in text and "3 名角色" in text
    assert text.index("12 场") < text.index("7 场") < text.index("0 场")
    assert "private gateway details" not in text and "注册时间" not in text


def test_counts_cache_is_scoped_and_ignores_auth_errors(plugin):
    q = plugin.query
    actor, other, uid = "qq:12345678", "qq:98765432", "1234567"
    for owner in (actor, other):
        q.store.verify(owner, uid)
    q.store.save_counts(other, uid, "另一位玩家", {"122": 33, "": 33})
    q.api.login = AsyncMock(side_effect=api_error("502"))
    text = send(plugin.player_fights, QQEvent())
    assert "502" in text and "暂无本地场次" in text and "另一位玩家" not in text

    q.store.save_counts(actor, uid, "本人", {"122": 6, "": 6})
    q.api.login.side_effect = api_error(401)
    assert send(plugin.player_fights, QQEvent()) == "请求错误"

    async def switch_during_request(_):
        q.store.verify(actor, "7654321")
        q.store.save_counts(actor, "7654321", "新账号", {"122": 45, "": 45})
        raise api_error(502)

    q.api.login.side_effect = switch_during_request
    text = send(plugin.player_fights, QQEvent())
    assert "本人" not in text and "新账号" not in text and "另一位玩家" not in text
    q.store.forget_login(actor)
    assert "/星趴登录" in send(plugin.player_fights, QQEvent())


def test_counts_registration_from_display(plugin):
    q = plugin.query
    q.store.verify("qq:12345678", "1234567")
    q.api.login = AsyncMock(return_value={"account": {"playerId": 1234567},
                                         "player": {"roleCard": {"122": {"fightCount": 1}}}})
    q.api.player = AsyncMock(return_value=player(loginTime=1704067200))
    q.api.display = AsyncMock(return_value={"showData": {"baseInfo": {"create_time": 1704067200000}}})
    assert "2024-01-01 08:00:00" in send(plugin.player_fights, QQEvent())
    q.api.display.return_value = {"showData": {"playerId": 777777, "regTime": 1704067200}}
    assert "接口未返回有效时间" in send(plugin.player_fights, QQEvent())


def test_uid_like_diagnostic_private_and_redacted(plugin):
    q = plugin.query
    q.api.player = AsyncMock(return_value=player(likeCount=-1, token="SECRET"))
    q.api.display = AsyncMock(return_value={"showData": {"statistics": {"received_like_count": "1635"},
                                                        "secretKey": {"likeNum": 56432}}})
    event = QQEvent(group="")
    assert "私聊" in send(plugin.uid_command, QQEvent(), "诊断")
    assert "绑定" in send(plugin.uid_command, event, "诊断")
    q.api.player.assert_not_awaited()
    q.store.bind("qq:12345678", "1234567", "test-qq:group-a")
    text = send(plugin.uid_command, event, "诊断")
    assert "PlayerInfo.likeCount：int（非有效整数）" in text
    assert "statistics.received_like_count：str（有效整数）" in text and "可读取" in text
    for value in ("1234567", "示例玩家", "SECRET", "secretKey", "1635", "56432"):
        assert value not in text
    assert "点赞数\n1635" in send(plugin.uid_command, event)
    assert q.store.uid("qq:12345678") == "1234567"


def test_uid_like_diagnostic_partial_and_zero(plugin):
    q = plugin.query
    q.store.bind("qq:12345678", "1234567", "test-qq:group-a")
    q.api.player = AsyncMock(return_value=player(statistics={"like_count": "0"}))
    q.api.display = AsyncMock(side_effect=asyncio.TimeoutError())
    event = QQEvent(group="")
    assert "查询超时" in send(plugin.uid_command, event, "诊断")
    assert "点赞数\n0" in send(plugin.uid_command, event)
    q.api.player.return_value = player(isLiked=True, guild={"likeCount": 999})
    q.api.display.side_effect = None
    q.api.display.return_value = {"showData": {"playerId": "777777", "likeCount": 13}}
    text = send(plugin.uid_command, event, "诊断")
    assert "校验未通过" in text and "未读取" in text and "isLiked" in text
    assert "点赞数\n—" in send(plugin.uid_command, event)


@pytest.mark.parametrize("praise,expected", [(1635, "1635"), (0, "0"), (-1, "42")])
def test_uid_prefers_show_data_praise_num(plugin, praise, expected):
    q = plugin.query
    q.store.bind("qq:12345678", "1234567", "test-qq:group-a")
    q.api.player = AsyncMock(return_value=player())
    q.api.display = AsyncMock(return_value={"showData": {
        "player_id": "1234567", "praiseNum": praise, "statistics": {"likeCount": 42}}})
    event = QQEvent(group="")
    diagnostic = send(plugin.uid_command, event, "诊断")
    assert "showData.praiseNum：int" in diagnostic and "1635" not in diagnostic
    for args in ([], ["?1234567"], ["1234567"]):
        report = asyncio.run(q.uid(event, args))
        assert dict(report.items)["点赞数"] == dict(report.fallback)["点赞数"] == expected
