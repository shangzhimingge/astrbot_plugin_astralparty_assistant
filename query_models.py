"""Decode documented envelopes and known game message fields."""
import math
import re
import time
from collections import Counter
from datetime import datetime

from .astral_api import ApiError
from .library import CST

MAP_NAMES = {
    81005: "龙宫游乐园（旧）", 81007: "梦想号-上层甲板",
    82007: "星趴·梦想号", 82008: "御魂庆典", 82010: "水乡古镇",
    82012: "魔法学院", 82013: "龙宫游乐园", 82014: "幽魂暗巷",
    82015: "园林中庭", 82016: "异变图书馆",
    83001: "海选赛运动场", 83002: "淘汰赛运动场", 83003: "决赛大赛场",
}
MODES = {"1": "标准对战", "2": "合作挑战", "3": "限时玩法", "4": "合作挑战"}
METRICS = {
    "killCount": "击杀", "totalDie": "死亡", "totalDamage": "输出",
    "totalInjured": "承伤", "treatmentScore": "治疗", "totalGold": "金币",
    "pveTransferGold": "转账",
}


COND_KEYS = {"totalGold": "gold", "pveTransferGold": "transferGold"}
SNAKE_KEYS = {key: re.sub(r"[A-Z]", lambda m: "_" + m[0].lower(), key)
              for key in (*METRICS, *COND_KEYS.values())}


RATING_KEYS = ("rating", "evaluationScore", "evaluation_score", "score")


def contribution_scores(players):
    """Return percentages and the comparable counters used, or no estimate."""
    if len(players) < 2 or any(p["score"] is not None for p in players):
        return [], []
    # Damage taken, deaths and coins are context, not inherently positive.
    totals = {}
    for key in ("totalDamage", "treatmentScore", "killCount", "pveTransferGold"):
        if all(key in p["stats"] for p in players):
            total = sum(p["stats"][key] for p in players)
            if total:
                totals[key] = total
    if not totals:
        return [], []
    scores = [100 * sum(p["stats"][key] / total for key, total in totals.items()) / len(totals)
              for p in players]
    return scores, [METRICS[key] for key in totals]


# API maps may use player identifiers as keys. Only expose known schema words.
_FRIEND_FIELDS = set("""
    friends friendList isEnd page pageCount totalPages total totalCount hasMore
    playerInfo info baseInfo player friend friendInfo profile status state
    playerId uid id name nick nickname lv level roomId playerCount isOnline
    isBusy isOffline online offline headIcon icon avatar background serverId
    loginInfo onlineInfo offlineInfo timeInfo timestamps timestamp seconds nanos time data
""".lower().split())
_FRIEND_TIME = re.compile(
    r"(?:last|latest|recent|prev|previous|最后|上次)?"
    r"(?:logon|login|signin|online|logout|logoff|offline|leave|disconnect|"
    r"active|activity|seen|access|enter|exit|onlinestate|onlinestatus|上线|下线|离线|登录)"
    r"(?:at|time|date|timestamp|ts|stamp|seconds|duration|时间)?(?:ms|sec)?"
)


def _friend_time_format(value):
    """Return fixed labels only; never echo untrusted time strings."""
    if value is None:
        return "空值"
    if (type(value) not in (str, int, float) or (isinstance(value, str) and len(value) > 80)
            or (type(value) is int and value.bit_length() > 64)):
        return "未知格式"
    text = str(value).strip()
    if not text:
        return "空串"
    if re.fullmatch(r"0+(?:\.0+)?", text):
        return "零值"
    if re.fullmatch(r"[0-9]{14}", text):
        try:
            datetime.strptime(text, "%Y%m%d%H%M%S")
            return "YYYYMMDDhhmmss"
        except ValueError:
            return "无效日期"
    numeric = re.fullmatch(r"([0-9]{1,19})(?:\.([0-9]{1,9}))?", text)
    if numeric:
        digits, fraction = numeric.groups()
        unit = {10: "秒", 13: "毫秒", 16: "微秒", 19: "纳秒"}.get(len(digits))
        # Plausibility check: Unix seconds between 2001 and 2100, not a duration.
        if unit and 1_000_000_000 <= int(digits[:10]) < 4_102_444_800:
            suffix = f" + {len(fraction)} 位小数" if fraction else ""
            return f"{len(digits)} 位{suffix}（Unix {unit}）"
        return f"{len(digits)} 位数字（单位未知）"
    date = re.fullmatch(
        r"([0-9]{4})([-/])([0-9]{2})\2([0-9]{2})([ T])([0-9]{2}:[0-9]{2}:[0-9]{2})"
        r"(?:\.([0-9]{1,9}))?(Z|[+-][0-9]{2}:?[0-9]{2})?", text)
    if not date:
        return "未知格式"
    year, sep, month, day, joiner, clock, fraction, zone = date.groups()
    try:
        datetime.fromisoformat(f"{year}-{month}-{day}T{clock}")
    except ValueError:
        return "无效日期"
    pattern = f"YYYY{sep}MM{sep}DD{joiner}hh:mm:ss"
    if fraction:
        pattern += f".{'f' * len(fraction)}"
    return pattern + ("Z" if zone == "Z" else "±hh:mm" if zone else "（无时区）")


