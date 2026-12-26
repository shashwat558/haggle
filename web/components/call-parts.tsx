"use client";

import { useState } from "react";
import type { LogEvent } from "@/lib/api";
import { inr } from "@/lib/format";

type P = Record<string, unknown>;
const num = (v: unknown) => (typeof v === "number" ? v : 0);
const str = (v: unknown) => (typeof v === "string" ? v : "");

export const TABLE_FOR: Record<string, string> = {
  spoke: "turns",
  decided: "decisions",
  vendor_offered: "quotes",
  tool_invoked: "tool_calls",
  started: "calls",
  closed: "calls",
  transitioned: "calls",
};

export function describe(e: LogEvent): string {
  const p = e.payload as P;
  switch (e.kind) {
    case "started": {
      const b = (p.brief ?? {}) as P;
      return `call opened · ${num(b.quantity)} ${str(b.item)}`;
    }
    case "transitioned":
      return `state → ${str(p.to)}`;
    case "spoke": {
      const amounts = Array.isArray(p.amounts) ? (p.amounts as number[]) : [];
      const conf = typeof p.stt_confidence === "number" ? ` · heard with ${(p.stt_confidence * 100).toFixed(0)}% confidence` : "";
      return `${str(p.speaker)}: “${str(p.text)}”${amounts.length ? ` · amounts ${amounts.map(inr).join(", ")}` : ""}${conf}`;
    }
    case "decided": {
      const price = typeof p.authorized_price === "number" ? ` ${inr(p.authorized_price)}` : "";
      return `${str(p.action)}${price} · ${str(p.reason)}`;
    }
    case "offer_made":
      return `our offer ${inr(num(p.total))}`;
    case "vendor_offered":
      return `quote ${inr(num(p.total))} = ${num(p.quantity)} × ${inr(num(p.unit_price))}`;
    case "tool_invoked":
      return `${str(p.name)} ${p.ok ? "ok" : `error: ${str(p.error)}`} · ${num(p.latency_ms)} ms`;
    case "marked":
      return `${str(p.name)} = ${num(p.ms)}`;
    case "closed":
      return `${str(p.outcome)} · ${str(p.reason)}`;
    default:
      return JSON.stringify(p);
  }
}

export function EventFeed({ events, newestFirst = false }: { events: LogEvent[]; newestFirst?: boolean }) {
  const list = newestFirst ? [...events].reverse() : events;
  if (!list.length) return <div className="note" style={{ padding: 10 }}>Nothing written yet.</div>;
  return (
    <div className="feed">
      {list.map((e) => (
        <div className="ev" key={e.position}>
          <span className="pos">#{e.position}</span>
          <span className={`kind k-${e.kind}`}>
            {e.kind}
            {TABLE_FOR[e.kind] && <span className="faint" style={{ fontWeight: 400 }}> → {TABLE_FOR[e.kind]}</span>}
          </span>
          <span className="desc">{describe(e)}</span>
        </div>
      ))}
    </div>
  );
}

export type Line = { key: string; speaker: string; text: string; amounts?: number[]; note?: string };

export function linesFrom(events: LogEvent[]): Line[] {
  return events
    .filter((e) => e.kind === "spoke")
    .map((e) => {
      const p = e.payload as P;
      return {
        key: String(e.position),
        speaker: str(p.speaker),
        text: str(p.text),
        amounts: Array.isArray(p.amounts) ? (p.amounts as number[]) : [],
      };
    });
}

export function Transcript({ lines, empty }: { lines: Line[]; empty?: string }) {
  if (!lines.length) return <div className="note" style={{ padding: "8px 2px" }}>{empty ?? "No conversation yet."}</div>;
  return (
    <div className="bubble-list">
      {lines.map((l) => (
        <div className={`msg ${l.speaker}`} key={l.key}>
          <div className="bubble">
            <span className="speaker">{l.speaker === "agent" ? "Haggle · AI agent" : l.speaker === "vendor" ? "You · vendor" : "System"}</span>
            <span className="hi">{l.text}</span>
            {l.amounts && l.amounts.length > 0 && (
              <div className="amounts">{l.amounts.map((a, i) => <span key={i}>{inr(a)}</span>)}</div>
            )}
          </div>
        </div>
      ))}
    </div>
  );
}

export function priceSeries(events: LogEvent[]) {
  const vendor = events.filter((e) => e.kind === "vendor_offered").map((e) => num((e.payload as P).total));
  const ours = events.filter((e) => e.kind === "offer_made").map((e) => num((e.payload as P).total));
  const closed = events.find((e) => e.kind === "closed");
  const deal = closed && str((closed.payload as P).outcome) === "deal" ? vendor[vendor.length - 1] ?? null : null;
  return { vendor, ours, deal };
}

function niceStep(raw: number): number {
  const base = 10 ** Math.floor(Math.log10(raw || 1));
  for (const m of [1, 2, 2.5, 5, 10]) if (m * base >= raw) return m * base;
  return 10 * base;
}

