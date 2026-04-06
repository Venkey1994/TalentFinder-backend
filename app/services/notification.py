"""
Notification Service - Business logic for notifications
"""
import json
import uuid as uuid_module
from datetime import datetime, timedelta
from app.utils.tz import tz_now, TIMEZONE
from typing import Optional, List, Dict, Any, Tuple
from uuid import UUID
from sqlalchemy import text, and_, or_, desc
from sqlalchemy.ext.asyncio import AsyncSession

from app.schemas.notification import (
    CreateNotificationRequest,
    CreateBulkNotificationRequest,
    NotificationResponse,
    NotificationListResponse,
    NotificationCountResponse,
    NotificationType,
    NotificationCategory,
    WelcomeNotificationRequest,
    CheckStatusRequest,
)

QUOTA_DISPLAY_NAMES = {
    "RU": "Resume Upload",
    "RS": "Resume Scoring",
    "AS": "Assessment",
    "AIU": "AI Interview",
    "max_seats": "Team Seat",
    "max_jobs": "Job Posting",
    "storage_gb": "Storage",
}


class NotificationService:
    def __init__(self, db: AsyncSession):
        self.db = db

    def _format_time_ago(self, created_at: datetime) -> str:
        """Convert datetime to human-readable time ago string"""
        now = tz_now()
        if created_at.tzinfo is not None:
            # Convert to IST then strip tzinfo to match tz_now() naive IST format
            created_at = created_at.astimezone(TIMEZONE).replace(tzinfo=None)

        diff = now - created_at
        seconds = diff.total_seconds()

        if seconds < 60:
            return "just now"
        elif seconds < 3600:
            minutes = int(seconds / 60)
            return f"{minutes}m ago"
        elif seconds < 86400:
            hours = int(seconds / 3600)
            return f"{hours}h ago"
        elif seconds < 604800:
            days = int(seconds / 86400)
            return f"{days}d ago"
        elif seconds < 2592000:
            weeks = int(seconds / 604800)
            return f"{weeks}w ago"
        else:
            return created_at.strftime("%b %d")

    async def create_notification(
        self,
        tenant_id: UUID,
        user_id: UUID,
        title: str,
        message: str,
        type: str = "info",
        category: str = "system",
        action_label: Optional[str] = None,
        action_url: Optional[str] = None,
        entity_type: Optional[str] = None,
        entity_id: Optional[UUID] = None,
        extra_data: Optional[Dict[str, Any]] = None,
        expires_at: Optional[datetime] = None,
    ) -> UUID:
        """Create a single notification"""
        result = await self.db.execute(
            text("""
                INSERT INTO notifications (
                    id, tenant_id, user_id, type, category, title, message,
                    action_label, action_url, entity_type, entity_id,
                    extra_data, expires_at
                ) VALUES (
                    :id, :tenant_id, :user_id, :type, :category, :title, :message,
                    :action_label, :action_url, :entity_type, :entity_id,
                    :extra_data, :expires_at
                )
                RETURNING id
            """),
            {
                "id": uuid_module.uuid4(),
                "tenant_id": tenant_id,
                "user_id": user_id,
                "type": type,
                "category": category,
                "title": title,
                "message": message,
                "action_label": action_label,
                "action_url": action_url,
                "entity_type": entity_type,
                "entity_id": entity_id,
                "extra_data": json.dumps(extra_data) if extra_data is not None else None,
                "expires_at": expires_at,
            }
        )
        row = result.fetchone()
        await self.db.commit()
        return row[0]

    async def create_bulk_notifications(
        self,
        tenant_id: UUID,
        user_ids: List[UUID],
        title: str,
        message: str,
        type: str = "info",
        category: str = "system",
        action_label: Optional[str] = None,
        action_url: Optional[str] = None,
        entity_type: Optional[str] = None,
        entity_id: Optional[UUID] = None,
        extra_data: Optional[Dict[str, Any]] = None,
    ) -> int:
        """Create notifications for multiple users"""
        created_count = 0
        for user_id in user_ids:
            await self.db.execute(
                text("""
                    INSERT INTO notifications (
                        id, tenant_id, user_id, type, category, title, message,
                        action_label, action_url, entity_type, entity_id, extra_data
                    ) VALUES (
                        :id, :tenant_id, :user_id, :type, :category, :title, :message,
                        :action_label, :action_url, :entity_type, :entity_id, :extra_data
                    )
                """),
                {
                    "id": uuid_module.uuid4(),
                    "tenant_id": tenant_id,
                    "user_id": user_id,
                    "type": type,
                    "category": category,
                    "title": title,
                    "message": message,
                    "action_label": action_label,
                    "action_url": action_url,
                    "entity_type": entity_type,
                    "entity_id": entity_id,
                    "extra_data": json.dumps(extra_data) if extra_data is not None else None,
                }
            )
            created_count += 1

        await self.db.commit()
        return created_count

    async def ensure_welcome_notification(
        self,
        tenant_id: UUID,
        user_id: UUID,
        request: WelcomeNotificationRequest,
    ) -> Optional[UUID]:
        """Create welcome notification if one doesn't already exist (idempotent).
        Returns notification ID if created, None if already exists."""
        # Check if welcome notification already exists
        existing = await self.db.execute(
            text("""
                SELECT id FROM notifications
                WHERE user_id = :user_id AND category = 'system'
                AND title = 'Welcome to TalentFlow!'
                LIMIT 1
            """),
            {"user_id": user_id}
        )
        if existing.fetchone():
            return None

        # Build message based on trial vs paid
        if request.is_trial:
            days_text = f" ({request.days_remaining} days remaining)" if request.days_remaining else ""
            message = f"Your free trial is now active{days_text}. Start exploring TalentFlow's features — upload resumes, create job descriptions, and score candidates!"
            action_label = "Get Started"
            action_url = "/dashboard"
            notif_type = "success"
        else:
            plan_display = request.plan_name or "your plan"
            message = f"Welcome! Your {plan_display} plan is active. You're all set to start hiring smarter with TalentFlow."
            action_label = "Explore Dashboard"
            action_url = "/dashboard"
            notif_type = "success"

        notification_id = await self.create_notification(
            tenant_id=tenant_id,
            user_id=user_id,
            title="Welcome to TalentFlow!",
            message=message,
            type=notif_type,
            category="system",
            action_label=action_label,
            action_url=action_url,
            extra_data={
                "plan_name": request.plan_name,
                "is_trial": request.is_trial,
                "plan_tier": request.plan_tier,
                "billing_period": request.billing_period,
            },
        )
        return notification_id

    async def _notification_exists_recent(
        self,
        user_id: UUID,
        title: str,
        days: int = 30,
    ) -> bool:
        """Check if a notification with this title was created recently."""
        cutoff = tz_now() - timedelta(days=days)
        result = await self.db.execute(
            text("""
                SELECT id FROM notifications
                WHERE user_id = :user_id AND title = :title
                AND created_at > :cutoff
                LIMIT 1
            """),
            {"user_id": user_id, "title": title, "cutoff": cutoff}
        )
        return result.fetchone() is not None

    async def check_status_notifications(
        self,
        tenant_id: UUID,
        user_id: UUID,
        request: CheckStatusRequest,
    ) -> List[Dict[str, str]]:
        """Check subscription/quota status and create notifications as needed.
        Returns list of created notifications with type and id."""
        created: List[Dict[str, str]] = []
        now = tz_now()

        plan_label = "free trial" if request.is_trial else (request.plan_name or "plan")

        # --- Plan / trial expiry checks ---
        expiry_str = request.trial_end_date if request.is_trial else request.plan_expiry_date
        days_until_expiry = None

        if expiry_str:
            try:
                expiry_date = datetime.fromisoformat(
                    expiry_str.replace("Z", "").split("+")[0]
                )
                days_until_expiry = (expiry_date - now).days
            except Exception:
                pass

        # Use precise datetime comparison (not just integer days)
        # timedelta.days truncates, so 23 hours left → days=0 which looks "expired"
        expiry_in_future = expiry_date > now if expiry_str and days_until_expiry is not None else False

        # Pre-expiry: expiry is still in the future but within 3 days
        if expiry_in_future and days_until_expiry is not None and days_until_expiry <= 3:
            # Use distinct titles so deduplication doesn't block day-0 when 3-day was already sent
            if days_until_expiry == 0:
                title = "Trial Expiring Today" if request.is_trial else "Plan Expiring Today"
                time_msg = "today"
                notif_type = "error"
                message = f"Your {plan_label} expires today! Renew now to continue using TalentFlow without interruption."
            elif days_until_expiry == 1:
                title = "Plan Expiring Tomorrow"
                time_msg = "tomorrow"
                notif_type = "warning"
                message = f"Your {plan_label} expires tomorrow. Renew now to avoid service interruption."
            else:
                title = "Plan Expiring Soon"
                time_msg = f"{days_until_expiry} days"
                notif_type = "warning"
                message = f"Your {plan_label} expires in {time_msg}. Renew now to avoid service interruption."

            # Use 1-day dedup for day-0 (can fire once per day), 7-day for others
            dedup_days = 1 if days_until_expiry == 0 else 7
            if not await self._notification_exists_recent(user_id, title, days=dedup_days):
                nid = await self.create_notification(
                    tenant_id=tenant_id,
                    user_id=user_id,
                    title=title,
                    message=message,
                    type=notif_type,
                    category="billing",
                    action_label="Renew Plan",
                    action_url="/subscription/current-plan",
                )
                created.append({"type": "pre_expiry", "id": str(nid)})

        # Expired: expiry is in the past or subscription_status is expired
        is_expired = (
            (days_until_expiry is not None and not expiry_in_future)
            or request.subscription_status == "expired"
        )
        if is_expired:
            title = "Plan Expired"
            if not await self._notification_exists_recent(user_id, title, days=30):
                nid = await self.create_notification(
                    tenant_id=tenant_id,
                    user_id=user_id,
                    title=title,
                    message=f"Your {plan_label} has expired. Renew your subscription to continue using TalentFlow features.",
                    type="error",
                    category="billing",
                    action_label="Renew Now",
                    action_url="/subscription/current-plan",
                )
                created.append({"type": "expired", "id": str(nid)})

        # --- Quota checks (only when subscription is active/trial) ---
        if request.quotas and request.subscription_status in ("active", "trial"):
            for quota_type, qs in request.quotas.items():
                if qs.is_unlimited:
                    continue

                display_name = QUOTA_DISPLAY_NAMES.get(quota_type, quota_type)

                # Quota exhausted
                if qs.total_remaining <= 0 and qs.total_limit > 0:
                    title = f"{display_name} Quota Exhausted"
                    if not await self._notification_exists_recent(user_id, title, days=30):
                        nid = await self.create_notification(
                            tenant_id=tenant_id,
                            user_id=user_id,
                            title=title,
                            message=f"You've used all your {display_name} credits. Purchase an add-on pack for uninterrupted usage.",
                            type="error",
                            category="billing",
                            action_label="Buy Add-on",
                            action_url="/subscription/current-plan",
                            extra_data={"quota_type": quota_type},
                        )
                        created.append({"type": f"quota_exhausted_{quota_type}", "id": str(nid)})

                # Quota running low (≤10% remaining)
                elif qs.total_limit > 0:
                    pct = (qs.total_remaining / qs.total_limit) * 100
                    if pct <= 10:
                        title = f"{display_name} Quota Running Low"
                        if not await self._notification_exists_recent(user_id, title, days=7):
                            nid = await self.create_notification(
                                tenant_id=tenant_id,
                                user_id=user_id,
                                title=title,
                                message=f"Only {qs.total_remaining} {display_name} credits remaining. Consider purchasing an add-on pack.",
                                type="warning",
                                category="billing",
                                action_label="Buy Add-on",
                                action_url="/subscription/current-plan",
                                extra_data={"quota_type": quota_type, "remaining": qs.total_remaining},
                            )
                            created.append({"type": f"quota_low_{quota_type}", "id": str(nid)})

        return created

    async def get_notifications(
        self,
        tenant_id: UUID,
        user_id: UUID,
        limit: int = 20,
        offset: int = 0,
        unread_only: bool = False,
        category: Optional[str] = None,
    ) -> NotificationListResponse:
        """Get notifications for a user"""
        # Build WHERE clause
        conditions = ["tenant_id = :tenant_id", "user_id = :user_id"]
        params = {"tenant_id": tenant_id, "user_id": user_id, "limit": limit, "offset": offset}

        if unread_only:
            conditions.append("is_read = false")

        if category:
            conditions.append("category = :category")
            params["category"] = category

        # Exclude expired notifications
        conditions.append("(expires_at IS NULL OR expires_at > NOW())")

        where_clause = " AND ".join(conditions)

        # Get total count
        count_result = await self.db.execute(
            text(f"SELECT COUNT(*) FROM notifications WHERE {where_clause}"),
            params
        )
        total = count_result.scalar() or 0

        # Get unread count
        unread_result = await self.db.execute(
            text("""
                SELECT COUNT(*) FROM notifications
                WHERE tenant_id = :tenant_id AND user_id = :user_id
                AND is_read = false AND (expires_at IS NULL OR expires_at > NOW())
            """),
            {"tenant_id": tenant_id, "user_id": user_id}
        )
        unread_count = unread_result.scalar() or 0

        # Get notifications
        result = await self.db.execute(
            text(f"""
                SELECT id, type, category, title, message, action_label, action_url,
                       entity_type, entity_id, is_read, read_at, extra_data, created_at
                FROM notifications
                WHERE {where_clause}
                ORDER BY created_at DESC
                LIMIT :limit OFFSET :offset
            """),
            params
        )
        rows = result.fetchall()

        notifications = []
        for row in rows:
            notifications.append(NotificationResponse(
                id=row[0],
                type=row[1],
                category=row[2],
                title=row[3],
                message=row[4],
                action_label=row[5],
                action_url=row[6],
                entity_type=row[7],
                entity_id=row[8],
                is_read=row[9],
                read_at=row[10],
                extra_data=row[11],
                created_at=row[12],
                time_ago=self._format_time_ago(row[12]),
            ))

        return NotificationListResponse(
            notifications=notifications,
            total=total,
            unread_count=unread_count,
            has_more=(offset + limit) < total,
        )

    async def get_notification_counts(
        self,
        tenant_id: UUID,
        user_id: UUID,
    ) -> NotificationCountResponse:
        """Get notification count summary"""
        # Total and unread counts
        result = await self.db.execute(
            text("""
                SELECT
                    COUNT(*) as total,
                    SUM(CASE WHEN is_read = false THEN 1 ELSE 0 END) as unread
                FROM notifications
                WHERE tenant_id = :tenant_id AND user_id = :user_id
                AND (expires_at IS NULL OR expires_at > NOW())
            """),
            {"tenant_id": tenant_id, "user_id": user_id}
        )
        row = result.fetchone()
        total = row[0] or 0
        unread = row[1] or 0

        # Count by category
        cat_result = await self.db.execute(
            text("""
                SELECT category, COUNT(*) as count
                FROM notifications
                WHERE tenant_id = :tenant_id AND user_id = :user_id
                AND is_read = false AND (expires_at IS NULL OR expires_at > NOW())
                GROUP BY category
            """),
            {"tenant_id": tenant_id, "user_id": user_id}
        )
        by_category = {row[0]: row[1] for row in cat_result.fetchall()}

        return NotificationCountResponse(
            total=total,
            unread=unread,
            by_category=by_category,
        )

    async def mark_as_read(
        self,
        tenant_id: UUID,
        user_id: UUID,
        notification_ids: List[UUID],
    ) -> Tuple[int, int]:
        """Mark specific notifications as read. Returns (marked_count, unread_remaining)"""
        # Mark as read
        result = await self.db.execute(
            text("""
                UPDATE notifications
                SET is_read = true, read_at = NOW()
                WHERE tenant_id = :tenant_id AND user_id = :user_id
                AND id = ANY(:notification_ids) AND is_read = false
            """),
            {
                "tenant_id": tenant_id,
                "user_id": user_id,
                "notification_ids": notification_ids,
            }
        )
        marked_count = result.rowcount
        await self.db.commit()

        # Get remaining unread count
        unread_result = await self.db.execute(
            text("""
                SELECT COUNT(*) FROM notifications
                WHERE tenant_id = :tenant_id AND user_id = :user_id
                AND is_read = false AND (expires_at IS NULL OR expires_at > NOW())
            """),
            {"tenant_id": tenant_id, "user_id": user_id}
        )
        unread_remaining = unread_result.scalar() or 0

        return marked_count, unread_remaining

    async def mark_all_as_read(
        self,
        tenant_id: UUID,
        user_id: UUID,
    ) -> int:
        """Mark all notifications as read. Returns count of marked notifications."""
        result = await self.db.execute(
            text("""
                UPDATE notifications
                SET is_read = true, read_at = NOW()
                WHERE tenant_id = :tenant_id AND user_id = :user_id
                AND is_read = false
            """),
            {"tenant_id": tenant_id, "user_id": user_id}
        )
        marked_count = result.rowcount
        await self.db.commit()
        return marked_count

    async def mark_channel_notifications_read(
        self,
        tenant_id: UUID,
        user_id: UUID,
        channel_id: UUID,
    ) -> int:
        """Mark all unread chat notifications for a specific channel as read."""
        result = await self.db.execute(
            text("""
                UPDATE notifications
                SET is_read = true, read_at = NOW()
                WHERE tenant_id = :tenant_id AND user_id = :user_id
                AND category = 'chat' AND is_read = false
                AND action_url LIKE :channel_url_pattern
            """),
            {
                "tenant_id": tenant_id,
                "user_id": user_id,
                "channel_url_pattern": f"%channel={channel_id}%",
            }
        )
        marked_count = result.rowcount
        await self.db.commit()
        return marked_count

    async def delete_notification(
        self,
        tenant_id: UUID,
        user_id: UUID,
        notification_id: UUID,
    ) -> bool:
        """Delete a notification"""
        result = await self.db.execute(
            text("""
                DELETE FROM notifications
                WHERE tenant_id = :tenant_id AND user_id = :user_id AND id = :notification_id
            """),
            {
                "tenant_id": tenant_id,
                "user_id": user_id,
                "notification_id": notification_id,
            }
        )
        await self.db.commit()
        return result.rowcount > 0

    async def delete_old_notifications(
        self,
        tenant_id: UUID,
        days_old: int = 30,
    ) -> int:
        """Delete notifications older than specified days (cleanup job)"""
        result = await self.db.execute(
            text("""
                DELETE FROM notifications
                WHERE tenant_id = :tenant_id
                AND created_at < NOW() - INTERVAL ':days days'
            """),
            {"tenant_id": tenant_id, "days": days_old}
        )
        await self.db.commit()
        return result.rowcount


