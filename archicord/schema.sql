-- archicord schema, version 1.
-- ids are discord snowflakes (fit in sqlite's int64); times are utc iso-8601
-- text ("2026-12-01T10:00:00.000Z"), which sorts correctly as text.
-- files are never referenced by path, only by sha256 (see blobs.py), so the
-- data directory can be moved or zipped without breaking anything.

create table settings (
    key   text primary key,
    value text not null
);

create table blobs (
    sha256       text primary key,
    size         integer not null,
    content_type text,
    created_at   text not null
);

-- a bot token or a user token; what it can see lives in account_guilds/_channels
create table accounts (
    id                integer primary key autoincrement,
    kind              text not null check (kind in ('bot', 'user')),
    token             text not null unique,
    user_id           integer,
    name              text,
    avatar_sha256     text references blobs (sha256),
    sync_interval_min integer,  -- null = default for the kind: bot 5, user 15
    state             text not null default 'offline',
    activity          text,
    error             text,
    last_sync_at      text,
    updated_at        text
);

-- a server; an account's direct messages are one more row with is_dm = 1
-- and id = the account's user id
create table guilds (
    id          integer primary key,
    name        text not null,
    icon_sha256 text references blobs (sha256),
    owner_id    integer,
    created_at  text,
    is_dm       integer not null default 0,
    synced_at   text
);

-- what each account can see, and what the admin picked to archive
create table account_guilds (
    account_id   integer not null references accounts (id) on delete cascade,
    guild_id     integer not null,
    name         text not null,
    icon_url     text,
    member_count integer not null default 0,
    is_dm        integer not null default 0,
    messages     integer not null default 0,  -- archive messages of the selected channels
    members      integer not null default 0,  -- collect the member list and profiles
    primary key (account_id, guild_id)
);

create table account_channels (
    account_id integer not null references accounts (id) on delete cascade,
    channel_id integer not null,
    guild_id   integer not null,
    name       text not null,
    category   text,
    icon_url   text,
    position   integer not null default 0,
    enabled    integer not null default 1,
    priority   integer not null default 0,
    primary key (account_id, channel_id)
);

-- channels include categories, threads and forum posts (parent_id = channel)
create table channels (
    id          integer primary key,
    guild_id    integer not null references guilds (id) on delete cascade,
    parent_id   integer,
    name        text not null,
    type        integer not null,
    topic       text,
    position    integer not null default 0,
    nsfw        integer not null default 0,
    archived    integer not null default 0,
    created_at  text,
    recipients  text,  -- json array of user ids, dms only
    icon_sha256 text references blobs (sha256)
);
create index channels_guild on channels (guild_id);
create index channels_parent on channels (parent_id);

create table users (
    id                 integer primary key,
    username           text not null,
    global_name        text,
    avatar_hash        text,  -- discord's avatar hash, to notice changes cheaply
    avatar_sha256      text references blobs (sha256),
    bot                integer not null default 0,
    created_at         text,
    bio                text,
    premium_type       integer,  -- 0 none, 1 classic, 2 nitro, 3 basic
    premium_since      text,
    profile_fetched_at text,
    seen_at            text
);

create table avatar_history (
    user_id       integer not null,
    avatar_sha256 text not null references blobs (sha256),
    first_seen_at text not null,
    primary key (user_id, avatar_sha256)
);

create table roles (
    id       integer primary key,
    guild_id integer not null references guilds (id) on delete cascade,
    name     text not null,
    color    integer not null default 0,
    position integer not null default 0
);
create index roles_guild on roles (guild_id);

create table members (
    guild_id  integer not null references guilds (id) on delete cascade,
    user_id   integer not null,
    nick      text,
    joined_at text,
    roles     text not null default '[]',  -- json array of role ids
    primary key (guild_id, user_id)
);

create table nick_history (
    guild_id      integer not null references guilds (id) on delete cascade,
    user_id       integer not null,
    nick          text not null,
    first_seen_at text not null,
    primary key (guild_id, user_id, nick)
);

-- nothing is ever deleted: a message removed on discord gets deleted_at,
-- an edited one keeps its previous text in message_versions
create table messages (
    id         integer primary key,
    channel_id integer not null references channels (id) on delete cascade,
    author_id  integer not null,
    content    text not null default '',
    created_at text not null,
    edited_at  text,
    deleted_at text,
    type       integer not null default 0,
    pinned     integer not null default 0,
    reply_to   integer,
    webhook_id integer
);
create index messages_channel on messages (channel_id, id);
create index messages_author on messages (author_id);

create table message_versions (
    message_id integer not null references messages (id) on delete cascade,
    content    text not null,
    edited_at  text,
    seen_at    text not null
);
create index message_versions_message on message_versions (message_id);

-- substring search like ILIKE: the trigram tokenizer indexes every 3-char run
create virtual table messages_fts using fts5 (
    content,
    content = 'messages',
    content_rowid = 'id',
    tokenize = 'trigram case_sensitive 0'
);
create trigger messages_fts_insert after insert on messages begin
    insert into messages_fts (rowid, content) values (new.id, new.content);
end;
create trigger messages_fts_delete after delete on messages begin
    insert into messages_fts (messages_fts, rowid, content) values ('delete', old.id, old.content);
end;
create trigger messages_fts_update after update of content on messages begin
    insert into messages_fts (messages_fts, rowid, content) values ('delete', old.id, old.content);
    insert into messages_fts (rowid, content) values (new.id, new.content);
end;

create table attachments (
    id           integer primary key,
    message_id   integer not null references messages (id) on delete cascade,
    filename     text not null,
    content_type text,
    size         integer,
    width        integer,
    height       integer,
    url          text,  -- discord cdn url it came from; signed, expires
    sha256       text references blobs (sha256),
    status       text not null default 'pending' check (status in ('pending', 'done', 'failed', 'skipped')),
    error        text
);
create index attachments_message on attachments (message_id);
create index attachments_pending on attachments (status) where status = 'pending';

create table reactions (
    message_id integer not null references messages (id) on delete cascade,
    emoji      text not null,  -- unicode emoji, or "name:id" for custom ones
    count      integer not null default 0,
    primary key (message_id, emoji)
);

-- history backfill progress per channel: everything between oldest_id and
-- newest_id is stored; complete = reached the first message of the channel
create table sync_state (
    channel_id integer primary key,
    oldest_id  integer,
    newest_id  integer,
    complete   integer not null default 0,
    error      text,
    updated_at text
);

-- /mirror <source> <dest>: copies of source messages posted to dest via webhook
create table mirrors (
    id                integer primary key autoincrement,
    source_channel_id integer not null,
    dest_channel_id   integer not null,
    webhook_id        integer,
    webhook_token     text,
    created_by        integer,
    created_at        text not null,
    cursor_id         integer,  -- newest source message already copied
    unique (source_channel_id, dest_channel_id)
);

create table mirror_map (
    mirror_id         integer not null references mirrors (id) on delete cascade,
    source_message_id integer not null,
    dest_message_id   integer not null,
    edited_at         text,  -- source edit time last copied, to notice later edits
    primary key (mirror_id, source_message_id)
);
