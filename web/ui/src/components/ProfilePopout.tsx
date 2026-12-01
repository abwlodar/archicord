import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { ArrowLeft } from 'lucide-react';
import { api, fmtDate, initials } from '../api';
import type { ProfileClick, UserProfile } from '../types';

interface ProfilePopoutProps {
  click: ProfileClick;
  onClose: () => void;
  onNavigate: (to: string) => void;
}

export default function ProfilePopout({ click, onClose, onNavigate }: ProfilePopoutProps) {
  const [profile, setProfile] = useState<UserProfile | null>(null);
  const [view, setView] = useState<'profile' | 'avatars'>('profile');
  const [showNicks, setShowNicks] = useState(false);
  const cardRef = useRef<HTMLDivElement>(null);
  const [pos, setPos] = useState<{ left: number; top: number }>({
    left: Math.max(8, Math.min(click.x + 12, window.innerWidth - 364)),
    top: Math.max(8, Math.min(click.y, window.innerHeight - 480)),
  });

  useEffect(() => {
    let cancelled = false;
    setProfile(null);
    setView('profile');
    setShowNicks(false);
    const qs = click.guildId ? `?guildId=${encodeURIComponent(click.guildId)}` : '';
    api
      .get<UserProfile>(`/api/users/${encodeURIComponent(click.userId)}/profile${qs}`)
      .then((d) => {
        if (!cancelled) setProfile(d);
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [click.userId, click.guildId]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);

  // Measure actual rendered dimensions so popout stays inside viewport
  useLayoutEffect(() => {
    const el = cardRef.current;
    if (!el) return;
    const rect = el.getBoundingClientRect();
    const pad = 10;
    const left = Math.max(pad, Math.min(click.x + 12, window.innerWidth - rect.width - pad));
    const top = Math.max(pad, Math.min(click.y, window.innerHeight - rect.height - pad));
    setPos({ left, top });
  }, [click.x, click.y, profile, view, showNicks]);

  return (
    <div className="fixed inset-0 z-50" onClick={onClose}>
      <div
        ref={cardRef}
        onClick={(e) => e.stopPropagation()}
        style={{ left: pos.left, top: pos.top }}
        className="fixed z-50 w-[352px] max-w-[calc(100vw-20px)] max-h-[calc(100dvh-20px)] overflow-y-auto rounded-lg bg-[#1e1f22] text-[#dbdee1] shadow-2xl ring-1 ring-white/5"
      >
        {!profile ? (
          <div className="py-12 flex justify-center">
            <div className="w-6 h-6 border-2 border-[#5865f2] border-t-transparent rounded-full animate-spin" />
          </div>
        ) : (
          <>
            <div className="h-[60px] rounded-t-lg" style={{ backgroundColor: profile.bannerColor }} />

            <div className="px-4 pb-4">
              <div className="-mt-10 mb-2.5 flex items-end justify-between">
                <button
                  type="button"
                  title={profile.avatars.length > 1 ? `${profile.avatars.length} archived avatars` : 'Avatar'}
                  onClick={() => profile.avatars.length > 0 && setView((v) => (v === 'avatars' ? 'profile' : 'avatars'))}
                  className="relative w-[86px] h-[86px] rounded-full border-[6px] border-[#1e1f22] bg-[#1e1f22] shrink-0 cursor-pointer group"
                >
                  {profile.avatarUrl ? (
                    <img
                      src={profile.avatarUrl}
                      alt={profile.displayName}
                      className="w-full h-full rounded-full object-cover group-hover:brightness-90 transition"
                    />
                  ) : (
                    <span className="w-full h-full rounded-full bg-[#5865f2] text-white text-2xl font-bold flex items-center justify-center">
                      {initials(profile.displayName)}
                    </span>
                  )}
                  {profile.avatars.length > 1 && (
                    <span className="absolute -bottom-0.5 -right-0.5 min-w-5 h-5 px-1.5 rounded-full bg-[#383a40] border-2 border-[#1e1f22] text-[11px] font-bold text-white flex items-center justify-center">
                      {profile.avatars.length}
                    </span>
                  )}
                </button>
              </div>

              <div className="mb-3 min-w-0">
                <div className="text-[19px] font-semibold text-[#f2f3f5] leading-snug break-words flex items-center gap-1.5 flex-wrap">
                  <span>{profile.displayName}</span>
                  {profile.isBot && (
                    <span className="px-1.5 py-0.5 text-[10px] font-semibold uppercase rounded bg-[#5865f2] text-white leading-none">
                      BOT
                    </span>
                  )}
                </div>
                <div className="text-sm text-[#b5bac1] truncate">{profile.username}</div>
              </div>

              {view === 'avatars' ? (
                <div className="rounded-lg bg-[#2b2d31] p-3">
                  <div className="flex items-center justify-between mb-2.5">
                    <span className="text-xs font-bold uppercase tracking-wide text-[#f2f3f5]">Avatars</span>
                    <button
                      type="button"
                      onClick={() => setView('profile')}
                      className="inline-flex items-center gap-1 text-xs text-[#00a8fc] hover:underline cursor-pointer"
                    >
                      <ArrowLeft className="w-3 h-3" /> Back
                    </button>
                  </div>
                  <div className="grid grid-cols-3 gap-2.5">
                    {profile.avatars.map((a, i) => (
                      <a
                        key={i}
                        href={a.url || '#'}
                        target="_blank"
                        rel="noreferrer"
                        className="flex flex-col items-center gap-1 text-[11px] text-[#949ba4] hover:text-white"
                      >
                        {a.url ? (
                          <img
                            src={a.url}
                            alt=""
                            loading="lazy"
                            className="w-16 h-16 rounded-full object-cover bg-[#1e1f22]"
                          />
                        ) : (
                          <span className="w-16 h-16 rounded-full bg-[#1e1f22] flex items-center justify-center text-xs">
                            ?
                          </span>
                        )}
                        <span>{fmtDate(a.firstSeenAt)}</span>
                      </a>
                    ))}
                  </div>
                </div>
              ) : (
                <div className="space-y-2.5">
                  {profile.bio && (
                    <div className="rounded-lg bg-[#2b2d31] p-3">
                      <div className="text-xs font-bold uppercase tracking-wide text-[#f2f3f5] mb-1.5">About Me</div>
                      <div className="text-sm leading-relaxed whitespace-pre-wrap break-words text-[#dbdee1]">
                        {profile.bio}
                      </div>
                    </div>
                  )}

                  {/* Facts card: strict grid with min-w-0 so long values stay inside */}
                  <div className="rounded-lg bg-[#2b2d31] p-3">
                    <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-1.5 text-sm">
                      {click.guildId && (
                        <>
                          <dt className="text-[#949ba4] whitespace-nowrap">Server nickname:</dt>
                          <dd className="text-right min-w-0 truncate">
                            {profile.nicknames.length > 0 ? (
                              <button
                                type="button"
                                onClick={() => setShowNicks((s) => !s)}
                                className="text-[#00a8fc] hover:underline cursor-pointer truncate max-w-full"
                              >
                                {profile.serverNickname ?? 'none'}
                              </button>
                            ) : (
                              <span>{profile.serverNickname ?? 'none'}</span>
                            )}
                          </dd>
                          {showNicks && (
                            <dd className="col-span-2 border-l-2 border-[#3f4147] pl-2.5 py-1 space-y-1 text-xs">
                              {profile.nicknames.map((n, i) => (
                                <div key={i} className="flex justify-between gap-2 min-w-0">
                                  <span className="truncate text-[#dbdee1]">{n.nickname}</span>
                                  <span className="shrink-0 text-[#949ba4]">{fmtDate(n.firstSeenAt)}</span>
                                </div>
                              ))}
                            </dd>
                          )}
                        </>
                      )}

                      <dt className="text-[#949ba4] whitespace-nowrap">User ID:</dt>
                      <dd className="text-right min-w-0 tabular-nums text-[13px] break-all select-all">
                        {profile.id}
                      </dd>

                      <dt className="text-[#949ba4] whitespace-nowrap">Account created:</dt>
                      <dd className="text-right min-w-0 truncate">{fmtDate(profile.createdAt)}</dd>

                      {profile.nitro && (
                        <>
                          <dt className="text-[#949ba4] whitespace-nowrap">Nitro:</dt>
                          <dd className="text-right min-w-0 truncate">
                            {profile.nitroSince ? `since ${fmtDate(profile.nitroSince)}` : profile.nitro}
                          </dd>
                        </>
                      )}

                      <dt className="text-[#949ba4] whitespace-nowrap">Messages sent:</dt>
                      <dd className="text-right min-w-0 tabular-nums">{profile.messageCount.toLocaleString()}</dd>
                    </dl>
                  </div>

                  {profile.roles.length > 0 && (
                    <div className="rounded-lg bg-[#2b2d31] p-3">
                      <div className="text-xs font-bold uppercase tracking-wide text-[#f2f3f5] mb-2">Roles</div>
                      <div className="flex flex-wrap gap-1.5">
                        {profile.roles.map((r) => (
                          <span
                            key={r.id}
                            className="inline-flex items-center gap-1.5 px-2 py-0.5 rounded bg-[#1e1f22] text-xs text-[#dbdee1] max-w-full"
                          >
                            <span
                              className="w-2.5 h-2.5 rounded-full shrink-0"
                              style={{ backgroundColor: r.color }}
                            />
                            <span className="truncate">{r.name}</span>
                          </span>
                        ))}
                      </div>
                    </div>
                  )}

                  {profile.servers.length > 0 && (
                    <div className="rounded-lg bg-[#2b2d31] p-3">
                      <div className="text-xs font-bold uppercase tracking-wide text-[#f2f3f5] mb-2">
                        Servers ({profile.servers.length})
                      </div>
                      <div className="space-y-1 max-h-48 overflow-y-auto">
                        {profile.servers.map((s) => {
                          const sub = [s.nickname ? `aka ${s.nickname}` : null, s.viaAccount]
                            .filter(Boolean)
                            .join(' · ');
                          const inner = (
                            <>
                              {s.iconUrl ? (
                                <img
                                  src={s.iconUrl}
                                  alt=""
                                  className="w-6 h-6 rounded-md object-cover shrink-0"
                                />
                              ) : (
                                <span className="w-6 h-6 rounded-md bg-[#383a40] text-[#f2f3f5] text-[10px] font-bold flex items-center justify-center shrink-0">
                                  {initials(s.name)}
                                </span>
                              )}
                              <span className="flex flex-col min-w-0 flex-1 text-left">
                                <span className="text-[13px] font-medium text-[#dbdee1] truncate leading-tight">
                                  {s.name}
                                </span>
                                {sub && (
                                  <span className="text-[11px] text-[#949ba4] truncate leading-tight">{sub}</span>
                                )}
                              </span>
                            </>
                          );
                          return s.archived ? (
                            <button
                              key={s.guildId}
                              type="button"
                              onClick={() => {
                                onClose();
                                onNavigate(`/guild/${s.guildId}`);
                              }}
                              className="w-full flex items-center gap-2 px-1.5 py-1 rounded hover:bg-[#35373c] transition cursor-pointer min-w-0"
                            >
                              {inner}
                            </button>
                          ) : (
                            <div
                              key={s.guildId}
                              className="flex items-center gap-2 px-1.5 py-1 rounded min-w-0 opacity-90"
                            >
                              {inner}
                            </div>
                          );
                        })}
                      </div>
                    </div>
                  )}
                </div>
              )}
            </div>
          </>
        )}
      </div>
    </div>
  );
}
