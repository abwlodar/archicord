import { useEffect, useState } from 'react';
import { api, fmtDate, initials } from '../api';

interface DmGroup {
  guildId: string;
  account: string;
  conversations: {
    id: string;
    guildId: string;
    name: string;
    type: number;
    iconUrl: string | null;
    messageCount: number;
    lastMessageAt: string | null;
  }[];
}

export default function DirectMessagesView({
  readonly,
  onNavigate,
}: {
  readonly: boolean;
  onNavigate: (to: string) => void;
}) {
  const [groups, setGroups] = useState<DmGroup[] | null>(null);

  useEffect(() => {
    api
      .get<{ groups: DmGroup[] }>('/api/dms')
      .then((d) => setGroups(d.groups))
      .catch(() => setGroups([]));
  }, []);

  return (
    <div className="flex-1 min-h-0 overflow-y-auto">
      <header className="h-12 px-6 flex items-center border-b border-[#1e1f22] bg-[#313338] sticky top-0 z-10">
        <h1 className="text-[16px] font-semibold text-[#f2f3f5]">Direct Messages</h1>
      </header>

      <div className="p-6 max-w-3xl space-y-6">
        {groups === null ? (
          <div className="py-12 flex justify-center">
            <div className="w-6 h-6 border-2 border-[#5865f2] border-t-transparent rounded-full animate-spin" />
          </div>
        ) : groups.length === 0 ? (
          <div className="py-16 text-center text-sm text-[#949ba4]">
            {readonly
              ? 'No direct messages in this archive.'
              : 'No direct messages archived yet. Enable them for an account in Admin.'}
          </div>
        ) : (
          groups.map((g) => (
            <div key={g.guildId} className="space-y-1.5">
              {groups.length > 1 && (
                <div className="text-xs font-semibold uppercase tracking-wide text-[#949ba4] px-2">
                  {g.account}
                </div>
              )}
              <div className="space-y-1">
                {g.conversations.map((dm) => (
                  <button
                    key={dm.id}
                    type="button"
                    onClick={() => onNavigate(`/guild/${dm.guildId}/channel/${dm.id}`)}
                    className="w-full flex items-center gap-3 px-3 py-2.5 rounded-lg bg-[#2b2d31] hover:bg-[#35373c] transition cursor-pointer text-left min-w-0"
                  >
                    {dm.iconUrl ? (
                      <img src={dm.iconUrl} alt="" className="w-10 h-10 rounded-full object-cover shrink-0" />
                    ) : (
                      <span className="w-10 h-10 rounded-full bg-[#5865f2] text-white text-sm font-bold flex items-center justify-center shrink-0">
                        {initials(dm.name)}
                      </span>
                    )}
                    <div className="min-w-0 flex-1">
                      <div className="font-medium text-[#f2f3f5] truncate">{dm.name}</div>
                      <div className="text-xs text-[#949ba4]">{dm.messageCount.toLocaleString()} messages</div>
                    </div>
                    <div className="text-xs text-[#949ba4] shrink-0">{fmtDate(dm.lastMessageAt)}</div>
                  </button>
                ))}
              </div>
            </div>
          ))
        )}
      </div>
    </div>
  );
}
