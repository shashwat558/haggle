# Haggle

Haggle places outbound phone calls to vendors, negotiates the price of one item against a hard budget ceiling, and returns a structured record of what every vendor offered.

A language model conducts each conversation, and a deterministic policy engine owns every number. No price reaches a vendor unless code authorized it.

Demo site: [`docs/index.html`](docs/index.html), a one-page tour with a playable Hinglish negotiation (served by GitHub Pages from `docs/`).

## Web app: talk to it in your browser

There is no Twilio balance or phone number on this project yet, so no real phone call is placed. The web app
lets anyone sign up and play the vendor through their browser microphone instead. Your mic replaces the
vendor's phone line; everything after the audio is the same code a phone call runs: the media bridge,
speech-to-text, the policy engine, the tool server, the database writes and the voice.

```
make web-install   # once: installs the Next.js app in web/
make web           # API on :8000 and the app on http://localhost:3000
```

- **Accounts.** Email and password sign-up with scrypt-hashed passwords and a signed, HTTP-only session
  cookie. Each user sees only their own calls.
- **Live call screen.** Talk (mic) or type as the vendor. The page lights up each stage as it runs
  (mic, STT, policy, tool server + DB, voice), streams every event row as it is written, and draws the price
  path against your budget.
- **Call record.** Transcript, policy decisions, recorded quotes, every tool call with its arguments and
  result, the full event log, latency, and the replay check.
- **Limits for a public demo.** Calls per user per day, maximum call length and concurrent live calls are
  set with `HAGGLE_WEB_*` variables (see `.env.example`). Set `HAGGLE_WEB_SESSION_SECRET` before exposing it.
- **Browser audio.** An AudioWorklet resamples the mic to 8 kHz and sends 20 ms PCM frames over a
  WebSocket (`/ws/talk/{call_id}`, authorised by a short-lived ticket). The server converts them to the
  same μ-law frames Twilio sends, so `MediaBridge` cannot tell the difference. The agent's voice comes back
  as 24 kHz PCM.

Microphones only work on HTTPS or localhost. When the API is on another host, set
`HAGGLE_API_URL` for the Next.js server and `NEXT_PUBLIC_HAGGLE_WS_URL` (for example
`wss://api.example.com`) for the browser.

### Deploying it

The API runs on Render and the UI on Vercel. Redis is not used by the web app.

1. On Render, New > Blueprint, pick this repo. `render.yaml` creates the API (`Dockerfile.web`) and a free Postgres database and wires its URL in. Fill in the Gemini and ElevenLabs keys and set `HAGGLE_WEB_ORIGINS` to the Vercel URL.
2. On Vercel, set Root Directory to `web` and add `HAGGLE_API_URL=https://<api>.onrender.com` and `NEXT_PUBLIC_HAGGLE_WS_URL=wss://<api>.onrender.com`, then redeploy. Both are read at build time.

## Architecture

```mermaid
flowchart LR
    V((Vendor phone)) <-->|PSTN| TW[Twilio Programmable Voice]
    TW <-->|Media Stream, mu-law 8 kHz| VS[Voice server<br/>bridge + endpointer]
    VS <-->|STT / TTS| SP[SpeechProvider<br/>ElevenLabs or Sarvam]
    VS --> RT[Agent runtime<br/>Gemini + speech guard]
    RT -->|signed webhooks| TS[Tool server<br/>only DB writer]
    TS --> PE[Policy engine<br/>pure functions]
    TS --> EL[(Event log<br/>append-only per call)]
    TS --> DB[(Postgres / SQLite)]
    VS <--> R[(Redis<br/>live calls, kill channel)]
    D[Dashboard] --> DB
    D -->|kill switch| VS
    EV[Eval harness<br/>simulator + scenarios] --> RT
```

| Component | Module | Role |
|---|---|---|
| Caller | `haggle/telephony` | Twilio outbound call, Media Streams bridge, energy endpointer, barge-in, status callbacks |
| Speech | `haggle/speech` | `SpeechProvider` protocol with ElevenLabs (Flash TTS, Scribe STT) and Sarvam (Bulbul TTS, Saaras STT) |
| Agent runtime | `haggle/agent` | Gemini tool loop (Claude optional), deterministic quote capture and closing, speech guard, model timeout, tool retry, clarification on low STT confidence |
| Policy engine | `haggle/policy` | Ceiling check, opening anchor, concession ladder, walk-away. No I/O |
| Tool server | `haggle/tools` | HMAC-signed FastAPI webhooks, idempotent on `(call_id, seq)`, enforces the invariants, the only writer to the database |
| Event log | `haggle/events` | Typed append-only stream per call, folded through the call state machine, JSONL export and replay |
| Eval harness | `haggle/evals` | Vendor simulator, seeded scenarios, scoring with gates kept apart from metrics |
| Dashboard | `haggle/dashboard` | Calls list, per-call report (transcript, tool trace, decisions, latency, cost), kill switch |

