# Roadmap

Effort is engineering hours for one developer. Estimates assume existing Python and Docker knowledge. Reserve an additional 20% for integration and review. GPU and release timing depend on owner decisions and access to suitable hardware.

| Milestone | Depends on | Evidence at completion | Hours |
|---|---|---|---:|
| M0 Foundation | A01 | Repeatable bootstrap and CI quality gates | 16–28 |
| M1 Durable lifecycle | M0 | Restart-safe submission, tenant input storage, reads and queued cancellation. [M1 acceptance assessment](docs/operations/m1-acceptance.md) | 35–55 |
| M2 Worker execution | M1 | Two workers complete CPU mock jobs with verified results | 45–70 |
| M3 Recovery | M2 | Fenced crash/retry protocol and fault traces | 45–75 |
| M4 Scheduling | M3 | Resource eligibility, fairness and profile-driven policy | 50–80 |
| M5 Batching | M4 | Batch isolation and measured mock trade-offs | 45–75 |
| M6 Scientific inference | M3, M4 | Reproducibility fixtures and hardware-conditional Boltz certification | 50–90 |
| M7 Kubernetes | M3, M4 | Cluster rollout, scale, drain and restore evidence | 45–75 |
| M8 Observability | M3 | Correlated traces and actionable operator signals | 30–50 |
| M9 Benchmarks | M5, M6, M7, M8 | Reproducible comparisons with uncertainty and fault evidence | 50–90 |
| M10 Release | M9 and all prior gates | Hardened release candidate and explicit deployment boundary | 40–70 |

M1 implementation is merged and the consolidated acceptance assessment awaits owner sign-off. M2–M10 remain planned.

Total 451–758 hours before contingency. The first credible portfolio release candidate is M0–M3 at 141–228 hours, with crash evidence and a CPU mock. M4 and M9 contribute the scheduling comparison. M6 adds scientific credibility after calibration. Run M5–M8 in dependency order and defer hardware-heavy work to a suitable machine.

```mermaid
flowchart TD
  M0["M0 Foundation"] --> M1["M1 Durable lifecycle"]
  M1 --> M2["M2 Worker execution"]
  M2 --> M3["M3 Recovery"]
  M3 --> M4["M4 Scheduling"]
  M3 --> M8["M8 Observability"]
  M4 --> M5["M5 Batching"]
  M4 --> M6["M6 Scientific inference"]
  M4 --> M7["M7 Kubernetes"]
  M5 --> M9["M9 Benchmarks"]
  M6 --> M9
  M7 --> M9
  M8 --> M9
  M9 --> M10["M10 Release"]
```

At 10 hours per week, the CPU reliability slice is roughly 14–23 weeks before contingency. At 20 hours per week it is roughly 7–12 weeks. The full roadmap is roughly 23–38 weeks at 20 hours per week before contingency. Model certification and cluster access may introduce calendar waiting time independently of engineering effort.
