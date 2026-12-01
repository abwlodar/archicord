import { useState } from 'react';
import {
  Home,
  Hash,
  Volume2,
  Megaphone,
  MessageSquare,
  MessagesSquare,
  Radio,
  ChevronDown,
  ChevronRight,
  LayoutDashboard,
  Users,
  Settings,
  User,
  UsersRound,
} from 'lucide-react';
import type { ChannelItem, GuildDetail } from '../types';
import { initials } from '../api';

interface SidebarProps {
  guild: GuildDetail | null;
  dmChannels: (ChannelItem & { guildId: string })[];
  isDmView: boolean;
  activeChannelId: string | null;
  path: string;
  readonly: boolean;
  onNavigate: (to: string) => void;
}

const THREAD_TYPES = new Set([10, 11, 12]);
const FORUM_TYPES = new Set([15, 16]);
const TOP_NAVIGABLE = new Set([0, 1, 2, 3, 5, 13, 15, 16]);

function ChannelIcon({ type }: { type: number }) {
  const cls = 'w-4 h-4 shrink-0 text-[#80848e]';
  switch (type) {
    case 1:
      return <User className={cls} />;
    case 2:
      return <Volume2 className={cls} />;
    case 3:
      return <UsersRound className={cls} />;
    case 5:
      return <Megaphone className={cls} />;
    case 13:
      return <Radio className={cls} />;
    case 15:
    case 16:
      return <MessagesSquare className={cls} />;
    case 10:
    case 11:
    case 12:
      return <MessageSquare className={cls} />;
    default:
      return <Hash className={cls} />;
  }
}

