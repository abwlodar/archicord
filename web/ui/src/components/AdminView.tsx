import { useCallback, useEffect, useState } from 'react';
import {
  ArrowLeft,
  ChevronRight,
  Download,
  Home,
  MessageSquare,
  Package,
  Paperclip,
  RefreshCw,
  Repeat,
  Server,
  Sliders,
  Star,
  Trash2,
  UserCog,
  X,
} from 'lucide-react';
import { api, fmtBytes, fmtDateTime, fmtNum, initials } from '../api';
import type {
  AdminAccount,
  AdminAccountDetail,
  AdminGuildItem,
  AdminMirror,
  AdminSettings,
  ExportFile,
  Job,
} from '../types';

export type AdminSection = 'accounts' | 'guilds' | 'exports' | 'mirrors' | 'settings';

interface AdminViewProps {
  section: AdminSection;
  accountId: string | null;
  onNavigate: (to: string) => void;
  onArchiveChanged: () => void;
}

function Toggle({
  checked,
  disabled,
  onChange,
  label,
}: {
  checked: boolean;
  disabled?: boolean;
  onChange: (next: boolean) => void;
  label: string;
}) {
  return (
    <label
      className={`inline-flex items-center gap-2 text-xs select-none ${
        disabled ? 'opacity-40 cursor-not-allowed' : 'cursor-pointer'
      }`}
    >
      <span className="text-[#b5bac1]">{label}</span>
      <button
        type="button"
        role="switch"
        aria-checked={checked}
        disabled={disabled}
        onClick={() => !disabled && onChange(!checked)}
        className={`relative w-9 h-5 rounded-full transition-colors cursor-pointer ${
          checked ? 'bg-[#5865f2]' : 'bg-[#4e5058]'
        }`}
      >
        <span
          className={`absolute top-0.5 left-0.5 w-4 h-4 rounded-full bg-white transition-transform ${
            checked ? 'translate-x-4' : ''
          }`}
        />
      </button>
    </label>
  );
}

function stateDot(state: string): string {
  if (state === 'syncing') return 'bg-[#f0b232]';
  if (state === 'error') return 'bg-[#f23f43]';
  if (state === 'idle' || state === 'online' || state === 'ready') return 'bg-[#23a559]';
  return 'bg-[#80848e]';
}