# Helper functions to create common notifications
async def notify_resume_parsed(
    db: AsyncSession,
    tenant_id: UUID,
    user_id: UUID,
    batch_name: str,
    count: int,
    batch_id: Optional[UUID] = None,
):
    """Create notification for completed resume parsing"""
    service = NotificationService(db)
    await service.create_notification(
        tenant_id=tenant_id,
        user_id=user_id,
        title="Resume parsing completed",
        message=f"Successfully parsed {count} resumes from '{batch_name}' batch",
        type="success",
        category="resume",
        action_label="View Results",
        action_url=f"/recruitment/resumes?batch_id={batch_id}" if batch_id else "/recruitment/resumes",
        entity_type="resume_batch",
        entity_id=batch_id,
    )


async def notify_new_candidate(
    db: AsyncSession,
    tenant_id: UUID,
    user_id: UUID,
    candidate_name: str,
    job_title: str,
    resume_id: Optional[UUID] = None,
):
    """Create notification for new candidate application"""
    service = NotificationService(db)
    await service.create_notification(
        tenant_id=tenant_id,
        user_id=user_id,
        title="New candidate applied",
        message=f"{candidate_name} applied for '{job_title}' position",
        type="info",
        category="candidate",
        action_label="Review Application",
        action_url=f"/recruitment/resumes/{resume_id}" if resume_id else "/recruitment/resumes",
        entity_type="resume",
        entity_id=resume_id,
    )


