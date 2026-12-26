"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { EventFeed, linesFrom, PriceChart, Transcript } from "@/components/call-parts";
import { startMic, Player, type Mic } from "@/lib/audio";
import { api, post, wsUrl, type CallDetail, type LogEvent, type SiteConfig } from "@/lib/api";
import { inr } from "@/lib/format";

type Phase = "idle" | "connecting" | "live" | "ending";
type Status = "calibrating" | "listening" | "hearing" | "thinking" | "speaking" | "ended" | "";

const STAGES = [
  { title: "Your mic", sub: "20 ms frames over WebSocket" },
  { title: "Speech to text", sub: "ElevenLabs Scribe" },
  { title: "Policy engine", sub: "decides the next offer" },
  { title: "Tool server + DB", sub: "checks and writes rows" },
  { title: "Voice back", sub: "Gemini words it, ElevenLabs speaks" },
];

const STATUS_TEXT: Record<string, string> = {
  calibrating: "Measuring room noise, stay quiet for a second…",
  listening: "Listening. Speak as the vendor.",
  hearing: "Hearing you…",
  thinking: "Transcribing and deciding…",
  speaking: "Agent is speaking…",
  ended: "Call ended.",
};

export function LiveConsole({ detail, onEnded }: { detail: CallDetail; onEnded: () => void }) {
  const [phase, setPhase] = useState<Phase>("idle");
  const [mode, setMode] = useState<"voice" | "text">("voice");
  const [voiceOff, setVoiceOff] = useState(false);
  const [status, setStatus] = useState<Status>("");
  const [events, setEvents] = useState<LogEvent[]>(detail.event_log);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [level, setLevel] = useState(0);
  const [threshold, setThreshold] = useState<number | null>(null);
  const [text, setText] = useState("");
  const [dbFlash, setDbFlash] = useState(false);
  const flashTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const [elapsed, setElapsed] = useState(0);
  const ws = useRef<WebSocket | null>(null);
  const mic = useRef<Mic | null>(null);
  const ctx = useRef<AudioContext | null>(null);
  const player = useRef<Player | null>(null);

  useEffect(() => {
    api<SiteConfig>("/api/config")
      .then((c) => {
        if (c.speech === "silent") {
          setVoiceOff(true);
          setMode("text");
        }
      })
      .catch(() => undefined);
  }, []);
  const transcriptBox = useRef<HTMLDivElement | null>(null);
  const startedAt = useRef(0);
  const brief = detail.brief;

  useEffect(() => {
    return () => {
      mic.current?.stop();
      ws.current?.close();
      void ctx.current?.close();
    };
  }, []);

  useEffect(() => {
    if (phase !== "live") return;
    const t = setInterval(() => setElapsed(Math.floor((Date.now() - startedAt.current) / 1000)), 500);
    return () => clearInterval(t);
  }, [phase]);

  useEffect(() => {
    const box = transcriptBox.current;
    if (box) box.scrollTop = box.scrollHeight;
  }, [events.length]);

  const lines = useMemo(() => linesFrom(events), [events]);
  const latest = useMemo(() => {
    const decided = [...events].reverse().find((e) => e.kind === "decided");
    const state = [...events].reverse().find((e) => e.kind === "transitioned");
    return {
      action: decided ? String(decided.payload.action) : null,
      price: decided && typeof decided.payload.authorized_price === "number" ? (decided.payload.authorized_price as number) : null,
      reason: decided ? String(decided.payload.reason) : null,
      state: state ? String(state.payload.to) : "dial",
    };
  }, [events]);

  function finish() {
    mic.current?.stop();
    mic.current = null;
    setPhase("ending");
    const wait = player.current?.playing ? 1500 : 400;
    setTimeout(onEnded, wait);
  }

  async function start() {
    setError("");
    setNotice("");
    setPhase("connecting");
    try {
      const audio = new AudioContext();
      await audio.resume();
      ctx.current = audio;
      player.current = new Player(audio, 24000);
      if (mode === "voice") {
        if (!navigator.mediaDevices?.getUserMedia) {
          throw new Error("This browser can't use the microphone here. It needs HTTPS (or localhost). Try typing instead.");
        }
        mic.current = await startMic(audio, (pcm, rms) => {
          setLevel(Math.min(1, rms / 6000));
          if (ws.current?.readyState === WebSocket.OPEN) ws.current.send(pcm);
        });
      }
      const { ticket, path } = await post<{ ticket: string; path: string }>(`/api/calls/${detail.call.id}/ticket`);
      const socket = new WebSocket(`${wsUrl(path)}?ticket=${encodeURIComponent(ticket)}`);
      socket.binaryType = "arraybuffer";
      ws.current = socket;
      socket.onopen = () => {
        socket.send(JSON.stringify({ mode }));
        startedAt.current = Date.now();
        setPhase("live");
      };
      socket.onmessage = (msg) => {
        if (msg.data instanceof ArrayBuffer) {
          player.current?.push(msg.data);
          return;
        }
        const data = JSON.parse(msg.data as string);
        if (data.type === "status") setStatus(data.status);
        else if (data.type === "calibrated") setThreshold(data.threshold);
        else if (data.type === "clear") player.current?.clear();
        else if (data.type === "notice") setNotice(data.text);
        else if (data.type === "event") {
          setEvents((prev) => (prev.some((e) => e.position === data.position) ? prev : [...prev, data]));
          setDbFlash(true);
          if (flashTimer.current) clearTimeout(flashTimer.current);
          flashTimer.current = setTimeout(() => setDbFlash(false), 700);
        } else if (data.type === "ended") finish();
      };
      socket.onclose = (e) => {
        if (e.code >= 4000) {
          setError(e.reason || "The server refused this call.");
          mic.current?.stop();
          setPhase("idle");
        } else {
          finish();
        }
      };
      socket.onerror = () => setError("Lost the connection to the Haggle server.");
    } catch (e) {
      mic.current?.stop();
      mic.current = null;
      const message =
        e instanceof DOMException && e.name === "NotAllowedError"
          ? "Microphone permission was blocked. Allow it in the address bar, or switch to typing."
          : e instanceof Error
            ? e.message
            : "Could not start the call";
      setError(message);
      setPhase("idle");
    }
  }

  function say(e: React.FormEvent) {
    e.preventDefault();
    const value = text.trim();
    if (!value || ws.current?.readyState !== WebSocket.OPEN) return;
    ws.current.send(JSON.stringify({ type: "say", text: value }));
    setText("");
  }

  function hangup() {
    if (ws.current?.readyState === WebSocket.OPEN) ws.current.send(JSON.stringify({ type: "hangup" }));
  }

  const activeStage = (i: number) => {
    if (phase !== "live") return false;
    if (i === 0) return status === "calibrating" || status === "listening" || status === "hearing";
    if (i === 1 || i === 2) return status === "thinking";
    if (i === 3) return status === "thinking" || dbFlash;
    return status === "speaking";
  };
  const orbScale = phase === "live" ? 1 + (status === "speaking" ? 0.05 : level * 0.12) : 1;

  if (phase === "idle" || phase === "connecting") {
    return (
      <div className="split g2" style={{ gap: 14 }}>
        <div className="panel" style={{ padding: 24 }}>
          <h3 style={{ fontSize: 18 }}>You&apos;re the shopkeeper</h3>
          <p className="muted" style={{ marginTop: 0 }}>
            The agent will call to buy <b style={{ color: "var(--ink)" }}>{brief.quantity} {brief.item}</b> for {brief.customer}.
            Quote a price, push back, and see whether you can get it over your own budget of {inr(brief.ceiling_total)}. It
            won&apos;t go there.
          </p>
          <ol className="muted" style={{ paddingLeft: 18, margin: "0 0 18px", fontSize: 14 }}>
            <li>It opens by saying it&apos;s an AI and asks if you have the item.</li>
            <li>Say a total price, like &ldquo;{brief.quantity} pieces, {Math.round((brief.ceiling_total * 1.3) / 100 / 500) * 500} total&rdquo;.</li>
            <li>Bargain. Agree to a number to close, or hang up.</li>
          </ol>
          <div className="field" style={{ marginBottom: 16 }}>
            <label>How will you answer?</label>
            <div className="seg">
              <button type="button" className={mode === "voice" ? "on" : ""} onClick={() => setMode("voice")} disabled={voiceOff}>🎙 Talk (mic)</button>
              <button type="button" className={mode === "text" ? "on" : ""} onClick={() => setMode("text")}>⌨ Type</button>
            </div>
            <span className="note">
              {voiceOff
                ? "Voice is switched off on this server, so type the vendor's lines."
                : mode === "voice"
                ? "Use headphones so the agent doesn't hear itself. Speak after it finishes."
                : "You type the vendor's lines; you still hear the agent's voice."}
            </span>
          </div>
          {error && <div className="error" style={{ marginBottom: 12 }}>{error}</div>}
          <button className="pill dark lg" onClick={() => void start()} disabled={phase === "connecting"}>
            {phase === "connecting" ? <><span className="spinner" style={{ borderTopColor: "#fff" }} /> Connecting…</> : "Start the call"}
          </button>
        </div>
        <div className="panel" style={{ padding: 24, display: "grid", placeItems: "center", minHeight: 380 }}>
          <div style={{ textAlign: "center" }}>
            <div className="orb o1" style={{ width: 200, height: 200, margin: "0 auto" }} />
            <div style={{ marginTop: 28, fontWeight: 500 }}>Ready when you are</div>
            <div className="note">{detail.language === "hinglish" ? "Hinglish" : "English"} · {detail.model}</div>
          </div>
        </div>
      </div>
    );
  }

  return (
    <div style={{ display: "grid", gap: 14 }}>
      <div className="pipeline">
        {STAGES.map((s, i) => (
          <div key={s.title} className={`stage ${activeStage(i) ? "on" : ""}`}>
            <b>{i + 1}. {s.title}</b>
            <span>{s.sub}</span>
          </div>
        ))}
      </div>
      <div className="split g2b" style={{ gap: 14 }}>
        <div className="card" style={{ overflow: "hidden", display: "flex", flexDirection: "column" }}>
          <div className="window-head">
            <span className="sq" />Live call
            <div className="right">
              <span className="chip mono">{String(Math.floor(elapsed / 60)).padStart(2, "0")}:{String(elapsed % 60).padStart(2, "0")}</span>
              <span className="tag live">Live</span>
            </div>
          </div>
          <div style={{ display: "flex", alignItems: "center", gap: 18, padding: "18px 18px 10px" }}>
            <div className="orb o1" style={{ width: 72, height: 72, flex: "none", transform: `scale(${orbScale})`, transition: "transform .1s" }} />
            <div style={{ flex: 1, minWidth: 0 }}>
              <div style={{ fontWeight: 500 }}>{STATUS_TEXT[status] ?? "Connecting…"}</div>
              {mode === "voice" && (
                <>
                  <div className="meter" style={{ margin: "8px 0 4px" }}><i style={{ width: `${Math.round(level * 100)}%` }} /></div>
                  <div className="note">Mic level{threshold ? ` · speech threshold ${threshold}` : ""}</div>
                </>
              )}
            </div>
          </div>
          {notice && <div className="error" style={{ margin: "0 18px 8px" }}>{notice}</div>}
          <div ref={transcriptBox} style={{ flex: 1, minHeight: 300, maxHeight: 440, overflowY: "auto", padding: "8px 18px 18px" }}>
            <Transcript lines={lines} empty="The agent will speak first." />
          </div>
          <form onSubmit={say} style={{ display: "flex", gap: 8, padding: 12, borderTop: "1px solid var(--rule)" }}>
            <input
              className="input"
              placeholder={mode === "voice" ? "Or type a line as the vendor…" : "Type what the vendor says…"}
              value={text}
              onChange={(e) => setText(e.target.value)}
              disabled={phase !== "live"}
            />
            <button className="pill dark" type="submit" disabled={phase !== "live" || !text.trim()}>Say</button>
            <button className="pill red" type="button" onClick={hangup} disabled={phase !== "live"}>Hang up</button>
          </form>
        </div>
        <div style={{ display: "grid", gap: 14, alignContent: "start" }}>
          <div className="card" style={{ padding: 16 }}>
            <div className="stats g3" style={{ marginBottom: 12 }}>
              <div><div className="k">State</div><div className="v" style={{ fontSize: 18 }}>{latest.state}</div></div>
              <div><div className="k">Policy move</div><div className="v" style={{ fontSize: 18 }}>{latest.action ?? "—"}</div></div>
              <div><div className="k">Authorized offer</div><div className="v" style={{ fontSize: 18 }}>{inr(latest.price)}</div></div>
            </div>
            {latest.reason && <p className="note" style={{ margin: "0 0 10px" }}>Why: {latest.reason}</p>}
            <PriceChart events={events} ceiling={brief.ceiling_total} />
          </div>
          <div className="card" style={{ overflow: "hidden" }}>
            <div className="window-head">
              <span className="sq" />Database writes, live
              <div className="right"><span className="chip">{events.length} events</span></div>
            </div>
            <div style={{ padding: 12, maxHeight: 360, overflowY: "auto" }}>
              <EventFeed events={events} newestFirst />
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
