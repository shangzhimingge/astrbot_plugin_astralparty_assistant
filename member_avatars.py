"""Bounded QQ member portrait loading for local report rendering."""
import asyncio
import re
import time
from io import BytesIO

import aiohttp
from PIL import Image, ImageOps

from .query_models import clean


def avatar_url(actor):
    qq = re.fullmatch(r"qq:([1-9][0-9]{4,19})", actor)
    if qq:
        return f"https://q.qlogo.cn/headimg_dl?dst_uin={qq[1]}&spec=100"
    official = re.fullmatch(r"openid:([0-9]{5,20})-([A-Fa-f0-9]{32})", actor)
    if official:
        return f"https://thirdqq.qlogo.cn/qqapp/{official[1]}/{official[2]}/100"
    return None


def thumbnail(data):
    with Image.open(BytesIO(data)) as im:
        if max(im.size) > 1024:
            return None
        return ImageOps.fit(im.convert("RGB"), (100, 100))


async def download(session, url):
    async with session.get(url, allow_redirects=False) as response:
        if response.status != 200:
            return None
        data = bytearray()
        async for chunk in response.content.iter_chunked(16384):
            data.extend(chunk)
            if len(data) > 512 * 1024:
                return None
    return await asyncio.to_thread(thumbnail, data)


class MemberAvatars:
    def __init__(self):
        self.cache = {}
        self.slots = asyncio.Semaphore(6)

    async def _photo(self, session, actor):
        url = avatar_url(actor)
        if not url:
            return None
        async with self.slots:
            cached = self.cache.get(actor)
            if cached and cached[0] > time.monotonic():
                return cached[1]
            try:
                image = await download(session, url)
            except (aiohttp.ClientError, asyncio.TimeoutError, OSError, ValueError,
                    SyntaxError, Image.DecompressionBombError):
                image = None
            if len(self.cache) >= 256:
                self.cache.pop(next(iter(self.cache)))
            self.cache[actor] = (time.monotonic() + (600 if image else 30), image)
            return image

    async def populate(self, report, event, store):
        if report.kind == "profile":
            actors = {report.profile_actor: report.profile_actor} if report.profile_actor else {}
        elif report.kind == "waiting":
            actors = {row[0]: row[0] for row in report.items}
        elif report.kind == "weekly":
            ids = {uid for _, rows, _ in report.items for _, _, _, uid in rows}
        elif report.kind == "ranks":
            ids = {uid for _, _, rows in report.items for uid, _, _ in rows}
        elif report.kind == "ranking":
            ids = {uid for uid, _, _ in report.items}
        else:
            return
        if report.kind not in ("waiting", "profile"):
            actors = store.member_actors(ids, report.channel, by_binding=report.kind == "weekly")
        if not actors:
            return

        async def photo(uid, actor):
            image = await self._photo(session, actor)
            if image is not None:
                report.photos[uid] = image

        async def names():
            # Never reuse group cards in other groups or global rankings.
            bot = getattr(event, "bot", None)
            if not report.channel or not hasattr(bot, "call_action") or event.get_platform_name() != "aiocqhttp":
                return
            try:
                raw = getattr(event.message_obj, "raw_message", None)
                routing = {"self_id": raw["self_id"]} if isinstance(raw, dict) and raw.get("self_id") else {}
                members = await bot.call_action("get_group_member_list", group_id=int(event.get_group_id()),
                                                **routing)
                if isinstance(members, dict):
                    members = members.get("data")
                if not isinstance(members, list):
                    return
                wanted = {actor: uid for uid, actor in actors.items()}
                for member in members:
                    if not isinstance(member, dict):
                        continue
                    if str(member.get("group_id", event.get_group_id())) != str(event.get_group_id()):
                        continue
                    uid = wanted.get("qq:" + str(member.get("user_id")))
                    card = clean(member.get("card") or member.get("nickname"), "")
                    if uid and card and not card.isdecimal():
                        report.cards[uid] = card
            except Exception:
                return  # Optional adapter action, not available on every OneBot implementation.

        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=3),
                                         cookie_jar=aiohttp.DummyCookieJar()) as session:
            tasks = [photo(uid, actor) for uid, actor in actors.items()]
            if report.kind in ("ranks", "ranking"):
                tasks.append(names())
            try:
                await asyncio.wait_for(asyncio.gather(*tasks, return_exceptions=True), 5)
            except asyncio.TimeoutError:
                pass  # Render the portraits already available.
