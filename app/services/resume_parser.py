"""
Resume Parser Service
Extracts text from PDF/DOC/DOCX and parses it using OpenAI
Based on location.py reference implementation
"""
import os
import sys
import json
import tempfile
import subprocess
import platform
import shutil
from io import BytesIO
from typing import Optional, List, Dict, Any, Union
from pydantic import BaseModel, field_validator
from openai import AsyncOpenAI, OpenAI
import time
from app.services.ai_usage_helpers import track_openai_chat, track_error, track_openai_chat_sync, track_error_sync
from app.services.ai_usage_tracker import AIModule

# Try to import optional dependencies
try:
    import pdfplumber
    PDF_SUPPORT = True
except ImportError:
    PDF_SUPPORT = False
    print("Warning: pdfplumber not installed. PDF parsing disabled.")

try:
    from pdf2image import convert_from_bytes
    import pytesseract
    from PIL import Image
    OCR_PACKAGES_INSTALLED = True
except ImportError:
    OCR_PACKAGES_INSTALLED = False
    print("Warning: pdf2image/pytesseract not installed. OCR for image PDFs disabled.")

# Cross-platform OCR configuration
OCR_SUPPORT = False
POPPLER_PATH = None
TESSERACT_CMD = None

def _configure_ocr_paths():
    """Configure Tesseract and Poppler paths for the current platform."""
    global OCR_SUPPORT, POPPLER_PATH, TESSERACT_CMD

    if not OCR_PACKAGES_INSTALLED:
        print("[OCR-CONFIG] Python packages not installed, OCR disabled")
        return

    current_platform = platform.system().lower()
    print(f"[OCR-CONFIG] Detecting OCR dependencies for platform: {current_platform}")

    # Configure Tesseract
    tesseract_found = False
    if current_platform == 'windows':
        # Windows: Check common installation paths
        windows_tesseract_paths = [
            r'C:\Program Files\Tesseract-OCR\tesseract.exe',
            r'C:\Program Files (x86)\Tesseract-OCR\tesseract.exe',
            r'C:\Tesseract-OCR\tesseract.exe',
            os.path.expanduser(r'~\AppData\Local\Tesseract-OCR\tesseract.exe'),
        ]

        # Also check WinGet installation paths
        winget_base = os.path.expanduser(r'~\AppData\Local\Microsoft\WinGet\Packages')
        if os.path.exists(winget_base):
            for folder in os.listdir(winget_base):
                if 'tesseract' in folder.lower():
                    # Search for tesseract.exe in this folder
                    for root, dirs, files in os.walk(os.path.join(winget_base, folder)):
                        if 'tesseract.exe' in files:
                            windows_tesseract_paths.insert(0, os.path.join(root, 'tesseract.exe'))

        for path in windows_tesseract_paths:
            if os.path.exists(path):
                TESSERACT_CMD = path
                tesseract_found = True
                break
        # Also check PATH
        if not tesseract_found and shutil.which('tesseract'):
            TESSERACT_CMD = shutil.which('tesseract')
            tesseract_found = True
    else:
        # Linux/macOS: Check if tesseract is in PATH
        tesseract_path = shutil.which('tesseract')
        if tesseract_path:
            TESSERACT_CMD = tesseract_path
            tesseract_found = True
        else:
            # Common Linux paths
            linux_tesseract_paths = [
                '/usr/bin/tesseract',
                '/usr/local/bin/tesseract',
                '/opt/homebrew/bin/tesseract',  # macOS Homebrew ARM
                '/usr/local/Cellar/tesseract/*/bin/tesseract',  # macOS Homebrew Intel
            ]
            for path in linux_tesseract_paths:
                if os.path.exists(path):
                    TESSERACT_CMD = path
                    tesseract_found = True
                    break

    if tesseract_found and TESSERACT_CMD:
        pytesseract.pytesseract.tesseract_cmd = TESSERACT_CMD
        print(f"[OCR-CONFIG] Tesseract found at: {TESSERACT_CMD}")
    else:
        print("[OCR-CONFIG] WARNING: Tesseract not found!")
        if current_platform == 'windows':
            print("[OCR-CONFIG] Install from: https://github.com/UB-Mannheim/tesseract/wiki")
        elif current_platform == 'darwin':
            print("[OCR-CONFIG] Install with: brew install tesseract")
        else:
            print("[OCR-CONFIG] Install with: sudo apt-get install tesseract-ocr tesseract-ocr-eng")

    # Configure Poppler
    poppler_found = False
    if current_platform == 'windows':
        # Windows: Check common installation paths for poppler
        windows_poppler_paths = [
            r'C:\Program Files\poppler\Library\bin',
            r'C:\Program Files\poppler\bin',
            r'C:\Program Files (x86)\poppler\Library\bin',
            r'C:\poppler\Library\bin',
            r'C:\poppler\bin',
            os.path.expanduser(r'~\poppler\Library\bin'),
            os.path.expanduser(r'~\poppler\bin'),
        ]

        # Also check WinGet installation paths for Poppler
        winget_base = os.path.expanduser(r'~\AppData\Local\Microsoft\WinGet\Packages')
        if os.path.exists(winget_base):
            for folder in os.listdir(winget_base):
                if 'poppler' in folder.lower():
                    # Search for pdftoppm.exe in this folder
                    for root, dirs, files in os.walk(os.path.join(winget_base, folder)):
                        if 'pdftoppm.exe' in files or 'pdfinfo.exe' in files:
                            windows_poppler_paths.insert(0, root)

        # Check if pdfinfo (poppler utility) is in PATH
        if shutil.which('pdfinfo') or shutil.which('pdftoppm'):
            poppler_found = True
            POPPLER_PATH = None  # Let pdf2image find it in PATH
        else:
            for path in windows_poppler_paths:
                if os.path.exists(path) and (os.path.exists(os.path.join(path, 'pdfinfo.exe')) or os.path.exists(os.path.join(path, 'pdftoppm.exe'))):
                    POPPLER_PATH = path
                    poppler_found = True
                    break
    else:
        # Linux/macOS: Check if pdftoppm (poppler utility) is in PATH
        if shutil.which('pdftoppm') or shutil.which('pdfinfo'):
            poppler_found = True
            POPPLER_PATH = None  # Let pdf2image find it in PATH
        else:
            # Common Linux paths
            linux_poppler_paths = [
                '/usr/bin',
                '/usr/local/bin',
                '/opt/homebrew/bin',  # macOS Homebrew ARM
            ]
            for path in linux_poppler_paths:
                if os.path.exists(os.path.join(path, 'pdftoppm')):
                    POPPLER_PATH = path
                    poppler_found = True
                    break

    if poppler_found:
        print(f"[OCR-CONFIG] Poppler found" + (f" at: {POPPLER_PATH}" if POPPLER_PATH else " in PATH"))
    else:
        print("[OCR-CONFIG] WARNING: Poppler not found!")
        if current_platform == 'windows':
            print("[OCR-CONFIG] Install from: https://github.com/osborn/Poppler/releases")
            print("[OCR-CONFIG] Or use: choco install poppler")
        elif current_platform == 'darwin':
            print("[OCR-CONFIG] Install with: brew install poppler")
        else:
            print("[OCR-CONFIG] Install with: sudo apt-get install poppler-utils")

    # Enable OCR only if both dependencies are found
    if tesseract_found and poppler_found:
        OCR_SUPPORT = True
        print("[OCR-CONFIG] OCR fully configured and enabled")
    else:
        OCR_SUPPORT = False
        missing = []
        if not tesseract_found:
            missing.append("Tesseract")
        if not poppler_found:
            missing.append("Poppler")
        print(f"[OCR-CONFIG] OCR disabled - missing: {', '.join(missing)}")

# Configure OCR on module load
if OCR_PACKAGES_INSTALLED:
    _configure_ocr_paths()


def get_ocr_status() -> Dict[str, Any]:
    """
    Get the current OCR configuration status.
    Useful for health checks and debugging.
    """
    current_platform = platform.system().lower()

    status = {
        "ocr_enabled": OCR_SUPPORT,
        "platform": current_platform,
        "python_packages_installed": OCR_PACKAGES_INSTALLED,
        "tesseract_path": TESSERACT_CMD,
        "poppler_path": POPPLER_PATH,
        "tesseract_installed": TESSERACT_CMD is not None,
        "poppler_installed": POPPLER_PATH is not None or (OCR_PACKAGES_INSTALLED and shutil.which('pdftoppm') is not None),
    }

    # Add installation instructions if OCR is not available
    if not OCR_SUPPORT:
        if current_platform == 'windows':
            status["install_instructions"] = {
                "tesseract": "Download from https://github.com/UB-Mannheim/tesseract/wiki and add to PATH",
                "poppler": "Run: choco install poppler  OR download from https://github.com/osborn/Poppler/releases"
            }
        elif current_platform == 'darwin':
            status["install_instructions"] = {
                "tesseract": "Run: brew install tesseract",
                "poppler": "Run: brew install poppler"
            }
        else:
            status["install_instructions"] = {
                "tesseract": "Run: sudo apt-get install tesseract-ocr tesseract-ocr-eng",
                "poppler": "Run: sudo apt-get install poppler-utils"
            }

    return status


def reconfigure_ocr():
    """
    Re-run OCR configuration. Useful after installing dependencies.
    """
    if OCR_PACKAGES_INSTALLED:
        _configure_ocr_paths()
    return get_ocr_status()


try:
    from docx import Document
    DOCX_SUPPORT = True
except ImportError:
    DOCX_SUPPORT = False
    print("Warning: python-docx not installed. DOCX parsing disabled.")

try:
    from striprtf.striprtf import rtf_to_text
    RTF_SUPPORT = True
except ImportError:
    RTF_SUPPORT = False
    print("Warning: striprtf not installed. RTF parsing will use basic extraction.")

from app.config import settings


class ParsedSkills(BaseModel):
    technical_skills: Optional[List[str]] = None
    soft_skills: Optional[List[str]] = None


class ParsedExperience(BaseModel):
    company: Optional[str] = None
    job_title: Optional[str] = None
    start_date: Optional[str] = None
    end_date: Optional[str] = None
    description: Optional[str] = None
    achievements: Optional[List[str]] = None
    years_of_experience: Optional[str] = None
    responsibilities: Optional[List[str]] = None


class ParsedEducation(BaseModel):
    degree: Optional[str] = None
    institution: Optional[str] = None
    graduation_date: Optional[str] = None
    percentage_or_cgpa: Optional[str] = None
    field: Optional[str] = None


class ParsedCertification(BaseModel):
    name: Optional[str] = None
    issuing_organization: Optional[str] = None
    date_obtained: Optional[str] = None


class ParsedLanguage(BaseModel):
    name: Optional[str] = None
    proficiency: Optional[str] = None  # Native, Fluent, Conversational, Basic


