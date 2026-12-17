"""Shared AstrBot configuration and its Dashboard settings view."""
import asyncio
import json
from pathlib import Path

from .command_aliases import prefixes
from .astral_api import normalize_api_key, normalize_base_url
from .dashboard import Dashboard
from .draft import overrides

PLUGIN_DIR = Path(__file__).resolve().parent
PRIVATE_KEY_PATH = PLUGIN_DIR / ".astralparty-api-key"
PLUGIN_ID = "astrbot_plugin_astralparty_assistant"
SETTINGS_ROUTE = f"/{PLUGIN_ID}/settings"
SCHEMA = json.loads((PLUGIN_DIR / "_conf_schema.json").read_text(encoding="utf-8"))


def validate_changes(payload):
    if not isinstance(payload, dict) or payload.keys() - SCHEMA.keys():
        raise ValueError("设置项无效，请刷新页面。")
    changes = {}
    for key, value in payload.items():
        field = SCHEMA[key]
        if key == "api_key":
            value = normalize_api_key(value)
        elif key == "api_base_url":
            value = normalize_base_url(value)
        elif key == "command_aliases":
            value = prefixes(value)
        elif key == "role_overrides":
            roles = overrides(value, strict=True)
            value = [f"{cid}:{role}" for cid, role in roles.items()]
        elif field["type"] == "bool":
            if type(value) is not bool:
                raise ValueError(f'{field["description"]}必须是开关值。')
        elif key == "update_interval_hours":
            if type(value) is not int or not 1 <= value <= 720:
                raise ValueError("图鉴同步间隔必须是 1–720 小时的整数。")
        elif not isinstance(value, str) or len(value) > 4096:
            raise ValueError(f'{field["description"]}必须是有效文本。')
        else:
            value = value.strip()
        changes[key] = value
    return changes


def save_changes(config, changes):
    previous = {key: config[key] for key in changes if key in config}
    config.update(changes)
    try:
        config.save_config()
    except OSError:
        for key in changes.keys() - previous.keys():
            config.pop(key, None)
        config.update(previous)
        raise


def import_private_key(config, path):
    """Consume the private installer preset once, preserving any existing Key."""
    try:
        with path.open(encoding="utf-8") as preset:
            value = preset.read(4098)
    except FileNotFoundError:
        return
    if not config.get("api_key"):
        if len(value) > 4097:
            raise ValueError("预配置的 API Key 过长。")
        key = normalize_api_key(value)
        if not key:
            raise ValueError("预配置的 API Key 为空。")
        save_changes(config, {"api_key": key})
    path.unlink(missing_ok=True)


def register_settings_page(context, config, query, on_change):
    if not hasattr(context, "register_web_api"):
        return
    try:
        from astrbot.api.web import error_response, json_response, request
    except ImportError:
        # Older AstrBot versions can still use the built-in plugin settings.
        return

    lock = asyncio.Lock()

    panel = Dashboard(query)

    async def settings():
        return {
            "config": {
                key: config.get(key, field["default"])
                for key, field in SCHEMA.items() if not field.get("secret")
            },
            "api_key_configured": bool(query.api.api_key),
            **await panel.snapshot(),
        }

    async def read_settings():
        return json_response(await settings(), headers={"Cache-Control": "no-store"})

    async def write_settings():
        try:
            changes = validate_changes(await request.json(default=None))
        except ValueError as exc:
            return error_response(str(exc), status_code=400)
        async with lock:
            changes = {key: value for key, value in changes.items() if config.get(key) != value}
            if changes:
                try:
                    save_changes(config, changes)
                except OSError:
                    return error_response("无法写入插件配置，请检查 AstrBot 数据目录权限。", status_code=500)
                if changes.keys() & {"api_base_url", "api_key"}:
                    panel.ticket = None
                await on_change(changes)
            return await read_settings()

    async def control():
        try:
            result = await panel.run(await request.json(default=None), request.username)
        except ValueError as exc:
            return error_response(str(exc), status_code=400)
        except Exception:
            return error_response("操作失败，请检查服务和数据目录后重试。", status_code=500)
        return json_response(result, headers={"Cache-Control": "no-store"})

    context.register_web_api(f"/{PLUGIN_ID}/control", control, ["POST"], "图鉴同步与查询账号登录")

    context.register_web_api(SETTINGS_ROUTE, read_settings, ["GET"], "读取星趴设置")
    context.register_web_api(SETTINGS_ROUTE, write_settings, ["POST"], "保存星趴设置")
