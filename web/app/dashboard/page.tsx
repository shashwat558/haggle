"use client";

import { useRouter } from "next/navigation";
import { useCallback, useEffect, useMemo, useState } from "react";
import { useAuth } from "@/components/auth";
import { api, post, type CallSummary, type SiteConfig } from "@/lib/api";
import { inr, outcomeLabel, when } from "@/lib/format";

const PRESETS = [
  { item: "ergonomic office chairs", quantity: 10, budget: 50000, terms: "delivery included, one year warranty" },
  { item: "27 inch monitors", quantity: 8, budget: 120000, terms: "delivery included" },
  { item: "laser printers", quantity: 3, budget: 45000, terms: "installation included" },
];

export default function Dashboard() {
  const { user, loading } = useAuth();
  const router = useRouter();
  const [calls, setCalls] = useState<CallSummary[] | null>(null);
  const [config, setConfig] = useState<SiteConfig | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [form, setForm] = useState({
    customer: "",
    item: PRESETS[0].item,
    quantity: PRESETS[0].quantity,
    budget: PRESETS[0].budget,
    terms: PRESETS[0].terms,
    language: "hinglish",
  });

  const load = useCallback(async () => {
    try {
      const [c, cfg] = await Promise.all([api<CallSummary[]>("/api/calls"), api<SiteConfig>("/api/config")]);
      setCalls(c);
      setConfig(cfg);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not load your calls");
    }
  }, []);

  useEffect(() => {
    if (loading) return;
    if (!user) {
      router.replace("/login");
      return;
    }
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void load();
  }, [user, loading, router, load]);

  const stats = useMemo(() => {
    const list = calls ?? [];
    const deals = list.filter((c) => c.outcome === "deal");
    const saved = deals.reduce((sum, c) => sum + ((c.first_quote ?? 0) - (c.final_total ?? 0)), 0);
    const pct = deals.length
      ? Math.round((deals.reduce((s, c) => s + (c.final_total ?? 0) / c.ceiling_total, 0) / deals.length) * 100)
      : null;
    return { total: list.length, deals: deals.length, saved, pct };
  }, [calls]);

  async function start(e: React.FormEvent) {
    e.preventDefault();
    setError("");
    setBusy(true);
    try {
      const { call_id } = await post<{ call_id: string }>("/api/calls", {
        customer: form.customer || user?.name || "Haggle demo",
        item: form.item,
        quantity: Number(form.quantity),
        budget_rupees: Number(form.budget),
        must_have_terms: form.terms.split(",").map((t) => t.trim()).filter(Boolean).slice(0, 5),
        language: form.language,
      });
      router.push(`/calls/${call_id}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not create the call");
      setBusy(false);
    }
  }

  if (loading || !user) {
    return <div className="empty"><span className="spinner" /></div>;
  }

  const left = config?.calls_left_today;

  return (
    <main className="rails">
      <div className="sec" style={{ paddingTop: 64 }}>
        <div className="eyebrow">Dashboard</div>
        <div className="split" style={{ marginBottom: 30 }}>
          <h2>Hi {user.name.split(" ")[0]}, who are we bargaining with today?</h2>
          <p className="lede muted">
            Pick what you&apos;re buying and your hard budget. You&apos;ll play the shopkeeper; the agent will try to
            get the lowest price without ever going over the budget.
          </p>
        </div>

        <div className="stats" style={{ marginBottom: 14 }}>
          <div><div className="k">Calls</div><div className="v">{stats.total}</div><div className="s">all time</div></div>
          <div><div className="k">Deals</div><div className="v">{stats.deals}</div><div className="s">within budget</div></div>
          <div><div className="k">Saved vs first quote</div><div className="v">{inr(stats.saved)}</div><div className="s">across deals</div></div>
          <div><div className="k">Calls left today</div><div className="v">{left ?? "—"}</div><div className="s">{config ? `of ${config.limits.calls_per_day} a day` : ""}</div></div>
        </div>

        <div className="split g2c" style={{ gap: 14 }}>
          <div className="panel" style={{ padding: 20 }}>
            <h3 style={{ fontSize: 17 }}>New negotiation</h3>
            <p className="note" style={{ margin: "0 0 14px" }}>Try a preset or write your own.</p>
            <div className="row-gap" style={{ marginBottom: 16 }}>
              {PRESETS.map((p) => (
                <button
                  type="button"
                  key={p.item}
                  className="pill sm"
                  onClick={() => setForm({ ...form, item: p.item, quantity: p.quantity, budget: p.budget, terms: p.terms })}
                >
                  {p.quantity} {p.item.split(" ").slice(-1)[0]}
                </button>
              ))}
            </div>
            <form className="form" onSubmit={start}>
              <div className="field">
                <label htmlFor="item">What are you buying?</label>
                <input id="item" className="input" value={form.item} onChange={(e) => setForm({ ...form, item: e.target.value })} required minLength={2} maxLength={300} />
              </div>
              <div className="grid2">
                <div className="field">
                  <label htmlFor="qty">Quantity</label>
                  <input id="qty" className="input" type="number" min={1} max={100000} value={form.quantity} onChange={(e) => setForm({ ...form, quantity: Number(e.target.value) })} required />
                </div>
                <div className="field">
                  <label htmlFor="budget">Hard budget, total (₹)</label>
                  <input id="budget" className="input" type="number" min={100} value={form.budget} onChange={(e) => setForm({ ...form, budget: Number(e.target.value) })} required />
                </div>
              </div>
              <div className="field">
                <label htmlFor="terms">Must-haves (comma separated)</label>
                <input id="terms" className="input" value={form.terms} onChange={(e) => setForm({ ...form, terms: e.target.value })} />
              </div>
              <div className="field">
                <label htmlFor="customer">Buying on behalf of</label>
                <input id="customer" className="input" placeholder={user.name} value={form.customer} onChange={(e) => setForm({ ...form, customer: e.target.value })} maxLength={200} />
              </div>
              <div className="field">
                <label>Language</label>
                <div className="seg">
                  {Object.entries(config?.languages ?? { en: "English", hinglish: "Hinglish" }).map(([key, label]) => (
                    <button type="button" key={key} className={form.language === key ? "on" : ""} onClick={() => setForm({ ...form, language: key })}>
                      {label}
                    </button>
                  ))}
                </div>
              </div>
              {error && <div className="error">{error}</div>}
              <button className="pill dark lg" type="submit" disabled={busy || left === 0}>
                {busy ? <span className="spinner" /> : left === 0 ? "Daily limit reached" : "Set up the call →"}
              </button>
              <p className="note" style={{ margin: 0 }}>
                The agent never hears your budget. It only gets the offers the policy engine approves.
              </p>
            </form>
          </div>

          <div className="card" style={{ overflow: "hidden" }}>
            <div className="window-head">
              <span className="sq" />Your calls
              <div className="right">
                <button className="pill sm" onClick={() => void load()}>Refresh</button>
              </div>
            </div>
            {calls === null ? (
              <div className="empty"><span className="spinner" /></div>
            ) : calls.length === 0 ? (
              <div className="empty">No calls yet. Set one up on the left and talk to the agent.</div>
            ) : (
              <div className="scroll-x">
                <table className="t">
                  <thead>
                    <tr><th>Item</th><th>Budget</th><th>First quote</th><th>Agreed</th><th>Outcome</th><th>When</th></tr>
                  </thead>
                  <tbody>
                    {calls.map((c) => (
                      <tr key={c.id} className="link" onClick={() => router.push(`/calls/${c.id}`)}>
                        <td>
                          {c.quantity} {c.item}
                          <div className="note">{c.language === "hinglish" ? "Hinglish" : "English"}</div>
                        </td>
                        <td className="num">{inr(c.ceiling_total)}</td>
                        <td className="num">{inr(c.first_quote)}</td>
                        <td className="num">{inr(c.final_total)}</td>
                        <td>
                          {c.live ? <span className="tag live">Live</span> : <span className={`tag ${c.outcome ?? ""}`}>{outcomeLabel(c.outcome, c.state)}</span>}
                        </td>
                        <td className="note" style={{ whiteSpace: "nowrap" }}>{when(c.started_at)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </div>
        {stats.pct !== null && (
          <p className="note" style={{ marginTop: 12 }}>Deals closed at {stats.pct}% of budget on average.</p>
        )}
      </div>
    </main>
  );
}
