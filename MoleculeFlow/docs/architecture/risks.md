# Risk register

| Risk | Severity | Mitigation and validation | Owner gate |
|---|---|---|---|
| Stale attempt publishes | Critical | Job row lock, post-lock DB time, current fence/session guard and one result row. Force expired worker to commit after takeover. | M3 |
| Missing bytes referenced by result | Critical | Immutable verified candidates, atomic result link, GC exclusion, independent restore test. | M3, M7 |
| Cross-tenant data access | Critical | Tenant-derived access checks, worker attempt scopes, composite FKs, guessed-ID tests. | M1, M10 |
| Retry duplicates external side effects | High | Adapters write only attempt-scoped outputs, deny egress for certified runtime. | M6 |
| GPU kernel continues after fence loss | High | Quarantine device and confirm process tree exit before reuse. | M4 |
| Scheduling policy starves long jobs | High | Tenant fairness, aging, cold-profile fallback, saturated workload tests. | M4, M9 |
| Model or VRAM fit unverified | High | Pin model and test bounded shape fixtures on actual GPU. Keep mock path independent. | A02 |
| PostgreSQL hot queue saturates | High | Bounded scans, indexes, pool isolation for renewals, bloat monitoring and load ramp. | M9 |
| Backups miss objects | High | Store manifest/object versions and verify restore against DB references before serving. | A03 |
| Batching changes output or crosses tenant | High | Certified adapter only, strict compatibility key, one fence per item, output count/identity checks. | M5 |
| 8 GB host thrashes | Medium | CPU-only local profile, constrained WSL memory, run cluster and GPU separately. | M0 |
| Misleading benchmark or scientific claims | High | Publish seeds, baselines, failures, variance and fixture validity limits. | M9, M10 |
