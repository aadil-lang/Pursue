# ADR 0002: SQLite Persistence with an Encryption-Ready Boundary

- **Status:** Accepted
- **Date:** 2026-12-04

## Context
PURSUE stores sensitive candidate information locally. Full database encryption (e.g., SQLCipher + OS keychain key management) is planned, but not yet implemented in Phase 1, Task 1.

## Decision
Introduce `DatabaseBoundary` and `StorageKeyProvider` protocols in `pursue_api.persistence.database`, backed by `SQLiteStorageBoundary` and `UnencryptedStorageKeyProvider`. Health responses explicitly report `database.encrypted: false` until actual encryption is wired and verified.

## Consequences
- Domain services depend only on `DatabaseBoundary`.
- We avoid claiming encryption is active before it is implemented and tested.
