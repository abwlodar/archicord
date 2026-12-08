export interface GuildSummary {
  id: string;
  name: string;
  iconUrl: string | null;
  description: string | null;
  lastSyncedAt: string | null;
  isDm?: boolean;
  channelCount?: number;
  messageCount?: number;
}

export interface BootstrapData {
  guilds: GuildSummary[];
  dmGuilds: GuildSummary[];
  hasSyncing: boolean;
  readonly: boolean;
}

export interface ChannelItem {
  id: string;
  parentId: string | null;
  name: string;
  type: number; // 0=Text, 1=DM, 2=Voice, 3=GroupDM, 4=Category, 5=News, 10-12=Thread, 13=Stage, 15=Forum, 16=Media
  topic: string | null;
  position: number;
  isNsfw: boolean;
  archived?: boolean;
  iconUrl: string | null;
  lastMessageAt: string | null;
}

export interface RoleItem {
  id: string;
  name: string;
  color: string | null;
  position?: number;
}

export interface GuildDetail {
  id: string;
  name: string;
  iconUrl: string | null;
  description: string | null;
  isDm: boolean;
  createdAt: string | null;
  lastSyncedAt: string | null;
  memberCount: number;
  messageCount: number;
  channels: ChannelItem[];
  roles: RoleItem[];
}

export interface MessageAttachment {
  id: string;
  filename: string;
  size: number;
  width: number | null;
  height: number | null;
  contentType: string;
  url: string | null;
  status?: string;
  isImage: boolean;
  isVideo: boolean;
  isAudio: boolean;
  description?: string | null;
  durationSecs?: number | null;
}

export interface MessageEmbed {
  id: number;
  type: string | null;
  title: string | null;
  description: string | null;
  url: string | null;
  timestamp: string | null;
  color: string | null;
  authorName: string | null;
  footerText: string | null;
  imageUrl: string | null;
  thumbUrl: string | null;
  videoUrl?: string | null;
  fields: { name: string; value: string; inline?: boolean }[];
}

export interface MessageMentions {
  users: Record<string, string>;
  roles: Record<string, { name: string; color: string | null }>;
  channels: Record<string, string>;
}

export interface MessagePoll {
  question: string;
  answers: { text: string; emoji: string | null; count: number }[];
  total: number;
  expiry: string | null;
  finalized: boolean;
}

export interface MessageVersion {
  content: string;
  editedAt: string | null;
  seenAt: string;
}

export interface MessageItem {
  id: string;
  channelId: string;
  author: {
    id: string;
    username: string;
    displayName: string;
    avatarUrl: string | null;
    isBot: boolean;
    color: string | null;
  };
  content: string;
  rawContent: string;
  timestamp: string;
  editedTimestamp: string | null;
  deletedAt: string | null;
  versions: MessageVersion[];
  isPinned: boolean;
  replyTo: { id: string; authorName: string; content: string; emojis: Record<string, string> } | null;
  attachments: MessageAttachment[];
  embeds: MessageEmbed[];
  reactions: { emote: string; count: number }[];
  stickers: { id: string; name: string; url: string | null }[];
  poll: MessagePoll | null;
  forwarded: { content: string; timestamp: string | null; embeds: MessageEmbed[] } | null;
  interaction: { name: string | null; userId: string; userName: string } | null;
  /** custom emoji id -> stored image */
  emojis: Record<string, string>;
  /** names for the <@user>, <@&role> and <#channel> mentions in the text */
  mentions: MessageMentions;
}

export interface MessagesResponse {
  channel: { id: string; guildId: string; name: string; type: number; topic: string | null };
  total: number;
  hasMoreOlder: boolean;
  hasMoreNewer: boolean;
  messages: MessageItem[];
}

export interface SearchResponse {
  total: number;
  hasMore: boolean;
  channelNames: Record<string, string>;
  messages: MessageItem[];
  error: string | null;
}

export interface UserRow {
  id: string;
  username: string;
  displayName: string;
  avatarUrl: string | null;
  isBot: boolean;
  bio: string | null;
  nitro: string | null;
  nitroSince: string | null;
  messages: number;
}

export interface MemberRow {
  userId: string;
  username: string;
  displayName: string;
  avatarUrl: string | null;
  isBot: boolean;
  joinedAt: string | null;
  messages: number;
  roles: RoleItem[];
}

export interface UserProfile {
  id: string;
  username: string;
  displayName: string;
  serverNickname: string | null;
  avatarUrl: string | null;
  isBot: boolean;
  createdAt: string | null;
  bio: string | null;
  premiumType?: number | null;
  nitro: string | null;
  nitroSince: string | null;
  messageCount: number;
  bannerColor: string;
  roles: { id: string; name: string; color: string }[];
  avatars: { url: string | null; firstSeenAt: string }[];
  nicknames: { nickname: string; firstSeenAt: string }[];
  servers: {
    guildId: string;
    name: string;
    iconUrl: string | null;
    archived: boolean;
    nickname: string | null;
    viaAccount: string | null;
  }[];
}

export interface ProfileClick {
  userId: string;
  guildId?: string | null;
  x: number;
  y: number;
}

// Admin types

export interface AdminAccount {
  id: string;
  kind: 'bot' | 'user';
  name: string | null;
  userId: string | null;
  avatarUrl: string | null;
  state: string;
  activity: string | null;
  error: string | null;
  lastSyncAt: string | null;
  syncIntervalMin: number | null;
  defaultIntervalMin: number;
  updatedAt: string | null;
}

export interface AdminChannelSync {
  complete: boolean;
  oldestId: string | null;
  newestId: string | null;
  error: string | null;
  updatedAt: string | null;
}

export interface AdminAccountChannel {
  channelId: string;
  guildId: string;
  name: string;
  category: string | null;
  iconUrl: string | null;
  position: number;
  enabled: boolean;
  priority: boolean;
  /** download this channel's (or dm's) files; also needs the server's switch */
  attachments: boolean;
  messageCount: number;
  sync: AdminChannelSync | null;
}

export interface AdminAccountGuild {
  guildId: string;
  name: string;
  iconUrl: string | null;
  memberCount: number;
  isDm: boolean;
  messages: boolean;
  members: boolean;
  attachments: boolean;
  channels: AdminAccountChannel[];
}

export interface AdminAccountDetail {
  account: AdminAccount;
  guilds: AdminAccountGuild[];
}

export interface AdminGuildItem {
  id: string;
  name: string;
  iconUrl: string | null;
  isDm: boolean;
  syncedAt: string | null;
  channelCount: number;
  messageCount: number;
  attachmentCount: number;
  blobBytes: number;
}

export interface AdminSettings {
  max_file_size: number;
  recheck_pages: number;
  mirror_interval_s: number;
  profile_delay_s: number;
  request_delay_s: number;
  report_channel_id: string; // discord id, too big for a js number
  report_interval_h: number;
  admin_user_ids: string; // comma separated discord ids allowed to use the bot's commands
}

export interface Job {
  id: string;
  kind: 'snapshot' | 'dce';
  guildId: string;
  guildName: string;
  state: 'running' | 'done' | 'failed';
  filename: string | null;
  size: number;
  error: string | null;
  startedAt: string;
  finishedAt: string | null;
}

export interface AdminMirror {
  id: string;
  sourceChannelId: string;
  sourceChannelName: string | null;
  sourceGuildName: string | null;
  destChannelId: string;
  destChannelName: string | null;
  destGuildName: string | null;
  webhookId: string | null;
  createdBy: string | null;
  createdAt: string;
  mirroredCount: number;
}

export interface ExportFile {
  filename: string;
  size: number;
  modifiedAt: string | null;
}
