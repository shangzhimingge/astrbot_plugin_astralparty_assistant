"""Shared local poster system for drafts and query reports."""
import asyncio
import base64
import hashlib
import io
import os
import tempfile
import time
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

from .draft import MODES, describe, role_label
from .feeds import read_resource, trusted_avatar_url

ROOT = Path(__file__).parent
ASSET_ROOT = ROOT / "data" / "avatars"
TEMPLATE_PATH = ROOT / "templates" / "party.html"
INK = "#192944"
GRAY = "#586981"
ROSE = "#C43362"
PINK = "#FF759D"
LINE = "#E6E8F0"
PAPER = "#F6F5F9"
WHITE = "#FFFFFF"


def download_avatar(url):
    if not trusted_avatar_url(url):
        raise ValueError("头像来源无效")
    return read_resource(url, 1024**2, 6)


def portrait(raw):
    with Image.open(io.BytesIO(raw)) as photo:
        if photo.width * photo.height > 4096**2:
            raise ValueError("头像过大")
        return ImageOps.fit(photo.convert("RGBA"), (176, 176))


class AvatarCache:
    def __init__(self, directory):
        self.cache_dir = Path(directory)
        self.cooldown = {}
        self.capacity = asyncio.Semaphore(3)

    def _load(self, hero):
        uid, url = hero["id"], hero.get("avatar_url", "")
        if not uid.isdecimal():
            return ""
        local = ASSET_ROOT / (uid + ".png")
        try:
            if local.is_file():
                png = local.read_bytes()
            elif trusted_avatar_url(url) and self.cooldown.get(url, 0) <= time.monotonic():
                target = self.cache_dir / (hashlib.sha256(url.encode()).hexdigest() + ".png")
                if target.exists():
                    png = target.read_bytes()
                    try:
                        portrait(png)
                    except (OSError, ValueError, Image.DecompressionBombError):
                        target.unlink(missing_ok=True)
                if not target.exists():
                    photo = portrait(download_avatar(url))
                    self.cache_dir.mkdir(parents=True, exist_ok=True)
                    stream = io.BytesIO()
                    photo.save(stream, "PNG")
                    png = stream.getvalue()
                    target.write_bytes(png)
            else:
                return ""
            return "data:image/png;base64," + base64.b64encode(png).decode("ascii")
        except (ValueError, OSError, Image.DecompressionBombError):
            self.cooldown[url] = time.monotonic() + 300
            return ""

    async def get(self, hero):
        async with self.capacity:
            return await asyncio.to_thread(self._load, hero)


async def prepare_card(team, board, kind, avatars):
    meta = []
    if board:
        meta.extend([("地图", board["name"]), ("玩法", MODES[board["mode"]])])
    if team:
        meta.append(("队伍", f"{len(team)} 人"))
    if layout := describe(team):
        meta.append(("阵容", layout))
    portraits = await asyncio.gather(*(avatars.get(hero) for hero in team))
    slots = [dict(number="一二三四"[n] + "号位", name=h["name"], title=h.get("title", ""),
                  role=role_label(h), avatar=portraits[n]) for n, h in enumerate(team)]
    titles = {"map": "探索地图", "team": "四人阵容", "random": "本局作战计划", "character": "今日角色"}
    return dict(title=titles[kind], metadata=meta, slots=slots)


def find_font(custom=""):
    roots = [custom, Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts/msyh.ttc",
             "/System/Library/Fonts/PingFang.ttc", "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
             "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc", "/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc"]
    for path in roots:
        if path and Path(path).is_file():
            return str(path)
    raise OSError("未发现中文字体")


