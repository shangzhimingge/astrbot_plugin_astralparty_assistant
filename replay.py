"""Read only the roster and final settlement from an Astral Party replay."""
import asyncio
import re
import struct
from collections import OrderedDict
from dataclasses import dataclass

import aiohttp

CDN = "https://sereplaycn.feimogames.com/prod/"
MAX_BYTES = 16 * 1024 * 1024
HEADER = struct.Struct(">HI")
START, FINISH = 1003, 1016
COUNTERS = {
    2: "killCount", 5: "totalDie", 3: "totalDamage", 6: "totalInjured",
    13: "treatmentScore", 9: "totalGold", 10: "pveTransferGold",
}


class ReplayError(ValueError):
    """A short, user-visible reason, never a URL or raw response."""


@dataclass
class Settlement:
    heroes: dict
    stats: dict

    def fill(self, players, uid):
        # Map order in the settlement differs from the display order.
        ids = {p["uid"] for p in players}
        if (len(ids) != len(players) or int(uid) not in ids or ids != self.heroes.keys()
                or any(p["hero_id"] and p["hero_id"] != self.heroes[p["uid"]] for p in players)):
            raise ReplayError("回放队员或角色不符，请刷新战绩")
        for player in players:
            for key, value in self.stats[player["uid"]].items():
                player["stats"].setdefault(key, value)


def _varint(buf, pos):
    value = 0
    for shift in range(0, 64, 7):
        if pos >= len(buf):
            break
        byte = buf[pos]
        pos += 1
        if shift == 63 and byte > 1:
            break
        value |= (byte & 127) << shift
        if byte < 128:
            return value, pos
    raise ReplayError("回放整数格式异常")


def _fields(buf):
    """Decode a single protobuf message, leaving submessages as bounded views."""
    pos = 0
    while pos < len(buf):
        tag, pos = _varint(buf, pos)
        num, wire = divmod(tag, 8)
        if not 0 < num < 2**29 or wire not in (0, 1, 2, 5):
            raise ReplayError("回放字段格式不兼容")
        if wire == 0:
            value, pos = _varint(buf, pos)
        else:
            if wire == 2:
                size, pos = _varint(buf, pos)
            else:
                size = 8 if wire == 1 else 4
            if size > len(buf) - pos:
                raise ReplayError("回放字段不完整")
            value = buf[pos:pos + size]
            pos += size
            if wire != 2:
                value = int.from_bytes(value, "little")
        yield num, value


def _one(buf, field, kind=int):
    found = None
    for key, value in _fields(buf):
        if key == field:
            if found is not None or not isinstance(value, kind):
                raise ReplayError("回放字段格式异常")
            found = value
    if found is None:
        raise ReplayError("回放缺少必要字段")
    return found


def _entries(buf, field):
    count = 0
    for key, value in _fields(buf):
        if key == field:
            count += 1
            if count > 4 or not isinstance(value, memoryview):
                raise ReplayError("回放队员格式异常")
            yield value


def _counters(message):
    stats = {}
    for field, value in _fields(message):
        if field in COUNTERS:
            name = COUNTERS[field]
            if name in stats or not isinstance(value, int) or value > 0x7fffffff:
                raise ReplayError("回放统计格式异常")
            stats[name] = value
    if not stats:
        raise ReplayError("回放缺少结算统计")
    # In a recognized proto3 settlement, zero-valued counters are omitted.
    return {name: stats.get(name, 0) for name in COUNTERS.values()}


def parse_replay(data, replay_id):
    if not data or len(data) > MAX_BYTES:
        raise ReplayError("回放大小异常")
    buf = memoryview(data)
    pos = 0
    room = finish = None
    while pos < len(buf):
        if len(buf) - pos < HEADER.size:
            raise ReplayError("回放帧头不完整")
        command, length = HEADER.unpack_from(buf, pos)
        pos += HEADER.size
        end = pos + length
        if end > len(buf):
            raise ReplayError("回放帧不完整")
        if command == START:
            if room is not None or finish is not None:
                raise ReplayError("回放开局帧异常")
            room = _one(buf[pos:end], 1, memoryview)
        elif command == FINISH:
            if finish is not None:
                raise ReplayError("回放结算帧重复")
            finish = buf[pos:end]
        pos = end

    if room is None or finish is None:
        raise ReplayError("回放缺少开局或结算帧")
    if (_one(finish, 11, memoryview) != replay_id.encode()
            or _one(room, 1) != _one(finish, 1)):
        raise ReplayError("回放编号或房间不符")

    heroes, stats = {}, {}
    for player in _entries(room, 9):
        uid = _one(player, 1)
        hero = _one(player, 10, memoryview)
        if not uid or uid in heroes or _one(hero, 1) != uid:
            raise ReplayError("回放角色归属异常")
        heroes[uid] = _one(hero, 2)
    # GameFinishS2C.newAchieve is a map keyed by player ID, not by seat.
    for entry in _entries(finish, 7):
        uid = _one(entry, 1)
        if uid in stats:
            raise ReplayError("回放结算队员重复")
        stats[uid] = _counters(_one(entry, 2, memoryview))
    if not stats or heroes.keys() != stats.keys():
        raise ReplayError("回放结算统计不全")
    return Settlement(heroes, stats)


async def _download(replay_id):
    timeout = aiohttp.ClientTimeout(total=12, connect=5)
    try:
        # Isolated session: never forward the API key or login cookies.
        async with aiohttp.ClientSession(timeout=timeout, cookie_jar=aiohttp.DummyCookieJar(),
                                         auto_decompress=False) as session:
            async with session.get(CDN + replay_id, allow_redirects=False,
                                   headers={"Accept-Encoding": "identity"}) as response:
                if response.status == 404:
                    raise ReplayError("回放尚未生成或已过期")
                if response.status != 200:
                    raise ReplayError(f"回放下载失败（{response.status}），请稍后重试")
                if (response.content_length or 0) > MAX_BYTES:
                    raise ReplayError("回放超过 16 MiB")
                data = bytearray()
                async for chunk in response.content.iter_chunked(65536):
                    if len(data) + len(chunk) > MAX_BYTES:
                        raise ReplayError("回放超过 16 MiB")
                    data.extend(chunk)
                return data
    except asyncio.TimeoutError:
        raise ReplayError("回放下载超时，请稍后重试") from None
    except aiohttp.ClientError:
        raise ReplayError("回放连接失败，请稍后重试") from None


class ReplayClient:
    def __init__(self):
        self.cache = OrderedDict()
        self.locks = [asyncio.Lock() for _ in range(2)]

    async def get(self, replay_id):
        if not re.fullmatch(r"[1-9][0-9]{15}", replay_id):
            raise ReplayError("回放编号格式异常")
        # Bound concurrent downloads and coalesce requests for the same match.
        async with self.locks[hash(replay_id) % len(self.locks)]:
            if replay_id in self.cache:
                self.cache.move_to_end(replay_id)
                return self.cache[replay_id]
            data = await _download(replay_id)
            result = await asyncio.to_thread(parse_replay, data, replay_id)
            self.cache[replay_id] = result
            if len(self.cache) > 64:
                self.cache.popitem(last=False)
            return result
