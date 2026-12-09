"""A tiny fake Music Assistant server for tests and for trying the UI without MA."""

from aiohttp import web

TOKEN = "test-token"

ALBUM = {"item_id": "1", "provider": "library", "media_type": "album", "uri": "library://album/1",
         "name": "Blue Train", "year": 1957, "artists": [{"name": "John Coltrane"}],
         "image": {"type": "thumb", "path": "/music/cover.jpg", "provider": "filesystem",
                   "proxy_id": "abc123"}}
ARTIST = {"item_id": "7", "provider": "library", "media_type": "artist",
          "uri": "library://artist/7", "name": "John Coltrane",
          "metadata": {"images": [{"type": "thumb", "path": "http://x/a.jpg", "provider": "x"}]}}
GENRE = {"item_id": "5", "provider": "library", "media_type": "genre",
         "uri": "library://genre/5", "name": "Jazz"}
TRACKS = [{"item_id": str(i), "provider": "library", "media_type": "track",
           "uri": f"library://track/{i}", "name": n, "duration": 400,
           "artists": [{"name": "John Coltrane"}], "album": {"name": "Blue Train"}}
          for i, n in enumerate(["Blue Train", "Moment's Notice", "Locomotion"], start=10)]
PLAYERS = [
    {"player_id": "media_player.living_room", "name": "Living Room", "available": True, "enabled": True,
     "playback_state": "playing", "volume_level": 30,
     "elapsed_time": 60.0, "elapsed_time_last_updated": 0,  # set at request time
     "current_media": {"uri": "x", "title": "Blue Train", "artist": "John Coltrane",
                       "duration": 643,
                       "image_url": "http://ma/imageproxy/abc123?size=512"}},
    {"player_id": "den", "name": "Den", "available": True, "enabled": True,
     "playback_state": "idle", "volume_level": 10},
    {"player_id": "hidden", "name": "Hidden", "available": True, "enabled": True,
     "hide_in_ui": True},
    {"player_id": "gone", "name": "Gone", "available": False, "enabled": True},
]


def make_mock(schema: int = 28) -> web.Application:
    app = web.Application()
    app["calls"] = []
    app["image_requests"] = []

    async def ws_handler(request):
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        await ws.send_json({"server_id": "mock", "server_version": "2.7.0",
                            "schema_version": schema, "min_supported_schema_version": 24})
        authed = schema < 28
        async for msg in ws:
            data = msg.json()
            mid, cmd, args = data["message_id"], data["command"], data.get("args") or {}
            app["calls"].append((cmd, args))
            if cmd == "auth":
                authed = args.get("token") == TOKEN
                await ws.send_json({"message_id": mid, "result": authed} if authed else
                                   {"message_id": mid, "error_code": 20, "details": "bad token"})
                continue
            if not authed:
                await ws.send_json({"message_id": mid, "error_code": 20, "details": "auth"})
                continue
            # an unrelated event in between, like the real server sends
            await ws.send_json({"event": "player_updated", "object_id": "den", "data": {}})
            if cmd == "players/all":
                import time
                PLAYERS[0]["elapsed_time_last_updated"] = time.time() - 5
                await ws.send_json({"message_id": mid, "result": PLAYERS})
            elif cmd == "music/albums/library_items":
                await ws.send_json({"message_id": mid, "result": [ALBUM]})
            elif cmd == "music/artists/library_items":
                await ws.send_json({"message_id": mid, "result": [ARTIST]})
            elif cmd == "music/tracks/library_items":
                # chunked (partial) reply, like the real server for big lists
                await ws.send_json({"message_id": mid, "result": TRACKS[:2], "partial": True})
                await ws.send_json({"message_id": mid, "result": TRACKS[2:]})
            elif cmd == "music/playlists/library_items":
                await ws.send_json({"message_id": mid, "result": []})
            elif cmd == "music/genres/library_items":
                await ws.send_json({"message_id": mid, "result": [GENRE]})
            elif cmd == "music/genres/albums":
                await ws.send_json({"message_id": mid, "result": [ALBUM]})
            elif cmd == "music/genres/tracks":
                await ws.send_json({"message_id": mid, "result": TRACKS})
            elif cmd == "music/albums/album_tracks":
                await ws.send_json({"message_id": mid, "result": TRACKS})
            elif cmd == "music/artists/artist_albums":
                await ws.send_json({"message_id": mid, "result": [ALBUM]})
            elif cmd == "music/artists/artist_tracks":
                await ws.send_json({"message_id": mid, "result": TRACKS})
            elif cmd == "music/search":
                # like MA: only names (or artist names) that contain the query
                q = args["search_query"].lower()

                def hit(item):
                    names = [item["name"]] + [a["name"] for a in item.get("artists", [])]
                    return any(q in n.lower() for n in names)
                await ws.send_json({"message_id": mid, "result": {
                    "artists": [a for a in [ARTIST] if hit(a)],
                    "albums": [a for a in [ALBUM] if hit(a)],
                    "tracks": [t for t in TRACKS if hit(t)],
                    "playlists": [], "radio": []}})
            elif cmd.startswith("players/cmd/") or cmd == "player_queues/play_media":
                await ws.send_json({"message_id": mid, "result": None})
            else:
                await ws.send_json({"message_id": mid, "error_code": 1,
                                    "details": f"unknown command {cmd}"})
        return ws

    async def imageproxy(request):
        app["image_requests"].append(str(request.rel_url))
        if request.headers.get("Authorization") != f"Bearer {TOKEN}":
            return web.Response(status=401)
        if request.match_info.get("proxy_id") == "missing":
            return web.Response(status=404)
        if request.match_info.get("proxy_id") and request.query.get("size") not in ("512", None):
            return web.Response(status=400, text="unsupported size")  # like MA 2.10
        return web.Response(body=b"\x89PNG fake", content_type="image/png")

    app.router.add_get("/ws", ws_handler)
    app.router.add_get("/imageproxy/{proxy_id}", imageproxy)
    app.router.add_get("/imageproxy", imageproxy)
    return app


if __name__ == "__main__":
    web.run_app(make_mock(), port=8095)