def calculate_experience_years_from_history(experience_list: List[Dict[str, Any]]) -> Optional[float]:
    """
    Calculate total experience years from work history entries.
    Uses start_date and end_date to compute actual experience.
    This is more accurate than the summary which may be inflated.
    """
    if not experience_list:
        return None

    from datetime import datetime
    import re

    total_months = 0

    for exp in experience_list:
        if not isinstance(exp, dict):
            continue

        start_str = exp.get('start_date') or exp.get('start') or ''
        end_str = exp.get('end_date') or exp.get('end') or ''

        if not start_str:
            continue

        # Parse start date
        start_date = None
        try:
            # Try various date formats
            for fmt in ['%b %Y', '%B %Y', '%m/%Y', '%Y-%m', '%Y']:
                try:
                    start_date = datetime.strptime(start_str.strip(), fmt)
                    break
                except ValueError:
                    continue

            # Try to extract year and month from text like "Jan 2020" or "2020"
            if not start_date:
                year_match = re.search(r'(\d{4})', start_str)
                if year_match:
                    year = int(year_match.group(1))
                    month = 1
                    # Try to find month
                    month_names = ['jan', 'feb', 'mar', 'apr', 'may', 'jun',
                                   'jul', 'aug', 'sep', 'oct', 'nov', 'dec']
                    for i, m in enumerate(month_names):
                        if m in start_str.lower():
                            month = i + 1
                            break
                    start_date = datetime(year, month, 1)
        except Exception:
            continue

        if not start_date:
            continue

        # Parse end date (or use current date if "Present")
        end_date = datetime.now()
        if end_str and end_str.lower() not in ['present', 'current', 'now', 'ongoing', '']:
            try:
                for fmt in ['%b %Y', '%B %Y', '%m/%Y', '%Y-%m', '%Y']:
                    try:
                        end_date = datetime.strptime(end_str.strip(), fmt)
                        break
                    except ValueError:
                        continue

                if end_date == datetime.now():  # Still not parsed
                    year_match = re.search(r'(\d{4})', end_str)
                    if year_match:
                        year = int(year_match.group(1))
                        month = 12
                        month_names = ['jan', 'feb', 'mar', 'apr', 'may', 'jun',
                                       'jul', 'aug', 'sep', 'oct', 'nov', 'dec']
                        for i, m in enumerate(month_names):
                            if m in end_str.lower():
                                month = i + 1
                                break
                        end_date = datetime(year, month, 1)
            except Exception:
                pass

        # Calculate months for this job
        if end_date > start_date:
            months = (end_date.year - start_date.year) * 12 + (end_date.month - start_date.month)
            total_months += max(0, months)

    if total_months > 0:
        years = round(total_months / 12, 1)
        print(f"[RESUME-PARSER] Calculated experience from history: {years} years ({total_months} months)")
        return years

    return None


class ParsedResume(BaseModel):
    candidate_name: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None
    location: Optional[str] = None
    current_title: Optional[str] = None
    current_company: Optional[str] = None
    previous_company: Optional[str] = None
    professional_summary: Optional[str] = None
    skills: Optional[List[str]] = None
    technical_skills: Optional[List[str]] = None
    soft_skills: Optional[List[str]] = None
    experience: Optional[List[Dict[str, Any]]] = None
    education: Optional[List[Dict[str, Any]]] = None
    certifications: Optional[List[Any]] = None  # Can be list of strings or dicts
    languages: Optional[List[Dict[str, Any]]] = None  # [{name: "English", proficiency: "Fluent"}, ...]
    total_experience_years: Optional[float] = None
    notice_period: Optional[str] = None
    # Additional sections - extract ALL content from resume
    projects: Optional[List[Dict[str, Any]]] = None  # [{name, description, technologies, url, duration}]
    publications: Optional[List[Dict[str, Any]]] = None  # [{title, journal, date, url, description}]
    awards: Optional[List[Dict[str, Any]]] = None  # [{name, issuer, date, description}]
    hobbies: Optional[List[str]] = None  # List of hobbies/interests
    references: Optional[List[Dict[str, Any]]] = None  # [{name, title, company, contact}]
    linkedin: Optional[str] = None
    github: Optional[str] = None
    portfolio: Optional[str] = None
    objective: Optional[str] = None  # Career objective if different from summary
    achievements: Optional[List[str]] = None  # Standalone achievements section
    volunteer_experience: Optional[List[Dict[str, Any]]] = None
    additional_info: Optional[str] = None  # Any other content not categorized
    is_valid_resume: bool = False
    detected_document_type: Optional[str] = None  # Type of document if not a resume
    rejection_reason: Optional[str] = None  # Detailed reason for rejection

    @field_validator('additional_info', mode='before')
    @classmethod
    def convert_additional_info_to_string(cls, v):
        """Convert list to string if OpenAI returns a list instead of string"""
        if v is None:
            return None
        if isinstance(v, list):
            # Join list items with newlines
            return '\n'.join(str(item) for item in v)
        return str(v)


