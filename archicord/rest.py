"""Minimal discord rest client for bot tokens, plus file downloads.

User accounts do not use this: they go through discord.py-self, which talks
like the official client (see userapi.py). Both expose the same methods and
return the api's raw json.
"""

import asyncio
import logging
import time
from collections.abc import AsyncIterator

import aiohttp

log = logging.getLogger(__name__)
API = "https://discord.com/api/v10"


class DiscordError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(f"{status}: {message}")
        self.status = status


class Forbidden(DiscordError):
    pass


class NotFound(DiscordError):
    pass


class BotApi:
    kind = "bot"

    def __init__(self, token: str, session: aiohttp.ClientSession):
        self.token = token
        self.session = session
        self._buckets: dict[str, float] = {}  # route -> unix time it may be used again

    async def request(self, method: str, path: str, *, route: str | None = None, json=None, **params):
        """Rate limits handled like DiscordChatExporter: no fixed delay; when a bucket
        is used up wait its reset time + 1 s (capped at 60 s); on 429 wait retry_after
        + 1 s (8 tries); on 5xx back off 1, 2, 4, 8 s."""
        route = route or path
        query = {k: v for k, v in params.items() if v is not None}
        server_errors = 0
        for _ in range(8):
            wait = self._buckets.get(route, 0) - time.monotonic()
            if wait > 0:
                await asyncio.sleep(wait)
            async with self.session.request(
                    method, API + path, params=query, json=json,
                    headers={"Authorization": f"Bot {self.token}",
                             "User-Agent": "DiscordBot (https://github.com/abwlodar/archicord, 0.1)"}) as resp:
                if resp.headers.get("X-RateLimit-Remaining") == "0":
                    reset = float(resp.headers.get("X-RateLimit-Reset-After", 1)) + 1
                    self._buckets[route] = time.monotonic() + min(reset, 60)
                if resp.status == 429:
                    retry = float((await resp.json()).get("retry_after", 1)) + 1
                    log.info("rate limited on %s, waiting %.1fs", route, retry)
                    await asyncio.sleep(retry)
                    continue
                if resp.status >= 500 and server_errors < 4:
                    await asyncio.sleep(2 ** server_errors)
                    server_errors += 1
                    continue
                if resp.status == 403:
                    raise Forbidden(403, await resp.text())
                if resp.status == 404:
                    raise NotFound(404, await resp.text())
                if resp.status >= 400:
                    raise DiscordError(resp.status, await resp.text())
                return await resp.json() if resp.status != 204 else None
        raise DiscordError(429, f"still rate limited on {route}")

    async def me(self):
        return await self.request("GET", "/users/@me")

    async def guilds(self):
        return await self.request("GET", "/users/@me/guilds", with_counts="true")

    async def guild(self, guild_id: int):
        return await self.request("GET", f"/guilds/{guild_id}", route="/guilds/id", with_counts="true")

    async def channels(self, guild_id: int):
        return await self.request("GET", f"/guilds/{guild_id}/channels", route="/guilds/id/channels")

    async def messages(self, channel_id: int, before: int | None = None, after: int | None = None,
                       limit: int = 100):
        return await self.request("GET", f"/channels/{channel_id}/messages", route=f"/channels/{channel_id}/messages",
                                  before=before, after=after, limit=limit)

    async def active_threads(self, guild_id: int):
        return (await self.request("GET", f"/guilds/{guild_id}/threads/active",
                                   route="/guilds/id/threads/active")).get("threads", [])

    async def archived_threads(self, channel_id: int, private: bool, before: str | None = None):
        kind = "private" if private else "public"
        return await self.request("GET", f"/channels/{channel_id}/threads/archived/{kind}",
                                  route=f"/channels/id/threads/archived/{kind}", before=before, limit=100)

    async def members(self, guild_id: int, after: int | None = None):
        return await self.request("GET", f"/guilds/{guild_id}/members", route="/guilds/id/members",
                                  after=after or 0, limit=1000)

    async def private_channels(self):
        return []  # bots have no dm list worth archiving

    async def profile(self, user_id: int):
        return None  # bios and nitro are only visible to user accounts


async def http_chunks(session: aiohttp.ClientSession, url: str) -> AsyncIterator[bytes]:
    """Stream a cdn file. Raises DiscordError on http errors (expired links give 404/403).
    A plain user agent: imgur and others answer 429 to aiohttp's default one."""
    async with session.get(url, headers={"User-Agent": "archicord"}) as resp:
        if resp.status != 200:
            raise DiscordError(resp.status, f"download failed: {url.split('?')[0]}")
        async for chunk in resp.content.iter_chunked(1 << 16):
            yield chunk