class Sheet:
    def __init__(self, font, width, height, title, subtitle, *, with_portrait=False):
        self.font = font
        self.image = Image.new("RGB", (width, height), PAPER)
        self.pen = ImageDraw.Draw(self.image)
        self.face = lru_cache(24)(lambda size: ImageFont.truetype(font, size))
        self.box(28, 26, width - 56, 154)
        if not with_portrait:
            self.pen.rounded_rectangle((56, 58, 66, 111), 5, fill=PINK)
        title_x, subtitle_x = (174, 174) if with_portrait else (88, 58)
        self.text(title_x, 82, title, 43, INK, width - title_x - 66, bold=True)
        self.text(subtitle_x, 140, subtitle, 26, GRAY, width - subtitle_x - 57)
        self.text(width//2, height-34, "吉星派对助手    /    ASTRAL PARTY", 21, GRAY, anchor="mm")

    def box(self, x, y, w, h, color=WHITE, edge=LINE):
        self.pen.rounded_rectangle((x, y, x+w, y+h), 24, fill=color, outline=edge, width=2)

    def text(self, x, y, value, size=26, color=INK, width=600, anchor="lm", bold=False):
        face = self.face(size)
        value = str(value).replace("\n", " ")[:150]
        if face.getlength(value) > width:
            lo, hi = 0, len(value)
            while lo < hi:
                n = (lo + hi + 1)//2
                if face.getlength(value[:n]+"…") <= width:
                    lo = n
                else:
                    hi = n-1
            value = value[:lo]+"…"
        self.pen.text((x,y), value, font=face, fill=color, anchor=anchor, stroke_width=int(bold))

    def export(self, folder):
        return export_png(self.image, folder)


def export_png(image, folder):
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=folder, suffix=".png", delete=False) as out:
        try:
            image.save(out, "PNG")
            return out.name
        except Exception:
            out.close()
            Path(out.name).unlink(missing_ok=True)
            raise


def render_card(data, output_dir, font_path=""):
    entries = data["slots"]
    columns = 2 if len(data["metadata"]) == 4 else 3
    start = 326 if len(data["metadata"]) > 3 else 266
    sheet = Sheet(find_font(font_path), 960, start + 90 + 248 * len(entries), data["title"], "地图与阵容抽取")
    for n, (k, v) in enumerate(data["metadata"]):
        x, y = 48 + (n % columns) * (888 // columns), 216 + 60 * (n // columns)
        sheet.text(x, y, k, 23, ROSE)
        sheet.text(x + 64, y, v, 27, width=888 // columns - 72)
    for i, slot in enumerate(entries):
        top = start + i * 248
        sheet.box(36, top, 888, 226)
        sheet.pen.ellipse((61, top + 20, 247, top + 206), fill="#FFDFE9")
        if slot["avatar"]:
            photo = portrait(base64.b64decode(slot["avatar"].split(",")[1]))
            mask = Image.new("L", photo.size)
            ImageDraw.Draw(mask).ellipse((0, 0, 175, 175), fill=255)
            image = Image.new("RGB", photo.size, "#FFDFE9")
            image.paste(photo, mask=photo)
            sheet.image.paste(image, (66, top + 25), mask)
        else:
            sheet.text(126, top + 105, slot["name"][:1], 54, ROSE)
        sheet.text(282, top + 57, slot["number"] + "   /   " + (slot["role"] or "自由"), 26, ROSE)
        sheet.text(280, top + 117, slot["name"], 44, width=600)
        sheet.text(282, top + 177, slot["title"], 27, GRAY, 600)
    return sheet.export(output_dir)


def render_query_card(title, subtitle, rows, output_dir, font_path=""):
    font = find_font(font_path)
    face = ImageFont.truetype(font, 26)
    blocks = []
    y = 202
    for key, value in rows:
        lines = []
        for part in str(value).splitlines():
            line = ""
            # Wrap whole card names with their quantities; split only overlong tokens.
            tokens = part.split("、") if title == "星趴实时手牌" else [part]
            for token in tokens:
                if line and face.getlength(line + "、" + token) > 804:
                    lines.append(line)
                    line = ""
                if line:
                    line += "、"
                for char in token:
                    if face.getlength(line + char) > 804:
                        lines.append(line)
                        line = ""
                    line += char
            lines.append(line)
        blocks.append((y, key, lines))
        y += 112 + 40 * len(lines)
        if y > 12000:
            raise ValueError("内容过长，使用分段文字")
    sheet = Sheet(font, 960, y + 54, title, subtitle)
    for top, key, lines in blocks:
        sheet.box(28, top, 904, 92 + len(lines)*40)
        sheet.text(72, top + 40, key, 29, ROSE, 810, bold=True)
        for i, line in enumerate(lines):
            sheet.text(72, top + 89 + 40*i, line, 26, width=810)
    return sheet.export(output_dir)
