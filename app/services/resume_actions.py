"""
Resume Actions Service

Determines which actions are available on resumes from search results based on user permissions.

Available Actions:
- View resume
- Download PDF/DOCX
- Submit for Resume Scoring
- Attach to Assessment (Invite to Assessment)
- Include in AI Talent Match

**Role Enforcement**: Actions are allowed only if user has required permissions.
"""
from typing import Dict, List, Optional
from uuid import UUID
from app.dependencies import CurrentUser


class ResumeAction:
    """Resume action metadata"""

    def __init__(
        self,
        action_id: str,
        label: str,
        description: str,
        endpoint: str,
        method: str,
        required_permission: Optional[str] = None,
        icon: Optional[str] = None,
    ):
        self.action_id = action_id
        self.label = label
        self.description = description
        self.endpoint = endpoint
        self.method = method
        self.required_permission = required_permission
        self.icon = icon

    def to_dict(self) -> Dict:
        """Convert to dictionary for API response"""
        return {
            "action_id": self.action_id,
            "label": self.label,
            "description": self.description,
            "endpoint": self.endpoint,
            "method": self.method,
            "required_permission": self.required_permission,
            "icon": self.icon,
        }


# Define all available actions
ALL_ACTIONS = {
    "view": ResumeAction(
        action_id="view",
        label="View Resume",
        description="View full resume details",
        endpoint="/api/resumes/{resume_id}",
        method="GET",
        required_permission="can_view_resumes",
        icon="eye",
    ),
    "download": ResumeAction(
        action_id="download",
        label="Download Resume",
        description="Download resume file (PDF/DOCX)",
        endpoint="/api/resumes/{resume_id}/download",
        method="GET",
        required_permission="can_view_resumes",
        icon="download",
    ),
    "score": ResumeAction(
        action_id="score",
        label="Submit for Scoring",
        description="Score resume against a job description",
        endpoint="/api/resume-scoring/score",
        method="POST",
        required_permission="can_view_analytics",
        icon="chart-bar",
    ),
    "assess": ResumeAction(
        action_id="assess",
        label="Invite to Assessment",
        description="Send assessment invitation to candidate",
        endpoint="/api/assessments/{assessment_id}/invite",
        method="POST",
        required_permission="can_create_assessments",
        icon="clipboard-check",
    ),
    "ai_match": ResumeAction(
        action_id="ai_match",
        label="Add to AI Match",
        description="Include in AI Talent Match results",
        endpoint="/api/ai-talent-match/run",
        method="POST",
        required_permission="can_view_resumes",
        icon="sparkles",
    ),
}


class ResumeActionsService:
    """Service for determining available actions on resumes"""

    @staticmethod
    def get_available_actions(current_user: CurrentUser) -> List[Dict]:
        """
        Get list of actions available to the current user.

        **Role Enforcement**: Only returns actions for which user has permissions.

        Args:
            current_user: Current authenticated user

        Returns:
            List of available actions as dictionaries
        """
        available = []

        for action in ALL_ACTIONS.values():
            # Check if user has required permission
            if action.required_permission:
                # Check permission via user object
                if action.required_permission == "can_view_resumes" and not current_user.can_view_resumes:
                    continue
                if action.required_permission == "can_view_analytics" and not current_user.can_view_analytics:
                    continue
                if action.required_permission == "can_create_assessments" and not current_user.can_create_assessments:
                    continue
                if action.required_permission == "can_upload_resumes" and not current_user.can_upload_resumes:
                    continue

            available.append(action.to_dict())

        return available

    @staticmethod
    def check_action_permission(action_id: str, current_user: CurrentUser) -> bool:
        """
        Check if user has permission for a specific action.

        Args:
            action_id: Action ID (view, download, score, assess, ai_match)
            current_user: Current authenticated user

        Returns:
            True if user has permission, False otherwise
        """
        if action_id not in ALL_ACTIONS:
            return False

        action = ALL_ACTIONS[action_id]

        if not action.required_permission:
            return True

        # Check permission
        if action.required_permission == "can_view_resumes":
            return current_user.can_view_resumes
        if action.required_permission == "can_view_analytics":
            return current_user.can_view_analytics
        if action.required_permission == "can_create_assessments":
            return current_user.can_create_assessments
        if action.required_permission == "can_upload_resumes":
            return current_user.can_upload_resumes

        return False

    @staticmethod
    def get_action_metadata(action_id: str) -> Optional[Dict]:
        """
        Get metadata for a specific action.

        Args:
            action_id: Action ID

        Returns:
            Action metadata as dictionary, or None if action not found
        """
        action = ALL_ACTIONS.get(action_id)
        if action:
            return action.to_dict()
        return None

    @staticmethod
    def get_resume_actions_metadata(
        resume_id: UUID,
        current_user: CurrentUser,
    ) -> Dict:
        """
        Get action metadata for a specific resume.

        Returns available actions with resume ID substituted in endpoint URLs.

        Args:
            resume_id: Resume ID
            current_user: Current authenticated user

        Returns:
            Dictionary with available_actions and action_metadata
        """
        available_actions = []

        for action in ALL_ACTIONS.values():
            # Check permission
            if action.required_permission:
                if action.required_permission == "can_view_resumes" and not current_user.can_view_resumes:
                    continue
                if action.required_permission == "can_view_analytics" and not current_user.can_view_analytics:
                    continue
                if action.required_permission == "can_create_assessments" and not current_user.can_create_assessments:
                    continue
                if action.required_permission == "can_upload_resumes" and not current_user.can_upload_resumes:
                    continue

            # Substitute resume_id in endpoint URL
            action_dict = action.to_dict()
            action_dict["endpoint"] = action_dict["endpoint"].replace("{resume_id}", str(resume_id))

            available_actions.append(action_dict)

        return {
            "resume_id": str(resume_id),
            "available_actions": available_actions,
        }

    @staticmethod
    def get_bulk_action_metadata(current_user: CurrentUser) -> Dict:
        """
        Get metadata for bulk actions.

        Returns actions that can be performed on multiple resumes.

        Args:
            current_user: Current authenticated user

        Returns:
            Dictionary with bulk actions metadata
        """
        bulk_actions = []

        # Bulk scoring
        if current_user.can_view_analytics:
            bulk_actions.append({
                "action_id": "bulk_score",
                "label": "Bulk Score Resumes",
                "description": "Score multiple resumes against a job description",
                "endpoint": "/api/resume-scoring/bulk",
                "method": "POST",
                "required_permission": "can_view_analytics",
                "icon": "chart-bar",
                "max_batch_size": 100,
            })

        # Bulk assessment invitation
        if current_user.can_create_assessments:
            bulk_actions.append({
                "action_id": "bulk_assess",
                "label": "Bulk Invite to Assessment",
                "description": "Send assessment invitations to multiple candidates",
                "endpoint": "/api/assessments/{assessment_id}/invite/bulk",
                "method": "POST",
                "required_permission": "can_create_assessments",
                "icon": "clipboard-check",
                "max_batch_size": 50,
            })

        # Bulk AI match (run match with multiple resumes already in pool)
        if current_user.can_view_resumes:
            bulk_actions.append({
                "action_id": "bulk_ai_match",
                "label": "Run AI Match",
                "description": "Run AI Talent Match on selected resumes",
                "endpoint": "/api/ai-talent-match/run",
                "method": "POST",
                "required_permission": "can_view_resumes",
                "icon": "sparkles",
                "max_batch_size": 200,
            })

        return {
            "bulk_actions": bulk_actions,
        }
