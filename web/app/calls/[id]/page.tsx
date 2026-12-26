"use client";

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { useAuth } from "@/components/auth";
import { EventFeed, PriceChart, Transcript } from "@/components/call-parts";
import { LiveConsole } from "@/components/live-console";
import { api, ApiError, type CallDetail } from "@/lib/api";
import { inr, ms, outcomeLabel, when } from "@/lib/format";

export default function CallPage() {
  const { id } = useParams<{ id: string }>();
  const { user, loading } = useAuth();
  const router = useRouter();
  const [detail, setDetail] = useState<CallDetail | null>(null);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    try {
      setDetail(await api<CallDetail>(`/api/calls/${id}`));
    } catch (e) {
      setError(e instanceof ApiError && e.status === 404 ? "This call doesn't exist or isn't yours." : e instanceof Error ? e.message : "Could not load");
    }
  }, [id]);

  useEffect(() => {
    if (loading) return;
    if (!user) {
      router.replace("/login");
      return;
    }
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void load();
  }, [user, loading, router, load]);

  if (error) {
    return (
      <main className="rails"><div className="sec"><div className="error">{error}</div><p><Link className="pill" href="/dashboard">Back to dashboard</Link></p></div></main>
    );
  }
  if (!detail) return <div className="empty"><span className="spinner" /></div>;

  const fresh = detail.call.state === "dial" && !detail.call.outcome && !detail.live;
  const b = detail.brief;

  return (
    <main className="rails">
      <div className="sec" style={{ paddingTop: 48 }}>
        <div className="row-gap" style={{ marginBottom: 10 }}>
          <Link href="/dashboard" className="note">← Dashboard</Link>
        </div>
        <div className="split" style={{ marginBottom: 26 }}>
          <div>
            <div className="eyebrow">
              {b.customer} · {detail.language === "hinglish" ? "Hinglish" : "English"} · {when(detail.call.started_at)}
            </div>
            <h2>{b.quantity} {b.item}</h2>
          </div>
          <div className="row-gap" style={{ justifyContent: "flex-end" }}>
            <span className="chip">Budget {inr(b.ceiling_total)}</span>
            {b.must_have_terms.map((t) => <span className="chip" key={t}>{t}</span>)}
            {!fresh && <span className={`tag ${detail.call.outcome ?? ""}`}>{outcomeLabel(detail.call.outcome, detail.call.state)}</span>}
          </div>
        </div>
        {fresh ? <LiveConsole detail={detail} onEnded={() => void load()} /> : <Record detail={detail} />}
      </div>
    </main>
  );
}