def _offline_seconds(raw, now):
    stamp = number(raw.strip() if isinstance(raw, str) else raw)
    return stamp if stamp is not None and 1_000_000_000 <= stamp <= now else None


def _offline_issue(raw, label, now):
    """Classify rejected timestamps using fixed labels, never snippets of input."""
    if _offline_seconds(raw, now) is not None:
        return None
    if label in ("缺失", "空值", "空串", "零值"):
        return label
    if type(raw) not in (int, str, float):
        return "非数值类型"
    if (isinstance(raw, str) and len(raw) > 80) or (type(raw) is int and raw.bit_length() > 64):
        return "超长值"
    text = str(raw).strip()
    if text in ("-1", "-62135596800", "-62135596800000") or re.fullmatch(
            r"000[01]-0[01]-0[01][ T]00:00:00(?:\.0+)?Z?", text):
        return "疑似占位值（负一）" if text == "-1" else "疑似默认日期占位"
    if text.lower() in ("null", "none", "nil", "n/a", "undefined", "nan", "-", "--"):
        return "文本占位符"
    if re.fullmatch(r"-[0-9]+", text):
        return f"负整数（{len(text) - 1} 位）"
    if re.fullmatch(r"[0-9]{10}", text):
        return "秒数晚于当前时间" if int(text) > now else "秒数过早"
    if label != "未知格式":
        return label
    if re.fullmatch(r"[+-]?[0-9]+(?:\.[0-9]+)?[eE][+-]?[0-9]+", text):
        return "科学计数法"
    if re.fullmatch(r"[0-9]+:[0-9]{2}:[0-9]{2}", text):
        return "仅时分秒"
    kinds = [name for name, pattern in (("数字", r"[0-9]"), ("字母", r"[a-zA-Z]"),
                                       ("分隔符", r"[-/:. +]"), ("其他", r"[^a-zA-Z0-9/:. +\-]"))
             if re.search(pattern, text)]
    return f"{len(text)} 字符（{'、'.join(kinds)}）"


def _friend_time_summary(friends):
    if not isinstance(friends, list) or not friends:
        return []
    groups, issues = Counter(), Counter()
    now = int(time.time())
    for item in friends[:512]:
        if not isinstance(item, dict):
            continue
        info = first(item, "playerInfo", "info", default={})
        row = {**info, **item} if isinstance(info, dict) else item
        online = row.get("isOnline")
        status = "在线" if online is True else "离线" if online is False else "状态未知"
        login, offline = (_friend_time_format(row[k]) if k in row else "缺失"
                          for k in ("loginTime", "offlineTime"))
        groups[status, login, offline] += 1
        if online is False:
            raw = row.get("offlineTime")
            issue = _offline_issue(raw, offline, now)
            if issue:
                kind = type(raw).__name__ if "offlineTime" in row else "无字段"
                issues[kind, issue] += 1
    lines = [f"离线且下线时间未知：{sum(issues.values())} 人（仅统计离线）"]
    for (kind, issue), count in issues.most_common(8):
        lines.append(f"offlineTime · {kind} · {issue} × {count}")
    if len(issues) > 8:
        lines.append("异常格式仅列前 8 类。")
    lines.append("状态 × 人数 | loginTime | offlineTime（单位按格式推断）")
    for (status, login, offline), count in groups.most_common(6):
        lines.append(f"{status} × {count} | {login} | {offline}")
    if len(groups) > 6 or len(friends) > 512:
        lines.append("仅展示部分分组。")
    return lines


