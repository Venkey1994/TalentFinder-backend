"""
Webhooks Router - Receive callbacks from Control Plane
"""
from fastapi import APIRouter, Header, HTTPException, Depends, Request
from pydantic import BaseModel
from typing import Optional, Dict, Any
from sqlalchemy.ext.asyncio import AsyncSession
import logging

from app.database import get_db
from app.services.dispute import DisputeService
from app.services.notification import NotificationService
from app.services.audit import log_audit
from app.models.audit import AuditAction
from app.config import settings

router = APIRouter()
logger = logging.getLogger(__name__)


class DisputeResolution(BaseModel):
    """Dispute resolution details from Control Plane"""
    status: str  # APPROVED | REJECTED
    units_restored: float
    refund_transaction_id: Optional[str] = None
    resolution_notes: str
    resolved_at: str
    resolved_by: str


class DisputeWebhookData(BaseModel):
    """Data payload from Control Plane dispute webhook"""
    control_plane_dispute_id: str
    data_plane_dispute_id: Optional[str] = None
    tenant_id: str
    consumption_log_id: str
    unit_type: str
    units_requested: float
    resolution: DisputeResolution
    notification_message: Optional[str] = None


class DisputeWebhookPayload(BaseModel):
    """Complete webhook payload"""
    event_type: str
    timestamp: str
    data: DisputeWebhookData


@router.post("/webhooks/dispute-resolution")
async def receive_dispute_resolution(
    payload: DisputeWebhookPayload,
    x_api_key: str = Header(..., alias="X-API-Key"),
    db: AsyncSession = Depends(get_db)
):
    """
    Webhook endpoint to receive dispute resolution from Control Plane.

    Control Plane calls this after BI Admin approves/rejects a dispute.

    **IMPORTANT**: This endpoint does NOT retry failed webhooks.
    Must return 200 OK immediately to confirm receipt.
    """
    logger.info(f"[WEBHOOK] Received dispute resolution: {payload.event_type}")

    # 1. Validate API key
    expected_key = settings.DATA_PLANE_API_KEY or settings.ADMIN_API_KEY
    if not expected_key:
        logger.error("[WEBHOOK] DATA_PLANE_API_KEY not configured!")
        # Still return 200 to avoid blocking Control Plane
        return {
            "status": "error",
            "message": "API key not configured"
        }

    if x_api_key != expected_key:
        logger.error(f"[WEBHOOK] Invalid API key received")
        raise HTTPException(status_code=401, detail="Invalid API key")

    # 2. Extract data
    cp_dispute_id = payload.data.control_plane_dispute_id
    resolution = payload.data.resolution
    tenant_id = payload.data.tenant_id

    logger.info(f"[WEBHOOK] Processing dispute: {cp_dispute_id}")
    logger.info(f"[WEBHOOK] Status: {resolution.status}")
    logger.info(f"[WEBHOOK] Units restored: {resolution.units_restored}")

    try:
        # 3. Set tenant schema context
        from sqlalchemy import text
        tenant_schema = f"tenant_{tenant_id.replace('-', '_')}"
        await db.execute(text(f"SET search_path TO {tenant_schema}"))

        # 4. Update local dispute record
        dispute_service = DisputeService(db)
        result = await dispute_service.update_dispute_from_webhook(
            control_plane_dispute_id=cp_dispute_id,
            status=resolution.status,
            units_restored=resolution.units_restored,
            resolution_notes=resolution.resolution_notes,
            resolved_by=resolution.resolved_by,
            resolved_at=resolution.resolved_at,
            refund_transaction_id=resolution.refund_transaction_id
        )

        if result["status"] == "not_found":
            logger.warning(f"[WEBHOOK] Dispute not found locally: {cp_dispute_id}")
            # Still return success - CP doesn't need to know
            return {
                "status": "success",
                "message": "Processed (not found locally)"
            }

        # 5. Send notification to tenant
        try:
            notification_service = NotificationService(db)

            if resolution.status == "APPROVED":
                message = (
                    payload.data.notification_message or
                    f"Your refund request has been approved. "
                    f"{resolution.units_restored} {payload.data.unit_type} units have been restored."
                )
                notification_type = "dispute_approved"
            else:
                message = (
                    payload.data.notification_message or
                    f"Your refund request has been reviewed. "
                    f"Reason: {resolution.resolution_notes}"
                )
                notification_type = "dispute_rejected"

            await notification_service.send_notification(
                tenant_id=tenant_id,
                message=message,
                notification_type=notification_type,
                related_entity_type="dispute",
                related_entity_id=cp_dispute_id
            )

            logger.info(f"[WEBHOOK] Notification sent to tenant {tenant_id}")

        except Exception as notif_error:
            logger.error(f"[WEBHOOK] Failed to send notification: {notif_error}")
            # Don't fail the webhook for notification errors

        logger.info(f"[WEBHOOK] Successfully processed dispute: {cp_dispute_id}")

        # 6. Return success immediately
        return {
            "status": "success",
            "message": "Webhook processed successfully",
            "dispute_id": result.get("dispute_id"),
            "resolution_status": resolution.status
        }

    except Exception as e:
        logger.error(f"[WEBHOOK] Error processing webhook: {e}")
        import traceback
        traceback.print_exc()

        # Still return 200 OK to avoid blocking Control Plane
        # Log the error for manual investigation
        return {
            "status": "error",
            "message": f"Error processing webhook: {str(e)}",
            "error_logged": True
        }


