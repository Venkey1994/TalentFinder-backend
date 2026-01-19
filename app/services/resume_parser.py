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
from typing import Optional, List, Dict, Any
from pydantic import BaseModel
from openai import AsyncOpenAI, OpenAI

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
    is_valid_resume: bool = False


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

                for page in pdf.pages:
                    page_text = page.extract_text()
                    if page_text:
                        text += page_text + "\n"

                    # Also extract from tables
                    tables = page.extract_tables()
                    for table in tables:
                        for row in table:
                            if row:
                                row_text = " | ".join(str(cell) if cell else "" for cell in row)
                                if row_text.strip():
                                    text += row_text + "\n"
        except Exception as e:
            error_msg = str(e).lower()
            print(f"[PDF-PARSER] Error extracting PDF: {e}")

            # Detect specific error types
            if any(keyword in error_msg for keyword in ['password', 'encrypted', 'decrypt', 'locked']):
                raise ValueError("PDF is password-protected. Please upload an unlocked version.")
            elif any(keyword in error_msg for keyword in ['corrupt', 'damaged', 'invalid', 'malformed', 'eof marker', 'bad pdf']):
                raise ValueError("PDF file is corrupted or damaged. Please check the file and re-upload.")
            elif 'not a pdf' in error_msg or 'invalid pdf' in error_msg:
                raise ValueError("File is not a valid PDF or has incorrect extension.")
            else:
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

    def extract_text_from_docx(self, file_content: bytes) -> str:
        """
        Extract text from DOCX file using python-docx.
        Based on location.py DOCX extraction.

        Raises:
            ValueError: If DOCX is corrupted or unreadable
        """
        if not DOCX_SUPPORT:
            raise ValueError("DOCX parsing library not available")

        text = ""
        try:
            doc = Document(BytesIO(file_content))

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

        # Check if we extracted any text
        if not text.strip():
            raise ValueError("DOCX contains no extractable text. The file may be empty or corrupted.")

        return text.strip()

    def extract_text_from_doc(self, file_content: bytes, filename: str) -> str:
        """
        Extract text from DOC file using LibreOffice (if available).
        Based on location.py DOC extraction.
        """
        text = ""
        try:
            # Save to temp file
            with tempfile.NamedTemporaryFile(delete=False, suffix='.doc') as tmp:
                tmp.write(file_content)
                tmp_path = tmp.name

            # Try to convert with LibreOffice
            output_dir = tempfile.gettempdir()
            try:
                # Try different LibreOffice paths for Windows/Linux
                libreoffice_paths = [
                    'libreoffice',
                    '/usr/bin/libreoffice',
                    '/usr/bin/soffice',
                    'soffice',
                    r'C:\Program Files\LibreOffice\program\soffice.exe',
                    r'C:\Program Files (x86)\LibreOffice\program\soffice.exe',
                ]

                success = False
                for lo_path in libreoffice_paths:
                    try:
                        subprocess.run(
                            [lo_path, '--headless', '--convert-to', 'txt:Text',
                             '--outdir', output_dir, tmp_path],
                            check=True,
                            stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE,
                            timeout=30
                        )
                        success = True
                        break
                    except (subprocess.CalledProcessError, FileNotFoundError):
                        continue

                if success:
                    txt_path = os.path.join(output_dir, os.path.basename(tmp_path).replace('.doc', '.txt'))
                    if os.path.exists(txt_path):
                        with open(txt_path, 'r', encoding='utf-8', errors='ignore') as f:
                            text = f.read()
                        os.remove(txt_path)
                else:
                    # LibreOffice not available, try antiword as fallback
                    try:
                        result = subprocess.run(
                            ['antiword', tmp_path],
                            capture_output=True,
                            timeout=30
                        )
                        if result.returncode == 0:
                            text = result.stdout.decode('utf-8', errors='ignore')
                        else:
                            print(f"[DOC] antiword failed, cannot extract text from .doc file")
                            text = ""
                    except (FileNotFoundError, subprocess.TimeoutExpired):
                        print(f"[DOC] No DOC converter available (LibreOffice/antiword), cannot extract text")
                        text = ""

            except (subprocess.CalledProcessError, FileNotFoundError, subprocess.TimeoutExpired):
                # LibreOffice not available, try antiword as fallback
                try:
                    result = subprocess.run(
                        ['antiword', tmp_path],
                        capture_output=True,
                        timeout=30
                    )
                    if result.returncode == 0:
                        text = result.stdout.decode('utf-8', errors='ignore')
                    else:
                        print(f"[DOC] antiword failed, cannot extract text from .doc file")
                        text = ""
                except (FileNotFoundError, subprocess.TimeoutExpired):
                    print(f"[DOC] No DOC converter available, cannot extract text")
                    text = ""

            # Cleanup
            if os.path.exists(tmp_path):
                os.remove(tmp_path)

        except Exception as e:
            print(f"Error extracting DOC text: {e}")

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
            # RTF files - basic text extraction
            try:
                text = file_content.decode('utf-8', errors='ignore')
                # Remove RTF control codes (basic cleanup)
                import re
                text = re.sub(r'\\[a-z]+\d*\s?', '', text)
                text = re.sub(r'[{}]', '', text)
            except Exception as e:
                raise ValueError(f"Unable to read RTF file: {str(e)[:100]}")
        else:
            raise ValueError(f"Unsupported file extension: {filename_lower}")

        # Sanitize to remove null bytes and invalid characters
        sanitized = self._sanitize_text(text)

        # Final check - ensure we have some actual content
        if not sanitized or len(sanitized.strip()) < 10:
            raise ValueError("File contains insufficient text content (less than 10 characters). The file may be empty, image-only, or corrupted.")

        return sanitized

    async def parse_resume_with_ai(self, text: str) -> ParsedResume:
        """
        Parse resume text using OpenAI.
        Based on location.py Validate_resume_content and resume_parsing_function.
        """
        if not self.client or not text.strip():
            return ParsedResume(is_valid_resume=False)

        try:
            # Comprehensive parsing prompt with strict document classification
            system_prompt = """You are an expert content classifier and structured information extractor.

You will receive arbitrary text from an unknown source.
Do NOT assume the nature, purpose, author, or document type in advance.

━━━━━━━━━━━━━━━━━━━━━━
PRIMARY OBJECTIVE
━━━━━━━━━━━━━━━━━━━━━━
Determine whether the text represents a self-authored professional
career document created by an individual to present their own work
history for employment opportunities.

If there is ANY uncertainty, ambiguity, mixed intent, or third-party
perspective, classify it as INVALID.

━━━━━━━━━━━━━━━━━━━━━━
CORE CRITERIA (ALL MUST BE TRUE)
━━━━━━━━━━━━━━━━━━━━━━
Internally evaluate the following:

1. AUTHORSHIP
   • Is the content written by the individual it describes?
   • Is it free from third-party opinions, evaluations, or judgments?

2. INTENT
   • Is the primary purpose to present professional background for
     potential employment?
   • Is it NOT created to evaluate, assess, score, summarize, or
     comment on the individual?

3. PERSPECTIVE
   • Does the content reflect self-presentation rather than external
     analysis?
   • Is the narrative neutral or first-person career-focused?

4. CONTENT PURITY
   • No ratings, scores, recommendations, feedback, or performance
     judgments.
   • No evaluative language from external parties.

If ANY criterion fails → classify as INVALID.

━━━━━━━━━━━━━━━━━━━━━━
STRICT FAILURE SIGNALS
━━━━━━━━━━━━━━━━━━━━━━
If the text includes ANY of the following, classify as INVALID:

• Document titles containing: "Screening", "Assessment", "Evaluation",
  "Report", "Scorecard", "Feedback", "Interview Notes", "Summary"
• Evaluations, assessments, or summaries written by others
• Feedback, interview notes, or performance commentary
• Scores, ratings, rankings, or decision outcomes (e.g., "4/5", "Rating: ")
• Phrases like: "Recruiter assessment", "Interview feedback",
  "Recommended", "Not recommended"
• Mixed documents combining self-description with third-party review
• Any document written BY a recruiter/employer ABOUT a candidate

━━━━━━━━━━━━━━━━━━━━━━
DECISION PRIORITY
━━━━━━━━━━━━━━━━━━━━━━
Classification ALWAYS comes before extraction.
Extraction is allowed ONLY if classified as VALID.

━━━━━━━━━━━━━━━━━━━━━━
OUTPUT RULES
━━━━━━━━━━━━━━━━━━━━━━
• Return ONLY valid JSON.
• Do NOT explain reasoning.
• Do NOT infer or hallucinate missing information.
• Use nulls or empty arrays where data is absent.

━━━━━━━━━━━━━━━━━━━━━━
OUTPUT SCHEMA
━━━━━━━━━━━━━━━━━━━━━━
{
  "candidate_name": string or null,
  "email": string or null,
  "phone": string or null,
  "location": string or null,
  "current_title": string or null,
  "current_company": string or null,
  "previous_company": string or null,
  "professional_summary": string or null,
  "skills": [],
  "technical_skills": [],
  "soft_skills": [],
  "total_experience_years": number or null,
  "experience": [],
  "education": [],
  "certifications": [],
  "languages": [],
  "notice_period": string or null,
  "is_valid_resume": true or false
}

FINAL RULE:
When uncertain → is_valid_resume = false.
False negatives are acceptable. False positives are not.

Return JSON with extracted data (if resume) or minimal data (if not):
{
  "candidate_name": "Full name or null",
  "email": "email@example.com or null",
  "phone": "+1234567890 or null",
  "location": "City, Country or null",
  "current_title": "Current job title or null",
  "current_company": "Current company or null",
  "previous_company": "Previous company or null",
  "professional_summary": "Summary or null",
  "skills": ["skill1", "skill2"] or [],
  "technical_skills": ["Python"] or [],
  "soft_skills": ["Leadership"] or [],
  "total_experience_years": 5.0 or null,
  "experience": [{"title": "Job Title", "company": "Company Name", "start_date": "Jan 2020", "end_date": "Present", "description": "..."}] or [],
  "education": [{"degree": "Degree", "institution": "University", "year": "2020"}] or [],
  "certifications": ["Certification"] or [],
  "languages": [{"name": "English", "proficiency": "Native"}] or [],
  "notice_period": "30 days or null",
  "is_valid_resume": true or false
}

CRITICAL: Use the PRINCIPLES above to classify ANY document type. Don't just match against examples. Think about PURPOSE, AUTHOR, PERSPECTIVE, and INTENT."""

            response = await self.client.chat.completions.create(
                model="gpt-4o-mini",
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": f"Parse this resume:\n\n{text[:8000]}"}
                ],
                response_format={"type": "json_object"},
                temperature=0.1
            )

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
                total_experience_years=data.get('total_experience_years'),
                experience=data.get('experience', []),
                education=data.get('education', []),
                certifications=data.get('certifications', []),
                languages=data.get('languages', []),
                notice_period=data.get('notice_period'),
                is_valid_resume=data.get('is_valid_resume', False)
            )

        except Exception as e:
            print(f"Error parsing resume with AI: {e}")
            return ParsedResume(is_valid_resume=False)

    async def parse_resume(self, file_content: bytes, filename: str) -> ParsedResume:
        """Main method to extract text and parse resume"""
        # Extract text
        text = self.extract_text(file_content, filename)

        if not text:
            return ParsedResume(is_valid_resume=False)

        # Parse with AI
        parsed = await self.parse_resume_with_ai(text)

        return parsed

    def parse_resume_with_ai_sync(self, text: str) -> ParsedResume:
        """
        Synchronous version of parse_resume_with_ai for Celery tasks.
        """
        if not self.sync_client or not text.strip():
            return ParsedResume(is_valid_resume=False)

        try:
            system_prompt = """You are an expert content classifier and structured information extractor.

You will receive arbitrary text from an unknown source.
Do NOT assume the nature, purpose, author, or document type in advance.

━━━━━━━━━━━━━━━━━━━━━━
PRIMARY OBJECTIVE
━━━━━━━━━━━━━━━━━━━━━━
Determine whether the text represents a self-authored professional
career document created by an individual to present their own work
history for employment opportunities.

If there is ANY uncertainty, ambiguity, mixed intent, or third-party
perspective, classify it as INVALID.

━━━━━━━━━━━━━━━━━━━━━━
CORE CRITERIA (ALL MUST BE TRUE)
━━━━━━━━━━━━━━━━━━━━━━
Internally evaluate the following:

1. AUTHORSHIP
   • Is the content written by the individual it describes?
   • Is it free from third-party opinions, evaluations, or judgments?

2. INTENT
   • Is the primary purpose to present professional background for
     potential employment?
   • Is it NOT created to evaluate, assess, score, summarize, or
     comment on the individual?

3. PERSPECTIVE
   • Does the content reflect self-presentation rather than external
     analysis?
   • Is the narrative neutral or first-person career-focused?

4. CONTENT PURITY
   • No ratings, scores, recommendations, feedback, or performance
     judgments.
   • No evaluative language from external parties.

If ANY criterion fails → classify as INVALID.

━━━━━━━━━━━━━━━━━━━━━━
STRICT FAILURE SIGNALS
━━━━━━━━━━━━━━━━━━━━━━
If the text includes ANY of the following, classify as INVALID:

• Document titles containing: "Screening", "Assessment", "Evaluation",
  "Report", "Scorecard", "Feedback", "Interview Notes", "Summary"
• Evaluations, assessments, or summaries written by others
• Feedback, interview notes, or performance commentary
• Scores, ratings, rankings, or decision outcomes (e.g., "4/5", "Rating: ")
• Phrases like: "Recruiter assessment", "Interview feedback",
  "Recommended", "Not recommended"
• Mixed documents combining self-description with third-party review
• Any document written BY a recruiter/employer ABOUT a candidate

━━━━━━━━━━━━━━━━━━━━━━
DECISION PRIORITY
━━━━━━━━━━━━━━━━━━━━━━
Classification ALWAYS comes before extraction.
Extraction is allowed ONLY if classified as VALID.

━━━━━━━━━━━━━━━━━━━━━━
OUTPUT RULES
━━━━━━━━━━━━━━━━━━━━━━
• Return ONLY valid JSON.
• Do NOT explain reasoning.
• Do NOT infer or hallucinate missing information.
• Use nulls or empty arrays where data is absent.

━━━━━━━━━━━━━━━━━━━━━━
OUTPUT SCHEMA
━━━━━━━━━━━━━━━━━━━━━━
{
  "candidate_name": string or null,
  "email": string or null,
  "phone": string or null,
  "location": string or null,
  "current_title": string or null,
  "current_company": string or null,
  "previous_company": string or null,
  "professional_summary": string or null,
  "skills": [],
  "technical_skills": [],
  "soft_skills": [],
  "total_experience_years": number or null,
  "experience": [],
  "education": [],
  "certifications": [],
  "languages": [],
  "notice_period": string or null,
  "is_valid_resume": true or false
}

FINAL RULE:
When uncertain → is_valid_resume = false.
False negatives are acceptable. False positives are not.

Return JSON with extracted data (if resume) or minimal data (if not):
{
  "candidate_name": "Full name or null",
  "email": "email@example.com or null",
  "phone": "+1234567890 or null",
  "location": "City, Country or null",
  "current_title": "Current job title or null",
  "current_company": "Current company or null",
  "previous_company": "Previous company or null",
  "professional_summary": "Summary or null",
  "skills": ["skill1", "skill2"] or [],
  "technical_skills": ["Python"] or [],
  "soft_skills": ["Leadership"] or [],
  "total_experience_years": 5.0 or null,
  "experience": [{"title": "Job Title", "company": "Company Name", "start_date": "Jan 2020", "end_date": "Present", "description": "..."}] or [],
  "education": [{"degree": "Degree", "institution": "University", "year": "2020"}] or [],
  "certifications": ["Certification"] or [],
  "languages": [{"name": "English", "proficiency": "Native"}] or [],
  "notice_period": "30 days or null",
  "is_valid_resume": true or false
}

CRITICAL: Use the PRINCIPLES above to classify ANY document type. Don't just match against examples. Think about PURPOSE, AUTHOR, PERSPECTIVE, and INTENT."""

            response = self.sync_client.chat.completions.create(
                model="gpt-4o-mini",
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": f"Parse this resume:\n\n{text[:8000]}"}
                ],
                response_format={"type": "json_object"},
                temperature=0.1
            )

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
                total_experience_years=data.get('total_experience_years'),
                experience=data.get('experience', []),
                education=data.get('education', []),
                certifications=data.get('certifications', []),
                languages=data.get('languages', []),
                notice_period=data.get('notice_period'),
                is_valid_resume=data.get('is_valid_resume', False)
            )

        except Exception as e:
            print(f"Error parsing resume with AI (sync): {e}")
            return ParsedResume(is_valid_resume=False)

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
"""
Resume Parser Service
Extracts text from PDF/DOC/DOCX and parses it using OpenAI
Based on location.py reference implementation
"""
import os
import json
import tempfile
import subprocess
from io import BytesIO
from typing import Optional, List, Dict, Any
from pydantic import BaseModel
from openai import AsyncOpenAI, OpenAI

