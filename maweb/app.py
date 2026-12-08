"""Family music remote: a small web app in front of Music Assistant.

The browser never sees the MA token. It talks to this server's small JSON API,
which only allows browsing the library and controlling players.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any

from aiohttp import ClientError, web

from .ma_client import MAClient, MAError

LOGGER = logging.getLogger(__name__)
STATIC_DIR = Path(__file__).parent / "static"
MA_KEY = web.AppKey("ma", MAClient)

# Library sections the page can list, mapped to MA commands.
LIBRARY_COMMANDS = {
    "artists": "music/artists/library_items",
    "albums": "music/albums/library_items",
    "playlists": "music/playlists/library_items",
    "tracks": "music/tracks/library_items",
    "radios": "music/radios/library_items",
}
PLAYER_COMMANDS = {"play_pause", "play", "pause", "stop", "next", "previous"}
PLAY_OPTIONS = {"play", "replace", "next", "add"}
MAX_LIMIT = 200


# ---------------------------------------------------------------- shaping data

def _image(obj: dict[str, Any] | None) -> dict[str, Any] | None:
    """Pick a thumbnail from a media item, in any of the shapes MA uses."""
    if not obj:
        return None
    if obj.get("image"):
        return obj["image"]
    for img in (obj.get("metadata") or {}).get("images") or []:
        if img.get("type") == "thumb":
            return img
    album = obj.get("album")
    return _image(album) if isinstance(album, dict) and album is not obj else None


def image_url(img: dict[str, Any] | None, size: int = 300) -> str | None:
    """URL the browser can load: always via this server, so MA need not be exposed."""
    if not img or not img.get("path"):
        return None
    if img.get("proxy_id"):
        return f"api/image?proxy_id={_q(img['proxy_id'])}&size={size}"
    return f"api/image?path={_q(img['path'])}&provider={_q(img.get('provider', ''))}&size={size}"


def _q(value: str) -> str:
    from urllib.parse import quote
    return quote(str(value), safe="")


def _artist_names(obj: dict[str, Any]) -> str:
    return ", ".join(a.get("name", "") for a in obj.get("artists") or [] if isinstance(a, dict))


def simplify_item(obj: dict[str, Any]) -> dict[str, Any]:
    media_type = obj.get("media_type", "")
    subtitle = _artist_names(obj)
    if media_type == "track" and isinstance(obj.get("album"), dict):
        album = obj["album"].get("name")
        subtitle = f"{subtitle} · {album}" if subtitle and album else subtitle or album or ""
    elif media_type == "album" and obj.get("year"):
        subtitle = f"{subtitle} · {obj['year']}" if subtitle else str(obj["year"])
    elif media_type == "playlist":
        subtitle = obj.get("owner") or ""
    return {
        "uri": obj.get("uri"),
        "item_id": str(obj.get("item_id", "")),
        "provider": obj.get("provider", "library"),
        "media_type": media_type,
        "name": obj.get("name", ""),
        "subtitle": subtitle,
        "duration": obj.get("duration"),
        "image": image_url(_image(obj)),
    }


def simplify_player(p: dict[str, Any]) -> dict[str, Any]:
    media = p.get("current_media") or {}
    state = p.get("playback_state") or p.get("state") or "idle"
    image = media.get("image_url")
    if image and not image.startswith("http"):
        image = None
    elif image and "/imageproxy" in image:
        # MA's own proxy URL; route it through us instead
        image = "api/image?url=" + _q(image)
    return {
        "id": p["player_id"],
        "name": p.get("name") or p.get("display_name") or p["player_id"],
        "state": state,
        "powered": p.get("powered"),
        "volume": p.get("volume_level"),
        "muted": p.get("volume_muted"),
        "synced_to": p.get("synced_to"),
        "now_playing": {
            "title": media.get("title"),
            "artist": media.get("artist"),
            "album": media.get("album"),
            "image": image,
        } if media.get("title") else None,
    }


def player_visible(p: dict[str, Any]) -> bool:
    return (
        p.get("available", True)
        and p.get("enabled", True)
        and not p.get("hide_in_ui", False)
        and not p.get("hidden", False)
    )


# ---------------------------------------------------------------- handlers

def _int(request: web.Request, name: str, default: int, maximum: int | None = None) -> int:
    try:
        value = int(request.query.get(name, default))
    except ValueError:
        raise web.HTTPBadRequest(text=f"{name} must be a number") from None
    value = max(0, value)
    return min(value, maximum) if maximum else value


async def get_players(request: web.Request) -> web.Response:
    players = await request.app[MA_KEY].command("players/all")
    visible = [simplify_player(p) for p in players if player_visible(p)]
    visible.sort(key=lambda p: p["name"].lower())
    return web.json_response(visible)


async def get_library(request: web.Request) -> web.Response:
    section = request.match_info["section"]
    if section not in LIBRARY_COMMANDS:
        raise web.HTTPNotFound(text="Unknown library section")
    items = await request.app[MA_KEY].command(
        LIBRARY_COMMANDS[section],
        search=request.query.get("search") or None,
        limit=_int(request, "limit", 50, MAX_LIMIT),
        offset=_int(request, "offset", 0),
        order_by=None if request.query.get("search") else "sort_name",
    )
    return web.json_response([simplify_item(i) for i in items or []])


async def get_children(request: web.Request) -> web.Response:
    """Tracks of an album or playlist, or albums and tracks of an artist."""
    media_type = request.match_info["media_type"]
    provider = request.match_info["provider"]
    item_id = request.match_info["item_id"]
    ma = request.app[MA_KEY]
    ident = {"item_id": item_id, "provider_instance_id_or_domain": provider}
    if media_type == "album":
        tracks = await ma.command("music/albums/album_tracks", **ident, in_library_only=False)
        return web.json_response({"tracks": [simplify_item(t) for t in tracks or []]})
    if media_type == "playlist":
        tracks = await ma.command(
            "music/playlists/playlist_tracks", **ident,
            limit=_int(request, "limit", 200, 500), offset=_int(request, "offset", 0),
        )
        return web.json_response({"tracks": [simplify_item(t) for t in tracks or []]})
    if media_type == "artist":
        albums = await ma.command("music/artists/artist_albums", **ident, in_library_only=True)
        tracks = await ma.command("music/artists/artist_tracks", **ident, in_library_only=True)
        return web.json_response({
            "albums": [simplify_item(a) for a in albums or []],
            "tracks": [simplify_item(t) for t in (tracks or [])[:100]],
        })
    raise web.HTTPNotFound(text="Only albums, playlists and artists have children")


async def search(request: web.Request) -> web.Response:
    query = request.query.get("q", "").strip()
    if not query:
        return web.json_response({})
    result = await request.app[MA_KEY].command(
        "music/search",
        search_query=query,
        media_types=["artist", "album", "track", "playlist", "radio"],
        limit=_int(request, "limit", 12, 50),
        library_only=request.query.get("library_only", "true") != "false",
    )
    out = {}
    for key in ("artists", "albums", "tracks", "playlists", "radio"):
        items = (result or {}).get(key) or []
        if items:
            out["radios" if key == "radio" else key] = [simplify_item(i) for i in items]
    return web.json_response(out)


async def play(request: web.Request) -> web.Response:
    body = await _json(request)
    player_id, uri = body.get("player_id"), body.get("uri")
    option = body.get("option", "play")
    if not player_id or not uri:
        raise web.HTTPBadRequest(text="player_id and uri are required")
    if option not in PLAY_OPTIONS:
        raise web.HTTPBadRequest(text=f"option must be one of {sorted(PLAY_OPTIONS)}")
    uris = uri if isinstance(uri, list) else [uri]
    if not all(isinstance(u, str) for u in uris):
        raise web.HTTPBadRequest(text="uri must be a string or list of strings")
    await request.app[MA_KEY].command(
        "player_queues/play_media",
        queue_id=player_id,
        media=uris,
        option=option,
        start_item=body.get("start_item") or None,
    )
    return web.json_response({"ok": True})


async def player_command(request: web.Request) -> web.Response:
    player_id = request.match_info["player_id"]
    cmd = request.match_info["cmd"]
    ma = request.app[MA_KEY]
    if cmd in PLAYER_COMMANDS:
        await ma.command(f"players/cmd/{cmd}", player_id=player_id)
    elif cmd == "volume":
        body = await _json(request)
        try:
            level = max(0, min(100, int(body.get("level"))))
        except (TypeError, ValueError):
            raise web.HTTPBadRequest(text="level must be 0-100") from None
        await ma.command("players/cmd/volume_set", player_id=player_id, volume_level=level)
    else:
        raise web.HTTPNotFound(text="Unknown player command")
    return web.json_response({"ok": True})


async def image(request: web.Request) -> web.StreamResponse:
    """Fetch artwork from MA's image proxy so the phone needs no access to MA itself."""
    ma = request.app[MA_KEY]
    q = request.query
    size = _int(request, "size", 300, 1000)
    if q.get("url"):
        url = q["url"]
        if not url.startswith(ma.http_base + "/imageproxy"):
            raise web.HTTPBadRequest(text="Only Music Assistant images are proxied")
        params = None
    elif q.get("proxy_id"):
        url = f"{ma.http_base}/imageproxy/{_q(q['proxy_id'])}"
        params = {"size": size}
    elif q.get("path"):
        path = q["path"]
        if path.startswith(("http://", "https://")) and not q.get("provider"):
            raise web.HTTPBadRequest(text="provider is required")
        url = f"{ma.http_base}/imageproxy"
        # MA expects the path double-encoded, like its own client does.
        from urllib.parse import quote
        url += f"?path={quote(quote(path))}&provider={_q(q.get('provider', ''))}&size={size}"
        params = None
    else:
        raise web.HTTPBadRequest(text="Missing image reference")
    try:
        async with ma.session.get(url, params=params, headers=ma.auth_headers()) as resp:
            if resp.status != 200:
                raise web.HTTPNotFound()
            body = await resp.read()
            return web.Response(
                body=body,
                content_type=resp.content_type or "image/jpeg",
                headers={"Cache-Control": "public, max-age=604800"},
            )
    except ClientError as err:
        raise web.HTTPBadGateway(text=str(err)) from err