async def notify_assessment_deadline(
    db: AsyncSession,
    tenant_id: UUID,
    user_id: UUID,
    assessment_title: str,
    hours_remaining: int,
    assessment_id: Optional[UUID] = None,
):
    """Create notification for assessment deadline approaching"""
    service = NotificationService(db)
    await service.create_notification(
        tenant_id=tenant_id,
        user_id=user_id,
        title="Assessment deadline approaching",
        message=f"'{assessment_title}' assessment closes in {hours_remaining} hours",
        type="warning",
        category="assessment",
        action_label="Extend Deadline",
        action_url=f"/recruitment/assessments/{assessment_id}" if assessment_id else "/recruitment/assessments",
        entity_type="assessment",
        entity_id=assessment_id,
    )


async def notify_team_member_added(
    db: AsyncSession,
    tenant_id: UUID,
    user_id: UUID,
    member_name: str,
    team_name: Optional[str] = None,
):
    """Create notification for new team member"""
    service = NotificationService(db)
    message = f"{member_name} joined your recruitment team"
    if team_name:
        message = f"{member_name} joined team '{team_name}'"

    await service.create_notification(
        tenant_id=tenant_id,
        user_id=user_id,
        title="Team member added",
        message=message,
        type="info",
        category="team",
        action_label="View Team",
        action_url="/organization/team-management",
    )


