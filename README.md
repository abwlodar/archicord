# archicord

self-hosted discord archive in one small container.

- messages, threads, forums, attachments, members and dms in one sqlite file
- every file stored once, by content hash: the same image posted 1000 times is one file
- no paths in the database: the data directory (or a `<guild>.zip` snapshot) works wherever you put it
- discord-like browser with search (`from:` `in:` `has:` `mentions:` `before:` `after:` `during:` `author_type:` `pinned:`, regex)
- json export compatible with [DiscordChatExporter](https://github.com/Tyrrrz/DiscordChatExporter)
- archives through a bot token or a user account

work in progress: this is the rewrite of
[archicord-legacy](https://github.com/abwlodar/archicord-legacy). not usable yet.

## license

mit, see [LICENSE](LICENSE).
