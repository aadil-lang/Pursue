"""Authenticated account lifecycle routes (crypto-shredding deletion and status)."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, Request, Response

from pursue_api.api.routes.auth import clear_session_cookie
from pursue_api.api.routes.profiles import get_owner_id
from pursue_api.api.schemas.account import (
    AccountDeleteRequestSchema,
    AccountDeletionStatusResponseSchema,
)
from pursue_api.core.config import Settings
from pursue_api.core.exceptions import ResourceNotFoundError
from pursue_api.core.principal import TrustedTenantPrincipal, get_current_trusted_principal
from pursue_api.domain.account_deletion import (
    BACKUP_RETENTION_LIMITATION_DISCLOSURE,
    AccountDeletionJobRecord,
    AccountDeletionService,
)
from pursue_api.domain.workflows import DurableWorkflowEngine

logger = logging.getLogger("pursue_api.api.routes.account")

router = APIRouter(prefix="/api/v1/account", tags=["account"])


def _get_deletion_service(request: Request) -> AccountDeletionService:
    return request.app.state.account_deletion_service


def _get_workflow_engine(request: Request) -> DurableWorkflowEngine:
    return request.app.state.workflow_engine


def _to_status_schema(job: AccountDeletionJobRecord) -> AccountDeletionStatusResponseSchema:
    return AccountDeletionStatusResponseSchema(
        deletion_id=job.deletion_id,
        status=job.status,
        workflow_id=job.workflow_id,
        keys_revoked_count=job.keys_revoked_count,
        objects_deleted_count=job.objects_deleted_count,
        pending_objects_count=len(job.pending_object_keys),
        records_purged=job.records_purged,
        last_error_category=job.last_error_category,
        last_error_message=job.last_error_message,
        requested_at=job.requested_at,
        completed_at=job.completed_at,
        updated_at=job.updated_at,
        backup_retention_disclosure=BACKUP_RETENTION_LIMITATION_DISCLOSURE,
        shared_catalog_preserved=True,
    )


@router.get(
    "/deletion-status",
    response_model=AccountDeletionStatusResponseSchema,
    summary="Inspect active tenant account deletion status and backup retention notice",
)
def get_account_deletion_status(
    request: Request,
    owner_id: str = Depends(get_owner_id),
    service: AccountDeletionService = Depends(_get_deletion_service),
) -> AccountDeletionStatusResponseSchema:
    principal: TrustedTenantPrincipal | None = getattr(
        request.state, "tenant_principal", None
    ) or get_current_trusted_principal()
    job = service.get_status(owner_id=owner_id, principal=principal)
    if job is None:
        raise ResourceNotFoundError("Account deletion job")
    return _to_status_schema(job)


@router.post(
    "/delete",
    response_model=AccountDeletionStatusResponseSchema,
    summary="Permanently delete the authenticated tenant account, keys, private objects, and Zone B records",
)
async def delete_authenticated_account(
    request: Request,
    response: Response,
    payload: AccountDeleteRequestSchema,
    owner_id: str = Depends(get_owner_id),
    service: AccountDeletionService = Depends(_get_deletion_service),
    workflow_engine: DurableWorkflowEngine = Depends(_get_workflow_engine),
) -> AccountDeletionStatusResponseSchema:
    settings: Settings = request.app.state.settings
    session_ctx = getattr(request.state, "hosted_session", None)
    principal: TrustedTenantPrincipal | None = getattr(
        request.state, "tenant_principal", None
    ) or get_current_trusted_principal()

    # 1. Verify exact confirmation phrase AND hosted OIDC session recency before mutating state.
    service.verify_reauthentication_and_confirmation(
        confirmation=payload.confirmation,
        session_ctx=session_ctx,
    )

    # 2. Inventory private storage keys BEFORE creating deletion job & revoking access.
    object_keys = service.collect_tenant_object_keys(
        owner_id=owner_id, principal=principal
    )
    job = service._repository.create_or_get_job(  # noqa: SLF001
        owner_id=owner_id,
        pending_object_keys=object_keys,
        principal=principal,
    )

    # 3. Enqueue durable deletion workflow cleanly under the trusted principal.
    wf = workflow_engine.enqueue(
        owner_id=owner_id,
        profile_id=None,
        workflow_kind="account_deletion",
        idempotency_key=f"account_deletion:{owner_id}:{job.deletion_id}",
        trigger_type="manual",
        input_refs={"deletion_id": job.deletion_id},
        principal=principal,
    )
    job = service._repository.update_job_state(  # noqa: SLF001
        deletion_id=job.deletion_id,
        owner_id=owner_id,
        status=job.status,
        workflow_id=wf.workflow_id,
        principal=principal,
    )

    # 4. Run durable workflow immediately; if S3 deletion fails partially, workflow remains retrying for cleanup cron.
    exec_res = await workflow_engine.process_workflow_by_id(
        workflow_id=wf.workflow_id,
        owner_id=owner_id,
        principal=principal,
    )

    if settings.runtime_mode == "hosted_postgres":
        clear_session_cookie(response, settings)
    response.headers["Cache-Control"] = "no-store"

    wf_final = exec_res.workflow or wf
    if wf_final.status == "completed":
        rs = wf_final.result_summary or {}
        rev_keys = rs.get("revoke_keys", {})
        del_objs = rs.get("delete_storage_objects", {})
        return AccountDeletionStatusResponseSchema(
            deletion_id=job.deletion_id,
            status="completed",
            workflow_id=wf_final.workflow_id,
            keys_revoked_count=int(rev_keys.get("keys_revoked_count", job.keys_revoked_count)),
            objects_deleted_count=int(
                del_objs.get("objects_deleted_count", len(object_keys))
            ),
            pending_objects_count=0,
            records_purged=True,
            requested_at=job.requested_at,
            completed_at=wf_final.completed_at,
            updated_at=wf_final.updated_at,
            backup_retention_disclosure=BACKUP_RETENTION_LIMITATION_DISCLOSURE,
            shared_catalog_preserved=True,
        )

    # Fetch updated partial-failure job (still accessible under principal before final purge).
    refreshed = service.get_status(owner_id=owner_id, principal=principal) or job
    return _to_status_schema(refreshed)
