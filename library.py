"""Versioned snapshots, availability policy and transactional publication."""
import asyncio
import json
import random
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile

from .draft import CatalogError, MODE_KEYS, POSITIONS, draw_composition, overrides, primary
from .feeds import CHARACTER_URL, MAP_URL, ROLE_URL, parse_role_scores, parse_wiki, wiki_page

CST = timezone(timedelta(hours=8))
BUNDLED_PATH = Path(__file__).parent / "data" / "catalog.json"


def now_cst():
    return datetime.now(CST)


def load_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def atomic_save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        temp = Path(handle.name)
    try:
        temp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def valid_date(value):
    if isinstance(value, str) and re.fullmatch(r"[0-9]{12}", value):
        try:
            datetime.strptime(value, "%Y%m%d%H%M")
            return True
        except ValueError:
            pass
    return False


def valid_label(value):
    return isinstance(value, str) and 0 < len(value.strip()) <= 80 and value.isprintable()


def index(items):
    if not isinstance(items, list) or not items or len(items) > 500:
        raise CatalogError("图鉴列表为空")
    by_id = {}
    for item in items:
        if not isinstance(item, dict) or not all(valid_label(item.get(k))
                                                 for k in ("id", "name")) or item["id"] in by_id:
            raise CatalogError("图鉴条目无效或编号重复")
        by_id[item["id"]] = item
    return by_id


def validate(data):
    if not isinstance(data, dict) or data.get("schema_version") != 1:
        raise CatalogError("图鉴版本不匹配")
    try:
        stamp = datetime.fromisoformat(data["synced_at"])
        if stamp.tzinfo is None:
            raise ValueError
    except (KeyError, TypeError, ValueError) as exc:
        raise CatalogError("同步时间无效") from exc
    for hero in index(data.get("characters")).values():
        if not valid_date(hero.get("release_at")):
            raise CatalogError("角色上线时间无效")
        if not valid_label(hero.get("title")) or not isinstance(hero.get("avatar_url", ""), str):
            raise CatalogError("角色信息无效")
        rev = hero.get("role_revision", 0)
        if type(rev) is not int or rev < 0:
            raise CatalogError("定位修订号无效")
        roles = hero.get("roles", [])
        if not isinstance(roles, list) or any(not isinstance(r, str) or r not in POSITIONS for r in roles):
            raise CatalogError("角色定位无效")
        if "role_scores" in hero:
            values = hero["role_scores"]
            if not isinstance(values, list) or len(values) != 4 or any(type(v) is not int or v < 0 for v in values):
                raise CatalogError("职业分值无效")
    for board in index(data.get("maps")).values():
        if board.get("mode") not in ("limited", "pve", "pvp"):
            raise CatalogError("地图模式无效")
        if board.get("play_mode", "pve") not in ("pve", "pvp"):
            raise CatalogError("限时玩法无效")
        if "available_from" in board or "available_until" in board:
            a, b = board.get("available_from"), board.get("available_until")
            if not valid_date(a) or not valid_date(b) or a >= b:
                raise CatalogError("开放时间无效")
        levels = board.get("difficulties", [])
        if not isinstance(levels, list) or not all(valid_label(d) for d in levels):
            raise CatalogError("地图难度无效")
    return stamp


def reconcile(previous, candidate, scores):
    for field in ("characters", "maps"):
        old = index(previous[field])
        fresh = index(candidate[field])
        if old.keys() - fresh.keys():
            raise CatalogError("图鉴缺少已有条目，保留上一版")
        for key, new in fresh.items():
            prior = old.get(key, {})
            entry = {**prior, **new}
            if field == "characters":
                if prior.get("avatar_url") and "/thumb/" not in prior["avatar_url"] and "/thumb/" in new.get("avatar_url", ""):
                    entry["avatar_url"] = prior["avatar_url"]
                if prior.get("role_revision", 0) > new.get("role_revision", 0) and "roles" in prior:
                    entry.update(roles=prior["roles"], role_revision=prior["role_revision"])
                if key in scores:
                    entry["role_scores"] = scores[key]
                if "roles" not in entry and (position := primary(entry)):
                    entry["roles"] = [position]
            new.update(entry)
    validate(candidate)
    return candidate


