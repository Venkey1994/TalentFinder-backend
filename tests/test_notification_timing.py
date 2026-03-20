"""
Unit Tests for Notification Timing

Verifies correct timing of notifications:
- Notification at subscription/trial start
- Notification 3 days before expiry
- Notification on expiry day
"""
import pytest
from unittest.mock import AsyncMock, MagicMock, patch
from datetime import datetime, timedelta
from uuid import uuid4

from app.services.notification import NotificationService
from app.schemas.notification import WelcomeNotificationRequest, CheckStatusRequest


FIXED_NOW = datetime(2024, 6, 15, 10, 0, 0)  # Fixed reference time for all tests
TENANT_ID = uuid4()
USER_ID = uuid4()


def _make_db(*fetchone_values):
    """
    Build a mock AsyncSession whose execute() calls return results
    with fetchone() returning each value in order.
    """
    db = AsyncMock()
    results = []
    for val in fetchone_values:
        r = MagicMock()
        r.fetchone.return_value = val
        results.append(r)
    db.execute = AsyncMock(side_effect=results)
    db.commit = AsyncMock()
    return db


def _iso(dt: datetime) -> str:
    return dt.isoformat()


# ---------------------------------------------------------------------------
# Start / Welcome notification
# ---------------------------------------------------------------------------

class TestStartNotification:
    """Notification should be created once when a subscription/trial starts."""

    @pytest.mark.asyncio
    async def test_welcome_created_for_new_trial_user(self):
        """Welcome notification is created on first login for a trial user."""
        new_notif_id = uuid4()
        # execute call 1: check existing → None (not yet created)
        # execute call 2: INSERT → returns new id
        db = _make_db(None, (new_notif_id,))
        service = NotificationService(db)

        request = WelcomeNotificationRequest(
            is_trial=True,
            days_remaining=14,
            plan_name="Free Trial",
        )
        with patch("app.services.notification.tz_now", return_value=FIXED_NOW):
            result = await service.ensure_welcome_notification(TENANT_ID, USER_ID, request)

        assert result == new_notif_id
        assert db.execute.call_count == 2
        assert db.commit.called

    @pytest.mark.asyncio
    async def test_welcome_created_for_new_paid_user(self):
        """Welcome notification is created on first login for a paid plan user."""
        new_notif_id = uuid4()
        db = _make_db(None, (new_notif_id,))
        service = NotificationService(db)

        request = WelcomeNotificationRequest(
            is_trial=False,
            plan_name="Professional",
            plan_tier="pro",
            billing_period="monthly",
        )
        with patch("app.services.notification.tz_now", return_value=FIXED_NOW):
            result = await service.ensure_welcome_notification(TENANT_ID, USER_ID, request)

        assert result == new_notif_id

    @pytest.mark.asyncio
    async def test_welcome_not_duplicated_on_subsequent_logins(self):
        """Welcome notification is NOT created again if it already exists."""
        existing_id = uuid4()
        # execute call 1: check existing → returns a row (already exists)
        db = _make_db((existing_id,))
        service = NotificationService(db)

        request = WelcomeNotificationRequest(is_trial=True, days_remaining=10)
        with patch("app.services.notification.tz_now", return_value=FIXED_NOW):
            result = await service.ensure_welcome_notification(TENANT_ID, USER_ID, request)

        assert result is None
        assert db.execute.call_count == 1  # Only the existence check, no INSERT
        assert not db.commit.called

    @pytest.mark.asyncio
    async def test_trial_welcome_message_contains_days_remaining(self):
        """Trial welcome message includes days remaining."""
        new_notif_id = uuid4()
        db = _make_db(None, (new_notif_id,))
        service = NotificationService(db)

        request = WelcomeNotificationRequest(is_trial=True, days_remaining=14)
        with patch("app.services.notification.tz_now", return_value=FIXED_NOW):
            await service.ensure_welcome_notification(TENANT_ID, USER_ID, request)

        insert_call = db.execute.call_args_list[1]
        params = insert_call[0][1]
        assert "14" in params["message"]
        assert params["title"] == "Welcome to TalentFlow!"
        assert params["type"] == "success"


# ---------------------------------------------------------------------------
# 3 days before expiry
# ---------------------------------------------------------------------------