def friend_diagnostic(data):
    """Summarize one page without copying values or arbitrary dictionary keys."""
    fields, candidates = set(), set()
    remaining = 4096
    truncated = False

    def visit(value, path, depth, candidate=False):
        nonlocal remaining, truncated
        remaining -= 1
        if depth > 8:
            truncated = True
            return
        if path:
            label = f"{path}: {type(value).__name__}"
            (candidates if candidate else fields).add(label)
        if not isinstance(value, (dict, list)):
            return
        entries = value.items() if isinstance(value, dict) else enumerate(value)
        for key, child in entries:
            if remaining <= 0:
                truncated = True
                return
            if isinstance(value, list):
                visit(child, path + "[]", depth + 1)
                continue
            word = key.replace("_", "").lower() if isinstance(key, str) and len(key) <= 48 else ""
            known_time = bool(_FRIEND_TIME.fullmatch(word))
            time_key = known_time and word not in ("online", "offline") and not isinstance(child, bool)
            segment = key if known_time or word in _FRIEND_FIELDS else "*"
            visit(child, f"{path}.{segment}" if path else segment, depth + 1, time_key)

    visit(data, "", 0)
    lines = ["星趴好友诊断 · 第 1 页（脱敏）"]
    summary = _friend_time_summary(first(data, "friends"))
    if candidates:
        heading = "疑似上线/离线字段（含义待核实）："
    elif not first(data, "friends"):
        heading = "本页没有可检查的好友记录。"
    else:
        heading = "本页未识别到上线或离线时间字段。"
    for line in [*summary, heading, *sorted(candidates), "其他结构（* 表示隐藏字段名）：", *sorted(fields)]:
        if sum(map(len, lines)) + len(lines) + len(line) > 1120:
            truncated = True
            break
        lines.append(line)
    if truncated:
        lines.append("仅检查或展示部分结构。")
    return "\n".join(lines)


def score_diagnostic(raw, players):
    """Describe coverage without logging values, arbitrary keys or player identifiers."""
    allowed = {*METRICS, *SNAKE_KEYS.values(), *RATING_KEYS, "transferGold",
               "kill", "kills", "deathCount", "deaths", "damage", "damageTaken",
               "healing", "heal", "finishAchieve", "battleStats", "statistics"}
    allowed.discard("gold")  # Top-level balance is not cumulative gold.
    containers = {"data", "recordData", "record", "fightRecord", "detail", "room",
                  "players", "Players", "playerList", "playerData", "playerInfos",
                  "playerRecords", "playerDatas", "hero", "stats", "achieve", "cond"}
    found = set()
    remaining = 4096
    truncated = False

    def inspect(obj, path="", depth=0):
        nonlocal remaining, truncated
        if depth > 10 or remaining <= 0:
            truncated = True
            return
        remaining -= 1
        if isinstance(obj, list):
            for child in obj:
                if remaining <= 0:
                    break
                inspect(child, path + "[]", depth + 1)
        elif isinstance(obj, dict):
            for key, child in obj.items():
                if remaining <= 0:
                    break
                segment = key if key in allowed or key in containers else "*"
                field = f"{path}.{segment}" if path else segment
                if key in allowed or (key == "gold" and path.endswith("cond")):
                    found.add(field + ":" + type(child).__name__)
                inspect(child, field, depth + 1)

    inspect(raw)
    count = len(players)
    ratings = sum(p["score"] is not None for p in players)
    coverage = "、".join(f"{label} {sum(key in p['stats'] for p in players)}/{count}"
                        for key, label in METRICS.items())
    if ratings or any(p["stats"] for p in players):
        summary = "已识别评分相关数据，以下为各项有数据的人数。"
    elif found:
        summary = "发现候选字段，但未匹配到队员的有效数值，请核对字段位置和类型。"
    else:
        summary = "未发现已知评分或战斗统计字段。星级和星币余额不用于计算评分。"
    paths = "、".join(sorted(found)[:10])[:700] or "无"
    if truncated or remaining <= 0 or len(found) > 10 or len(paths) == 700:
        paths += "（仅显示部分结构）"
    return (f"星趴评分诊断 · {count} 名队员\n{summary}\n"
            f"个人评分 {ratings}/{count} · {coverage}\n候选字段及类型：{paths}")


