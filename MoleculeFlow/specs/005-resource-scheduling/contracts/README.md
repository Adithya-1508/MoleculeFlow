# Contract scope: Resource-aware scheduling

Use hard resource filters and tenant caps before scoring. Scan at most 64 eligible candidates with a rotating cursor. Rotate eligible tenants and use configured priority tiers inside each tenant, with an age override after 300 seconds. Within eligible tier choose minimum nonnegative slack when a profile exists, else FIFO fallback. Tie by enqueue time and job ID.

Use the shared [OpenAPI contract](../../../contracts/openapi.yaml) and [worker protocol](../../../contracts/worker-protocol.md). Endpoints activate at their owning milestone.
