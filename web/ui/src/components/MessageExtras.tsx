import { CornerDownRight, Download, Forward, BarChart3 } from 'lucide-react';
import { fmtDateTime } from '../api';
import type { MessageEmbed, MessageItem } from '../types';
import Markdown, { type MarkdownContext } from './Markdown';

/** Message text as discord shows it: markdown, mentions, custom emoji from the archive. */
export function RichText({ text, m, inlineOnly = false }: { text: string; m: MessageItem; inlineOnly?: boolean }) {
  return <Markdown text={text} ctx={{ emojis: m.emojis, mentions: m.mentions }} inlineOnly={inlineOnly} />;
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

export function EmbedCard({ em, ctx }: { em: MessageEmbed; ctx: MarkdownContext }) {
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
        <div className="text-[#dbdee1] whitespace-pre-wrap break-words text-[13px]">
          <Markdown text={em.description} ctx={ctx} />
        </div>
      )}
      {em.fields.length > 0 && (
        <div className="grid grid-cols-3 gap-x-4 gap-y-1.5 pt-1">
          {em.fields.map((f, i) => (
            <div key={i} className={`min-w-0 ${f.inline ? '' : 'col-span-3'}`}>
              <div className="text-xs font-semibold text-[#f2f3f5] break-words">{f.name}</div>
              <div className="text-[13px] text-[#dbdee1] whitespace-pre-wrap break-words">
                <Markdown text={f.value} ctx={ctx} />
              </div>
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

export function Embeds({ embeds, m }: { embeds: MessageEmbed[]; m: MessageItem }) {
  if (embeds.length === 0) return null;
  return (
    <div className="mt-1.5 space-y-2 max-w-[520px]">
      {embeds.map((em) => (
        <EmbedCard key={em.id} em={em} ctx={{ emojis: m.emojis, mentions: m.mentions }} />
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
          <RichText text={m.forwarded.content} m={m} />
        </div>
      )}
      <Embeds embeds={m.forwarded.embeds} m={m} />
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

/** Over a picture or clip: always visible on touch screens, on hover elsewhere. */
export function DownloadButton({ url, filename }: { url: string; filename: string }) {
  return (
    <a
      href={url}
      download={filename}
      title={`Download ${filename}`}
      aria-label={`Download ${filename}`}
      className="absolute top-1.5 right-1.5 p-1.5 rounded-md bg-black/60 text-white/90 hover:text-white hover:bg-black/80 sm:opacity-0 sm:group-hover:opacity-100 focus:opacity-100 transition-opacity"
    >
      <Download className="w-4 h-4" />
    </a>
  );
}
