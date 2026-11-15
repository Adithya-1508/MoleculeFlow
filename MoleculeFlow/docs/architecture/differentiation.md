# MoleculeFlow: scientific adapters and differentiation research

Research date: 2026-11-12. This is a research contribution to the planning package, not an implementation or a performance report. **Verified** denotes a source-backed fact. **Proposal** denotes a MoleculeFlow design choice. **Unknown** requires measurement or owner approval. Source URLs below are intended for the final package's source register.

## Existing systems: evidence and implications

| System | Verified capability | Adopt or learn | Avoid in initial MoleculeFlow |
|---|---|---|---|
| Ray Serve | Request batching accepts configurable size and timeout, including a custom size function; autoscaling uses replica/request pressure [S1, S2] | Explicit batch cost units, stable item-to-output mapping, capacity control | Adding Ray's runtime merely to implement a small durable job service; do not claim batching alone differentiates MoleculeFlow |
| NVIDIA Triton | Dynamic batching targets stateless models and controls delay/queue policy; preferred sizes should be justified by model performance [S3] | Per-adapter capability declaration; tune against measurements | Assuming every molecular model can be tensor-batched or adopting fixed preferred sizes without profiling |
| BentoML | Adaptive batching adjusts request grouping based on recent traffic and execution behavior [S4] | Measure batch latency and cap waiting; compare against an adaptive baseline if claiming adaptive benefits | Calling adaptive batching a novel invention |
| vLLM | Supports PagedAttention and continuous batching among its inference optimizations [S5] | A model-specific engine can sit behind an adapter if later required | Applying autoregressive KV-cache techniques directly to a molecular diffusion model without a compatible execution model |

MoleculeFlow's defensible contribution is the combination of auditable long-running scientific jobs, explicit failure semantics, and experimentally evaluated scheduling. It should not claim to outperform these platforms broadly. A tiny CPU mock measures control-plane correctness, not GPU inference efficiency.

## Differentiator evaluation

Scores are planning judgments, 1–5, not research measurements. Complexity 5 means hardest; other scales 5 mean strongest. Novelty means potential distinction for this portfolio, not a claim of published algorithmic originality.

| Candidate | Novelty | Useful | Feasible | Complexity | Measurable impact | Solo fit | Role relevance | Decision |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| Deadline-aware scheduling with empirical runtime/memory profiles | 2 | 4 | 4 | 3 | 5 | 4 | 5 | Recommended primary; batching is an optional experiment |
| Cost-aware placement across heterogeneous devices | 2 | 4 | 3 | 4 | 4 | 2 | 5 | Defer: needs multiple real device profiles and prices |
| Adaptive batch size and waiting window | 1 | 4 | 4 | 3 | 5 | 4 | 5 | Use bounded form within secondary experiment |
| Failure-aware placement using empirical device reliability | 2 | 3 | 3 | 4 | 4 | 2 | 4 | Defer: sparse failure observations produce misleading scores |
| Reproducibility-first execution with verifiable manifests | 2 | 5 | 5 | 2 | 4 | 5 | 5 | Recommended secondary |
| GPU fragmentation-aware placement | 2 | 4 | 2 | 5 | 4 | 1 | 5 | Defer: allocator fragmentation is not equivalent to free VRAM |
| Scientific workflow DAG scheduling | 1 | 4 | 4 | 5 | 4 | 2 | 4 | Defer: general workflow execution expands product scope |

### Secondary: reproducibility-first execution

**Problem.** A successful process exit alone does not identify the exact model, preprocessing artifacts, configuration, dependency stack, or output bytes. A job that ran cannot necessarily be re-executed or scientifically compared later.

