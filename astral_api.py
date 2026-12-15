"""Client for the documented Astral Party HTTP API."""
import asyncio
from urllib.parse import urlencode
import json
import re
from urllib.parse import urlsplit
from weakref import WeakValueDictionary

import aiohttp

BASE_URL = "https://api-astral-party.seewhyran.top"
MAX_RESPONSE_BYTES = 4 * 1024 * 1024
ERRORS = {
    400: "游戏接口拒绝了请求参数。",
    401: "API Key 或游戏登录已失效，请检查配置或重新登录。",
    403: "接口未开放或服务端拒绝访问。",
    404: "服务器没有这个账号的登录会话，请先登录。",
    409: "该游戏账号正在处理其他请求，请稍后重试。",
    429: "游戏接口暂时限流，请稍后重试。",
    504: "游戏接口连接超时，请稍后查看结果。",
}


class ApiError(ValueError):
    def __init__(self, message, code=None):
        super().__init__(message)
        self.code = code


def normalize_api_key(value):
    if not isinstance(value, str):
        raise ValueError("API Key 必须是文本。")
    value = value.strip()
    if value and (len(value) > 4096 or not re.fullmatch(r"[A-Za-z0-9._~+/-]+=*", value)):
        raise ValueError("请只填写 Bearer 后面的 API Key。")
    return value


class AstralAPI:
    def __init__(self, config):
        self.config = config
        self.http = None
        self.locks = WeakValueDictionary()
        self.slots = asyncio.Semaphore(3)
        self.retry_at = 0.0

    async def close(self):
        if self.http is not None:
            await self.http.close()

    @property
    def api_key(self):
        try:
            return normalize_api_key(self.config.get("api_key", ""))
        except ValueError:
            return ""

    async def request(self, path, *, body=None, query=None, timeout=20):
        loop = asyncio.get_running_loop()
        async with self.slots:
            key = self.api_key
            if not key:
                raise ApiError("未配置星趴查询服务。请在 AstrBot 的星趴设置或插件配置中保存 API Key。")
            if loop.time() < self.retry_at:
                raise ApiError(ERRORS[429])
            if self.http is None or self.http.closed:
                self.http = aiohttp.ClientSession()
            headers = {"Authorization": "Bearer " + key}
            try:
                async with self.http.request(
                    "POST" if body is not None else "GET",
                    BASE_URL + path,
                    headers=headers,
                    params=query,
                    json=body,
                    allow_redirects=False,
                    timeout=aiohttp.ClientTimeout(total=timeout, connect=6),
                ) as response:
                    if response.status == 429:
                        self.retry_at = loop.time() + 30
                    if not 200 <= response.status < 300:
                        raise ApiError(ERRORS.get(response.status, f"星趴数据服务返回 HTTP {response.status}，请稍后重试。"), response.status)
                    raw = bytearray()
                    async for chunk in response.content.iter_chunked(65536):
                        raw.extend(chunk)
                        if len(raw) > MAX_RESPONSE_BYTES:
                            raise ApiError("星趴接口响应超出大小限制。")
                    result = json.loads(raw)
            except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as exc:
                if isinstance(exc, ApiError):
                    raise
                # Transport exceptions may include headers, query strings or login URLs.
                raise ApiError("访问星趴数据服务失败或响应格式有误。") from None
        if not isinstance(result, dict):
            raise ApiError("星趴接口响应格式有误。")
        if result.get("status") == "success" and result.get("code") in (0, "0", None):
            return result
        if path.startswith("/text-asset/") and "status" not in result and "code" not in result:
            return result if "data" in result else {"data": result}
        code = result.get("code")
        if str(code) == "429":
            self.retry_at = loop.time() + 30
        raise ApiError(ERRORS.get(int(code), "游戏拒绝了请求。")
                       if str(code).isascii() and str(code).isdigit() and len(str(code)) <= 8
                       else "游戏拒绝了请求。", code)

    async def session_request(self, user_id, path, *, params=None, timeout=20):
        lock = self.locks.setdefault(user_id, asyncio.Lock())
        async with lock:
            try:
                return (await self.request(path, body={"user_id": user_id, **(params or {})},
                                           timeout=timeout)).get("data")
            except ApiError as exc:
                if str(exc.code) not in ("401", "404"):
                    raise
                if user_id.startswith("bot:"):
                    raise ApiError("查询账号授权异常，请联系管理员检查 API Key 并私聊 /星趴Bot登录。", exc.code) from None
                raise ApiError("授权失效，请发送 /星趴登录，扫码后发送 /星趴登录 确认。若仍失败，请联系管理员检查 API Key。") from None
            finally:
                await asyncio.sleep(0.3)

    async def login_url(self, user_id):
        envelope = await self.request("/api/generate-token", query={"user_id": user_id})
        url = envelope.get("url")
        if not isinstance(url, str) and isinstance(envelope.get("data"), dict):
            url = envelope["data"].get("url")
        if not url:
            data = envelope.get("data")
            token = envelope.get("token") or (data.get("token") if isinstance(data, dict) else None)
            if isinstance(token, str) and re.fullmatch(r"[a-zA-Z0-9_.~-]{1,512}", token):
                url = BASE_URL.rstrip("/") + "/?" + urlencode({"token": token})
        if not isinstance(url, str) or len(url) > 2048 or any(ord(c) < 32 for c in url):
            raise ApiError("登录服务未返回有效链接。")
        try:
            link = urlsplit(url)
            valid = link.scheme == "https" and link.netloc == urlsplit(BASE_URL).netloc
        except ValueError:
            valid = False
        if not valid:
            raise ApiError("登录链接域名与配置的服务不一致。")
        return url

    async def login(self, user_id):
        return await self.session_request(user_id, "/api/v1/user/game-login")

    async def player(self, bot_id, uid):
        return await self.query(bot_id, "RequestGetPlayerSimpleC2S", playerId=uid)

    async def display(self, bot_id, uid):
        return await self.query(bot_id, "RequestGetShowPlayerC2S", playerId=uid)

    async def record(self, bot_id, uid, index):
        return await self.query(bot_id, "RequestGetPlayerFightRecordC2S", playerId=uid, index=index)

    async def room(self, bot_id, room_id, server_id):
        return await self.query(bot_id, "RequestWatchRefreshRoomStateC2S",
                                roomId=room_id, room_server_id=server_id)

    async def friends(self, user_id, page):
        return await self.query(user_id, "FriendListC2S", page=page)

    async def query(self, user_id, action, **params):
        return await self.session_request(user_id, "/game-api/exec/" + action,
                                          params={"params": params})

    async def town(self, user_id, count):
        return await self.session_request(user_id, "/game-api/start-single-game2",
                                          params={"count": count}, timeout=150)
