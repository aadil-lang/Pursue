# ADR 0004: SQLCipher Encryption and OS Credential Storage

- **Status:** Accepted (supersedes the unencrypted Phase 1 Task 1 state in ADR 0002)
- **Date:** 2026-12-04

## Context
ADR 0002 established `DatabaseBoundary` and `StorageKeyProvider` with an unencrypted SQLite placeholder. Phase 1, Task 3 requires genuine at-rest database encryption before any candidate profile or resume data is persisted.

## Decision
1. **Driver**: Use `sqlcipher3` (`sqlcipher3.dbapi2`) with statically-linked SQLCipher 4 and verify `PRAGMA cipher_version;` on every connection initialization and health check. Remove any fallback to unencrypted standard-library `sqlite3`.
2. **Key Generation & Storage**: Generate a cryptographically secure random 256-bit key (`secrets.token_hex(32)`) on new database initialization and store it outside the database in the operating system credential manager via `keyring` (`OSKeyringStorageKeyProvider`):
   - Windows: Windows Credential Manager (`WinVaultKeyring`)
   - macOS: macOS Keychain
   - Linux: Secret Service (D-Bus / GNOME Keyring / KWallet)
3. **Fail-Closed Lifecycle**:
   - Never fall back to plaintext key files or unencrypted SQLite.
   - If a database file already exists on disk and its key is missing from the credential store, fail startup explicitly (`MissingEncryptionKeyError`) without overwriting or regenerating a key.
   - If the OS credential store is unavailable or locked, fail explicitly (`CredentialStoreError`).
4. **Test Isolation**: Provide `InMemoryTestKeyProvider` restricted strictly to `PURSUE_ENV=test` (enforced in `Settings`, `InMemoryTestKeyProvider`, and `select_key_provider`).
5. **Migrations**: Track schema state inside the encrypted database via `schema_migrations` (`persistence/migrations.py`).

## Consequences
- Database files on disk are encrypted at rest and rejected by standard `sqlite3`.
- **Key Loss Caveat**: Losing the OS credential entry (e.g., deleting the credential or migrating OS without migrating credentials) permanently renders the encrypted `.db` file unreadable, as there is no remote escrow or plaintext backup.
- **Threat Model Caveat**: OS credential storage protects data at rest when the user session is locked/offline, but does not protect against a compromised OS account or malware running under the same user privileges.