# ============================================================
# RAZORPAY PAYMENT WEBHOOK
# ============================================================

@router.post("/webhooks/razorpay")
async def razorpay_webhook(
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """
    Razorpay webhook endpoint for async payment event verification.

    Handles:
    - payment.captured: Confirm payment, update billing_transaction status
    - payment.failed: Mark payment as failed
    - refund.created: Update refund records

    Always returns 200 to avoid Razorpay retries.
    """
    import json as _json

    # Read raw body for signature verification
    body = await request.body()
    signature = request.headers.get("X-Razorpay-Signature", "")

    logger.info("[RAZORPAY-WEBHOOK] Received webhook event")

    # Verify webhook signature
    if signature:
        try:
            from app.services.razorpay_service import get_razorpay_service
            rz = get_razorpay_service()
            if not rz.verify_webhook_signature(body, signature):
                logger.warning("[RAZORPAY-WEBHOOK] Signature verification failed")
                try:
                    await log_audit(
                        db=db,
                        tenant_id=None,
                        user_id=None,
                        action=AuditAction.PAYMENT_FAILED,
                        entity_type="webhook",
                        details={
                            "error_code": "WEBHOOK_SIGNATURE_INVALID",
                            "source": "razorpay",
                        },
                        auto_commit=True,
                    )
                except Exception:
                    pass
                return {"status": "error", "message": "Invalid signature"}
        except Exception as sig_err:
            logger.warning(f"[RAZORPAY-WEBHOOK] Signature check error: {sig_err}")
            # Continue processing — key might not be configured yet
    else:
        logger.warning("[RAZORPAY-WEBHOOK] No signature header present")

    # Parse payload
    try:
        payload = _json.loads(body)
    except _json.JSONDecodeError:
        logger.error("[RAZORPAY-WEBHOOK] Invalid JSON body")
        return {"status": "error", "message": "Invalid JSON"}

    event = payload.get("event", "")
    payment_entity = payload.get("payload", {}).get("payment", {}).get("entity", {})
    order_id = payment_entity.get("order_id")
    payment_id = payment_entity.get("id")

    logger.info(f"[RAZORPAY-WEBHOOK] Event: {event}, Order: {order_id}, Payment: {payment_id}")

    try:
        from sqlalchemy import text as sql_text

        if event == "payment.captured" and order_id:
            # Update billing_transaction status to 'paid' if razorpay_order_id matches
            await db.execute(
                sql_text("""
                    UPDATE billing_transactions
                    SET status = 'paid',
                        external_transaction_id = :payment_id,
                        updated_at = NOW()
                    WHERE razorpay_order_id = :order_id
                    AND status != 'paid'
                """),
                {"payment_id": payment_id, "order_id": order_id}
            )
            await db.commit()
            logger.info(f"[RAZORPAY-WEBHOOK] Confirmed payment for order {order_id}")

            # Look up tenant for audit
            tenant_row = await db.execute(
                sql_text("SELECT tenant_id FROM billing_transactions WHERE razorpay_order_id = :order_id LIMIT 1"),
                {"order_id": order_id}
            )
            tenant_row = tenant_row.fetchone()
            webhook_tenant_id = tenant_row[0] if tenant_row else None
            try:
                await log_audit(
                    db=db,
                    tenant_id=webhook_tenant_id,
                    user_id=None,
                    action=AuditAction.PAYMENT_CONFIRMED,
                    entity_type="payment",
                    details={
                        "event": "payment.captured",
                        "razorpay_order_id": order_id,
                        "razorpay_payment_id": payment_id,
                        "amount_paise": payment_entity.get("amount"),
                        "currency": payment_entity.get("currency"),
                        "method": payment_entity.get("method"),
                    },
                    auto_commit=True,
                )
            except Exception as audit_err:
                logger.error(f"[RAZORPAY-WEBHOOK] Failed to log payment.captured audit: {audit_err}")

        elif event == "payment.failed" and order_id:
            await db.execute(
                sql_text("""
                    UPDATE billing_transactions
                    SET status = 'failed',
                        updated_at = NOW()
                    WHERE razorpay_order_id = :order_id
                    AND status NOT IN ('paid', 'refunded')
                """),
                {"order_id": order_id}
            )
            await db.commit()
            logger.info(f"[RAZORPAY-WEBHOOK] Marked payment failed for order {order_id}")

            # Look up tenant for audit
            tenant_row = await db.execute(
                sql_text("SELECT tenant_id FROM billing_transactions WHERE razorpay_order_id = :order_id LIMIT 1"),
                {"order_id": order_id}
            )
            tenant_row = tenant_row.fetchone()
            webhook_tenant_id = tenant_row[0] if tenant_row else None
            try:
                await log_audit(
                    db=db,
                    tenant_id=webhook_tenant_id,
                    user_id=None,
                    action=AuditAction.PAYMENT_FAILED,
                    entity_type="payment",
                    details={
                        "event": "payment.failed",
                        "razorpay_order_id": order_id,
                        "razorpay_payment_id": payment_id,
                        "error_code": payment_entity.get("error_code"),
                        "error_description": payment_entity.get("error_description"),
                        "error_reason": payment_entity.get("error_reason"),
                    },
                    auto_commit=True,
                )
            except Exception as audit_err:
                logger.error(f"[RAZORPAY-WEBHOOK] Failed to log payment.failed audit: {audit_err}")

        elif event == "refund.created":
            refund_entity = payload.get("payload", {}).get("refund", {}).get("entity", {})
            refund_payment_id = refund_entity.get("payment_id")
            refund_amount = refund_entity.get("amount", 0)
            logger.info(
                f"[RAZORPAY-WEBHOOK] Refund created: payment={refund_payment_id}, "
                f"amount={refund_amount}"
            )

            # Look up tenant for audit
            tenant_row = await db.execute(
                sql_text("SELECT tenant_id FROM billing_transactions WHERE external_transaction_id = :payment_id LIMIT 1"),
                {"payment_id": refund_payment_id}
            )
            tenant_row = tenant_row.fetchone()
            webhook_tenant_id = tenant_row[0] if tenant_row else None
            try:
                await log_audit(
                    db=db,
                    tenant_id=webhook_tenant_id,
                    user_id=None,
                    action=AuditAction.PAYMENT_REFUNDED,
                    entity_type="payment",
                    details={
                        "event": "refund.created",
                        "razorpay_payment_id": refund_payment_id,
                        "refund_id": refund_entity.get("id"),
                        "refund_amount_paise": refund_amount,
                        "currency": refund_entity.get("currency"),
                    },
                    auto_commit=True,
                )
            except Exception as audit_err:
                logger.error(f"[RAZORPAY-WEBHOOK] Failed to log refund.created audit: {audit_err}")

        else:
            logger.info(f"[RAZORPAY-WEBHOOK] Unhandled event: {event}")

    except Exception as e:
        logger.error(f"[RAZORPAY-WEBHOOK] Processing error: {e}")
        import traceback
        traceback.print_exc()

    # Always return 200
    return {"status": "ok"}


@router.get("/webhooks/health")
async def webhook_health_check():
    """Health check endpoint for webhook receiver"""
    return {
        "status": "healthy",
        "webhook_endpoint": "/api/v1/webhooks/dispute-resolution",
        "razorpay_webhook_endpoint": "/api/v1/webhooks/razorpay",
        "ready": True
    }
