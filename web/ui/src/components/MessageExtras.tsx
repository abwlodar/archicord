import { Fragment, type ReactNode } from 'react';
import { CornerDownRight, Forward, BarChart3 } from 'lucide-react';
import { fmtDateTime } from '../api';
import type { MessageEmbed, MessageItem } from '../types';

const CUSTOM_EMOJI = /<a?:(\w+):(\d+)>/g;

/** Message text with custom emoji drawn from the archive (or as :name: when not stored). */
export function RichText({ text, emojis }: { text: string; emojis: Record<string, string> }) {
  const parts: ReactNode[] = [];
  let last = 0;
  for (const m of text.matchAll(CUSTOM_EMOJI)) {
    parts.push(text.slice(last, m.index));
    const [, name, id] = m;
    const src = emojis[id];
    parts.push(
      src ? (
        <img
          key={m.index}
          src={src}
          alt={`:${name}:`}
          title={`:${name}:`}
          className="inline-block w-[22px] h-[22px] object-contain align-text-bottom"
        />
      ) : (
        `:${name}:`
      )
    );
    last = (m.index ?? 0) + m[0].length;
  }
  parts.push(text.slice(last));
  return (
    <>
      {parts.map((p, i) => (
        <Fragment key={i}>{p}</Fragment>
      ))}
    </>
  );
}

/** Custom reactions are stored as name:id or a:name:id. */
export function Reaction({ emote, emojis }: { emote: string; emojis: Record<string, string> }) {
  const parts = emote.split(':');
  const id = parts[parts.length - 1];
  if (parts.length < 2 || !/^\d+$/.test(id)) return <span>{emote}</span>;
  const name = parts[parts.length - 2];
  return emojis[id] ? (
    <img src={emojis[id]} alt={`:${name}:`} title={`:${name}:`} className="w-4 h-4 object-contain" />
  ) : (
    <span>:{name}:</span>
  );
}

export function InteractionLine({ interaction }: { interaction: NonNullable<MessageItem['interaction']> }) {
  return (
    <div className="flex items-center gap-1 text-[13px] text-[#949ba4]">
      <CornerDownRight className="w-3.5 h-3.5 shrink-0" />
      <span className="font-medium text-[#dbdee1]">{interaction.userName}</span>
      used
      <span className="text-[#00a8fc]">/{interaction.name ?? 'a command'}</span>
    </div>
  );
}

export function EmbedCard({ em }: { em: MessageEmbed }) {
  if (em.videoUrl) {
    // gif embeds (tenor and the like) are short looping clips without a card
    return (
      <video src={em.videoUrl} autoPlay loop muted playsInline className="max-w-full max-h-[300px] rounded-lg" />
    );
  }
  return (
    <div
      className="rounded bg-[#2b2d31] p-3 border-l-4 space-y-1 text-sm min-w-0"
      style={{ borderLeftColor: em.color || '#4e5058' }}
    >
      {em.authorName && <div className="text-xs font-semibold text-[#f2f3f5]">{em.authorName}</div>}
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
        <div className="text-[#dbdee1] whitespace-pre-wrap break-words text-[13px]">{em.description}</div>
      )}
      {em.fields.length > 0 && (
        <div className="grid grid-cols-3 gap-x-4 gap-y-1.5 pt-1">
          {em.fields.map((f, i) => (
            <div key={i} className={`min-w-0 ${f.inline ? '' : 'col-span-3'}`}>
              <div className="text-xs font-semibold text-[#f2f3f5] break-words">{f.name}</div>
              <div className="text-[13px] text-[#dbdee1] whitespace-pre-wrap break-words">{f.value}</div>
            </div>
          ))}
        </div>
      )}
      {em.imageUrl && (
        <img src={em.imageUrl} alt="" loading="lazy" className="max-w-full max-h-[280px] rounded mt-1.5" />
      )}
      {em.footerText && <div className="text-[11px] text-[#949ba4] pt-1">{em.footerText}</div>}
    </div>
  );
}

export function Embeds({ embeds }: { embeds: MessageEmbed[] }) {
  if (embeds.length === 0) return null;
  return (
    <div className="mt-1.5 space-y-2 max-w-[520px]">
      {embeds.map((em) => (
        <EmbedCard key={em.id} em={em} />
      ))}
    </div>
  );
}

export function Forwarded({ m }: { m: MessageItem }) {
  if (!m.forwarded) return null;
  return (
    <div className="mt-1 pl-3 border-l-2 border-[#4e5058] max-w-[820px] space-y-1">
      <div className="flex items-center gap-1 text-xs italic text-[#949ba4]">
        <Forward className="w-3.5 h-3.5" /> Forwarded
      </div>
      {m.forwarded.content && (
        <div className="text-[16px] leading-[22px] text-[#dbdee1] whitespace-pre-wrap break-words">
          <RichText text={m.forwarded.content} emojis={m.emojis} />
        </div>
      )}
      <Embeds embeds={m.forwarded.embeds} />
      {m.forwarded.timestamp && (
        <div className="text-[11px] text-[#949ba4]">{fmtDateTime(m.forwarded.timestamp)}</div>
      )}
    </div>
  );
}

export function Stickers({ m }: { m: MessageItem }) {
  if (m.stickers.length === 0) return null;
  return (
    <div className="mt-1.5 flex flex-wrap gap-2">
      {m.stickers.map((s) =>
        s.url ? (
          <img key={s.id} src={s.url} alt={s.name} title={s.name} className="w-40 h-40 object-contain" />
        ) : (
          <span key={s.id} className="px-2 py-1 rounded bg-[#2b2d31] text-xs text-[#949ba4]">
            sticker: {s.name}
          </span>
        )
      )}
    </div>
  );
}

export function Poll({ m }: { m: MessageItem }) {
  const p = m.poll;
  if (!p) return null;
  return (
    <div className="mt-1.5 max-w-[440px] rounded-lg bg-[#2b2d31] border border-white/5 p-3 space-y-2">
      <div className="flex items-start gap-2 font-semibold text-[#f2f3f5]">
        <BarChart3 className="w-4 h-4 mt-0.5 shrink-0 text-[#949ba4]" />
        <span className="break-words">{p.question}</span>
      </div>
      {p.answers.map((a, i) => {
        const pct = p.total ? Math.round((a.count / p.total) * 100) : 0;
        return (
          <div key={i} className="relative rounded bg-[#1e1f22] overflow-hidden">
            <div className="absolute inset-y-0 left-0 bg-[#5865f2]/30" style={{ width: `${pct}%` }} />
            <div className="relative flex justify-between gap-3 px-3 py-1.5 text-sm text-[#dbdee1]">
              <span className="break-words min-w-0">
                {a.emoji && <span className="mr-1">{a.emoji}</span>}
                {a.text}
              </span>
              <span className="shrink-0 tabular-nums text-[#949ba4]">
                {a.count} · {pct}%
              </span>
            </div>
          </div>
        );
      })}
      <div className="text-xs text-[#949ba4]">
        {p.total} {p.total === 1 ? 'vote' : 'votes'}
        {p.finalized ? ' · final results' : p.expiry ? ` · ends ${fmtDateTime(p.expiry)}` : ''}
      </div>
    </div>
  );
}
