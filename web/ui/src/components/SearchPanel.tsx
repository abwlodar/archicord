import { useEffect, useRef, useState } from 'react';
import { Search, SlidersHorizontal, X } from 'lucide-react';
import { api, fmtDateTime, initials } from '../api';
import type { MessageItem, ProfileClick, SearchResponse } from '../types';
import { RichText } from './MessageExtras';

const HAS_OPTIONS = ['link', 'embed', 'file', 'image', 'video', 'sound', 'sticker', 'poll', 'forward'] as const;
const IS_OPTIONS = ['deleted', 'edited'] as const;

interface SearchBarProps {
  placeholder: string;
  query: string;
  regex: boolean;
  onChange: (q: string, regex: boolean) => void;
  onSubmit: (q: string, regex: boolean) => void;
  onClear: () => void;
}

export function SearchBar({ placeholder, query, regex, onChange, onSubmit, onClear }: SearchBarProps) {
  const [modalOpen, setModalOpen] = useState(false);
  const [fromVal, setFromVal] = useState('');
  const [inVal, setInVal] = useState('');
  const [mentionsVal, setMentionsVal] = useState('');
  const [hasSet, setHasSet] = useState<string[]>([]);
  const [isSet, setIsSet] = useState<string[]>([]);
  const [dateMode, setDateMode] = useState<'during' | 'after' | 'before'>('during');
  const [dateVal, setDateVal] = useState('');
  const [authorType, setAuthorType] = useState<'' | 'user' | 'bot'>('');

  const applyFilters = () => {
    const parts: string[] = [];
    const quote = (v: string) => (v.includes(' ') ? `"${v}"` : v);
    if (fromVal.trim()) parts.push(`from:${quote(fromVal.trim())}`);
    if (inVal.trim()) parts.push(`in:${quote(inVal.trim().replace(/^#/, ''))}`);
    for (const h of hasSet) parts.push(`has:${h}`);
    for (const s of isSet) parts.push(`is:${s}`);
    if (mentionsVal.trim()) parts.push(`mentions:${quote(mentionsVal.trim())}`);
    if (dateVal) parts.push(`${dateMode}:${dateVal}`);
    if (authorType) parts.push(`author_type:${authorType}`);
    const existingText = query
      .replace(/(?:from|mentions|in|has|before|after|during|on|author_type|pinned|is):(?:"[^"]*"|\S+)/gi, '')
      .trim();
    if (existingText) parts.push(existingText);
    const next = parts.join(' ');
    onChange(next, regex);
    setModalOpen(false);
    if (next) onSubmit(next, regex);
  };

  const clearFilters = () => {
    setFromVal('');
    setInVal('');
    setMentionsVal('');
    setHasSet([]);
    setIsSet([]);
    setDateVal('');
    setAuthorType('');
  };

  return (
    <>
      <div className="flex items-center bg-[#1e1f22] rounded px-2 h-7 w-64 max-w-full border border-transparent focus-within:border-[#5865f2] transition">
        <input
          value={query}
          onChange={(e) => onChange(e.target.value, regex)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && query.trim()) onSubmit(query, regex);
            if (e.key === 'Escape') onClear();
          }}
          placeholder={`Search ${placeholder}`}
          spellCheck={false}
          className="flex-1 min-w-0 bg-transparent border-0 outline-none text-[13px] text-[#dbdee1] placeholder:text-[#80848e]"
        />
        <button
          type="button"
          title="Regular expression"
          onClick={() => onChange(query, !regex)}
          className={`px-1 text-xs font-mono rounded cursor-pointer transition ${
            regex ? 'bg-[#5865f2] text-white' : 'text-[#949ba4] hover:text-white'
          }`}
        >
          .*
        </button>
        <button
          type="button"
          title="Filters"
          onClick={() => setModalOpen(true)}
          className="p-1 text-[#949ba4] hover:text-white cursor-pointer"
        >
          <SlidersHorizontal className="w-3.5 h-3.5" />
        </button>
        {query ? (
          <button
            type="button"
            title="Clear search"
            onClick={onClear}
            className="p-0.5 text-[#949ba4] hover:text-white cursor-pointer"
          >
            <X className="w-3.5 h-3.5" />
          </button>
        ) : (
          <Search className="w-3.5 h-3.5 text-[#949ba4] ml-0.5 shrink-0" />
        )}
      </div>

      {modalOpen && (
        <div
          className="fixed inset-0 z-50 bg-black/60 flex items-center justify-center p-4"
          onClick={() => setModalOpen(false)}
        >
          <div
            onClick={(e) => e.stopPropagation()}
            className="w-full max-w-md rounded-xl bg-[#2b2d31] border border-white/10 shadow-2xl p-5 space-y-4 max-h-[90dvh] overflow-y-auto"
          >
            <div className="flex items-center justify-between">
              <h2 className="text-lg font-semibold text-[#f2f3f5]">Filters</h2>
              <button
                type="button"
                onClick={() => setModalOpen(false)}
                className="text-[#949ba4] hover:text-white cursor-pointer"
              >
                <X className="w-5 h-5" />
              </button>
            </div>

            <div className="space-y-3 text-sm">
              <div>
                <label className="block font-medium text-[#f2f3f5] mb-1">From</label>
                <input
                  value={fromVal}
                  onChange={(e) => setFromVal(e.target.value)}
                  placeholder="username, nickname or id"
                  className="w-full h-9 px-3 rounded bg-[#1e1f22] text-[#dbdee1] outline-none focus:ring-1 focus:ring-[#5865f2]"
                />
              </div>

              <div>
                <label className="block font-medium text-[#f2f3f5] mb-1">In channel</label>
                <input
                  value={inVal}
                  onChange={(e) => setInVal(e.target.value)}
                  placeholder="ex. general"
                  className="w-full h-9 px-3 rounded bg-[#1e1f22] text-[#dbdee1] outline-none focus:ring-1 focus:ring-[#5865f2]"
                />
              </div>

              <div>
                <label className="block font-medium text-[#f2f3f5] mb-1.5">Has</label>
                <div className="flex flex-wrap gap-1.5">
                  {HAS_OPTIONS.map((opt) => {
                    const on = hasSet.includes(opt);
                    return (
                      <button
                        key={opt}
                        type="button"
                        onClick={() =>
                          setHasSet((prev) => (on ? prev.filter((x) => x !== opt) : [...prev, opt]))
                        }
                        className={`px-3 py-1 rounded-full text-xs font-medium cursor-pointer transition ${
                          on
                            ? 'bg-[#5865f2] text-white'
                            : 'bg-[#1e1f22] text-[#b5bac1] hover:text-white'
                        }`}
                      >
                        {opt}
                      </button>
                    );
                  })}
                </div>
              </div>

              <div>
                <label className="block font-medium text-[#f2f3f5] mb-1.5">State</label>
                <div className="flex flex-wrap gap-1.5">
                  {IS_OPTIONS.map((opt) => {
                    const on = isSet.includes(opt);
                    return (
                      <button
                        key={opt}
                        type="button"
                        onClick={() =>
                          setIsSet((prev) => (on ? prev.filter((x) => x !== opt) : [...prev, opt]))
                        }
                        className={`px-3 py-1 rounded-full text-xs font-medium cursor-pointer transition ${
                          on
                            ? 'bg-[#5865f2] text-white'
                            : 'bg-[#1e1f22] text-[#b5bac1] hover:text-white'
                        }`}
                      >
                        is:{opt}
                      </button>
                    );
                  })}
                </div>
              </div>

              <div>
                <label className="block font-medium text-[#f2f3f5] mb-1">Mentions</label>
                <input
                  value={mentionsVal}
                  onChange={(e) => setMentionsVal(e.target.value)}
                  placeholder="username or id"
                  className="w-full h-9 px-3 rounded bg-[#1e1f22] text-[#dbdee1] outline-none focus:ring-1 focus:ring-[#5865f2]"
                />
              </div>

              <div>
                <label className="block font-medium text-[#f2f3f5] mb-1">Date</label>
                <div className="flex gap-2">
                  <select
                    value={dateMode}
                    onChange={(e) => setDateMode(e.target.value as 'during' | 'after' | 'before')}
                    className="h-9 px-2.5 rounded bg-[#1e1f22] text-[#dbdee1] outline-none"
                  >
                    <option value="during">During</option>
                    <option value="after">After</option>
                    <option value="before">Before</option>
                  </select>
                  <input
                    type="date"
                    value={dateVal}
                    onChange={(e) => setDateVal(e.target.value)}
                    className="flex-1 h-9 px-3 rounded bg-[#1e1f22] text-[#dbdee1] outline-none"
                  />
                </div>
              </div>

              <div>
                <label className="block font-medium text-[#f2f3f5] mb-1.5">Author Type</label>
                <div className="flex gap-1.5">
                  {(['user', 'bot'] as const).map((t) => (
                    <button
                      key={t}
                      type="button"
                      onClick={() => setAuthorType((prev) => (prev === t ? '' : t))}
                      className={`px-3 py-1 rounded-full text-xs font-medium cursor-pointer transition ${
                        authorType === t
                          ? 'bg-[#5865f2] text-white'
                          : 'bg-[#1e1f22] text-[#b5bac1] hover:text-white'
                      }`}
                    >
                      {t}
                    </button>
                  ))}
                </div>
              </div>
            </div>

            <div className="flex items-center justify-between pt-2 border-t border-white/10">
              <button
                type="button"
                onClick={clearFilters}
                className="text-sm text-[#00a8fc] hover:underline cursor-pointer"
              >
                Clear Filters
              </button>
              <div className="flex gap-2">
                <button
                  type="button"
                  onClick={() => setModalOpen(false)}
                  className="px-3.5 py-1.5 rounded text-sm text-[#dbdee1] hover:bg-[#35373c] cursor-pointer"
                >
                  Cancel
                </button>
                <button
                  type="button"
                  onClick={applyFilters}
                  className="px-4 py-1.5 rounded text-sm font-medium bg-[#5865f2] hover:bg-[#4752c4] text-white cursor-pointer"
                >
                  Apply Filters
                </button>
              </div>
            </div>
          </div>
        </div>
      )}
    </>
  );
}