def minute(moment):
    return (moment or now_cst()).astimezone(CST).strftime("%Y%m%d%H%M")


class CatalogStore:
    def __init__(self, path, config=None):
        self.config = config if config is not None else {}
        self.cache_path = Path(path)
        self.last_error = self.last_role_error = ""
        self.guard = asyncio.Lock()
        self.data = load_json(BUNDLED_PATH)
        bundled_at = validate(self.data)
        self.source = "内置"
        if self.cache_path.exists():
            try:
                saved = load_json(self.cache_path)
                if validate(saved) >= bundled_at:
                    self.data = reconcile(self.data, saved, {})
                    self.source = "缓存"
            except (OSError, ValueError) as exc:
                self.last_error = f"缓存读取失败：{exc}"

    def characters(self, now=None):
        at = minute(now)
        choices = overrides(self.config.get("role_overrides", []))
        result = []
        for hero in self.data["characters"]:
            if hero["release_at"] <= at:
                role = choices.get(hero["id"])
                result.append(dict(hero, roles=[] if role == "any" else [role]) if role else hero)
        return result

    def maps(self, mode="pve"):
        return [m for m in self.data["maps"] if m["mode"] == mode]

    def draw_maps(self, mode="pve", now=None):
        target = MODE_KEYS.get(mode.lower())
        if not target:
            raise CatalogError("模式请选择合作、对战、限时或全部")
        at = minute(now)
        pool = []
        for board in self.data["maps"]:
            category = board["mode"]
            if category == "limited" and not (board.get("available_from") and board["available_from"] <= at < board.get("available_until", "")):
                continue
            if target in ("all", category) or (category == "limited" and target == board.get("play_mode")):
                pool.append(board)
        return pool

    def random_character(self):
        pool = self.characters()
        if not pool:
            raise CatalogError("暂无已上线角色")
        return random.choice(pool)

    def team(self, composition=""):
        return draw_composition(self.characters(), composition)

    def random_map(self, mode="pve"):
        pool = self.draw_maps(mode)
        if not pool:
            raise CatalogError("暂无已确认开放的地图")
        return random.choice(pool)

    def status(self):
        return (f"{self.source}图鉴 · {self.data['synced_at']}\n"
                f"已上线 {len(self.characters())} 名角色，已定位 {sum(bool(primary(h)) for h in self.characters())} 名\n"
                f"开放 {len(self.draw_maps('all'))} 张地图：合作 {len(self.draw_maps())}，对战 {len(self.draw_maps('pvp'))}"
                + (f"\n{self.last_error}" if self.last_error else "")
                + (f"\n定位分值：{self.last_role_error}" if self.last_role_error else ""))

    async def refresh(self, fetch=wiki_page):
        if self.guard.locked():
            return "图鉴同步正在进行"
        async with self.guard:
            self.last_role_error = ""
            try:
                pages = await asyncio.gather(*(asyncio.to_thread(fetch, url)
                                               for url in (CHARACTER_URL, MAP_URL, ROLE_URL)),
                                             return_exceptions=True)
                for page in pages[:2]:
                    if isinstance(page, Exception):
                        raise page
                incoming = await asyncio.to_thread(parse_wiki, *pages[:2])
                incoming.update(schema_version=1, synced_at=now_cst().isoformat(),
                                sources=[CHARACTER_URL, MAP_URL], role_source=ROLE_URL,
                                role_score_order=["attack", "card", "support", "tank"])
                try:
                    if isinstance(pages[2], Exception):
                        raise pages[2]
                    scores = await asyncio.to_thread(parse_role_scores, pages[2])
                except (OSError, ValueError) as exc:
                    self.last_role_error = str(exc)
                    scores = {}
                candidate = reconcile(self.data, incoming, scores)
                await asyncio.to_thread(atomic_save, self.cache_path, candidate)
            except Exception as exc:
                self.last_error = f"图鉴更新失败：{exc}"
                return self.last_error
            self.data, self.source, self.last_error = candidate, "在线", ""
            return "图鉴更新成功\n" + self.status()
