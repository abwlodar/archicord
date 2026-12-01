import { useCallback, useEffect, useRef, useState } from 'react';
import { Search } from 'lucide-react';
import { api, initials } from '../api';
import type { ProfileClick, UserRow } from '../types';

interface UsersResponse {
  total: number;
  hasMore: boolean;
  servers: { id: string; name: string }[];
  users: UserRow[];
}

export default function UsersView({ onOpenProfile }: { onOpenProfile: (c: ProfileClick) => void }) {
  const [rows, setRows] = useState<UserRow[]>([]);
  const [servers, setServers] = useState<{ id: string; name: string }[]>([]);
  const [total, setTotal] = useState(0);
  const [hasMore, setHasMore] = useState(false);
  const [loading, setLoading] = useState(true);

  const [query, setQuery] = useState('');
  const [debouncedQuery, setDebouncedQuery] = useState('');
  const [server, setServer] = useState('');
  const [sort, setSort] = useState('name');
  const [nitroOnly, setNitroOnly] = useState(false);

  const scrollerRef = useRef<HTMLDivElement>(null);
  const sentinelRef = useRef<HTMLDivElement>(null);
  const offsetRef = useRef(0);
  const loadingRef = useRef(false);
  const genRef = useRef(0); // bumped on every reset: answers to older requests are dropped

  useEffect(() => {
    const t = setTimeout(() => setDebouncedQuery(query), 200);
    return () => clearTimeout(t);
  }, [query]);

  const fetchPage = useCallback(
    async (reset: boolean) => {
      if (loadingRef.current && !reset) return;
      const gen = reset ? ++genRef.current : genRef.current;
      loadingRef.current = true;
      setLoading(true);
      const nextOffset = reset ? 0 : offsetRef.current;
      try {
        const qs = new URLSearchParams({
          q: debouncedQuery,
          server,
          sort,
          nitro: String(nitroOnly),
          offset: String(nextOffset),
          limit: '60',
        });
        const res = await api.get<UsersResponse>(`/api/users?${qs}`);
        if (gen !== genRef.current) return;
        setTotal(res.total);
        setHasMore(res.hasMore);
        if (reset && res.servers.length > 0) setServers(res.servers);
        if (reset) {
          setRows(res.users);
          offsetRef.current = res.users.length;
        } else {
          setRows((prev) => [...prev, ...res.users]);
          offsetRef.current = nextOffset + res.users.length;
        }
      } finally {
        if (gen === genRef.current) {
          loadingRef.current = false;
          setLoading(false);
        }
      }
    },
    [debouncedQuery, server, sort, nitroOnly]
  );

  useEffect(() => {
    fetchPage(true);
  }, [fetchPage]);

  // Infinite scroll without a load-more button
  useEffect(() => {
    const root = scrollerRef.current;
    const el = sentinelRef.current;
    if (!root || !el || !hasMore) return;
    const io = new IntersectionObserver(
      (entries) => {
        if (entries[0]?.isIntersecting) fetchPage(false);
      },
      { root, rootMargin: '300px' }
    );
    io.observe(el);
    return () => io.disconnect();
  }, [hasMore, rows.length, fetchPage]);

  return (
    <div className="flex flex-col flex-1 min-h-0 min-w-0 h-full">
      <header className="shrink-0 px-6 py-3 border-b border-[#1e1f22] bg-[#313338] space-y-3">
        <div className="flex items-baseline justify-between gap-2">
          <h1 className="text-lg font-semibold text-[#f2f3f5]">Users</h1>
          <span className="text-xs text-[#949ba4] tabular-nums">{total.toLocaleString()} collected</span>
        </div>

        <div className="flex flex-wrap items-center gap-2 max-w-4xl">
          <div className="flex items-center gap-2 flex-1 min-w-[200px] h-9 px-3 rounded bg-[#1e1f22] border border-transparent focus-within:border-[#5865f2]">
            <Search className="w-4 h-4 text-[#949ba4] shrink-0" />
            <input
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Search by name, nickname, id or bio"
              spellCheck={false}
              className="flex-1 min-w-0 bg-transparent border-0 outline-none text-sm text-[#dbdee1] placeholder:text-[#80848e]"
            />
          </div>

          {servers.length > 0 && (
            <select
              value={server}
              onChange={(e) => setServer(e.target.value)}
              className="h-9 px-2.5 rounded bg-[#1e1f22] text-sm text-[#dbdee1] outline-none focus:ring-1 focus:ring-[#5865f2] max-w-[200px]"
            >
              <option value="">All servers</option>
              {servers.map((s) => (
                <option key={s.id} value={s.id}>
                  {s.name}
                </option>
              ))}
            </select>
          )}

          <select
            value={sort}
            onChange={(e) => setSort(e.target.value)}
            className="h-9 px-2.5 rounded bg-[#1e1f22] text-sm text-[#dbdee1] outline-none focus:ring-1 focus:ring-[#5865f2]"
          >
            <option value="name">Name</option>
            <option value="messages">Most messages</option>
            <option value="recent">Recently seen</option>
            <option value="age">Account age</option>
          </select>

          <label className="inline-flex items-center gap-1.5 h-9 px-2.5 rounded bg-[#1e1f22] text-sm text-[#dbdee1] cursor-pointer select-none">
            <input
              type="checkbox"
              checked={nitroOnly}
              onChange={(e) => setNitroOnly(e.target.checked)}
              className="accent-[#5865f2]"
            />
            Nitro
          </label>
        </div>
      </header>

      <div ref={scrollerRef} className="flex-1 min-h-0 overflow-y-auto px-6 py-3">
        <div className="max-w-4xl divide-y divide-white/[0.04]">
          {rows.map((u) => (
            <button
              key={u.id}
              type="button"
              onClick={(e) => onOpenProfile({ userId: u.id, guildId: null, x: e.clientX, y: e.clientY })}
              className="w-full flex items-center gap-3 px-2.5 py-2.5 rounded hover:bg-[#2b2d31] transition cursor-pointer text-left min-w-0"
            >
              {u.avatarUrl ? (
                <img src={u.avatarUrl} alt="" loading="lazy" className="w-10 h-10 rounded-full object-cover shrink-0" />
              ) : (
                <span className="w-10 h-10 rounded-full bg-[#5865f2] text-white text-sm font-bold flex items-center justify-center shrink-0">
                  {initials(u.displayName)}
                </span>
              )}
              <div className="min-w-0 flex-1">
                <div className="flex items-center gap-1.5 min-w-0">
                  <span className="font-medium text-[15px] text-[#f2f3f5] truncate">{u.displayName}</span>
                  {u.isBot && (
                    <span className="px-1 py-0.5 text-[10px] font-semibold uppercase rounded bg-[#5865f2] text-white leading-none shrink-0">
                      BOT
                    </span>
                  )}
                  {u.nitro && (
                    <span
                      title={u.nitroSince ? `${u.nitro} since ${new Date(u.nitroSince).toLocaleDateString()}` : u.nitro}
                      className="px-1.5 py-0.5 text-[10px] font-semibold rounded bg-gradient-to-r from-[#8547c6] to-[#b845c1] text-white leading-none shrink-0"
                    >
                      {u.nitro}
                    </span>
                  )}
                </div>
                <div className="text-xs text-[#949ba4] truncate">
                  {u.username}
                  {u.bio ? ` · ${u.bio.split('\n')[0]}` : ''}
                </div>
              </div>
              <div className="text-sm text-[#dbdee1] tabular-nums shrink-0">
                {u.messages.toLocaleString()} <span className="text-xs text-[#949ba4]">msgs</span>
              </div>
            </button>
          ))}
        </div>

        <div ref={sentinelRef} className="h-6" />

        {loading && (
          <div className="py-4 flex justify-center">
            <div className="w-5 h-5 border-2 border-[#5865f2] border-t-transparent rounded-full animate-spin" />
          </div>
        )}
        {!loading && rows.length === 0 && (
          <div className="py-16 text-center text-sm text-[#949ba4]">No users match your filters.</div>
        )}
      </div>
    </div>
  );
}
