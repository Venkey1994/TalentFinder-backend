"""
Scoring Error Handling Utilities
Provides structured, user-friendly error responses for resume scoring operations.
"""
from enum import Enum
from typing import Optional, Dict, Any
from fastapi import HTTPException, status


class ScoringErrorCode(str, Enum):
    """Standardized error codes for resume scoring operations"""
    # Timeout errors
    SCORING_TIMEOUT = "SCORING_TIMEOUT"
    AI_SERVICE_TIMEOUT = "AI_SERVICE_TIMEOUT"

    # Parsing errors
    RESPONSE_PARSING_ERROR = "RESPONSE_PARSING_ERROR"
    INVALID_JSON_RESPONSE = "INVALID_JSON_RESPONSE"
    VALIDATION_ERROR = "VALIDATION_ERROR"

    # File errors
    INVALID_RESUME_FORMAT = "INVALID_RESUME_FORMAT"
    RESUME_FILE_NOT_FOUND = "RESUME_FILE_NOT_FOUND"
    RESUME_UNREADABLE = "RESUME_UNREADABLE"
    JD_NOT_FOUND = "JD_NOT_FOUND"

    # AI/LLM errors
    AI_SERVICE_ERROR = "AI_SERVICE_ERROR"
    LLM_ERROR = "LLM_ERROR"
    MODEL_UNAVAILABLE = "MODEL_UNAVAILABLE"

    # Quota errors
    QUOTA_EXHAUSTED = "QUOTA_EXHAUSTED"
    INSUFFICIENT_UNITS = "INSUFFICIENT_UNITS"

    # System errors
    SYSTEM_ERROR = "SYSTEM_ERROR"
    DATABASE_ERROR = "DATABASE_ERROR"


class ScoringError:
    """Factory for creating structured scoring error responses"""

    @staticmethod
    def create_error_response(
        error_code: ScoringErrorCode,
        user_message: str,
        technical_message: Optional[str] = None,
        retry_allowed: bool = True,
        action_required: Optional[str] = None,
        **extra_fields
    ) -> Dict[str, Any]:
        """
        Create a structured error response.

        Args:
            error_code: Standardized error code
            user_message: User-friendly message
            technical_message: Technical details (for logging)
            retry_allowed: Whether user can retry
            action_required: Actionable next steps
            **extra_fields: Additional context fields

        Returns:
            Structured error response dictionary
        """
        response = {
            "error": error_code.value,
            "code": error_code.value,
            "message": user_message,
            "user_message": user_message,
            "retry_allowed": retry_allowed,
        }

        if technical_message:
            response["technical_details"] = technical_message

        if action_required:
            response["action_required"] = action_required
        else:
            # Default actions based on error type
            if retry_allowed:
                response["action_required"] = "Please try again. If the issue persists, contact support."
            else:
                response["action_required"] = "Please contact your administrator for assistance."

        # Add support contact for critical errors
        if error_code in [
            ScoringErrorCode.SYSTEM_ERROR,
            ScoringErrorCode.DATABASE_ERROR,
            ScoringErrorCode.MODEL_UNAVAILABLE,
        ]:
            response["support_contact"] = "support@talentflow.com"

        # Merge extra fields
        response.update(extra_fields)

        return response


def create_timeout_error(
    timeout_seconds: int = 300,
    operation: str = "AI scoring"
) -> HTTPException:
    """
    Create user-friendly timeout error.

    Args:
        timeout_seconds: Timeout duration
        operation: Operation that timed out

    Returns:
        HTTPException with structured response
    """
    return HTTPException(
        status_code=status.HTTP_504_GATEWAY_TIMEOUT,
        detail=ScoringError.create_error_response(
            error_code=ScoringErrorCode.SCORING_TIMEOUT,
            user_message=f"The {operation} service took longer than expected ({timeout_seconds}s timeout).",
            action_required="Please try again. The system will retry automatically if needed.",
            retry_allowed=True,
            timeout_seconds=timeout_seconds,
        )
    )


def create_parsing_error(
    error_details: Optional[str] = None
) -> HTTPException:
    """
    Create user-friendly parsing error.

    Args:
        error_details: Technical error details

    Returns:
        HTTPException with structured response
    """
    return HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        detail=ScoringError.create_error_response(
            error_code=ScoringErrorCode.RESPONSE_PARSING_ERROR,
            user_message="The AI service returned an invalid response. This issue has been logged.",
            technical_message=error_details,
            action_required="Please try again. Our team has been notified of this issue.",
            retry_allowed=True,
        )
    )


def create_invalid_resume_error(
    reason: str = "unreadable or corrupted"
) -> HTTPException:
    """
    Create user-friendly invalid resume error.

    Args:
        reason: Why the resume is invalid

    Returns:
        HTTPException with structured response
    """
    return HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        detail=ScoringError.create_error_response(
            error_code=ScoringErrorCode.INVALID_RESUME_FORMAT,
            user_message=f"The resume file is {reason}.",
            action_required="Please re-upload the resume in a supported format (PDF, DOC, DOCX).",
            retry_allowed=False,
            reason=reason,
        )
    )


def create_llm_error(
    error_details: Optional[str] = None
) -> HTTPException:
    """
    Create user-friendly LLM/AI service error.

    Args:
        error_details: Technical error details

    Returns:
        HTTPException with structured response
    """
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail=ScoringError.create_error_response(
            error_code=ScoringErrorCode.AI_SERVICE_ERROR,
            user_message="The AI scoring service is temporarily unavailable.",
            technical_message=error_details,
            action_required="Please try again in a few minutes. The service should recover automatically.",
            retry_allowed=True,
        )
    )


def create_system_error(
    error_details: Optional[str] = None
) -> HTTPException:
    """
    Create user-friendly system error.

    Args:
        error_details: Technical error details

    Returns:
        HTTPException with structured response
    """
    return HTTPException(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        detail=ScoringError.create_error_response(
            error_code=ScoringErrorCode.SYSTEM_ERROR,
            user_message="An unexpected error occurred while processing your request.",
            technical_message=error_details,
            action_required="Please try again. If the issue persists, contact support.",
            retry_allowed=True,
        )
    )


def categorize_exception(exception: Exception) -> HTTPException:
    """
    Categorize an exception and return appropriate user-friendly HTTPException.

    Args:
        exception: The caught exception

    Returns:
        HTTPException with structured response
    """
    import json
    from pydantic import ValidationError
    import asyncio

    # Timeout errors
    if isinstance(exception, asyncio.TimeoutError):
        return create_timeout_error()

    # Parsing errors
    if isinstance(exception, json.JSONDecodeError):
        return create_parsing_error(f"Invalid JSON: {str(exception)}")

    if isinstance(exception, ValidationError):
        return create_parsing_error(f"Validation failed: {str(exception)}")

    # Value errors (usually validation)
    if isinstance(exception, ValueError):
        error_str = str(exception).lower()
        if "not found" in error_str:
            return HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=ScoringError.create_error_response(
                    error_code=ScoringErrorCode.JD_NOT_FOUND,
                    user_message=str(exception),
                    retry_allowed=False,
                )
            )
        return create_parsing_error(str(exception))

    # File errors
    if isinstance(exception, FileNotFoundError):
        return create_invalid_resume_error("file not found")

    # Default to system error
    return create_system_error(str(exception))
