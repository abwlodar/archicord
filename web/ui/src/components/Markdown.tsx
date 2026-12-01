import { useState, type ReactNode } from 'react';
import type { MessageMentions } from '../types';

/**
 * Discord's flavour of markdown, enough to read an archive like the client shows it:
 * code blocks, quotes (> and >>>), headings (#, ##, ###), small text (-#), lists, and inline
 * bold, italics, underline, strikethrough, spoilers, code, links, mentions, custom emoji and
 * timestamps. Nothing here produces html from the text: everything is a react element.
 */
export interface MarkdownContext {
  emojis: Record<string, string>;
  mentions?: MessageMentions;
}

const NO_MENTIONS: MessageMentions = { users: {}, roles: {}, channels: {} };

export default function Markdown({ text, ctx, inlineOnly = false }: { text: string; ctx: MarkdownContext; inlineOnly?: boolean }) {
  return <>{inlineOnly ? inline(text, ctx) : blocks(text, ctx)}</>;
}

// ------------------------------------------------------------------ blocks

function blocks(text: string, ctx: MarkdownContext): ReactNode[] {
  const out: ReactNode[] = [];
  // fenced code first: nothing inside is markdown
  const parts = text.split(/(```[\s\S]*?```)/g);
  parts.forEach((part, pi) => {
    if (part.startsWith('```') && part.endsWith('```') && part.length >= 6) {
      const body = part.slice(3, -3);
      const nl = body.indexOf('\n');
      const firstLine = nl === -1 ? '' : body.slice(0, nl);
      // ```py\ncode``` names a language on its first line; drop it, keep the code
      const code = /^[\w+#-]{1,20}$/.test(firstLine.trim()) ? body.slice(nl + 1) : body.replace(/^\n/, '');
      out.push(
        <pre
          key={`c${pi}`}
          className="my-1 p-2 rounded bg-[#2b2d31] border border-[#1e1f22] text-[13px] leading-[18px] font-mono whitespace-pre-wrap break-words text-[#dbdee1]"
        >
          {code.replace(/\n$/, '')}
        </pre>
      );
      return;
    }
    // the line break next to a code block belongs to the block, not to the text
    let rest = part;
    if (pi > 0) rest = rest.replace(/^\n/, '');
    if (pi < parts.length - 1) rest = rest.replace(/\n$/, '');
    out.push(...lines(rest, ctx, `p${pi}`));
  });
  return out;
}

function lines(text: string, ctx: MarkdownContext, key: string): ReactNode[] {
  const out: ReactNode[] = [];
  const rows = text.split('\n');
  let quote: string[] = [];
  let plain: string[] = [];

  const flushPlain = () => {
    if (plain.length === 0) return;
    const body = plain.join('\n');
    plain = [];
    if (body) out.push(<span key={`${key}t${out.length}`}>{inline(body, ctx)}</span>);
  };
  const flushQuote = () => {
    if (quote.length === 0) return;
    out.push(
      <div key={`${key}q${out.length}`} className="flex gap-2 my-0.5">
        <div className="w-1 shrink-0 rounded bg-[#4e5058]" />
        <div className="min-w-0">{lines(quote.join('\n'), ctx, `${key}q${out.length}`)}</div>
      </div>
    );
    quote = [];
  };

  for (let i = 0; i < rows.length; i++) {
    const row = rows[i];
    if (row.startsWith('>>> ')) {
      // everything to the end is quoted
      flushPlain();
      quote.push(row.slice(4), ...rows.slice(i + 1));
      break;
    }
    if (row.startsWith('> ') || row === '>') {
      flushPlain();
      quote.push(row.slice(2));
      continue;
    }
    flushQuote();
    const heading = /^(#{1,3}) (.+)$/.exec(row);
    const small = /^-# (.+)$/.exec(row);
    const item = /^(\s*)([-*]|\d+\.) (.+)$/.exec(row);
    if (heading) {
      flushPlain();
      const size = ['text-[24px]', 'text-[20px]', 'text-[16px]'][heading[1].length - 1];
      out.push(
        <div key={`${key}h${i}`} className={`${size} font-bold leading-snug text-[#f2f3f5] my-1`}>
          {inline(heading[2], ctx)}
        </div>
      );
    } else if (small) {
      flushPlain();
      out.push(
        <div key={`${key}s${i}`} className="text-[12px] text-[#949ba4]">
          {inline(small[1], ctx)}
        </div>
      );
    } else if (item) {
      flushPlain();
      out.push(
        <div key={`${key}l${i}`} className="flex gap-2" style={{ paddingLeft: `${Math.min(item[1].length, 8) * 8 + 4}px` }}>
          <span className="text-[#949ba4] shrink-0">{/\d/.test(item[2]) ? item[2] : '•'}</span>
          <span className="min-w-0">{inline(item[3], ctx)}</span>
        </div>
      );
    } else {
      plain.push(row);
    }
  }
  flushPlain();
  flushQuote();
  return out;
}

// ------------------------------------------------------------------ inline

// earliest match wins; among those starting at the same place, the first rule listed
const RULES: { name: string; re: RegExp }[] = [
  { name: 'code', re: /``([^`][\s\S]*?)``|`([^`\n]+)`/ },
  { name: 'spoiler', re: /\|\|([\s\S]+?)\|\|/ },
  { name: 'bold', re: /\*\*([\s\S]+?)\*\*(?!\*)/ },
  { name: 'underline', re: /__([\s\S]+?)__(?!_)/ },
  { name: 'italic', re: /\*(?![\s*])([\s\S]*?[^\s*])\*|\b_([^_\n]+)_\b/ },
  { name: 'strike', re: /~~([\s\S]+?)~~/ },
  { name: 'link', re: /\[([^\]\n]+)\]\(<?(https?:\/\/[^\s)>]+)>?\)/ },
  { name: 'url', re: /<?(https?:\/\/[^\s<>]*[^\s<>.,:;"')\]!?])>?/ },
  { name: 'user', re: /<@!?(\d+)>/ },
  { name: 'role', re: /<@&(\d+)>/ },
  { name: 'channel', re: /<#(\d+)>/ },
  { name: 'emoji', re: /<a?:(\w+):(\d+)>/ },
  { name: 'time', re: /<t:(-?\d{1,13})(?::([tTdDfFR]))?>/ },
  { name: 'everyone', re: /@(everyone|here)\b/ },
];

const MENTION = 'px-0.5 rounded bg-[#5865f2]/30 text-[#c9cdfb] font-medium';

function inline(text: string, ctx: MarkdownContext): ReactNode[] {
  const out: ReactNode[] = [];
  let rest = text;
  let k = 0;
  while (rest) {
    let best: { name: string; m: RegExpExecArray } | null = null;
    for (const rule of RULES) {
      const m = rule.re.exec(rest);
      if (m && (best === null || m.index < best.m.index)) best = { name: rule.name, m };
    }
    if (!best) {
      out.push(rest);
      break;
    }
    const { name, m } = best;
    if (m.index > 0) out.push(rest.slice(0, m.index));
    out.push(<Inline key={k++} name={name} m={m} ctx={ctx} />);
    rest = rest.slice(m.index + m[0].length);
  }
  return out;
}

function Inline({ name, m, ctx }: { name: string; m: RegExpExecArray; ctx: MarkdownContext }) {
  const mentions = ctx.mentions ?? NO_MENTIONS;
  switch (name) {
    case 'code':
      return (
        <code className="px-1 py-px rounded bg-[#2b2d31] border border-[#1e1f22] text-[13px] font-mono">
          {m[1] ?? m[2]}
        </code>
      );
    case 'spoiler':
      return <Spoiler>{inline(m[1], ctx)}</Spoiler>;
    case 'bold':
      return <strong className="font-semibold">{inline(m[1], ctx)}</strong>;
    case 'underline':
      return <u>{inline(m[1], ctx)}</u>;
    case 'italic':
      return <em>{inline(m[1] ?? m[2], ctx)}</em>;
    case 'strike':
      return <s>{inline(m[1], ctx)}</s>;
    case 'link':
      return (
        <a href={m[2]} target="_blank" rel="noreferrer" title={m[2]} className="text-[#00a8fc] hover:underline">
          {inline(m[1], ctx)}
        </a>
      );
    case 'url':
      return (
        <a href={m[1]} target="_blank" rel="noreferrer" className="text-[#00a8fc] hover:underline break-all">
          {m[1]}
        </a>
      );
    case 'user':
      return <span className={MENTION}>@{mentions.users[m[1]] ?? 'unknown-user'}</span>;
    case 'role': {
      const role = mentions.roles[m[1]];
      return (
        <span
          className="px-0.5 rounded font-medium"
          style={{
            color: role?.color ?? '#c9cdfb',
            backgroundColor: `${role?.color ?? '#5865f2'}33`,
          }}
        >
          @{role?.name ?? 'unknown-role'}
        </span>
      );
    }
    case 'channel':
      return <span className={MENTION}>#{mentions.channels[m[1]] ?? 'unknown-channel'}</span>;
    case 'emoji': {
      const src = ctx.emojis[m[2]];
      return src ? (
        <img
          src={src}
          alt={`:${m[1]}:`}
          title={`:${m[1]}:`}
          className="inline-block w-[22px] h-[22px] object-contain align-text-bottom"
        />
      ) : (
        <>:{m[1]}:</>
      );
    }
    case 'time':
      return <Timestamp seconds={Number(m[1])} style={m[2] ?? 'f'} />;
    case 'everyone':
      return <span className={MENTION}>@{m[1]}</span>;
    default:
      return <>{m[0]}</>;
  }
}

function Spoiler({ children }: { children: ReactNode }) {
  const [shown, setShown] = useState(false);
  return (
    <span
      onClick={() => setShown(true)}
      title={shown ? undefined : 'Spoiler: click to show'}
      className={`rounded px-0.5 ${shown ? 'bg-[#ffffff1a]' : 'bg-[#1e1f22] text-transparent cursor-pointer select-none'}`}
    >
      <span className={shown ? '' : 'invisible'}>{children}</span>
    </span>
  );
}

function Timestamp({ seconds, style }: { seconds: number; style: string }) {
  const d = new Date(seconds * 1000);
  if (Number.isNaN(d.getTime())) return <>{`<t:${seconds}>`}</>;
  const opts: Record<string, Intl.DateTimeFormatOptions> = {
    t: { hour: 'numeric', minute: '2-digit' },
    T: { hour: 'numeric', minute: '2-digit', second: '2-digit' },
    d: { day: 'numeric', month: 'numeric', year: 'numeric' },
    D: { day: 'numeric', month: 'long', year: 'numeric' },
    f: { day: 'numeric', month: 'long', year: 'numeric', hour: 'numeric', minute: '2-digit' },
    F: { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric', hour: 'numeric', minute: '2-digit' },
  };
  const label = style === 'R' ? relative(d) : d.toLocaleString(undefined, opts[style] ?? opts.f);
  return (
    <span className="px-0.5 rounded bg-[#ffffff14]" title={d.toLocaleString()}>
      {label}
    </span>
  );
}

function relative(d: Date): string {
  const diff = (d.getTime() - Date.now()) / 1000;
  const units: [Intl.RelativeTimeFormatUnit, number][] = [
    ['year', 31536000],
    ['month', 2592000],
    ['day', 86400],
    ['hour', 3600],
    ['minute', 60],
  ];
  const rtf = new Intl.RelativeTimeFormat(undefined, { numeric: 'auto' });
  for (const [unit, secs] of units) {
    if (Math.abs(diff) >= secs) return rtf.format(Math.round(diff / secs), unit);
  }
  return rtf.format(Math.round(diff), 'second');
}
