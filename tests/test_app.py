import pytest

from maweb.app import create_app
from maweb.ma_client import MAClient
from tests.mock_ma import TOKEN, make_mock


@pytest.fixture
async def setup(aiohttp_server, aiohttp_client):
    # server first, so the app (and its MA connection) closes before the mock does
    async def _setup(schema=28, token=TOKEN, player="living room"):
        mock = make_mock(schema)
        server = await aiohttp_server(mock)
        app = create_app(MAClient(str(server.make_url("")), token), player=player)
        return await aiohttp_client(app), mock
    return _setup


async def test_locked_player_found_by_name(setup):
    client, _ = await setup()
    resp = await client.get("/api/player")
    assert resp.status == 200
    player = await resp.json()
    assert player["name"] == "Living Room"
    assert player["state"] == "playing"
    assert player["now_playing"]["title"] == "Blue Train"
    assert player["now_playing"]["image"].startswith("api/image?url=")
    assert player["now_playing"]["duration"] == 643
    assert 64 <= player["now_playing"]["elapsed"] <= 70  # 60s + ~5s since MA's update


async def test_locked_player_found_by_id(setup):
    client, _ = await setup(player="media_player.living_room")
    assert (await (await client.get("/api/player")).json())["name"] == "Living Room"


async def test_missing_player_lists_choices(setup):
    client, _ = await setup(player="Garage")
    resp = await client.get("/api/player")
    assert resp.status == 502
    error = (await resp.json())["error"]
    assert "Garage" in error and "Den, Living Room" in error


async def test_bad_token_reports_error(setup):
    client, _ = await setup(token="wrong")
    resp = await client.get("/api/player")
    assert resp.status == 502
    assert "rejected the token" in (await resp.json())["error"]


async def test_missing_token(setup):
    client, _ = await setup(token=None)
    resp = await client.get("/api/status")
    assert resp.status == 503
    assert (await resp.json())["app_version"]


async def test_status_shows_app_version(setup):
    from maweb import __version__
    client, _ = await setup()
    data = await (await client.get("/api/status")).json()
    assert data["app_version"] == __version__ and data["player"] == "Living Room"


async def test_old_server_without_auth(setup):
    client, mock = await setup(schema=27, token=None)
    resp = await client.get("/api/library/albums")
    assert resp.status == 200
    assert all(cmd != "auth" for cmd, _ in mock["calls"])


async def test_library_albums_shape(setup):
    client, mock = await setup()
    items = await (await client.get("/api/library/albums?limit=10")).json()
    assert items[0]["name"] == "Blue Train"
    assert items[0]["subtitle"] == "John Coltrane · 1957"
    assert items[0]["image"] == ("api/image?path=%2Fmusic%2Fcover.jpg&provider=filesystem"
                                 "&size=512&proxy_id=abc123")
    cmd, args = mock["calls"][-1]
    assert cmd == "music/albums/library_items" and args["limit"] == 10
    assert "search" not in args  # None values are not sent


async def test_partial_results_are_joined(setup):
    client, _ = await setup()
    items = await (await client.get("/api/library/tracks")).json()
    assert [t["name"] for t in items] == ["Blue Train", "Moment's Notice", "Locomotion"]


async def test_unknown_section(setup):
    client, _ = await setup()
    assert (await client.get("/api/library/settings")).status == 404


async def test_artist_detail(setup):
    client, _ = await setup()
    data = await (await client.get("/api/items/artist/library/7")).json()
    assert data["albums"][0]["name"] == "Blue Train"
    assert len(data["tracks"]) == 3


async def test_genres(setup):
    client, mock = await setup()
    genres = await (await client.get("/api/library/genres")).json()
    assert genres[0]["name"] == "Jazz" and genres[0]["media_type"] == "genre"
    assert mock["calls"][-1][1]["hide_empty"] is True
    data = await (await client.get("/api/items/genre/library/5")).json()
    assert data["albums"][0]["name"] == "Blue Train"
    assert len(data["tracks"]) == 3


async def test_play_list_of_uris(setup):
    client, mock = await setup()
    uris = ["library://track/10", "library://track/11"]
    assert (await client.post("/api/play", json={"uri": uris})).status == 200
    assert mock["calls"][-1][1]["media"] == uris


async def test_search_with_typo_finds_close_matches(setup):
    client, mock = await setup()
    data = await (await client.get("/api/search?q=blu%20trian")).json()
    assert data["albums"][0]["name"] == "Blue Train"
    assert data["tracks"][0]["name"] == "Blue Train"  # closest first
    assert "Locomotion" not in [t["name"] for t in data["tracks"]]
    searched = [a["search_query"] for c, a in mock["calls"] if c == "music/search"]
    assert searched[0] == "blu trian" and len(searched) > 1


