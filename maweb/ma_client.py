"""Minimal Music Assistant WebSocket client.

Holds one long-lived, authenticated connection to the MA server and lets the
web app send commands over it. Written against the MA WebSocket API
(ws://<host>:8095/ws). Only what this app needs is implemented.
"""

from __future__ import annotations

import asyncio
import itertools
import logging
from typing import Any

import aiohttp

LOGGER = logging.getLogger(__name__)

# Servers with this schema version or newer require the "auth" command.
AUTH_SCHEMA_VERSION = 28


class MAError(Exception):
    """A command failed or the server could not be reached."""


class MAClient:
    """One shared connection to Music Assistant, reconnecting when it drops."""

    def __init__(self, server_url: str, token: str | None, timeout: float = 20) -> None:
        self.server_url = server_url.rstrip("/")
        self.token = token
        self.timeout = timeout
        self.server_info: dict[str, Any] | None = None
        self._session: aiohttp.ClientSession | None = None
        self._ws: aiohttp.ClientWebSocketResponse | None = None
        self._reader: asyncio.Task | None = None
        self._futures: dict[str, asyncio.Future] = {}
        self._partials: dict[str, list[Any]] = {}
        self._ids = itertools.count(1)
        self._connect_lock = asyncio.Lock()

    @property
    def ws_url(self) -> str:
        url = self.server_url.replace("http://", "ws://").replace("https://", "wss://")
        return url if url.endswith("/ws") else f"{url}/ws"

    @property
    def http_base(self) -> str:
        url = self.server_url
        return url[: -len("/ws")] if url.endswith("/ws") else url

    @property
    def connected(self) -> bool:
        return self._ws is not None and not self._ws.closed

    async def start(self) -> None:
        self._session = aiohttp.ClientSession()

    async def close(self) -> None:
        if self._reader:
            self._reader.cancel()
        if self._ws and not self._ws.closed:
            await self._ws.close()
        if self._session:
            await self._session.close()

    @property
    def session(self) -> aiohttp.ClientSession:
        assert self._session is not None, "call start() first"
        return self._session

    async def _ensure_connected(self) -> None:
        if self.connected:
            return
        async with self._connect_lock:
            if self.connected:
                return
            await self._connect()

    async def _connect(self) -> None:
        LOGGER.info("Connecting to Music Assistant at %s", self.ws_url)
        try:
            ws = await self.session.ws_connect(self.ws_url, heartbeat=30, max_msg_size=0)
        except (aiohttp.ClientError, OSError) as err:
            raise MAError(f"Cannot reach Music Assistant at {self.ws_url}: {err}") from err

        # The server opens with a ServerInfo message.
        info = await ws.receive_json(timeout=self.timeout)
        self.server_info = info
        schema = int(info.get("schema_version", 0))

        if schema >= AUTH_SCHEMA_VERSION:
            if not self.token:
                await ws.close()
                raise MAError(
                    "This Music Assistant server needs a long-lived token: set MA_TOKEN."
                )
            await ws.send_json({"message_id": "auth", "command": "auth",
                                "args": {"token": self.token}})
            while True:
                msg = await ws.receive_json(timeout=self.timeout)
                if msg.get("message_id") == "auth":
                    break
            if "error_code" in msg or not msg.get("result"):
                await ws.close()
                raise MAError(f"Music Assistant rejected the token: {msg.get('details')}")

        self._ws = ws
        self._reader = asyncio.create_task(self._read_loop(ws))
        LOGGER.info("Connected: MA %s (schema %s)", info.get("server_version"), schema)

    async def _read_loop(self, ws: aiohttp.ClientWebSocketResponse) -> None:
        try:
            async for raw in ws:
                if raw.type != aiohttp.WSMsgType.TEXT:
                    continue
                msg = raw.json()
                msg_id = str(msg.get("message_id", ""))
                fut = self._futures.get(msg_id)
                if fut is None:
                    continue  # an event, or a reply nobody waits for
                if "error_code" in msg:
                    self._partials.pop(msg_id, None)
                    fut.set_exception(MAError(msg.get("details") or f"error {msg['error_code']}"))
                elif msg.get("partial"):
                    self._partials.setdefault(msg_id, []).extend(msg.get("result") or [])
                else:
                    result = msg.get("result")
                    if msg_id in self._partials:
                        result = self._partials.pop(msg_id) + list(result or [])
                    fut.set_result(result)
        finally:
            for fut in self._futures.values():
                if not fut.done():
                    fut.set_exception(MAError("Connection to Music Assistant was lost"))
            self._partials.clear()
            LOGGER.warning("Disconnected from Music Assistant")

    async def command(self, command: str, **args: Any) -> Any:
        """Send a command and wait for its result. None-valued args are left out."""
        args = {k: v for k, v in args.items() if v is not None}
        for attempt in (1, 2):
            await self._ensure_connected()
            assert self._ws is not None
            msg_id = f"m{next(self._ids)}"
            fut: asyncio.Future = asyncio.get_running_loop().create_future()
            self._futures[msg_id] = fut
            try:
                await self._ws.send_json({"message_id": msg_id, "command": command, "args": args})
                return await asyncio.wait_for(fut, self.timeout)
            except (ConnectionResetError, aiohttp.ClientError) as err:
                if attempt == 2:
                    raise MAError(str(err)) from err
                if self._ws:
                    await self._ws.close()
            except asyncio.TimeoutError as err:
                raise MAError(f"Music Assistant did not answer '{command}' in time") from err
            finally:
                self._futures.pop(msg_id, None)
        raise MAError("unreachable")

    def auth_headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"} if self.token else {}
