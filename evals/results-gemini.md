# Eval results (gemini:gemini-3.5-flash-lite)

Gates: **PASS**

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
