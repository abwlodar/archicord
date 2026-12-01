"""User accounts through discord.py-self.

discord.py-self talks to discord like the official client (user agent, super
properties, tls fingerprint), which is the account's best chance not to be
flagged. We only use its raw http layer (same json as rest.BotApi) and its
gateway connection, which stays open and idle like a real client.

Automating a user account is against discord's terms of service.
"""

import asyncio
import functools
import logging

from .rest import DiscordError, Forbidden, NotFound

log = logging.getLogger(__name__)


def _translated(fn):
    """discord.py-self raises its own exceptions; the sync engine expects rest's."""
    @functools.wraps(fn)
    async def wrapper(*args, **kwargs):
        try:
            return await fn(*args, **kwargs)
        except Exception as e:
            status = getattr(e, "status", None)
            if status is None:
                raise
            if status == 403:
                raise Forbidden(403, str(e)) from e
            if status == 404:
                raise NotFound(404, str(e)) from e
            raise DiscordError(status, str(e)) from e
    return wrapper


def _member_json(m) -> dict:
    """A discord.py Member object back into the api's member json shape."""
    u = m._user if hasattr(m, "_user") else m
    return {
        "user": {"id": str(m.id), "username": u.name, "global_name": getattr(u, "global_name", None),
                 "avatar": u._avatar if hasattr(u, "_avatar") else None, "bot": u.bot,
                 "discriminator": u.discriminator},
        "nick": m.nick,
        "roles": [str(r) for r in getattr(m, "_roles", [])],
        "joined_at": m.joined_at.isoformat() if m.joined_at else None,
    }


def _thread_json(t) -> dict:
    return {"id": str(t.id), "guild_id": str(t.guild.id), "parent_id": str(t.parent_id), "type": t.type.value,
            "name": t.name, "thread_metadata": {"archived": t.archived}}


class UserApi:
    kind = "user"

    def __init__(self, client):
        self.client = client
        self.http = client.http

    @classmethod
    async def start(cls, token: str, ready_timeout: float = 120) -> "UserApi":
        """Log in and keep the gateway connected in the background."""
        import discord  # discord.py-self, only needed for user accounts

        client = discord.Client()
        await client.login(token)
        client.loop.create_task(client.connect(reconnect=True))
        await asyncio.wait_for(client.wait_until_ready(), ready_timeout)
        return cls(client)

    async def close(self) -> None:
        await self.client.close()

    @_translated
    async def me(self):
        return await self.http.get_me()

    @_translated
    async def guilds(self):
        return await self.http.get_guilds(with_counts=True)

    @_translated
    async def guild(self, guild_id: int):
        return await self.http.get_guild(guild_id, with_counts=True)

    @_translated
    async def channels(self, guild_id: int):
        return await self.http.get_all_guild_channels(guild_id)

    @_translated
    async def messages(self, channel_id: int, before: int | None = None, after: int | None = None,
                       limit: int = 100):
        return await self.http.logs_from(channel_id, limit, before=before, after=after)

    @_translated
    async def active_threads(self, guild_id: int):
        # user accounts have no "active threads" endpoint; the gateway cache knows them
        guild = self.client.get_guild(guild_id)
        return [_thread_json(t) for t in guild.threads] if guild else []

    @_translated
    async def archived_threads(self, channel_id: int, private: bool, before: str | None = None):
        if private:
            return await self.http.get_joined_private_archived_threads(channel_id, before, 100)
        return await self.http.get_public_archived_threads(channel_id, before, 100)

    @_translated
    async def members(self, guild_id: int, after: int | None = None):
        """Collected from the member sidebar like the client does; all at once."""
        if after is not None:
            return []
        guild = self.client.get_guild(guild_id)
        if guild is None:
            return []
        readable = [c for c in guild.text_channels if guild.me is None or c.permissions_for(guild.me).read_messages]
        try:
            members = await guild.fetch_members(channels=readable[:5], cache=False, force_scraping=True, delay=1)
        except Exception as e:  # scraping is best effort; fall back to what the gateway already knows
            log.warning("member scraping failed in %s: %s", guild.name, e)
            members = list(guild.members)
        return [_member_json(m) for m in members]

    @_translated
    async def private_channels(self):
        return await self.http.get_private_channels()

    @_translated
    async def profile(self, user_id: int):
        return await self.http.get_user_profile(user_id, with_mutual_guilds=False)
