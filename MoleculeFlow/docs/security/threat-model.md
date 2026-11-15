# Threat model

The reference deployment is an authenticated service for a trusted organization. Clients may send malformed or adversarial inputs. Worker images and operator-managed adapters are trusted. A compromised worker can read data from its active leases and can misrepresent output. Protect against that through scope reduction, signed or pinned images and isolation. Public hostile tenant hosting requires a separate design.

| Boundary | Threat | Required controls and evidence |
|---|---|---|
| Client to API | Guess job IDs or replay credentials | Tenant resolution from bearer principal, scoped role, generic 404 across tenants, TLS beyond loopback and rotation test. |
| Input to artifact store | Oversized streams, traversal, decompression and storage denial | Bounded body and decoded shape limits, generated paths, no arbitrary archive extraction or URL fetch, per-tenant bytes and rate quotas. |
| Worker to API | Spoof device, session takeover, stale result | Bind principal to pool/device and epoch, scope upload to attempt, verify fence and candidate ownership. Test expired and swapped session credentials. |
| Adapter to host | Code execution, external disclosure, resource exhaustion | Curated model catalog, no user-supplied plugin paths, pinned dependencies, nonroot child with constrained filesystem/network and runtime limits. Disable remote MSA by default. |
| API to storage | Mutable result object, leaked credentials | Separate API, GC and operator privileges. Pin object version or enforce immutable writes. Keep secrets out of events and result manifests. |
| Telemetry and release | Tenant or sequence disclosure in metrics, logs or CI | Allowlisted labels and fields. Redact tokens, filenames, raw molecular inputs, signed URLs and credentials. Scan output fixtures. |

M1 starts with local, tenant-scoped static bearer tokens from secret configuration and explicit operator role. M10 defines the external deployment posture. Shared GPU services cannot establish hardware isolation solely with resource limits. Source images and data licenses must be reviewed before redistribution.

The operational owner documents retention, delete policy, recovery, token rotation and incident contacts. An integrity incident freezes reads of affected artifacts, preserves evidence and triggers restore verification. A result pointer stays immutable even when its stored bytes are unavailable.