async def test_exact_search_does_not_fan_out(setup):
    client, mock = await setup()
    data = await (await client.get("/api/search?q=locomotion")).json()
    assert [t["name"] for t in data["tracks"]] == ["Locomotion"]
    assert sum(c == "music/search" for c, _ in mock["calls"]) == 1


async def test_search_nonsense_finds_nothing(setup):
    client, _ = await setup()
    assert await (await client.get("/api/search?q=zzqxv")).json() == {}


async def test_search(setup):
    client, mock = await setup()
    data = await (await client.get("/api/search?q=coltrane")).json()
    assert set(data) == {"artists", "albums", "tracks"}
    assert mock["calls"][-1][1]["library_only"] is False  # streaming services too


async def test_play(setup):
    client, mock = await setup()
    # a player_id from the browser is ignored: only the locked player is used
    resp = await client.post("/api/play", json={"player_id": "den", "uri": "library://album/1",
                                                "start_item": "11"})
    assert resp.status == 200
    cmd, args = mock["calls"][-1]
    assert cmd == "player_queues/play_media"
    # Living Room is playing in the mock, so the pick is added to the queue
    assert args == {"queue_id": "media_player.living_room", "media": ["library://album/1"], "option": "add",
                    "start_item": "11"}


async def test_play_starts_right_away_when_nothing_plays(setup):
    from tests.mock_ma import PLAYERS
    client, mock = await setup()
    PLAYERS[0]["playback_state"] = "idle"
    try:
        resp = await client.post("/api/play", json={"uri": "library://track/10"})
        assert (await resp.json())["queued"] is False
        assert mock["calls"][-1][1]["option"] == "play"
    finally:
        PLAYERS[0]["playback_state"] = "playing"


async def test_play_queues_while_playing(setup):
    client, mock = await setup()
    resp = await client.post("/api/play", json={"uri": "library://track/10"})
    assert (await resp.json())["queued"] is True
    assert mock["calls"][-1][1]["option"] == "add"


async def test_play_rejects_bad_option(setup):
    client, _ = await setup()
    resp = await client.post("/api/play", json={"uri": "x", "option": "x"})
    assert resp.status == 400


async def test_player_commands(setup):
    client, mock = await setup()
    lr = "media_player.living_room"
    assert (await client.post("/api/player/next")).status == 200
    assert mock["calls"][-1] == ("players/cmd/next", {"player_id": lr})
    assert (await client.post("/api/player/volume", json={"level": 150})).status == 200
    assert mock["calls"][-1] == ("players/cmd/volume_set", {"player_id": lr, "volume_level": 100})
    assert (await client.post("/api/player/power")).status == 404


async def test_image_proxy_sends_token(setup):
    client, mock = await setup()
    resp = await client.get("/api/image?proxy_id=abc123")
    assert resp.status == 200
    assert mock["image_requests"] == ["/imageproxy/abc123?size=512&fmt=jpg"]


async def test_image_unsupported_size_falls_back_to_512(setup):
    client, mock = await setup()
    resp = await client.get("/api/image?proxy_id=abc123&size=300")
    assert resp.status == 200
    assert mock["image_requests"] == ["/imageproxy/abc123?size=300&fmt=jpg",
                                      "/imageproxy/abc123?size=512&fmt=jpg"]
    assert await resp.read() == b"\x89PNG fake"


async def test_image_falls_back_to_path_form(setup):
    client, mock = await setup()
    resp = await client.get("/api/image?proxy_id=missing&path=/music/a%20b.jpg&provider=filesystem")
    assert resp.status == 200
    with_fmt, without_fmt, second = mock["image_requests"][:3]
    assert with_fmt == "/imageproxy/missing?size=512&fmt=jpg"
    assert without_fmt.startswith("/imageproxy/missing")
    assert second == "/imageproxy?path=/music/a%2520b.jpg&provider=filesystem&size=512"


async def test_image_not_found(setup):
    client, _ = await setup()
    assert (await client.get("/api/image?proxy_id=missing")).status == 404


async def test_image_proxy_only_ma_urls(setup):
    client, _ = await setup()
    resp = await client.get("/api/image?url=http://evil.example/imageproxy/x")
    assert resp.status == 400


async def test_old_jukebox_qr_code_still_works(setup):
    client, _ = await setup()
    for path in ("/jukebox", "/jukebox/", "/jukebox/index.html"):
        resp = await client.get(path, allow_redirects=False)
        assert resp.status == 302 and resp.headers["Location"] == "/", path
    resp = await client.get("/jukebox")
    assert "Playing on" in await resp.text()


async def test_index_and_manifest(setup):
    client, _ = await setup()
    assert "Playing on" in await (await client.get("/")).text()
    resp = await client.get("/manifest.webmanifest")
    assert resp.content_type == "application/manifest+json"
    assert (await client.get("/static/app.js")).status == 200
