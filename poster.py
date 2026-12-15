"""Shared local poster system for drafts and query reports."""
import asyncio
import base64
import hashlib
import io
import os
import tempfile
import time
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

from .draft import MODES, describe, role_label
from .feeds import read_resource, trusted_avatar_url

ROOT = Path(__file__).parent
ASSET_ROOT = ROOT / "data" / "avatars"
TEMPLATE_PATH = ROOT / "templates" / "party.html"
INK, SEA, GOLD, PAPER = "#143449", "#006D72", "#FBC56B", "#F0F5F4"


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


async def prepare_card(team, board, kind, avatars, difficulty=""):
    meta = []
    if board:
        meta.extend([("地图", board["name"]), ("玩法", MODES[board["mode"]])])
    if difficulty:
        meta.append(("难度", difficulty))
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
    def __init__(self, font, height, title):
        self.font = font
        self.image = Image.new("RGB", (960, height), PAPER)
        self.pen = ImageDraw.Draw(self.image)
        self.pen.rectangle((0, 0, 960, 172), fill=INK)
        self.label(48, 40, "ASTRAL PARTY     /     ASSISTANT", 22, GOLD)
        self.label(46, 106, title, 48, "white")

    def label(self, x, y, value, size, color=INK, width=860):
        face = ImageFont.truetype(self.font, size)
        value = str(value).replace("\n", " ")[:120]
        if face.getlength(value) > width:
            while value and face.getlength(value + "…") > width:
                value = value[:-1]
            value += "…"
        self.pen.text((x, y), value, fill=color, font=face, anchor="lm")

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
    sheet = Sheet(find_font(font_path), 366 + 248 * len(entries), data["title"])
    for n, (k, v) in enumerate(data["metadata"]):
        x, y = 48 + (n % 3) * 296, 216 + 60 * (n // 3)
        sheet.label(x, y, k, 23, SEA)
        sheet.label(x + 64, y, v, 27, width=224)
    for i, slot in enumerate(entries):
        top = 326 + i * 248
        sheet.pen.rounded_rectangle((36, top, 924, top + 226), 32, fill="white")
        sheet.pen.ellipse((66, top + 25, 242, top + 201), fill="#D4EFEA")
        if slot["avatar"]:
            photo = portrait(base64.b64decode(slot["avatar"].split(",")[1]))
            mask = Image.new("L", photo.size)
            ImageDraw.Draw(mask).ellipse((0, 0, 175, 175), fill=255)
            image = Image.new("RGB", photo.size, "#D4EFEA")
            image.paste(photo, mask=photo)
            sheet.image.paste(image, (66, top + 25), mask)
        else:
            sheet.label(126, top + 105, slot["name"][:1], 54, SEA)
        sheet.label(282, top + 57, slot["number"] + "   /   " + (slot["role"] or "自由"), 26, SEA)
        sheet.label(280, top + 117, slot["name"], 44, width=600)
        sheet.label(282, top + 177, slot["title"], 27, "#58717B", 600)
    return sheet.export(output_dir)


def render_query_card(title, subtitle, rows, output_dir, font_path=""):
    font = find_font(font_path)
    face = ImageFont.truetype(font, 26)
    blocks = []
    y = 262
    for key, value in rows:
        lines = []
        for part in str(value).splitlines():
            line = ""
            for char in part:
                if face.getlength(line + char) > 804:
                    lines.append(line)
                    line = ""
                line += char
            lines.append(line)
        blocks.append((y, key, lines))
        y += 112 + 40 * len(lines)
        if y > 12000:
            raise ValueError("内容过长，使用分段文字")
    sheet = Sheet(font, y + 32, title)
    sheet.label(46, 214, subtitle, 26, SEA)
    for top, key, lines in blocks:
        sheet.pen.rounded_rectangle((36, top, 924, top + 92 + len(lines)*40), 22, fill="white")
        sheet.label(72, top + 40, key, 29, SEA, 810)
        for i, line in enumerate(lines):
            sheet.label(72, top + 89 + 40*i, line, 26, width=810)
    return sheet.export(output_dir)
