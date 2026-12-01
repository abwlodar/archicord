import { MessageSquare, Users, Settings } from 'lucide-react';
import type { BootstrapData } from '../types';
import { initials } from '../api';

interface RailProps {
  data: BootstrapData | null;
  path: string;
  activeGuildId: string | null;
  isDmActive: boolean;
  onNavigate: (to: string) => void;
}

export default function Rail({ data, path, activeGuildId, isDmActive, onNavigate }: RailProps) {
  const hasDms = (data?.dmGuilds.length ?? 0) > 0;
  const readonly = data?.readonly ?? false;

  const iconCls = (active: boolean) =>
    `relative flex items-center justify-center w-12 h-12 shrink-0 transition-all duration-150 cursor-pointer select-none ${
      active
        ? 'rounded-2xl bg-[#5865f2] text-white'
        : 'rounded-[24px] hover:rounded-2xl bg-[#313338] hover:bg-[#5865f2] text-[#dbdee1] hover:text-white'
    }`;

  return (
    <nav className="w-[72px] shrink-0 h-full bg-[#1e1f22] flex flex-col items-center py-3 gap-2 overflow-y-auto">
      {hasDms && (
        <button
          type="button"
          title="Direct Messages"
          onClick={() => onNavigate('/dms')}
          className={iconCls(isDmActive)}
        >
          <MessageSquare className="w-5 h-5" />
        </button>
      )}

      <button
        type="button"
        title="Users (Contacts)"
        onClick={() => onNavigate('/users')}
        className={iconCls(path === '/users')}
      >
        <Users className="w-5 h-5" />
      </button>

      <div className="w-8 h-[2px] bg-[#35363c] rounded-full my-0.5 shrink-0" />

      {(data?.guilds ?? []).map((g) => {
        const active = activeGuildId === g.id && !isDmActive;
        return (
          <button
            key={g.id}
            type="button"
            title={g.name}
            onClick={() => onNavigate(`/guild/${g.id}`)}
            className={`${iconCls(active)} overflow-hidden`}
          >
            {g.iconUrl ? (
              <img src={g.iconUrl} alt={g.name} className="w-full h-full object-cover" />
            ) : (
              <span className="text-sm font-semibold">{initials(g.name)}</span>
            )}
          </button>
        );
      })}

      {!readonly && (
        <>
          <div className="w-8 h-[2px] bg-[#35363c] rounded-full my-0.5 shrink-0" />
          <button
            type="button"
            title="Admin"
            onClick={() => onNavigate('/admin')}
            className={iconCls(path.startsWith('/admin'))}
          >
            <Settings className={`w-5 h-5 ${data?.hasSyncing ? 'animate-spin' : ''}`} />
          </button>
        </>
      )}
    </nav>
  );
}
