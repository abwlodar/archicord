import { useCallback, useEffect, useRef, useState } from 'react';
import { Search } from 'lucide-react';
import { api, fmtDate, fmtNum, initials } from '../api';
import type { GuildDetail, MemberRow, ProfileClick, RoleItem } from '../types';

interface MembersResponse {
  total: number;
  hasMore: boolean;
  roles: RoleItem[];
  members: MemberRow[];
}

export default function MembersView({
  guild,
  guildId,
  onOpenProfile,
}: {
  guild: GuildDetail | null;
  guildId: string;
  onOpenProfile: (c: ProfileClick) => void;
}) {
  const [members, setMembers] = useState<MemberRow[]>([]);
  const [roles, setRoles] = useState<RoleItem[]>([]);
  const [total, setTotal] = useState(0);
  const [hasMore, setHasMore] = useState(false);
  const [loading, setLoading] = useState(true);

  const [query, setQuery] = useState('');
  const [debouncedQuery, setDebouncedQuery] = useState('');
  const [role, setRole] = useState('');
  const [sort, setSort] = useState('joined');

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
          role,
          sort,
          offset: String(nextOffset),
          limit: '60',
        });
        const res = await api.get<MembersResponse>(`/api/guilds/${guildId}/members?${qs}`);
        if (gen !== genRef.current) return;
        setTotal(res.total);
        setHasMore(res.hasMore);
        if (reset) {
          setRoles(res.roles);
          setMembers(res.members);
          offsetRef.current = res.members.length;
        } else {
          setMembers((prev) => [...prev, ...res.members]);
          offsetRef.current = nextOffset + res.members.length;
        }
      } finally {
        if (gen === genRef.current) {
          loadingRef.current = false;
          setLoading(false);
        }
      }
    },
    [guildId, debouncedQuery, role, sort]
  );

  useEffect(() => {
    fetchPage(true);
  }, [fetchPage]);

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
  }, [hasMore, members.length, fetchPage]);

  return (
    <div className="flex flex-col flex-1 min-h-0 min-w-0 h-full">
      <header className="shrink-0 px-6 py-3 border-b border-[#1e1f22] bg-[#313338] flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-lg font-semibold text-[#f2f3f5]">
            {guild?.name ? `${guild.name} - Members` : 'Members'}
          </h1>
          <div className="text-xs text-[#949ba4] tabular-nums">{total.toLocaleString()} members</div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div className="flex items-center gap-2 w-56 h-9 px-3 rounded bg-[#1e1f22] border border-transparent focus-within:border-[#5865f2]">
            <Search className="w-4 h-4 text-[#949ba4] shrink-0" />
            <input
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Search members..."
              spellCheck={false}
              className="flex-1 min-w-0 bg-transparent border-0 outline-none text-sm text-[#dbdee1] placeholder:text-[#80848e]"
            />
          </div>

          <select
            value={role}
            onChange={(e) => setRole(e.target.value)}
            className="h-9 px-2.5 rounded bg-[#1e1f22] text-sm text-[#dbdee1] outline-none focus:ring-1 focus:ring-[#5865f2] max-w-[180px]"
          >
            <option value="">All Roles</option>
            {roles.map((r) => (
              <option key={r.id} value={r.id}>
                {r.name}
              </option>
            ))}
          </select>

          <select
            value={sort}
            onChange={(e) => setSort(e.target.value)}
            className="h-9 px-2.5 rounded bg-[#1e1f22] text-sm text-[#dbdee1] outline-none focus:ring-1 focus:ring-[#5865f2]"
          >
            <option value="joined">Joined Date</option>
            <option value="name">Name</option>
            <option value="messages">Messages</option>
          </select>
        </div>
      </header>

      <div ref={scrollerRef} className="flex-1 min-h-0 overflow-y-auto px-6 py-4">
        <div className="rounded-lg bg-[#2b2d31] overflow-x-auto">
          <table className="w-full text-left text-sm border-collapse">
            <thead>
              <tr className="border-b border-white/5 text-xs uppercase tracking-wide text-[#949ba4]">
                <th className="py-2.5 px-4 font-semibold">Member</th>
                <th className="py-2.5 px-4 font-semibold whitespace-nowrap">Joined</th>
                <th className="py-2.5 px-4 font-semibold whitespace-nowrap">Messages</th>
                <th className="py-2.5 px-4 font-semibold">Roles</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-white/[0.04]">
              {members.map((m) => (
                <tr
                  key={m.userId}
                  onClick={(e) => onOpenProfile({ userId: m.userId, guildId, x: e.clientX, y: e.clientY })}
                  className="hover:bg-[#35373c] cursor-pointer transition"
                >
                  <td className="py-2.5 px-4">
                    <div className="flex items-center gap-3 min-w-0">
                      {m.avatarUrl ? (
                        <img src={m.avatarUrl} alt="" loading="lazy" className="w-9 h-9 rounded-full object-cover shrink-0" />
                      ) : (
                        <span className="w-9 h-9 rounded-full bg-[#5865f2] text-white text-xs font-bold flex items-center justify-center shrink-0">
                          {initials(m.displayName)}
                        </span>
                      )}
                      <div className="min-w-0">
                        <div className="font-medium text-[#f2f3f5] truncate flex items-center gap-1.5">
                          <span className="truncate">{m.displayName}</span>
                          {m.isBot && (
                            <span className="px-1 py-0.5 text-[10px] font-semibold uppercase rounded bg-[#5865f2] text-white leading-none">
                              BOT
                            </span>
                          )}
                        </div>
                        <div className="text-xs text-[#949ba4] truncate">{m.username}</div>
                      </div>
                    </div>
                  </td>
                  <td className="py-2.5 px-4 text-[#dbdee1] whitespace-nowrap">{fmtDate(m.joinedAt)}</td>
                  <td className="py-2.5 px-4 text-[#dbdee1] tabular-nums whitespace-nowrap">{fmtNum(m.messages)}</td>
                  <td className="py-2.5 px-4">
                    <div className="flex flex-wrap gap-1">
                      {m.roles.slice(0, 4).map((r) => (
                        <span
                          key={r.id}
                          className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-[#1e1f22] text-[11px] text-[#dbdee1]"
                        >
                          <span className="w-2 h-2 rounded-full shrink-0" style={{ backgroundColor: r.color || '#80848e' }} />
                          <span className="truncate max-w-[120px]">{r.name}</span>
                        </span>
                      ))}
                      {m.roles.length > 4 && (
                        <span className="px-1.5 py-0.5 rounded bg-[#1e1f22] text-[11px] text-[#949ba4]">
                          +{m.roles.length - 4}
                        </span>
                      )}
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        <div ref={sentinelRef} className="h-6" />
        {loading && (
          <div className="py-4 flex justify-center">
            <div className="w-5 h-5 border-2 border-[#5865f2] border-t-transparent rounded-full animate-spin" />
          </div>
        )}
        {!loading && members.length === 0 && (
          <div className="py-16 text-center text-sm text-[#949ba4]">No members found.</div>
        )}
      </div>
    </div>
  );
}
