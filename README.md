# maweb: a family remote for Music Assistant

A small web app that lets anyone on your home network browse your
[Music Assistant](https://music-assistant.io) library and play music on one
speaker (set by `MA_PLAYER`, "Living Room" by default) from an iPhone, or
anything with a browser. Nobody signs in: the app
holds one Music Assistant token on the server and never sends it to browsers.

What family members can do: browse artists, albums, genres and playlists;
search; play now or add to the queue; play/pause, skip and change volume.
What they can't do: pick another speaker, change settings, edit the library, or
anything else in MA. The speaker is fixed on the server, not in the browser.

## Setup

1. **Make a user for the family in Music Assistant.** In the MA web UI, add a
   regular (non-admin) user, e.g. `family`. Sign in as that user, open the
   profile, and create a **long-lived token**. Copy it.
2. **Configure.** `cp .env.example .env`, then set `MA_URL`, `MA_TOKEN` and
   `MA_PLAYER`. With the Home Assistant add-on, `MA_URL` is your HA machine's
   IP on port 8095, e.g. `http://192.168.1.10:8095` (open that in a browser to
   check: you should see MA's own login page).
3. **Run it**, either way:
   - Docker (works on a Raspberry Pi): `docker compose up -d --build`
   - Python 3.11+: `pip install -r requirements.txt`, then
     `set -a; . ./.env; set +a; python -m maweb`
4. **On each iPhone:** open `http://<server-ip>:8099` in Safari, tap Share ›
   **Add to Home Screen**. It then opens full-screen like an app.

`http://<server-ip>:8099/api/status` shows whether the app can reach MA and
find the speaker. If the name doesn't match, the error lists the speakers MA has.

## Notes

- Anyone who can reach port 8099 can control your music, so keep it on your
  home network (or behind a VPN) rather than exposing it to the internet.
- Album art is fetched through this app, so phones only need to reach this app,
  not MA itself.
- Older MA servers (API schema below 28) don't need a token; leave `MA_TOKEN` empty.

## Development

```
pip install -r requirements-dev.txt
pytest
```

`python -m tests.mock_ma` runs a fake MA server on port 8095 so you can try the
UI without a real one: `MA_URL=http://localhost:8095 MA_TOKEN=test-token python -m maweb`.
