# Fault injection and acceptance oracles

Use two database sessions with barriers to control lock ordering. Do not rely on sleeps to infer that a competing transaction obtained a lock. Test process termination separately from an in-process exception. Record event ordering, DB time, process exit and client-observed outcomes.

| Fault | Trigger and interleaving | Required oracle |
|---|---|---|
| Submit fails before commit | Terminate API after inserting job but before commit | No committed job. Replay creates a single job. |
| Submit reply lost after commit | Drop socket after commit and disable the model before replay | Replay returns original job with its original settings and no duplicate quota debit. |
| Claim reply lost | Drop grant response after attempt and receipt commit | Replay obtains original disposition. No second attempt and no new occupied slot. |
| Lease expires behind artifact lock | Block a candidate row and let publication wait past lease expiry | Post-lock clock guard rejects publish. Reaper can subsequently close the old attempt. |
| Valid publish races cancellation | Arrange each lock ordering once | Commit-first returns one success and cancel conflict. Cancel-first returns terminal cancellation and stale publication rejection. |
| Worker partition and reboot | Disconnect API and leave the child alive, then register a fresh boot | Quarantine retains device ownership. Eligible work can retry elsewhere. Old grant cannot publish. |
| Upload dies after fsync | Interrupt after bytes become durable before metadata verification | Candidate is never publishable. Sweep eventually removes orphan. |
| GC races an upload | Tombstone before stalled writer resumes | Cannot verify or publish. Exact-version deletion and later inventory converge. |
| Result reply lost | Drop success after result transaction; retry after lease expires | Identical winning attempt/digest returns the original result. Any changed digest conflicts. |
| DB restored behind an old lease | Restore a snapshot, rotate worker identity, then submit old grant | Old worker credential is rejected and verified snapshot references remain valid. |
| Renewal event insert fails | Force the event insert to fail after the expiry update | Both writes roll back and renewal returns no success. |
| DB down during renew | Kill database during worker renewal attempt | Worker stops after conservative local authority window and quarantines slot until exit. Recovery bounded only after DB returns. |
| Retry budget exhausted | Fail three attempts with recoverable errors | Final FAILED has explicit cause, no live lease and no further claims. |

Assertions read the primary after reconnect. An acknowledged job must exist under intact-volume recovery. A declared storage-loss exercise checks restore objectives instead. A benchmark fault run includes evidence for unsuccessful and ambiguous operations, even if later resolved.
