import asyncio
import importlib
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from test_cards import load_plugin

ROOT = Path(__file__).resolve().parents[1]
settings = importlib.import_module(ROOT.name + ".config_view")


def test_assistant_identity_and_storage(monkeypatch, tmp_path):
    plugin = load_plugin(monkeypatch, tmp_path)
    plugin_id = "astrbot_plugin_astralparty_assistant"
    assert f"name: {plugin_id}" in (ROOT / "metadata.yaml").read_text(encoding="utf-8").splitlines()
    assert settings.SETTINGS_ROUTE == f"/{plugin_id}/settings"
    assert plugin.catalog.cache_path == tmp_path / "catalog.json"
    assert plugin.avatars.cache_dir == tmp_path / "avatars"
    assert plugin.query.store.path == tmp_path / "player_data.sqlite3"


class SavedConfig(dict):
    def __init__(self, path, **values):
        super().__init__(values)
        self.path = path

    def save_config(self):
        self.path.write_text(json.dumps(self), encoding="utf-8")


def test_private_preset_populates_shared_config_once(tmp_path):
    config_path = tmp_path / "settings.json"
    config = SavedConfig(config_path, image_output=False)
    preset = tmp_path / ".astralparty-api-key"
    preset.write_text("test-private-preset\n", encoding="utf-8")
    settings.import_private_key(config, preset)
    assert not preset.exists()
    assert json.loads(config_path.read_text(encoding="utf-8")) == {
        "api_key": "test-private-preset", "image_output": False,
    }
    preset.write_text("test-unused-preset\n", encoding="utf-8")
    settings.import_private_key(config, preset)
    assert config["api_key"] == "test-private-preset"
    assert not preset.exists()


def test_view_and_query_client_share_live_config(monkeypatch, tmp_path):
    routes = {}
    request = SimpleNamespace(json=AsyncMock())
    web = SimpleNamespace(
        request=request,
        json_response=lambda data, **kwargs: data,
        error_response=lambda message, status_code: (status_code, message),
    )
    monkeypatch.setitem(sys.modules, "astrbot.api.web", web)
    context = SimpleNamespace(
        register_web_api=lambda route, handler, methods, desc: routes.update({methods[0]: handler})
    )
    config_path = tmp_path / "settings.json"
    config = SavedConfig(config_path, auto_update=False, api_key="test-original")
    plugin = load_plugin(monkeypatch, tmp_path, context=context, config=config)

    async def exercise():
        before = await routes["GET"]()
        assert before["config"]["api_base_url"] == ""
        assert before["api_key_configured"] is True
        assert "api_key" not in before["config"]
        assert "test-original" not in json.dumps(before)
        assert plugin.query.api.api_key == "test-original"
        request.json.return_value = {"api_base_url": "https://example.invalid/party///"}
        after = await routes["POST"]()
        assert after["config"]["api_base_url"] == "https://example.invalid/party"
        assert plugin.query.api.configured and plugin.query.api.api_key == "test-original"
        restored = json.loads(config_path.read_text(encoding="utf-8"))
        assert type(plugin.query.api)(restored).base_url == "https://example.invalid/party"
        request.json.return_value = {"api_key": "test-updated", "image_output": False}
        after = await routes["POST"]()
        assert after["config"]["image_output"] is False
        assert "test-updated" not in json.dumps(after)
        assert plugin.query.api.api_key == "test-updated"
        assert json.loads(config_path.read_text(encoding="utf-8")) == dict(config)
        config["image_output"] = True
        assert (await routes["GET"]())["config"]["image_output"] is True
        request.json.return_value = {"api_key": ""}
        assert (await routes["POST"]())["api_key_configured"] is False
        assert plugin.query.api.api_key == ""

    asyncio.run(exercise())


@pytest.mark.parametrize("payload", [
    {"api_base_url": "https://admin:password@example.org"}, {"api_base_url": 0},
    None, {"unrecognized": "value"}, {"api_key": "Bearer example"},
    {"api_key": "test\r\nkey"}, {"update_interval_hours": 0},
    {"update_interval_hours": True}, {"image_output": "false"},
])
def test_invalid_settings_are_rejected_without_echoing_key(payload):
    with pytest.raises(ValueError):
        settings.validate_changes(payload)


def test_failed_save_restores_memory_and_keeps_private_preset(tmp_path):
    config = SavedConfig(tmp_path / "missing" / "settings.json", image_output=True)
    preset = tmp_path / ".astralparty-api-key"
    preset.write_text("test-private-preset", encoding="utf-8")
    with pytest.raises(OSError):
        settings.import_private_key(config, preset)
    assert preset.exists()
    assert config == {"image_output": True}