interface SearchPanelProps {
  guildId: string;
  query: string;
  regex: boolean;
  onClose: () => void;
  onJump: (channelId: string, messageId: string) => void;
  onOpenProfile: (c: ProfileClick) => void;
}

export function SearchPanel({ guildId, query, regex, onClose, onJump, onOpenProfile }: SearchPanelProps) {
  const [oldest, setOldest] = useState(false);
  const [messages, setMessages] = useState<MessageItem[]>([]);
  const [channelNames, setChannelNames] = useState<Record<string, string>>({});
  const [total, setTotal] = useState(0);
  const [hasMore, setHasMore] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const sentinelRef = useRef<HTMLDivElement>(null);
  const offsetRef = useRef(0);
  const loadingRef = useRef(false);
  const genRef = useRef(0); // bumped on every reset: answers to older requests are dropped

  const load = async (reset: boolean) => {
    if (loadingRef.current && !reset) return;
    const gen = reset ? ++genRef.current : genRef.current;
    loadingRef.current = true;
    setLoading(true);
    const nextOffset = reset ? 0 : offsetRef.current;
    try {
      const qs = new URLSearchParams({
        q: query,
        regex: String(regex),
        oldest: String(oldest),
        offset: String(nextOffset),
        limit: '25',
      });
      const res = await api.get<SearchResponse>(`/api/guilds/${guildId}/search?${qs}`);
      if (gen !== genRef.current) return;
      setTotal(res.total);
      setChannelNames(res.channelNames);
      setError(res.error);
      setHasMore(res.hasMore);
      if (reset) {
        setMessages(res.messages);
        offsetRef.current = res.messages.length;
      } else {
        setMessages((prev) => [...prev, ...res.messages]);
        offsetRef.current = nextOffset + res.messages.length;
      }
    } catch (e) {
      if (gen === genRef.current) setError(String(e));
    } finally {
      if (gen === genRef.current) {
        loadingRef.current = false;
        setLoading(false);
      }
    }
  };

  useEffect(() => {
    load(true);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [guildId, query, regex, oldest]);

  // Infinite scroll on search results
  useEffect(() => {
    const el = sentinelRef.current;
    if (!el || !hasMore) return;
    const io = new IntersectionObserver(
      (entries) => {
        if (entries[0]?.isIntersecting) load(false);
      },
      { rootMargin: '200px' }
    );
    io.observe(el);
    return () => io.disconnect();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [hasMore, messages.length]);

  return (
    <aside className="w-[380px] max-w-[45vw] shrink-0 h-full bg-[#2b2d31] border-l border-[#1e1f22] flex flex-col min-w-0">
      <div className="h-12 shrink-0 px-3 flex items-center justify-between border-b border-[#1e1f22]">
        <span className="text-sm font-semibold text-[#f2f3f5] truncate">
          {loading && messages.length === 0 ? 'Searching...' : `${total.toLocaleString()} Results`}
        </span>
        <div className="flex items-center gap-1 shrink-0">
          <button
            type="button"
            onClick={() => setOldest(false)}
            className={`px-2 py-1 rounded text-xs cursor-pointer ${
              !oldest ? 'bg-[#404249] text-white font-medium' : 'text-[#949ba4] hover:text-white'
            }`}
          >
            Newest
          </button>
          <button
            type="button"
            onClick={() => setOldest(true)}
            className={`px-2 py-1 rounded text-xs cursor-pointer ${
              oldest ? 'bg-[#404249] text-white font-medium' : 'text-[#949ba4] hover:text-white'
            }`}
          >
            Oldest
          </button>
          <button
            type="button"
            onClick={onClose}
            className="p-1 ml-1 text-[#949ba4] hover:text-white cursor-pointer"
          >
            <X className="w-4 h-4" />
          </button>
        </div>
      </div>

      <div className="flex-1 min-h-0 overflow-y-auto p-3 space-y-2.5">
        {error && <div className="p-3 rounded bg-[#f23f43]/15 text-[#f23f43] text-xs">{error}</div>}
        {!loading && !error && messages.length === 0 && (
          <div className="py-12 text-center text-sm text-[#949ba4]">No matching messages.</div>
        )}
        {messages.map((m) => (
          <div
            key={m.id}
            onClick={() => onJump(m.channelId, m.id)}
            className="p-3 rounded-lg bg-[#313338] hover:bg-[#383a40] cursor-pointer transition space-y-1.5 min-w-0"
          >
            <div className="text-[11px] font-semibold text-[#949ba4] truncate">
              # {channelNames[m.channelId] ?? m.channelId}
            </div>
            <div className="flex items-start gap-2.5 min-w-0">
              <button
                type="button"
                onClick={(e) => {
                  e.stopPropagation();
                  onOpenProfile({ userId: m.author.id, guildId, x: e.clientX, y: e.clientY });
                }}
                className="w-8 h-8 rounded-full overflow-hidden shrink-0 bg-[#5865f2] text-white text-xs font-bold flex items-center justify-center cursor-pointer"
              >
                {m.author.avatarUrl ? (
                  <img src={m.author.avatarUrl} alt="" className="w-full h-full object-cover" />
                ) : (
                  initials(m.author.displayName)
                )}
              </button>
              <div className="min-w-0 flex-1">
                <div className="flex items-baseline gap-1.5 min-w-0">
                  <span
                    className="text-sm font-medium truncate"
                    style={{ color: m.author.color || '#f2f3f5' }}
                  >
                    {m.author.displayName}
                  </span>
                  <span className="text-[11px] text-[#949ba4] shrink-0">{fmtDateTime(m.timestamp)}</span>
                </div>
                {m.versions.length > 0 && (
                  <p className="text-xs text-[#949ba4] break-words whitespace-pre-wrap line-clamp-2 mt-0.5">
                    {m.versions[m.versions.length - 1].content}
                  </p>
                )}
                {m.content && (
                  <p
                    className={`text-sm break-words whitespace-pre-wrap line-clamp-4 mt-0.5 ${
                      m.deletedAt ? 'text-[#c25b5b]' : 'text-[#dbdee1]'
                    }`}
                  >
                    <RichText text={m.content} emojis={m.emojis} />
                    {(m.editedTimestamp || m.versions.length > 0) && (
                      <span className="text-[11px] text-[#949ba4] ml-1">(edited)</span>
                    )}
                  </p>
                )}
                {extrasSummary(m) && <div className="text-xs text-[#949ba4] mt-1 truncate">{extrasSummary(m)}</div>}
                {m.attachments.length > 0 && (
                  <div className="text-xs text-[#949ba4] mt-1">
                    {m.attachments.length} attachment{m.attachments.length > 1 ? 's' : ''}
                  </div>
                )}
              </div>
            </div>
          </div>
        ))}
        <div ref={sentinelRef} className="h-4" />
        {loading && messages.length > 0 && (
          <div className="py-2 flex justify-center">
            <div className="w-4 h-4 border-2 border-[#5865f2] border-t-transparent rounded-full animate-spin" />
          </div>
        )}
      </div>
    </aside>
  );
}

/** One line for what a result carries besides text: forwards, polls, embeds, stickers. */
function extrasSummary(m: MessageItem): string {
  return [
    m.forwarded && `forwarded: ${m.forwarded.content}`,
    m.poll && `poll: ${m.poll.question}`,
    ...m.embeds.map((e) => e.title || e.description),
    ...m.stickers.map((st) => `sticker: ${st.name}`),
  ]
    .filter(Boolean)
    .join(' · ');
}
