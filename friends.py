"""Friend cards: optional public guild and cooperation room details."""
import time

from .astral_api import ApiError
from .query_models import (MAP_NAMES, clean, first, friend_is_online, friend_status, number,
                           player_info, room_players, time_label, _offline_seconds)


async def enrich_friends(api, bot, rows, rooms, guilds, profiles):
    # Missing server IDs require a profile lookup. Bound the extra requests per invocation.
    lookups = 0
    for uid, row in rows:
        rid = number(row.get("roomId"))
        if not friend_is_online(row) or not rid or rid in rooms or len(rooms) >= 6:
            continue
        server = number(first(row, "roomServerId", "room_server_id"))
        try:
            if not server:
                if lookups >= 6:
                    continue
                lookups += 1
                profile = player_info(await api.player(bot, str(uid)), uid)
                if number(profile.get("roomId")) != rid:
                    continue
                server = number(first(profile, "roomServerId", "room_server_id"))
                for key in ("signalScore", "guildId", "lv"):
                    if key in profile:
                        row.setdefault(key, profile[key])
            if not server:
                continue
            rooms[rid] = None
            snapshot = await api.room(bot, rid, server)
            room, _ = room_players(snapshot, str)
            if number(first(room, "id", "roomId", "room_id")) in (None, rid):
                rooms[rid] = room
        except ApiError as exc:
            if str(exc.code) in ("401", "403", "404", "429"):
                return

    # FriendListC2S may omit guildId and signalScore. Cache only public fields,
    # never remarks, room codes, login state or the full player response.
    now = time.monotonic()
    for uid, (until, _) in list(profiles.items()):
        if until <= now:
            profiles.pop(uid, None)
    for uid, row in rows:
        if uid in profiles:
            for key, value in profiles[uid][1].items():
                row.setdefault(key, value)
        if (lookups >= 12 or uid in profiles
                or ("signalScore" in row and ("guildId" in row or "guildName" in row))):
            continue
        lookups += 1
        try:
            profile = player_info(await api.player(bot, str(uid)), uid)
        except ApiError as exc:
            if str(exc.code) in ("401", "403", "404", "429"):
                return
            continue
        facts = {key: profile[key] for key in ("guildId", "guildName", "signalScore", "lv") if key in profile}
        if len(profiles) >= 1024:
            profiles.pop(next(iter(profiles)))
        profiles[uid] = (now + 600, facts)
        for key, value in facts.items():
            row.setdefault(key, value)

    ids = sorted({number(row.get("guildId")) for _, row in rows
                  if number(row.get("guildId")) and not row.get("guildName")})
    for offset in range(0, len(ids), 30):
        try:
            data = await api.query(bot, "GetGuildsInfoC2S", guildIds=list(map(str, ids[offset:offset+30])))
        except ApiError:
            break
        entries = first(data, "guilds", "guildInfos", "guildList", "guildInfo", default=data)
        if isinstance(entries, dict):
            entries = [entries] if "guildId" in entries else entries.values()
        elif not isinstance(entries, list):
            continue
        for item in entries:
            info = first(item, "guildInfo", "info", default=item)
            key = number(first(info, "guildId", "id"))
            if key:
                guilds[key] = clean(first(info, "guildName", "name"), "")


def room_lines(room, uid, hero_name, maps):
    if not room:
        return ["暂未获取观战详情"]
    players = first(room, "players", "Players")
    entries = players.items() if isinstance(players, dict) else ((None, p) for p in players)
    player = next((p for key, p in entries if isinstance(p, dict) and
                   number(first(p, "playerId", "player_id", "uid",
                                default=first(p.get("hero"), "playerId", default=key))) == uid), None)
    if not player:
        return ["房间状态刷新中"]
    lines = ["正在游戏中"]
    code = clean(first(room, "watchCode", "spectatorCode", "roomCode"), "")
    if code:
        lines.append(f"观战码: {code}")
    map_id = number(first(room, "mapId", "map_id"))
    label = clean(room.get("mapName"), maps.get(map_id) or MAP_NAMES.get(map_id))
    if label:
        difficulty = clean(room.get("difficultyName"), "")
        lines.append("地图: " + label + (f" [{difficulty}]" if difficulty else ""))
    turn = number(first(room, "round", "currentRound", "roundIndex", "turn"))
    total = number(first(room, "maxRound", "totalRound", "roundCount"))
    if turn is not None:
        lines.append(f"轮次/进度: {turn}" + (f"/{total}" if total else ""))
    hero = first(player, "hero", default={})
    key = number(first(hero, "heroId", "hero_id", default=player.get("heroId")))
    stars = number(first(hero, "star", "lv", default=player.get("heroStar")))
    if key:
        lines.append("角色: " + hero_name(key) + "★" * min(stars or 0, 5))
    coins = number(first(hero, "gold", default=player.get("gold")))
    if coins is not None:
        lines.append(f"星币: {coins}")
    return lines


def friend_lines(row, uid, now, rooms, guilds, hero_name, maps, private):
    lines = []
    remark = clean(first(row, "note", "remark"), "") if private else ""
    if remark:
        lines.append(f"({remark})")
    level = number(first(row, "lv", "level"))
    if level is not None:
        lines.append(f"Lv.{level}")
    gid = number(row.get("guildId"))
    guild = clean(row.get("guildName"), "") or clean(first(row.get("guildInfo"), "name", "guildName"), "")
    guild = guild or guilds.get(gid)
    if guild or gid is not None:
        lines.append(f"公会: {guild}" if guild else (f"公会 ID: {gid}" if gid else "无公会"))
    score = number(row.get("signalScore"))
    if score is not None:
        lines.append(f"吉星小镇最高分 {score}")
    rid = number(row.get("roomId"))
    if friend_is_online(row) and rid:
        facts = room_lines(rooms.get(rid), uid, hero_name, maps)
        if facts[0] != "正在游戏中":
            lines.append(friend_status(row, now))
        lines.extend(facts)
    else:
        stamp = _offline_seconds(row.get("offlineTime"), now) if row.get("isOnline") is False else None
        lines.append("离线时间: " + time_label(stamp) if stamp else friend_status(row, now))
    return lines