class TestThreeDaysBeforeExpiryNotification:
    """Notification should be sent when expiry is exactly 3 days away."""

    @pytest.mark.asyncio
    async def test_notification_sent_exactly_3_days_before_expiry(self):
        """'Plan Expiring Soon' notification fires when 3 days remain."""
        expiry = FIXED_NOW + timedelta(days=3, hours=1)
        new_notif_id = uuid4()
        # _notification_exists_recent → None (not sent before)
        # INSERT → new id
        db = _make_db(None, (new_notif_id,))
        service = NotificationService(db)

        request = CheckStatusRequest(
            plan_name="Professional",
            is_trial=False,
            subscription_status="active",
            plan_expiry_date=_iso(expiry),
        )
        with patch("app.services.notification.tz_now", return_value=FIXED_NOW):
            created = await service.check_status_notifications(TENANT_ID, USER_ID, request)

        assert len(created) == 1
        assert created[0]["type"] == "pre_expiry"
        insert_params = db.execute.call_args_list[1][0][1]
        assert insert_params["title"] == "Plan Expiring Soon"

    @pytest.mark.asyncio
    async def test_notification_sent_for_trial_3_days_before_expiry(self):
        """'Plan Expiring Soon' fires for trial plans with 3 days remaining."""
        expiry = FIXED_NOW + timedelta(days=3, hours=1)
        new_notif_id = uuid4()
        db = _make_db(None, (new_notif_id,))
        service = NotificationService(db)

        request = CheckStatusRequest(
            plan_name="Free Trial",
            is_trial=True,
            subscription_status="trial",
            trial_end_date=_iso(expiry),
        )
        with patch("app.services.notification.tz_now", return_value=FIXED_NOW):
            created = await service.check_status_notifications(TENANT_ID, USER_ID, request)

        assert len(created) == 1
        assert created[0]["type"] == "pre_expiry"
        insert_params = db.execute.call_args_list[1][0][1]
        assert "free trial" in insert_params["message"]

    @pytest.mark.asyncio
    async def test_no_notification_when_7_days_remain(self):
        """No pre-expiry notification fires when 7 days remain (only at ≤3 days)."""
        expiry = FIXED_NOW + timedelta(days=7)
        db = _make_db()
        service = NotificationService(db)

        request = CheckStatusRequest(
            plan_name="Professional",
            is_trial=False,
            subscription_status="active",
            plan_expiry_date=_iso(expiry),
        )
        with patch("app.services.notification.tz_now", return_value=FIXED_NOW):
            created = await service.check_status_notifications(TENANT_ID, USER_ID, request)

        assert created == []

    @pytest.mark.asyncio
    async def test_no_duplicate_notification_within_dedup_window(self):
        """Pre-expiry notification is NOT resent if already sent within dedup window."""
        expiry = FIXED_NOW + timedelta(days=3, hours=1)
        existing_id = uuid4()
        # _notification_exists_recent → existing row (already sent)
        db = _make_db((existing_id,))
        service = NotificationService(db)

        request = CheckStatusRequest(
            plan_name="Professional",
            is_trial=False,
            subscription_status="active",
            plan_expiry_date=_iso(expiry),
        )
        with patch("app.services.notification.tz_now", return_value=FIXED_NOW):
            created = await service.check_status_notifications(TENANT_ID, USER_ID, request)

        assert created == []

    @pytest.mark.asyncio
    async def test_notification_sent_2_days_before_expiry(self):
        """Pre-expiry notification also fires at 2 days remaining."""
        expiry = FIXED_NOW + timedelta(days=2, hours=1)
        new_notif_id = uuid4()
        db = _make_db(None, (new_notif_id,))
        service = NotificationService(db)

        request = CheckStatusRequest(
            plan_name="Professional",
            is_trial=False,
            subscription_status="active",
            plan_expiry_date=_iso(expiry),
        )
        with patch("app.services.notification.tz_now", return_value=FIXED_NOW):
            created = await service.check_status_notifications(TENANT_ID, USER_ID, request)

        assert len(created) == 1
        insert_params = db.execute.call_args_list[1][0][1]
        assert insert_params["title"] == "Plan Expiring Soon"

    @pytest.mark.asyncio
    async def test_notification_sent_1_day_before_expiry(self):
        """'Plan Expiring Tomorrow' fires when 1 day remains."""
        expiry = FIXED_NOW + timedelta(days=1, hours=1)
        new_notif_id = uuid4()
        db = _make_db(None, (new_notif_id,))
        service = NotificationService(db)

        request = CheckStatusRequest(
            plan_name="Professional",
            is_trial=False,
            subscription_status="active",
            plan_expiry_date=_iso(expiry),
        )
        with patch("app.services.notification.tz_now", return_value=FIXED_NOW):
            created = await service.check_status_notifications(TENANT_ID, USER_ID, request)

        assert len(created) == 1
        insert_params = db.execute.call_args_list[1][0][1]
        assert insert_params["title"] == "Plan Expiring Tomorrow"
        assert insert_params["type"] == "warning"


# ---------------------------------------------------------------------------
# On expiry day
# ---------------------------------------------------------------------------

