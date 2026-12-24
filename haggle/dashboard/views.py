from html import escape
from typing import Any

from haggle.domain.models import Call
from haggle.domain.money import format_minor

STYLE = """
:root{color-scheme:light dark;--fg:#1f2328;--muted:#656d76;--line:#d0d7de;--bg:#fff;--soft:#f6f8fa}
@media (prefers-color-scheme:dark){:root{--fg:#e6edf3;--muted:#8d96a0;--line:#30363d;--bg:#0d1117;--soft:#161b22}}
*{box-sizing:border-box}body{margin:0;font:14px/1.5 system-ui,sans-serif;color:var(--fg);background:var(--bg)}
main{max-width:1080px;margin:0 auto;padding:24px}h1{font-size:20px;margin:0 0 16px}
h2{font-size:15px;margin:28px 0 8px}a{color:inherit}table{width:100%;border-collapse:collapse}
th,td{text-align:left;padding:6px 8px;border-bottom:1px solid var(--line);vertical-align:top}
th{color:var(--muted);font-weight:500}.muted{color:var(--muted)}.num{font-variant-numeric:tabular-nums}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(160px,1fr));gap:8px}
.stat{border:1px solid var(--line);border-radius:6px;padding:10px;background:var(--soft)}
.stat b{display:block;font-size:16px}.bar{display:flex;justify-content:space-between;align-items:center}
button{font:inherit;padding:6px 12px;border:1px solid var(--line);border-radius:6px;background:var(--soft);
color:var(--fg);cursor:pointer}button.danger{border-color:#cf222e;color:#cf222e}
.agent{color:var(--fg)}.vendor{color:var(--muted)}code{font-size:12px}
"""


def page(title: str, body: str) -> str:
    return (
        f"<!doctype html><html><head><meta charset='utf-8'>"
        f"<meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>{escape(title)}</title><style>{STYLE}</style></head>"
        f"<body><main>{body}</main></body></html>"
    )


def calls_page(calls: list[Call], kill_enabled: bool, flash: str = "") -> str:
    rows = (
        "".join(
            f"<tr><td><a href='/dashboard/calls/{c.id}'><code>{c.id[:8]}</code></a></td>"
            f"<td>{escape(c.state.value)}</td><td>{escape(c.outcome.value if c.outcome else '')}</td>"
            f"<td class='num'>{c.started_at:%Y-%m-%d %H:%M:%S}</td>"
            f"<td class='muted'>{escape(c.outcome_reason or '')}</td></tr>"
            for c in calls
        )
        or "<tr><td colspan='5' class='muted'>No calls yet.</td></tr>"
    )
    kill = (
        "<form method='post' action='/dashboard/kill'>"
        "<button class='danger' type='submit'>Hang up all live calls</button></form>"
        if kill_enabled
        else "<span class='muted'>Kill switch not configured</span>"
    )
    note = f"<p class='muted'>{escape(flash)}</p>" if flash else ""
    return page(
        "Calls",
        f"<div class='bar'><h1>Calls</h1>{kill}</div>{note}"
        f"<table><tr><th>Call</th><th>State</th><th>Outcome</th><th>Started</th>"
        f"<th>Reason</th></tr>{rows}</table>",
    )


def _money(v: int | None, currency: str) -> str:
    return format_minor(v, currency) if v is not None else "–"


def call_page(r: dict[str, Any]) -> str:
    call, brief, cur = r["call"], r["brief"], r["brief"]["currency"]
    lat = r["latency"]
    final = r["final_quote"]

    def stat(label: str, value: object) -> str:
        return f"<div class='stat'><span class='muted'>{escape(label)}</span><b>{escape(str(value))}</b></div>"

    def ms(v: int | None) -> str:
        return f"{v} ms" if v is not None else "–"

    stats = "".join(
        [
            stat("Outcome", call["outcome"] or call["state"]),
            stat("Ceiling", _money(brief["ceiling_total"], cur)),
            stat("First quote", _money(r["first_quote_total"], cur)),
            stat("Final", _money(final["total"] if final else None, cur)),
            stat("Dial", ms(lat["dial_ms"])),
            stat("First audio", ms(lat["first_audio_ms"])),
            stat("Tool RTT p50 / p95", f"{lat['tool_rtt_p50_ms']} / {lat['tool_rtt_p95_ms']} ms"),
            stat("Model p50", ms(lat["model_p50_ms"])),
            stat("Cost", f"${r['cost_usd']:.4f}"),
            stat("Replay", {True: "matches", False: "MISMATCH", None: "error"}[r["replay_ok"]]),
        ]
    )
    transcript = "".join(
        f"<tr class='{escape(t['speaker'])}'><td class='num'>{t['seq']}</td>"
        f"<td>{escape(t['speaker'])}</td><td>{escape(t['text'])}</td>"
        f"<td class='num muted'>{'' if t['stt_confidence'] is None else t['stt_confidence']}</td></tr>"
        for t in r["transcript"]
    )
    decisions = "".join(
        f"<tr><td class='num'>{d['turn_seq']}</td><td>{escape(d['action'])}</td>"
        f"<td class='num'>{_money(d['authorized_price'], cur)}</td>"
        f"<td class='num'>{_money(d['max_concession'], cur)}</td>"
        f"<td class='muted'>{escape(d['reason'])}</td></tr>"
        for d in r["decisions"]
    )
    tools = "".join(
        f"<tr><td class='num'>{t['seq']}</td><td>{escape(t['name'])}</td>"
        f"<td><code>{escape(str(t['args']))}</code></td>"
        f"<td><code>{escape(str(t['result']))[:240]}</code></td>"
        f"<td class='num'>{t['latency_ms']} ms</td></tr>"
        for t in r["tool_trace"]
    )
    errors = "".join(f"<li><code>{escape(str(e))}</code></li>" for e in r["tool_errors"])
    body = (
        f"<p><a href='/dashboard'>← Calls</a></p>"
        f"<h1>{escape(brief['quantity'].__str__())} × {escape(brief['item'])} "
        f"<span class='muted'>for {escape(brief['customer'])} · {escape(r['vendor']['name'])}</span></h1>"
        f"<div class='grid'>{stats}</div>"
        f"<h2>Transcript</h2><table><tr><th>#</th><th>Speaker</th><th>Text</th><th>STT</th></tr>{transcript}</table>"
        f"<h2>Policy decisions</h2><table><tr><th>Seq</th><th>Action</th><th>Authorized</th>"
        f"<th>Concession</th><th>Reason</th></tr>{decisions}</table>"
        f"<h2>Tool trace</h2><table><tr><th>Seq</th><th>Tool</th><th>Args</th><th>Result</th>"
        f"<th>Latency</th></tr>{tools}</table>"
        + (f"<h2>Tool errors</h2><ul>{errors}</ul>" if errors else "")
        + f"<p class='muted'><a href='/calls/{call['id']}/report'>JSON report</a> · "
        f"{r['events']} events</p>"
    )
    return page(f"Call {call['id'][:8]}", body)