async def notify_scoring_completed(
    db: AsyncSession,
    tenant_id: UUID,
    user_id: UUID,
    jd_title: str,
    scored_count: int,
    jd_id: Optional[UUID] = None,
):
    """Create notification for completed resume scoring"""
    service = NotificationService(db)
    await service.create_notification(
        tenant_id=tenant_id,
        user_id=user_id,
        title="Resume scoring completed",
        message=f"Scored {scored_count} resumes for '{jd_title}'",
        type="success",
        category="resume",
        action_label="View Scores",
        action_url=f"/recruitment/resume-scoring?jd_id={jd_id}" if jd_id else "/recruitment/resume-scoring",
        entity_type="job_description",
        entity_id=jd_id,
    )


async def notify_plan_upgrade(
    db: AsyncSession,
    tenant_id: UUID,
    user_id: UUID,
    previous_plan: str,
    new_plan: str,
    new_limits: Dict[str, Any],
):
    """Create notification for successful plan upgrade"""
    service = NotificationService(db)

    # Build summary of key improvements
    highlights = []
    if new_limits.get('max_seats'):
        highlights.append(f"{new_limits['max_seats']} seats")
    if new_limits.get('max_resume_uploads'):
        highlights.append(f"{new_limits['max_resume_uploads']} resume uploads")
    if new_limits.get('storage_gb'):
        highlights.append(f"{new_limits['storage_gb']}GB storage")

    summary = ", ".join(highlights[:3]) if highlights else "enhanced features"

    await service.create_notification(
        tenant_id=tenant_id,
        user_id=user_id,
        title="Plan upgraded successfully!",
        message=f"Your plan has been upgraded from {previous_plan} to {new_plan}. New limits: {summary}",
        type="success",
        category="system",
        action_label="View Details",
        action_url="/organization/subscription",
        entity_type="subscription",
        extra_data={
            "previous_plan": previous_plan,
            "new_plan": new_plan,
            "new_limits": new_limits,
        },
    )