def _rating(value):
    # Ratings may be decimal strings. Keep counters, IDs and levels integer-only.
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,10}(?:[.][0-9]{1,12})?", value):
        value = float(value)
    if type(value) in (int, float) and 0 <= value < 1e10 and math.isfinite(value):
        return value
    return None


def first(obj, *keys, default=None):
    if isinstance(obj, dict):
        for key in keys:
            if key in obj:
                return obj[key]
    return default


def clean(value, default="—", *, max_len=80):
    if not isinstance(value, (str, int, float)) or isinstance(value, bool):
        return default
    return " ".join(str(value).split())[:max_len] or default


def number(value):
    if type(value) is int and 0 <= value <= 2**64 - 1:
        return value
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,20}", value):
        return int(value)
    return None


def required_uid(value):
    if isinstance(value, str) and re.fullmatch(r"[1-9][0-9]{0,19}", value):
        if int(value) <= 2**64 - 1:
            return value
    raise ValueError("请输入有效的游戏 UID（正整数）。")


def _registration_date(raw):
    """Parse only account timestamps. Reject placeholders, durations and future times."""
    if type(raw) not in (str, int, float):
        return None
    text = str(raw).strip()
    if not text or len(text) > 48:
        return None
    try:
        numeric = re.fullmatch(r"([0-9]{10}|[0-9]{13}|[0-9]{16}|[0-9]{19})(?:\.0+)?", text)
        if numeric:
            stamp = datetime.fromtimestamp(int(numeric[1][:10]), CST)
        elif re.fullmatch(r"[0-9]{14}", text):
            stamp = datetime.strptime(text, "%Y%m%d%H%M%S").replace(tzinfo=CST)
        else:
            iso = text.replace("/", "-").removesuffix("Z") + ("+00:00" if text.endswith("Z") else "")
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}(?:[ T]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:[+-]\d{2}:\d{2})?)?", iso):
                return None
            stamp = datetime.fromisoformat(iso)
            stamp = stamp.astimezone(CST) if stamp.tzinfo else stamp.replace(tzinfo=CST)
        if stamp.year < 2001 or stamp > datetime.now(CST):
            return None
        return stamp.strftime("%Y-%m-%d" if len(text) == 10 and not numeric else "%Y-%m-%d %H:%M:%S")
    except (ValueError, OverflowError, OSError):
        return None


def registration_time(uid, *profiles):
    """Never descend into guild, friend, login or match timestamps."""
    sources = []
    for profile in profiles:
        if not isinstance(profile, dict):
            continue
        for source in [profile, *(profile.get(k) for k in (
                "playerInfo", "PlayerInfo", "baseInfo", "account", "player", "statistics", "statistic"))]:
            if not isinstance(source, dict):
                continue
            returned = first(source, "playerId", "player_id", "uid")
            if returned is not None and number(returned) != int(uid):
                continue
            sources.append({k.lower().replace("_", ""): v for k, v in source.items() if isinstance(k, str)})
    for key in ("registertime", "registrationtime", "regtime", "registeredat", "registerat",
                "registerdate", "regdate", "accountcreatetime", "playercreatetime", "createtime", "createdat"):
        for source in sources:
            if key in source and (parsed := _registration_date(source[key])):
                return parsed
    return None


_LIKE_KEYS = ("likecount", "praisecount", "likenum", "thumbupcount", "thumbsupcount",
              "praisenum", "receivedlikecount", "receivedlikes", "likedcount")
_LIKE_GROUPS = ("statistic", "statistics", "playerStatistics", "baseInfo", "playerInfo")


def profile_likes(profile, display):
    """Only read counters on the target, never awards, recent players or guilds."""
    # player_display unwraps showData. Its praiseNum is authoritative, including zero.
    if (count := number(display.get("praiseNum"))) is not None:
        return count
    for obj in (display, profile):
        for group in (*_LIKE_GROUPS, None):
            src = obj.get(group) if group else obj
            if not isinstance(src, dict):
                continue
            fields = {k.lower().replace("_", ""): v for k, v in src.items() if isinstance(k, str)}
            for key in _LIKE_KEYS:
                if (count := number(fields.get(key))) is not None:
                    return count
    return None


