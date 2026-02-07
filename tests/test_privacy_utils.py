"""
Unit Tests for Privacy Utility Functions
GDPR/DPDP Compliance - Email Masking Tests
"""
import pytest
from app.utils.privacy import (
    mask_email,
    mask_phone,
    mask_candidate_name,
    mask_audit_details,
    mask_pii,
)


class TestEmailMasking:
    """Test email masking functionality."""

    def test_mask_standard_email(self):
        """Test masking of standard email addresses."""
        assert mask_email("john.doe@example.com") == "j******e@example.com"
        assert mask_email("candidate@email.com") == "c*******e@email.com"
        assert mask_email("test@company.co.uk") == "t**t@company.co.uk"

    def test_mask_short_emails(self):
        """Test masking of short email addresses."""
        assert mask_email("a@test.com") == "a*@test.com"
        assert mask_email("ab@test.com") == "a*@test.com"
        assert mask_email("abc@test.com") == "a*c@test.com"

    def test_mask_long_emails(self):
        """Test masking of long email addresses."""
        assert mask_email("verylongemailaddress@example.com") == "v******************s@example.com"
        assert mask_email("firstname.lastname@company.org") == "f*******************e@company.org"

    def test_mask_none_and_empty(self):
        """Test masking with None and empty strings."""
        assert mask_email(None) == ""
        assert mask_email("") == ""
        assert mask_email("   ") == "   "  # Whitespace preserved

    def test_mask_invalid_email(self):
        """Test masking with invalid email formats."""
        assert mask_email("notanemail") == "notanemail"  # No @ sign
        assert mask_email("invalid@") == "invalid@"  # No domain
        assert mask_email("@invalid.com") == "@invalid.com"  # No local part

    def test_mask_special_characters(self):
        """Test masking with special characters in email."""
        assert mask_email("user+tag@example.com") == "u******g@example.com"
        assert mask_email("user_name@test.org") == "u*******e@test.org"
        assert mask_email("first.last@company.com") == "f********t@company.com"


class TestPhoneMasking:
    """Test phone number masking functionality."""

    def test_mask_standard_phone(self):
        """Test masking of standard phone numbers."""
        assert mask_phone("555-123-4567") == "****4567"
        assert mask_phone("5551234567") == "******4567"

    def test_mask_international_phone(self):
        """Test masking of international phone numbers."""
        result = mask_phone("+1-555-123-4567")
        assert "+1" in result
        assert "4567" in result
        assert "*" in result

    def test_mask_short_phone(self):
        """Test masking of short phone numbers."""
        assert mask_phone("1234") == "1234"
        assert mask_phone("123") == "**3"

    def test_mask_none_and_empty_phone(self):
        """Test masking with None and empty strings."""
        assert mask_phone(None) == ""
        assert mask_phone("") == ""


class TestNameMasking:
    """Test name masking functionality."""

    def test_mask_full_name(self):
        """Test masking of full names."""
        assert mask_candidate_name("John Doe") == "J*** D**"
        assert mask_candidate_name("John Smith Jr.") == "J*** S**** J*."
        assert mask_candidate_name("FirstName LastName") == "F******** L*******"

    def test_mask_single_name(self):
        """Test masking of single names."""
        assert mask_candidate_name("Maria") == "M****"
        assert mask_candidate_name("Bob") == "B**"
        assert mask_candidate_name("A") == "A"

    def test_mask_none_and_empty_name(self):
        """Test masking with None and empty strings."""
        assert mask_candidate_name(None) == ""
        assert mask_candidate_name("") == ""
        assert mask_candidate_name("   ") == ""


class TestAuditDetailsMasking:
    """Test automatic masking of audit log details."""

    def test_mask_email_fields(self):
        """Test automatic masking of email fields."""
        details = {
            "candidate_email": "john@example.com",
            "user_email": "admin@company.com",
            "other_field": "not_masked",
        }
        masked = mask_audit_details(details)

        assert masked["candidate_email"] == "j***n@example.com"
        assert masked["user_email"] == "a****n@company.com"
        assert masked["other_field"] == "not_masked"

    def test_mask_phone_fields(self):
        """Test automatic masking of phone fields."""
        details = {
            "candidate_phone": "555-123-4567",
            "mobile": "1234567890",
            "other_field": "not_masked",
        }
        masked = mask_audit_details(details)

        assert "*" in masked["candidate_phone"]
        assert "4567" in masked["candidate_phone"]
        assert "*" in masked["mobile"]

    def test_mask_name_fields(self):
        """Test automatic masking of name fields."""
        details = {
            "candidate_name": "John Doe",
            "full_name": "Jane Smith",
            "filename": "report.pdf",  # Should NOT be masked
        }
        masked = mask_audit_details(details)

        assert masked["candidate_name"] == "J*** D**"
        assert masked["full_name"] == "J*** S****"
        assert masked["filename"] == "report.pdf"  # Not masked

    def test_mask_nested_dictionaries(self):
        """Test masking of nested dictionary structures."""
        details = {
            "candidate": {
                "email": "test@example.com",
                "name": "Test User",
            },
            "assessment": {
                "title": "Python Developer Assessment",
            }
        }
        masked = mask_audit_details(details)

        assert masked["candidate"]["email"] == "t**t@example.com"
        assert masked["candidate"]["name"] == "T*** U***"
        assert masked["assessment"]["title"] == "Python Developer Assessment"

    def test_mask_lists(self):
        """Test masking of lists in audit details."""
        details = {
            "emails": ["user1@test.com", "user2@test.com"],
            "candidates": [
                {"email": "candidate1@test.com", "name": "John Doe"},
                {"email": "candidate2@test.com", "name": "Jane Smith"},
            ]
        }
        masked = mask_audit_details(details)

        # Lists of strings remain unchanged (not automatically masked)
        assert masked["emails"] == ["user1@test.com", "user2@test.com"]

        # Lists of dicts get masked
        assert masked["candidates"][0]["email"] == "c********1@test.com"
        assert masked["candidates"][0]["name"] == "J*** D**"
        assert masked["candidates"][1]["email"] == "c********2@test.com"
        assert masked["candidates"][1]["name"] == "J*** S****"

    def test_mask_none_values(self):
        """Test masking with None values."""
        details = {
            "candidate_email": None,
            "candidate_name": None,
            "some_field": "value",
        }
        masked = mask_audit_details(details)

        assert masked["candidate_email"] is None
        assert masked["candidate_name"] is None
        assert masked["some_field"] == "value"

    def test_mask_empty_dict(self):
        """Test masking with empty dictionary."""
        assert mask_audit_details({}) == {}
        assert mask_audit_details(None) is None


class TestMaskPII:
    """Test convenience PII masking function."""

    def test_mask_pii_email(self):
        """Test PII masking for email type."""
        assert mask_pii("test@example.com", "email") == "t**t@example.com"

    def test_mask_pii_phone(self):
        """Test PII masking for phone type."""
        result = mask_pii("555-123-4567", "phone")
        assert "*" in result
        assert "4567" in result

    def test_mask_pii_name(self):
        """Test PII masking for name type."""
        assert mask_pii("John Doe", "name") == "J*** D**"

    def test_mask_pii_unknown_type(self):
        """Test PII masking for unknown type."""
        assert mask_pii("some_value", "unknown") == "some_value"


# Run tests with: pytest tests/test_privacy_utils.py -v