function Record({ detail }: { detail: CallDetail }) {
  const b = detail.brief;
  const first = detail.first_quote_total;
  const final = detail.final_quote?.total ?? null;
  const saved = first !== null && final !== null ? first - final : null;
  const lines = detail.transcript.map((t) => ({ key: String(t.seq), speaker: t.speaker, text: t.text }));

  return (
    <div style={{ display: "grid", gap: 14 }}>
      <div className="stats g4">
        <div><div className="k">Outcome</div><div className="v" style={{ fontSize: 22 }}>{outcomeLabel(detail.call.outcome, detail.call.state)}</div><div className="s">{detail.call.outcome_reason ?? ""}</div></div>
        <div><div className="k">First quote → agreed</div><div className="v" style={{ fontSize: 22 }}>{inr(first)} → {inr(final)}</div><div className="s">{final !== null ? `${Math.round((final / b.ceiling_total) * 100)}% of budget` : "no deal"}</div></div>
        <div><div className="k">Saved vs first quote</div><div className="v" style={{ fontSize: 22 }}>{inr(saved)}</div><div className="s">budget {inr(b.ceiling_total)}</div></div>
        <div><div className="k">Replay check</div><div className="v" style={{ fontSize: 22 }}>{detail.replay_ok === null ? "—" : detail.replay_ok ? "✓ identical" : "✗ mismatch"}</div><div className="s">{detail.events} events in the log</div></div>
      </div>
      <div className="stats g4">
        <div><div className="k">Duration</div><div className="v" style={{ fontSize: 20 }}>{detail.duration_s !== null ? `${Math.round(detail.duration_s)} s` : "—"}</div></div>
        <div><div className="k">First audio</div><div className="v" style={{ fontSize: 20 }}>{ms(detail.latency.first_audio_ms)}</div></div>
        <div><div className="k">Tool server p50 / p95</div><div className="v" style={{ fontSize: 20 }}>{ms(detail.latency.tool_rtt_p50_ms)} / {ms(detail.latency.tool_rtt_p95_ms)}</div></div>
        <div><div className="k">Model</div><div className="v" style={{ fontSize: 16, paddingTop: 6 }}>{detail.model}</div><div className="s">{detail.cost_usd ? `$${detail.cost_usd.toFixed(4)}` : ""}</div></div>
      </div>

      <div className="split g2" style={{ gap: 14 }}>
        <div className="card" style={{ overflow: "hidden" }}>
          <div className="window-head"><span className="sq" />Transcript<div className="right"><span className="chip">turns table</span></div></div>
          <div style={{ padding: 18, maxHeight: 560, overflowY: "auto" }}><Transcript lines={lines} empty="Nobody spoke on this call." /></div>
        </div>
        <div style={{ display: "grid", gap: 14, alignContent: "start" }}>
          <div className="card" style={{ padding: 16 }}><PriceChart events={detail.event_log} ceiling={b.ceiling_total} /></div>
          <div className="card" style={{ overflow: "hidden" }}>
            <div className="window-head"><span className="sq" />Policy decisions<div className="right"><span className="chip">decisions table</span></div></div>
            <div className="scroll-x">
              <table className="t">
                <thead><tr><th>Turn</th><th>Action</th><th>Offer</th><th>Why</th></tr></thead>
                <tbody>
                  {detail.decisions.length === 0 && <tr><td colSpan={4} className="note">No decisions.</td></tr>}
                  {detail.decisions.map((d) => (
                    <tr key={d.turn_seq}><td className="num">{d.turn_seq}</td><td>{d.action}</td><td className="num">{inr(d.authorized_price)}</td><td className="muted">{d.reason}</td></tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      </div>

      <div className="split g2" style={{ gap: 14 }}>
        <div className="card" style={{ overflow: "hidden" }}>
          <div className="window-head"><span className="sq" />Quotes recorded<div className="right"><span className="chip">quotes table</span></div></div>
          <div className="scroll-x">
            <table className="t">
              <thead><tr><th>Turn</th><th>Unit × qty</th><th>Total</th><th>Includes</th></tr></thead>
              <tbody>
                {detail.quotes.length === 0 && <tr><td colSpan={4} className="note">No quotes.</td></tr>}
                {detail.quotes.map((q) => (
                  <tr key={q.id}><td className="num">{q.source_turn}</td><td className="num">{inr(q.unit_price)} × {q.quantity}</td><td className="num">{inr(q.total)}</td><td className="muted">{q.inclusions.join(", ") || "—"}</td></tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
        <div className="card" style={{ overflow: "hidden" }}>
          <div className="window-head"><span className="sq" />Tool calls<div className="right"><span className="chip">tool_calls table</span></div></div>
          <div className="scroll-x" style={{ maxHeight: 340, overflowY: "auto" }}>
            <table className="t">
              <thead><tr><th>Seq</th><th>Tool</th><th>Result</th><th>Latency</th></tr></thead>
              <tbody>
                {detail.tool_trace.length === 0 && <tr><td colSpan={4} className="note">No tool calls.</td></tr>}
                {detail.tool_trace.map((t, i) => (
                  <tr key={`${t.seq}-${t.name}-${i}`}>
                    <td className="num">{t.seq}</td>
                    <td>{t.name}</td>
                    <td className="muted" style={{ maxWidth: 260 }}>
                      <details className="raw"><summary>{t.result && "ok" in t.result ? (t.result.ok ? "ok" : "error") : "view"}</summary><pre className="code">{JSON.stringify({ args: t.args, result: t.result }, null, 2)}</pre></details>
                    </td>
                    <td className="num">{t.latency_ms} ms</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      </div>

      <div className="card" style={{ overflow: "hidden" }}>
        <div className="window-head"><span className="sq" />Event log<div className="right"><span className="chip">events table · {detail.event_log.length} rows</span></div></div>
        <div style={{ padding: 12, maxHeight: 480, overflowY: "auto" }}><EventFeed events={detail.event_log} /></div>
        <div style={{ padding: "0 14px 14px" }}>
          <details className="raw"><summary>Raw JSON</summary><pre className="code">{JSON.stringify(detail.event_log, null, 2)}</pre></details>
        </div>
      </div>
    </div>
  );
}
