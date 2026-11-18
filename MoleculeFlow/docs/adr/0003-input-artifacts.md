# ADR 0003 — Durable tenant input artifacts

Status: approved by the owner for T102 on 2026-11-18. This ratifies the
Linux-local part of D03.

## Admission and replay

Transport and the required artifact media header each accept one parameter-free
token pair. Normalize ASCII media-type case after trimming outer HTTP spaces
and tabs. Duplicate or malformed headers are rejected. The only new M1 media
type is application/octet-stream. The mock accepts opaque bytes including
zero bytes. T101 checks each verified input against the selected model's
media and size policy independently.

Count actual streamed bytes and compute SHA-256. Compare an optional lowercase
hex SHA-256 assertion on every streamed request, including replay. A mismatch
returns 422. A valid declared Content-Length does not determine quota, identity
or the actual stream bound. The HTTP server still enforces message framing.

Reject a new upload as 422 when any full signature in the following table
matches at its zero-based offset. Bytes shorter than offset plus signature
length do not match that signature. The tar end-only marker requires 1024
initial zero bytes, which intentionally also matches opaque all-zero prefixes.
The maximum inspected prefix is 1024 bytes. This policy covers listed
signatures. It performs no extraction or decompression.

| Container | Offset | Hex bytes |
|---|---:|---|
| ZIP local, empty, split and spanned markers | 0 | 504b0304, 504b0506, 504b0708, 504b3030 |
| gzip | 0 | 1f8b |
| bzip2 | 0 | 425a68 |
| xz | 0 | fd377a585a00 |
| 7z | 0 | 377abcaf271c |
| RAR 1.5–4.x and 5.x | 0 | 526172211a0700, 526172211a070100 |
| POSIX and GNU tar | 257 | 757374617200, 757374617220 |
| Tar end-only marker | 0 | 1024 zero bytes |

A completed tenant and v1 upload key binds digest, size, and normalized
artifact media type. Identical replay streams and hashes its body and returns
200 with the original metadata, even at storage quota. A different identity
returns 409, including a syntactically valid media type outside the allowlist.
A malformed header still fails validation. An active writer returns 409.
After its deadline a retry can create a new reservation under a fresh identity
while the old reservation remains charged. Its old writer cannot verify.
Committed metadata and the receipt survive response loss and restart.
Completed keys are retained with the artifact. Unfinished receipts are retained
for at least the 24-hour grace, and reclaimed identities remain fenced.

## Storage and accounting

Use a dedicated, access-controlled Linux-local filesystem such as ext4, with
working exclusive creation, hard links, advisory directory locks, and file and
directory fsync. Only the application and its offline reconciler may write the
root. Keep one database and one shared local root for this profile. Use a
durable Linux volume in WSL2 or Docker and keep at least 10 GiB of physical
host headroom. The durability envelope covers recoverable process and OS
crashes on functioning storage. Network mounts, Windows-mounted directories
and filesystems without these guarantees are outside this envelope.

The global artifact admission lock precedes the tenant and artifact locks.
Reserve the full effective input bound in PostgreSQL before accepting bytes
and charge verified actual sizes, reservations, and unreclaimed tombstones.
Before writing, check available filesystem space against the 10 GiB floor
plus all outstanding reservation charges. Each later writer sees earlier
reservations or their already-published bytes on the filesystem.
Publish using a temporary file and an atomic no-clobber hard link. The staging
and final names refer to the same inode during publication. Fsync file and
directory before the transaction records verified metadata. The finalizer
rechecks the writer deadline with database time. Downloads verify size and
digest before sending headers and stream from that same open file descriptor.

The reconciler tombstones expired, unreferenced reservations under the same
database lock order. After the writer deadline plus grace, it takes an
exclusive filesystem lock, removes the exact staging and final names, and
fsyncs the directory before releasing accounting. Writers acquire a shared
filesystem lock and recheck database authority before opening a staging file.
This fences a delayed writer even if it resumes after reclamation. An
interrupted physical deletion can be repeated. Verified artifacts are outside
orphan reconciliation.

## Alternatives and compatibility

Model-bound upload would add a required public field and prevent reuse.
Format parsers and extraction add attack surface without a requirement from
the M1 mock. Object storage would add a new durability and operating profile.
The chosen policy clarifies pre-release v1 with the existing fields and error
envelope. The current Artifact schema already permits zero bytes.

Migration 002 adds reservation and receipt metadata with the existing artifact
identity and preserves migrations 000 and 001. The migration runner validates
the prior schema and applies the new SQL transactionally. Rolling back the
application to T101 requires stopping traffic and restoring its matching
database snapshot and artifact volume together. Reconcile any acknowledgments
since the snapshot before reopening.