def like_diagnostic(raw):
    """Only emit whitelisted schema fragments; never echo values or arbitrary keys."""
    safe = {*_LIKE_GROUPS, "PlayerInfo", "showPlayer", "showData", "data", "social",
            "profile", "info", "record", "player", "guild", "count", "total", "num"}
    candidate = re.compile(
        r"(?:is|total|get|received|receive|be|player|my|has)?"
        r"(?:likes?|liked|praise|praised|thumbs?up|zan|favour|favor|admire|laud|support|applaud)"
        r"(?:count|num|number|times|total|info|data|list|value|amount|cnt|s)?")
    found = set()
    budget = 1500
    truncated = False

    def visit(obj, path, depth, parent=False):
        nonlocal budget, truncated
        if not isinstance(obj, (dict, list)):
            return
        if depth >= 6:
            truncated = True
            return
        entries = obj.items() if isinstance(obj, dict) else (("[]", item) for item in obj[:2])
        for key, value in entries:
            if budget <= 0:
                truncated = True
                return
            budget -= 1
            if not isinstance(key, str):
                continue
            normalized = key.lower().replace("_", "")
            match = len(key) <= 40 and candidate.fullmatch(normalized)
            child = path + [key if match or key in safe or key == "[]" else "*"]
            if match or (parent and key in ("count", "total", "num")):
                kind = type(value).__name__
                state = "有效整数" if number(value) is not None else "非有效整数"
                found.add(".".join(child) + f"：{kind}（{state}）")
            visit(value, child, depth + 1, bool(match))

    visit(raw, [], 0)
    summary = "；".join(sorted(found)[:6]) or "未发现已知点赞候选字段"
    if truncated or len(found) > 6:
        summary += "（部分结构已省略）"
    return summary


def player_info(data, uid):
    p = first(data, "PlayerInfo", "playerInfo", default=data)
    returned = number(first(p, "playerId", "player_id"))
    if returned != int(uid):
        raise ApiError("未找到该 UID，或接口返回的玩家与查询不符。")
    return p


def player_display(data, uid):
    p = first(data, "showData", "showPlayer", default=data)
    if not isinstance(p, dict):
        raise ApiError("游戏未返回玩家展示资料。")
    returned = first(p, "player_id", "playerId")
    if returned is not None and number(returned) != int(uid):
        raise ApiError("接口返回的玩家与查询不符。")
    return p


def account_profile(data):
    account = first(data, "account")
    player = first(data, "player")
    uid = number(first(account, "playerId"))
    if not uid or not isinstance(player, dict):
        raise ApiError("游戏未返回有效登录资料。")
    return str(uid), clean(first(account, "nick")), player


def friend_is_online(row):
    online = first(row, "isOnline")
    return online is True or (online is not False and bool(number(first(row, "roomId", "room_id"))))


def friend_sort_key(row, now):
    """Online first, then descending exact logout time; ties retain API order."""
    if friend_is_online(row):
        return (0, 0)
    if first(row, "isOnline") is False:
        stamp = _offline_seconds(first(row, "offlineTime"), now)
        if stamp is not None:
            return (1, -stamp)
        return (3, 0)
    return (2, 0)


def friend_status(row, now):
    """Use offlineTime only for explicitly offline friends; it is not a login time."""
    if first(row, "isOnline") is not False:
        return offline_status(row)
    stamp = _offline_seconds(first(row, "offlineTime"), now)
    if stamp is None:
        return "离线 · 暂无记录"
    elapsed = now - stamp
    for seconds, unit in ((86400, "天"), (3600, "小时"), (60, "分钟")):
        if elapsed >= seconds:
            return f"{elapsed // seconds} {unit}前下线"
    return "刚刚下线"


def offline_status(data):
    state = clean(first(data, "state"), "")
    if number(first(data, "roomId", "room_id")):
        count = number(first(data, "playerCount"))
        return "在房间" + (f" · {count} 人" if count else "")
    if first(data, "isOnline") is False:
        return "离线"
    if first(data, "isOnline") is True:
        return "忙碌" if first(data, "isBusy") is True else "在线"
    return state if state and state != "none" else "状态未返回"


