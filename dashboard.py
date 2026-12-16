"""Dashboard view models. Login always targets the dedicated Bot identity."""
import asyncio
import base64
import io
import secrets
import time
from functools import lru_cache

from PIL import Image, ImageOps

from .draft import POSITIONS, primary
from .poster import ASSET_ROOT
from .query_commands import LOGIN_TIMEOUT
from .query_models import account_profile


def png_uri(image):
    buf = io.BytesIO()
    image.save(buf, "PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


@lru_cache(maxsize=100)
def thumbnail(key):
    if not key.isdecimal():
        return ""
    try:
        with Image.open(ASSET_ROOT / f"{key}.png") as photo:
            square = ImageOps.fit(photo.convert("RGBA"), (96, 96), centering=(.5, .15))
            return png_uri(square.quantize(128))
    except OSError:
        return ""


def roster(data):
    return [{"id": hero["id"], "name": hero["name"], "title": hero["title"],
             "base": primary(hero) or "", "avatar": thumbnail(hero["id"])}
            for hero in data["characters"]]


def make_qr(url):
    import qrcode
    return png_uri(qrcode.make(url, box_size=6, border=4))


class Dashboard:
    def __init__(self, query):
        self.query = query
        self.ticket = None
        self.lock = asyncio.Lock()

    def account(self):
        try:
            return self.query.store.verified_uid(self.query.bot_id)
        except ValueError:
            return None

    async def snapshot(self):
        data = self.query.catalog.data
        return {
            "bot_uid": self.account(),
            "heroes": await asyncio.to_thread(roster, data),
            "positions": {code: label for code, (_, label, _) in POSITIONS.items()},
            "synced_at": data["synced_at"],
        }

    async def run(self, payload, user):
        if not user or not isinstance(payload, dict):
            raise ValueError("请使用已登录的 AstrBot 管理面板。")
        action = payload.get("action")
        if action == "refresh":
            return {"message": await self.query.catalog.refresh(),
                    "failed": bool(self.query.catalog.last_error)}
        async with self.lock:
            api = self.query.api
            bot = self.query.bot_id
            if action == "cancel":
                if self.ticket and self.ticket[:2] == (user, payload.get("ticket")):
                    self.ticket = None
                return {}
            if not api.base_url:
                raise ValueError("请先保存星趴数据服务地址。")
            if not api.api_key:
                raise ValueError("请先保存 API Key。")
            if action == "start":
                self.ticket = None
                settings = (api.base_url, api.api_key)
                qr = await asyncio.to_thread(make_qr, await api.login_url(bot))
                if settings != (api.base_url, api.api_key):
                    raise ValueError("配置已更新，请重新获取二维码。")
                code = secrets.token_urlsafe(24)
                self.ticket = (user, code, bot, time.monotonic() + LOGIN_TIMEOUT)
                return {"qr": qr, "ticket": code, "ttl": LOGIN_TIMEOUT}
            if action != "confirm":
                raise ValueError("未知操作。")
            ticket = self.ticket
            if (not ticket or ticket[:3] != (user, payload.get("ticket"), bot)
                    or time.monotonic() >= ticket[3]):
                raise ValueError("确认请求无效或已过期，请重新获取二维码。")
            uid, name, _ = account_profile(await api.login(bot))
            if self.ticket != ticket or time.monotonic() >= ticket[3]:
                raise ValueError("本次登录已失效，请重新扫码。")
            self.query.store.verify(bot, uid)
            self.ticket = None
            return {"bot_uid": uid, "name": name}
