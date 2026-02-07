"""
Privacy Utility Functions
GDPR/DPDP Compliance - Data Masking and Anonymization
"""
import re
from typing import Optional


def mask_email(email: Optional[str]) -> str:
    """
    Mask email address for privacy compliance (GDPR, DPDP, CCPA).

    Masking Strategy:
    - Keeps first and last character of local part
    - Masks middle characters with asterisks
    - Preserves domain for audit trail context

    Examples:
        john.doe@example.com    → j******e@example.com
        candidate@email.com     → c*******e@email.com
        a@test.com              → a*@test.com
        ab@test.com             → a*@test.com
        test@company.co.uk      → t**t@company.co.uk

    Args:
        email: Email address to mask (can be None)

    Returns:
        Masked email address, or original if invalid format
    """
    if not email:
        return ""

    # Basic email validation
    if '@' not in email:
        return email  # Return as-is if not a valid email format

    try:
        local, domain = email.split('@', 1)

        if len(local) == 0:
            return email  # Invalid email
        elif len(local) == 1:
            # Single character local part: a@example.com → a*@example.com
            return f"{local}*@{domain}"
        elif len(local) == 2:
            # Two character local part: ab@example.com → a*@example.com
            return f"{local[0]}*@{domain}"
        else:
            # Three or more characters: keep first and last, mask middle
            masked_middle = '*' * (len(local) - 2)
            return f"{local[0]}{masked_middle}{local[-1]}@{domain}"

    except Exception as e:
        # If any error occurs during masking, return the original
        # This ensures audit logs are never lost due to masking errors
        print(f"[PRIVACY WARNING] Failed to mask email '{email}': {e}")
        return email


def mask_phone(phone: Optional[str]) -> str:
    """
    Mask phone number for privacy compliance.

    Masking Strategy:
    - Keeps country code if present
    - Masks middle digits
    - Keeps last 2-4 digits for identification

    Examples:
        +1-555-123-4567     → +1-***-***-4567
        555-123-4567        → ***-***-4567
        5551234567          → ******4567
        +91 98765 43210     → +91 ***** **210

    Args:
        phone: Phone number to mask (can be None)

    Returns:
        Masked phone number
    """
    if not phone:
        return ""

    # Remove all non-digit characters except + at start
    digits_only = re.sub(r'[^\d+]', '', phone)

    if len(digits_only) <= 4:
        # Very short number, mask all but last digit
        return '*' * (len(digits_only) - 1) + digits_only[-1] if digits_only else ""

    # Keep country code if present
    if digits_only.startswith('+'):
        # Keep + and first 1-3 digits (country code)
        country_code_match = re.match(r'\+\d{1,3}', digits_only)
        if country_code_match:
            country_code = country_code_match.group()
            remaining = digits_only[len(country_code):]
            # Mask all but last 4 digits
            if len(remaining) > 4:
                masked = country_code + ' ' + '*' * (len(remaining) - 4) + remaining[-4:]
            else:
                masked = country_code + ' ' + remaining
            return masked

    # No country code - mask all but last 4 digits
    if len(digits_only) > 4:
        return '*' * (len(digits_only) - 4) + digits_only[-4:]
    else:
        return digits_only


def mask_candidate_name(name: Optional[str]) -> str:
    """
    Mask candidate name for privacy compliance.

    Masking Strategy:
    - Keeps first name's first letter
    - Masks first name's remaining characters
    - Keeps last name's first letter
    - Masks last name's remaining characters

    Examples:
        John Doe            → J*** D**
        John Smith Jr.      → J*** S**** J*.
        Maria               → M****
        FirstName LastName  → F******** L*******

    Args:
        name: Full name to mask (can be None)

    Returns:
        Masked name
    """
    if not name or not name.strip():
        return ""

    parts = name.strip().split()

    if not parts:
        return ""

    masked_parts = []
    for part in parts:
        if len(part) == 0:
            continue
        elif len(part) == 1:
            masked_parts.append(part)
        else:
            # Keep first character, mask rest
            masked_parts.append(part[0] + '*' * (len(part) - 1))

    return ' '.join(masked_parts)


def should_mask_field(field_name: str) -> bool:
    """
    Determine if a field should be masked based on its name.

    Fields that should be masked:
    - email, candidate_email, user_email, contact_email
    - phone, candidate_phone, contact_phone, mobile
    - name, candidate_name, full_name, contact_name

    Args:
        field_name: Name of the field to check

    Returns:
        True if field should be masked
    """
    sensitive_fields = {
        'email', 'candidate_email', 'user_email', 'contact_email',
        'phone', 'candidate_phone', 'contact_phone', 'mobile', 'telephone',
        'name', 'candidate_name', 'full_name', 'contact_name',
    }

    field_lower = field_name.lower()
    return field_lower in sensitive_fields


def mask_audit_details(details: dict) -> dict:
    """
    Automatically mask sensitive fields in audit log details dictionary.

    This function scans a dictionary for common PII field names and applies
    appropriate masking functions.

    Args:
        details: Dictionary of audit log details

    Returns:
        New dictionary with sensitive fields masked
    """
    if not details or not isinstance(details, dict):
        return details

    masked_details = {}

    for key, value in details.items():
        if not value:
            masked_details[key] = value
            continue

        key_lower = key.lower()

        # Mask email fields
        if 'email' in key_lower and isinstance(value, str):
            masked_details[key] = mask_email(value)

        # Mask phone fields
        elif 'phone' in key_lower or 'mobile' in key_lower or 'telephone' in key_lower:
            if isinstance(value, str):
                masked_details[key] = mask_phone(value)
            else:
                masked_details[key] = value

        # Mask name fields
        elif 'name' in key_lower and key_lower not in ['filename', 'database_name', 'table_name', 'assessment_name', 'jd_name']:
            if isinstance(value, str):
                masked_details[key] = mask_candidate_name(value)
            else:
                masked_details[key] = value

        # Recursively mask nested dictionaries
        elif isinstance(value, dict):
            masked_details[key] = mask_audit_details(value)

        # Handle lists
        elif isinstance(value, list):
            masked_details[key] = [
                mask_audit_details(item) if isinstance(item, dict) else item
                for item in value
            ]

        else:
            # Keep non-sensitive fields as-is
            masked_details[key] = value

    return masked_details


# Convenience function for quick masking
def mask_pii(value: str, field_type: str = 'email') -> str:
    """
    Quick PII masking based on field type.

    Args:
        value: Value to mask
        field_type: Type of field ('email', 'phone', 'name')

    Returns:
        Masked value
    """
    if field_type == 'email':
        return mask_email(value)
    elif field_type == 'phone':
        return mask_phone(value)
    elif field_type == 'name':
        return mask_candidate_name(value)
    else:
        return value
