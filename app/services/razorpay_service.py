"""
Razorpay Payment Gateway Service
Encapsulates all Razorpay SDK interactions for order creation,
payment verification, webhook handling, and refunds.
"""
import hmac
import hashlib
import logging
from typing import Optional

import razorpay
from fastapi import HTTPException

from app.config import settings

logger = logging.getLogger(__name__)


class RazorpayService:
    """Service class for Razorpay payment gateway operations."""

    def __init__(self):
        if not settings.RAZORPAY_KEY_ID or not settings.RAZORPAY_KEY_SECRET:
            raise RuntimeError(
                "RAZORPAY_KEY_ID and RAZORPAY_KEY_SECRET must be set in environment"
            )
        self.client = razorpay.Client(
            auth=(settings.RAZORPAY_KEY_ID, settings.RAZORPAY_KEY_SECRET)
        )
        self.key_id = settings.RAZORPAY_KEY_ID

    # ------------------------------------------------------------------
    # Order Management
    # ------------------------------------------------------------------

    def create_order(
        self,
        amount_paise: int,
        currency: str = "INR",
        receipt: Optional[str] = None,
        notes: Optional[dict] = None,
    ) -> dict:
        """
        Create a Razorpay order.

        Args:
            amount_paise: Amount in smallest currency unit (paise for INR).
            currency: Three-letter ISO currency code (default INR).
            receipt: Short receipt identifier (max 40 chars).
            notes: Key-value pairs for internal reference (max 15 keys).

        Returns:
            Razorpay order dict with id, amount, status, etc.
        """
        order_data: dict = {
            "amount": amount_paise,
            "currency": currency,
        }
        if receipt:
            order_data["receipt"] = receipt[:40]
        if notes:
            order_data["notes"] = notes

        try:
            order = self.client.order.create(data=order_data)
        except razorpay.errors.BadRequestError as e:
            logger.error(f"[RAZORPAY] Order creation failed: {e}")
            raise HTTPException(status_code=400, detail=str(e))
        logger.info(
            f"[RAZORPAY] Created order {order['id']} for {amount_paise} {currency}"
        )
        return order

    def fetch_order(self, order_id: str) -> dict:
        """Fetch order details by order ID."""
        return self.client.order.fetch(order_id)

    # ------------------------------------------------------------------
    # Payment Verification (CRITICAL security check)
    # ------------------------------------------------------------------

    def verify_payment_signature(
        self,
        order_id: str,
        payment_id: str,
        signature: str,
    ) -> bool:
        """
        Verify Razorpay payment signature using HMAC SHA256.

        The signature is computed as:
            HMAC_SHA256(order_id + "|" + payment_id, key_secret)

        Args:
            order_id: Razorpay order ID (order_xxx).
            payment_id: Razorpay payment ID (pay_xxx).
            signature: Signature returned by Razorpay checkout.

        Returns:
            True if signature is valid, False otherwise.
        """
        try:
            self.client.utility.verify_payment_signature({
                "razorpay_order_id": order_id,
                "razorpay_payment_id": payment_id,
                "razorpay_signature": signature,
            })
            logger.info(f"[RAZORPAY] Payment signature verified: {payment_id}")
            return True
        except razorpay.errors.SignatureVerificationError:
            logger.warning(
                f"[RAZORPAY] Signature verification FAILED for payment {payment_id}"
            )
            return False

    # ------------------------------------------------------------------
    # Webhook Verification
    # ------------------------------------------------------------------

    def verify_webhook_signature(
        self,
        body: bytes,
        signature: str,
    ) -> bool:
        """
        Verify Razorpay webhook payload signature.

        Args:
            body: Raw request body bytes.
            signature: Value of X-Razorpay-Signature header.

        Returns:
            True if signature is valid.
        """
        webhook_secret = settings.RAZORPAY_WEBHOOK_SECRET
        if not webhook_secret:
            logger.warning("[RAZORPAY] RAZORPAY_WEBHOOK_SECRET not set, skipping verification")
            return False

        try:
            self.client.utility.verify_webhook_signature(
                body.decode("utf-8"),
                signature,
                webhook_secret,
            )
            return True
        except razorpay.errors.SignatureVerificationError:
            logger.warning("[RAZORPAY] Webhook signature verification FAILED")
            return False

    # ------------------------------------------------------------------
    # Payment Operations
    # ------------------------------------------------------------------

    def fetch_payment(self, payment_id: str) -> dict:
        """Fetch payment details by payment ID."""
        return self.client.payment.fetch(payment_id)

    def initiate_refund(
        self,
        payment_id: str,
        amount_paise: Optional[int] = None,
        notes: Optional[dict] = None,
    ) -> dict:
        """
        Initiate a refund for a payment.

        Args:
            payment_id: Razorpay payment ID.
            amount_paise: Partial refund amount in paise. None for full refund.
            notes: Optional notes.

        Returns:
            Razorpay refund dict.
        """
        refund_data: dict = {}
        if amount_paise is not None:
            refund_data["amount"] = amount_paise
        if notes:
            refund_data["notes"] = notes

        refund = self.client.payment.refund(payment_id, refund_data)
        logger.info(
            f"[RAZORPAY] Refund initiated for payment {payment_id}: {refund['id']}"
        )
        return refund


# Singleton instance — lazy-initialized to avoid startup errors when keys are missing
_razorpay_service: Optional[RazorpayService] = None


def get_razorpay_service() -> RazorpayService:
    """Get or create the singleton RazorpayService instance."""
    global _razorpay_service
    if _razorpay_service is None:
        _razorpay_service = RazorpayService()
    return _razorpay_service