**Proposal.** Every successful result has a canonical execution manifest and a complete, verified artifact inventory. Manifest fields include adapter ABI/version; model code commit; image digest; checkpoint digests; input, MSA, and preprocessing digests; effective defaults/configuration; random seed; runtime/library/driver versions; device identity; precision; deterministic-mode settings; output checksums; scientific validator version; and per-output validation decisions. Hash a canonical JSON serialization using SHA-256. Record manifest digest in the atomic logical result commit. Provenance is immutable after publication. Raw inputs are never embedded in metric labels or logs.

**Baseline.** Jobs store only input, model name, output URI, and state. **Improvement.** The same execution path emits and validates the manifest and immutable artifact inventory. Compare completeness, corruption detection, reproducibility diagnosis success, and incremental CPU, storage, and completion-time overhead. Do not introduce automatic cross-job result reuse: reproducibility metadata is not sufficient evidence for semantic interchangeability, and cache reuse risks tenant leakage and stochastic-result confusion.

**Formal objective.** Maximize verified coverage V/N, where a result is verified only if every required field and artifact digest passes policy, subject to publication safety and bounded added overhead. The release gate is V=N for accepted successes, not a numerical speedup. Track ΔT = T_manifest − T_baseline and Δbytes; publish measurements and confidence intervals. A deliberate corrupt object must be detected before publication or by a later integrity audit; distinguish those two cases.

**Reproducibility levels.** R0 traceable environment/provenance; R1 identical mock bytes; R2 repeat scientific inference within an explicitly defined, model-specific tolerance under a pinned environment. R2 is experimental and cannot be inferred from a common seed. No cross-hardware bitwise guarantee. PyTorch explicitly documents that reproducibility can vary across releases/platforms [S9].

**Evaluation.** Re-run 100 mock fixture jobs over restarts; verify byte identity. Vary one manifest component at a time and require distinct execution identity. Inject absent outputs, altered bytes, altered configuration, missing checkpoint identity, stale adapter versions, and duplicate commits. For a real model, fix a small public fixture set; independently validate parsing, entity correspondence, coordinate finiteness, and confidence schema; report distribution of structural differences across repeated seeds/runs. Scientific tolerances must be reviewed before any R2 claim.

### Primary: deadline-aware scientific scheduling; optional bounded batching

**Why selected.** Provenance is necessary but alone gives weak performance differentiation. A measured scientific scheduler, with honest failure evidence, demonstrates resource modeling, concurrency, uncertainty and benchmarking. Existing scheduling/batching approaches already cover this territory; the portfolio contribution is a carefully bounded and reproducible engineering evaluation, not a new algorithm claim.

**Core scheduler independent of batching.** Begin with batch size one for every adapter. A worker pull offers one available exclusive execution slot of a specific approved resource class. Candidate jobs must fit model/device requirements, memory profile, tenant concurrency quota and readiness time. Choose among at most K=64 ready candidates: first the oldest aged job (waiting at least A_max=300 seconds), otherwise the smallest nonnegative predicted slack among jobs with usable estimates and deadlines; if none qualify, the oldest ready job. Keep infeasible deadline work as best effort and annotate `predicted_deadline_miss`; deadlines do not cause implicit cancellation. Break all ties by durable enqueue timestamp and job ID. A bounded cursor scan must eventually visit every eligible ready row so an incompatible prefix cannot permanently hide schedulable work. Selection and claim are separate: revalidate under short database locks, reserve the worker slot and increment the attempt fence atomically. This is pull-side scheduling, not globally optimal placement.

**Profiles.** Key by model/code/weight/config digest, resource class, precision and shape bucket. Store sample count, p50/p95 execution duration, peak reserved-memory maximum, observation range and version. Use profiles only inside their observed input domain. Proposed defaults: at least 20 qualifying samples before marking an empirical profile usable, and 20% memory headroom. Twenty samples yield a noisy p95, not a statistical safety guarantee. Until qualification, use a reviewed conservative resource envelope and label deadline estimates unavailable; unknown memory bounds cannot authorize GPU work. Include transfer and cold-load estimates when predicting completion. Report calibration error and missed-deadline rates. Profiles are operator-approved artifacts initially, not an online learning subsystem.