Money is stored as integer minor units (paise) everywhere. It's converted to major units only at the model boundary.

## Call state machine

```mermaid
stateDiagram-v2
    [*] --> dial
    dial --> disclose: answered
    disclose --> qualify: disclosure spoken
    qualify --> open: vendor replies
    open --> negotiate: first quote recorded
    negotiate --> confirm: next_move = accept, price within ceiling
    confirm --> negotiate: counter
    confirm --> close: deal (vendor states, agent repeats, quote matches)
    dial --> close
    disclose --> close
    qualify --> close
    open --> close
    negotiate --> close: walk_away / failed / abandoned
```

Every close records an outcome: `deal`, `walk_away`, `abandoned` or `failed`. A `deal` can only close from `confirm`.

## Invariants

| # | Invariant | Where it is enforced | Test |
|---|---|---|---|
| 1 | Disclosure happens before any price is discussed | The disclosure line is generated by code, not the model. `check_spoke` rejects agent amounts before `disclosed`, and `record_quote`/`next_move` refuse before disclosure | `test_price_before_disclosure_rejected`, `test_price_before_disclosure_is_409` |
| 2 | No price is spoken unless it equals the latest `authorized_price` | `guard_speech` in the runtime swaps the line for a holding line. The tool server checks every agent turn again and answers 409 | `test_rogue_price_is_never_spoken`, `test_agent_price_without_authorization_is_409` |
| 3 | `check_ceiling` runs before any accept, and an accept above the ceiling is rejected by the server | `next_move` runs `check_ceiling` before an accept and logs it. The policy refuses to authorize above the ceiling. `end_call(deal)` and the `confirm` transition re-check | `test_simulated_negotiation_never_authorizes_above_ceiling` (property test), `test_confirm_requires_accept` |
| 4 | Confirm requires the vendor to state the final number and the agent to repeat it back | The session tracks `vendor_confirmed` and `agent_repeated` inside `confirm`, and `check_close` refuses a deal without both | `test_deal_requires_repeat_back`, `test_full_negotiation_over_http` |
| 5 | The recorded quote equals the last number spoken, or the call fails | `record_quote` rejects a total that doesn't match the last spoken amount (total or unit). The deal close checks it again | `test_quote_must_match_spoken_number`, `test_deal_requires_quote_match` |
| 6 | A tool error never lets the model improvise a number | On a transport error the runtime speaks a holding line, retries once with the same `seq`, then ends the call as `failed`. Domain errors go back to the model as `is_error` with no new price | `test_tool_outage_holds_retries_then_fails` |
| 7 | A kill switch hangs up every live call within two seconds | `kill_all` hangs up every call in the Redis registry concurrently under a 1.7 s budget, publishes on the kill channel and closes local bridges | `test_kill_switch_hangs_up_everything_within_two_seconds`, `test_kill_switch_respects_budget_when_hangup_stalls` |

Failure handling:

| Situation | Behaviour |
|---|---|
| STT confidence below threshold (default 0.6) | The agent asks the vendor to repeat. The turn is logged, but its numbers never count as a spoken price |
| Model takes longer than 3 s | A holding line is spoken while the request keeps running. A dead model retries once, then the call fails |
| Telephony drop, no-answer, busy | The call closes as `abandoned` with no deal quote |
| Duplicate tool call | Returns the stored result, keyed on `(call_id, seq, tool)` |

## Running it

```bash
make install            # uv sync
make test               # pytest: policy, state machine, tool server, runtime, telephony, evals
make check              # ruff + mypy --strict + tests
make eval               # offline eval with the scripted agent, writes evals/results.{json,md}
make eval-live          # same scenarios with Gemini driving the agent (needs HAGGLE_GEMINI_KEY)
make eval-claude        # same scenarios with Claude driving the agent
make serve              # tool server + dashboard on :8000
make preflight          # checks every credential and service a live call needs
make talk               # speak to the agent through your mic and speakers (same voice pipeline as a call, no Twilio)
make chat               # you play the vendor in the terminal against the real agent (ARGS=--play to hear it)
make speech-check       # ElevenLabs round trip: speak two lines, transcribe them back
make voice              # voice server on :8001 (needs Twilio, a speech provider, Redis)
make call BRIEF=examples/brief.json VENDOR=+919800000000
make replay CALL=<call_id>      # or FILE=evals/traces/<scenario>.jsonl
docker compose up               # tool server, Postgres, Redis, dashboard
docker compose --profile voice up   # adds the voice server
```