def test_scheduling_reacts_to_settings_without_reinitializing(monkeypatch, tmp_path):
    plugin = load_plugin(monkeypatch, tmp_path)

    async def exercise():
        refreshed = asyncio.Event()

        async def refresh():
            refreshed.set()

        plugin._refresh = refresh
        await plugin.initialize()
        try:
            assert not refreshed.is_set()
            plugin.config["auto_update"] = True
            await plugin.apply_settings({"auto_update": True})
            await asyncio.wait_for(refreshed.wait(), timeout=1)
            plugin.config.update(api_key="test-key", auto_archive_matches=True)
            await plugin.apply_settings({"api_key": "test-key", "auto_archive_matches": True})
            assert plugin.query.archiver is None
            plugin.config["api_base_url"] = "https://example.invalid"
            await plugin.apply_settings({"api_base_url": "https://example.invalid"})
            archiver = plugin.query.archiver
            assert archiver is not None
            plugin.config["api_base_url"] = ""
            await plugin.apply_settings({"api_base_url": ""})
            assert archiver.cancelled() and plugin.query.archiver is None
            plugin.config["api_base_url"] = "https://example.invalid"
            await plugin.apply_settings({"api_base_url": "https://example.invalid"})
            archiver = plugin.query.archiver
            plugin.config["api_key"] = ""
            await plugin.apply_settings({"api_key": ""})
            assert archiver.cancelled() and plugin.query.archiver is None
        finally:
            await plugin.terminate()

    asyncio.run(exercise())


@pytest.mark.parametrize("bad", ["130:support", [130], ["130:invalid"], ["130:card", "130:attack"]])
def test_invalid_manual_role(bad):
    with pytest.raises(ValueError):
        settings.validate_changes({"role_overrides": bad})


@pytest.fixture
def dashboard(monkeypatch, tmp_path):
    routes = {}
    request = SimpleNamespace(username="admin", json=AsyncMock())
    web = SimpleNamespace(request=request, json_response=lambda data, **kw: data,
                          error_response=lambda message, status_code: (status_code, message))
    monkeypatch.setitem(sys.modules, "astrbot.api.web", web)

    def register(route, handler, methods, desc):
        routes[route.split("/")[-1], methods[0]] = handler

    config = SavedConfig(tmp_path / "config.json", api_key="test-original", auto_update=False,
                         api_base_url="https://example.invalid")
    plugin = load_plugin(monkeypatch, tmp_path, context=SimpleNamespace(register_web_api=register), config=config)

    async def call(body=None, route="settings"):
        request.json.return_value = body
        return await routes[route, "GET" if body is None else "POST"]()

    return plugin, call, request


def test_manual_roles_affect_draws_not_source_and_survive_restart(dashboard, tmp_path):
    plugin, call, _ = dashboard
    store = plugin.catalog
    hero = store.characters()[0]
    key = hero["id"]
    before = hero["roles"][:]
    assert before != ["tank"]

    async def exercise():
        saved = await call({"role_overrides": [key + ":tank"]})
        assert saved["config"]["role_overrides"] == [key + ":tank"]
        assert saved["heroes"][0]["base"] == before[0]
        assert store.team(composition="1坦3任")[0]["id"] == key
        assert hero["roles"] == before
        restored = type(store)(tmp_path / "catalog.json", json.loads(plugin.config.path.read_text()))
        assert restored.characters()[0]["roles"] == ["tank"]
        await call({"role_overrides": [key + ":any"]})
        assert not store.characters()[0]["roles"]
        await call({"role_overrides": []})
        assert store.characters()[0]["roles"] == before

    asyncio.run(exercise())


def test_dashboard_login_requires_own_ticket_and_uses_only_bot(dashboard):
    plugin, call, request = dashboard
    query = plugin.query
    query.api.login_url = AsyncMock(return_value="https://example.invalid/login?token=private")
    query.api.login = AsyncMock(return_value={"account": {"playerId": 1234567, "nick": "玩家"}, "player": {}})

    async def exercise():
        start = await call({"action": "start", "user_id": "other"}, "control")
        assert start["qr"].startswith("data:image/png;base64,")
        assert "token=private" not in json.dumps(start)
        query.api.login_url.assert_awaited_once_with(query.bot_id)
        confirm = {"action": "confirm", "ticket": start["ticket"]}
        request.username = "other"
        assert (await call(confirm, "control"))[0] == 400
        query.api.login.assert_not_awaited()
        request.username = "admin"
        assert (await call(confirm, "control"))["bot_uid"] == "1234567"
        assert (await call())["bot_uid"] == "1234567"
        assert (await call(confirm, "control"))[0] == 400
        query.api.login.assert_awaited_once_with(query.bot_id)
        assert query.store.verified_uid("other") is None

    asyncio.run(exercise())


