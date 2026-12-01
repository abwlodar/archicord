import { useEffect, useState } from 'react';
import { Server, Hash, MessageSquare, Users } from 'lucide-react';
import { api, fmtNum, initials } from '../api';
import type { GuildSummary } from '../types';

interface HomeData {
  stats: { guilds: number; channels: number; messages: number; users: number };
  guilds: GuildSummary[];
}

export default function HomeView({ onNavigate }: { onNavigate: (to: string) => void }) {
  const [data, setData] = useState<HomeData | null>(null);

  useEffect(() => {
    api.get<HomeData>('/api/home').then(setData).catch(() => {});
  }, []);

  return (
    <div className="flex-1 min-h-0 overflow-y-auto">
      <div className="h-12 px-6 flex items-center border-b border-[#1e1f22] bg-[#313338] sticky top-0 z-10">
        <h1 className="text-[16px] font-semibold text-[#f2f3f5]">Overview</h1>
      </div>

      <div className="p-6 max-w-6xl space-y-6">
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
          {[
            { label: 'Servers', val: data ? data.stats.guilds.toLocaleString() : '-', icon: Server, color: 'text-[#5865f2]' },
            { label: 'Channels', val: data ? data.stats.channels.toLocaleString() : '-', icon: Hash, color: 'text-[#23a559]' },
            { label: 'Messages', val: data ? fmtNum(data.stats.messages) : '-', icon: MessageSquare, color: 'text-[#f0b232]' },
            { label: 'Users', val: data ? data.stats.users.toLocaleString() : '-', icon: Users, color: 'text-[#eb459e]' },
          ].map((s) => (
            <div key={s.label} className="rounded-lg bg-[#2b2d31] p-4 flex items-center gap-3.5 min-w-0">
              <div className={`p-2.5 rounded-lg bg-[#1e1f22] shrink-0 ${s.color}`}>
                <s.icon className="w-5 h-5" />
              </div>
              <div className="min-w-0">
                <div className="text-xl font-bold text-[#f2f3f5] tabular-nums truncate">{s.val}</div>
                <div className="text-xs text-[#949ba4]">{s.label}</div>
              </div>
            </div>
          ))}
        </div>

        <div>
          <h2 className="text-sm font-semibold uppercase tracking-wide text-[#949ba4] mb-3">
            Archived Servers & DMs
          </h2>
          {!data ? (
            <div className="py-10 flex justify-center">
              <div className="w-6 h-6 border-2 border-[#5865f2] border-t-transparent rounded-full animate-spin" />
            </div>
          ) : data.guilds.length === 0 ? (
            <div className="py-12 text-center text-sm text-[#949ba4]">No servers archived yet.</div>
          ) : (
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3">
              {data.guilds.map((g) => (
                <button
                  key={g.id}
                  type="button"
                  onClick={() => onNavigate(g.isDm ? '/dms' : `/guild/${g.id}`)}
                  className="text-left rounded-lg bg-[#2b2d31] hover:bg-[#35373c] p-4 transition cursor-pointer flex items-center gap-3.5 min-w-0"
                >
                  {g.iconUrl ? (
                    <img src={g.iconUrl} alt={g.name} className="w-12 h-12 rounded-2xl object-cover shrink-0" />
                  ) : (
                    <span className="w-12 h-12 rounded-2xl bg-[#5865f2] text-white font-bold flex items-center justify-center shrink-0">
                      {initials(g.name)}
                    </span>
                  )}
                  <div className="min-w-0 flex-1">
                    <div className="font-semibold text-[#f2f3f5] truncate">{g.name}</div>
                    <div className="text-xs text-[#949ba4] mt-0.5 truncate">
                      {(g.channelCount ?? 0).toLocaleString()} {g.isDm ? 'conversations' : 'channels'} ·{' '}
                      {fmtNum(g.messageCount ?? 0)} messages
                    </div>
                  </div>
                </button>
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