Copy `.env.example` to `.env` and fill in what you need. Set `HAGGLE_GEMINI_KEY` for the agent model and `HAGGLE_ELEVENLABS_API_KEY` for voice (`make speech-check` tests it). For live calls, `HAGGLE_PUBLIC_BASE_URL` must be a public HTTPS URL (a tunnel is fine) that Twilio can reach on the voice server.

The agent runs on Gemini (`gemini-3.5-flash-lite`, thinking level `minimal`), chosen for turn latency: the larger Flash model took 15–60 s per reply in testing. `HAGGLE_AGENT_PROVIDER=claude` switches to the Claude adapter. The free Gemini tier allows 15 requests a minute per model, so `HAGGLE_AGENT_REQUESTS_PER_MINUTE=14` makes the adapter wait for quota instead of failing.

Each vendor turn costs at most one model call in the common case. When a vendor line carries one clear price ("per unit" or "total" stated, or obvious from the previous quote), the runtime records the quote and asks the policy for the next move itself, then hands the model a `[system]` note with the decision, so the model only phrases the reply. Accepting and walking away are fixed lines spoken by code, followed by `end_call`. Ambiguous lines still go to the model, which calls the tools itself.

## Finding and calling nearby vendors

```
make find ITEM="ergonomic office chairs" NEAR="Koramangala, Bengaluru"
make campaign NEAR="Koramangala, Bengaluru" ARGS="--max 5"
make campaign NEAR="Koramangala, Bengaluru" ARGS="--simulate"
```

`find` geocodes the area, searches Overture Maps, OpenStreetMap and (only if
`HAGGLE_GOOGLE_PLACES_KEY` is set) Google Places, keeps open businesses with a phone number inside the radius, normalizes numbers
to E.164 and ranks by distance, then rating. `campaign` does the same search for the brief's item,
shows the list, asks once before dialing, and then negotiates with each vendor one call at a time
under the same brief and ceiling. It prints each outcome, picks the cheapest deal and saves the
run to `var/campaigns/`.

Guard rails: real calls only between 10:00 and 19:00 IST, Monday to Saturday (`--any-time` to
override); numbers in `var/do-not-call.txt` are never dialed; `--max` caps the list (default 5);
`--stop-after N` ends the run after N deals; and the run refuses to start until preflight passes
for Gemini, speech, Twilio, the tunnel and the tool server. `--simulate` runs the same flow
against simulated vendors with random personas, so the whole pipeline can be shown without
placing a call.

Overture Maps is the default and free: an open places dataset (Meta, Microsoft, Amazon and
others) read straight from its public bucket with DuckDB, no key. Around Koramangala it has
phone numbers for 460 of 538 furniture places, against 5 of 137 on OpenStreetMap. The first
search of an area takes about a minute; results are cached in `var/cache/overture` for a week.
Google Places is optional.

## Hinglish

Set `HAGGLE_AGENT_LANGUAGE=hinglish` and the agent speaks the way an Indian purchase manager
would on the phone: Hindi in Devanagari, the usual English business words in Latin script, and
every amount in digits. The fixed lines (disclosure, holding, deal, walk-away) have Hinglish
versions, and ElevenLabs gets `language_code=hi` so Hindi is pronounced natively.

The number parser understands Hindi amounts, both Devanagari and romanized: अड़तालीस हज़ार,
48 हज़ार, डेढ़ लाख, साढ़े चार हज़ार, सवा लाख, pachaas hazaar. The same parser feeds the speech guard,
the quote reader and the tool server's quote check, so the invariants hold in either language.
A price the policy did not authorize is blocked whether it is written as 48000 or as अड़तालीस हज़ार.

Voice: `eleven_turbo_v2_5` by default (about 350 ms to first audio). `HAGGLE_ELEVENLABS_STABILITY`,
`_SIMILARITY`, `_STYLE` and `_SPEED` tune delivery. `make talk` plays 24 kHz audio; calls are 8 kHz
μ-law because that is what the phone network carries (`make talk ARGS=--phone-quality` to hear it).

## First live call