@pytest.mark.parametrize("action", ["cancel", "replace_key", "replace_url", "expire"])
def test_dashboard_ticket_revocation(dashboard, action, monkeypatch):
    plugin, call, _ = dashboard
    api = plugin.query.api
    api.login_url = AsyncMock(return_value="https://example.invalid/login")
    api.login = AsyncMock()

    async def exercise():
        if action == "expire":
            module = importlib.import_module(ROOT.name + ".dashboard")
            monkeypatch.setattr(module, "LOGIN_TIMEOUT", -1)
        code = (await call({"action": "start"}, "control"))["ticket"]
        if action == "cancel":
            await call({"action": "cancel", "ticket": code}, "control")
        if action == "replace_url":
            await call({"api_base_url": "https://other.example"})
        if action == "replace_key":
            await call({"api_key": "new-test-key"})
        assert (await call({"action": "confirm", "ticket": code}, "control"))[0] == 400
        api.login.assert_not_awaited()

    asyncio.run(exercise())


def test_new_character_manual_role_survives_score_sync(dashboard):
    import copy
    from test_catalog import pages
    from test_roles import score_html

    plugin, call, _ = dashboard
    catalog = plugin.catalog
    lib = importlib.import_module(ROOT.name + ".library")
    candidate = copy.deepcopy(catalog.data)
    candidate["characters"].append(dict(candidate["characters"][0], id="999", name="新增角色"))
    characters, maps = pages(candidate)
    remote = {lib.CHARACTER_URL: characters, lib.MAP_URL: maps, lib.ROLE_URL: ""}

    async def exercise():
        assert "更新成功" in await catalog.refresh(remote.__getitem__)
        assert (await call())["heroes"][-1]["base"] == ""
        await call({"role_overrides": ["999:support"]})
        remote[lib.ROLE_URL] = score_html({"999": [100, 5, 5, 5]})
        assert "更新成功" in await catalog.refresh(remote.__getitem__)
        assert (await call())["heroes"][-1]["base"] == "attack"
        assert catalog.characters()[-1]["roles"] == ["support"]
        await call({"role_overrides": []})
        assert catalog.characters()[-1]["roles"] == ["attack"]

    asyncio.run(exercise())


@pytest.mark.parametrize("value", ["趴", [None], [""], ["星 趴"], ["/ap"], ["a.*"], ["a" * 17], ["a"] * 21])
def test_invalid_command_aliases(value):
    with pytest.raises(ValueError):
        settings.validate_changes({"command_aliases": value})


def test_aliases_save_reload_clear_and_keep_filter_permissions(dashboard, monkeypatch):
    plugin, call, _ = dashboard

    class Command:
        def __init__(self, name, *aliases):
            self.command_name = name
            self.alias = set(aliases)
            self._cmpl_cmd_names = [name, *aliases]

    help_cmd = Command("星趴帮助", "趴帮助")
    login = Command("星趴登录", "星趴其他端登录", "趴登录")
    update = Command("星趴更新")
    queue = Command("趴等车", "星趴等车")
    uid = Command("UID", "uid", "星趴UID")
    other = Command("派对更新")
    permission = object()
    handlers = [SimpleNamespace(handler_module_path=type(plugin).__module__, event_filters=[cmd])
                for cmd in (help_cmd, login, update, queue, uid)]
    handlers[2].event_filters.insert(0, permission)
    handlers.append(SimpleNamespace(handler_module_path="elsewhere", event_filters=[other]))
    monkeypatch.setitem(sys.modules, "astrbot.core.star.filter.command", SimpleNamespace(CommandFilter=Command))
    monkeypatch.setitem(sys.modules, "astrbot.core.star.star_handler", SimpleNamespace(star_handlers_registry=handlers))

    async def exercise():
        assert (await call())["config"]["command_aliases"] == ["趴"]
        plugin._sync_aliases()
        assert "趴更新" in update.alias
        response = await call({"command_aliases": [" 派对 ", "星宝", "派对", "星趴"]})
        assert response["config"]["command_aliases"] == ["派对", "星宝"]
        assert help_cmd.alias == {"趴帮助", "派对帮助", "星宝帮助"}
        assert "星宝其他端登录" in login.alias and "派对等车" in queue.alias
        assert "星宝UID" in uid.alias and "uid" in uid.alias
        assert update.alias == {"星宝更新"} and not other.alias
        assert handlers[2].event_filters == [permission, update]
        assert help_cmd._cmpl_cmd_names is None
        restored = json.loads(plugin.config.path.read_text(encoding="utf8"))
        assert restored["command_aliases"] == ["派对", "星宝"]
        plugin._sync_aliases()
        assert "派对帮助" in help_cmd.alias
        await call({"command_aliases": []})
        assert help_cmd.alias == {"趴帮助"} and not update.alias
        assert login.alias == {"星趴其他端登录", "趴登录"}
        assert (await call())["config"]["command_aliases"] == []

    asyncio.run(exercise())