async def status(request: web.Request) -> web.Response:
    ma = request.app[MA_KEY]
    try:
        await ma.command("players/all")
    except MAError as err:
        return web.json_response({"connected": False, "error": str(err)}, status=503)
    info = ma.server_info or {}
    return web.json_response({
        "connected": True,
        "server_version": info.get("server_version"),
        "schema_version": info.get("schema_version"),
    })


async def _json(request: web.Request) -> dict[str, Any]:
    try:
        body = await request.json()
    except ValueError:
        raise web.HTTPBadRequest(text="Body must be JSON") from None
    if not isinstance(body, dict):
        raise web.HTTPBadRequest(text="Body must be a JSON object")
    return body


@web.middleware
async def errors_middleware(request: web.Request, handler):
    try:
        return await handler(request)
    except MAError as err:
        LOGGER.warning("%s %s failed: %s", request.method, request.path, err)
        return web.json_response({"error": str(err)}, status=502)


async def index(request: web.Request) -> web.FileResponse:
    return web.FileResponse(STATIC_DIR / "index.html", headers={"Cache-Control": "no-cache"})


def create_app(ma: MAClient | None = None) -> web.Application:
    if ma is None:
        ma = MAClient(
            os.environ.get("MA_URL", "http://homeassistant.local:8095"),
            os.environ.get("MA_TOKEN") or None,
        )
    app = web.Application(middlewares=[errors_middleware])
    app[MA_KEY] = ma

    async def lifecycle(app: web.Application):
        await ma.start()
        yield
        await ma.close()

    app.cleanup_ctx.append(lifecycle)
    app.router.add_get("/", index)
    app.router.add_get("/api/status", status)
    app.router.add_get("/api/players", get_players)
    app.router.add_post("/api/players/{player_id}/{cmd}", player_command)
    app.router.add_get("/api/library/{section}", get_library)
    app.router.add_get("/api/items/{media_type}/{provider}/{item_id}", get_children)
    app.router.add_get("/api/search", search)
    app.router.add_post("/api/play", play)
    app.router.add_get("/api/image", image)
    app.router.add_static("/static/", STATIC_DIR)
    app.router.add_get("/manifest.webmanifest", _static_file("manifest.webmanifest",
                                                              "application/manifest+json"))
    return app


def _static_file(name: str, content_type: str):
    async def handler(request: web.Request) -> web.Response:
        return web.Response(body=(STATIC_DIR / name).read_bytes(), content_type=content_type)
    return handler


def main() -> None:
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"),
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    web.run_app(create_app(), host=os.environ.get("HOST", "0.0.0.0"),
                port=int(os.environ.get("PORT", "8099")))


if __name__ == "__main__":
    main()