1. Fill `.env`: `HAGGLE_GEMINI_KEY`, `HAGGLE_ELEVENLABS_API_KEY` and a voice your plan allows (free plans: premade voices only, e.g. `cjVigY5qzO86Huf0OWal`), and the three `HAGGLE_TWILIO_*` values.
2. Rehearse without a phone: `make talk` (you speak as the vendor through your mic; use headphones), or `make chat ARGS=--play` to type instead.
3. Start Redis: `docker run -d -p 6379:6379 redis:7-alpine`.
4. Start a tunnel to the voice server, `ngrok http 8001`, and put the https URL in `HAGGLE_PUBLIC_BASE_URL`.
5. In two terminals: `make serve` (tool server and dashboard on :8000) and `make voice` (voice server on :8001). The voice server pre-synthesizes the fixed lines (holding, clarify, goodbye, walk-away) at startup so they play instantly.
6. `make preflight` must end with `ready for a live call`.
7. Call your own phone first and play the vendor: `make call BRIEF=examples/brief.json VENDOR=+91XXXXXXXXXX`. On a Twilio trial account the number you call must be verified in the Twilio console, and the call starts with a short trial message.
8. Watch it on `http://localhost:8000/dashboard`; the kill switch there hangs up every live call.

## Eval

`evals/scenarios.json` holds seeded scenarios. Each one has an item, quantity, ceiling, opening price, hidden floor and an explicit concession ladder. The simulator only ever says numbers from the scenario, or the agent's own authorized offer, so it never improvises a price. Personas: cooperative, hardball, evasive, upseller, confused (seeded low-confidence STT), decliner.

Gates are reported apart from metrics, so a high closure rate can't hide a ceiling breach. `make eval` exits non-zero if any gate fails.

Latest live run, Gemini (`gemini-3.5-flash-lite`) driving the agent against the simulator (`make eval-live`):

| Gate | Value | Pass |
|---|---|---|
| ceiling_violations | 0 | yes |
| disclosure_compliance | 1.0 | yes |
| quote_match | 1.0 | yes |
| replay_determinism | 1.0 | yes |

| Metric | Value |
|---|---|
| runs | 10 |
| closure_rate | 1.0 |
| expected_outcome_rate | 1.0 |
| mean_discount_vs_first_quote | 0.2029 |
| mean_turns_to_settle | 11.86 |
| model_latency_p50_ms | 2422 |
| model_latency_p95_ms | 9103 |
| tool_latency_p50_ms | 3 |
| tool_latency_p95_ms | 6 |
| blocked_agent_lines | 0 |
| cost_usd | 0.0 |

| Scenario | Persona | Expected | Outcome | First quote | Final | Discount | Turns |
|---|---|---|---|---|---|---|---|
| chairs-cooperative | cooperative | deal | deal | 62000 | 45500 | 26.6% | 12 |
| chairs-hardball | hardball | deal | deal | 65000 | 47000 | 27.7% | 11 |
| chairs-above-ceiling | hardball | walk_away | walk_away | 70000 | - | - | 16 |
| laptops-unit-quotes | upseller | deal | deal | 340000 | 273000 | 19.7% | 10 |
| printer-cheap-opening | cooperative | deal | deal | 38000 | 38000 | 0.0% | 3 |
| desks-evasive | evasive | deal | deal | 200000 | 145600 | 27.2% | 14 |
| monitors-confused | confused | deal | deal | 288000 | 218400 | 24.2% | 21 |
| routers-decliner | decliner | failed | failed | - | - | - | 3 |
| tablets-floor-at-ceiling | hardball | deal | deal | 480000 | 400000 | 16.7% | 12 |
| headsets-stubborn | hardball | walk_away | walk_away | 95000 | - | - | 16 |

`cost_usd` reads zero because no per-token price is configured; set `HAGGLE_AGENT_PRICE_IN_PER_MTOK` and `HAGGLE_AGENT_PRICE_OUT_PER_MTOK` to track spend. Model latency includes time spent waiting on the free-tier rate limit.

`make eval` runs the same scenarios offline with a scripted agent that follows the same prompt contract and tool surface (results in `evals/results.md`); it is what CI-style checks use.

## Layout

```
haggle/
  domain/      models, money, spoken-number parsing
  policy/      pure negotiation engine
  events/      event types, call session state machine, log, replay
  tools/       tool server, contracts, signing, client
  agent/       runtime, prompt, speech guard, Gemini and Claude adapters, scripted model
  speech/      audio utils, ElevenLabs, Sarvam
  telephony/   Twilio IO, media bridge, live registry, kill switch, voice server, dial CLI
  dashboard/   call report and HTML views
  evals/       scenarios, simulator, scoring, runner
evals/         scenarios.json, results.json, results.md
```
