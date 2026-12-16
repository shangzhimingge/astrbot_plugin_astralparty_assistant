import asyncio
import importlib
import sys
from pathlib import Path

import pytest
from aiohttp import web

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent))
module = importlib.import_module(ROOT.name + ".astral_api")


def test_real_http_requests_use_documented_paths_body_and_auth():
    key = "local-test-key"
    config = {"api_key": key}

    async def exercise():
        requests = []

        async def mock(request):
            authorization = request.headers.get("Authorization")
            body = await request.json() if request.method == "POST" else dict(request.query)
            requests.append((request.path, request.method, authorization, body))
            if request.path == "/api/generate-token":
                return web.json_response({"status": "success", "code": 0,
                                          "url": "https://other.example/?token=test"})
            if body.get("params", {}).get("playerId") == "9000000":
                return web.json_response({"status": "error", "code": 429, "msg": "sensitive test"})
            return web.json_response({"status": "success", "code": 0, "data": {"ready": True}})

        app = web.Application()
        app.router.add_route("*", "/{tail:.*}", mock)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = runner.addresses[0][1]
        config["api_base_url"] = f"http://127.0.0.1:{port}/"
        api = module.AstralAPI(config)
        bot_id = "bot:test-backend-session"
        try:
            await api.player(bot_id, "1234567")
            await api.room(bot_id, 1000001, 203)
            await api.record(bot_id, "1234567", 0)
            await api.login("qq:12345678")
            await api.town("qq:12345678", 2)
            config["api_key"] = "rotated-test-key"
            with pytest.raises(module.ApiError, match="域名"):
                await api.login_url("qq:12345678")
            with pytest.raises(module.ApiError, match="限流"):
                await api.player(bot_id, "9000000")
            with pytest.raises(module.ApiError, match="限流"):
                await api.player(bot_id, "1234567")
        finally:
            await api.close()
            await runner.cleanup()
        assert [header for _, _, header, _ in requests] == [
            *(["Bearer " + key] * 5), "Bearer rotated-test-key", "Bearer rotated-test-key",
        ]
        assert [(path, method, body) for path, method, _, body in requests[:-1]] == [
            ("/game-api/exec/RequestGetPlayerSimpleC2S", "POST",
             {"user_id": bot_id, "params": {"playerId": "1234567"}}),
            ("/game-api/exec/RequestWatchRefreshRoomStateC2S", "POST",
             {"user_id": bot_id, "params": {"roomId": 1000001, "room_server_id": 203}}),
            ("/game-api/exec/RequestGetPlayerFightRecordC2S", "POST",
             {"user_id": bot_id, "params": {"playerId": "1234567", "index": 0}}),
            ("/api/v1/user/game-login", "POST", {"user_id": "qq:12345678"}),
            ("/game-api/start-single-game2", "POST", {"user_id": "qq:12345678", "count": 2}),
            ("/api/generate-token", "GET", {"user_id": "qq:12345678"}),
        ]
        assert len(requests) == 7

    asyncio.run(exercise())


@pytest.mark.parametrize("actor,hint", [("qq:12345678", "/星趴登录 确认"), ("bot:demo", "/星趴Bot登录")])
def test_expired_session_hint(actor, hint):
    from unittest.mock import AsyncMock
    api = module.AstralAPI({})
    api.request = AsyncMock(side_effect=module.ApiError("session", 404))
    with pytest.raises(module.ApiError, match=hint):
        asyncio.run(api.login(actor))


@pytest.mark.parametrize("value", [
    None, 123, "example.org", "ftp://localhost", "https://", "http://service.example",
    "https://user:pass@api.example", "https://api.example/?key=x", "https://api.example/#x",
    "https://api.example:99999", "https://a b", "https://bad\\host", "https://bad\nhost",
    "https://api.example/p/../x", "http://localhost@elsewhere.example",
])
def test_reject_bad_address_before_network(value):
    api = module.AstralAPI({"api_key": "test", "api_base_url": value})
    assert not api.configured
    with pytest.raises(module.ApiError, match="服务地址"):
        asyncio.run(api.request("/api/test"))
    assert api.http is None


def test_key_only_has_no_default_service():
    api = module.AstralAPI({"api_key": "test"})
    assert api.base_url == "" and not api.configured
    with pytest.raises(module.ApiError, match="服务地址"):
        asyncio.run(api.login_url("bot:test"))
    assert api.http is None


def test_login_origin_token_fallback_and_service_change():
    from unittest.mock import AsyncMock
    config = {"api_key": "test", "api_base_url": "  https://example.org:8443/party/// "}
    api = module.AstralAPI(config)
    api.request = AsyncMock(return_value={"data": {"token": "test-token"}})
    assert asyncio.run(api.login_url("bot:test")) == "https://example.org:8443/party/?token=test-token"
    config["api_base_url"] = "https://new.example"
    api.request.return_value = {"url": "https://new.example/authorize"}
    assert asyncio.run(api.login_url("bot:test")) == "https://new.example/authorize"
    for bad in ["https://example.org:8443/", "https://new.example:444/", "http://new.example/"]:
        api.request.return_value = {"url": bad}
        with pytest.raises(module.ApiError, match="域名"):
            asyncio.run(api.login_url("bot:test"))
