<p align="center">
  <img src=".github/banner.png" alt="archicord: self-hosted discord archive" width="100%">
</p>

<p align="center">
  <a href="https://github.com/abwlodar/archicord/stargazers"><img src="https://img.shields.io/github/stars/abwlodar/archicord?style=flat&logo=github&label=star%20it%20on%20github" alt="star it on github"></a>
  <a href="https://github.com/abwlodar/archicord/actions/workflows/docker.yml"><img src="https://github.com/abwlodar/archicord/actions/workflows/docker.yml/badge.svg" alt="build"></a>
  <a href="https://github.com/abwlodar/archicord/pkgs/container/archicord"><img src="https://img.shields.io/badge/docker-ghcr.io%2Fabwlodar%2Farchicord-2496ED?logo=docker&logoColor=white" alt="docker image"></a>
  <a href="https://abwlodar.github.io/archicord/"><img src="https://img.shields.io/badge/website-abwlodar.github.io%2Farchicord-5865F2" alt="website"></a>
  <a href="LICENSE"><img src="https://img.shields.io/github/license/abwlodar/archicord" alt="mit license"></a>
</p>

# archicord

self-hosted discord archive in one small container.

- messages, threads, forum posts, attachments, members, roles and dms in one sqlite file
- what a message carries besides text too: embeds and link previews, forwarded messages,
  stickers, polls with their votes, custom emoji, who ran a bot's command, forum tags
- attachment deduplication: every file stored once, by content hash. the same image posted
  1000 times is one file
- no paths in the database: the data directory, or a server's zip snapshot, works wherever you
  put it
- nothing is lost: deleted messages stay (shown in red), edits keep every previous version
- discord-like browser with search: `from:` `in:` `has:` `mentions:` `before:` `after:` `during:`
  `author_type:` `pinned:` `is:deleted` `is:edited`, or a regex
