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
        assert before["api_key_configured"] is True
        assert "api_key" not in before["config"]
        assert "test-original" not in json.dumps(before)
        assert plugin.query.api.api_key == "test-original"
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
            archiver = plugin.query.archiver
            assert archiver is not None
            plugin.config["api_key"] = ""
            await plugin.apply_settings({"api_key": ""})
            assert archiver.cancelled() and plugin.query.archiver is None
        finally:
            await plugin.terminate()

    asyncio.run(exercise())