async def notify_plan_downgrade(
    db: AsyncSession,
    tenant_id: UUID,
    user_id: UUID,
    previous_plan: str,
    new_plan: str,
    read_only_mode: bool = False,
):
    """Create notification for plan downgrade"""
    service = NotificationService(db)

    if read_only_mode:
        await service.create_notification(
            tenant_id=tenant_id,
            user_id=user_id,
            title="Account in read-only mode",
            message=f"Your plan was downgraded to {new_plan}. Usage exceeds new limits - please reduce usage to restore full access.",
            type="warning",
            category="system",
            action_label="View Details",
            action_url="/organization/subscription",
            entity_type="subscription",
            extra_data={
                "previous_plan": previous_plan,
                "new_plan": new_plan,
                "read_only": True,
            },
        )
    else:
        await service.create_notification(
            tenant_id=tenant_id,
            user_id=user_id,
            title="Plan downgraded successfully!",
            message=f"Your plan has been downgraded from {previous_plan} to {new_plan}.",
            type="info",
            category="system",
            action_label="View Details",
            action_url="/organization/subscription",
            entity_type="subscription",
            extra_data={
                "previous_plan": previous_plan,
                "new_plan": new_plan,
            },
        )


async def notify_addon_purchase(
    db: AsyncSession,
    tenant_id: UUID,
    user_id: UUID,
    addon_name: str,
    credits_added: int,
    credit_type: str,
):
    """Create notification for successful add-on purchase"""
    service = NotificationService(db)

    # Format credit type for display
    credit_type_display = {
        "RU": "Resume Uploads",
        "RS": "Resume Scorings",
        "AS": "Assessments",
        "AIU": "AI Interviews",
        "max_jobs": "Job Postings",
        "max_seats": "Team Seats",
    }.get(credit_type, credit_type)

    await service.create_notification(
        tenant_id=tenant_id,
        user_id=user_id,
        title="Add-on purchased successfully!",
        message=f"Added {credits_added} {credit_type_display} credits to your account.",
        type="success",
        category="system",
        action_label="View Usage",
        action_url="/organization/subscription",
        entity_type="addon",
        extra_data={
            "addon_name": addon_name,
            "credits_added": credits_added,
            "credit_type": credit_type,
        },
    )