def time_label(value):
    if not value:
        return "时间未返回"
    try:
        return datetime.fromtimestamp(value, CST).strftime("%m-%d %H:%M")
    except (OverflowError, OSError, ValueError):
        return "时间未返回"


def match_players(item):
    for key in ("players", "playerList", "playerData", "playerInfos", "playerRecords", "playerDatas", "data"):
        rows = item.get(key)
        if isinstance(rows, dict):
            nested = first(rows, "players", "playerList", "playerData", "playerInfos")
            if nested:
                rows = nested
            elif "playerId" in rows or "player_id" in rows:
                rows = [rows]
        if isinstance(rows, dict):
            rows = list(rows.values())
        if isinstance(rows, list):
            valid = [entry for entry in rows if isinstance(entry, dict) and any(
                k in entry for k in ("playerId", "player_id", "heroId", "hero", "name", "nick", "stats"))]
            if valid:
                return valid
    return []


def outcome(source):
    for key in ("isWin", "win", "is_win", "isVictory", "victory"):
        value = str(first(source, key)).strip().lower()
        if value in ("true", "1", "win", "victory"):
            return "胜利"
        if value in ("false", "0", "lose", "loss", "defeat"):
            return "失败"
    result = str(first(source, "result", "fightResult", "gameResult")).lower()
    if result in ("win", "victory", "胜利"):
        return "胜利"
    if result in ("lose", "loss", "defeat", "失败", "战败"):
        return "失败"
    return None


def merge_match(summary, detail):
    """Join only the same game, retaining richer fields and the current API index."""
    if summary["replay"] and detail["replay"] and summary["replay"] != detail["replay"]:
        raise ApiError("近期战绩已刷新，请重新打开战绩列表后再选单局。")
    merged = dict(summary)
    for field in ("time", "replay"):
        merged[field] = detail[field] or summary[field]
    for field, unknown in (("hero", "角色未返回"), ("map", "地图未返回")):
        if detail[field] != unknown and not (field == "map" and detail[field] in MODES.values()
                                             and summary[field] != unknown):
            merged[field] = detail[field]
    if detail["rank"] != "结果未返回" and not (
            summary.get("outcome_source") == "explicit" and detail.get("outcome_source") != "explicit"):
        merged["rank"] = detail["rank"]
        merged["outcome_source"] = detail.get("outcome_source")
    for field in ("hero_id", "gave_up", "balance"):
        if detail.get(field) is not None:
            merged[field] = detail[field]
    if detail["players"] and len(detail["players"]) >= len(summary["players"]):
        merged["players"] = detail["players"]
    return merged


def record_summary(item, hero_name, map_names=None):
    map_id = number(first(item, "mapId", "map_id"))
    mode = MODES.get(str(first(item, "mapType", "map_type")))
    hero = first(item, "heroId", "hero_id")
    rank = number(first(item, "rank"))
    replay = number(first(item, "replayId", "replay_id"))
    played = number(first(item, "time", "finishTime")) or 0
    if played >= 10**12:
        played //= 1000
    details = match_players(item)
    target = item.get("_target")
    own = next((p for p in details if target and number(first(p, "playerId", "player_id")) == target), {})
    if own:
        hero = hero or first(own, "heroId", "hero_id") or first(own.get("hero"), "heroId", "hero_id")
        rank = rank or number(first(own, "rank"))
        mode = mode or MODES.get(str(first(own, "mapType")))
    result = outcome(own) or outcome(item)
    source = "explicit" if result else None
    if not result and mode == "合作挑战":
        if first(own, "isGiveUp", default=item.get("isGiveUp")) is True:
            result, source = "已放弃", "explicit"
        elif rank == 1:
            result, source = "胜利", "coop_rank"
        elif rank == 2:
            result, source = "失败", "coop_rank"
        elif rank is not None:
            result, source = f"结算码 {rank}", "coop_rank"
    map_label = (map_names or {}).get(map_id) or MAP_NAMES.get(map_id, mode or "地图未返回")
    return {
        "replay": str(replay) if replay else "",
        "time": played,
        "index": number(first(item, "index")),
        "map": clean(first(item, "mapName", "map_name"), map_label),
        "hero": hero_name(hero) if number(hero) else "角色未返回",
        "hero_id": number(hero),
        "gave_up": first(own, "isGiveUp", default=item.get("isGiveUp")),
        "balance": number(first(own, "gold", default=item.get("gold"))),
        "rank": "第 " + str(rank) + " 名" if rank and mode == "标准对战" else (
            result or "结果未返回"
        ),
        "outcome_source": source,
        "players": player_rows(details, hero_name, item.get("achieve")),
    }


