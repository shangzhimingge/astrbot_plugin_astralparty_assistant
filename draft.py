"""Party selection: sample nested eligibility pools from narrowest to widest."""
import random
import re
import unicodedata
from dataclasses import dataclass
from itertools import groupby

# short code, display label, accepted input
POSITIONS = {
    "support": ("辅", "辅助", "奶 辅 辅助"),
    "attack": ("攻", "攻击输出", "攻 攻击"),
    "card": ("卡", "卡牌输出", "卡 卡牌"),
    "damage": ("C", "输出", "c 输出"),
    "tank": ("坦", "生存", "坦 坦克 生存 t"),
    "any": ("任", "自由", "任 任意 自由 随机"),
}
WORDS = {term: key for key, (_, _, terms) in POSITIONS.items() for term in terms.split()}
MODES = {"pve": "合作挑战", "pvp": "标准对战", "limited": "限时玩法", "all": "全部"}
MODE_KEYS = {"合作": "pve", "对战": "pvp", "限时": "limited", "全部": "all"}
MODE_KEYS.update({k: k for k in MODES})


class CatalogError(ValueError):
    pass


class CompositionError(CatalogError):
    pass


def parse_composition(text):
    raw = unicodedata.normalize("NFKC", text).lower().strip()
    if not raw:
        return ()
    if len(raw) > 80:
        raise CompositionError("阵容参数过长")
    parts = re.split(r"([1-4])", re.sub(r"[\s+，,、]", "", raw))
    if parts[0] or len(parts) == 1:
        raise CompositionError("请按人数和定位填写，例如 2辅2c")
    slots = []
    for count, word in zip(parts[1::2], parts[2::2]):
        if word not in WORDS:
            raise CompositionError("未知定位，请使用辅、攻、卡、C、坦或任")
        slots.extend([WORDS[word]] * int(count))
    if len(slots) != 4:
        raise CompositionError("人数合计必须为4，例如 2辅2c")
    return tuple(slots)


def overrides(entries, *, strict=False):
    result = {}
    if not isinstance(entries, list) or len(entries) > 500:
        if strict:
            raise ValueError("手动定位应为最多 500 项的列表。")
        return result
    for line in entries:
        key, _, role = line.strip().partition(":") if isinstance(line, str) else ("", "", "")
        if not re.fullmatch(r"[0-9]{1,20}", key) or role not in POSITIONS or key in result:
            if strict:
                raise ValueError("每名角色只能指定一次有效定位，例如 130:support。")
            continue
        result[key] = role
    return result


def primary(hero):
    if "roles" in hero:
        return next((r for r in hero["roles"] if r in POSITIONS and r != "any"), None)
    scores = hero.get("role_scores")
    if scores and len(scores) == 4 and max(scores) > 0:
        index = max((2, 0, 1, 3), key=scores.__getitem__)
        return ("attack", "card", "support", "tank")[index]
    return None


def roles_for(hero, fallback=None):
    role = primary({**(fallback or {}), **hero})
    eligible = {"any"}
    if role:
        eligible.add(role)
    if role in ("attack", "card"):
        eligible.add("damage")
    return eligible


def draw_composition(pool, text, rng=random):
    order = parse_composition(text)
    remaining = {hero["id"]: hero for hero in pool}
    if not order:
        if len(remaining) < 4:
            raise CompositionError("已上线角色不足四人")
        return rng.sample(list(remaining.values()), 4)
    # Fixed roles are disjoint. Each broader pool loses a fixed number
    # of members regardless of which narrower candidates were picked.
    result = [None] * 4
    for i in sorted(range(4), key=lambda n: {"damage": 1, "any": 2}.get(order[n], 0)):
        role = order[i]
        ids = [key for key, hero in remaining.items() if role in roles_for(hero)]
        if not ids:
            raise CompositionError(f"无法组成该阵容：{POSITIONS[role][1]}候选不足")
        result[i] = dict(remaining.pop(rng.choice(ids)), assigned_role=role)
    return result


def role_label(hero):
    return POSITIONS[hero["assigned_role"]][1] if "assigned_role" in hero else ""


def describe(team):
    return "".join(f"{len(list(group))}{POSITIONS[key][0]}"
                   for key, group in groupby(c["assigned_role"] for c in team if "assigned_role" in c))


@dataclass(frozen=True)
class Round:
    kind: str
    heroes: tuple
    board: dict | None
    difficulty: str = ""

    def text(self):
        lines = []
        if self.board:
            lines.append(f"地图：{self.board['name']} · {MODES[self.board['mode']]}")
        if self.difficulty:
            lines.append("难度：" + self.difficulty)
        if lineup := describe(self.heroes):
            lines.append("阵容：" + lineup)
        for i, hero in enumerate(self.heroes, 1):
            label = " · ".join(filter(None, [hero.get("title"), hero["name"]]))
            role = role_label(hero)
            lines.append(f"{i}. {label}" + (f"（{role}）" if role else ""))
        return "\n".join(lines)


def plan(store, kind, *args):
    mode, lineup = None, []
    for word in " ".join(args).lower().split():
        if word in MODE_KEYS:
            if mode or kind == "team":
                raise CompositionError("仅地图或随机开局可指定一次模式")
            mode = MODE_KEYS[word]
        elif kind == "map":
            raise CatalogError("模式请选择合作、对战、限时或全部")
        else:
            lineup.append(word)
    heroes, board, difficulty = (), None, ""
    if kind == "character":
        heroes = (store.random_character(),)
    if kind in ("random", "team"):
        heroes = tuple(store.team(composition="".join(lineup)))
    if kind in ("map", "random"):
        board = store.random_map(mode or "pve")
        if kind == "random" and board["mode"] == "pve" and board.get("difficulties"):
            difficulty = random.choice(board["difficulties"])
    return Round(kind, heroes, board, difficulty)
