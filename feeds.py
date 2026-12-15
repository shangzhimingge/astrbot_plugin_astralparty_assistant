"""Public wiki adapters. Authentication for the game service stays separate."""
import re
from urllib.parse import quote, urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from bs4 import BeautifulSoup

from .draft import CatalogError, CompositionError

BASE = "https://wiki.biligame.com/starengine/"
CHARACTER_URL, MAP_URL, ROLE_URL = (BASE + quote(slug) for slug in ("星趴角色图鉴", "星趴地图图鉴", "筹码"))
COLUMNS = ("角色", "攻击分值", "卡牌分值", "辅助分值", "生存分值")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def read_resource(url, limit, timeout):
    req = Request(url, headers={"User-Agent": "AstralPartyAssistant/1.7 (AstrBot)"})
    with build_opener(NoRedirect).open(req, timeout=timeout) as response:
        payload = response.read(limit + 1)
    if len(payload) > limit:
        raise OSError("资源超过限制")
    return payload


def wiki_page(url):
    return read_resource(url, 4 * 1024**2, 12).decode("utf-8")


def trusted_avatar_url(url):
    try:
        uri = urlsplit(url)
        return uri.scheme == "https" and uri.netloc == "patchwiki.biligame.com" and uri.path.startswith("/images/starengine/")
    except ValueError:
        return False


def parse_wiki(hero_page, map_page):
    roster, boards = {}, {}
    for node in BeautifulSoup(hero_page, "html.parser").select(".divsort[data-param1][data-param12]"):
        key, name, title, date = (node.get(f"data-param{i}", "").strip() for i in (1, 2, 3, 12))
        if not key.isdecimal() or not name:
            continue
        entry = dict(id=key, name=name, title=title, release_at=date)
        for img in node.select("img"):
            src = urljoin(BASE, img.get("data-src") or img.get("src", ""))
            if trusted_avatar_url(src):
                entry["avatar_url"] = src
                break
        if key in roster and roster[key] != entry:
            raise CatalogError("图鉴角色编号冲突")
        roster[key] = entry
    categories = {"合作挑战模式": "pve", "标准对战模式": "pvp", "限时玩法": "limited"}
    for row in BeautifulSoup(map_page, "html.parser").select("tr"):
        head = row.find(["th", "td"])
        mode = categories.get(head.get_text(strip=True)) if head else None
        if mode:
            for link in row.select("a[title]"):
                name = link["title"].strip()
                if name and ":" not in name and name == link.get_text(strip=True):
                    if name in boards and boards[name]["mode"] != mode:
                        raise CatalogError("图鉴地图分类冲突")
                    boards[name] = dict(id=name, name=name, mode=mode)
    if not roster or not boards:
        raise CatalogError("图鉴内容为空或页面结构已变化")
    return {"characters": list(roster.values()), "maps": list(boards.values())}


def parse_role_scores(page):
    scores = {}
    for table in BeautifulSoup(page, "html.parser").select("table"):
        rows = table.select("tr")
        if not rows or tuple(c.get_text(strip=True) for c in rows[0].select("th,td")) != COLUMNS:
            continue
        for row in rows[1:]:
            cells = row.select("td")
            img = row.select_one("img[alt]")
            if img and len(cells) == 5:
                match = re.search(r"UT Item Hero (\d+)\.png", img["alt"])
                values = [c.get_text(strip=True) for c in cells[1:]]
                if match and all(v.isdecimal() and len(v) <= 3 for v in values):
                    scores[match[1]] = list(map(int, values))
    if not scores:
        raise CompositionError("未找到职业分值表")
    return scores
