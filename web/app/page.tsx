import Link from "next/link";
import { HeroCta } from "@/components/hero-cta";

const STAGES = [
  ["Your mic", "The browser streams 20 ms audio frames over a WebSocket, exactly like a phone line would."],
  ["Speech to text", "ElevenLabs Scribe turns each finished sentence into text, Hindi or English."],
  ["Policy engine", "Deterministic code reads the vendor's price and decides the next offer. The model never sees the budget."],
  ["Tool server + DB", "Every quote, decision and tool call is checked and written to the database before anything is said."],
  ["Voice back", "Gemini words the approved offer; a guard blocks any unapproved number; ElevenLabs speaks it."],
];

const GUARANTEES = [
  ["👁", "Disclosure first", "It says it is an AI assistant before any price is discussed."],
  ["🔒", "Only approved prices", "Any amount the policy didn't authorize is replaced before it's spoken, in English or Hindi."],
  ["🛡", "Never over budget", "The ceiling is checked before accepting, and the server refuses an accept above it."],
  ["✋", "Both sides confirm", "You state the total, the agent repeats it back before it closes."],
  ["＝", "Quote = what was said", "A recorded quote must equal the last amount actually heard."],
  ["⟲", "Replayable", "Each call is an event log; replaying it rebuilds the same state, so you can audit every step."],
];

export default function Home() {
  return (
    <main>
      <div className="rails">
        <div className="inner">
          <header className="split" style={{ padding: "110px 0 40px" }}>
            <div>
              <h1>Bargain with an AI that never crosses your budget</h1>
              <HeroCta />
            </div>
            <div>
              <p className="lede" style={{ marginTop: 26 }}>
                Set an item and a budget, then play the vendor. Talk through your microphone in English or
                Hinglish, and watch each sentence you say get transcribed, priced, decided and written to the
                database while the agent bargains you down.
              </p>
              <p className="note" style={{ marginTop: 14 }}>
                Free account · a few calls a day · works best in Chrome with headphones
              </p>
            </div>
          </header>

          <div className="panel" style={{ padding: 20, marginBottom: 90 }}>
            <div className="notice" style={{ marginBottom: 18 }}>
              <span className="ic">☏</span>
              <div>
                <b>Why the browser and not a phone call?</b> Haggle is built to dial vendors through Twilio, but
                there&apos;s no Twilio balance or phone number on this deployment yet, so no real phone number
                is used. Your browser takes the place of the vendor&apos;s phone line. Everything after the
                audio is the same code a phone call would run: transcription, the policy engine, the tool
                server, the database writes and the voice.
              </div>
            </div>
            <div className="orbs-row" style={{ display: "flex", gap: 40, alignItems: "center", justifyContent: "center", padding: "40px 0 30px", flexWrap: "wrap" }}>
              <div style={{ textAlign: "center", width: 200 }}>
                <div className="orb o2" style={{ width: 150, height: 150, margin: "0 auto" }} />
                <div style={{ marginTop: 26, fontWeight: 500, color: "var(--muted)" }}>You speak</div>
                <div className="note">as the vendor</div>
              </div>
              <div style={{ textAlign: "center", width: 260 }}>
                <div className="orb o1" style={{ width: 220, height: 220, margin: "0 auto" }} />
                <div style={{ marginTop: 26, fontWeight: 500 }}>Haggle decides</div>
                <div className="note" style={{ color: "var(--muted)" }}>code owns every number</div>
              </div>
              <div style={{ textAlign: "center", width: 200 }}>
                <div className="orb o3" style={{ width: 150, height: 150, margin: "0 auto" }} />
                <div style={{ marginTop: 26, fontWeight: 500, color: "var(--muted)" }}>It answers</div>
                <div className="note">out loud</div>
              </div>
            </div>
          </div>
        </div>
      </div>

      <section className="ruled" id="how">
        <div className="rails">
          <div className="sec">
            <div className="eyebrow">How it works</div>
            <div className="split" style={{ marginBottom: 36 }}>
              <h2>From your voice to a database row, in about a second</h2>
              <p className="lede">
                The live call screen shows each stage light up as it runs, and streams the database events as
                they are written: what it heard, the amounts it parsed, the policy decision, every tool call.
              </p>
            </div>
            <div className="tiles g5">
              {STAGES.map(([title, text], i) => (
                <div className="tile" key={title} style={{ minHeight: 230 }}>
                  <div className="ic mono" style={{ fontSize: 13 }}>{i + 1}</div>
                  <h3>{title}</h3>
                  <p>{text}</p>
                </div>
              ))}
            </div>
          </div>
        </div>
      </section>

      <section className="ruled" id="guarantees">
        <div className="rails">
          <div className="sec">
            <div className="eyebrow">Enforced in code, not in the prompt</div>
            <div className="split" style={{ marginBottom: 36 }}>
              <h2>Rules it follows on every call</h2>
              <p className="lede">
                The language model only does the talking. Each rule below is checked by the tool server, so a
                violation is rejected when it would happen and caught again on replay.
              </p>
            </div>
            <div className="tiles">
              {GUARANTEES.map(([icon, title, text]) => (
                <div className="tile" key={title}>
                  <div className="ic">{icon}</div>
                  <h3>{title}</h3>
                  <p>{text}</p>
                </div>
              ))}
            </div>
            <div className="row-gap" style={{ marginTop: 40 }}>
              <Link className="pill dark lg" href="/signup">Create a free account</Link>
              <a className="pill lg" href="https://github.com/shashwat558/haggle">Read the code</a>
            </div>
          </div>
        </div>
      </section>

      <footer className="foot">
        <div className="rails">
          <div className="inner">
            <span className="brand"><span className="dot" />haggle</span>
            <span>Next.js · FastAPI · Gemini · ElevenLabs · SQLAlchemy</span>
          </div>
        </div>
      </footer>
    </main>
  );
}
