import { Fragment, type ReactNode } from "react";
import type { Source } from "../api";

/**
 * Minimal, safe text renderer: clickable URLs, [n] citations linked to their source,
 * "# / ##" headings and "- " bullets. No HTML is ever injected.
 */
export default function RichText({ text, sources = [] }: { text: string; sources?: Source[] }) {
  const byN = new Map(sources.map((s) => [s.n, s]));
  return (
    <div className="rich">
      {text.split("\n").map((line, i) => {
        if (line.startsWith("## ")) return <h4 key={i}>{inline(line.slice(3), byN)}</h4>;
        if (line.startsWith("# ")) return <h3 key={i}>{inline(line.slice(2), byN)}</h3>;
        if (/^\s*[-*•] /.test(line))
          return <div key={i} className="bullet">• {inline(line.replace(/^\s*[-*•] /, ""), byN)}</div>;
        if (!line.trim()) return <div key={i} className="gap" />;
        return <div key={i}>{inline(line, byN)}</div>;
      })}
    </div>
  );
}

const TOKEN = /(https?:\/\/[^\s)\]]+|\[\d+\]|\*\*[^*]+\*\*)/g;

function inline(line: string, byN: Map<number, Source>): ReactNode[] {
  return line.split(TOKEN).map((part, i) => {
    if (/^https?:\/\//.test(part))
      return <a key={i} href={part} target="_blank" rel="noopener noreferrer">{shorten(part)}</a>;
    const cite = part.match(/^\[(\d+)\]$/);
    if (cite) {
      const s = byN.get(Number(cite[1]));
      return s ? (
        <a key={i} className="cite" href={s.url} target="_blank" rel="noopener noreferrer" title={s.title}>
          {part}
        </a>
      ) : (
        <span key={i} className="cite">{part}</span>
      );
    }
    if (part.startsWith("**") && part.endsWith("**")) return <b key={i}>{part.slice(2, -2)}</b>;
    return <Fragment key={i}>{part}</Fragment>;
  });
}

function shorten(url: string): string {
  try {
    const u = new URL(url);
    const path = u.pathname.length > 30 ? u.pathname.slice(0, 30) + "…" : u.pathname;
    return u.hostname.replace(/^www\./, "") + (path === "/" ? "" : path);
  } catch {
    return url;
  }
}

/** Parse "[n] Title — url" lines (as written by the research tool) into sources. */
export function sourcesFromText(text: string): Source[] {
  const out: Source[] = [];
  for (const m of text.matchAll(/^\[(\d+)\] (.+?) — (https?:\/\/\S+)$/gm))
    out.push({ n: Number(m[1]), title: m[2], url: m[3], date: "" });
  return out;
}
