# Executive architecture

MoleculeFlow accepts immutable model/input references and runs work asynchronously. PostgreSQL owns job state, claims, attempts, retry eligibility, audit events, and published result pointers. Python 3.12 and FastAPI serve the public and private APIs from one package. Workers have service credentials and call the private API. A reaper process uses the same transition module as the API and can restart independently. The baseline queues jobs in PostgreSQL and performs resource-aware pulls without a second durable queue.

```mermaid
flowchart TD
  C["Scientist or SDK"] --> API["Public and worker API"]
  W["CPU and GPU supervisors"] -->|"Pull, renew, commit"| API
  API --> DB["PostgreSQL queue and state"]
  R["Reaper"] --> DB
  API --> A["Immutable artifact store"]
  W --> P["Isolated inference processes"]
  API --> O["Logs, metrics, traces"]
  R --> O
  W --> O
```

On submission, validate the authenticated tenant, model digest, bounds and input ownership. Commit the job and initial event together. On a pull, select eligible work, persist a lease and return its grant after commit. An attempt runs outside the transaction. A worker uploads candidate output and asks the API to publish it. The API locks the job and checks the lease, attempt and immutable candidate before it commits the one result pointer. The client reads results through an authorized endpoint. See the [data model](data-model.md) and [protocol](../reliability/protocol.md).

Use Docker Compose for one control plane, one PostgreSQL instance, a reaper and one CPU mock supervisor on Windows 11 with WSL2. Use a local named volume behind the artifact API. At M7 the CPU Kubernetes validation can use a single API replica with a PVC or an approved object backend. Horizontal API validation requires shared durable artifact access. Worker replicas scale separately. GPU deployments use one exclusive advertised device per supervisor and verify child termination before capacity reuse.

The scheduling experiment compares FIFO, earliest deadline and profile-guided least slack on the same jobs and worker fleet. Soft deadlines drive ranking. All policies share eligibility, capacity and fairness constraints. Scientific adapters declare shape and memory requirements and publish a provenance manifest. Boltz starts with one job per batch. The CPU mock exercises bounded batching first. See [research and objective](differentiation.md).

## Source layout to implement

`src/moleculeflow/{api,db,scheduling,worker,adapters,artifacts,telemetry}/` houses the common package. `migrations/` owns schema history, `deploy/` owns Compose and Kubernetes, and `tests/` holds contract, integration, fault and deployment suites. Benchmarks use `benchmarks/`. Public clients, private supervisors and the reaper each have separate process entry points.

## Failure boundaries

The first deployment has a single PostgreSQL primary and a durable volume. It can recover from ordinary process restarts with intact storage. Database or artifact volume loss requires restore and has an explicit RPO. Workers may compute twice under a partition. Publication remains unique through fences and a unique result row. Resource containment relies on supervisor and node isolation. Hostile tenant code and hard deadlines are outside the baseline.

## Capacity and admission

A worker class declares operator-approved CPU, memory and GPU limits. Match hardware, model and tenant pool before scoring. Reject malformed or unsupported input with a typed error. Bound outstanding jobs and artifact bytes per tenant. Return 429 for tenant pressure and 503 for global overload or unavailable dependencies. Distinguish a temporarily empty ready set from a permanently unsupported model/resource request. Queue-age expiry turns no-capacity cases into visible terminal outcomes.

For experiments, measure device time spent on failed and duplicate attempts as well as successful inference. Compare cost per success under explicit worker-class rates and include model warm-up and idle capacity. Use those results to choose the deployment fleet. Profile-driven dispatch does not assume current cloud prices or optimally solve global placement.