class TestExpiryDayNotification:
    """Notification should be sent on the day of expiry and when already expired."""

    @pytest.mark.asyncio
    async def test_plan_expiring_today_for_paid_plan(self):
        """'Plan Expiring Today' fires for paid plans expiring within 24 hours."""
        expiry = FIXED_NOW + timedelta(hours=5)  # expires later today
        new_notif_id = uuid4()
        db = _make_db(None, (new_notif_id,))
        service = NotificationService(db)

        request = CheckStatusRequest(
            plan_name="Professional",
            is_trial=False,
            subscription_status="active",
            plan_expiry_date=_iso(expiry),
        )
        with patch("app.services.notification.tz_now", return_value=FIXED_NOW):
            created = await service.check_status_notifications(TENANT_ID, USER_ID, request)

        assert len(created) == 1
        assert created[0]["type"] == "pre_expiry"
        insert_params = db.execute.call_args_list[1][0][1]
        assert insert_params["title"] == "Plan Expiring Today"
        assert insert_params["type"] == "error"

    @pytest.mark.asyncio
    async def test_trial_expiring_today_for_trial_plan(self):
        """'Trial Expiring Today' fires for trial plans expiring within 24 hours."""
        expiry = FIXED_NOW + timedelta(hours=5)
        new_notif_id = uuid4()
        db = _make_db(None, (new_notif_id,))
        service = NotificationService(db)

        request = CheckStatusRequest(
            plan_name="Free Trial",
            is_trial=True,
            subscription_status="trial",
            trial_end_date=_iso(expiry),
        )
        with patch("app.services.notification.tz_now", return_value=FIXED_NOW):
            created = await service.check_status_notifications(TENANT_ID, USER_ID, request)

        assert len(created) == 1
        insert_params = db.execute.call_args_list[1][0][1]
        assert insert_params["title"] == "Trial Expiring Today"
        assert insert_params["type"] == "error"

    @pytest.mark.asyncio
    async def test_plan_expired_notification_when_past_expiry(self):
        """'Plan Expired' notification fires when expiry date has passed."""
        expiry = FIXED_NOW - timedelta(days=1)  # expired yesterday
        new_notif_id = uuid4()
        # _notification_exists_recent for "Plan Expired" → None (not sent yet)
        db = _make_db(None, (new_notif_id,))
        service = NotificationService(db)

        request = CheckStatusRequest(
            plan_name="Professional",
            is_trial=False,
            subscription_status="active",
            plan_expiry_date=_iso(expiry),
        )
        with patch("app.services.notification.tz_now", return_value=FIXED_NOW):
            created = await service.check_status_notifications(TENANT_ID, USER_ID, request)

        assert len(created) == 1
        assert created[0]["type"] == "expired"
        insert_params = db.execute.call_args_list[1][0][1]
        assert insert_params["title"] == "Plan Expired"
        assert insert_params["type"] == "error"

    @pytest.mark.asyncio
    async def test_plan_expired_notification_via_status_flag(self):
        """'Plan Expired' fires when subscription_status is 'expired' even without expiry date."""
        new_notif_id = uuid4()
        db = _make_db(None, (new_notif_id,))
        service = NotificationService(db)

        request = CheckStatusRequest(
            plan_name="Professional",
            is_trial=False,
            subscription_status="expired",
        )
        with patch("app.services.notification.tz_now", return_value=FIXED_NOW):
            created = await service.check_status_notifications(TENANT_ID, USER_ID, request)

        assert len(created) == 1
        assert created[0]["type"] == "expired"
        insert_params = db.execute.call_args_list[1][0][1]
        assert insert_params["title"] == "Plan Expired"

    @pytest.mark.asyncio
    async def test_expired_notification_not_duplicated_within_30_days(self):
        """'Plan Expired' is NOT resent within 30-day dedup window."""
        expiry = FIXED_NOW - timedelta(days=1)
        existing_id = uuid4()
        db = _make_db((existing_id,))  # dedup check returns existing
        service = NotificationService(db)

        request = CheckStatusRequest(
            plan_name="Professional",
            is_trial=False,
            subscription_status="active",
            plan_expiry_date=_iso(expiry),
        )
        with patch("app.services.notification.tz_now", return_value=FIXED_NOW):
            created = await service.check_status_notifications(TENANT_ID, USER_ID, request)

        assert created == []

    @pytest.mark.asyncio
    async def test_expiry_day_uses_1_day_dedup_not_7_day(self):
        """Expiry-day notification uses 1-day dedup (can re-fire daily), not 7-day."""
        expiry = FIXED_NOW + timedelta(hours=5)
        new_notif_id = uuid4()
        db = _make_db(None, (new_notif_id,))
        service = NotificationService(db)

        request = CheckStatusRequest(
            plan_name="Professional",
            is_trial=False,
            subscription_status="active",
            plan_expiry_date=_iso(expiry),
        )
        with patch("app.services.notification.tz_now", return_value=FIXED_NOW):
            await service.check_status_notifications(TENANT_ID, USER_ID, request)

        # The dedup check SQL should use cutoff of 1 day (not 7)
        dedup_query_params = db.execute.call_args_list[0][0][1]
        expected_cutoff = FIXED_NOW - timedelta(days=1)
        assert abs((dedup_query_params["cutoff"] - expected_cutoff).total_seconds()) < 5


# Run tests with: pytest tests/test_notification_timing.py -v