export default function Sidebar({
  guild,
  dmChannels,
  isDmView,
  activeChannelId,
  path,
  readonly,
  onNavigate,
}: SidebarProps) {
  const [collapsed, setCollapsed] = useState<Record<string, boolean>>({});
  const [threadsExpanded, setThreadsExpanded] = useState<Record<string, boolean>>({});

  const toggleCat = (id: string) => setCollapsed((p) => ({ ...p, [id]: !p[id] }));
  const toggleThreads = (id: string) => setThreadsExpanded((p) => ({ ...p, [id]: !p[id] }));

  // DM sidebar (both on /dms and inside a DM conversation)
  if (isDmView) {
    return (
      <aside className="w-60 shrink-0 h-full bg-[#2b2d31] flex flex-col border-r border-[#1e1f22] min-w-0">
        <div className="h-12 shrink-0 px-3 flex items-center gap-2 border-b border-[#1e1f22]">
          <button
            type="button"
            title="Home"
            onClick={() => onNavigate('/')}
            className="p-1 rounded text-[#949ba4] hover:text-white hover:bg-[#35373c] cursor-pointer"
          >
            <Home className="w-4 h-4" />
          </button>
          <span className="font-semibold text-[15px] text-[#f2f3f5] truncate">Direct Messages</span>
        </div>

        <div className="flex-1 min-h-0 overflow-y-auto px-2 py-2 space-y-0.5">
          <button
            type="button"
            onClick={() => onNavigate('/dms')}
            className={`w-full flex items-center gap-2.5 px-2 h-9 rounded text-sm cursor-pointer transition ${
              path === '/dms'
                ? 'bg-[#404249] text-white font-medium'
                : 'text-[#949ba4] hover:bg-[#35373c] hover:text-[#dbdee1]'
            }`}
          >
            <MessageSquare className="w-4 h-4 shrink-0" />
            <span className="truncate">All Conversations</span>
          </button>

          <div className="pt-2 pb-1 px-2 text-[11px] font-semibold uppercase tracking-wide text-[#949ba4]">
            Conversations ({dmChannels.length})
          </div>

          {dmChannels.map((c) => {
            const active = activeChannelId === c.id;
            return (
              <button
                key={c.id}
                type="button"
                onClick={() => onNavigate(`/guild/${c.guildId}/channel/${c.id}`)}
                className={`w-full flex items-center gap-2.5 px-2 h-10 rounded text-sm cursor-pointer transition min-w-0 ${
                  active
                    ? 'bg-[#404249] text-white font-medium'
                    : 'text-[#949ba4] hover:bg-[#35373c] hover:text-[#dbdee1]'
                }`}
              >
                {c.iconUrl ? (
                  <img src={c.iconUrl} alt="" className="w-7 h-7 rounded-full object-cover shrink-0" />
                ) : (
                  <span className="w-7 h-7 rounded-full bg-[#5865f2] text-white text-[11px] font-bold flex items-center justify-center shrink-0">
                    {initials(c.name)}
                  </span>
                )}
                <span className="truncate">{c.name}</span>
              </button>
            );
          })}
        </div>
      </aside>
    );
  }

  // Regular server sidebar
  if (guild) {
    const channelIds = new Set(guild.channels.map((c) => c.id));
    const categories = guild.channels.filter((c) => c.type === 4);
    const threadsByParent = new Map<string, ChannelItem[]>();
    const orphanThreads: ChannelItem[] = [];

    for (const c of guild.channels) {
      if (!THREAD_TYPES.has(c.type)) continue;
      if (c.parentId && channelIds.has(c.parentId)) {
        const list = threadsByParent.get(c.parentId) ?? [];
        list.push(c);
        threadsByParent.set(c.parentId, list);
      } else {
        orphanThreads.push(c);
      }
    }

    const uncategorized = [
      ...guild.channels.filter((c) => !c.parentId && TOP_NAVIGABLE.has(c.type)),
      ...orphanThreads,
    ];

    const navItem = (label: string, to: string, icon: React.ReactNode, active: boolean) => (
      <button
        type="button"
        onClick={() => onNavigate(to)}
        className={`w-full flex items-center gap-2 px-2 h-8 rounded text-[14px] cursor-pointer transition ${
          active
            ? 'bg-[#404249] text-white font-medium'
            : 'text-[#949ba4] hover:bg-[#35373c] hover:text-[#dbdee1]'
        }`}
      >
        {icon}
        <span className="truncate">{label}</span>
      </button>
    );

    const renderChannelRow = (c: ChannelItem) => {
      const threads = threadsByParent.get(c.id) ?? [];
      const hasActiveThread = threads.some((t) => t.id === activeChannelId);
      const isForum = FORUM_TYPES.has(c.type);
      const expanded = threadsExpanded[c.id] ?? (hasActiveThread || threads.length <= 5);

      return (
        <div key={c.id} className="space-y-0.5">
          <div className="flex items-center min-w-0">
            <button
              type="button"
              onClick={() => {
                if (isForum && threads.length > 0) {
                  toggleThreads(c.id);
                } else {
                  onNavigate(`/guild/${guild.id}/channel/${c.id}`);
                }
              }}
              className={`flex-1 flex items-center gap-1.5 px-2 h-8 rounded text-[15px] cursor-pointer transition min-w-0 ${
                activeChannelId === c.id
                  ? 'bg-[#404249] text-white font-medium'
                  : 'text-[#949ba4] hover:bg-[#35373c] hover:text-[#dbdee1]'
              }`}
            >
              <ChannelIcon type={c.type} />
              <span className="truncate">{c.name}</span>
              {threads.length > 0 && (
                <span className="ml-auto text-[11px] text-[#80848e] tabular-nums shrink-0">{threads.length}</span>
              )}
            </button>
            {threads.length > 0 && (
              <button
                type="button"
                title={expanded ? 'Collapse threads' : 'Expand threads'}
                onClick={() => toggleThreads(c.id)}
                className="p-1 text-[#80848e] hover:text-[#dbdee1] cursor-pointer shrink-0"
              >
                {expanded ? <ChevronDown className="w-3.5 h-3.5" /> : <ChevronRight className="w-3.5 h-3.5" />}
              </button>
            )}
          </div>

          {threads.length > 0 && expanded && (
            <div className="ml-3.5 pl-2.5 border-l border-[#3f4147] space-y-0.5">
              {threads.map((t) => (
                <button
                  key={t.id}
                  type="button"
                  onClick={() => onNavigate(`/guild/${guild.id}/channel/${t.id}`)}
                  className={`w-full flex items-center gap-1.5 px-2 h-7 rounded text-[13px] cursor-pointer transition min-w-0 ${
                    activeChannelId === t.id
                      ? 'bg-[#404249] text-white font-medium'
                      : t.archived
                      ? 'text-[#72767d] hover:bg-[#35373c] hover:text-[#b5bac1]'
                      : 'text-[#949ba4] hover:bg-[#35373c] hover:text-[#dbdee1]'
                  }`}
                >
                  <MessageSquare className="w-3.5 h-3.5 shrink-0 text-[#80848e]" />
                  <span className="truncate">{t.name}</span>
                </button>
              ))}
            </div>
          )}
        </div>
      );
    };

    return (
      <aside className="w-60 shrink-0 h-full bg-[#2b2d31] flex flex-col border-r border-[#1e1f22] min-w-0">
        <div className="h-12 shrink-0 px-3 flex items-center gap-2 border-b border-[#1e1f22]">
          <button
            type="button"
            title="Home"
            onClick={() => onNavigate('/')}
            className="p-1 rounded text-[#949ba4] hover:text-white hover:bg-[#35373c] cursor-pointer shrink-0"
          >
            <Home className="w-4 h-4" />
          </button>
          <span className="font-semibold text-[15px] text-[#f2f3f5] truncate">{guild.name}</span>
        </div>

        <div className="px-2 py-2 space-y-0.5 border-b border-[#1e1f22] shrink-0">
          {navItem('Overview', `/guild/${guild.id}`, <LayoutDashboard className="w-4 h-4 shrink-0" />, path === `/guild/${guild.id}`)}
          {navItem('Members', `/guild/${guild.id}/members`, <Users className="w-4 h-4 shrink-0" />, path === `/guild/${guild.id}/members`)}
        </div>

        <div className="flex-1 min-h-0 overflow-y-auto px-2 py-2 space-y-0.5">
          {uncategorized.map((c) => renderChannelRow(c))}

          {categories.map((cat) => {
            const kids = guild.channels.filter((c) => c.parentId === cat.id && TOP_NAVIGABLE.has(c.type));
            if (kids.length === 0) return null;
            const isClosed = !!collapsed[cat.id];
            return (
              <div key={cat.id} className="pt-3 first:pt-1">
                <button
                  type="button"
                  onClick={() => toggleCat(cat.id)}
                  className="w-full flex items-center gap-1 px-1 py-1 text-[11px] font-semibold uppercase tracking-wide text-[#949ba4] hover:text-[#dbdee1] cursor-pointer"
                >
                  {isClosed ? <ChevronRight className="w-3 h-3 shrink-0" /> : <ChevronDown className="w-3 h-3 shrink-0" />}
                  <span className="truncate">{cat.name}</span>
                </button>
                {!isClosed && <div className="space-y-0.5 mt-0.5">{kids.map((c) => renderChannelRow(c))}</div>}
              </div>
            );
          })}
        </div>
      </aside>
    );
  }

  // Global sidebar (Home, Users, DMs, Admin)
  const items = [
    { label: 'Home', to: '/', icon: <Home className="w-4 h-4 shrink-0" />, active: path === '/' },
    { label: 'Users', to: '/users', icon: <Users className="w-4 h-4 shrink-0" />, active: path === '/users' },
    { label: 'Direct Messages', to: '/dms', icon: <MessageSquare className="w-4 h-4 shrink-0" />, active: path === '/dms' },
  ];
  if (!readonly) {
    items.push({
      label: 'Admin',
      to: '/admin',
      icon: <Settings className="w-4 h-4 shrink-0" />,
      active: path.startsWith('/admin'),
    });
  }

  return (
    <aside className="w-60 shrink-0 h-full bg-[#2b2d31] flex flex-col border-r border-[#1e1f22] min-w-0">
      <div className="h-12 shrink-0 px-4 flex items-center border-b border-[#1e1f22]">
        <span className="font-bold text-[15px] text-[#f2f3f5] tracking-tight">archicord</span>
      </div>
      <div className="flex-1 min-h-0 overflow-y-auto px-2 py-2 space-y-0.5">
        {items.map((item) => (
          <button
            key={item.to}
            type="button"
            onClick={() => onNavigate(item.to)}
            className={`w-full flex items-center gap-2.5 px-2.5 h-9 rounded text-sm cursor-pointer transition ${
              item.active
                ? 'bg-[#404249] text-white font-medium'
                : 'text-[#949ba4] hover:bg-[#35373c] hover:text-[#dbdee1]'
            }`}
          >
            {item.icon}
            <span className="truncate">{item.label}</span>
          </button>
        ))}
      </div>
    </aside>
  );
}
