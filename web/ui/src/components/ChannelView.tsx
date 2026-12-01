import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { Hash, User, UsersRound, FileText, Download, ArrowDown } from 'lucide-react';
import { api, fmtBytes, fmtDateTime, fmtTime, initials } from '../api';
import type { GuildDetail, MessageItem, MessagesResponse, ProfileClick } from '../types';
import { SearchBar, SearchPanel } from './SearchPanel';

interface ChannelViewProps {
  guild: GuildDetail | null;
  guildId: string;
  channelId: string;
  jumpMessageId: string | null;
  onJumpChannel: (channelId: string, messageId: string) => void;
  onOpenProfile: (c: ProfileClick) => void;
}

const FIVE_MIN_MS = 5 * 60 * 1000;

export default function ChannelView({
  guild,
  guildId,
  channelId,
  jumpMessageId,
  onJumpChannel,
  onOpenProfile,
}: ChannelViewProps) {
  const [messages, setMessages] = useState<MessageItem[]>([]);
  const [channelMeta, setChannelMeta] = useState<MessagesResponse['channel'] | null>(null);
  const [total, setTotal] = useState(0);
  const [hasMoreOlder, setHasMoreOlder] = useState(false);
  const [hasMoreNewer, setHasMoreNewer] = useState(false);
  const [loading, setLoading] = useState(true);
  const [loadingOlder, setLoadingOlder] = useState(false);
  const [loadingNewer, setLoadingNewer] = useState(false);
  const [highlightId, setHighlightId] = useState<string | null>(null);

  // Search state
  const [searchInput, setSearchInput] = useState('');
  const [searchRegex, setSearchRegex] = useState(false);
  const [activeSearch, setActiveSearch] = useState<{ q: string; regex: boolean } | null>(null);

  const scrollerRef = useRef<HTMLDivElement>(null);
  const topSentinelRef = useRef<HTMLDivElement>(null);
  const bottomSentinelRef = useRef<HTMLDivElement>(null);
  const loadingOlderRef = useRef(false);
  const loadingNewerRef = useRef(false);
  // Preserves scroll position seamlessly when prepending older messages
  const prependRestoreRef = useRef<{ scrollHeight: number; scrollTop: number } | null>(null);
  const pendingScrollRef = useRef<'bottom' | string | null>(null);

  const loadInitial = useCallback(async (aroundId?: string | null) => {
    setLoading(true);
    setMessages([]);
    try {
      const qs = aroundId ? `?around=${encodeURIComponent(aroundId)}&limit=60` : '?limit=60';
      const res = await api.get<MessagesResponse>(`/api/channels/${channelId}/messages${qs}`);
      setChannelMeta(res.channel);
      setTotal(res.total);
      setHasMoreOlder(res.hasMoreOlder);
      setHasMoreNewer(res.hasMoreNewer);
      setMessages(res.messages);
      if (aroundId) {
        setHighlightId(aroundId);
        pendingScrollRef.current = aroundId;
      } else {
        setHighlightId(null);
        pendingScrollRef.current = 'bottom';
      }
    } finally {
      setLoading(false);
    }
  }, [channelId]);

  useEffect(() => {
    loadInitial(jumpMessageId);
  }, [loadInitial, jumpMessageId]);

  // Scroll to bottom or highlighted message after initial load
  useLayoutEffect(() => {
    const el = scrollerRef.current;
    if (!el) return;

    if (prependRestoreRef.current) {
      const { scrollHeight, scrollTop } = prependRestoreRef.current;
      el.scrollTop = el.scrollHeight - scrollHeight + scrollTop;
      prependRestoreRef.current = null;
      return;
    }

    const target = pendingScrollRef.current;
    if (!target) return;
    pendingScrollRef.current = null;

    if (target === 'bottom') {
      el.scrollTop = el.scrollHeight;
    } else {
      const node = el.querySelector(`[data-mid="${target}"]`);
      if (node) node.scrollIntoView({ block: 'center' });
    }
  }, [messages]);

  const loadOlder = useCallback(async () => {
    if (loadingOlderRef.current || !hasMoreOlder || messages.length === 0) return;
    const el = scrollerRef.current;
    loadingOlderRef.current = true;
    setLoadingOlder(true);
    try {
      const firstId = messages[0].id;
      const res = await api.get<MessagesResponse>(
        `/api/channels/${channelId}/messages?before=${encodeURIComponent(firstId)}&limit=60`
      );
      if (el) {
        prependRestoreRef.current = { scrollHeight: el.scrollHeight, scrollTop: el.scrollTop };
      }
      setHasMoreOlder(res.hasMoreOlder);
      setMessages((prev) => {
        const seen = new Set(prev.map((m) => m.id));
        const fresh = res.messages.filter((m) => !seen.has(m.id));
        return [...fresh, ...prev];
      });
    } finally {
      loadingOlderRef.current = false;
      setLoadingOlder(false);
    }
  }, [channelId, hasMoreOlder, messages]);

  const loadNewer = useCallback(async () => {
    if (loadingNewerRef.current || !hasMoreNewer || messages.length === 0) return;
    loadingNewerRef.current = true;
    setLoadingNewer(true);
    try {
      const lastId = messages[messages.length - 1].id;
      const res = await api.get<MessagesResponse>(
        `/api/channels/${channelId}/messages?after=${encodeURIComponent(lastId)}&limit=60`
      );
      setHasMoreNewer(res.hasMoreNewer);
      setMessages((prev) => {
        const seen = new Set(prev.map((m) => m.id));
        const fresh = res.messages.filter((m) => !seen.has(m.id));
        return [...prev, ...fresh];
      });
    } finally {
      loadingNewerRef.current = false;
      setLoadingNewer(false);
    }
  }, [channelId, hasMoreNewer, messages]);

  // Automatic infinite scroll UP (older messages)
  useEffect(() => {
    const root = scrollerRef.current;
    const sentinel = topSentinelRef.current;
    if (!root || !sentinel || !hasMoreOlder || loading) return;
    const io = new IntersectionObserver(
      (entries) => {
        if (entries[0]?.isIntersecting) loadOlder();
      },
      { root, rootMargin: '350px 0px 0px 0px' }
    );
    io.observe(sentinel);
    return () => io.disconnect();
  }, [hasMoreOlder, loading, loadOlder]);

  // Automatic infinite scroll DOWN (newer messages when viewing historical context)
  useEffect(() => {
    const root = scrollerRef.current;
    const sentinel = bottomSentinelRef.current;
    if (!root || !sentinel || !hasMoreNewer || loading) return;
    const io = new IntersectionObserver(
      (entries) => {
        if (entries[0]?.isIntersecting) loadNewer();
      },
      { root, rootMargin: '0px 0px 350px 0px' }
    );
    io.observe(sentinel);
    return () => io.disconnect();
  }, [hasMoreNewer, loading, loadNewer]);

  const isDm = channelMeta?.type === 1 || channelMeta?.type === 3 || guild?.isDm;

  return (
    <div className="flex flex-col flex-1 min-w-0 min-h-0 h-full">
      {/* Header */}
      <header className="h-12 shrink-0 px-4 flex items-center justify-between gap-3 border-b border-[#1e1f22] bg-[#313338] min-w-0">
        <div className="flex items-center gap-2 min-w-0 flex-1">
          {channelMeta?.type === 3 ? (
            <UsersRound className="w-5 h-5 text-[#80848e] shrink-0" />
          ) : channelMeta?.type === 1 ? (
            <User className="w-5 h-5 text-[#80848e] shrink-0" />
          ) : (
            <Hash className="w-5 h-5 text-[#80848e] shrink-0" />
          )}
          <span className="font-semibold text-[16px] text-[#f2f3f5] truncate">
            {channelMeta?.name ?? '...'}
          </span>
          {channelMeta?.topic && (
            <>
              <span className="h-4 w-px bg-[#3f4147] shrink-0 hidden sm:block" />
              <span
                title={channelMeta.topic}
                className="text-sm text-[#949ba4] truncate hidden sm:block min-w-0"
              >
                {channelMeta.topic}
              </span>
            </>
          )}
        </div>

        <SearchBar
          placeholder={guild?.name ?? 'server'}
          query={searchInput}
          regex={searchRegex}
          onChange={(q, r) => {
            setSearchInput(q);
            setSearchRegex(r);
          }}
          onSubmit={(q, r) => setActiveSearch({ q, regex: r })}
          onClear={() => {
            setSearchInput('');
            setActiveSearch(null);
          }}
        />
      </header>

      {/* Messages + optional right Search Panel */}
      <div className="flex flex-1 min-h-0 min-w-0 overflow-hidden">
        <div className="relative flex-1 min-w-0 min-h-0 flex flex-col">
          <div ref={scrollerRef} className="flex-1 min-h-0 overflow-y-auto py-4">
            <div ref={topSentinelRef} className="h-1" />

            {loadingOlder && (
              <div className="py-3 flex justify-center">
                <div className="w-5 h-5 border-2 border-[#5865f2] border-t-transparent rounded-full animate-spin" />
              </div>
            )}

            {!hasMoreOlder && !loading && messages.length > 0 && (
              <div className="px-4 pb-6 pt-2 border-b border-[#3f4147]/60 mb-4">
                <div className="text-xl font-bold text-[#f2f3f5]">
                  {isDm ? channelMeta?.name : `#${channelMeta?.name}`}
                </div>
                <div className="text-sm text-[#949ba4] mt-1">
                  Start of archived history · {total.toLocaleString()} messages total.
                </div>
              </div>
            )}

            {loading ? (
              <div className="py-16 flex justify-center">
                <div className="w-7 h-7 border-2 border-[#5865f2] border-t-transparent rounded-full animate-spin" />
              </div>
            ) : messages.length === 0 ? (
              <div className="py-20 text-center text-[#949ba4] text-sm">
                No archived messages in this channel.
              </div>
            ) : (
              messages.map((m, idx) => {
                const prev = idx > 0 ? messages[idx - 1] : null;
                const sameAuthor =
                  prev &&
                  prev.author.id === m.author.id &&
                  !m.replyTo &&
                  new Date(m.timestamp).getTime() - new Date(prev.timestamp).getTime() < FIVE_MIN_MS;
                const isHl = highlightId === m.id;
                const isDeleted = Boolean(m.deletedAt);
                const isEdited = Boolean(m.editedTimestamp || m.versions.length > 0);

                return (
                  <div
                    key={m.id}
                    data-mid={m.id}
                    className={`group relative pl-[72px] pr-4 py-[2px] hover:bg-[#2e3035] transition-colors ${
                      sameAuthor ? '' : 'mt-[17px] first:mt-0'
                    } ${isHl ? 'bg-[#5865f2]/20 hover:bg-[#5865f2]/25' : ''}`}
                  >
                    {/* Reply preview */}
                    {m.replyTo && (
                      <button
                        type="button"
                        onClick={() => onJumpChannel(channelId, m.replyTo!.id)}
                        className="flex items-center gap-1.5 text-xs text-[#949ba4] hover:text-[#dbdee1] mb-1 -ml-1 max-w-full cursor-pointer"
                      >
                        <span className="font-medium text-[#b5bac1] shrink-0">↩ {m.replyTo.authorName}</span>
                        <span className="truncate">{m.replyTo.content || '[attachment]'}</span>
                      </button>
                    )}

                    {/* Avatar or hover timestamp */}
                    {!sameAuthor ? (
                      <button
                        type="button"
                        onClick={(e) =>
                          onOpenProfile({
                            userId: m.author.id,
                            guildId: isDm ? null : guildId,
                            x: e.clientX,
                            y: e.clientY,
                          })
                        }
                        className="absolute left-4 top-[3px] w-10 h-10 rounded-full overflow-hidden bg-[#5865f2] text-white font-bold text-sm flex items-center justify-center cursor-pointer hover:opacity-90"
                      >
                        {m.author.avatarUrl ? (
                          <img src={m.author.avatarUrl} alt={m.author.displayName} loading="lazy" className="w-full h-full object-cover" />
                        ) : (
                          initials(m.author.displayName)
                        )}
                      </button>
                    ) : (
                      <span className="absolute left-2 top-1 w-14 text-right text-[11px] text-[#949ba4] opacity-0 group-hover:opacity-100 select-none">
                        {fmtTime(m.timestamp)}
                      </span>
                    )}

                    {/* Author + timestamp header */}
                    {!sameAuthor && (
                      <div className="flex items-baseline gap-2 leading-[22px] min-w-0">
                        <button
                          type="button"
                          onClick={(e) =>
                            onOpenProfile({
                              userId: m.author.id,
                              guildId: isDm ? null : guildId,
                              x: e.clientX,
                              y: e.clientY,
                            })
                          }
                          style={{ color: m.author.color || '#f2f3f5' }}
                          className="font-medium text-[16px] hover:underline cursor-pointer truncate"
                        >
                          {m.author.displayName}
                        </button>
                        {m.author.isBot && (
                          <span className="px-1 py-0.5 text-[10px] font-semibold uppercase rounded bg-[#5865f2] text-white leading-none">
                            BOT
                          </span>
                        )}
                        <span className="text-[12px] text-[#949ba4] shrink-0">
                          {fmtDateTime(m.timestamp)}
                        </span>
                      </div>
                    )}

                    {/* Previous versions from edits (grey text above current content) */}
                    {m.versions.length > 0 && (
                      <div className="space-y-0.5 max-w-[820px]">
                        {m.versions.map((v, vi) => (
                          <div
                            key={vi}
                            className="text-[15px] leading-[21px] text-[#949ba4] whitespace-pre-wrap break-words"
                          >
                            {v.content}
                          </div>
                        ))}
                      </div>
                    )}

                    {/* Current content (maroon text only when deleted) */}
                    {m.content && (
                      <div
                        className={`text-[16px] leading-[22px] whitespace-pre-wrap break-words max-w-[820px] ${
                          isDeleted ? 'text-[#c25b5b]' : 'text-[#dbdee1]'
                        }`}
                      >
                        {m.content}
                        {isEdited && (
                          <span className="text-[11px] text-[#949ba4] ml-1.5">(edited)</span>
                        )}
                      </div>
                    )}

                    {/* Attachments */}
                    {m.attachments.length > 0 && (
                      <div className="mt-1.5 flex flex-wrap gap-2 max-w-[600px]">
                        {m.attachments.map((att) =>
                          !att.url ? (
                            <div
                              key={att.id}
                              className="flex items-center gap-3 px-3 py-2 rounded-lg bg-[#2b2d31] border border-white/5 text-[#949ba4] max-w-full"
                            >
                              <FileText className="w-5 h-5 shrink-0" />
                              <div className="min-w-0 flex-1">
                                <div className="text-sm truncate">{att.filename}</div>
                                <div className="text-xs">
                                  {fmtBytes(att.size)} · {att.status ?? 'unavailable'}
                                </div>
                              </div>
                            </div>
                          ) : att.isImage ? (
                            <a key={att.id} href={att.url} target="_blank" rel="noreferrer" className="block">
                              <img
                                src={att.url}
                                alt={att.filename}
                                loading="lazy"
                                className="max-w-full max-h-[360px] rounded-lg object-contain bg-[#2b2d31]"
                              />
                            </a>
                          ) : att.isVideo ? (
                            <video
                              key={att.id}
                              src={att.url}
                              controls
                              preload="metadata"
                              className="max-w-full max-h-[360px] rounded-lg bg-black"
                            />
                          ) : att.isAudio ? (
                            <audio key={att.id} src={att.url} controls preload="metadata" className="max-w-full" />
                          ) : (
                            <a
                              key={att.id}
                              href={att.url}
                              target="_blank"
                              rel="noreferrer"
                              className="flex items-center gap-3 px-3 py-2.5 rounded-lg bg-[#2b2d31] border border-white/5 hover:bg-[#35373c] max-w-full"
                            >
                              <FileText className="w-6 h-6 text-[#949ba4] shrink-0" />
                              <div className="min-w-0 flex-1">
                                <div className="text-sm text-[#00a8fc] truncate">{att.filename}</div>
                                <div className="text-xs text-[#949ba4]">{fmtBytes(att.size)}</div>
                              </div>
                              <Download className="w-4 h-4 text-[#949ba4] shrink-0" />
                            </a>
                          )
                        )}
                      </div>
                    )}

                    {/* Embeds */}
                    {m.embeds.length > 0 && (
                      <div className="mt-1.5 space-y-2 max-w-[520px]">
                        {m.embeds.map((em) => (
                          <div
                            key={em.id}
                            className="rounded bg-[#2b2d31] p-3 border-l-4 space-y-1 text-sm min-w-0"
                            style={{ borderLeftColor: em.color || '#4e5058' }}
                          >
                            {em.authorName && (
                              <div className="text-xs font-semibold text-[#f2f3f5]">{em.authorName}</div>
                            )}
                            {em.title &&
                              (em.url ? (
                                <a
                                  href={em.url}
                                  target="_blank"
                                  rel="noreferrer"
                                  className="block font-semibold text-[#00a8fc] hover:underline break-words"
                                >
                                  {em.title}
                                </a>
                              ) : (
                                <div className="font-semibold text-[#f2f3f5] break-words">{em.title}</div>
                              ))}
                            {em.description && (
                              <div className="text-[#dbdee1] whitespace-pre-wrap break-words text-[13px]">
                                {em.description}
                              </div>
                            )}
                            {em.imageUrl && (
                              <img
                                src={em.imageUrl}
                                alt=""
                                loading="lazy"
                                className="max-w-full max-h-[280px] rounded mt-1.5"
                              />
                            )}
                            {em.footerText && (
                              <div className="text-[11px] text-[#949ba4] pt-1">{em.footerText}</div>
                            )}
                          </div>
                        ))}
                      </div>
                    )}

                    {/* Reactions */}
                    {m.reactions.length > 0 && (
                      <div className="mt-1.5 flex flex-wrap gap-1.5">
                        {m.reactions.map((r, i) => (
                          <span
                            key={i}
                            className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-[#2b2d31] border border-white/5 text-xs text-[#dbdee1]"
                          >
                            <span>{emoteLabel(r.emote)}</span>
                            <span className="text-[#949ba4] font-medium">{r.count}</span>
                          </span>
                        ))}
                      </div>
                    )}
                  </div>
                );
              })
            )}

            {loadingNewer && (
              <div className="py-3 flex justify-center">
                <div className="w-5 h-5 border-2 border-[#5865f2] border-t-transparent rounded-full animate-spin" />
              </div>
            )}

            <div ref={bottomSentinelRef} className="h-1" />
          </div>

          {/* Floating "Jump to latest" pill when viewing historical jumped context */}
          {hasMoreNewer && (
            <button
              type="button"
              onClick={() => loadInitial(null)}
              className="absolute bottom-4 right-5 inline-flex items-center gap-1.5 px-3 py-1.5 rounded-full bg-[#5865f2] hover:bg-[#4752c4] text-white text-xs font-medium shadow-lg cursor-pointer"
            >
              <ArrowDown className="w-3.5 h-3.5" /> Jump to latest
            </button>
          )}
        </div>

        {activeSearch && (
          <SearchPanel
            guildId={guildId}
            query={activeSearch.q}
            regex={activeSearch.regex}
            onClose={() => setActiveSearch(null)}
            onJump={(cid, mid) => onJumpChannel(cid, mid)}
            onOpenProfile={onOpenProfile}
          />
        )}
      </div>
    </div>
  );
}

/** Custom emoji are stored as name:id or a:name:id; show them as :name: like discord does in text. */
function emoteLabel(emote: string): string {
  const parts = emote.split(':');
  return parts.length >= 2 && /^\d+$/.test(parts[parts.length - 1]) ? `:${parts[parts.length - 2]}:` : emote;
}
