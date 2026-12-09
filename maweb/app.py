"""Family music remote: a small web app in front of Music Assistant.

The browser never sees the MA token. It talks to this server's small JSON API,
which only allows browsing the library and controlling players.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from pathlib import Path
from typing import Any

from aiohttp import ClientError, ClientTimeout, web

from . import __version__, fuzzy
from .ma_client import MAClient, MAError

LOGGER = logging.getLogger(__name__)
STATIC_DIR = Path(__file__).parent / "static"
MA_KEY = web.AppKey("ma", MAClient)
PLAYER_KEY = web.AppKey("player", str)

# Library sections the page can list, mapped to MA commands.
LIBRARY_COMMANDS = {
    "artists": "music/artists/library_items",
    "albums": "music/albums/library_items",
    "playlists": "music/playlists/library_items",
    "genres": "music/genres/library_items",
    "tracks": "music/tracks/library_items",
}
PLAYER_COMMANDS = {"play_pause", "play", "pause", "stop", "next", "previous"}
PLAY_OPTIONS = {"auto", "play", "replace", "next", "add"}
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


# MA 2.10's image proxy rejects most sizes (300 gives 400/404); 512 is what MA's
# own UI asks for and works.
IMAGE_SIZE = 512


def image_url(img: dict[str, Any] | None, size: int = IMAGE_SIZE) -> str | None:
    """URL the browser can load: always via this server, so MA need not be exposed."""
    if not img or not img.get("path"):
        return None
    url = f"api/image?path={_q(img['path'])}&provider={_q(img.get('provider', ''))}&size={size}"
    if img.get("proxy_id"):
        url += f"&proxy_id={_q(img['proxy_id'])}"
    return url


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


def _elapsed(p: dict[str, Any], state: str) -> float | None:
    """Seconds into the current track, brought up to now while it plays."""
    elapsed = p.get("elapsed_time")
    if elapsed is None:
        return None
    updated = p.get("elapsed_time_last_updated")
    if state == "playing" and updated:
        elapsed += max(0.0, time.time() - updated)
    return round(elapsed, 1)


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
            "duration": media.get("duration"),
            "elapsed": _elapsed(p, state),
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


async def find_player(app: web.Application) -> dict[str, Any]:
    """The one player this app controls, matched by id or by name (case ignored)."""
    wanted = app[PLAYER_KEY].strip().casefold()
    players = await app[MA_KEY].command("players/all") or []
    for p in players:
        if p.get("player_id", "").casefold() == wanted:
            return p
    for p in players:
        if (p.get("name") or p.get("display_name") or "").strip().casefold() == wanted:
            return p
    names = ", ".join(sorted(p.get("name") or p["player_id"] for p in players if player_visible(p)))
    raise MAError(f"No player called '{app[PLAYER_KEY]}' in Music Assistant. "
                  f"Set MA_PLAYER to one of: {names}")


async def get_player(request: web.Request) -> web.Response:
    return web.json_response(simplify_player(await find_player(request.app)))


async def get_library(request: web.Request) -> web.Response:
    section = request.match_info["section"]
    if section not in LIBRARY_COMMANDS:
        raise web.HTTPNotFound(text="Unknown library section")
    extra = {"hide_empty": True} if section == "genres" else {}
    items = await request.app[MA_KEY].command(
        LIBRARY_COMMANDS[section],
        search=request.query.get("search") or None,
        limit=_int(request, "limit", 50, MAX_LIMIT),
        offset=_int(request, "offset", 0),
        order_by=None if request.query.get("search") else "sort_name",
        **extra,
    )
    return web.json_response([simplify_item(i) for i in items or []])


async def get_children(request: web.Request) -> web.Response:
    """Tracks of an album or playlist, or albums and tracks of an artist or genre."""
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
        in_library = provider == "library"
        albums = await ma.command("music/artists/artist_albums", **ident, in_library_only=in_library)
        tracks = await ma.command("music/artists/artist_tracks", **ident, in_library_only=in_library)
        return web.json_response({
            "albums": [simplify_item(a) for a in albums or []],
            "tracks": [simplify_item(t) for t in (tracks or [])[:100]],
        })
    if media_type == "genre":
        albums = await ma.command("music/genres/albums", item_id=item_id, limit=100,
                                  order_by="sort_name")
        tracks = await ma.command("music/genres/tracks", item_id=item_id, limit=100,
                                  order_by="random")
        return web.json_response({
            "albums": [simplify_item(a) for a in albums or []],
            "tracks": [simplify_item(t) for t in tracks or []],
        })
    raise web.HTTPNotFound(text="Only albums, playlists, artists and genres have children")


SEARCH_SECTIONS = ("artists", "albums", "tracks", "playlists")


async def _ma_search(request: web.Request, query: str, limit: int) -> dict[str, list]:
    result = await request.app[MA_KEY].command(
        "music/search",
        search_query=query,
        media_types=["artist", "album", "track", "playlist"],
        limit=limit,
        # Guests should find anything, so streaming services are searched too.
        library_only=request.query.get("library_only", "false") == "true",
    )
    return {key: [simplify_item(i) for i in (result or {}).get(key) or []]
            for key in SEARCH_SECTIONS}


async def search(request: web.Request) -> web.Response:
    query = request.query.get("q", "").strip()
    if not query:
        return web.json_response({})
    limit = _int(request, "limit", 12, 50)
    found = await _ma_search(request, query, limit)

    # MA only finds exact text. If nothing really matches what was typed, it may
    # be a typo: search looser variants and keep the close matches, after any
    # results MA did find.
    if fuzzy.needs_fallback(query, found):
        extra = await asyncio.gather(
            *(_ma_search(request, q, 25) for q in fuzzy.fallback_queries(query)),
            return_exceptions=True,
        )
        for key in SEARCH_SECTIONS:
            pool = [i for r in extra if isinstance(r, dict) for i in r[key]]
            known = {i["uri"] for i in found[key]}
            close = fuzzy.rank(query, [i for i in pool if i["uri"] not in known], limit)
            found[key] = (found[key] + close)[:limit]

    return web.json_response({key: items for key, items in found.items() if items})


async def play(request: web.Request) -> web.Response:
    body = await _json(request)
    uri = body.get("uri")
    option = body.get("option", "auto")
    if not uri:
        raise web.HTTPBadRequest(text="uri is required")
    if option not in PLAY_OPTIONS:
        raise web.HTTPBadRequest(text=f"option must be one of {sorted(PLAY_OPTIONS)}")
    uris = uri if isinstance(uri, list) else [uri]
    if not uris or len(uris) > 500 or not all(isinstance(u, str) for u in uris):
        raise web.HTTPBadRequest(text="uri must be a string or a list of up to 500 strings")
    player = await find_player(request.app)
    if option == "auto":
        # Guests take turns: while something plays, new picks go to the end of
        # the queue so nobody's earlier choice is cut off or removed. When
        # nothing plays (idle or paused), it starts right away; "play" inserts
        # at the current spot, so the rest of the queue is kept either way.
        state = player.get("playback_state") or player.get("state")
        option = "add" if state == "playing" else "play"
    await request.app[MA_KEY].command(
        "player_queues/play_media",
        queue_id=player["player_id"],
        media=uris,
        option=option,
        start_item=body.get("start_item") or None,
    )
    return web.json_response({"ok": True, "queued": option in ("add", "next")})


async def player_command(request: web.Request) -> web.Response:
    cmd = request.match_info["cmd"]
    ma = request.app[MA_KEY]
    if cmd not in PLAYER_COMMANDS and cmd != "volume":
        raise web.HTTPNotFound(text="Unknown player command")
    player_id = (await find_player(request.app))["player_id"]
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


def _image_candidates(ma: MAClient, q: Any, size: int) -> list[tuple[str, bool]]:
    """Ways to fetch one image, best first, as (url, send_token).

    MA versions differ in how their image proxy is addressed, so try them all:
    the opaque proxy id (newer servers), the path + provider form (older
    servers, double-encoded like MA's own client, then single-encoded), and
    for internet images the original URL itself.
    """
    from urllib.parse import quote
    base = ma.http_base
    out: list[tuple[str, bool]] = []
    if q.get("url"):
        url = q["url"]
        if not url.startswith(base + "/imageproxy"):
            raise web.HTTPBadRequest(text="Only Music Assistant images are proxied")
        out.append((url, True))
    if q.get("proxy_id"):
        # MA 2.10 answers 404 here unless fmt is given (its own URLs use fmt=jpg),
        # and only accepts some sizes, so fall back to the size MA's own UI uses.
        pid = quote(q["proxy_id"], safe="")
        for s in dict.fromkeys((size, IMAGE_SIZE)):
            out.append((f"{base}/imageproxy/{pid}?size={s}&fmt=jpg", True))
        out.append((f"{base}/imageproxy/{pid}?size={size}", True))
    path = q.get("path")
    if path:
        provider = quote(q.get("provider", ""), safe="")
        for encoded in (quote(quote(path)), quote(path, safe="")):
            out.append((f"{base}/imageproxy?path={encoded}&provider={provider}&size={size}", True))
        if path.startswith(("http://", "https://")):
            out.append((path, False))
    if not out:
        raise web.HTTPBadRequest(text="Missing image reference")
    return out


async def image(request: web.Request) -> web.StreamResponse:
    """Fetch artwork through this server, so the phone needs no access to MA itself."""
    from yarl import URL
    ma = request.app[MA_KEY]
    size = _int(request, "size", IMAGE_SIZE, 1024)
    tried = []
    for url, send_token in _image_candidates(ma, request.query, size):
        headers = ma.auth_headers() if send_token else {}
        try:
            async with ma.session.get(URL(url, encoded=True), headers=headers,
                                      timeout=ClientTimeout(total=10)) as resp:
                ctype = resp.content_type or ""
                if resp.status == 200 and ctype.startswith("image/"):
                    return web.Response(body=await resp.read(), content_type=ctype,
                                        headers={"Cache-Control": "public, max-age=604800"})
                tried.append(f"{resp.status} {ctype}")
        except (ClientError, TimeoutError) as err:
            tried.append(type(err).__name__)
    LOGGER.warning("No image for %s (tried: %s)", dict(request.query), ", ".join(tried))
    raise web.HTTPNotFound()


async def status(request: web.Request) -> web.Response:
    ma = request.app[MA_KEY]
    try:
        player = await find_player(request.app)
    except MAError as err:
        return web.json_response({"app_version": __version__, "connected": ma.connected,
                                  "error": str(err)}, status=503)
    info = ma.server_info or {}
    return web.json_response({
        "app_version": __version__,
        "connected": True,
        "player": player.get("name"),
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


async def to_home(request: web.Request) -> web.Response:
    raise web.HTTPFound("/")


async def index(request: web.Request) -> web.FileResponse:
    return web.FileResponse(STATIC_DIR / "index.html", headers={"Cache-Control": "no-cache"})


def create_app(ma: MAClient | None = None, player: str | None = None) -> web.Application:
    if ma is None:
        ma = MAClient(
            os.environ.get("MA_URL", "http://homeassistant.local:8095"),
            os.environ.get("MA_TOKEN") or None,
        )
    app = web.Application(middlewares=[errors_middleware])
    app[MA_KEY] = ma
    app[PLAYER_KEY] = player or os.environ.get("MA_PLAYER", "Living Room")

    async def lifecycle(app: web.Application):
        await ma.start()
        yield
        await ma.close()

    app.cleanup_ctx.append(lifecycle)
    app.router.add_get("/", index)
    # An older jukebox app lived at /jukebox and its QR code is already printed.
    app.router.add_get(r"/jukebox{rest:(/.*)?}", to_home)
    app.router.add_get("/api/status", status)
    app.router.add_get("/api/player", get_player)
    app.router.add_post("/api/player/{cmd}", player_command)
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
