"""Synthetic wire fixtures: no player accounts, raw recordings or CDN calls."""
import asyncio
import importlib
import struct
from unittest.mock import AsyncMock, MagicMock

import pytest

from test_cards import ROOT
from test_query_commands import QQEvent, plugin, send

replay = importlib.import_module(ROOT.name + ".replay")
RID = "1700000000123456"


def varint(n):
    return bytes([n]) if n < 128 else bytes([128 | (n & 127)]) + varint(n >> 7)


def field(key, value):
    if isinstance(value, bytes):
        return varint(key * 8 + 2) + varint(len(value)) + value
    return varint(key * 8) + varint(value)


def fixed(n):
    return b"\x09" + struct.pack("<Q", n)


def frame(command, body):
    return struct.pack(">HI", command, len(body)) + body


def player(uid, hero):
    return field(9, fixed(uid) + field(10, fixed(uid) + field(2, hero)))


def achievement(uid, values):
    stats = b"".join(field(k, v) for k, v in values.items())
    return field(7, fixed(uid) + field(2, stats))


ROOM = fixed(123456) + player(10001, 108) + player(10002, 109)
START = frame(1040, b"") + frame(1003, field(1, ROOM)) + frame(1113, b"skip")
META = fixed(123456) + field(11, RID.encode()) + field(13, 4)
A = achievement(10001, {3: 100, 6: 12, 9: 60, 10: 10, 13: 5})
B = achievement(10002, {2: 4, 3: 300, 5: 1, 6: 9, 9: 90, 10: 30, 13: 15})
GAME = START + frame(1016, META + B + A)
ROWS = [{"playerId": "10001", "heroId": 108, "gold": 7},
        {"playerId": "10002", "heroId": 109, "gold": 11}]


def test_uid_join_omitted_zeros_and_api_priority():
    result = replay.parse_replay(GAME, RID)
    assert list(result.stats[10001].values()) == [0, 0, 100, 12, 5, 60, 10]
    assert list(result.stats[10002].values()) == [4, 1, 300, 9, 15, 90, 30]
    rows = [dict(uid=10001, hero_id=108, stats={"totalGold": 0}),
            dict(uid=10002, hero_id=109, stats={})]
    result.fill(rows, "10001")
    assert rows[0]["stats"]["totalGold"] == 0 and result.stats[10001]["totalGold"] == 60
    assert rows[1]["stats"]["totalGold"] == 90


@pytest.mark.parametrize("uid,hero", [(10002, 108), (10003, 108), (10001, 111)])
def test_mismatched_roster_is_atomic(uid, hero):
    rows = [dict(uid=10002, hero_id=109, stats={}), dict(uid=uid, hero_id=hero, stats={})]
    with pytest.raises(replay.ReplayError):
        replay.parse_replay(GAME, RID).fill(rows, "10002")
    assert not any(p["stats"] for p in rows)


@pytest.mark.parametrize("data", [
    b"", GAME[:-1], GAME + b"\0", START, GAME + frame(1016, META),
    GAME.replace(RID.encode(), b"1"*16), GAME.replace(fixed(123456), fixed(1), 1),
    START + frame(1016, META + A), START + frame(1016, META + A + B + A),
    START + frame(1016, META + A + achievement(10002, {11: 9})),
    START + frame(1016, META + A + achievement(10002, {3: b"bad"})),
    START + frame(1016, META + A + B + b"\xff"*11),
    START + frame(1016, META + A + B + b"\x3a\x7f"),
])
def test_incomplete_unknown_or_unrelated_replay(data):
    with pytest.raises(replay.ReplayError):
        replay.parse_replay(data, RID)


def test_download_isolation_and_cache(monkeypatch):
    download = AsyncMock(return_value=GAME)
    monkeypatch.setattr(replay, "_download", download)
    client = replay.ReplayClient()

    async def run():
        for rid in ("../../bad", "0"*16, "２"*16, RID + "?x"):
            with pytest.raises(replay.ReplayError):
                await client.get(rid)
        a, b = await asyncio.gather(client.get(RID), client.get(RID))
        assert a is b and a is await client.get(RID)
    asyncio.run(run())
    download.assert_awaited_once_with(RID)