function AccountsSection({
  accountId,
  onNavigate,
}: {
  accountId: string | null;
  onNavigate: (to: string) => void;
}) {
  const [accounts, setAccounts] = useState<AdminAccount[]>([]);
  const [detail, setDetail] = useState<AdminAccountDetail | null>(null);
  const [kind, setKind] = useState<'bot' | 'user'>('bot');
  const [token, setToken] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [intervalDrafts, setIntervalDrafts] = useState<Record<string, string>>({});

  const load = useCallback(async () => {
    if (accountId) {
      const d = await api.get<AdminAccountDetail>(`/api/admin/accounts/${encodeURIComponent(accountId)}`);
      setDetail(d);
      setIntervalDrafts((prev) =>
        prev[d.account.id] !== undefined
          ? prev
          : {
              ...prev,
              [d.account.id]: d.account.syncIntervalMin != null ? String(d.account.syncIntervalMin) : '',
            }
      );
    } else {
      const res = await api.get<{ accounts: AdminAccount[] }>('/api/admin/accounts');
      setAccounts(res.accounts);
      setIntervalDrafts((prev) => {
        const next = { ...prev };
        for (const a of res.accounts) {
          if (next[a.id] === undefined) {
            next[a.id] = a.syncIntervalMin != null ? String(a.syncIntervalMin) : '';
          }
        }
        return next;
      });
    }
  }, [accountId]);

  useEffect(() => {
    setError(null);
    load().catch((e) => setError(String(e.message || e)));
    const id = setInterval(() => load().catch(() => {}), 5000);
    return () => clearInterval(id);
  }, [load]);

  const addAccount = async () => {
    if (!token.trim()) return;
    setError(null);
    try {
      await api.post('/api/admin/accounts', { kind, token: token.trim() });
      setToken('');
      await load();
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : String(e));
    }
  };

  const deleteAccount = async (id: string) => {
    if (!window.confirm('Remove this account? Its server and channel selection is lost; archived messages stay.')) return;
    setError(null);
    try {
      await api.del(`/api/admin/accounts/${encodeURIComponent(id)}`);
      if (accountId) onNavigate('/admin/accounts');
      await load();
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : String(e));
    }
  };

  const syncNow = async (id: string) => {
    setError(null);
    try {
      await api.post(`/api/admin/accounts/${encodeURIComponent(id)}/sync`);
      await load();
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : String(e));
    }
  };

  const saveInterval = async (a: AdminAccount) => {
    setError(null);
    const raw = (intervalDrafts[a.id] ?? '').trim();
    let val: number | null = null;
    if (raw !== '') {
      const parsed = Number(raw);
      if (!Number.isInteger(parsed) || parsed < 1) {
        setError('Interval must be a positive whole number of minutes (or blank for default).');
        return;
      }
      val = parsed;
    }
    try {
      await api.patch(`/api/admin/accounts/${encodeURIComponent(a.id)}`, { syncIntervalMin: val });
      await load();
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : String(e));
    }
  };

  if (accountId) {
    return (
      <div className="flex-1 min-h-0 overflow-y-auto">
        <header className="h-12 px-6 flex items-center gap-3 border-b border-[#1e1f22] bg-[#313338] sticky top-0 z-10">
          <button
            type="button"
            onClick={() => onNavigate('/admin/accounts')}
            className="p-1 rounded text-[#949ba4] hover:text-white hover:bg-[#35373c] cursor-pointer"
          >
            <ArrowLeft className="w-4 h-4" />
          </button>
          <h1 className="text-[16px] font-semibold text-[#f2f3f5] truncate">
            {detail ? detail.account.name || `Account #${detail.account.id}` : 'Account'}
          </h1>
        </header>

        <div className="p-6 max-w-4xl space-y-5">
          {error && <div className="p-3 rounded bg-[#f23f43]/15 text-[#f23f43] text-xs">{error}</div>}

          {!detail ? (
            <div className="py-12 flex justify-center">
              <div className="w-6 h-6 border-2 border-[#5865f2] border-t-transparent rounded-full animate-spin" />
            </div>
          ) : (
            <>
              <div className="rounded-lg bg-[#2b2d31] p-4 space-y-3">
                <div className="flex flex-wrap items-center gap-3.5 min-w-0">
                  {detail.account.avatarUrl ? (
                    <img
                      src={detail.account.avatarUrl}
                      alt=""
                      className="w-11 h-11 rounded-full object-cover shrink-0"
                    />
                  ) : (
                    <span className="w-11 h-11 rounded-full bg-[#5865f2] text-white font-bold flex items-center justify-center shrink-0">
                      {initials(detail.account.name || detail.account.kind)}
                    </span>
                  )}
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-2 min-w-0">
                      <span className="font-semibold text-[#f2f3f5] truncate">
                        {detail.account.name || `Pending ${detail.account.kind}`}
                      </span>
                      <span className="px-1.5 py-0.5 text-[10px] font-semibold uppercase rounded bg-[#5865f2] text-white leading-none">
                        {detail.account.kind}
                      </span>
                    </div>
                    <div className="text-xs text-[#949ba4] flex items-center gap-1.5 min-w-0 mt-0.5">
                      <span className={`w-2 h-2 rounded-full shrink-0 ${stateDot(detail.account.state)}`} />
                      <span className="capitalize shrink-0">{detail.account.state}</span>
                      {detail.account.activity && <span className="truncate">· {detail.account.activity}</span>}
                      {detail.account.lastSyncAt && (
                        <span className="shrink-0">· synced {fmtDateTime(detail.account.lastSyncAt)}</span>
                      )}
                    </div>
                    {detail.account.error && (
                      <div className="text-xs text-[#f23f43] mt-1 break-words">{detail.account.error}</div>
                    )}
                  </div>
                  <div className="flex items-center gap-2 shrink-0">
                    <button
                      type="button"
                      onClick={() => syncNow(detail.account.id)}
                      className="inline-flex items-center gap-1.5 px-3 h-8 rounded bg-[#5865f2] hover:bg-[#4752c4] text-white text-xs font-medium cursor-pointer"
                    >
                      <RefreshCw className="w-3.5 h-3.5" /> Sync now
                    </button>
                    <button
                      type="button"
                      onClick={() => deleteAccount(detail.account.id)}
                      className="px-3 h-8 rounded bg-[#f23f43]/15 hover:bg-[#f23f43]/25 text-[#f23f43] text-xs font-medium cursor-pointer"
                    >
                      Remove
                    </button>
                  </div>
                </div>

                <div className="pt-2 border-t border-white/5 flex flex-wrap items-center gap-2 text-xs">
                  <span className="text-[#949ba4]">Sync interval (minutes):</span>
                  <input
                    type="number"
                    min={1}
                    value={intervalDrafts[detail.account.id] ?? ''}
                    onChange={(e) =>
                      setIntervalDrafts((prev) => ({ ...prev, [detail.account.id]: e.target.value }))
                    }
                    placeholder={`default (${detail.account.defaultIntervalMin})`}
                    className="w-32 h-7 px-2 rounded bg-[#1e1f22] text-[#dbdee1] outline-none focus:ring-1 focus:ring-[#5865f2]"
                  />
                  <button
                    type="button"
                    onClick={() => saveInterval(detail.account)}
                    className="px-2.5 h-7 rounded bg-[#404249] hover:bg-[#4e5058] text-[#f2f3f5] cursor-pointer"
                  >
                    Save
                  </button>
                </div>
              </div>

              {detail.guilds.length === 0 ? (
                <div className="py-12 text-center text-sm text-[#949ba4]">
                  No servers discovered for this account yet.
                </div>
              ) : (
                <div className="space-y-3">
                  {detail.guilds.map((g) => (
                    <div key={g.guildId} className="rounded-lg bg-[#2b2d31] overflow-hidden">
                      <div className="p-3.5 flex flex-wrap items-center gap-3 min-w-0">
                        {g.isDm ? (
                          <span className="w-10 h-10 rounded-xl bg-[#5865f2] text-white flex items-center justify-center shrink-0">
                            <MessageSquare className="w-5 h-5" />
                          </span>
                        ) : g.iconUrl ? (
                          <img src={g.iconUrl} alt="" className="w-10 h-10 rounded-xl object-cover shrink-0" />
                        ) : (
                          <span className="w-10 h-10 rounded-xl bg-[#383a40] text-white font-bold flex items-center justify-center shrink-0">
                            {initials(g.name)}
                          </span>
                        )}
                        <div className="min-w-0 flex-1">
                          <div className="font-medium text-[#f2f3f5] truncate">{g.name}</div>
                          <div className="text-xs text-[#949ba4]">
                            {g.memberCount.toLocaleString()} {g.isDm ? 'conversations' : 'members'} ·{' '}
                            {g.channels.length} {g.isDm ? 'DMs' : 'channels'}
                          </div>
                        </div>

                        <div className="flex items-center gap-4 shrink-0">
                          {!g.isDm && (
                            <Toggle
                              label="Members"
                              checked={g.members}
                              onChange={async (v) => {
                                await api.patch(
                                  `/api/admin/accounts/${detail.account.id}/guilds/${g.guildId}`,
                                  { members: v }
                                );
                                load();
                              }}
                            />
                          )}
                          <Toggle
                            label="Messages"
                            checked={g.messages}
                            onChange={async (v) => {
                              await api.patch(
                                `/api/admin/accounts/${detail.account.id}/guilds/${g.guildId}`,
                                { messages: v }
                              );
                              load();
                            }}
                          />
                          {g.messages && (
                            <Toggle
                              label="Attachments"
                              checked={g.attachments}
                              onChange={async (v) => {
                                await api.patch(
                                  `/api/admin/accounts/${detail.account.id}/guilds/${g.guildId}`,
                                  { attachments: v }
                                );
                                load();
                              }}
                            />
                          )}
                        </div>
                      </div>

                      {g.messages && g.channels.length > 0 && (
                        <div className="border-t border-white/5 px-4 py-3 space-y-1.5 bg-[#26282c]">
                          <div className="flex items-center justify-between text-xs pb-1">
                            <div className="flex gap-3">
                              <button
                                type="button"
                                onClick={async () => {
                                  await api.patch(
                                    `/api/admin/accounts/${detail.account.id}/guilds/${g.guildId}/channels`,
                                    { enabled: true }
                                  );
                                  load();
                                }}
                                className="text-[#00a8fc] hover:underline cursor-pointer"
                              >
                                Select all
                              </button>
                              <button
                                type="button"
                                onClick={async () => {
                                  await api.patch(
                                    `/api/admin/accounts/${detail.account.id}/guilds/${g.guildId}/channels`,
                                    { enabled: false }
                                  );
                                  load();
                                }}
                                className="text-[#00a8fc] hover:underline cursor-pointer"
                              >
                                Select none
                              </button>
                            </div>
                            <span className="text-[#949ba4]">Star syncs first</span>
                          </div>

                          {g.channels.map((c) => (
                            <div key={c.channelId} className="flex items-center gap-2.5 h-8 text-sm min-w-0">
                              <input
                                type="checkbox"
                                checked={c.enabled}
                                onChange={async (e) => {
                                  await api.patch(
                                    `/api/admin/accounts/${detail.account.id}/channels/${c.channelId}`,
                                    { enabled: e.target.checked }
                                  );
                                  load();
                                }}
                                className="accent-[#5865f2] cursor-pointer"
                              />
                              {g.isDm && c.iconUrl && (
                                <img src={c.iconUrl} alt="" className="w-5 h-5 rounded-full object-cover shrink-0" />
                              )}
                              <span className="truncate flex-1 text-[#dbdee1]">
                                {g.isDm ? c.name : `# ${c.name}`}
                                {c.category && (
                                  <span className="text-xs text-[#80848e] ml-2">{c.category}</span>
                                )}
                              </span>
                              <span className="text-xs text-[#949ba4] tabular-nums shrink-0">
                                {fmtNum(c.messageCount)} msgs
                              </span>
                              <span
                                className="text-xs shrink-0"
                                title={c.sync?.error ?? undefined}
                              >
                                {c.sync?.error ? (
                                  <span className="text-[#f23f43]">error</span>
                                ) : c.sync?.complete ? (
                                  <span className="text-[#23a559]">done</span>
                                ) : c.sync?.oldestId || c.sync?.newestId ? (
                                  <span className="text-[#f0b232]">in progress</span>
                                ) : c.enabled ? (
                                  <span className="text-[#949ba4]">queued</span>
                                ) : null}
                              </span>
                              <button
                                type="button"
                                disabled={!g.attachments}
                                title={
                                  !g.attachments
                                    ? `Attachments are off for all of ${g.isDm ? 'the DMs' : 'this server'}`
                                    : c.attachments
                                      ? 'Attachments are saved: click to leave them out'
                                      : 'Attachments are left out: click to save them'
                                }
                                onClick={async () => {
                                  await api.patch(
                                    `/api/admin/accounts/${detail.account.id}/channels/${c.channelId}`,
                                    { attachments: !c.attachments }
                                  );
                                  load();
                                }}
                                className={`p-1 ${
                                  !g.attachments
                                    ? 'text-[#4e5058] opacity-40 cursor-not-allowed'
                                    : c.attachments
                                      ? 'text-[#949ba4] hover:text-[#dbdee1] cursor-pointer'
                                      : 'text-[#f23f43]/70 hover:text-[#f23f43] cursor-pointer'
                                }`}
                              >
                                <Paperclip className="w-3.5 h-3.5" />
                              </button>
                              <button
                                type="button"
                                title="Sync first"
                                onClick={async () => {
                                  await api.patch(
                                    `/api/admin/accounts/${detail.account.id}/channels/${c.channelId}`,
                                    { priority: !c.priority }
                                  );
                                  load();
                                }}
                                className={`p-1 cursor-pointer ${
                                  c.priority ? 'text-[#f0b232]' : 'text-[#4e5058] hover:text-[#949ba4]'
                                }`}
                              >
                                <Star className="w-3.5 h-3.5 fill-current" />
                              </button>
                            </div>
                          ))}
                        </div>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </>
          )}
        </div>
      </div>
    );
  }

  return (
    <div className="flex-1 min-h-0 overflow-y-auto">
      <header className="h-12 px-6 flex items-center border-b border-[#1e1f22] bg-[#313338] sticky top-0 z-10">
        <h1 className="text-[16px] font-semibold text-[#f2f3f5]">Accounts</h1>
      </header>

      <div className="p-6 max-w-4xl space-y-5">
        {error && <div className="p-3 rounded bg-[#f23f43]/15 text-[#f23f43] text-xs">{error}</div>}

        <div className="space-y-2.5">
          {accounts.map((a) => (
            <div key={a.id} className="rounded-lg bg-[#2b2d31] p-4 space-y-3">
              <div className="flex flex-wrap items-center gap-3 min-w-0">
                <button
                  type="button"
                  onClick={() => onNavigate(`/admin/accounts/${a.id}`)}
                  className="flex items-center gap-3 min-w-0 flex-1 text-left cursor-pointer group"
                >
                  {a.avatarUrl ? (
                    <img src={a.avatarUrl} alt="" className="w-10 h-10 rounded-full object-cover shrink-0" />
                  ) : (
                    <span className="w-10 h-10 rounded-full bg-[#5865f2] text-white font-bold flex items-center justify-center shrink-0">
                      {initials(a.name || a.kind)}
                    </span>
                  )}
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-2 min-w-0">
                      <span className="font-semibold text-[#f2f3f5] group-hover:underline truncate">
                        {a.name || `Pending ${a.kind} #${a.id}`}
                      </span>
                      <span className="px-1.5 py-0.5 text-[10px] font-semibold uppercase rounded bg-[#5865f2] text-white leading-none shrink-0">
                        {a.kind}
                      </span>
                    </div>
                    <div className="text-xs text-[#949ba4] flex items-center gap-1.5 truncate mt-0.5">
                      <span className={`w-2 h-2 rounded-full shrink-0 ${stateDot(a.state)}`} />
                      <span className="capitalize shrink-0">{a.state}</span>
                      {a.activity && <span className="truncate">· {a.activity}</span>}
                      {a.lastSyncAt && <span className="shrink-0">· last sync {fmtDateTime(a.lastSyncAt)}</span>}
                    </div>
                    {a.error && <div className="text-xs text-[#f23f43] truncate mt-0.5">{a.error}</div>}
                  </div>
                  <ChevronRight className="w-4 h-4 text-[#949ba4] shrink-0" />
                </button>
              </div>

              <div className="pt-2 border-t border-white/5 flex flex-wrap items-center justify-between gap-2 text-xs">
                <div className="flex items-center gap-2">
                  <span className="text-[#949ba4]">Interval (min):</span>
                  <input
                    type="number"
                    min={1}
                    value={intervalDrafts[a.id] ?? ''}
                    onChange={(e) => setIntervalDrafts((prev) => ({ ...prev, [a.id]: e.target.value }))}
                    placeholder={`default (${a.defaultIntervalMin})`}
                    className="w-28 h-7 px-2 rounded bg-[#1e1f22] text-[#dbdee1] outline-none focus:ring-1 focus:ring-[#5865f2]"
                  />
                  <button
                    type="button"
                    onClick={() => saveInterval(a)}
                    className="px-2.5 h-7 rounded bg-[#404249] hover:bg-[#4e5058] text-[#f2f3f5] cursor-pointer"
                  >
                    Save
                  </button>
                </div>

                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    onClick={() => syncNow(a.id)}
                    className="inline-flex items-center gap-1 px-2.5 h-7 rounded bg-[#5865f2] hover:bg-[#4752c4] text-white font-medium cursor-pointer"
                  >
                    <RefreshCw className="w-3 h-3" /> Sync now
                  </button>
                  <button
                    type="button"
                    onClick={() => deleteAccount(a.id)}
                    className="px-2.5 h-7 rounded bg-[#f23f43]/15 hover:bg-[#f23f43]/25 text-[#f23f43] font-medium cursor-pointer"
                  >
                    Remove
                  </button>
                </div>
              </div>
            </div>
          ))}

          {accounts.length === 0 && (
            <div className="py-8 text-center text-sm text-[#949ba4]">No accounts configured yet.</div>
          )}
        </div>

        <div className="rounded-lg bg-[#2b2d31] p-4 space-y-3">
          <div className="text-sm font-semibold text-[#f2f3f5]">Add an account</div>
          <div className="flex flex-wrap gap-2">
            <select
              value={kind}
              onChange={(e) => setKind(e.target.value as 'bot' | 'user')}
              className="h-9 px-3 rounded bg-[#1e1f22] text-sm text-[#dbdee1] outline-none focus:ring-1 focus:ring-[#5865f2]"
            >
              <option value="bot">Bot token</option>
              <option value="user">User token</option>
            </select>
            <input
              type="password"
              value={token}
              onChange={(e) => setToken(e.target.value)}
              onKeyDown={(e) => e.key === 'Enter' && addAccount()}
              placeholder={kind === 'bot' ? 'Discord bot token' : 'Discord user token'}
              autoComplete="off"
              className="flex-1 min-w-[200px] h-9 px-3 rounded bg-[#1e1f22] text-sm text-[#dbdee1] outline-none focus:ring-1 focus:ring-[#5865f2]"
            />
            <button
              type="button"
              disabled={!token.trim()}
              onClick={addAccount}
              className="px-4 h-9 rounded bg-[#5865f2] hover:bg-[#4752c4] disabled:opacity-40 text-sm font-medium text-white cursor-pointer"
            >
              Add
            </button>
          </div>
          {kind === 'user' && (
            <p className="text-xs text-[#949ba4]">
              Automating a user account violates Discord&apos;s Terms of Service and can get it banned. Use a
              dedicated account.
            </p>
          )}
        </div>
      </div>
    </div>
  );
}

// snapshots and dce exports run on the server in the background: poll while one is running
function useJobs() {
  const [jobs, setJobs] = useState<Job[]>([]);
  const refresh = useCallback(async () => {
    try {
      const res = await api.get<{ jobs: Job[] }>('/api/admin/jobs');
      setJobs(res.jobs);
    } catch {
      // keep the last known state; the next poll retries
    }
  }, []);
  const running = jobs.some((j) => j.state === 'running');
  useEffect(() => {
    refresh();
    const t = setInterval(refresh, running ? 1000 : 5000);
    return () => clearInterval(t);
  }, [refresh, running]);
  return { jobs, refresh };
}

type JobsProps = { jobs: Job[]; refreshJobs: () => Promise<void> };

const jobLabel = (j: Job) => (j.kind === 'snapshot' ? 'Snapshot' : 'DCE export');

function JobStatus({ job, onDismiss }: { job: Job; onDismiss?: () => void }) {
  return (
    <div className="flex items-center gap-2.5 min-w-0 text-xs">
      {job.state === 'running' ? (
        <div className="w-3.5 h-3.5 border-2 border-[#5865f2] border-t-transparent rounded-full animate-spin shrink-0" />
      ) : (
        <span className={`w-2 h-2 rounded-full shrink-0 ${job.state === 'done' ? 'bg-[#23a559]' : 'bg-[#f23f43]'}`} />
      )}
      <span className="text-[#dbdee1] truncate">
        {jobLabel(job)} of <span className="font-semibold text-[#f2f3f5]">{job.guildName}</span>
        {job.state === 'running' && ' in progress, you can keep using the app'}
        {job.state === 'done' && ` ready (${fmtBytes(job.size)})`}
        {job.state === 'failed' && <span className="text-[#f23f43]"> failed: {job.error}</span>}
      </span>
      {job.state === 'done' && job.filename && (
        <a
          href={`/api/admin/exports/${encodeURIComponent(job.filename)}`}
          className="inline-flex items-center gap-1 text-[#00a8fc] hover:underline shrink-0"
        >
          <Download className="w-3.5 h-3.5" /> Download
        </a>
      )}
      {onDismiss && job.state !== 'running' && (
        <button type="button" onClick={onDismiss} className="ml-auto text-[#949ba4] hover:text-white cursor-pointer">
          <X className="w-3.5 h-3.5" />
        </button>
      )}
    </div>
  );
}

function GuildsSection({ onArchiveChanged, jobs, refreshJobs }: { onArchiveChanged: () => void } & JobsProps) {
  const [guilds, setGuilds] = useState<AdminGuildItem[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [removeTarget, setRemoveTarget] = useState<AdminGuildItem | null>(null);
  const [askForce, setAskForce] = useState(false);
  const [starting, setStarting] = useState(false);
  // jobs are newest first: the latest snapshot of a server tells its state
  const snapshotOf = (id: string) => jobs.find((j) => j.kind === 'snapshot' && j.guildId === id);
  const targetSnapshot = removeTarget ? snapshotOf(removeTarget.id) : undefined;
  const snapshotRunning = targetSnapshot?.state === 'running';

  const load = useCallback(async () => {
    const res = await api.get<{ guilds: AdminGuildItem[] }>('/api/admin/guilds');
    setGuilds(res.guilds);
  }, []);

  useEffect(() => {
    load().catch((e) => setError(String(e.message || e)));
  }, [load]);

  const makeSnapshotBeforeRemove = async () => {
    if (!removeTarget) return;
    setStarting(true);
    setError(null);
    try {
      await api.post('/api/admin/exports/snapshot', { guildId: removeTarget.id });
      await refreshJobs();
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setStarting(false);
    }
  };

  const confirmRemove = async (force = false) => {
    if (!removeTarget) return;
    if (snapshotRunning && !force) {
      setAskForce(true);
      return;
    }
    setBusyId(removeTarget.id);
    setError(null);
    try {
      await api.del(`/api/admin/guilds/${encodeURIComponent(removeTarget.id)}${force ? '?force=true' : ''}`);
      setRemoveTarget(null);
      setAskForce(false);
      await load();
      onArchiveChanged();
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusyId(null);
    }
  };

  return (
    <div className="flex-1 min-h-0 overflow-y-auto">
      <header className="h-12 px-6 flex items-center border-b border-[#1e1f22] bg-[#313338] sticky top-0 z-10">
        <h1 className="text-[16px] font-semibold text-[#f2f3f5]">Archived Servers</h1>
      </header>

      <div className="p-6 max-w-5xl space-y-4">
        {error && <div className="p-3 rounded bg-[#f23f43]/15 text-[#f23f43] text-xs">{error}</div>}

        {guilds === null ? (
          <div className="py-12 flex justify-center">
            <div className="w-6 h-6 border-2 border-[#5865f2] border-t-transparent rounded-full animate-spin" />
          </div>
        ) : guilds.length === 0 ? (
          <div className="py-12 text-center text-sm text-[#949ba4]">No servers in the archive yet.</div>
        ) : (
          <div className="space-y-2.5">
            {guilds.map((g) => (
              <div
                key={g.id}
                className="rounded-lg bg-[#2b2d31] p-4 flex flex-wrap items-center gap-3.5 min-w-0"
              >
                {g.iconUrl ? (
                  <img src={g.iconUrl} alt="" className="w-11 h-11 rounded-xl object-cover shrink-0" />
                ) : (
                  <span className="w-11 h-11 rounded-xl bg-[#5865f2] text-white font-bold flex items-center justify-center shrink-0">
                    {initials(g.name)}
                  </span>
                )}
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-2">
                    <span className="font-semibold text-[#f2f3f5] truncate">{g.name}</span>
                    {g.isDm && (
                      <span className="px-1.5 py-0.5 text-[10px] font-semibold uppercase rounded bg-[#404249] text-[#dbdee1]">
                        DM
                      </span>
                    )}
                  </div>
                  <div className="text-xs text-[#949ba4] mt-0.5 tabular-nums">
                    {fmtNum(g.messageCount)} messages · {g.attachmentCount.toLocaleString()} attachments ·{' '}
                    {fmtBytes(g.blobBytes)} blobs
                  </div>
                  {snapshotOf(g.id)?.state === 'running' && (
                    <div className="mt-1.5">
                      <JobStatus job={snapshotOf(g.id)!} />
                    </div>
                  )}
                </div>
                <button
                  type="button"
                  disabled={busyId === g.id}
                  onClick={() => {
                    setRemoveTarget(g);
                    setAskForce(false);
                    setError(null);
                  }}
                  className="inline-flex items-center gap-1.5 px-3 h-8 rounded bg-[#f23f43]/15 hover:bg-[#f23f43]/25 text-[#f23f43] text-xs font-medium cursor-pointer shrink-0"
                >
                  <Trash2 className="w-3.5 h-3.5" /> Remove
                </button>
              </div>
            ))}
          </div>
        )}
      </div>

      {removeTarget && (
        <div
          className="fixed inset-0 z-50 bg-black/60 flex items-center justify-center p-4"
          onClick={() => setRemoveTarget(null)}
        >
          <div
            onClick={(e) => e.stopPropagation()}
            className="w-full max-w-md rounded-xl bg-[#2b2d31] border border-white/10 shadow-2xl p-5 space-y-4"
          >
            <div className="flex items-center justify-between">
              <h2 className="text-lg font-semibold text-[#f2f3f5]">Remove {removeTarget.name}?</h2>
              <button
                type="button"
                onClick={() => setRemoveTarget(null)}
                className="text-[#949ba4] hover:text-white cursor-pointer"
              >
                <X className="w-5 h-5" />
              </button>
            </div>

            <p className="text-sm text-[#b5bac1]">
              This deletes {removeTarget.messageCount.toLocaleString()} messages, its channels, members, and any
              unshared blobs ({fmtBytes(removeTarget.blobBytes)}). You can save a portable snapshot first.
            </p>

            {targetSnapshot && (
              <div className="p-2.5 rounded bg-[#1e1f22]">
                <JobStatus job={targetSnapshot} />
              </div>
            )}

            {askForce && snapshotRunning && (
              <div className="p-3 rounded bg-[#f0b232]/15 text-[#f0b232] text-xs space-y-2">
                <p>
                  <span className="font-semibold">The snapshot is not finished yet.</span> Removing the server now
                  deletes the data it is still copying, so the snapshot will fail. You can close this window: the
                  snapshot keeps running in the background.
                </p>
                <div className="flex justify-end gap-2">
                  <button
                    type="button"
                    onClick={() => setAskForce(false)}
                    className="px-3 py-1 rounded text-[#dbdee1] hover:bg-[#35373c] cursor-pointer"
                  >
                    Wait for it
                  </button>
                  <button
                    type="button"
                    disabled={busyId === removeTarget.id}
                    onClick={() => confirmRemove(true)}
                    className="px-3 py-1 rounded font-medium bg-[#f23f43] hover:bg-[#d83539] text-white disabled:opacity-40 cursor-pointer"
                  >
                    Remove anyway
                  </button>
                </div>
              </div>
            )}

            <div className="flex flex-wrap items-center justify-between gap-2 pt-2 border-t border-white/10">
              <button
                type="button"
                disabled={starting || snapshotRunning}
                onClick={makeSnapshotBeforeRemove}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded text-sm bg-[#404249] hover:bg-[#4e5058] text-[#f2f3f5] disabled:opacity-40 cursor-pointer"
              >
                <Package className="w-4 h-4" />
                {snapshotRunning ? 'Snapshot in progress' : 'Make snapshot first'}
              </button>
              <div className="flex gap-2">
                <button
                  type="button"
                  onClick={() => setRemoveTarget(null)}
                  className="px-3 py-1.5 rounded text-sm text-[#dbdee1] hover:bg-[#35373c] cursor-pointer"
                >
                  Cancel
                </button>
                <button
                  type="button"
                  disabled={busyId === removeTarget.id || askForce}
                  onClick={() => confirmRemove()}
                  title={snapshotRunning ? 'A snapshot of this server is still being made' : undefined}
                  className={`px-4 py-1.5 rounded text-sm font-medium text-white disabled:opacity-40 cursor-pointer ${
                    snapshotRunning ? 'bg-[#f23f43]/40 hover:bg-[#f23f43]/50' : 'bg-[#f23f43] hover:bg-[#d83539]'
                  }`}
                >
                  {busyId === removeTarget.id ? 'Removing...' : 'Remove'}
                </button>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

function ExportsSection({ jobs, refreshJobs }: JobsProps) {
  const [guilds, setGuilds] = useState<AdminGuildItem[]>([]);
  const [files, setFiles] = useState<ExportFile[] | null>(null);
  const [selectedGuild, setSelectedGuild] = useState('');
  const [starting, setStarting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const runningFor = (kind: Job['kind']) =>
    jobs.some((j) => j.state === 'running' && j.kind === kind && j.guildId === selectedGuild);
  const finished = jobs.filter((j) => j.state !== 'running').length;

  const load = useCallback(async () => {
    const [gRes, eRes] = await Promise.all([
      api.get<{ guilds: AdminGuildItem[] }>('/api/admin/guilds'),
      api.get<{ files: ExportFile[] }>('/api/admin/exports'),
    ]);
    setGuilds(gRes.guilds);
    setFiles(eRes.files);
    if (!selectedGuild && gRes.guilds.length > 0) {
      setSelectedGuild(gRes.guilds[0].id);
    }
  }, [selectedGuild]);

  useEffect(() => {
    load().catch((e) => setError(String(e.message || e)));
  }, [load, finished]); // a job that finished adds a file

  const runExport = async (kind: Job['kind']) => {
    if (!selectedGuild) return;
    setStarting(true);
    setError(null);
    try {
      await api.post(`/api/admin/exports/${kind}`, { guildId: selectedGuild });
      await refreshJobs();
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setStarting(false);
    }
  };

  const deleteExport = async (filename: string) => {
    if (!window.confirm(`Delete ${filename}? This cannot be undone.`)) return;
    setError(null);
    try {
      await api.del(`/api/admin/exports/${encodeURIComponent(filename)}`);
      await load();
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : String(e));
    }
  };

  return (
    <div className="flex-1 min-h-0 overflow-y-auto">
      <header className="h-12 px-6 flex items-center border-b border-[#1e1f22] bg-[#313338] sticky top-0 z-10">
        <h1 className="text-[16px] font-semibold text-[#f2f3f5]">Snapshots & Exports</h1>
      </header>

      <div className="p-6 max-w-4xl space-y-5">
        {error && <div className="p-3 rounded bg-[#f23f43]/15 text-[#f23f43] text-xs">{error}</div>}

        <div className="rounded-lg bg-[#2b2d31] p-4 space-y-3">
          <div className="text-sm font-semibold text-[#f2f3f5]">Create export</div>
          <div className="flex flex-wrap items-center gap-2">
            <select
              value={selectedGuild}
              onChange={(e) => setSelectedGuild(e.target.value)}
              className="flex-1 min-w-[200px] h-9 px-3 rounded bg-[#1e1f22] text-sm text-[#dbdee1] outline-none focus:ring-1 focus:ring-[#5865f2]"
            >
              {guilds.length === 0 && <option value="">No archived servers</option>}
              {guilds.map((g) => (
                <option key={g.id} value={g.id}>
                  {g.name} ({fmtNum(g.messageCount)} msgs)
                </option>
              ))}
            </select>
            <button
              type="button"
              disabled={!selectedGuild || starting || runningFor('snapshot')}
              onClick={() => runExport('snapshot')}
              className="px-4 h-9 rounded bg-[#5865f2] hover:bg-[#4752c4] disabled:opacity-40 text-sm font-medium text-white cursor-pointer"
            >
              Snapshot (.zip)
            </button>
            <button
              type="button"
              disabled={!selectedGuild || starting || runningFor('dce')}
              onClick={() => runExport('dce')}
              className="px-4 h-9 rounded bg-[#404249] hover:bg-[#4e5058] disabled:opacity-40 text-sm font-medium text-[#f2f3f5] cursor-pointer"
            >
              Export DCE (.zip)
            </button>
          </div>
          <p className="text-xs text-[#949ba4]">
            Snapshot creates a portable archicord archive (.zip) with SQLite and blobs. Export DCE writes
            DiscordChatExporter-compatible JSON and media. Both run in the background: you can leave this page.
          </p>
        </div>

        {jobs.length > 0 && (
          <div className="rounded-lg bg-[#2b2d31] p-4 space-y-4">
            <div className="text-sm font-semibold text-[#f2f3f5]">Jobs</div>
            {jobs.slice(0, 8).map((j) => (
              <JobStatus key={j.id} job={j} />
            ))}
          </div>
        )}

        <div className="rounded-lg bg-[#2b2d31] overflow-x-auto">
          <table className="w-full text-left text-sm border-collapse">
            <thead>
              <tr className="border-b border-white/5 text-xs uppercase tracking-wide text-[#949ba4]">
                <th className="py-2.5 px-4">File</th>
                <th className="py-2.5 px-4 whitespace-nowrap">Size</th>
                <th className="py-2.5 px-4 whitespace-nowrap">Created</th>
                <th className="py-2.5 px-4 text-right">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-white/[0.04]">
              {(files ?? []).map((f) => (
                <tr key={f.filename}>
                  <td className="py-2.5 px-4 text-[#f2f3f5] font-mono text-xs truncate max-w-[320px]">
                    {f.filename}
                  </td>
                  <td className="py-2.5 px-4 text-[#dbdee1] tabular-nums whitespace-nowrap">
                    {fmtBytes(f.size)}
                  </td>
                  <td className="py-2.5 px-4 text-[#949ba4] whitespace-nowrap">
                    {f.modifiedAt ? fmtDateTime(f.modifiedAt) : '-'}
                  </td>
                  <td className="py-2.5 px-4 text-right whitespace-nowrap">
                    <div className="inline-flex items-center gap-3">
                      <a
                        href={`/api/admin/exports/${encodeURIComponent(f.filename)}`}
                        className="inline-flex items-center gap-1 text-xs text-[#00a8fc] hover:underline"
                      >
                        <Download className="w-3.5 h-3.5" /> Download
                      </a>
                      <button
                        type="button"
                        onClick={() => deleteExport(f.filename)}
                        className="text-xs text-[#f23f43] hover:underline cursor-pointer"
                      >
                        Delete
                      </button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {files !== null && files.length === 0 && (
            <div className="py-10 text-center text-sm text-[#949ba4]">No export files yet.</div>
          )}
        </div>
      </div>
    </div>
  );
}

function MirrorsSection() {
  const [mirrors, setMirrors] = useState<AdminMirror[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    const res = await api.get<{ mirrors: AdminMirror[] }>('/api/admin/mirrors');
    setMirrors(res.mirrors);
  }, []);

  useEffect(() => {
    load().catch((e) => setError(String(e.message || e)));
  }, [load]);

  const removeMirror = async (id: string) => {
    if (!window.confirm('Delete this mirror? Nothing more is copied; already copied messages stay.')) return;
    setError(null);
    try {
      await api.del(`/api/admin/mirrors/${encodeURIComponent(id)}`);
      await load();
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : String(e));
    }
  };

  return (
    <div className="flex-1 min-h-0 overflow-y-auto">
      <header className="h-12 px-6 flex items-center border-b border-[#1e1f22] bg-[#313338] sticky top-0 z-10">
        <h1 className="text-[16px] font-semibold text-[#f2f3f5]">Channel Mirrors</h1>
      </header>

      <div className="p-6 max-w-5xl space-y-4">
        {error && <div className="p-3 rounded bg-[#f23f43]/15 text-[#f23f43] text-xs">{error}</div>}

        <div className="rounded-lg bg-[#2b2d31] overflow-x-auto">
          <table className="w-full text-left text-sm border-collapse">
            <thead>
              <tr className="border-b border-white/5 text-xs uppercase tracking-wide text-[#949ba4]">
                <th className="py-2.5 px-4">Source</th>
                <th className="py-2.5 px-4">Destination</th>
                <th className="py-2.5 px-4 whitespace-nowrap">Mirrored</th>
                <th className="py-2.5 px-4 whitespace-nowrap">Created</th>
                <th className="py-2.5 px-4 text-right">Action</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-white/[0.04]">
              {(mirrors ?? []).map((mr) => (
                <tr key={mr.id}>
                  <td className="py-2.5 px-4 text-[#f2f3f5]">
                    {mr.sourceGuildName ? `${mr.sourceGuildName} / ` : ''}
                    #{mr.sourceChannelName || mr.sourceChannelId}
                  </td>
                  <td className="py-2.5 px-4 text-[#f2f3f5]">
                    {mr.destGuildName ? `${mr.destGuildName} / ` : ''}
                    #{mr.destChannelName || mr.destChannelId}
                  </td>
                  <td className="py-2.5 px-4 text-[#dbdee1] tabular-nums">
                    {mr.mirroredCount.toLocaleString()}
                  </td>
                  <td className="py-2.5 px-4 text-[#949ba4] whitespace-nowrap">
                    {fmtDateTime(mr.createdAt)}
                  </td>
                  <td className="py-2.5 px-4 text-right">
                    <button
                      type="button"
                      onClick={() => removeMirror(mr.id)}
                      className="text-xs text-[#f23f43] hover:underline cursor-pointer"
                    >
                      Delete
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {mirrors !== null && mirrors.length === 0 && (
            <div className="py-10 text-center text-sm text-[#949ba4]">
              No active channel mirrors. Use /mirror set in Discord to create one.
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

function SettingsSection() {
  const [form, setForm] = useState<AdminSettings | null>(null);
  const [envAdmins, setEnvAdmins] = useState<string[]>([]);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api
      .get<{ settings: AdminSettings; envAdminIds: string[] }>('/api/admin/settings')
      .then((res) => {
        setForm(res.settings);
        setEnvAdmins(res.envAdminIds || []);
      })
      .catch((e) => setError(String(e.message || e)));
  }, []);

  const save = async () => {
    if (!form) return;
    setSaving(true);
    setSaved(false);
    setError(null);
    try {
      const res = await api.patch<{ settings: AdminSettings }>('/api/admin/settings', form);
      setForm(res.settings);
      setSaved(true);
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="flex-1 min-h-0 overflow-y-auto">
      <header className="h-12 px-6 flex items-center border-b border-[#1e1f22] bg-[#313338] sticky top-0 z-10">
        <h1 className="text-[16px] font-semibold text-[#f2f3f5]">Settings</h1>
      </header>

      <div className="p-6 max-w-2xl space-y-4">
        {error && <div className="p-3 rounded bg-[#f23f43]/15 text-[#f23f43] text-xs">{error}</div>}
        {saved && <div className="p-3 rounded bg-[#23a559]/15 text-[#23a559] text-xs">Settings saved.</div>}

        {!form ? (
          <div className="py-12 flex justify-center">
            <div className="w-6 h-6 border-2 border-[#5865f2] border-t-transparent rounded-full animate-spin" />
          </div>
        ) : (
          <div className="rounded-lg bg-[#2b2d31] p-5 space-y-4 text-sm">
            <div>
              <label className="block font-medium text-[#f2f3f5] mb-1">Admin user ids</label>
              <input
                type="text"
                value={form.admin_user_ids || ''}
                placeholder="123456789012345678, ..."
                onChange={(e) => setForm({ ...form, admin_user_ids: e.target.value.replace(/[^\d,\s]/g, '') })}
                className="w-full h-9 px-3 rounded bg-[#1e1f22] text-[#dbdee1] font-mono text-xs outline-none focus:ring-1 focus:ring-[#5865f2]"
              />
              <p className="text-xs text-[#949ba4] mt-1">
                Discord users allowed to use the bot&apos;s commands (/mirror list, /mirror set, /mirror remove), comma
                separated. Nobody can until one is set.
                {envAdmins.length > 0 && <> Also from ARCHICORD_ADMINS: {envAdmins.join(', ')}.</>}
              </p>
            </div>

            <div>
              <label className="block font-medium text-[#f2f3f5] mb-1">
                Max attachment size (bytes)
              </label>
              <div className="flex items-center gap-3">
                <input
                  type="number"
                  min={0}
                  value={form.max_file_size}
                  onChange={(e) => setForm({ ...form, max_file_size: Number(e.target.value) })}
                  className="w-56 h-9 px-3 rounded bg-[#1e1f22] text-[#dbdee1] outline-none focus:ring-1 focus:ring-[#5865f2]"
                />
                <span className="text-xs text-[#949ba4]">{fmtBytes(form.max_file_size || 0)}</span>
              </div>
              <p className="text-xs text-[#949ba4] mt-1">Default: 104857600 (100 MB).</p>
            </div>

            <div>
              <label className="block font-medium text-[#f2f3f5] mb-1">
                Recheck pages per sync
              </label>
              <input
                type="number"
                min={0}
                value={form.recheck_pages}
                onChange={(e) => setForm({ ...form, recheck_pages: Number(e.target.value) })}
                className="w-56 h-9 px-3 rounded bg-[#1e1f22] text-[#dbdee1] outline-none focus:ring-1 focus:ring-[#5865f2]"
              />
              <p className="text-xs text-[#949ba4] mt-1">
                Newest pages re-read on each pass to detect edits and deletions. Default: 1.
              </p>
            </div>

            <div>
              <label className="block font-medium text-[#f2f3f5] mb-1">
                Mirror poll interval (seconds)
              </label>
              <input
                type="number"
                min={1}
                value={form.mirror_interval_s}
                onChange={(e) => setForm({ ...form, mirror_interval_s: Number(e.target.value) })}
                className="w-56 h-9 px-3 rounded bg-[#1e1f22] text-[#dbdee1] outline-none focus:ring-1 focus:ring-[#5865f2]"
              />
              <p className="text-xs text-[#949ba4] mt-1">Default: 60 seconds.</p>
            </div>

            <div>
              <label className="block font-medium text-[#f2f3f5] mb-1">
                Profile fetch delay (seconds)
              </label>
              <input
                type="number"
                min={0}
                value={form.profile_delay_s}
                onChange={(e) => setForm({ ...form, profile_delay_s: Number(e.target.value) })}
                className="w-56 h-9 px-3 rounded bg-[#1e1f22] text-[#dbdee1] outline-none focus:ring-1 focus:ring-[#5865f2]"
              />
              <p className="text-xs text-[#949ba4] mt-1">Default: 3 seconds.</p>
            </div>

            <div>
              <label className="block font-medium text-[#f2f3f5] mb-1">
                Extra delay between history requests (seconds)
              </label>
              <input
                type="number"
                min={0}
                value={form.request_delay_s}
                onChange={(e) => setForm({ ...form, request_delay_s: Number(e.target.value) })}
                className="w-56 h-9 px-3 rounded bg-[#1e1f22] text-[#dbdee1] outline-none focus:ring-1 focus:ring-[#5865f2]"
              />
              <p className="text-xs text-[#949ba4] mt-1">
                Default: 0, like DiscordChatExporter. Discord&apos;s rate limit headers are always respected.
              </p>
            </div>

            <div>
              <label className="block font-medium text-[#f2f3f5] mb-1">Archive report channel id</label>
              <input
                type="text"
                inputMode="numeric"
                value={form.report_channel_id || ""}
                placeholder="off"
                onChange={(e) => setForm({ ...form, report_channel_id: e.target.value.replace(/\D/g, "") })}
                className="w-56 h-9 px-3 rounded bg-[#1e1f22] text-[#dbdee1] outline-none focus:ring-1 focus:ring-[#5865f2]"
              />
              <p className="text-xs text-[#949ba4] mt-1">
                The bot posts growth since the last report (messages, files, disk) every
                {" "}{form.report_interval_h || 24} h. Empty = off.
              </p>
            </div>

            <div className="pt-2 border-t border-white/10">
              <button
                type="button"
                disabled={saving}
                onClick={save}
                className="px-4 h-9 rounded bg-[#5865f2] hover:bg-[#4752c4] disabled:opacity-40 text-sm font-medium text-white cursor-pointer"
              >
                {saving ? 'Saving...' : 'Save Settings'}
              </button>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}

export default function AdminView({ section, accountId, onNavigate, onArchiveChanged }: AdminViewProps) {
  const { jobs, refresh: refreshJobs } = useJobs();
  // running jobs, and ones finished in the last 15 min until dismissed, show above every admin page
  const [dismissed, setDismissed] = useState<string[]>([]);
  const banner = jobs.filter(
    (j) =>
      !dismissed.includes(j.id) &&
      (j.state === 'running' || Date.now() - Date.parse(j.finishedAt ?? '') < 15 * 60_000)
  );
  const navItems: { id: AdminSection; label: string; to: string; icon: React.ReactNode }[] = [
    { id: 'accounts', label: 'Accounts', to: '/admin/accounts', icon: <UserCog className="w-4 h-4 shrink-0" /> },
    { id: 'guilds', label: 'Archived Servers', to: '/admin/guilds', icon: <Server className="w-4 h-4 shrink-0" /> },
    { id: 'exports', label: 'Snapshots & Exports', to: '/admin/exports', icon: <Package className="w-4 h-4 shrink-0" /> },
    { id: 'mirrors', label: 'Mirrors', to: '/admin/mirrors', icon: <Repeat className="w-4 h-4 shrink-0" /> },
    { id: 'settings', label: 'Settings', to: '/admin/settings', icon: <Sliders className="w-4 h-4 shrink-0" /> },
  ];

  return (
    <>
      <aside className="w-60 shrink-0 h-full bg-[#2b2d31] flex flex-col border-r border-[#1e1f22] min-w-0">
        <div className="h-12 shrink-0 px-3 flex items-center gap-2 border-b border-[#1e1f22]">
          <button
            type="button"
            title="Back to Archive"
            onClick={() => onNavigate('/')}
            className="p-1 rounded text-[#949ba4] hover:text-white hover:bg-[#35373c] cursor-pointer shrink-0"
          >
            <Home className="w-4 h-4" />
          </button>
          <span className="font-semibold text-[15px] text-[#f2f3f5] truncate">Admin</span>
        </div>

        <div className="flex-1 min-h-0 overflow-y-auto px-2 py-2 space-y-0.5">
          {navItems.map((item) => (
            <button
              key={item.id}
              type="button"
              onClick={() => onNavigate(item.to)}
              className={`w-full flex items-center gap-2.5 px-2.5 h-9 rounded text-sm cursor-pointer transition ${
                section === item.id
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

      <main className="flex-1 min-w-0 min-h-0 h-full flex flex-col overflow-hidden">
        {section !== 'exports' && banner.length > 0 && (
          <div className="shrink-0 px-6 py-2 bg-[#2b2d31] border-b border-[#1e1f22] space-y-1.5">
            {banner.map((j) => (
              <JobStatus key={j.id} job={j} onDismiss={() => setDismissed([...dismissed, j.id])} />
            ))}
          </div>
        )}
        {section === 'accounts' && <AccountsSection accountId={accountId} onNavigate={onNavigate} />}
        {section === 'guilds' && (
          <GuildsSection onArchiveChanged={onArchiveChanged} jobs={jobs} refreshJobs={refreshJobs} />
        )}
        {section === 'exports' && <ExportsSection jobs={jobs} refreshJobs={refreshJobs} />}
        {section === 'mirrors' && <MirrorsSection />}
        {section === 'settings' && <SettingsSection />}
      </main>
    </>
  );
}
