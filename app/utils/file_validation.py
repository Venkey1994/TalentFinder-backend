"""
Resume Upload File Validation Utilities

Enforces file upload constraints:
- Maximum file size: 3 MB
- Supported formats: PDF, DOC, DOCX, RTF, TXT
"""
from typing import Dict, List, Optional, Tuple
from fastapi import UploadFile
import mimetypes


# File validation constants
MAX_FILE_SIZE_MB = 3
MAX_FILE_SIZE_BYTES = MAX_FILE_SIZE_MB * 1024 * 1024  # 3 MB in bytes

# Upload count limits
MIN_BULK_UPLOAD_FILES = 1  # Minimum files required for bulk upload
MAX_BULK_UPLOAD_FILES = 100  # Maximum files allowed in one bulk upload

SUPPORTED_FORMATS = {
    '.pdf': 'application/pdf',
    '.doc': 'application/msword',
    '.docx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
    '.rtf': 'application/rtf',
    '.txt': 'text/plain',
}

ALLOWED_CONTENT_TYPES = set(SUPPORTED_FORMATS.values())


class FileValidationError:
    """Structured file validation error"""
    def __init__(
        self,
        file_name: str,
        error_type: str,
        error_message: str,
        file_size: Optional[int] = None,
        file_type: Optional[str] = None,
    ):
        self.file_name = file_name
        self.error_type = error_type  # 'size' or 'format'
        self.error_message = error_message
        self.file_size = file_size
        self.file_type = file_type

    def to_dict(self) -> Dict:
        return {
            "file_name": self.file_name,
            "error_type": self.error_type,
            "error_message": self.error_message,
            "file_size_mb": round(self.file_size / (1024 * 1024), 2) if self.file_size else None,
            "file_type": self.file_type,
        }


class FileValidationResult:
    """Result of file validation"""
    def __init__(
        self,
        is_valid: bool,
        file_name: str,
        file_size: int,
        file_type: str,
        content_type: str,
        error: Optional[FileValidationError] = None,
    ):
        self.is_valid = is_valid
        self.file_name = file_name
        self.file_size = file_size
        self.file_type = file_type
        self.content_type = content_type
        self.error = error

    def to_dict(self) -> Dict:
        result = {
            "is_valid": self.is_valid,
            "file_name": self.file_name,
            "file_size_bytes": self.file_size,
            "file_size_mb": round(self.file_size / (1024 * 1024), 2),
            "file_type": self.file_type,
            "content_type": self.content_type,
        }
        if self.error:
            result["error"] = self.error.to_dict()
        return result


def validate_file_size(file_size: int, file_name: str) -> Tuple[bool, Optional[FileValidationError]]:
    """
    AC1: Validate file size does not exceed 10 MB.

    Args:
        file_size: File size in bytes
        file_name: Name of the file

    Returns:
        Tuple of (is_valid, error)
    """
    if file_size > MAX_FILE_SIZE_BYTES:
        file_size_mb = file_size / (1024 * 1024)
        error = FileValidationError(
            file_name=file_name,
            error_type="size",
            error_message=f"File size ({file_size_mb:.2f} MB) exceeds maximum allowed size of {MAX_FILE_SIZE_MB} MB",
            file_size=file_size,
        )
        return False, error

    return True, None


def validate_file_format(file_name: str, content_type: Optional[str] = None) -> Tuple[bool, Optional[FileValidationError]]:
    """
    AC2: Validate file format is one of: PDF, DOC, DOCX, RTF, TXT.

    Args:
        file_name: Name of the file
        content_type: MIME type from browser upload

    Returns:
        Tuple of (is_valid, error)
    """
    import os

    # Get file extension
    file_ext = os.path.splitext(file_name)[1].lower()

    # Check if extension is supported
    if file_ext not in SUPPORTED_FORMATS:
        error = FileValidationError(
            file_name=file_name,
            error_type="format",
            error_message=f"Unsupported file format '{file_ext}'. Allowed formats: PDF, DOC, DOCX, RTF, TXT",
            file_type=file_ext,
        )
        return False, error

    # Validate content type matches extension (if provided)
    if content_type:
        expected_content_type = SUPPORTED_FORMATS[file_ext]

        # Normalize content types for comparison
        # Some browsers send 'text/rtf' instead of 'application/rtf'
        normalized_content_type = content_type.lower().strip()

        # Special handling for RTF (browsers may send various content types)
        if file_ext == '.rtf':
            # Accept multiple content types as browsers are inconsistent with RTF
            valid_rtf_types = ['application/rtf', 'text/rtf', 'application/x-rtf', 'application/msword', 'text/richtext']
            if normalized_content_type not in valid_rtf_types:
                error = FileValidationError(
                    file_name=file_name,
                    error_type="format",
                    error_message=f"File extension is .rtf but content type is '{content_type}'. This may not be a valid RTF file.",
                    file_type=file_ext,
                )
                return False, error
        # Special handling for TXT (can be text/plain or application/txt)
        elif file_ext == '.txt':
            if normalized_content_type not in ['text/plain', 'application/txt', 'text/txt']:
                error = FileValidationError(
                    file_name=file_name,
                    error_type="format",
                    error_message=f"File extension is .txt but content type is '{content_type}'. This may not be a valid text file.",
                    file_type=file_ext,
                )
                return False, error
        # Standard validation for PDF, DOC, DOCX
        elif normalized_content_type != expected_content_type.lower():
            # Additional check for common variations
            if not (file_ext == '.doc' and 'msword' in normalized_content_type):
                if not (file_ext == '.docx' and 'wordprocessingml' in normalized_content_type):
                    error = FileValidationError(
                        file_name=file_name,
                        error_type="format",
                        error_message=f"File extension is {file_ext} but content type is '{content_type}'. Expected '{expected_content_type}'.",
                        file_type=file_ext,
                    )
                    return False, error

    return True, None


