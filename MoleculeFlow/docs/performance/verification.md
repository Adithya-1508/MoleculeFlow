# Performance and reliability verification

All thresholds are proposed. Archive raw runs with commit, container digest, hardware, driver, workload seed, duration, arrivals, failures, DB configuration and resource caps. Track offered and accepted work separately. Use an open-loop load generator with independent submit pacing and preserve timeouts as observations. Sweep saturation, do not report one peak number.

| Workload | Comparison | Main measures |
|---|---|---|
| W1 CPU lifecycle | 1/2/4 warm mock workers, increasing submission rate | Job throughput, admission p50/p95/p99, queue wait, completion latency, DB pool wait and utilization |
| W2 Scheduling | FIFO, EDF, profile-guided least slack using same eligibility and fairness | On-time success, completion and lateness tails, starvation, per-tenant throughput and claim overhead |
| W3 Batching | Batch 1, fixed window, adaptive bounded window | Batch histogram, output agreement, deadline misses, latency and worker utilization |
| W4 Recovery | API, worker and reaper kill, lease partition, ambiguous commit, storage outage | Lost acknowledged jobs, duplicate publications, stale rejects, recovery eligibility delay and failures. Measure renewal audit write amplification (event rows, WAL bytes per renewal and insert latency) and event-table/index storage growth by active attempts and renewal rate. |
| W5 Scientific | Approved shape buckets, cold/warm load, certified GPU | Peak allocated/reserved VRAM, GPU utilization, model load, run and upload time, science validity |
| W6 Cluster | Single API versus replicated shared artifact backend, worker scale and drain | Connection budget, scheduling overhead, readiness, drain correctness and cost per success |

For each comparison use paired seeds, at least five repeat runs, and report per-run distributions and uncertainty. Separate warm-up, steady state and drain. Retain admission rejections, failed jobs and unfinished jobs in outcome denominators. Deadline success = on-time successful jobs / all accepted jobs with deadlines. Define scheduling overhead as API claim transaction latency excluding idle polling. Report queue wait to first start and retry waiting separately. End-to-end latency runs from acknowledged submission to committed terminal state and includes retries. Report failure by cause and stage. Cost per success = measured runtime resource hours times disclosed local or rental rate assumptions divided by successful jobs, with storage/idle costs included where applicable. Report energy only if measured.

Correctness gate: zero missing acknowledged jobs, duplicate publications or unauthorized result reads across controlled failure cases, scoped to intact storage. Reaper detection gate: p95 <= lease expiration plus two 5-second sweeps measured as <=10 s after expiry with healthy DB and no overload in controlled tests. Publish actual values and test environment. A proposed CPU admission target is p95 <=200 ms at 10 submissions/s for small pre-uploaded fixtures. Treat it as an evaluation target on recorded hardware.

Use unit tests for canonicalization and planner functions, integration tests for actual database constraints, contract tests for API payloads and errors, property tests for generated transitions, barrier-controlled transaction races and deterministic fault traces. M7 verifies deployment rollout/drain and restore. M6 verifies repeatability on pinned stacks with adapter-defined numeric tolerances. M9 reports performance evidence only after correctness passes. See [workload specification](../../benchmarks/workloads.yaml).