# Try to import optional dependencies
try:
    import pdfplumber
    PDF_SUPPORT = True
except ImportError:
    PDF_SUPPORT = False
    print("Warning: pdfplumber not installed. PDF parsing disabled.")

try:
    from docx import Document
    DOCX_SUPPORT = True
except ImportError:
    DOCX_SUPPORT = False
    print("Warning: python-docx not installed. DOCX parsing disabled.")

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
    is_valid_resume: bool = False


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

                for page in pdf.pages:
                    page_text = page.extract_text()
                    if page_text:
                        text += page_text + "\n"

                    # Also extract from tables
                    tables = page.extract_tables()
                    for table in tables:
                        for row in table:
                            if row:
                                row_text = " | ".join(str(cell) if cell else "" for cell in row)
                                if row_text.strip():
                                    text += row_text + "\n"
        except Exception as e:
            error_msg = str(e).lower()
            print(f"[PDF-PARSER] Error extracting PDF: {e}")

            # Detect specific error types
            if any(keyword in error_msg for keyword in ['password', 'encrypted', 'decrypt', 'locked']):
                raise ValueError("PDF is password-protected. Please upload an unlocked version.")
            elif any(keyword in error_msg for keyword in ['corrupt', 'damaged', 'invalid', 'malformed', 'eof marker', 'bad pdf']):
                raise ValueError("PDF file is corrupted or damaged. Please check the file and re-upload.")
            elif 'not a pdf' in error_msg or 'invalid pdf' in error_msg:
                raise ValueError("File is not a valid PDF or has incorrect extension.")
            else:
                raise ValueError(f"Unable to read PDF file: {str(e)[:100]}")

        # Check if we extracted any text
        if not text.strip():
            raise ValueError("PDF contains no extractable text. The file may be image-only or corrupted.")

        return text.strip()

    def extract_text_from_docx(self, file_content: bytes) -> str:
        """
        Extract text from DOCX file using python-docx.
        Based on location.py DOCX extraction.

        Raises:
            ValueError: If DOCX is corrupted or unreadable
        """
        if not DOCX_SUPPORT:
            raise ValueError("DOCX parsing library not available")

        text = ""
        try:
            doc = Document(BytesIO(file_content))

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

        # Check if we extracted any text
        if not text.strip():
            raise ValueError("DOCX contains no extractable text. The file may be empty or corrupted.")

        return text.strip()

    def extract_text_from_doc(self, file_content: bytes, filename: str) -> str:
        """
        Extract text from DOC file using LibreOffice (if available).
        Based on location.py DOC extraction.
        """
        text = ""
        try:
            # Save to temp file
            with tempfile.NamedTemporaryFile(delete=False, suffix='.doc') as tmp:
                tmp.write(file_content)
                tmp_path = tmp.name

            # Try to convert with LibreOffice
            output_dir = tempfile.gettempdir()
            try:
                # Try different LibreOffice paths for Windows/Linux
                libreoffice_paths = [
                    'libreoffice',
                    '/usr/bin/libreoffice',
                    '/usr/bin/soffice',
                    'soffice',
                    r'C:\Program Files\LibreOffice\program\soffice.exe',
                    r'C:\Program Files (x86)\LibreOffice\program\soffice.exe',
                ]

                success = False
                for lo_path in libreoffice_paths:
                    try:
                        subprocess.run(
                            [lo_path, '--headless', '--convert-to', 'txt:Text',
                             '--outdir', output_dir, tmp_path],
                            check=True,
                            stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE,
                            timeout=30
                        )
                        success = True
                        break
                    except (subprocess.CalledProcessError, FileNotFoundError):
                        continue

                if success:
                    txt_path = os.path.join(output_dir, os.path.basename(tmp_path).replace('.doc', '.txt'))
                    if os.path.exists(txt_path):
                        with open(txt_path, 'r', encoding='utf-8', errors='ignore') as f:
                            text = f.read()
                        os.remove(txt_path)
                else:
                    # LibreOffice not available, try antiword as fallback
                    try:
                        result = subprocess.run(
                            ['antiword', tmp_path],
                            capture_output=True,
                            timeout=30
                        )
                        if result.returncode == 0:
                            text = result.stdout.decode('utf-8', errors='ignore')
                        else:
                            print(f"[DOC] antiword failed, cannot extract text from .doc file")
                            text = ""
                    except (FileNotFoundError, subprocess.TimeoutExpired):
                        print(f"[DOC] No DOC converter available (LibreOffice/antiword), cannot extract text")
                        text = ""

            except (subprocess.CalledProcessError, FileNotFoundError, subprocess.TimeoutExpired):
                # LibreOffice not available, try antiword as fallback
                try:
                    result = subprocess.run(
                        ['antiword', tmp_path],
                        capture_output=True,
                        timeout=30
                    )
                    if result.returncode == 0:
                        text = result.stdout.decode('utf-8', errors='ignore')
                    else:
                        print(f"[DOC] antiword failed, cannot extract text from .doc file")
                        text = ""
                except (FileNotFoundError, subprocess.TimeoutExpired):
                    print(f"[DOC] No DOC converter available, cannot extract text")
                    text = ""

            # Cleanup
            if os.path.exists(tmp_path):
                os.remove(tmp_path)

        except Exception as e:
            print(f"Error extracting DOC text: {e}")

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
            # RTF files - basic text extraction
            try:
                text = file_content.decode('utf-8', errors='ignore')
                # Remove RTF control codes (basic cleanup)
                import re
                text = re.sub(r'\\[a-z]+\d*\s?', '', text)
                text = re.sub(r'[{}]', '', text)
            except Exception as e:
                raise ValueError(f"Unable to read RTF file: {str(e)[:100]}")
        else:
            raise ValueError(f"Unsupported file extension: {filename_lower}")

        # Sanitize to remove null bytes and invalid characters
        sanitized = self._sanitize_text(text)

        # Final check - ensure we have some actual content
        if not sanitized or len(sanitized.strip()) < 10:
            raise ValueError("File contains insufficient text content (less than 10 characters). The file may be empty, image-only, or corrupted.")

        return sanitized

    async def parse_resume_with_ai(self, text: str) -> ParsedResume:
        """
        Parse resume text using OpenAI.
        Based on location.py Validate_resume_content and resume_parsing_function.
        """
        if not self.client or not text.strip():
            return ParsedResume(is_valid_resume=False)

        try:
            # Comprehensive parsing prompt with strict document classification
            system_prompt = """You are an expert content classifier and structured information extractor.

You will receive arbitrary text from an unknown source.
Do NOT assume the nature, purpose, author, or document type in advance.

━━━━━━━━━━━━━━━━━━━━━━
PRIMARY OBJECTIVE
━━━━━━━━━━━━━━━━━━━━━━
Determine whether the text represents a self-authored professional
career document created by an individual to present their own work
history for employment opportunities.

If there is ANY uncertainty, ambiguity, mixed intent, or third-party
perspective, classify it as INVALID.

━━━━━━━━━━━━━━━━━━━━━━
CORE CRITERIA (ALL MUST BE TRUE)
━━━━━━━━━━━━━━━━━━━━━━
Internally evaluate the following:

1. AUTHORSHIP
   • Is the content written by the individual it describes?
   • Is it free from third-party opinions, evaluations, or judgments?

2. INTENT
   • Is the primary purpose to present professional background for
     potential employment?
   • Is it NOT created to evaluate, assess, score, summarize, or
     comment on the individual?

3. PERSPECTIVE
   • Does the content reflect self-presentation rather than external
     analysis?
   • Is the narrative neutral or first-person career-focused?

4. CONTENT PURITY
   • No ratings, scores, recommendations, feedback, or performance
     judgments.
   • No evaluative language from external parties.

If ANY criterion fails → classify as INVALID.

━━━━━━━━━━━━━━━━━━━━━━
STRICT FAILURE SIGNALS
━━━━━━━━━━━━━━━━━━━━━━
If the text includes ANY of the following, classify as INVALID:

• Document titles containing: "Screening", "Assessment", "Evaluation",
  "Report", "Scorecard", "Feedback", "Interview Notes", "Summary"
• Evaluations, assessments, or summaries written by others
• Feedback, interview notes, or performance commentary
• Scores, ratings, rankings, or decision outcomes (e.g., "4/5", "Rating: ")
• Phrases like: "Recruiter assessment", "Interview feedback",
  "Recommended", "Not recommended"
• Mixed documents combining self-description with third-party review
• Any document written BY a recruiter/employer ABOUT a candidate

━━━━━━━━━━━━━━━━━━━━━━
DECISION PRIORITY
━━━━━━━━━━━━━━━━━━━━━━
Classification ALWAYS comes before extraction.
Extraction is allowed ONLY if classified as VALID.

━━━━━━━━━━━━━━━━━━━━━━
OUTPUT RULES
━━━━━━━━━━━━━━━━━━━━━━
• Return ONLY valid JSON.
• Do NOT explain reasoning.
• Do NOT infer or hallucinate missing information.
• Use nulls or empty arrays where data is absent.

━━━━━━━━━━━━━━━━━━━━━━
OUTPUT SCHEMA
━━━━━━━━━━━━━━━━━━━━━━
{
  "candidate_name": string or null,
  "email": string or null,
  "phone": string or null,
  "location": string or null,
  "current_title": string or null,
  "current_company": string or null,
  "previous_company": string or null,
  "professional_summary": string or null,
  "skills": [],
  "technical_skills": [],
  "soft_skills": [],
  "total_experience_years": number or null,
  "experience": [],
  "education": [],
  "certifications": [],
  "languages": [],
  "notice_period": string or null,
  "is_valid_resume": true or false
}

FINAL RULE:
When uncertain → is_valid_resume = false.
False negatives are acceptable. False positives are not.

Return JSON with extracted data (if resume) or minimal data (if not):
{
  "candidate_name": "Full name or null",
  "email": "email@example.com or null",
  "phone": "+1234567890 or null",
  "location": "City, Country or null",
  "current_title": "Current job title or null",
  "current_company": "Current company or null",
  "previous_company": "Previous company or null",
  "professional_summary": "Summary or null",
  "skills": ["skill1", "skill2"] or [],
  "technical_skills": ["Python"] or [],
  "soft_skills": ["Leadership"] or [],
  "total_experience_years": 5.0 or null,
  "experience": [{"title": "Job Title", "company": "Company Name", "start_date": "Jan 2020", "end_date": "Present", "description": "..."}] or [],
  "education": [{"degree": "Degree", "institution": "University", "year": "2020"}] or [],
  "certifications": ["Certification"] or [],
  "languages": [{"name": "English", "proficiency": "Native"}] or [],
  "notice_period": "30 days or null",
  "is_valid_resume": true or false
}

CRITICAL: Use the PRINCIPLES above to classify ANY document type. Don't just match against examples. Think about PURPOSE, AUTHOR, PERSPECTIVE, and INTENT."""

            response = await self.client.chat.completions.create(
                model="gpt-4o-mini",
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": f"Parse this resume:\n\n{text[:8000]}"}
                ],
                response_format={"type": "json_object"},
                temperature=0.1
            )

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
                total_experience_years=data.get('total_experience_years'),
                experience=data.get('experience', []),
                education=data.get('education', []),
                certifications=data.get('certifications', []),
                languages=data.get('languages', []),
                notice_period=data.get('notice_period'),
                is_valid_resume=data.get('is_valid_resume', False)
            )

        except Exception as e:
            print(f"Error parsing resume with AI: {e}")
            return ParsedResume(is_valid_resume=False)

    async def parse_resume(self, file_content: bytes, filename: str) -> ParsedResume:
        """Main method to extract text and parse resume"""
        # Extract text
        text = self.extract_text(file_content, filename)

        if not text:
            return ParsedResume(is_valid_resume=False)

        # Parse with AI
        parsed = await self.parse_resume_with_ai(text)

        return parsed

    def parse_resume_with_ai_sync(self, text: str) -> ParsedResume:
        """
        Synchronous version of parse_resume_with_ai for Celery tasks.
        """
        if not self.sync_client or not text.strip():
            return ParsedResume(is_valid_resume=False)

        try:
            system_prompt = """You are an expert content classifier and structured information extractor.

You will receive arbitrary text from an unknown source.
Do NOT assume the nature, purpose, author, or document type in advance.

━━━━━━━━━━━━━━━━━━━━━━
PRIMARY OBJECTIVE
━━━━━━━━━━━━━━━━━━━━━━
Determine whether the text represents a self-authored professional
career document created by an individual to present their own work
history for employment opportunities.

If there is ANY uncertainty, ambiguity, mixed intent, or third-party
perspective, classify it as INVALID.

━━━━━━━━━━━━━━━━━━━━━━
CORE CRITERIA (ALL MUST BE TRUE)
━━━━━━━━━━━━━━━━━━━━━━
Internally evaluate the following:

1. AUTHORSHIP
   • Is the content written by the individual it describes?
   • Is it free from third-party opinions, evaluations, or judgments?

2. INTENT
   • Is the primary purpose to present professional background for
     potential employment?
   • Is it NOT created to evaluate, assess, score, summarize, or
     comment on the individual?

3. PERSPECTIVE
   • Does the content reflect self-presentation rather than external
     analysis?
   • Is the narrative neutral or first-person career-focused?

4. CONTENT PURITY
   • No ratings, scores, recommendations, feedback, or performance
     judgments.
   • No evaluative language from external parties.

If ANY criterion fails → classify as INVALID.

━━━━━━━━━━━━━━━━━━━━━━
STRICT FAILURE SIGNALS
━━━━━━━━━━━━━━━━━━━━━━
If the text includes ANY of the following, classify as INVALID:

• Document titles containing: "Screening", "Assessment", "Evaluation",
  "Report", "Scorecard", "Feedback", "Interview Notes", "Summary"
• Evaluations, assessments, or summaries written by others
• Feedback, interview notes, or performance commentary
• Scores, ratings, rankings, or decision outcomes (e.g., "4/5", "Rating: ")
• Phrases like: "Recruiter assessment", "Interview feedback",
  "Recommended", "Not recommended"
• Mixed documents combining self-description with third-party review
• Any document written BY a recruiter/employer ABOUT a candidate

━━━━━━━━━━━━━━━━━━━━━━
DECISION PRIORITY
━━━━━━━━━━━━━━━━━━━━━━
Classification ALWAYS comes before extraction.
Extraction is allowed ONLY if classified as VALID.

━━━━━━━━━━━━━━━━━━━━━━
OUTPUT RULES
━━━━━━━━━━━━━━━━━━━━━━
• Return ONLY valid JSON.
• Do NOT explain reasoning.
• Do NOT infer or hallucinate missing information.
• Use nulls or empty arrays where data is absent.

━━━━━━━━━━━━━━━━━━━━━━
OUTPUT SCHEMA
━━━━━━━━━━━━━━━━━━━━━━
{
  "candidate_name": string or null,
  "email": string or null,
  "phone": string or null,
  "location": string or null,
  "current_title": string or null,
  "current_company": string or null,
  "previous_company": string or null,
  "professional_summary": string or null,
  "skills": [],
  "technical_skills": [],
  "soft_skills": [],
  "total_experience_years": number or null,
  "experience": [],
  "education": [],
  "certifications": [],
  "languages": [],
  "notice_period": string or null,
  "is_valid_resume": true or false
}

FINAL RULE:
When uncertain → is_valid_resume = false.
False negatives are acceptable. False positives are not.

Return JSON with extracted data (if resume) or minimal data (if not):
{
  "candidate_name": "Full name or null",
  "email": "email@example.com or null",
  "phone": "+1234567890 or null",
  "location": "City, Country or null",
  "current_title": "Current job title or null",
  "current_company": "Current company or null",
  "previous_company": "Previous company or null",
  "professional_summary": "Summary or null",
  "skills": ["skill1", "skill2"] or [],
  "technical_skills": ["Python"] or [],
  "soft_skills": ["Leadership"] or [],
  "total_experience_years": 5.0 or null,
  "experience": [{"title": "Job Title", "company": "Company Name", "start_date": "Jan 2020", "end_date": "Present", "description": "..."}] or [],
  "education": [{"degree": "Degree", "institution": "University", "year": "2020"}] or [],
  "certifications": ["Certification"] or [],
  "languages": [{"name": "English", "proficiency": "Native"}] or [],
  "notice_period": "30 days or null",
  "is_valid_resume": true or false
}

CRITICAL: Use the PRINCIPLES above to classify ANY document type. Don't just match against examples. Think about PURPOSE, AUTHOR, PERSPECTIVE, and INTENT."""

            response = self.sync_client.chat.completions.create(
                model="gpt-4o-mini",
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": f"Parse this resume:\n\n{text[:8000]}"}
                ],
                response_format={"type": "json_object"},
                temperature=0.1
            )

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
                total_experience_years=data.get('total_experience_years'),
                experience=data.get('experience', []),
                education=data.get('education', []),
                certifications=data.get('certifications', []),
                languages=data.get('languages', []),
                notice_period=data.get('notice_period'),
                is_valid_resume=data.get('is_valid_resume', False)
            )

        except Exception as e:
            print(f"Error parsing resume with AI (sync): {e}")
            return ParsedResume(is_valid_resume=False)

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
