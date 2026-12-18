# How this was built

One person and AI agents, working like a small delivery team. I set the
goal and the bar, approved every commit, and checked results against my
own router. The agents wrote and reviewed the code.

| Role | Who |
|---|---|
| Owner: goal, decisions, every commit approved | Alexandru Pop |
| Builder of phases 1 to 3 and the router boundary | Claude (Claude Code) |
| Independent reviewer of the plan and of phases 1 to 3 | Codex |
| Builder of phase 4, the local model analysis | Codex, reviewed by Claude |
| Router plan draft | Astra, reviewed by Claude |

## The rule for review findings

A finding got in only if, without it, the page would show wrong data,
a run would break, or the key or the data would leak. Everything else
waited. [PLAN.md](../../PLAN.md) records every finding as taken or not
taken, with the reason.

## The reviews, in order

| Date | What Codex reviewed | File |
|---|---|---|
| 16 Nov 2026 | The plan and the architecture, before any code | [CODEX_REVIEW.md](CODEX_REVIEW.md) |
| 16 Nov 2026 | Phase 1 gate: collector and database | [PHASE_1_GATE_REVIEW.md](PHASE_1_GATE_REVIEW.md) |
| 17 Nov 2026 | Phase 2 gate: the dashboard page | [PHASE_2_GATE_REVIEW.md](PHASE_2_GATE_REVIEW.md) |
| 17 Nov 2026 | The fixes made after the phase 2 gate | [REVIEW_9362815.md](REVIEW_9362815.md) |
| 17 Nov 2026 | Phase 3 gate: flags, report and summaries | [PHASE_3_GATE_REVIEW.md](PHASE_3_GATE_REVIEW.md) |
| 17 Nov 2026 | The fixes made after the phase 3 gate | [PHASE_3_RE_REVIEW.md](PHASE_3_RE_REVIEW.md) |

## Checked against the real router

Tests use fake data. Each gate was also checked against a real UniFi
Dream Router, for example:

- A 48 hour gap, simulated on a copy of the real database: one sync read
  all 48 hours back, 3,360 usage rows identical hour by hour.
- Real flags that turned out wrong led to rule changes: an app touched
  for 968 bytes counted as "used", and a TV streaming 6.7 GB looked like
  an upload spike because of the acknowledgements it sends back.
- The local model analysis was run on real flags with three local
  models. One of them never answered until thinking was switched off.

The design and its measurements are in [ARCHITECTURE.md](../../ARCHITECTURE.md).