def recent_matches(display, hero_name, uid, map_names=None):
    records = first(display, "record", "records", default=[])
    if not isinstance(records, list) or any(not isinstance(item, dict) for item in records):
        raise ApiError("近期战绩的响应格式未识别。")
    normalized = [record_summary({**item, "_target": int(uid)}, hero_name, map_names) for item in records[:10]]
    if normalized:
        name = clean(first(display, "name", "nick"), "")
        level = number(first(display, "lv", "level", "playerLevel"))
        if name:
            for record in normalized:
                record["owner"] = name
        if level is not None:
            normalized[0]["owner_level"] = level
        if isinstance(display.get("isOnline"), bool):
            normalized[0]["status"] = offline_status(display)
    if normalized and all(r["index"] is not None and r["index"] <= 9 for r in normalized):
        indices = {r["index"] for r in normalized}
    else:
        indices = set()
    if len(indices) != len(normalized):
        for index, record in enumerate(normalized):
            record["index"] = index
    return normalized


def player_rows(raw_players, hero_name, achievements=None):
    if not isinstance(raw_players, (list, dict)):
        return []
    players = []
    for item in list(raw_players.values() if isinstance(raw_players, dict) else raw_players)[:4]:
        if not isinstance(item, dict):
            continue
        hero = first(item, "heroId", "hero_id")
        nested = first(item, "hero", default={})
        uid = number(first(item, "playerId", "player_id", default=first(nested, "playerId", "player_id")))
        sources = [src for obj in (item, nested)
                   for src in (first(obj, "stats"), first(obj, "achieve"), obj)
                   if isinstance(src, dict)]
        # Some settlement envelopes separate the player list from UID-keyed metrics.
        if uid and isinstance(achievements, dict):
            extra = achievements.get(str(uid))
            if isinstance(extra, dict) and number(first(extra, "playerId", "player_id", default=uid)) == uid:
                sources.append(extra)

        def metric(*keys, parse=number):
            return next((n for src in sources for key in keys
                         if (n := parse(src.get(key))) is not None), None)

        # ConditionalInfo has its own gold and transfer counters. A player's
        # top-level gold is the current balance, not a cumulative statistic.
        cond = first(nested, "cond", default=first(item, "cond"))
        stats = {}
        for key in METRICS:
            value = metric(key, SNAKE_KEYS[key])
            if value is None and isinstance(cond, dict):
                alias = COND_KEYS.get(key, key)
                value = number(first(cond, alias, SNAKE_KEYS[alias], key, SNAKE_KEYS[key]))
            if value is not None:
                stats[key] = value

        hero = hero or first(nested, "hero_id", "heroId")
        stars = number(first(item, "heroStar", "star", default=first(item.get("hero"), "star")))
        if stars is None and "playerLevel" in item:
            stars = number(item.get("lv"))
        players.append({
            "name": clean(first(item, "name", "nick"), f"{len(players) + 1} 号玩家"),
            "hero": hero_name(hero) if number(hero) else "",
            "hero_id": number(hero),
            "stats": stats,
            "score": metric(*RATING_KEYS, parse=_rating),
            "gold": number(first(item, "gold", default=first(first(item, "hero"), "gold"))),
            "rank": number(first(item, "rank")),
            "slot": number(first(item, "slot")),
            "level": number(first(item, "playerLevel", "lv")),
            "uid": uid,
            "stars": stars,
        })
    return players