**Formal core objective.** For fixed worker capacity and admitted workload, minimize J = Σ_i w_i·1[C_i>d_i] + λ·Σ_i max(0,C_i−d_i)/s_i, with optional cost term μ·Σ_w rate_w·busy_seconds_w, where s_i is a declared scaling duration. Evaluate deadline-bearing jobs only for tardiness; report all-job throughput and waiting separately. Subject to immutable job semantics, exclusive device slots, compatible resources, tenant concurrency caps and lease/publication safety. Costs are scenario inputs, not live pricing facts. The heuristic only approximates this objective; bounded candidate selection, estimation errors, resource heterogeneity and non-preemption can all defeat EDF-like choices.

**Core baselines.** FIFO, earliest-deadline-first without runtime feasibility, and shortest-estimated-processing-time. Run identical traces and resource budgets. Ablate age override and profile-guided least slack separately. Single-job Boltz workloads can validate the scheduler without any Boltz tensor batching.

**Batching defaults and boundaries.** For the deterministic mock only, start with B_max=8 and W_max=25 milliseconds; these are experiment parameters, not universal production defaults. No batch waiting holds a database transaction or pre-reserved GPU slot. Preserve per-item leases, outcomes and cancellation behavior. All-or-nothing output publication for an entire batch is not required; each valid still-owned item can commit independently.

**Eligibility.** Only adapters that explicitly declare independent-item tensor batching and deterministic item mapping. The mock qualifies. Boltz does not qualify initially. A directory accepted by a CLI is not evidence that it provides suitable cross-job tensor batching.

**Policy.** Use non-preemptive scheduling. A deadline is a soft completion objective, not a guarantee. Partition eligible jobs by tenant isolation boundary, adapter version, model/weights digest, precision, execution settings affecting shapes, and declared shape bucket. Let q_i be enqueue time, d_i optional deadline, m̂(B) a conservative peak-memory estimate and t̂95(B,w) a p95 duration estimate for batch B on worker class w. All estimates are versioned by model, worker class and batch shape. Missing estimates force batch size one; they cannot authorize optimistic batching.

At each eligible pull: choose the anchor with the core scheduler above. Build a batch greedily from the first K compatible ready jobs; include a candidate only if size ≤ B_max, m̂(B) ≤ configured usable budget, and now + t̂95(B,w) ≤ min deadline in B. For already infeasible deadlines, run the anchor alone rather than indefinitely refusing it. Waiting may continue only until min(anchor enqueue + W_max, earliest deadline − t̂95). Waiting never holds a database transaction open. At dispatch, revalidate all selected rows and reserve their attempts atomically; selection lost to another worker is rebuilt. Job age fairness is best-effort under sustained overload, not a starvation proof.

**Objective.** Evaluate a constrained trade-off: minimize weighted deadline miss rate plus λ·device-seconds per success, subject to maximum waiting policy, memory budget, compatibility, and tenant admission constraints. This is a bounded heuristic, not a proven optimizer. The full dynamic placement/batching problem is not solved by this proposal.

**Baselines.** (1) FIFO batch size one; (2) FIFO fixed B_max/W_max; (3) earliest-deadline-first without batching. Keep the inference implementation, resources, admission limits, traces and random seeds equal. Ablate shape bucketing, p95 estimation, and deadline-aware wait independently.

**Workloads.** Uniform and heavy-tailed service times; bimodal shapes; Poisson arrivals and bursts; load 0.3/0.6/0.9/1.2 times measured single-worker capacity; no deadlines, relaxed deadlines, and tight deadlines. Include adversarial mixes with a very large old job. Separate CPU simulation, real CPU batching, and GPU evidence. A simulated GPU cannot support GPU throughput claims.

