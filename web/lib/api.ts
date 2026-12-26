export type User = { id: string; email: string; name: string };

export type SiteConfig = {
  phone_calls: { enabled: boolean; configured: boolean; reason: string };
  languages: Record<string, string>;
  model: string;
  speech: string;
  signup_open: boolean;
  limits: { calls_per_day: number; max_call_seconds: number; live_calls: number };
  live_now: number;
  calls_left_today: number | null;
};

export type CallSummary = {
  id: string;
  item: string;
  quantity: number;
  customer: string;
  ceiling_total: number;
  state: string;
  outcome: string | null;
  started_at: string;
  first_quote: number | null;
  final_total: number | null;
  language: string;
  live: boolean;
};

export type LogEvent = {
  position: number;
  kind: string;
  payload: Record<string, unknown>;
  at: string;
};

export type Turn = {
  seq: number;
  speaker: string;
  text: string;
  audio_ms: number;
  stt_confidence: number | null;
};

export type Decision = {
  turn_seq: number;
  action: string;
  max_concession: number;
  authorized_price: number | null;
  reason: string;
};

export type Quote = {
  id: string;
  unit_price: number;
  quantity: number;
  inclusions: string[];
  total: number;
  terms: string;
  source_turn: number;
};

export type ToolTrace = {
  seq: number;
  name: string;
  args: Record<string, unknown>;
  result: Record<string, unknown>;
  latency_ms: number;
};

export type CallDetail = {
  call: {
    id: string;
    state: string;
    started_at: string;
    ended_at: string | null;
    outcome: string | null;
    outcome_reason: string | null;
  };
  brief: {
    customer: string;
    item: string;
    quantity: number;
    ceiling_total: number;
    currency: string;
    must_have_terms: string[];
  };
  final_quote: Quote | null;
  first_quote_total: number | null;
  transcript: Turn[];
  tool_trace: ToolTrace[];
  tool_errors: { seq: number; name: string; error: string | null }[];
  decisions: Decision[];
  quotes: Quote[];
  latency: {
    first_audio_ms: number | null;
    model_p50_ms: number | null;
    tool_rtt_p50_ms: number;
    tool_rtt_p95_ms: number;
  };
  cost_usd: number;
  duration_s: number | null;
  events: number;
  replay_ok: boolean | null;
  event_log: LogEvent[];
  language: string;
  model: string;
  live: boolean;
};

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const res = await fetch(path, {
    ...init,
    credentials: "include",
    headers: { "Content-Type": "application/json", ...(init.headers ?? {}) },
    cache: "no-store",
  });
  if (!res.ok) {
    let message = res.statusText || "Request failed";
    try {
      const body = await res.json();
      if (typeof body.detail === "string") message = body.detail;
      else if (Array.isArray(body.detail) && body.detail[0]?.msg) message = body.detail[0].msg;
    } catch {}
    if (res.status >= 500) message = "The Haggle server is not reachable right now.";
    throw new ApiError(res.status, message);
  }
  return res.json() as Promise<T>;
}

export function post<T>(path: string, body?: unknown): Promise<T> {
  return api<T>(path, { method: "POST", body: body === undefined ? undefined : JSON.stringify(body) });
}

export function wsUrl(path: string): string {
  const configured = process.env.NEXT_PUBLIC_HAGGLE_WS_URL;
  if (configured) return configured.replace(/\/$/, "") + path;
  const secure = window.location.protocol === "https:";
  return `${secure ? "wss" : "ws"}://${window.location.hostname}:8000${path}`;
}
