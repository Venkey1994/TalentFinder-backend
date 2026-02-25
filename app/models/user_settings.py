"""
User Settings Model
Stores user-specific preferences, notifications, and workflow settings
"""
from sqlalchemy import Column, String, Boolean, DateTime, Integer, ForeignKey, Text
from sqlalchemy.dialects.postgresql import UUID
from datetime import datetime
from app.utils.tz import tz_now
import uuid

from app.models.tenant_user import TenantBase


class UserSettings(TenantBase):
    """
    User settings model for tenant-isolated databases.
    Stores notification preferences, job preferences, workflow settings,
    privacy settings, and appearance settings.
    """
    __tablename__ = "user_settings"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(UUID(as_uuid=True), nullable=False, unique=True)

    # ========================================================================
    # Notification Settings
    # ========================================================================
    # Email Notifications
    email_new_applicant = Column(Boolean, default=True)
    email_assessment_complete = Column(Boolean, default=True)
    email_interview_scheduled = Column(Boolean, default=True)
    email_candidate_message = Column(Boolean, default=False)
    email_job_expiring = Column(Boolean, default=True)

    # Push Notifications
    push_new_applicant = Column(Boolean, default=True)
    push_assessment_complete = Column(Boolean, default=False)
    push_interview_reminder = Column(Boolean, default=True)
    push_candidate_viewed = Column(Boolean, default=False)

    # Digest Notifications
    weekly_digest = Column(Boolean, default=True)
    monthly_report = Column(Boolean, default=True)

    # ========================================================================
    # Job Preferences
    # ========================================================================
    auto_save_jd = Column(Boolean, default=True)
    default_job_type = Column(String(50), default='Full-time')
    default_location = Column(String(50), default='Remote')
    require_assessment = Column(Boolean, default=False)
    auto_publish = Column(Boolean, default=False)
    default_expiry_days = Column(Integer, default=30)

    # ========================================================================
    # Workflow Preferences
    # ========================================================================
    auto_screen_resumes = Column(Boolean, default=True)
    ai_assistance = Column(Boolean, default=True)
    bulk_action_confirmation = Column(Boolean, default=True)
    show_advanced_filters = Column(Boolean, default=True)
    default_sort_order = Column(String(50), default='latest')

    # ========================================================================
    # Privacy Settings
    # ========================================================================
    profile_visibility = Column(String(20), default='team')
    show_email = Column(Boolean, default=False)
    show_phone = Column(Boolean, default=False)
    show_activity_status = Column(Boolean, default=True)

    # ========================================================================
    # Appearance Settings
    # ========================================================================
    theme = Column(String(20), default='light')
    language = Column(String(10), default='en')
    date_format = Column(String(20), default='MM/DD/YYYY')
    time_format = Column(String(10), default='12h')
    default_view = Column(String(50), default='dashboard')

    # ========================================================================
    # Security Settings
    # ========================================================================
    two_factor_enabled = Column(Boolean, default=False)
    two_factor_secret = Column(String(255), nullable=True)
    session_timeout_minutes = Column(Integer, default=30)

    # Timestamps
    created_at = Column(DateTime, default=tz_now)
    updated_at = Column(DateTime, default=tz_now, onupdate=tz_now)

    def to_dict(self):
        """Convert settings to dictionary"""
        return {
            'id': str(self.id),
            'user_id': str(self.user_id),
            # Notification Settings
            'email_new_applicant': self.email_new_applicant,
            'email_assessment_complete': self.email_assessment_complete,
            'email_interview_scheduled': self.email_interview_scheduled,
            'email_candidate_message': self.email_candidate_message,
            'email_job_expiring': self.email_job_expiring,
            'push_new_applicant': self.push_new_applicant,
            'push_assessment_complete': self.push_assessment_complete,
            'push_interview_reminder': self.push_interview_reminder,
            'push_candidate_viewed': self.push_candidate_viewed,
            'weekly_digest': self.weekly_digest,
            'monthly_report': self.monthly_report,
            # Job Preferences
            'auto_save_jd': self.auto_save_jd,
            'default_job_type': self.default_job_type,
            'default_location': self.default_location,
            'require_assessment': self.require_assessment,
            'auto_publish': self.auto_publish,
            'default_expiry_days': self.default_expiry_days,
            # Workflow Preferences
            'auto_screen_resumes': self.auto_screen_resumes,
            'ai_assistance': self.ai_assistance,
            'bulk_action_confirmation': self.bulk_action_confirmation,
            'show_advanced_filters': self.show_advanced_filters,
            'default_sort_order': self.default_sort_order,
            # Privacy Settings
            'profile_visibility': self.profile_visibility,
            'show_email': self.show_email,
            'show_phone': self.show_phone,
            'show_activity_status': self.show_activity_status,
            # Appearance Settings
            'theme': self.theme,
            'language': self.language,
            'date_format': self.date_format,
            'time_format': self.time_format,
            'default_view': self.default_view,
            # Security Settings
            'two_factor_enabled': self.two_factor_enabled,
            'session_timeout_minutes': self.session_timeout_minutes,
            # Timestamps
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
        }