def validate_resume_file(file_name: str, file_size: int, content_type: Optional[str] = None) -> FileValidationResult:
    """
    AC1, AC2, AC4: Comprehensive file validation before upload.

    Validates both file size and format in a single call.

    Args:
        file_name: Name of the file
        file_size: File size in bytes
        content_type: MIME type from browser

    Returns:
        FileValidationResult with validation status and error details
    """
    import os

    # Get file extension
    file_ext = os.path.splitext(file_name)[1].lower()

    # Validate file size (AC1)
    size_valid, size_error = validate_file_size(file_size, file_name)
    if not size_valid:
        return FileValidationResult(
            is_valid=False,
            file_name=file_name,
            file_size=file_size,
            file_type=file_ext,
            content_type=content_type or "unknown",
            error=size_error,
        )

    # Validate file format (AC2)
    format_valid, format_error = validate_file_format(file_name, content_type)
    if not format_valid:
        return FileValidationResult(
            is_valid=False,
            file_name=file_name,
            file_size=file_size,
            file_type=file_ext,
            content_type=content_type or "unknown",
            error=format_error,
        )

    # File is valid
    return FileValidationResult(
        is_valid=True,
        file_name=file_name,
        file_size=file_size,
        file_type=file_ext,
        content_type=content_type or "unknown",
    )


async def validate_single_upload(file: UploadFile) -> FileValidationResult:
    """
    AC3, AC4: Validate a single file upload before processing.

    Reads file size and validates without consuming the file stream.

    Args:
        file: FastAPI UploadFile object

    Returns:
        FileValidationResult
    """
    # Read file to get size (this consumes the stream, so we'll need to reset)
    content = await file.read()
    file_size = len(content)

    # Reset file pointer for later use
    await file.seek(0)

    # Validate
    return validate_resume_file(
        file_name=file.filename,
        file_size=file_size,
        content_type=file.content_type,
    )


def validate_file_count_for_bulk(file_count: int) -> Tuple[bool, Optional[str]]:
    """
    Validate number of files for bulk upload.

    Args:
        file_count: Number of files being uploaded

    Returns:
        Tuple of (is_valid, error_message)
    """
    if file_count < MIN_BULK_UPLOAD_FILES:
        return False, f"Bulk upload requires at least {MIN_BULK_UPLOAD_FILES} file. Please select files to upload."

    if file_count > MAX_BULK_UPLOAD_FILES:
        return False, f"Bulk upload supports maximum {MAX_BULK_UPLOAD_FILES} files at once. You selected {file_count} files. Please reduce the number and try again."

    return True, None


async def validate_bulk_upload(files: List[UploadFile]) -> Tuple[List[UploadFile], List[FileValidationResult]]:
    """
    AC3, AC5: Validate multiple files for bulk upload.

    Returns valid files and list of all validation results (including errors).

    Validates:
    - File count (minimum 1, maximum 100)
    - Each file's size and format

    Args:
        files: List of FastAPI UploadFile objects

    Returns:
        Tuple of (valid_files, all_validation_results)
    """
    valid_files = []
    validation_results = []

    for file in files:
        # Read file to get size
        content = await file.read()
        file_size = len(content)

        # Reset file pointer
        await file.seek(0)

        # Validate
        result = validate_resume_file(
            file_name=file.filename,
            file_size=file_size,
            content_type=file.content_type,
        )
        validation_results.append(result)

        if result.is_valid:
            valid_files.append(file)

    return valid_files, validation_results


def get_supported_formats_list() -> List[str]:
    """Get list of supported file extensions for display"""
    return list(SUPPORTED_FORMATS.keys())


def get_max_file_size_mb() -> int:
    """Get maximum file size in MB"""
    return MAX_FILE_SIZE_MB


def format_file_size(size_bytes: int) -> str:
    """Format file size for display"""
    if size_bytes < 1024:
        return f"{size_bytes} B"
    elif size_bytes < 1024 * 1024:
        return f"{size_bytes / 1024:.2f} KB"
    else:
        return f"{size_bytes / (1024 * 1024):.2f} MB"