@pytest.mark.parametrize("status,size,expected", [
    (200, None, "超过"), (200, 10, "超过"), (404, None, "过期"), (302, None, "302"),
    (503, None, "503"), (200, 2, ""),
])
def test_http_boundaries(monkeypatch, status, size, expected):
    async def chunks():
        yield b"ab"
        if size is None:
            yield b"c"
    monkeypatch.setattr(replay, "MAX_BYTES", 2)
    session = MagicMock()
    monkeypatch.setattr(replay.aiohttp, "ClientSession", session)
    get = MagicMock()
    session.return_value.__aenter__.return_value.get = get
    response = MagicMock()
    get.return_value.__aenter__.return_value = response
    response.status, response.content_length = status, size
    response.content.iter_chunked.return_value = chunks()
    if expected:
        with pytest.raises(replay.ReplayError, match=expected):
            asyncio.run(replay.ReplayClient().get(RID))
    else:
        assert asyncio.run(replay._download(RID)) == b"ab"
    get.assert_called_once_with(replay.CDN + RID, allow_redirects=False,
                                headers={"Accept-Encoding": "identity"})


@pytest.mark.parametrize("args", [(), ("0",)])
def test_score_from_summary_and_replay(plugin, monkeypatch, args):
    q = plugin.query
    q.store.bind("qq:12345678", "10001")
    q.api.record = AsyncMock(return_value={"recordData": ROWS})
    q.api.display = AsyncMock(return_value={"showData": {"player_id": "10001", "record": [
        {"time": 50, "index": 9, "replayId": "1111111111111111"},
        {"time": 90, "index": 0, "replayId": RID}]}})
    download = AsyncMock(return_value=GAME)
    monkeypatch.setattr(replay, "_download", download)
    result = send(plugin.player_scores, QQEvent(), *args)
    q.api.display.assert_awaited_once()
    q.api.record.assert_awaited_once_with(q.bot_id, "10001", 0)
    download.assert_awaited_once_with(RID)
    assert "回放结算" in result and "战绩编号 0" in result
    assert "击杀 0 | 死亡 0 | 输出 100 | 承伤 12 | 治疗 5 | 金币 60 | 转账 10" in result
    assert "星币 7" in result and "贡献评分 18.75" in result
    assert "贡献评分 81.25 / 100 · MVP" in result and result.count("MVP") == 1
    diagnostic = send(plugin.player_scores, QQEvent(group=""), "诊断", "0")
    assert "回放结算" in diagnostic and "转账 2/2" in diagnostic and RID not in diagnostic
    download.assert_awaited_once()


def test_direct_id_timeout_then_success(plugin, monkeypatch):
    q = plugin.query
    q.api.display = AsyncMock()
    q.api.record = AsyncMock(return_value={"recordData": ROWS, "replayId": RID})
    session = MagicMock()
    session.return_value.__aenter__.side_effect = asyncio.TimeoutError()
    with monkeypatch.context() as m:
        m.setattr(replay.aiohttp, "ClientSession", session)
        text = send(plugin.player_scores, QQEvent(), "10001", "9")
    assert "回放下载超时" in text and "星币 7" in text and "金币 —" in text and "MVP" not in text
    monkeypatch.setattr(replay, "_download", AsyncMock(return_value=GAME))
    assert "回放结算" in send(plugin.player_scores, QQEvent(), "10001", "9")
    q.api.display.assert_not_awaited()


def test_complete_stats_skip_download(plugin):
    q = plugin.query
    q.replays.get = AsyncMock()
    q.api.record = AsyncMock(return_value={"recordData": [
        {**row, "stats": dict.fromkeys(replay.COUNTERS.values(), 0)} for row in ROWS
    ], "replayId": RID})
    assert "金币 0" in send(plugin.player_scores, QQEvent(), "10001", "9")
    q.replays.get.assert_not_awaited()
