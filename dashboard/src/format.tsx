import type { ReactNode } from "react";
import type { RunDetail, Step } from "./api";

/** Nova adds <thinking>…</thinking>; never show it to people. */
export function cleanText(text?: string | null): string {
  return (text ?? "").replace(/<thinking>[\s\S]*?<\/thinking>/g, "").trim();
}

export function shortId(runId: string): string {
  return runId.slice(-6);
}

export function when(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString("en-IN", {
    timeZone: "Asia/Kolkata",
    day: "numeric",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

export function oneLine(text?: string | null, max = 140): string {
  const t = cleanText(text).replace(/\*\*/g, "").replace(/\s+/g, " ");
  return t.length > max ? `${t.slice(0, max - 1)}…` : t;
}

/** Tiny, safe markdown: **bold**, bullet lines and paragraphs. No HTML is ever injected. */
export function Markdown({ text }: { text?: string | null }) {
  const lines = cleanText(text).split(/\r?\n/);
  const out: ReactNode[] = [];
  let bullets: string[] = [];
  const flush = () => {
    if (bullets.length) {
      out.push(
        <ul key={`ul-${out.length}`}>
          {bullets.map((b, i) => (
            <li key={i}>{inline(b)}</li>
          ))}
        </ul>,
      );
      bullets = [];
    }
  };
  lines.forEach((raw) => {
    const line = raw.trim();
    const bullet = line.match(/^(?:[-*•])\s+(.*)$/);
    if (bullet) {
      bullets.push(bullet[1]);
      return;
    }
    flush();
    if (line) out.push(<p key={`p-${out.length}`}>{inline(line)}</p>);
  });
  flush();
  return <div className="md">{out}</div>;
}

function inline(text: string): ReactNode[] {
  return text.split(/(\*\*[^*]+\*\*)/g).map((part, i) =>
    part.startsWith("**") && part.endsWith("**") ? <strong key={i}>{part.slice(2, -2)}</strong> : <span key={i}>{part}</span>,
  );
}

/** Parse a tool result block: JSON when possible, else text. */
export function toolResult(detail: RunDetail, step: Step): unknown {
  const blob = step.resultBlob ? detail.blobs[step.resultBlob] : null;
  const first = blob?.content?.[0];
  if (!first) return null;
  if ("json" in first) return first.json;
  try {
    return JSON.parse(first.text);
  } catch {
    return first.text;
  }
}

export function toolArgs(detail: RunDetail, step: Step): Record<string, unknown> {
  return detail.blobs[step.requestBlob]?.input ?? {};
}

export function modelMessage(detail: RunDetail, step: Step): { text: string; calls: { name: string; input: unknown }[] } {
  const message = step.responseBlob ? detail.blobs[step.responseBlob]?.message : null;
  const content: any[] = message?.content ?? [];
  const text = cleanText(content.filter((b) => "text" in b).map((b) => b.text).join("\n"));
  const calls = content.filter((b) => "toolUse" in b).map((b) => ({ name: b.toolUse.name, input: b.toolUse.input }));
  return { text, calls };
}

export function decision(step: Step): string {
  const s = step.signature.replace("model→", "");
  if (s.startsWith("tools[")) return `calls ${s.slice(6, -1).split(",").join(", ")}`;
  return s === "answer" ? "answers the traveller" : s;
}
