import json
from pathlib import Path

from aiohttp import web

from src.database.models import async_session
from src.database import repository as repo
from src.config import (
    IMAGE_MODEL_OPTIONS,
    MUSIC_MODEL_OPTIONS,
    RP_REALISM_OPTIONS,
    RP_STYLE_OPTIONS,
    TEXT_MODEL_OPTIONS,
    VOICE_MODEL_OPTIONS,
    WEB_ACCESS_OPTIONS,
    build_webapp_token,
    validate_setting_value,
)


WEBAPP_DIR = Path(__file__).resolve().parent / "static"


def _verify(uid: str, token: str) -> int | None:
    if not uid or not token:
        return None
    try:
        user_id = int(uid)
    except ValueError:
        return None
    return user_id if build_webapp_token(user_id) == token else None


async def index(request: web.Request) -> web.Response:
    return web.FileResponse(WEBAPP_DIR / "index.html")


async def app_js(request: web.Request) -> web.Response:
    return web.FileResponse(WEBAPP_DIR / "app.js")


async def styles_css(request: web.Request) -> web.Response:
    return web.FileResponse(WEBAPP_DIR / "styles.css")


async def health(_: web.Request) -> web.Response:
    return web.json_response({"ok": True, "service": "tg-bot-webapp"})


async def api_options(_: web.Request) -> web.Response:
    return web.json_response({
        "ordinary_text_model": sorted(TEXT_MODEL_OPTIONS.keys()),
        "rp_text_model": sorted(TEXT_MODEL_OPTIONS.keys()),
        "image_model": sorted(IMAGE_MODEL_OPTIONS.keys()),
        "voice_model": sorted(VOICE_MODEL_OPTIONS.keys()),
        "music_model": sorted(MUSIC_MODEL_OPTIONS.keys()),
        "web_access_mode": sorted(WEB_ACCESS_OPTIONS),
        "rp_realism": sorted(RP_REALISM_OPTIONS),
        "rp_style": sorted(RP_STYLE_OPTIONS),
    })


async def api_settings(request: web.Request) -> web.Response:
    user_id = _verify(request.query.get("uid", ""), request.query.get("token", ""))
    if not user_id:
        return web.json_response({"error": "unauthorized"}, status=401)

    async with async_session() as session:
        user = await repo.get_or_create_user(session, user_id)

    return web.json_response({
        "mode": user.mode,
        "tts_enabled": user.tts_enabled,
        "rp_scenario": user.rp_scenario or "",
        "ordinary_text_model": user.ordinary_text_model,
        "rp_text_model": user.rp_text_model,
        "image_model": user.image_model,
        "voice_model": user.voice_model,
        "music_model": user.music_model,
        "web_access_mode": user.web_access_mode,
        "rp_realism": user.rp_realism,
        "rp_style": user.rp_style,
    })


async def api_save_settings(request: web.Request) -> web.Response:
    user_id = _verify(request.query.get("uid", ""), request.query.get("token", ""))
    if not user_id:
        return web.json_response({"error": "unauthorized"}, status=401)

    payload = await request.json()
    allowed_keys = {
        "mode",
        "tts_enabled",
        "rp_scenario",
        "ordinary_text_model",
        "rp_text_model",
        "image_model",
        "voice_model",
        "music_model",
        "web_access_mode",
        "rp_realism",
        "rp_style",
    }
    updates = {}
    invalid_fields = {}
    for key, value in payload.items():
        if key not in allowed_keys:
            continue
        validated = validate_setting_value(key, value)
        if validated is None:
            invalid_fields[key] = value
            continue
        updates[key] = validated

    if invalid_fields:
        return web.json_response(
            {"error": "invalid_settings", "fields": sorted(invalid_fields.keys())},
            status=400,
        )

    async with async_session() as session:
        user = await repo.update_user_settings(session, user_id, **updates)

    if not user:
        return web.json_response({"error": "user_not_found"}, status=404)

    return web.json_response({"ok": True})


def create_web_app() -> web.Application:
    app = web.Application()
    app.router.add_get("/health", health)
    app.router.add_get("/", index)
    app.router.add_get("/app.js", app_js)
    app.router.add_get("/styles.css", styles_css)
    app.router.add_get("/api/options", api_options)
    app.router.add_get("/api/settings", api_settings)
    app.router.add_post("/api/settings", api_save_settings)
    return app