def detail_match(data, hero_name, uid=None, map_names=None):
    if isinstance(data, list):
        data = {"players": data}
    if not isinstance(data, dict):
        raise ApiError("未获取到该局战绩。")
    record = dict(data)
    for key in ("record", "recordData", "fightRecord", "detail", "data"):
        inner = record.get(key)
        if isinstance(inner, list) and inner and not record.get("players"):
            record["players"] = inner
        elif isinstance(inner, dict) and any(k in inner for k in
                ("playerId", "replayId", "players", "data", "playerList", "playerData", "playerInfos",
                 "playerRecords", "playerDatas", "isWin", "win")):
            record.update(inner)
    player_id = number(first(record, "playerId", "player_id"))
    if uid is not None and player_id and int(uid) != player_id:
        raise ApiError("接口返回的战绩与查询 UID 不符。")
    if player_id and not match_players(record):
        record["players"] = [dict(record)]
    record["_target"] = int(uid) if uid is not None else None
    normalized = record_summary(record, hero_name, map_names)
    known = [p["uid"] for p in normalized["players"] if p["uid"]]
    if uid and known and len(known) == len(normalized["players"]) and int(uid) not in known:
        raise ApiError("对局队员与查询 UID 不符。")
    if not normalized["replay"] and not normalized["players"] and normalized["rank"] == "结果未返回":
        raise ApiError("接口未返回可识别的单局详情。")
    return normalized


def room_players(data, hero_name):
    room = first(data, "room", "roomState", default=data)
    mode = first(room, "mode", "mapType", "map_type", "gameMode")
    state = first(room, "state")
    if state is not None and str(state).lower() not in ("25", "running"):
        raise ApiError("该房间当前没有进行中的对局。")
    if str(mode).lower() not in ("2", "4", "pve", "coop", "co-op", "合作挑战", "合作挑战模式"):
        raise ApiError("这局未确认是可观战的合作挑战。")
    raw_players = first(room, "players", "Players")
    if not isinstance(raw_players, (dict, list)) or not 1 <= len(raw_players) <= 4:
        raise ApiError("观战接口未返回有效的玩家列表。")
    entries = []
    players = list(raw_players.values() if isinstance(raw_players, dict) else raw_players)
    players.sort(key=lambda item: number(first(item, "slot")) or 0)
    for i, player in enumerate(players):
        hero = first(player, "hero", default={})
        hero_id = first(hero, "heroId", "hero_id", default=first(player, "heroId"))
        cards = first(hero, "cards", default=first(player, "cards"))
        if cards is None and number(first(hero, "cardCount", default=first(player, "count"))) == 0:
            cards = []
        hand = None
        if isinstance(cards, list) and len(cards) <= 100:
            ids = [number(first(card, "cardId", "id") if isinstance(card, dict) else card)
                   for card in cards]
            if all(ids):
                hand = ids
        entries.append({
            "name": clean(first(player, "nick", "name"), f"{i + 1} 号玩家"),
            "hero": hero_name(hero_id) if number(hero_id) else "",
            "hand": hand,
        })
    return room, entries


def role_cards(card_data):
    if not isinstance(card_data, (dict, list)):
        raise ApiError("登录接口未返回可用的角色场次。")
    cards = card_data.items() if isinstance(card_data, dict) else ((None, c) for c in card_data)
    counts = {}
    for key, card in cards:
        role = number(first(card, "heroId", "roleId", "defId", default=key))
        games = number(first(card, "fightCount"))
        if isinstance(card, dict) and role and games is not None:
            counts[str(role)] = card
    if not counts and card_data:
        raise ApiError("角色场次的响应格式未识别。")
    return counts


def role_fight_counts(card_data):
    return {key: number(card["fightCount"]) for key, card in role_cards(card_data).items()}


def has_pve_potential(card):
    """The card's top-level isBreakThrough is independent of PvE talents."""
    talents = first(card.get("pveStrengthen"), "talent")
    return isinstance(talents, list) and any(number(item) for item in talents)


def role_level(card):
    """A zero placeholder must not mask a populated PvE or secondary level."""
    pve = number(first(card.get("pveStrengthen"), "level"))
    if pve is not None:
        return pve
    seen_zero = False
    for key in ("pveLevel", "pveLv", "coopLevel", "challengeLevel", "pve_level", "pve_lv",
                "level", "lv", "heroLevel", "roleLevel", "heroLv", "roleLv", "hero_level", "role_level"):
        value = number(card.get(key))
        if value:
            return value
        seen_zero |= value == 0
    return 0 if seen_zero else None
