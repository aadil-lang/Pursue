"""Durable retention and background maintenance cleanup orchestration (P2-07 + P2-08A)."""

from __future__ import annotations

import logging
import re
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from typing import Any

from pursue_api.core.principal import TrustedTenantPrincipal
from pursue_api.domain.account_deletion import AccountDeletionService
from pursue_api.integrations.storage.base import ObjectStorageProvider
from pursue_api.persistence.document_repository import DocumentRepository
from pursue_api.persistence.postgres import PostgresStorageBoundary
from pursue_api.persistence.sqlite import SQLiteStorageBoundary

logger = logging.getLogger("pursue_api.domain.cleanup")

_KEY_TENANT_DOC_RE = re.compile(r"^v1/(?:stg|dl)/([^/]+)/([^/]+)/[^/]+$")


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


class DurableCleanupService:
    """Idempotent bounded cleanup handlers for sessions, tokens, pending uploads, and deletions."""

    def __init__(
        self,
        *,
        is_postgres_mode: bool,
        postgres_storage: PostgresStorageBoundary | None = None,
        sqlite_storage: SQLiteStorageBoundary | None = None,
        document_repository: DocumentRepository | None = None,
        object_storage: ObjectStorageProvider | None = None,
        account_deletion_service: AccountDeletionService | None = None,
        session_grace_seconds: int = 86400,
        preview_token_grace_seconds: int = 3600,
        pending_upload_grace_seconds: int = 3600,
        staging_orphan_age_seconds: int = 7200,
        batch_size: int = 50,
    ) -> None:
        self._is_postgres_mode = is_postgres_mode
        self._postgres_storage = postgres_storage
        self._sqlite_storage = sqlite_storage
        self._document_repository = document_repository
        self._object_storage = object_storage
        self._deletion_service = account_deletion_service
        self._session_grace_seconds = session_grace_seconds
        self._preview_token_grace_seconds = preview_token_grace_seconds
        self._pending_upload_grace_seconds = pending_upload_grace_seconds
        self._staging_orphan_age_seconds = staging_orphan_age_seconds
        self._batch_size = batch_size

    def cleanup_expired_sessions(self, *, now: datetime | None = None) -> dict[str, Any]:
        current = now or _utc_now()
        cutoff = current - timedelta(seconds=self._session_grace_seconds)
        if not self._is_postgres_mode or self._postgres_storage is None:
            return {"sessions_purged": 0, "skipped_local": True}
        with self._postgres_storage.public_transaction(read_only=False) as conn:
            row = conn.execute(
                "SELECT pub_purge_expired_auth_sessions(%s, %s) AS purged;",
                (cutoff, max(10, self._batch_size * 10)),
            ).fetchone()
        return {"sessions_purged": int(row["purged"]) if row else 0}

    def cleanup_preview_tokens(self, *, now: datetime | None = None) -> dict[str, Any]:
        current = now or _utc_now()
        cutoff = current - timedelta(seconds=self._preview_token_grace_seconds)
        if self._is_postgres_mode and self._postgres_storage is not None:
            with self._postgres_storage.public_transaction(read_only=False) as conn:
                row = conn.execute(
                    "SELECT pub_purge_expired_ai_preview_tokens(%s, %s) AS purged;",
                    (cutoff, max(10, self._batch_size * 10)),
                ).fetchone()
            return {"preview_tokens_purged": int(row["purged"]) if row else 0}
        if self._sqlite_storage is not None:
            cutoff_iso = cutoff.isoformat()
            with self._sqlite_storage.transaction() as conn:
                cur = conn.execute(
                    """
                    DELETE FROM ai_preview_tokens
                    WHERE expires_at <= ?
                       OR (consumed_at IS NOT NULL AND consumed_at <= ?);
                    """,
                    (cutoff_iso, cutoff_iso),
                )
            return {"preview_tokens_purged": int(cur.rowcount)}
        return {"preview_tokens_purged": 0}

    def cleanup_abandoned_uploads(self, *, now: datetime | None = None) -> dict[str, Any]:
        """Expire abandoned pending uploads & temporary download keys without deleting verified documents."""
        current = now or _utc_now()
        pending_cutoff = current - timedelta(seconds=self._pending_upload_grace_seconds)
        expired_pending_count = 0
        cleared_ephemeral_count = 0
        deleted_objects_count = 0

        if not self._is_postgres_mode or self._postgres_storage is None or self._document_repository is None:
            return {
                "abandoned_uploads_expired": 0,
                "ephemeral_downloads_cleared": 0,
                "objects_deleted": 0,
            }

        with self._postgres_storage.public_transaction(read_only=True) as conn:
            candidates = conn.execute(
                "SELECT * FROM pub_list_cleanup_document_candidates(%s, %s, %s);",
                (pending_cutoff, current, self._batch_size),
            ).fetchall()

        for cand in candidates:
            doc_id = str(cand["document_id"])
            tenant_id = str(cand["tenant_id"])
            reason = str(cand["cleanup_reason"])
            principal = TrustedTenantPrincipal.from_trusted_uuid(
                tenant_id, actor_id="system:retention_cleanup", auth_source="worker_job"
            )
            doc = self._document_repository.get_document(
                doc_id, owner_id=tenant_id, principal=principal
            )
            if doc is None:
                continue

            if reason == "abandoned_pending_upload":
                # Strict guard: NEVER delete or expire any verified/uploaded/encrypted document!
                if (
                    doc.upload_state != "pending_upload"
                    or doc.verified_at is not None
                    or doc.encrypted_object_key is not None
                ):
                    continue
                if doc.staging_object_key and self._object_storage is not None:
                    if self._object_storage.delete_object(doc.staging_object_key):
                        deleted_objects_count += 1
                self._document_repository.update_document(
                    replace(
                        doc,
                        upload_state="expired",
                        staging_object_key=None,
                        error_code="upload_intent_expired_cleanup",
                        error_message="Pending upload expired without completion and was cleaned up.",
                        updated_at=current.isoformat(),
                    ),
                    principal=principal,
                )
                expired_pending_count += 1
            elif reason == "expired_ephemeral_download":
                if doc.ephemeral_download_key and self._object_storage is not None:
                    if self._object_storage.delete_object(doc.ephemeral_download_key):
                        deleted_objects_count += 1
                self._document_repository.update_document(
                    replace(
                        doc,
                        ephemeral_download_key=None,
                        ephemeral_download_expires_at=None,
                        updated_at=current.isoformat(),
                    ),
                    principal=principal,
                )
                cleared_ephemeral_count += 1

        return {
            "abandoned_uploads_expired": expired_pending_count,
            "ephemeral_downloads_cleared": cleared_ephemeral_count,
            "objects_deleted": deleted_objects_count,
        }

    def cleanup_ephemeral_and_orphan_objects(
        self, *, now: datetime | None = None
    ) -> dict[str, Any]:
        """Reconcile orphan v1/stg/ and v1/dl/ objects missing an active DB record past grace age."""
        current = now or _utc_now()
        orphan_cutoff = current - timedelta(seconds=self._staging_orphan_age_seconds)
        if self._object_storage is None or self._document_repository is None:
            return {"orphans_deleted": 0}

        orphans_deleted = 0
        for prefix in ("v1/stg/", "v1/dl/"):
            objects = self._object_storage.list_objects(prefix, max_keys=self._batch_size)
            for obj in objects:
                last_mod = _parse_iso(obj.last_modified)
                if last_mod is not None and last_mod > orphan_cutoff:
                    continue
                match = _KEY_TENANT_DOC_RE.fullmatch(obj.object_key)
                if match is None:
                    continue
                tenant_str, doc_id = match.group(1), match.group(2)
                principal = None
                if self._is_postgres_mode:
                    try:
                        principal = TrustedTenantPrincipal.from_trusted_uuid(
                            tenant_str,
                            actor_id="system:retention_cleanup",
                            auth_source="worker_job",
                        )
                    except Exception:
                        continue
                doc = self._document_repository.get_document(
                    doc_id, owner_id=tenant_str, principal=principal
                )
                is_active_ref = False
                if doc is not None:
                    if prefix == "v1/stg/" and doc.staging_object_key == obj.object_key:
                        is_active_ref = doc.upload_state in (
                            "pending_upload",
                            "uploaded",
                            "verified",
                            "processing",
                        )
                    elif prefix == "v1/dl/" and doc.ephemeral_download_key == obj.object_key:
                        exp = _parse_iso(doc.ephemeral_download_expires_at)
                        is_active_ref = exp is not None and exp > current

                if not is_active_ref:
                    if self._object_storage.delete_object(obj.object_key):
                        orphans_deleted += 1

        return {"orphans_deleted": orphans_deleted}

    def cleanup_pending_deletions(self) -> dict[str, Any]:
        """Advance or finalize interrupted account-deletion jobs awaiting storage cleanup."""
        if not self._is_postgres_mode or self._postgres_storage is None or self._deletion_service is None:
            return {"deletions_retried": 0, "deletions_completed": 0}

        with self._postgres_storage.public_transaction(read_only=True) as conn:
            rows = conn.execute(
                "SELECT * FROM pub_list_pending_deletion_tenants(%s);",
                (min(20, self._batch_size),),
            ).fetchall()

        retried = 0
        completed = 0
        for row in rows:
            tenant_id = str(row["tenant_id"])
            deletion_id = str(row["deletion_id"])
            principal = TrustedTenantPrincipal.from_trusted_uuid(
                tenant_id,
                actor_id="system:account_deletion_cleanup",
                auth_source="worker_job",
            )
            retried += 1
            self._deletion_service.execute_revoke_keys(
                owner_id=tenant_id, deletion_id=deletion_id, principal=principal
            )
            self._deletion_service.execute_delete_storage_objects(
                owner_id=tenant_id, deletion_id=deletion_id, principal=principal
            )
            res = self._deletion_service.execute_purge_tenant_records(
                owner_id=tenant_id, deletion_id=deletion_id, principal=principal
            )
            if res.get("records_purged"):
                completed += 1

        return {"deletions_retried": retried, "deletions_completed": completed}