export function PriceChart({ events, ceiling }: { events: LogEvent[]; ceiling: number }) {
  const { vendor, ours, deal } = priceSeries(events);
  const [tip, setTip] = useState<string | null>(null);
  const oursPlot = deal !== null ? [...ours, deal] : ours;
  const rounds = Math.max(vendor.length, oursPlot.length, 3);
  const all = [...vendor, ...oursPlot, ceiling];
  const rawHi = Math.max(...all) * 1.06;
  const rawLo = Math.min(...all) * 0.88;
  const step = niceStep((rawHi - rawLo) / 4);
  const lo = Math.floor(rawLo / step) * step;
  const hi = Math.ceil(rawHi / step) * step;
  const W = 520, H = 220, M = { l: 52, r: 62, t: 14, b: 26 };
  const x = (i: number) => M.l + (rounds === 1 ? 0 : (i * (W - M.l - M.r)) / (rounds - 1));
  const y = (v: number) => M.t + ((hi - v) * (H - M.t - M.b)) / (hi - lo || 1);
  const ticks = Math.round((hi - lo) / step);
  const path = (pts: number[]) => pts.map((v, i) => `${i ? "L" : "M"}${x(i)} ${y(v)}`).join(" ");

  return (
    <div>
      <div className="legend" style={{ marginBottom: 6 }}>
        <span><i className="sw" style={{ background: "var(--vendor)" }} />Vendor&apos;s ask</span>
        <span><i className="sw" style={{ background: "var(--ours)" }} />Our offer</span>
        <span><i className="sw ceil" />Your budget (never said)</span>
      </div>
      <svg viewBox={`0 0 ${W} ${H}`} width="100%" role="img" aria-label="Price path">
        {Array.from({ length: ticks + 1 }, (_, i) => lo + ((hi - lo) * i) / ticks).map((v) => (
          <g key={v}>
            <line x1={M.l} x2={W - M.r} y1={y(v)} y2={y(v)} stroke="#efedea" />
            <text x={M.l - 8} y={y(v) + 4} textAnchor="end" fontSize="10.5" fill="#9c9791">{inr(v)}</text>
          </g>
        ))}
        {Array.from({ length: rounds }, (_, i) => (
          <text key={i} x={x(i)} y={H - 6} textAnchor="middle" fontSize="10.5" fill="#9c9791">Round {i + 1}</text>
        ))}
        <line x1={M.l} x2={W - M.r} y1={y(ceiling)} y2={y(ceiling)} stroke="#9c9791" strokeDasharray="4 4" strokeWidth="1.2" />
        <text x={W - M.r + 6} y={y(ceiling) + 4} fontSize="10.5" fill="#9c9791">budget</text>
        {oursPlot.length > 1 && (
          <path d={`${path(oursPlot)} L${x(oursPlot.length - 1)} ${y(lo)} L${x(0)} ${y(lo)} Z`} fill="rgba(37,125,224,.07)" />
        )}
        <path d={path(vendor)} fill="none" stroke="var(--vendor)" strokeWidth="2" />
        <path d={path(oursPlot)} fill="none" stroke="var(--ours)" strokeWidth="2" />
        {[
          { pts: vendor, color: "var(--vendor)", who: "vendor asked", dy: -8 },
          { pts: oursPlot, color: "var(--ours)", who: "we offered", dy: 16 },
        ].map(({ pts, color, who, dy }) =>
          pts.map((v, i) => (
            <g key={`${who}${i}`}>
              <circle cx={x(i)} cy={y(v)} r="4.5" fill={color} stroke="#fff" strokeWidth="2" />
              {i === pts.length - 1 && <text x={x(i) + 8} y={y(v) + dy} fontSize="10.5" fill="#111">{inr(v)}</text>}
              <circle
                cx={x(i)} cy={y(v)} r="13" fill="transparent"
                onMouseEnter={() => setTip(`Round ${i + 1}: ${who} ${inr(v)}`)}
                onMouseLeave={() => setTip(null)}
              />
            </g>
          )),
        )}
        {!vendor.length && !ours.length && (
          <text x={W / 2} y={H / 2} textAnchor="middle" fontSize="12" fill="#9c9791">Prices appear here once the vendor names one</text>
        )}
      </svg>
      <div className="note" style={{ minHeight: 18 }}>{tip ?? (deal !== null ? `Deal at ${inr(deal)}, ${Math.round((deal / ceiling) * 100)}% of budget` : "")}</div>
      <details className="raw">
        <summary>Show as a table</summary>
        <table className="t" style={{ marginTop: 6 }}>
          <thead><tr><th>Round</th><th>Vendor asked</th><th>We offered</th></tr></thead>
          <tbody>
            {Array.from({ length: Math.max(vendor.length, oursPlot.length) }, (_, i) => (
              <tr key={i}><td>{i + 1}</td><td className="num">{inr(vendor[i] ?? null)}</td><td className="num">{inr(oursPlot[i] ?? null)}</td></tr>
            ))}
          </tbody>
        </table>
      </details>
    </div>
  );
}