class ResumeParserService:
    """
    Service for parsing resumes from various file formats.
    Based on location.py reference implementation.
    """

    def __init__(self, openai_api_key: Optional[str] = None):
        self.openai_api_key = openai_api_key or getattr(settings, 'OPENAI_API_KEY', None)
        if self.openai_api_key:
            self.client = AsyncOpenAI(api_key=self.openai_api_key)
            self.sync_client = OpenAI(api_key=self.openai_api_key)
        else:
            self.client = None
            self.sync_client = None
        self.tenant_id = None
        self.resource_id = None

    def extract_text_from_pdf(self, file_content: bytes) -> str:
        """
        Extract text from PDF file using pdfplumber.
        Based on location.py PDF extraction.

        Raises:
            ValueError: If PDF is corrupted, password-protected, or unreadable
        """
        if not PDF_SUPPORT:
            raise ValueError("PDF parsing library not available")

        text = ""
        try:
            with pdfplumber.open(BytesIO(file_content)) as pdf:
                # Check if PDF is encrypted/password-protected
                if hasattr(pdf, 'metadata') and pdf.metadata:
                    # Some encrypted PDFs can be detected here
                    pass

                for page_num, page in enumerate(pdf.pages):
                    page_text_parts = []

                    # Method 1: Standard text extraction
                    page_text = page.extract_text()
                    if page_text:
                        page_text_parts.append(page_text)

                    # Method 2: Extract ALL words/characters and rebuild text
                    # This captures text boxes, headers, and text in different layers
                    try:
                        words = page.extract_words(
                            keep_blank_chars=True,
                            x_tolerance=3,
                            y_tolerance=3,
                            extra_attrs=['fontname', 'size']
                        )
                        if words:
                            # Sort words by position (top to bottom, left to right)
                            sorted_words = sorted(words, key=lambda w: (round(w['top'], 1), w['x0']))

                            # Group words into lines based on y-position
                            lines = []
                            current_line = []
                            current_y = None
                            y_threshold = 5  # pixels tolerance for same line

                            for word in sorted_words:
                                word_y = round(word['top'], 1)
                                if current_y is None or abs(word_y - current_y) <= y_threshold:
                                    current_line.append(word['text'])
                                    current_y = word_y if current_y is None else current_y
                                else:
                                    if current_line:
                                        lines.append(' '.join(current_line))
                                    current_line = [word['text']]
                                    current_y = word_y

                            if current_line:
                                lines.append(' '.join(current_line))

                            words_text = '\n'.join(lines)

                            # Only use words extraction if it found content not in standard extraction
                            # This helps capture headers and text boxes
                            if words_text and (not page_text or len(words_text) > len(page_text) * 0.8):
                                # Check if words extraction has content not in page_text
                                if page_text:
                                    # Look for name-like patterns at the start that might be missing
                                    first_lines = words_text.split('\n')[:3]
                                    for line in first_lines:
                                        line_clean = line.strip()
                                        if line_clean and line_clean not in page_text:
                                            # This line is missing from standard extraction
                                            page_text_parts.insert(0, line_clean)
                                            print(f"[PDF-PARSER] Found missing header text: {line_clean[:50]}...")
                                else:
                                    page_text_parts.append(words_text)
                    except Exception as word_err:
                        print(f"[PDF-PARSER] Words extraction failed: {word_err}")

                    # Method 3: Extract from annotations (text boxes, comments)
                    try:
                        if hasattr(page, 'annots') and page.annots:
                            for annot in page.annots:
                                if annot and 'contents' in annot and annot['contents']:
                                    annot_text = annot['contents'].strip()
                                    if annot_text and annot_text not in str(page_text_parts):
                                        page_text_parts.insert(0, annot_text)
                                        print(f"[PDF-PARSER] Found annotation text: {annot_text[:50]}...")
                    except Exception as annot_err:
                        pass  # Annotations may not be available

                    # Combine all text for this page
                    combined_page_text = '\n'.join(page_text_parts)
                    if combined_page_text:
                        text += combined_page_text + "\n"

                    # Also extract from tables
                    tables = page.extract_tables()
                    for table in tables:
                        for row in table:
                            if row:
                                row_text = " | ".join(str(cell) if cell else "" for cell in row)
                                if row_text.strip():
                                    text += row_text + "\n"

                    # Log first page extraction for debugging
                    if page_num == 0:
                        first_100_chars = text[:100].replace('\n', ' ')
                        print(f"[PDF-PARSER] First page starts with: {first_100_chars}...")

        except Exception as e:
            error_msg = str(e).lower()
            print(f"[PDF-PARSER] Error extracting PDF with pdfplumber: {e}")

            # For password-protected PDFs, raise immediately
            if any(keyword in error_msg for keyword in ['password', 'encrypted', 'decrypt', 'locked']):
                raise ValueError("PDF is password-protected. Please upload an unlocked version.")

            # For corrupted/invalid PDFs, try OCR first before giving up
            # Many "corrupted" PDFs are actually scanned images that can be OCR'd
            if any(keyword in error_msg for keyword in ['corrupt', 'damaged', 'invalid', 'malformed', 'eof marker', 'bad pdf', 'root object', 'not a pdf', 'is this really']):
                print(f"[PDF-PARSER] PDF may be corrupted or image-only, trying OCR fallback...")
                try:
                    ocr_text = self.extract_text_from_pdf_ocr(file_content)
                    if ocr_text and len(ocr_text.strip()) > 10:
                        print(f"[PDF-PARSER] OCR succeeded for corrupted PDF, extracted {len(ocr_text)} chars")
                        text = ocr_text
                    else:
                        raise ValueError("PDF file appears corrupted and OCR could not extract text. Please check the file.")
                except ValueError:
                    raise
                except Exception as ocr_error:
                    print(f"[PDF-PARSER] OCR also failed: {ocr_error}")
                    raise ValueError(f"PDF file is corrupted or damaged. Please check the file and re-upload.")
            else:
                # Unknown error - try OCR as last resort
                print(f"[PDF-PARSER] Unknown PDF error, trying OCR as fallback...")
                try:
                    ocr_text = self.extract_text_from_pdf_ocr(file_content)
                    if ocr_text and len(ocr_text.strip()) > 10:
                        text = ocr_text
                    else:
                        raise ValueError(f"Unable to read PDF file: {str(e)[:100]}")
                except ValueError:
                    raise
                except Exception:
                    raise ValueError(f"Unable to read PDF file: {str(e)[:100]}")

        # Check if we extracted any text - if not, try OCR
        if not text.strip():
            print("[PDF-PARSER] No text extracted from PDF, attempting OCR fallback...")
            text = self.extract_text_from_pdf_ocr(file_content)

        if not text.strip():
            # Provide a more helpful error message based on OCR availability
            if not OCR_SUPPORT:
                current_platform = platform.system().lower()
                if current_platform == 'windows':
                    install_hint = "Install Tesseract from https://github.com/UB-Mannheim/tesseract/wiki and Poppler via 'choco install poppler'"
                elif current_platform == 'darwin':
                    install_hint = "Install with: brew install tesseract poppler"
                else:
                    install_hint = "Install with: sudo apt-get install tesseract-ocr tesseract-ocr-eng poppler-utils"
                raise ValueError(f"PDF contains no extractable text and OCR is not available. This appears to be a scanned/image-based PDF. {install_hint}")
            else:
                raise ValueError("PDF contains no extractable text. The file may be image-only, corrupted, or the OCR could not recognize any text.")

        return text.strip()

    def extract_text_from_pdf_ocr(self, file_content: bytes) -> str:
        """
        Extract text from image-based PDF using OCR (Tesseract).
        Fallback when pdfplumber can't extract text.
        Works cross-platform (Windows, Linux/Ubuntu, macOS).
        """
        if not OCR_SUPPORT:
            print("[PDF-PARSER] OCR not available - missing system dependencies")
            print("[PDF-PARSER] Please install Tesseract and Poppler for your platform:")
            current_platform = platform.system().lower()
            if current_platform == 'windows':
                print("[PDF-PARSER]   Tesseract: https://github.com/UB-Mannheim/tesseract/wiki")
                print("[PDF-PARSER]   Poppler: choco install poppler")
            elif current_platform == 'darwin':
                print("[PDF-PARSER]   Run: brew install tesseract poppler")
            else:
                print("[PDF-PARSER]   Run: sudo apt-get install tesseract-ocr tesseract-ocr-eng poppler-utils")
            return ""

        text = ""
        try:
            # Convert PDF pages to images using platform-configured Poppler path
            print("[PDF-PARSER] Converting PDF to images for OCR...")

            # Use poppler_path on Windows if configured, otherwise let it use PATH
            if POPPLER_PATH:
                print(f"[PDF-PARSER] Using Poppler from: {POPPLER_PATH}")
                images = convert_from_bytes(file_content, dpi=300, poppler_path=POPPLER_PATH)
            else:
                images = convert_from_bytes(file_content, dpi=300)

            print(f"[PDF-PARSER] Converted {len(images)} page(s) to images")

            # Extract text from each image using OCR
            for i, image in enumerate(images):
                print(f"[PDF-PARSER] Processing page {i + 1}/{len(images)} with OCR...")
                try:
                    page_text = pytesseract.image_to_string(image, lang='eng')
                    if page_text:
                        text += page_text + "\n"
                except Exception as ocr_error:
                    print(f"[PDF-PARSER] OCR failed for page {i + 1}: {ocr_error}")
                    continue

            print(f"[PDF-PARSER] OCR extracted {len(text)} characters from {len(images)} page(s)")
        except Exception as e:
            error_msg = str(e).lower()
            print(f"[PDF-PARSER] OCR failed: {e}")

            # Provide helpful error messages
            if 'poppler' in error_msg or 'pdftoppm' in error_msg or 'pdfinfo' in error_msg:
                print("[PDF-PARSER] Poppler is not properly installed or not in PATH")
                current_platform = platform.system().lower()
                if current_platform == 'windows':
                    print("[PDF-PARSER] Install: choco install poppler  OR download from https://github.com/osborn/Poppler/releases")
                elif current_platform == 'darwin':
                    print("[PDF-PARSER] Install: brew install poppler")
                else:
                    print("[PDF-PARSER] Install: sudo apt-get install poppler-utils")
            elif 'tesseract' in error_msg:
                print("[PDF-PARSER] Tesseract is not properly installed or not in PATH")
                current_platform = platform.system().lower()
                if current_platform == 'windows':
                    print("[PDF-PARSER] Install from: https://github.com/UB-Mannheim/tesseract/wiki")
                elif current_platform == 'darwin':
                    print("[PDF-PARSER] Install: brew install tesseract")
                else:
                    print("[PDF-PARSER] Install: sudo apt-get install tesseract-ocr tesseract-ocr-eng")

        return text.strip()

    def extract_images_from_docx_ocr(self, file_content: bytes) -> str:
        """
        Extract text from embedded images in DOCX using OCR.
        DOCX files are ZIP archives containing images in word/media folder.
        """
        if not OCR_SUPPORT:
            print("[DOCX-OCR] OCR not available - cannot extract text from images")
            return ""

        text_parts = []
        try:
            import zipfile
            from io import BytesIO

            with zipfile.ZipFile(BytesIO(file_content), 'r') as docx_zip:
                # List all files in the archive
                file_list = docx_zip.namelist()
                image_files = [f for f in file_list if f.startswith('word/media/') and
                              any(f.lower().endswith(ext) for ext in ['.png', '.jpg', '.jpeg', '.gif', '.bmp', '.tiff'])]

                print(f"[DOCX-OCR] Found {len(image_files)} embedded images")

                for img_file in image_files:
                    try:
                        img_data = docx_zip.read(img_file)
                        image = Image.open(BytesIO(img_data))

                        # Convert to RGB if necessary (for RGBA or P mode images)
                        if image.mode in ('RGBA', 'P'):
                            image = image.convert('RGB')

                        print(f"[DOCX-OCR] Processing image: {img_file}")
                        img_text = pytesseract.image_to_string(image, lang='eng')

                        if img_text.strip():
                            text_parts.append(img_text.strip())
                            print(f"[DOCX-OCR] Extracted {len(img_text)} chars from {img_file}")
                    except Exception as e:
                        print(f"[DOCX-OCR] Failed to process {img_file}: {e}")
                        continue

        except Exception as e:
            print(f"[DOCX-OCR] Error extracting images: {e}")

        return "\n".join(text_parts)

    def extract_text_from_docx(self, file_content: bytes) -> str:
        """
        Extract text from DOCX file using python-docx.
        Also extracts text from embedded images using OCR.
        Based on location.py DOCX extraction.

        Raises:
            ValueError: If DOCX is corrupted or unreadable
        """
        if not DOCX_SUPPORT:
            raise ValueError("DOCX parsing library not available")

        text = ""
        header_text = ""
        try:
            doc = Document(BytesIO(file_content))

            # IMPORTANT: Extract from headers FIRST (name/contact info often here!)
            try:
                for section in doc.sections:
                    # Extract from header
                    if section.header:
                        for para in section.header.paragraphs:
                            if para.text.strip():
                                header_text += para.text.strip() + "\n"
                        # Also check tables in header
                        for table in section.header.tables:
                            for row in table.rows:
                                row_text = " | ".join(cell.text.strip() for cell in row.cells if cell.text.strip())
                                if row_text:
                                    header_text += row_text + "\n"
                    # Extract from footer (sometimes has contact info)
                    if section.footer:
                        for para in section.footer.paragraphs:
                            if para.text.strip():
                                header_text += para.text.strip() + "\n"
                if header_text:
                    print(f"[DOCX-PARSER] Extracted header/footer text: {header_text[:100]}...")
            except Exception as header_err:
                print(f"[DOCX-PARSER] Header extraction warning: {header_err}")

            # Extract text from text boxes/shapes (name often in text box!)
            try:
                from docx.oxml.ns import qn
                # Find all text boxes in the document
                for element in doc.element.iter():
                    # Check for text box content (w:txbxContent)
                    if element.tag.endswith('txbxContent'):
                        for child in element.iter():
                            if child.text and child.text.strip():
                                textbox_text = child.text.strip()
                                if textbox_text and textbox_text not in header_text:
                                    header_text += textbox_text + "\n"
                                    print(f"[DOCX-PARSER] Found text box content: {textbox_text[:50]}...")
            except Exception as textbox_err:
                print(f"[DOCX-PARSER] Text box extraction warning: {textbox_err}")

            # Extract from paragraphs
            for para in doc.paragraphs:
                if para.text.strip():
                    text += para.text.strip() + "\n"

            # Extract from tables
            for table in doc.tables:
                for row in table.rows:
                    row_text = " | ".join(cell.text.strip() for cell in row.cells if cell.text.strip())
                    if row_text:
                        text += row_text + "\n"

            # Prepend header text to the beginning (so name appears first!)
            if header_text:
                text = header_text + "\n" + text
                print(f"[DOCX-PARSER] Added {len(header_text)} chars from headers/textboxes")

        except Exception as e:
            error_msg = str(e).lower()
            print(f"[DOCX-PARSER] Error extracting DOCX: {e}")

            # Detect specific error types
            if any(keyword in error_msg for keyword in ['bad zipfile', 'zipfile', 'zip', 'corrupt']):
                raise ValueError("DOCX file is corrupted or damaged. DOCX files are ZIP archives - this one appears broken.")
            elif any(keyword in error_msg for keyword in ['not a zip', 'invalid']):
                raise ValueError("File is not a valid DOCX or has incorrect extension.")
            else:
                raise ValueError(f"Unable to read DOCX file: {str(e)[:100]}")

        # If we got little or no text, try to extract from embedded images
        if len(text.strip()) < 50:
            print(f"[DOCX-PARSER] Only {len(text.strip())} chars extracted, attempting OCR on embedded images...")
            ocr_text = self.extract_images_from_docx_ocr(file_content)
            if ocr_text:
                text = text + "\n" + ocr_text if text.strip() else ocr_text
                print(f"[DOCX-PARSER] OCR added {len(ocr_text)} chars from embedded images")

        # Check if we extracted any text
        if not text.strip():
            raise ValueError("DOCX contains no extractable text. The file may be empty or corrupted.")

        return text.strip()

    def extract_images_from_rtf_ocr(self, file_content: bytes) -> str:
        """
        Extract text from embedded images in RTF files using OCR.
        RTF files can contain embedded images in hex format within \\pict commands.
        """
        if not OCR_SUPPORT:
            print("[RTF-OCR] OCR not available - cannot extract text from images")
            return ""

        text_parts = []
        try:
            import re

            rtf_content = file_content.decode('utf-8', errors='ignore')

            # Find all picture data in RTF (hex encoded images after \pict)
            # RTF format: {\pict...  <hex data> }
            pict_pattern = r'\\pict[^}]*?([0-9a-fA-F\s]{100,})'
            matches = re.findall(pict_pattern, rtf_content)

            print(f"[RTF-OCR] Found {len(matches)} potential embedded images")

            image_count = 0
            for match in matches[:10]:  # Limit to 10 images
                try:
                    # Clean hex data (remove whitespace)
                    hex_data = re.sub(r'\s', '', match)

                    # Convert hex to bytes
                    if len(hex_data) > 200:  # Skip very small images
                        img_bytes = bytes.fromhex(hex_data)

                        # Try to open as image
                        image = Image.open(BytesIO(img_bytes))
                        if image.mode in ('RGBA', 'P'):
                            image = image.convert('RGB')

                        image_count += 1
                        print(f"[RTF-OCR] Processing embedded image {image_count}")

                        img_text = pytesseract.image_to_string(image, lang='eng')
                        if img_text.strip():
                            text_parts.append(img_text.strip())
                            print(f"[RTF-OCR] Extracted {len(img_text)} chars from image {image_count}")
                except Exception as e:
                    continue

            print(f"[RTF-OCR] Processed {image_count} images total")

        except Exception as e:
            print(f"[RTF-OCR] Error extracting images: {e}")

        return "\n".join(text_parts)

    def extract_images_from_doc_ocr(self, file_content: bytes) -> str:
        """
        Extract text from embedded images in DOC files using OCR.
        DOC files are OLE compound files that may contain embedded images.
        """
        if not OCR_SUPPORT:
            print("[DOC-OCR] OCR not available - cannot extract text from images")
            return ""

        text_parts = []
        try:
            import olefile

            ole = olefile.OleFileIO(file_content)
            image_count = 0

            # Look for image streams in OLE structure
            for stream_path in ole.listdir():
                stream_name = '/'.join(stream_path)
                try:
                    # Images are often in Data, Pictures, or ObjectPool streams
                    if any(x in stream_name.lower() for x in ['data', 'picture', 'object', 'image']):
                        data = ole.openstream(stream_path).read()

                        # Check for common image signatures
                        # PNG: 89 50 4E 47
                        # JPEG: FF D8 FF
                        # BMP: 42 4D
                        # GIF: 47 49 46 38
                        if (data[:4] == b'\x89PNG' or
                            data[:3] == b'\xff\xd8\xff' or
                            data[:2] == b'BM' or
                            data[:4] == b'GIF8'):

                            try:
                                image = Image.open(BytesIO(data))
                                if image.mode in ('RGBA', 'P'):
                                    image = image.convert('RGB')

                                image_count += 1
                                print(f"[DOC-OCR] Processing embedded image {image_count} from {stream_name}")

                                img_text = pytesseract.image_to_string(image, lang='eng')
                                if img_text.strip():
                                    text_parts.append(img_text.strip())
                                    print(f"[DOC-OCR] Extracted {len(img_text)} chars from image {image_count}")
                            except Exception as img_err:
                                print(f"[DOC-OCR] Failed to process image from {stream_name}: {img_err}")

                except Exception as e:
                    continue

            ole.close()

            # Also try to find images in the raw binary data
            if image_count == 0:
                print("[DOC-OCR] No images found in OLE streams, scanning binary data...")
                # Look for JPEG markers
                jpeg_start = 0
                while True:
                    pos = file_content.find(b'\xff\xd8\xff', jpeg_start)
                    if pos == -1:
                        break

                    # Find end of JPEG (FFD9)
                    end_pos = file_content.find(b'\xff\xd9', pos + 3)
                    if end_pos != -1:
                        img_data = file_content[pos:end_pos + 2]
                        if len(img_data) > 1000:  # Skip very small images (likely thumbnails)
                            try:
                                image = Image.open(BytesIO(img_data))
                                if image.mode in ('RGBA', 'P'):
                                    image = image.convert('RGB')

                                image_count += 1
                                print(f"[DOC-OCR] Found embedded JPEG {image_count} at offset {pos}")

                                img_text = pytesseract.image_to_string(image, lang='eng')
                                if img_text.strip():
                                    text_parts.append(img_text.strip())
                                    print(f"[DOC-OCR] Extracted {len(img_text)} chars from JPEG {image_count}")
                            except:
                                pass

                    jpeg_start = pos + 3
                    if image_count >= 10:  # Limit to 10 images
                        break

            print(f"[DOC-OCR] Processed {image_count} images total")

        except ImportError:
            print("[DOC-OCR] olefile not installed, skipping image extraction")
        except Exception as e:
            print(f"[DOC-OCR] Error extracting images: {e}")

        return "\n".join(text_parts)

    def extract_text_from_doc(self, file_content: bytes, filename: str) -> str:
        """
        Extract text from DOC file using the most reliable method:
        1. Convert DOC to DOCX using LibreOffice (best quality)
        2. Parse DOCX using python-docx (extracts headers, footers, paragraphs, tables)
        3. Fallback to antiword if conversion fails
        4. OCR for any embedded images
        """
        text = ""
        tmp_path = None
        docx_path = None

        try:
            # Save to temp file
            with tempfile.NamedTemporaryFile(delete=False, suffix='.doc') as tmp:
                tmp.write(file_content)
                tmp_path = tmp.name

            print(f"[DOC] Extracting text from: {filename}, temp path: {tmp_path}")

            # Method 1: Convert DOC to DOCX using LibreOffice (BEST APPROACH)
            # This preserves formatting and allows proper parsing with python-docx
            output_dir = tempfile.gettempdir()

            # Platform-specific LibreOffice paths
            current_platform = platform.system().lower()
            if current_platform == 'windows':
                libreoffice_paths = [
                    r'C:\Program Files\LibreOffice\program\soffice.exe',
                    r'C:\Program Files (x86)\LibreOffice\program\soffice.exe',
                    r'C:\Program Files\LibreOffice 7\program\soffice.exe',
                    r'C:\Program Files\LibreOffice 24\program\soffice.exe',
                    'soffice.exe',
                    'soffice',
                ]
            else:
                libreoffice_paths = [
                    '/usr/bin/soffice',
                    '/usr/bin/libreoffice',
                    '/Applications/LibreOffice.app/Contents/MacOS/soffice',
                    'soffice',
                    'libreoffice',
                ]

            docx_converted = False
            for lo_path in libreoffice_paths:
                try:
                    print(f"[DOC] Converting to DOCX using: {lo_path}")
                    result = subprocess.run(
                        [lo_path, '--headless', '--convert-to', 'docx',
                         '--outdir', output_dir, tmp_path],
                        capture_output=True,
                        timeout=60
                    )

                    if result.returncode == 0:
                        # Check for output file
                        base_name = os.path.basename(tmp_path)
                        docx_name = os.path.splitext(base_name)[0] + '.docx'
                        docx_path = os.path.join(output_dir, docx_name)

                        if os.path.exists(docx_path):
                            print(f"[DOC] Successfully converted to DOCX: {docx_path}")
                            # Read the DOCX file and parse it properly
                            with open(docx_path, 'rb') as f:
                                docx_content = f.read()
                            # Use DOCX parser which extracts headers, footers, paragraphs, tables
                            text = self.extract_text_from_docx(docx_content)
                            print(f"[DOC] DOCX parsing extracted {len(text)} chars")
                            docx_converted = True
                            break
                        else:
                            print(f"[DOC] LibreOffice ran but no DOCX output at {docx_path}")
                    else:
                        stderr = result.stderr.decode('utf-8', errors='ignore')
                        print(f"[DOC] LibreOffice DOCX conversion failed: {stderr[:200]}")

                except FileNotFoundError:
                    continue
                except Exception as e:
                    print(f"[DOC] LibreOffice error: {e}")
                    continue

            # Method 1.5: Windows-specific - Use Microsoft Word COM automation
            if not docx_converted and current_platform == 'windows':
                try:
                    import win32com.client
                    print("[DOC] Trying Microsoft Word COM automation on Windows...")
                    word = win32com.client.Dispatch("Word.Application")
                    word.Visible = False
                    try:
                        doc = word.Documents.Open(tmp_path, ReadOnly=True)
                        # Get all text including headers
                        full_text = ""

                        # Extract headers from all sections
                        for section in doc.Sections:
                            for header in section.Headers:
                                header_text = header.Range.Text.strip()
                                if header_text:
                                    full_text += header_text + "\n"
                                    print(f"[DOC] Word extracted header: {header_text[:50]}...")

                        # Extract main content
                        main_text = doc.Content.Text
                        if main_text:
                            full_text += main_text

                        # Extract footers
                        for section in doc.Sections:
                            for footer in section.Footers:
                                footer_text = footer.Range.Text.strip()
                                if footer_text:
                                    full_text += "\n" + footer_text

                        doc.Close(False)
                        if full_text.strip():
                            text = full_text.strip()
                            docx_converted = True
                            print(f"[DOC] Word COM extracted {len(text)} chars")
                    except Exception as word_err:
                        print(f"[DOC] Word document open error: {word_err}")
                    finally:
                        try:
                            word.Quit()
                        except:
                            pass
                except ImportError:
                    print("[DOC] win32com not installed - install with: pip install pywin32")
                except Exception as com_err:
                    print(f"[DOC] Word COM automation failed: {com_err}")

            # Method 2: Fallback to antiword if DOCX conversion failed or got little text
            if not docx_converted or len(text.strip()) < 50:
                try:
                    print("[DOC] Trying antiword as fallback...")
                    result = subprocess.run(
                        ['antiword', '-w', '0', tmp_path],
                        capture_output=True,
                        timeout=30
                    )
                    if result.returncode == 0:
                        antiword_text = result.stdout.decode('utf-8', errors='ignore')
                        print(f"[DOC] antiword extracted {len(antiword_text)} chars")
                        # Use antiword text if it's better than what we have
                        if len(antiword_text.strip()) > len(text.strip()):
                            text = antiword_text
                except Exception as e:
                    print(f"[DOC] antiword fallback failed: {e}")

            # Method 3: Try OLE file parsing ONLY if we have very little text
            # Skip this if DOCX conversion already got good content (prevents garbage overwrite)
            if len(text.strip()) < 100:
                try:
                    import olefile
                    print("[DOC] Trying OLE file parsing (low text extracted so far)")

                    ole = olefile.OleFileIO(file_content)

                    # Try to read WordDocument stream
                    if ole.exists('WordDocument'):
                        # For complex .doc files, the text is in various streams
                        # Try to get text from different possible locations
                        extracted_parts = []

                        # Check for text in different streams
                        for stream_path in ole.listdir():
                            stream_name = '/'.join(stream_path)
                            try:
                                if any(x in stream_name.lower() for x in ['word', 'text', 'content', 'data']):
                                    data = ole.openstream(stream_path).read()
                                    # Try to decode as text
                                    try:
                                        decoded = data.decode('utf-16-le', errors='ignore')
                                        # Filter printable characters
                                        clean = ''.join(c for c in decoded if c.isprintable() or c in '\n\t\r ')
                                        if len(clean) > 20:
                                            extracted_parts.append(clean)
                                    except:
                                        pass
                            except:
                                continue

                        if extracted_parts:
                            ole_text = '\n'.join(extracted_parts)
                            print(f"[DOC] OLE parsing extracted {len(ole_text)} chars")
                            # Only use OLE text if it's better than what we have AND not too large (garbage)
                            # If OLE text is > 100K chars, it's likely binary garbage
                            if len(ole_text.strip()) > len(text.strip()) and len(ole_text.strip()) < 100000:
                                text = ole_text
                                print(f"[DOC] Using OLE text (better quality)")
                            else:
                                print(f"[DOC] Skipping OLE text (current text is better or OLE is garbage)")

                    ole.close()

                except ImportError:
                    print("[DOC] olefile not installed, skipping OLE parsing")
                except Exception as e:
                    print(f"[DOC] OLE parsing error: {e}")
            else:
                print(f"[DOC] Skipping OLE parsing - already have {len(text.strip())} chars from DOCX conversion")

            # Method 4: Last resort - try to read as binary and extract text
            if len(text.strip()) < 10:
                try:
                    print("[DOC] Trying binary text extraction")
                    # Try UTF-16 LE (common in .doc files)
                    try:
                        decoded = file_content.decode('utf-16-le', errors='ignore')
                        # Filter to printable ASCII and common characters
                        binary_text = ''.join(c for c in decoded if c.isprintable() or c in '\n\t\r ')
                        binary_text = ' '.join(binary_text.split())  # Normalize whitespace
                        if len(binary_text) > 50 and len(binary_text) < 100000:  # Skip if garbage
                            text = binary_text
                            print(f"[DOC] Binary extraction got {len(text)} chars")
                    except:
                        pass
                except Exception as e:
                    print(f"[DOC] Binary extraction error: {e}")

        except Exception as e:
            print(f"[DOC] Error extracting text: {e}")
            import traceback
            traceback.print_exc()

        finally:
            # Cleanup temp files
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except:
                    pass
            if docx_path and os.path.exists(docx_path):
                try:
                    os.remove(docx_path)
                except:
                    pass

        # ALWAYS try OCR for DOC files to capture ALL content including images
        # This ensures we don't miss any content in image-based resumes
        print(f"[DOC] Text extracted so far: {len(text.strip())} chars - attempting OCR to capture all content...")
        ocr_text = self.extract_images_from_doc_ocr(file_content)
        if ocr_text:
            text = text + "\n" + ocr_text if text.strip() else ocr_text
            print(f"[DOC] OCR added {len(ocr_text)} chars from embedded images")

        total_chars = len(text.strip())
        print(f"[DOC] Total extracted content: {total_chars} chars")
        return text.strip()

    def _sanitize_text(self, text: str) -> str:
        """Remove null bytes and other invalid characters for PostgreSQL"""
        if not text:
            return ""
        # Remove null bytes (PostgreSQL doesn't allow \x00 in text fields)
        text = text.replace('\x00', '')
        # Remove other control characters except newline, tab, carriage return
        text = ''.join(c for c in text if c >= ' ' or c in '\n\t\r')
        return text

    def extract_text(self, file_content: bytes, filename: str) -> str:
        """
        Extract text from file based on extension.

        Raises:
            ValueError: If file is corrupted, unreadable, or contains no text
        """
        filename_lower = filename.lower()
        text = ""

        if filename_lower.endswith('.pdf'):
            text = self.extract_text_from_pdf(file_content)
        elif filename_lower.endswith('.docx'):
            text = self.extract_text_from_docx(file_content)
        elif filename_lower.endswith('.doc'):
            text = self.extract_text_from_doc(file_content, filename)
        elif filename_lower.endswith('.txt'):
            try:
                text = file_content.decode('utf-8', errors='ignore')
            except Exception as e:
                raise ValueError(f"Unable to read TXT file: {str(e)[:100]}")
        elif filename_lower.endswith('.rtf'):
            # RTF files - use striprtf library if available
            try:
                # Try multiple encodings
                rtf_content = None
                for encoding in ['utf-8', 'latin-1', 'cp1252', 'iso-8859-1']:
                    try:
                        rtf_content = file_content.decode(encoding)
                        break
                    except:
                        continue

                if not rtf_content:
                    rtf_content = file_content.decode('utf-8', errors='ignore')

                print(f"[RTF-PARSER] Raw RTF size: {len(rtf_content)} chars")

                if RTF_SUPPORT:
                    # Use striprtf for proper RTF parsing
                    text = rtf_to_text(rtf_content)
                    print(f"[RTF-PARSER] striprtf extracted: {len(text)} chars")
                else:
                    # Fallback: basic RTF control code removal
                    import re
                    text = re.sub(r'\\[a-z]+\d*\s?', '', rtf_content)
                    text = re.sub(r'[{}]', '', text)
                    print(f"[RTF-PARSER] Regex fallback extracted: {len(text)} chars")

                # If striprtf got very little, try regex fallback too
                if len(text.strip()) < 500 and RTF_SUPPORT:
                    import re
                    # Try alternative extraction
                    alt_text = re.sub(r'\\[a-z]+\d*\s?', '', rtf_content)
                    alt_text = re.sub(r'[{}\\]', '', alt_text)
                    alt_text = re.sub(r'\s+', ' ', alt_text).strip()
                    if len(alt_text) > len(text):
                        print(f"[RTF-PARSER] Regex fallback got more: {len(alt_text)} vs {len(text)} chars")
                        text = alt_text

                # RTF can contain embedded images - try to extract them
                if len(text.strip()) < 100:
                    print(f"[RTF-PARSER] Low text content ({len(text.strip())} chars), trying OCR...")
                    ocr_text = self.extract_images_from_rtf_ocr(file_content)
                    if ocr_text:
                        text = text + "\n" + ocr_text if text.strip() else ocr_text
                        print(f"[RTF-PARSER] OCR added {len(ocr_text)} chars")
            except Exception as e:
                raise ValueError(f"Unable to read RTF file: {str(e)[:100]}")
        else:
            raise ValueError(f"Unsupported file extension: {filename_lower}")

        # Sanitize to remove null bytes and invalid characters
        sanitized = self._sanitize_text(text)

        # Ultra lenient check - allow even minimal text (supports image-heavy resumes)
        # Changed from 10 to 1 character - let the AI validation handle quality
        if not sanitized or len(sanitized.strip()) < 1:
            raise ValueError("File contains no text content. The file may be completely empty or corrupted.")

        # Warning for very short content (but still allow it)
        if len(sanitized.strip()) < 10:
            print(f"[WARNING] Very short text content ({len(sanitized.strip())} chars) - may be image-heavy resume or parsing issue")

        return sanitized

    async def parse_resume_with_ai(self, text: str) -> ParsedResume:
        """
        Parse resume text using OpenAI.
        Based on location.py Validate_resume_content and resume_parsing_function.
        """
        if not self.client:
            print("[RESUME-PARSER] ERROR: OpenAI client not initialized. Check OPENAI_API_KEY in .env")
            return ParsedResume(is_valid_resume=False, rejection_reason="OpenAI API key not configured")

        if not text.strip():
            print("[RESUME-PARSER] ERROR: No text extracted from resume file")
            return ParsedResume(is_valid_resume=False, rejection_reason="No text could be extracted from the file")

        try:
            # Comprehensive parsing prompt with strict document classification
            system_prompt = """You are an expert resume parser and information extractor.

You will receive text extracted from a document file (PDF, DOC, DOCX).
The text may have formatting issues, noise, or special characters due to file conversion.

━━━━━━━━━━━━━━━━━━━━━━
CRITICAL EXTRACTION RULES - FOLLOW EXACTLY
━━━━━━━━━━━━━━━━━━━━━━
1. READ THE RESUME COMPLETELY from start to end before extracting.
2. IDENTIFY ALL DISTINCT SECTIONS present in the resume - do not skip any section.
3. FOR EACH SECTION:
   - Assign a meaningful section name based on its actual content
   - Extract ALL information EXACTLY as written - word for word
   - Preserve the original phrasing, don't paraphrase
4. DO NOT MERGE SECTIONS unless they clearly belong together.
   - Keep "Projects" separate from "Work Experience"
   - Keep "Awards" separate from "Certifications"
   - Keep "Volunteer Experience" separate from "Work Experience"
5. DO NOT INVENT OR INFER MISSING INFORMATION.
   - If a field is not in the resume, use null or empty array
   - Never assume or guess values like experience years, proficiency levels, etc.
   - Only extract what is explicitly written

━━━━━━━━━━━━━━━━━━━━━━
EXTRACT ALL CONTENT - EVERY SECTION
━━━━━━━━━━━━━━━━━━━━━━
You MUST extract ALL information from the resume completely. Extract EVERY section:

REQUIRED - Extract with FULL details:
- Professional Summary / Objective (COMPLETE text, no truncation)
- Work Experience (EVERY job with FULL description and ALL achievements)
- Education (ALL degrees with complete details)
- Skills (ALL technical AND soft skills mentioned)
- Certifications (ALL with issuer and dates)
- Languages (ALL with proficiency levels EXACTLY as written in resume, not assumed)

ALSO EXTRACT THESE IF PRESENT (as SEPARATE sections):
- Projects (ALL projects with name, description, technologies used, URLs)
- Publications (ALL papers, articles, books with full details)
- Awards & Honors (ALL awards with issuer and description)
- Hobbies & Interests (ALL mentioned)
- Volunteer Experience (ALL with details - keep separate from work experience)
- References (if listed)
- LinkedIn, GitHub, Portfolio URLs
- Any other sections in the resume (use additional_info for unlisted sections)

DO NOT summarize or truncate ANY content. Extract EXACTLY as written in the resume.
If a section exists in the resume, it MUST appear in your output.

━━━━━━━━━━━━━━━━━━━━━━
PRIMARY OBJECTIVE
━━━━━━━━━━━━━━━━━━━━━━
Determine if the document is a RESUME/CV - a document created by an individual
to present their professional background for employment.

IMPORTANT: Be LENIENT in classification. If the document contains resume-like
content (work history, skills, education, contact info), classify it as VALID
even if the formatting is imperfect or there's some noise in the text.

━━━━━━━━━━━━━━━━━━━━━━
VALID RESUME INDICATORS (ANY 3+ = VALID)
━━━━━━━━━━━━━━━━━━━━━━
• Person's name at top or beginning
• Contact information (email, phone, address)
• Work experience/employment history with job titles and companies
• Education section with degrees/institutions
• Skills or competencies list
• Professional summary or objective
• Dates associated with jobs or education

If the document has 3 or more of these indicators → is_valid_resume = true

━━━━━━━━━━━━━━━━━━━━━━
INVALID DOCUMENT TYPES (MUST REJECT - STRICT)
━━━━━━━━━━━━━━━━━━━━━━
Mark as INVALID if the document is ANY of these:
• Job descriptions or job postings (hiring notice, job requirements, "We are looking for", "Responsibilities:", "Requirements:")
• Job advertisements (company hiring, position available)
• Interview scorecards or assessment forms with ratings
• Performance reviews written BY an employer ABOUT an employee
• Invoices, receipts, or financial documents
• News articles or blog posts
• Legal contracts or agreements
• Random text with no career information
• Documents describing what a COMPANY wants, not what a CANDIDATE offers

JOB DESCRIPTION vs RESUME KEY DIFFERENCES:
❌ JOB DESCRIPTION indicators (REJECT):
  - "We are seeking/looking for..."
  - "Required qualifications/skills"
  - "Job responsibilities include..."
  - "About the company/role"
  - "Benefits we offer"
  - "How to apply"
  - Describes what employer WANTS from candidates

✅ RESUME indicators (ACCEPT):
  - First-person perspective ("I developed...", "My experience...")
  - Personal contact information of ONE individual
  - Work history showing what candidate HAS DONE
  - Personal achievements and contributions
  - Describes what candidate OFFERS to employers

━━━━━━━━━━━━━━━━━━━━━━
HANDLING MESSY TEXT
━━━━━━━━━━━━━━━━━━━━━━
Old .DOC files often extract with noise. Look past:
• Random symbols or formatting characters
• Garbled text mixed with readable content
• Missing line breaks or merged words
If you can identify resume content despite noise → is_valid_resume = true
BUT if it's a job description with noise → is_valid_resume = false

━━━━━━━━━━━━━━━━━━━━━━
IMAGE-BASED RESUMES (ACCEPT THESE)
━━━━━━━━━━━━━━━━━━━━━━
Resumes with images, photos, or graphics are VALID:
• Resume with candidate photo/headshot
• Resumes with logos, icons, or design elements
• Creative resumes with visual design
• Resumes with infographics or charts
• Scanned resumes (extracted via OCR)
Even if text extraction is partial → is_valid_resume = true if ANY resume content found

━━━━━━━━━━━━━━━━━━━━━━
DECISION RULE (STRICT)
━━━━━━━━━━━━━━━━━━━━━━
1. If document describes what COMPANY WANTS (job posting) → is_valid_resume = false
2. If document describes what CANDIDATE OFFERS (resume) → is_valid_resume = true
3. When uncertain → check for personal contact info of ONE person → if yes, is_valid_resume = true
4. Accept resumes with images, photos, or minimal text extraction
5. ALWAYS reject job descriptions, even if they mention skills/requirements

━━━━━━━━━━━━━━━━━━━━━━
OUTPUT RULES
━━━━━━━━━━━━━━━━━━━━━━
• Return ONLY valid JSON.
• Do NOT explain reasoning.
• Do NOT infer or hallucinate missing information.
• Use nulls or empty arrays where data is absent.

━━━━━━━━━━━━━━━━━━━━━━
OUTPUT SCHEMA - EXTRACT ALL SECTIONS
━━━━━━━━━━━━━━━━━━━━━━
Return JSON with ALL sections found in the resume:
{
  "candidate_name": "Full name of the PERSON (e.g., 'John Smith', 'Jerome Opon') - NOT their job title, NOT the company name. This is the human's actual name that appears at the top of the resume. Exclude credentials like MBA, PMP, CSM from the name field.",
  "email": "email@example.com",
  "phone": "+1234567890",
  "location": "City, Country",
  "linkedin": "linkedin.com/in/username",
  "github": "github.com/username",
  "portfolio": "portfolio-url.com",
  "current_title": "Current job title/position (e.g., 'Senior IT Project Manager', 'Software Engineer') - NOT the person's name",
  "current_company": "Current company",
  "previous_company": "Previous company",
  "professional_summary": "COMPLETE professional summary - ALL sentences, no truncation",
  "objective": "Career objective if separate from summary",
  "skills": ["ALL", "skills", "mentioned"],
  "technical_skills": ["ALL", "technical", "skills"],
  "soft_skills": ["ALL", "soft", "skills"],
  "total_experience_years": 5.0,
  "experience": [
    {
      "title": "Job Title",
      "company": "Company Name",
      "start_date": "Jan 2020",
      "end_date": "Present",
      "location": "City, Country",
      "description": "COMPLETE job description - ALL bullet points, ALL responsibilities",
      "achievements": ["Achievement 1 - FULL text", "Achievement 2 - FULL text", "ALL achievements listed"]
    }
  ],
  "education": [
    {
      "degree": "Degree Name",
      "institution": "University Name",
      "year": "2020",
      "field": "Field of Study",
      "gpa": "3.8",
      "honors": "Any honors or distinctions"
    }
  ],
  "projects": [
    {
      "name": "Project Name",
      "description": "FULL project description",
      "technologies": ["Tech1", "Tech2"],
      "url": "project-url.com",
      "duration": "Jan 2020 - Mar 2020"
    }
  ],
  "publications": [
    {
      "title": "Publication Title",
      "journal": "Journal/Conference Name",
      "date": "2020",
      "url": "publication-url",
      "description": "Brief description"
    }
  ],
  "awards": [
    {
      "name": "Award Name",
      "issuer": "Issuing Organization",
      "date": "2020",
      "description": "Award description"
    }
  ],
  "certifications": [
    {
      "name": "Certification Name",
      "issuer": "Issuing Organization",
      "date": "2023",
      "credential_id": "ID if available"
    }
  ],
  "languages": [
    {
      "name": "Language Name",
      "proficiency": "Proficiency level AS WRITTEN in resume"
    }
  ],
  "hobbies": ["Hobby 1", "Hobby 2", "Interest 1"],
  "volunteer_experience": [
    {
      "role": "Volunteer Role",
      "organization": "Organization Name",
      "duration": "Duration",
      "description": "Description"
    }
  ],
  "references": [
    {
      "name": "Reference Name",
      "title": "Title",
      "company": "Company",
      "contact": "Contact info"
    }
  ],
  "achievements": ["Standalone achievement 1", "Standalone achievement 2"],
  "additional_info": "Any other content not fitting above categories",
  "notice_period": "30 days",
  "is_valid_resume": true,
  "detected_document_type": "resume|job_description|scorecard|invoice|empty|other",
  "rejection_reason": "Specific reason if is_valid_resume is false"
}

CRITICAL RULES:
1. READ the resume COMPLETELY before extracting - don't skip any part
2. IDENTIFY ALL DISTINCT SECTIONS - each section in the resume must be captured
3. Extract EVERY section EXACTLY as written - word for word, no paraphrasing
4. DO NOT MERGE SECTIONS - keep Projects, Awards, Volunteer separate from other sections
5. DO NOT INVENT OR INFER - if data is missing, use null/empty, never guess
6. Languages: Extract proficiency EXACTLY as written, don't assume "Fluent" or "Native"
7. If a section exists in resume but not in schema, put it in additional_info
8. NAME vs TITLE DISTINCTION:
   - candidate_name = PERSON'S NAME (e.g., "Jerome Opon", "John Smith") - usually 2-3 words, a human name
   - current_title = JOB TITLE (e.g., "Senior IT Project Manager", "Software Engineer") - describes their role
   - If resume shows "Jerome Opon - Senior IT Project Manager", then candidate_name="Jerome Opon" and current_title="Senior IT Project Manager"
   - NEVER put job titles like "Manager", "Engineer", "Director" in candidate_name
9. STRICT VALIDATION WITH DOCUMENT TYPE DETECTION:
   - If JOB DESCRIPTION/POSTING → is_valid_resume = false, detected_document_type = "job_description", rejection_reason = "This appears to be a job posting or job description, not a personal resume"
   - If SCORECARD → is_valid_resume = false, detected_document_type = "scorecard", rejection_reason = "This appears to be an interview scorecard or assessment form"
   - If INVOICE/FINANCIAL → is_valid_resume = false, detected_document_type = "invoice", rejection_reason = "This appears to be an invoice or financial document"
   - If EMPTY/NO CONTENT → is_valid_resume = false, detected_document_type = "empty", rejection_reason = "This document is empty or contains no readable content"
   - If OTHER NON-RESUME → is_valid_resume = false, detected_document_type = "other", rejection_reason = "Describe what this document actually is (e.g., 'legal contract', 'news article')"
   - If RESUME → is_valid_resume = true, detected_document_type = "resume", rejection_reason = null
   - Key question: Does this describe what a COMPANY wants (reject) or what a CANDIDATE offers (accept)?"""

            # Send resume text with safety limit to avoid token overflow
            # GPT-4o-mini supports 128K tokens (~512K chars), but we limit to 300K to be safe
            # (accounts for system prompt and response tokens)
            MAX_CHARS = 300000
            if len(text) > MAX_CHARS:
                print(f"[RESUME-PARSER] WARNING: Text too large ({len(text)} chars), truncating to {MAX_CHARS} chars")
                text = text[:MAX_CHARS]
            print(f"[RESUME-PARSER] Sending resume text: {len(text)} chars")

            _start = time.time()
            response = await self.client.chat.completions.create(
                model="gpt-4o-mini",
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": f"Parse this resume:\n\n{text}"}
                ],
                response_format={"type": "json_object"},
                temperature=0.1
            )
            if self.tenant_id:
                import asyncio
                asyncio.create_task(track_openai_chat(self.tenant_id, AIModule.RESUME_PARSING, response, "gpt-4o-mini", int((time.time() - _start) * 1000), resource_id=self.resource_id))

            content = response.choices[0].message.content
            data = json.loads(content)

            # Debug: Log parsed data
            print(f"[RESUME-PARSER] AI Response Keys: {list(data.keys())}")
            print(f"[RESUME-PARSER] candidate_name: {data.get('candidate_name')}")
            print(f"[RESUME-PARSER] email: {data.get('email')}")
            print(f"[RESUME-PARSER] phone: {data.get('phone')}")
            print(f"[RESUME-PARSER] current_title: {data.get('current_title')}")
            print(f"[RESUME-PARSER] current_company: {data.get('current_company')}")
            print(f"[RESUME-PARSER] location: {data.get('location')}")
            print(f"[RESUME-PARSER] education: {data.get('education')}")
            print(f"[RESUME-PARSER] experience: {data.get('experience')}")

            # Extract current title and company from experience if not directly provided
            current_title = data.get('current_title')
            current_company = data.get('current_company')
            previous_company = data.get('previous_company')

            experience_list = data.get('experience') or []
            if experience_list and len(experience_list) > 0:
                first_exp = experience_list[0] if isinstance(experience_list[0], dict) else {}
                if not current_title:
                    current_title = first_exp.get('title') or first_exp.get('job_title') or first_exp.get('position')
                if not current_company:
                    current_company = first_exp.get('company') or first_exp.get('company_name') or first_exp.get('employer')
                if len(experience_list) > 1 and not previous_company:
                    second_exp = experience_list[1] if isinstance(experience_list[1], dict) else {}
                    previous_company = second_exp.get('company') or second_exp.get('company_name') or second_exp.get('employer')

            print(f"[RESUME-PARSER] Final current_title: {current_title}")
            print(f"[RESUME-PARSER] Final current_company: {current_company}")

            # Calculate experience from work history (more accurate than summary)
            experience_list = data.get('experience', [])
            calculated_exp = calculate_experience_years_from_history(experience_list)
            ai_extracted_exp = data.get('total_experience_years')

            # Prefer calculated experience from work history over AI-extracted from summary
            if calculated_exp is not None:
                final_experience = calculated_exp
                print(f"[RESUME-PARSER] Using CALCULATED experience: {final_experience} years (AI said: {ai_extracted_exp})")
            else:
                final_experience = ai_extracted_exp
                print(f"[RESUME-PARSER] Using AI-extracted experience: {final_experience} years (could not calculate from history)")

            return ParsedResume(
                candidate_name=data.get('candidate_name'),
                email=data.get('email'),
                phone=data.get('phone'),
                location=data.get('location'),
                current_title=current_title,
                current_company=current_company,
                previous_company=previous_company,
                professional_summary=data.get('professional_summary'),
                skills=data.get('skills', []),
                technical_skills=data.get('technical_skills', []),
                soft_skills=data.get('soft_skills', []),
                total_experience_years=final_experience,
                experience=data.get('experience', []),
                education=data.get('education', []),
                certifications=data.get('certifications', []),
                languages=data.get('languages', []),
                notice_period=data.get('notice_period'),
                # Additional sections - MUST be included!
                projects=data.get('projects', []),
                publications=data.get('publications', []),
                awards=data.get('awards', []),
                hobbies=data.get('hobbies', []),
                references=data.get('references', []),
                linkedin=data.get('linkedin'),
                github=data.get('github'),
                portfolio=data.get('portfolio'),
                objective=data.get('objective'),
                achievements=data.get('achievements', []),
                volunteer_experience=data.get('volunteer_experience', []),
                additional_info=data.get('additional_info'),
                is_valid_resume=data.get('is_valid_resume', False),
                detected_document_type=data.get('detected_document_type'),
                rejection_reason=data.get('rejection_reason')
            )

        except Exception as e:
            print(f"Error parsing resume with AI: {e}")
            return ParsedResume(
                is_valid_resume=False,
                detected_document_type='other',
                rejection_reason=f'Failed to parse document: {str(e)}'
            )

    async def parse_resume(self, file_content: bytes, filename: str) -> ParsedResume:
        """Main method to extract text and parse resume"""
        print(f"[RESUME-PARSER] Starting parse for: {filename}")
        print(f"[RESUME-PARSER] File size: {len(file_content)} bytes")

        # Extract text
        try:
            text = self.extract_text(file_content, filename)
            print(f"[RESUME-PARSER] Text extracted: {len(text) if text else 0} chars")
            if text:
                print(f"[RESUME-PARSER] Text preview: {text[:200]}...")
        except Exception as e:
            print(f"[RESUME-PARSER] ERROR during text extraction: {e}")
            return ParsedResume(is_valid_resume=False, rejection_reason=f"Text extraction failed: {str(e)}")

        if not text:
            print("[RESUME-PARSER] ERROR: No text extracted from file")
            return ParsedResume(is_valid_resume=False, rejection_reason="No text could be extracted from the file")

        # Parse with AI
        print("[RESUME-PARSER] Calling OpenAI for parsing...")
        parsed = await self.parse_resume_with_ai(text)
        print(f"[RESUME-PARSER] Parse complete. candidate_name: {parsed.candidate_name}, is_valid: {parsed.is_valid_resume}")

        return parsed

    def parse_resume_with_ai_sync(self, text: str) -> ParsedResume:
        """
        Synchronous version of parse_resume_with_ai for Celery tasks.
        """
        if not self.sync_client:
            print("[RESUME-PARSER-SYNC] ERROR: OpenAI client not initialized. Check OPENAI_API_KEY in .env")
            return ParsedResume(is_valid_resume=False, rejection_reason="OpenAI API key not configured")

        if not text.strip():
            print("[RESUME-PARSER-SYNC] ERROR: No text extracted from resume file")
            return ParsedResume(is_valid_resume=False, rejection_reason="No text could be extracted from the file")

        try:
            system_prompt = """You are an expert resume parser and information extractor.

You will receive text extracted from a document file (PDF, DOC, DOCX).
The text may have formatting issues, noise, or special characters due to file conversion.

━━━━━━━━━━━━━━━━━━━━━━
CRITICAL EXTRACTION RULES - FOLLOW EXACTLY
━━━━━━━━━━━━━━━━━━━━━━
1. READ THE RESUME COMPLETELY from start to end before extracting.
2. IDENTIFY ALL DISTINCT SECTIONS present in the resume - do not skip any section.
3. FOR EACH SECTION:
   - Assign a meaningful section name based on its actual content
   - Extract ALL information EXACTLY as written - word for word
   - Preserve the original phrasing, don't paraphrase
4. DO NOT MERGE SECTIONS unless they clearly belong together.
   - Keep "Projects" separate from "Work Experience"
   - Keep "Awards" separate from "Certifications"
   - Keep "Volunteer Experience" separate from "Work Experience"
5. DO NOT INVENT OR INFER MISSING INFORMATION.
   - If a field is not in the resume, use null or empty array
   - Never assume or guess values like experience years, proficiency levels, etc.
   - Only extract what is explicitly written

━━━━━━━━━━━━━━━━━━━━━━
EXTRACT ALL CONTENT - EVERY SECTION
━━━━━━━━━━━━━━━━━━━━━━
You MUST extract ALL information from the resume completely. Extract EVERY section:

REQUIRED - Extract with FULL details:
- Professional Summary / Objective (COMPLETE text, no truncation)
- Work Experience (EVERY job with FULL description and ALL achievements)
- Education (ALL degrees with complete details)
- Skills (ALL technical AND soft skills mentioned)
- Certifications (ALL with issuer and dates)
- Languages (ALL with proficiency levels EXACTLY as written in resume, not assumed)

ALSO EXTRACT THESE IF PRESENT (as SEPARATE sections):
- Projects (ALL projects with name, description, technologies used, URLs)
- Publications (ALL papers, articles, books with full details)
- Awards & Honors (ALL awards with issuer and description)
- Hobbies & Interests (ALL mentioned)
- Volunteer Experience (ALL with details - keep separate from work experience)
- References (if listed)
- LinkedIn, GitHub, Portfolio URLs
- Any other sections in the resume (use additional_info for unlisted sections)

DO NOT summarize or truncate ANY content. Extract EXACTLY as written in the resume.
If a section exists in the resume, it MUST appear in your output.

━━━━━━━━━━━━━━━━━━━━━━
PRIMARY OBJECTIVE
━━━━━━━━━━━━━━━━━━━━━━
Determine if the document is a RESUME/CV - a document created by an individual
to present their professional background for employment.

IMPORTANT: Be LENIENT in classification. If the document contains resume-like
content (work history, skills, education, contact info), classify it as VALID
even if the formatting is imperfect or there's some noise in the text.

━━━━━━━━━━━━━━━━━━━━━━
VALID RESUME INDICATORS (ANY 3+ = VALID)
━━━━━━━━━━━━━━━━━━━━━━
• Person's name at top or beginning
• Contact information (email, phone, address)
• Work experience/employment history with job titles and companies
• Education section with degrees/institutions
• Skills or competencies list
• Professional summary or objective
• Dates associated with jobs or education

If the document has 3 or more of these indicators → is_valid_resume = true

━━━━━━━━━━━━━━━━━━━━━━
INVALID DOCUMENT TYPES (MUST REJECT - STRICT)
━━━━━━━━━━━━━━━━━━━━━━
Mark as INVALID if the document is ANY of these:
• Job descriptions or job postings (hiring notice, job requirements, "We are looking for", "Responsibilities:", "Requirements:")
• Job advertisements (company hiring, position available)
• Interview scorecards or assessment forms with ratings
• Performance reviews written BY an employer ABOUT an employee
• Invoices, receipts, or financial documents
• News articles or blog posts
• Legal contracts or agreements
• Random text with no career information
• Documents describing what a COMPANY wants, not what a CANDIDATE offers

JOB DESCRIPTION vs RESUME KEY DIFFERENCES:
❌ JOB DESCRIPTION indicators (REJECT):
  - "We are seeking/looking for..."
  - "Required qualifications/skills"
  - "Job responsibilities include..."
  - "About the company/role"
  - "Benefits we offer"
  - "How to apply"
  - Describes what employer WANTS from candidates

✅ RESUME indicators (ACCEPT):
  - First-person perspective ("I developed...", "My experience...")
  - Personal contact information of ONE individual
  - Work history showing what candidate HAS DONE
  - Personal achievements and contributions
  - Describes what candidate OFFERS to employers

━━━━━━━━━━━━━━━━━━━━━━
HANDLING MESSY TEXT
━━━━━━━━━━━━━━━━━━━━━━
Old .DOC files often extract with noise. Look past:
• Random symbols or formatting characters
• Garbled text mixed with readable content
• Missing line breaks or merged words
If you can identify resume content despite noise → is_valid_resume = true
BUT if it's a job description with noise → is_valid_resume = false

━━━━━━━━━━━━━━━━━━━━━━
IMAGE-BASED RESUMES (ACCEPT THESE)
━━━━━━━━━━━━━━━━━━━━━━
Resumes with images, photos, or graphics are VALID:
• Resume with candidate photo/headshot
• Resumes with logos, icons, or design elements
• Creative resumes with visual design
• Resumes with infographics or charts
• Scanned resumes (extracted via OCR)
Even if text extraction is partial → is_valid_resume = true if ANY resume content found

━━━━━━━━━━━━━━━━━━━━━━
DECISION RULE (STRICT)
━━━━━━━━━━━━━━━━━━━━━━
1. If document describes what COMPANY WANTS (job posting) → is_valid_resume = false
2. If document describes what CANDIDATE OFFERS (resume) → is_valid_resume = true
3. When uncertain → check for personal contact info of ONE person → if yes, is_valid_resume = true
4. Accept resumes with images, photos, or minimal text extraction
5. ALWAYS reject job descriptions, even if they mention skills/requirements

━━━━━━━━━━━━━━━━━━━━━━
OUTPUT RULES
━━━━━━━━━━━━━━━━━━━━━━
• Return ONLY valid JSON.
• Do NOT explain reasoning.
• Do NOT infer or hallucinate missing information.
• Use nulls or empty arrays where data is absent.

━━━━━━━━━━━━━━━━━━━━━━
OUTPUT SCHEMA - EXTRACT ALL SECTIONS
━━━━━━━━━━━━━━━━━━━━━━
Return JSON with ALL sections found in the resume:
{
  "candidate_name": "Full name of the PERSON (e.g., 'John Smith', 'Jerome Opon') - NOT their job title, NOT the company name. This is the human's actual name that appears at the top of the resume. Exclude credentials like MBA, PMP, CSM from the name field.",
  "email": "email@example.com",
  "phone": "+1234567890",
  "location": "City, Country",
  "linkedin": "linkedin.com/in/username",
  "github": "github.com/username",
  "portfolio": "portfolio-url.com",
  "current_title": "Current job title/position (e.g., 'Senior IT Project Manager', 'Software Engineer') - NOT the person's name",
  "current_company": "Current company",
  "previous_company": "Previous company",
  "professional_summary": "COMPLETE professional summary - ALL sentences, no truncation",
  "objective": "Career objective if separate from summary",
  "skills": ["ALL", "skills", "mentioned"],
  "technical_skills": ["ALL", "technical", "skills"],
  "soft_skills": ["ALL", "soft", "skills"],
  "total_experience_years": 5.0,
  "experience": [
    {
      "title": "Job Title",
      "company": "Company Name",
      "start_date": "Jan 2020",
      "end_date": "Present",
      "location": "City, Country",
      "description": "COMPLETE job description - ALL bullet points, ALL responsibilities",
      "achievements": ["Achievement 1 - FULL text", "Achievement 2 - FULL text", "ALL achievements listed"]
    }
  ],
  "education": [
    {
      "degree": "Degree Name",
      "institution": "University Name",
      "year": "2020",
      "field": "Field of Study",
      "gpa": "3.8",
      "honors": "Any honors or distinctions"
    }
  ],
  "projects": [
    {
      "name": "Project Name",
      "description": "FULL project description",
      "technologies": ["Tech1", "Tech2"],
      "url": "project-url.com",
      "duration": "Jan 2020 - Mar 2020"
    }
  ],
  "publications": [
    {
      "title": "Publication Title",
      "journal": "Journal/Conference Name",
      "date": "2020",
      "url": "publication-url",
      "description": "Brief description"
    }
  ],
  "awards": [
    {
      "name": "Award Name",
      "issuer": "Issuing Organization",
      "date": "2020",
      "description": "Award description"
    }
  ],
  "certifications": [
    {
      "name": "Certification Name",
      "issuer": "Issuing Organization",
      "date": "2023",
      "credential_id": "ID if available"
    }
  ],
  "languages": [
    {
      "name": "Language Name",
      "proficiency": "Proficiency level AS WRITTEN in resume"
    }
  ],
  "hobbies": ["Hobby 1", "Hobby 2", "Interest 1"],
  "volunteer_experience": [
    {
      "role": "Volunteer Role",
      "organization": "Organization Name",
      "duration": "Duration",
      "description": "Description"
    }
  ],
  "references": [
    {
      "name": "Reference Name",
      "title": "Title",
      "company": "Company",
      "contact": "Contact info"
    }
  ],
  "achievements": ["Standalone achievement 1", "Standalone achievement 2"],
  "additional_info": "Any other content not fitting above categories",
  "notice_period": "30 days",
  "is_valid_resume": true,
  "detected_document_type": "resume|job_description|scorecard|invoice|empty|other",
  "rejection_reason": "Specific reason if is_valid_resume is false"
}

CRITICAL RULES:
1. READ the resume COMPLETELY before extracting - don't skip any part
2. IDENTIFY ALL DISTINCT SECTIONS - each section in the resume must be captured
3. Extract EVERY section EXACTLY as written - word for word, no paraphrasing
4. DO NOT MERGE SECTIONS - keep Projects, Awards, Volunteer separate from other sections
5. DO NOT INVENT OR INFER - if data is missing, use null/empty, never guess
6. Languages: Extract proficiency EXACTLY as written, don't assume "Fluent" or "Native"
7. If a section exists in resume but not in schema, put it in additional_info
8. NAME vs TITLE DISTINCTION:
   - candidate_name = PERSON'S NAME (e.g., "Jerome Opon", "John Smith") - usually 2-3 words, a human name
   - current_title = JOB TITLE (e.g., "Senior IT Project Manager", "Software Engineer") - describes their role
   - If resume shows "Jerome Opon - Senior IT Project Manager", then candidate_name="Jerome Opon" and current_title="Senior IT Project Manager"
   - NEVER put job titles like "Manager", "Engineer", "Director" in candidate_name
9. STRICT VALIDATION WITH DOCUMENT TYPE DETECTION:
   - If JOB DESCRIPTION/POSTING → is_valid_resume = false, detected_document_type = "job_description", rejection_reason = "This appears to be a job posting or job description, not a personal resume"
   - If SCORECARD → is_valid_resume = false, detected_document_type = "scorecard", rejection_reason = "This appears to be an interview scorecard or assessment form"
   - If INVOICE/FINANCIAL → is_valid_resume = false, detected_document_type = "invoice", rejection_reason = "This appears to be an invoice or financial document"
   - If EMPTY/NO CONTENT → is_valid_resume = false, detected_document_type = "empty", rejection_reason = "This document is empty or contains no readable content"
   - If OTHER NON-RESUME → is_valid_resume = false, detected_document_type = "other", rejection_reason = "Describe what this document actually is (e.g., 'legal contract', 'news article')"
   - If RESUME → is_valid_resume = true, detected_document_type = "resume", rejection_reason = null
   - Key question: Does this describe what a COMPANY wants (reject) or what a CANDIDATE offers (accept)?"""

            # Send resume text with safety limit to avoid token overflow
            # GPT-4o-mini supports 128K tokens (~512K chars), but we limit to 300K to be safe
            # (accounts for system prompt and response tokens)
            MAX_CHARS = 300000
            if len(text) > MAX_CHARS:
                print(f"[RESUME-PARSER-SYNC] WARNING: Text too large ({len(text)} chars), truncating to {MAX_CHARS} chars")
                text = text[:MAX_CHARS]
            print(f"[RESUME-PARSER-SYNC] Sending resume text: {len(text)} chars")

            _start = time.time()
            response = self.sync_client.chat.completions.create(
                model="gpt-4o-mini",
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": f"Parse this resume:\n\n{text}"}
                ],
                response_format={"type": "json_object"},
                temperature=0.1
            )
            if self.tenant_id:
                track_openai_chat_sync(self.tenant_id, AIModule.RESUME_PARSING, response, "gpt-4o-mini", int((time.time() - _start) * 1000), resource_id=self.resource_id)

            content = response.choices[0].message.content
            data = json.loads(content)

            # Extract current title and company from experience if not directly provided
            current_title = data.get('current_title')
            current_company = data.get('current_company')
            previous_company = data.get('previous_company')

            experience_list = data.get('experience') or []
            if experience_list and len(experience_list) > 0:
                first_exp = experience_list[0] if isinstance(experience_list[0], dict) else {}
                if not current_title:
                    current_title = first_exp.get('title') or first_exp.get('job_title') or first_exp.get('position')
                if not current_company:
                    current_company = first_exp.get('company') or first_exp.get('company_name') or first_exp.get('employer')
                if len(experience_list) > 1 and not previous_company:
                    second_exp = experience_list[1] if isinstance(experience_list[1], dict) else {}
                    previous_company = second_exp.get('company') or second_exp.get('company_name') or second_exp.get('employer')

            # Calculate experience from work history (more accurate than summary)
            calculated_exp = calculate_experience_years_from_history(experience_list)
            ai_extracted_exp = data.get('total_experience_years')

            # Prefer calculated experience from work history over AI-extracted from summary
            if calculated_exp is not None:
                final_experience = calculated_exp
                print(f"[RESUME-PARSER-SYNC] Using CALCULATED experience: {final_experience} years (AI said: {ai_extracted_exp})")
            else:
                final_experience = ai_extracted_exp
                print(f"[RESUME-PARSER-SYNC] Using AI-extracted experience: {final_experience} years")

            return ParsedResume(
                candidate_name=data.get('candidate_name'),
                email=data.get('email'),
                phone=data.get('phone'),
                location=data.get('location'),
                current_title=current_title,
                current_company=current_company,
                previous_company=previous_company,
                professional_summary=data.get('professional_summary'),
                skills=data.get('skills', []),
                technical_skills=data.get('technical_skills', []),
                soft_skills=data.get('soft_skills', []),
                total_experience_years=final_experience,
                experience=data.get('experience', []),
                education=data.get('education', []),
                certifications=data.get('certifications', []),
                languages=data.get('languages', []),
                notice_period=data.get('notice_period'),
                # Additional sections - MUST be included!
                projects=data.get('projects', []),
                publications=data.get('publications', []),
                awards=data.get('awards', []),
                hobbies=data.get('hobbies', []),
                references=data.get('references', []),
                linkedin=data.get('linkedin'),
                github=data.get('github'),
                portfolio=data.get('portfolio'),
                objective=data.get('objective'),
                achievements=data.get('achievements', []),
                volunteer_experience=data.get('volunteer_experience', []),
                additional_info=data.get('additional_info'),
                is_valid_resume=data.get('is_valid_resume', False),
                detected_document_type=data.get('detected_document_type'),
                rejection_reason=data.get('rejection_reason')
            )

        except Exception as e:
            print(f"Error parsing resume with AI (sync): {e}")
            return ParsedResume(
                is_valid_resume=False,
                detected_document_type='other',
                rejection_reason=f'Failed to parse document: {str(e)}'
            )

    def parse_resume_sync(self, file_content: bytes, filename: str) -> ParsedResume:
        """Synchronous version for Celery tasks"""
        text = self.extract_text(file_content, filename)

        if not text:
            return ParsedResume(is_valid_resume=False)

        return self.parse_resume_with_ai_sync(text)

    async def validate_resume_quick(self, file_content: bytes, filename: str) -> Dict[str, Any]:
        """
        Quick validation to check if file is a valid resume.
        Based on location.py Validate_resume_content (IntialDetailsFetch).
        """
        text = self.extract_text(file_content, filename)

        if not text or not self.client:
            return {
                "is_valid": False,
                "candidate_name": None,
                "candidate_email": None,
                "candidate_phone": None
            }

        try:
            _start = time.time()
            response = await self.client.chat.completions.create(
                model="gpt-4o-mini",
                messages=[
                    {
                        "role": "system",
                        "content": "You are an expert at identifying resumes. Extract basic info and determine if this is a valid resume."
                    },
                    {
                        "role": "user",
                        "content": f"Is this a valid resume? Extract name, email, phone if present:\n\n{text[:4000]}"
                    }
                ],
                response_format={"type": "json_object"},
                temperature=0.1
            )
            if self.tenant_id:
                import asyncio
                asyncio.create_task(track_openai_chat(self.tenant_id, AIModule.RESUME_PARSING, response, "gpt-4o-mini", int((time.time() - _start) * 1000), resource_id=self.resource_id))

            data = json.loads(response.choices[0].message.content)
            return {
                "is_valid": data.get('is_valid_resume', data.get('resume_valid_or_invalid', False)),
                "candidate_name": data.get('candidate_name'),
                "candidate_email": data.get('candidate_email') or data.get('email'),
                "candidate_phone": data.get('candidate_phone') or data.get('phone')
            }

        except Exception as e:
            print(f"Error validating resume: {e}")
            return {
                "is_valid": False,
                "candidate_name": None,
                "candidate_email": None,
                "candidate_phone": None
            }


# Singleton instance
resume_parser = None


def get_resume_parser() -> ResumeParserService:
    global resume_parser
    if resume_parser is None:
        resume_parser = ResumeParserService()
    return resume_parser
