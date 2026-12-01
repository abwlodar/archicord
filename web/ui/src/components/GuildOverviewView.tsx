import { Hash, Users, MessageSquare, Shield } from 'lucide-react';
import { fmtDate, fmtNum, initials } from '../api';
import type { GuildDetail } from '../types';

export default function GuildOverviewView({
  guild,
  onNavigate,
}: {
  guild: GuildDetail;
  onNavigate: (to: string) => void;
}) {
  const textChannels = guild.channels.filter((c) => c.type === 0 || c.type === 5);

  return (
    <div className="flex-1 min-h-0 overflow-y-auto">
      <div className="h-12 px-6 flex items-center border-b border-[#1e1f22] bg-[#313338] sticky top-0 z-10">
        <span className="font-semibold text-[#f2f3f5] truncate">{guild.name} - Overview</span>
      </div>

      <div className="p-6 max-w-5xl space-y-6">
        <div className="flex items-center gap-4 min-w-0">
          {guild.iconUrl ? (
            <img src={guild.iconUrl} alt={guild.name} className="w-16 h-16 rounded-2xl object-cover shrink-0" />
          ) : (
            <span className="w-16 h-16 rounded-2xl bg-[#5865f2] text-white text-xl font-bold flex items-center justify-center shrink-0">
              {initials(guild.name)}
            </span>
          )}
          <div className="min-w-0">
            <h1 className="text-2xl font-bold text-[#f2f3f5] truncate">{guild.name}</h1>
            {guild.description && <p className="text-sm text-[#949ba4] mt-0.5 break-words">{guild.description}</p>}
            <div className="text-xs text-[#949ba4] mt-1">
              Created {fmtDate(guild.createdAt)} · Last synced {fmtDate(guild.lastSyncedAt)}
            </div>
          </div>
        </div>

        <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
          {[
            { label: 'Channels', val: guild.channels.filter((c) => c.type !== 4).length.toLocaleString(), icon: Hash },
            { label: 'Members', val: guild.memberCount.toLocaleString(), icon: Users },
            { label: 'Messages', val: fmtNum(guild.messageCount), icon: MessageSquare },
            { label: 'Roles', val: guild.roles.length.toLocaleString(), icon: Shield },
          ].map((s) => (
            <div key={s.label} className="rounded-lg bg-[#2b2d31] p-4 flex items-center gap-3 min-w-0">
              <s.icon className="w-5 h-5 text-[#5865f2] shrink-0" />
              <div className="min-w-0">
                <div className="text-lg font-bold text-[#f2f3f5] tabular-nums truncate">{s.val}</div>
                <div className="text-xs text-[#949ba4]">{s.label}</div>
              </div>
            </div>
          ))}
        </div>

        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          <div className="rounded-lg bg-[#2b2d31] p-4 min-w-0">
            <div className="text-sm font-semibold text-[#f2f3f5] mb-3">Channels</div>
            <div className="space-y-1">
              {textChannels.slice(0, 10).map((c) => (
                <button
                  key={c.id}
                  type="button"
                  onClick={() => onNavigate(`/guild/${guild.id}/channel/${c.id}`)}
                  className="w-full flex items-center gap-2 px-2 py-1.5 rounded text-sm text-[#dbdee1] hover:bg-[#35373c] cursor-pointer min-w-0"
                >
                  <Hash className="w-4 h-4 text-[#80848e] shrink-0" />
                  <span className="truncate">{c.name}</span>
                </button>
              ))}
              {textChannels.length === 0 && <div className="text-sm text-[#949ba4]">No text channels.</div>}
            </div>
          </div>

          <div className="rounded-lg bg-[#2b2d31] p-4 min-w-0">
            <div className="flex items-center justify-between mb-3">
              <span className="text-sm font-semibold text-[#f2f3f5]">Roles ({guild.roles.length})</span>
              <button
                type="button"
                onClick={() => onNavigate(`/guild/${guild.id}/members`)}
                className="text-xs text-[#00a8fc] hover:underline cursor-pointer"
              >
                View Members
              </button>
            </div>
            <div className="flex flex-wrap gap-1.5">
              {guild.roles.slice(0, 24).map((r) => (
                <span
                  key={r.id}
                  className="inline-flex items-center gap-1.5 px-2 py-0.5 rounded bg-[#1e1f22] text-xs text-[#dbdee1]"
                >
                  <span className="w-2 h-2 rounded-full shrink-0" style={{ backgroundColor: r.color || '#80848e' }} />
                  <span className="truncate max-w-[160px]">{r.name}</span>
                </span>
              ))}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