- [DiscordChatExporter](https://github.com/Tyrrrz/DiscordChatExporter) compatible snapshots
  (json + media)
- multiple bots and user accounts as data sources, side by side in one instance

> ### `/mirror set` any channel → any server
>
> read a channel with any account in the instance that can see it, a user account included,
> and your bot posts it into another server, with names, avatars, replies, edits and deletions.
> the two servers never have to share a member: the user account does not join the
> destination, the bot does not join the source. `backfill:<n>` copies history too.

## running

```
git clone https://github.com/abwlodar/archicord
cd archicord
docker compose up -d
```

or without the repo:

```
docker run -d -p 8080:8080 -v "$PWD/data":/data ghcr.io/abwlodar/archicord:latest
```

open http://localhost:8080/admin, add a bot token or a user account, tick the servers and
channels to archive. browse at http://localhost:8080. everything lives in `./data`.

there is no login yet: keep it on a trusted network or behind a reverse proxy with auth.

### browsing a snapshot

`admin -> snapshots` (or `archicord export <guild-id>`) writes `<guild>.zip` with the database
and every file that server uses. in the admin panel it runs in the background and says when it
is ready; removing a server waits for its snapshot unless you confirm. to look at it anywhere:

```
mkdir archive && cd archive && unzip ../<guild>.zip
docker run --rm -p 8080:8080 -v "$PWD":/data:ro ghcr.io/abwlodar/archicord:latest archicord serve --readonly
```

### collecting once a day

by default archicord collects all the time. to collect once a day instead and only keep the
web ui (and the bot's commands) running, set `ARCHICORD_NO_SYNC: "1"` in `docker-compose.yml`
and let cron start one pass, which exits when it is done:

```
0 22 * * * cd /path/to/archicord && flock -n /tmp/archicord-sync.lock docker compose run --rm archicord archicord sync
```

discord links to attachments expire after about a day, so do not go much longer between runs.
a new account's servers show up in the admin panel after its first run (start one by hand with
the same command).

## how it works

one process: a web server and a sync loop per account (or a web server, and `archicord sync`
now and then).

- each account syncs on its own interval (bot every 5 min, user account every 15 min, editable
  per account). a pass finds what the account can see, then for every selected channel:
  1. re-reads the newest page: changed text is stored as an edit, a message that is gone is
     marked deleted (only within that window: discord has no list of deleted messages)
  2. fetches everything newer than what is stored
  3. walks back through older history until the start of the channel
  progress is saved after every page, so a restart resumes where it stopped
- threads and forum posts (active and archived) are archived like channels
- attachments are downloaded right away (discord links expire after about a day) and stored
  under `blobs/` by sha-256; avatars and server icons too
- rate limits are handled like DiscordChatExporter: no fixed delay, wait when discord's
  headers say a bucket is empty, retry on 429 and 5xx
- members and profiles (bio, nitro and since when) are collected for servers with `members`
  ticked; profiles only with a user account, slowly (one every 3 s)

```
data/
├── archicord.db     sqlite: messages, users, channels, settings, accounts
└── blobs/ab/cd/…    every file once, named by its sha-256
```

## accounts

### bot

1. https://discord.com/developers/applications, new application, bot, copy the token
2. enable the `server members` and `message content` privileged intents
3. invite it with `bot` and `applications.commands` scopes and the `view channels`,
   `read message history` permissions (`manage webhooks` and `send messages` where it should
   post mirrors)

### user account

> **automating a user account violates discord's terms of service. discord can ban the
> account, permanently. use a dedicated account you can afford to lose, never your main one.
> you are responsible for what you archive and for the privacy of the people in it.**

user accounts go through [discord.py-self](https://github.com/dolfies/discord.py-self), which
talks to discord like the official client. they can archive servers that have no bot, dms and
group dms, and read profiles.

to get the token, log in at https://discord.com/app with that account, open the devtools
console (f12) and paste:

```js
(w=webpackChunkdiscord_app).push([[Symbol()],{},o=>{try{Object.values(o.c).some(e=>e.exports?.setToken&&(w.t=e.exports.getToken()))}catch{}}]),w.t
```

the browser may ask you to type `allow pasting` first. the token gives full access to the
account: treat it like a password. it stops working when that browser session logs out or the
password changes, so close the tab instead of logging out.

## mirrors

with a bot in the instance, `/mirror set <source channel id> <destination channel>` copies new
messages from the source into the destination through a webhook, with the author's name and
avatar. any account in the instance that can read the source is used to read it, the bot
posts. `backfill:<n>` also copies the n messages before (up to 1000, one every 2 s, as fast as
discord lets a webhook post); on an existing mirror it fills in what came before, skipping
what was already copied. edits and deletions follow, replies are quoted. `/mirror remove` and
`/mirror list` manage them, so does `admin -> mirrors`. sources are checked every 60 s, or on
every `archicord sync` when collecting once a day.

the bot's commands work only for archicord admins: discord user ids listed in
`admin -> settings` or in `ARCHICORD_ADMINS` (comma separated). until one is set nobody can
use them, server administrators included.

this shows the source server's messages to the destination server's members: make sure that
is fine with the people involved.

## command line

```
archicord serve [--readonly]          web ui + sync (default command of the image)
archicord serve --no-sync             web ui + the bot's commands, nothing collected
archicord sync                        one pass of every account, mirror and report, then exit
archicord export <guild> [-o x.zip]   snapshot of one server
archicord export-dce <guild> [-o dir] DiscordChatExporter json + media
archicord import <x.zip>              unpack a snapshot into an empty data dir
archicord remove-guild <guild>        drop a server and the files only it used
archicord gc                          delete files nothing points at
```

the data directory is `ARCHICORD_DATA` (default `./data`) or `--data`. `ARCHICORD_ADMINS`
lists discord user ids allowed to use the bot's commands.

## settings

`admin -> settings`: admin user ids for the bot's commands, max file size (default 100 MiB), pages re-read for edits and deletions
(default 1), mirror interval (60 s), delay between profile lookups (3 s), extra delay between
history requests (default 0).

## releases

images are built by github actions for amd64 and arm64:

- `ghcr.io/abwlodar/archicord:latest`, `:0.1`, `:0.1.0`: releases (git tags `v*`)
- `ghcr.io/abwlodar/archicord:main`: every commit on main, after the tests pass. for trying
  things out, not for production

to release: try `:main`, then `git tag v0.1.1 && git push --tags`. pin a version in
production and bump it on purpose.

## development

```
pip install -e '.[dev]'
pytest
cd web/ui && npm ci && npm run dev
```

python 3.12, sqlite (fts5 trigram for search), fastapi, aiohttp; react + vite + tailwind for
the ui.

## license

mit, see [LICENSE](LICENSE).
