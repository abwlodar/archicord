import { useCallback, useEffect, useMemo, useState } from 'react';
import { api } from './api';
import type { BootstrapData, ChannelItem, GuildDetail, ProfileClick } from './types';
import Rail from './components/Rail';
import Sidebar from './components/Sidebar';
import HomeView from './components/HomeView';
import GuildOverviewView from './components/GuildOverviewView';
import ChannelView from './components/ChannelView';
import UsersView from './components/UsersView';
import MembersView from './components/MembersView';
import DirectMessagesView from './components/DirectMessagesView';
import ProfilePopout from './components/ProfilePopout';
import AdminView, { type AdminSection } from './components/AdminView';

interface Route {
  path: string;
  kind: 'home' | 'dms' | 'users' | 'guild' | 'members' | 'channel' | 'admin';
  guildId?: string;
  channelId?: string;
  adminSection?: AdminSection;
  accountId?: string | null;
  jump?: string | null;
}

function parseRoute(pathname: string, search: string): Route {
  const segs = pathname.split('/').filter(Boolean);
  const jump = new URLSearchParams(search).get('jump');
  if (segs.length === 0) return { path: '/', kind: 'home' };
  if (segs[0] === 'dms') return { path: '/dms', kind: 'dms' };
  if (segs[0] === 'users') return { path: '/users', kind: 'users' };
  if (segs[0] === 'admin') {
    const sub = segs[1] ?? 'accounts';
    if (sub === 'accounts') {
      return { path: pathname, kind: 'admin', adminSection: 'accounts', accountId: segs[2] ?? null };
    }
    if (sub === 'guilds' || sub === 'exports' || sub === 'mirrors' || sub === 'settings') {
      return { path: pathname, kind: 'admin', adminSection: sub };
    }
    return { path: '/admin', kind: 'admin', adminSection: 'accounts', accountId: null };
  }
  if (segs[0] === 'guild' && segs[1]) {
    if (segs[2] === 'channel' && segs[3]) {
      return { path: pathname, kind: 'channel', guildId: segs[1], channelId: segs[3], jump };
    }
    if (segs[2] === 'members') {
      return { path: pathname, kind: 'members', guildId: segs[1] };
    }
    return { path: pathname, kind: 'guild', guildId: segs[1] };
  }
  return { path: '/', kind: 'home' };
}

export default function App() {
  const [loc, setLoc] = useState(() => ({
    pathname: window.location.pathname,
    search: window.location.search,
  }));
  const [boot, setBoot] = useState<BootstrapData | null>(null);
  const [guild, setGuild] = useState<GuildDetail | null>(null);
  const [dmChannels, setDmChannels] = useState<(ChannelItem & { guildId: string })[]>([]);
  const [profileClick, setProfileClick] = useState<ProfileClick | null>(null);

  const navigate = useCallback((to: string) => {
    const url = new URL(to, window.location.origin);
    window.history.pushState({}, '', url.pathname + url.search);
    setLoc({ pathname: url.pathname, search: url.search });
  }, []);

  useEffect(() => {
    const onPop = () => setLoc({ pathname: window.location.pathname, search: window.location.search });
    window.addEventListener('popstate', onPop);
    return () => window.removeEventListener('popstate', onPop);
  }, []);

  const loadBootstrap = useCallback(async () => {
    const b = await api.get<BootstrapData>('/api/bootstrap');
    setBoot(b);
    if (b.dmGuilds.length > 0) {
      const dmData = await api.get<{
        groups: { guildId: string; conversations: (ChannelItem & { guildId: string })[] }[];
      }>('/api/dms');
      setDmChannels(dmData.groups.flatMap((g) => g.conversations));
    } else {
      setDmChannels([]);
    }
  }, []);

  useEffect(() => {
    loadBootstrap().catch(() => {});
  }, [loadBootstrap]);

  const route = useMemo(() => parseRoute(loc.pathname, loc.search), [loc.pathname, loc.search]);

  // Hide /admin in readonly mode by redirecting back to home.
  useEffect(() => {
    if (boot?.readonly && route.kind === 'admin') {
      navigate('/');
    }
  }, [boot?.readonly, route.kind, navigate]);

  // Load selected guild details when guildId changes
  useEffect(() => {
    if (!route.guildId) {
      setGuild(null);
      return;
    }
    let cancelled = false;
    api
      .get<GuildDetail>(`/api/guilds/${route.guildId}`)
      .then((g) => {
        if (cancelled) return;
        if (g.isDm && (route.kind === 'guild' || route.kind === 'members')) {
          navigate('/dms');
          return;
        }
        setGuild(g);
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [route.guildId, route.kind, navigate]);

  const isDmGuild = useMemo(
    () =>
      route.kind === 'dms' ||
      (route.guildId != null && (boot?.dmGuilds.some((g) => g.id === route.guildId) || guild?.isDm === true)),
    [route.kind, route.guildId, boot, guild]
  );

  const isAdmin = route.kind === 'admin' && !boot?.readonly;

  return (
    <div className="h-dvh w-screen overflow-hidden flex bg-[#313338] text-[#dbdee1]">
      <Rail
        data={boot}
        path={route.path}
        activeGuildId={route.guildId ?? null}
        isDmActive={isDmGuild}
        onNavigate={navigate}
      />

      {isAdmin ? (
        <AdminView
          section={route.adminSection ?? 'accounts'}
          accountId={route.accountId ?? null}
          onNavigate={navigate}
          onArchiveChanged={loadBootstrap}
        />
      ) : (
        <>
          <Sidebar
            guild={isDmGuild ? null : guild}
            dmChannels={dmChannels}
            isDmView={isDmGuild}
            activeChannelId={route.channelId ?? null}
            path={route.path}
            readonly={boot?.readonly ?? false}
            onNavigate={navigate}
          />

          <main className="flex-1 min-w-0 min-h-0 h-full flex flex-col overflow-hidden">
            {route.kind === 'home' && <HomeView onNavigate={navigate} />}
            {route.kind === 'dms' && <DirectMessagesView readonly={boot?.readonly ?? false} onNavigate={navigate} />}
            {route.kind === 'users' && <UsersView onOpenProfile={setProfileClick} />}
            {route.kind === 'guild' && guild && <GuildOverviewView guild={guild} onNavigate={navigate} />}
            {route.kind === 'members' && route.guildId && (
              <MembersView guild={guild} guildId={route.guildId} onOpenProfile={setProfileClick} />
            )}
            {route.kind === 'channel' && route.guildId && route.channelId && (
              <ChannelView
                guild={guild}
                guildId={route.guildId}
                channelId={route.channelId}
                jumpMessageId={route.jump ?? null}
                onJumpChannel={(cid, mid) => navigate(`/guild/${route.guildId}/channel/${cid}?jump=${mid}`)}
                onOpenProfile={setProfileClick}
              />
            )}
          </main>
        </>
      )}

      {profileClick && (
        <ProfilePopout
          click={profileClick}
          onClose={() => setProfileClick(null)}
          onNavigate={navigate}
        />
      )}
    </div>
  );
}
