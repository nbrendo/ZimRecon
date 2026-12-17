# Security, limitations and deployment

## In place
- API keys from the environment, compared in constant time, with viewer, analyst and operator roles; actor identity comes from the key.
- Secrets and data are ignored by Git; Compose ports bind to 127.0.0.1.
- Parameterised queries, bounded pagination, upload size limit, CSV formula guarding on exports.
- Audit and raw tables reject UPDATE, DELETE and TRUNCATE by trigger.

## Gaps to close before any production use
- **The audit trail is not tamper-proof.** The application role owns the tables and could drop the triggers. Use a separate migration role, grant INSERT/SELECT only, and ship events to independent write-once storage.
- No TLS, user accounts, SSO, key rotation or revocation, rate limiting or maker-checker approval. Run behind an authenticating TLS proxy.
- CLI actions are recorded as `system`; anyone with database credentials bypasses API roles.
- Raw files are only marked read-only; use object storage with retention locks. No encryption at rest, backup or retention policy.
- The API reads an upload fully into memory and processes it synchronously.

## Functional limitations
- One ledger-to-channel match per record; many-to-one only for settlement batches.
- A status change sent as a new record is treated as a conflicting reference, not an update.
- A card or mobile money transaction without a settlement batch reference is not checked for settlement.
- One run loads all transactions into memory; there is no date partitioning or archiving.
- Fixed UTC+2 business timezone and two-decimal currencies. Changing `currencies` or `business_timezone` in `rules.yaml` alone has no effect.