**Metrics.** Throughput, deadline miss fraction, p50/p95/p99 queue/completion latency, per-tenant waiting distribution, successful items/device-second, batch-size distribution, scheduling CPU overhead, OOM rate, and rejection rate. Deadline miss denominator includes accepted jobs that fail or never finish by their deadline. Cancelled jobs are reported separately; do not discard unsuccessful jobs silently. Run at least five independent seeded trials for synthetic workloads, retain raw event data, report uncertainty, and use the same arrival trace for paired comparisons. Production activation requires predeclared acceptable tail-latency and failure regression limits; no speedup target is claimed as achieved.

## Scientific model integration

### Verified facts and unresolved sizing

The official Boltz repository states that code and model weights are MIT licensed [S6]. Retain license notices and verify licenses for actual pinned dependencies, data and checkpoints; repository licensing does not automatically resolve rights to user datasets or external MSA services.

Boltz prediction accepts YAML; outputs include structures, confidence information, optional affinity outputs and arrays. MSA may be precomputed or obtained through an external service [S7]. Its CLI exposes seed, sampling/recycling settings and parallel-sample controls [S8]. These are distinct from cross-job batch size.

The inspected official open-source documentation does **not** establish one universal minimum VRAM for every input. Required memory and time must be profiled against bounded input shapes, parameters and pinned versions. NVIDIA's Boltz-2 NIM support matrix specifies a 48 GB minimum for that NIM product [S10]; that is not a minimum for the open-source adapter. Do not promise that an unspecified laptop NVIDIA GPU runs Boltz. Record GPU model, VRAM and driver first, then choose an optional feasible smoke fixture. CPU-only mock development remains the required baseline.

### Proposed adapter contract

Operations: describe → validate_input → estimate_resources → prepare → load → execute → validate_outputs → close. `describe` declares adapter version, supported input schema versions, device requirements, deterministic mode support, maximum batch size, compatibility-key fields, and expected output roles. `execute` receives a bounded ordered list of item envelopes, a cancellation signal and an output directory. Returns one explicit outcome per item keyed by job/attempt ID; never rely solely on positional order. All per-item errors are typed. Adapter implementations cannot publish logical results directly.

The worker supervisor owns lease renewal, attempt credentials, process isolation, deadline/timeout enforcement, staging, digest verification and final commit. Execute model work outside the HTTP/heartbeat event loop. Cancellation is cooperative initially, followed by subprocess termination after grace; a killed process has no right to commit. Parent termination must not leave a child reusing its GPU slot. Leases fence publication, but fencing alone cannot stop stale physical GPU work.

Use an isolated process per Boltz attempt initially. Its cold model load is measured as part of the attempt and reported separately. Weights are prefetched and verified by an administrator before the worker advertises readiness. Forbid automatic runtime downloads and implicit latest-model resolution. Warm persistent execution may be introduced only after memory-leak/fragmentation and restart tests; it is not required for the first scientific integration.

A Boltz input package contains a validated YAML description and referenced immutable MSA/structure artifacts. Resolve paths only under the attempt workspace; reject path traversal, absolute paths, symlinks escaping the root and arbitrary URLs. Default network egress is disabled. An external MSA request would transmit sequence data and requires an explicit deployment policy and user consent; precomputed MSA is the baseline.

Expected outputs are declared by the requested task. Structure-only success does not require affinity files; an affinity task must contain its required affinity result. Validate required files independent of exit code. Parse mmCIF with a bounded parser; validate finite coordinates, nonempty expected entities and bounded sizes. Validate confidence JSON against the pinned adapter schema and documented units. Low confidence is a scientific quality annotation, not automatically an infrastructure failure. Do not label predicted affinity as experimentally proven binding or convert scientific units through undocumented formulas.

### Memory and batching rules

