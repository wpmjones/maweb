import pytest

from maweb.app import create_app
from maweb.ma_client import MAClient
from tests.mock_ma import TOKEN, make_mock


@pytest.fixture
async def setup(aiohttp_server, aiohttp_client):
    # server first, so the app (and its MA connection) closes before the mock does
    async def _setup(schema=28, token=TOKEN):
        mock = make_mock(schema)
        server = await aiohttp_server(mock)
        app = create_app(MAClient(str(server.make_url("")), token))
        return await aiohttp_client(app), mock
    return _setup


async def test_players_filters_hidden_and_unavailable(setup):
    client, _ = await setup()
    resp = await client.get("/api/players")
    assert resp.status == 200
    players = await resp.json()
    assert [p["name"] for p in players] == ["Den", "Kitchen"]
    kitchen = players[1]
    assert kitchen["state"] == "playing"
    assert kitchen["now_playing"]["title"] == "Blue Train"
    assert kitchen["now_playing"]["image"].startswith("api/image?url=")


async def test_bad_token_reports_error(setup):
    client, _ = await setup(token="wrong")
    resp = await client.get("/api/players")
    assert resp.status == 502
    assert "rejected the token" in (await resp.json())["error"]


async def test_missing_token(setup):
    client, _ = await setup(token=None)
    resp = await client.get("/api/status")
    assert resp.status == 503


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
    assert items[0]["image"] == "api/image?proxy_id=abc123&size=300"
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


async def test_search(setup):
    client, _ = await setup()
    data = await (await client.get("/api/search?q=coltrane")).json()
    assert set(data) == {"artists", "albums", "tracks"}


async def test_play(setup):
    client, mock = await setup()
    resp = await client.post("/api/play", json={"player_id": "den", "uri": "library://album/1",
                                                "start_item": "11"})
    assert resp.status == 200
    cmd, args = mock["calls"][-1]
    assert cmd == "player_queues/play_media"
    assert args == {"queue_id": "den", "media": ["library://album/1"], "option": "play",
                    "start_item": "11"}


async def test_play_rejects_bad_option(setup):
    client, _ = await setup()
    resp = await client.post("/api/play", json={"player_id": "den", "uri": "x", "option": "x"})
    assert resp.status == 400


async def test_player_commands(setup):
    client, mock = await setup()
    assert (await client.post("/api/players/den/next")).status == 200
    assert mock["calls"][-1] == ("players/cmd/next", {"player_id": "den"})
    assert (await client.post("/api/players/den/volume", json={"level": 150})).status == 200
    assert mock["calls"][-1] == ("players/cmd/volume_set", {"player_id": "den", "volume_level": 100})
    assert (await client.post("/api/players/den/power")).status == 404


async def test_image_proxy_sends_token(setup):
    client, _ = await setup()
    resp = await client.get("/api/image?proxy_id=abc123")
    assert resp.status == 200
    assert await resp.read() == b"\x89PNG fake"


async def test_image_proxy_only_ma_urls(setup):
    client, _ = await setup()
    resp = await client.get("/api/image?url=http://evil.example/imageproxy/x")
    assert resp.status == 400


async def test_index_and_manifest(setup):
    client, _ = await setup()
    assert "Choose a speaker" in await (await client.get("/")).text()
    resp = await client.get("/manifest.webmanifest")
    assert resp.content_type == "application/manifest+json"
    assert (await client.get("/static/app.js")).status == 200