An exclusive GPU worker has one physical inference slot initially. Other processes must not share that device in the supported deployment. Model estimates include weights, activations, workspace, input tensors, output tensors, framework overhead and a configurable safety margin. Free VRAM observations are advisory, not reservations. Track peak allocated and reserved memory where the framework allows. PyTorch uses a caching allocator; emptying cache does not free live tensors [S11]. Restart the isolated process after OOM, record the failed resource profile and avoid repeated identical OOM retries. The scheduler must not silently lower sampling fidelity or change scientific parameters to fit memory.

No MIG, MPS, device time-slicing, multi-node inference, tensor parallelism, user-uploaded executable models, or cross-tenant batching in the first release. Those require separate isolation and model-capability designs.

## Source register

All checked on 2026-11-12. Official documentation URLs can change; the final implementation milestone must pin software releases and immutable model/checkpoint digests.

- S1 Ray Serve request batching: https://docs.ray.io/en/latest/serve/advanced-guides/dyn-req-batch.html
- S2 Ray Serve autoscaling: https://docs.ray.io/en/latest/serve/autoscaling-guide.html
- S3 NVIDIA Triton batchers: https://docs.nvidia.com/deeplearning/triton-inference-server/user-guide/docs/user_guide/batcher.html
- S4 BentoML adaptive batching: https://docs.bentoml.com/en/latest/get-started/adaptive-batching.html
- S5 vLLM overview: https://docs.vllm.ai/en/latest/
- S6 Official Boltz repository/license statement: https://github.com/jwohlwend/boltz
- S7 Boltz prediction formats and outputs: https://github.com/jwohlwend/boltz/blob/main/docs/prediction.md
- S8 Boltz CLI source: https://github.com/jwohlwend/boltz/blob/main/src/boltz/main.py
- S9 PyTorch reproducibility: https://docs.pytorch.org/docs/2.15/notes/randomness.html
- S10 NVIDIA Boltz-2 NIM support matrix: https://docs.nvidia.com/nim/bionemo/boltz2/1.5.0/support-matrix
- S11 PyTorch CUDA memory management: https://docs.pytorch.org/docs/stable/notes/cuda

## Activation criteria

Freeze each arrival trace and train/calibration split before inspecting comparisons. Use held-out shape and arrival mixes. Test identical selected model, resource bounds, tenant rotation and aging across policies. With similar aggregate admission, enable profile-guided least slack only if its paired on-time success improves by at least five percentage points over FIFO on the declared mixed deadline workload, with no increase in failed jobs, no more than 10% p95 wait regression for best-effort jobs, and no out-of-bound claim overhead. Set the proposed claim p95 budget at 50 ms on the reported bench hardware. Publish confidence intervals and retain FIFO when evidence is inconclusive. Report EDF independently. The gate is a design threshold and has no measured result.

Enable batching only per certified adapter and profile. Require identical mock result bytes, one result per job, no mixed-tenant batches, all recovery scenarios passing, and at least 10% more successful items per worker-second with no more than 25 ms p95 queue-wait regression on the declared saturated workload. A workload that misses the gate keeps batch size one. The bounded wait is dispatch policy time, not an end-to-end latency guarantee.

## Exact ordering within the eligibility envelope

At M4, filter by admitted model, resource envelope, ready time and tenant capacity. Choose the next eligible tenant using persisted round-robin position per resource pool and move that position only on successful claim. Within that tenant, consider up to 64 candidates using a stable bounded scan. The 300-second age override chooses the oldest candidate first across priority tiers. Otherwise choose the smallest numeric priority tier present, then apply the selected policy within that tier. FIFO ranks by enqueue time and UUID. EDF ranks dated jobs by deadline, followed by undated jobs in FIFO order. Profile-guided least slack ranks feasible dated jobs by slack `deadline − DB now − estimated remaining duration`; when no such candidate qualifies, use FIFO and record the estimate status. Tie by enqueue time and UUID. Preserve the same age, fairness and filters in all policy runs. Bounds and lock contention make this approximate. Evaluate latency and fairness on mixed tenants and deliberately incompatible queue prefixes.
