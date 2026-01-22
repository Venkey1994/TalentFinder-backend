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
        Extract text from DOC file using multiple methods:
        1. antiword (fastest and most reliable for .doc)
        2. LibreOffice conversion
        3. OLE file parsing (Python fallback)
        """
        text = ""
        tmp_path = None

        try:
            # Save to temp file
            with tempfile.NamedTemporaryFile(delete=False, suffix='.doc') as tmp:
                tmp.write(file_content)
                tmp_path = tmp.name

            print(f"[DOC] Extracting text from: {filename}, temp path: {tmp_path}")

            # Method 1: Try antiword first (fastest and most reliable for .doc)
            try:
                result = subprocess.run(
                    ['antiword', '-w', '0', tmp_path],  # -w 0 means no line wrapping
                    capture_output=True,
                    timeout=30
                )
                if result.returncode == 0:
                    text = result.stdout.decode('utf-8', errors='ignore')
                    print(f"[DOC] antiword success, extracted {len(text)} chars")
                    # Changed from >= 10 to >= 1 for ultra-lenient parsing
                    if len(text.strip()) >= 1:
                        return text.strip()
                else:
                    stderr = result.stderr.decode('utf-8', errors='ignore')
                    print(f"[DOC] antiword failed with code {result.returncode}: {stderr}")
            except FileNotFoundError:
                print("[DOC] antiword not found")
            except subprocess.TimeoutExpired:
                print("[DOC] antiword timed out")
            except Exception as e:
                print(f"[DOC] antiword error: {e}")

            # Method 2: Try LibreOffice conversion
            output_dir = tempfile.gettempdir()
            libreoffice_paths = [
                '/usr/bin/soffice',
                '/usr/bin/libreoffice',
                'soffice',
                'libreoffice',
            ]

            for lo_path in libreoffice_paths:
                try:
                    print(f"[DOC] Trying LibreOffice: {lo_path}")
                    result = subprocess.run(
                        [lo_path, '--headless', '--convert-to', 'txt:Text',
                         '--outdir', output_dir, tmp_path],
                        capture_output=True,
                        timeout=60
                    )

                    if result.returncode == 0:
                        # Check for output file
                        base_name = os.path.basename(tmp_path)
                        txt_name = os.path.splitext(base_name)[0] + '.txt'
                        txt_path = os.path.join(output_dir, txt_name)

                        if os.path.exists(txt_path):
                            with open(txt_path, 'r', encoding='utf-8', errors='ignore') as f:
                                text = f.read()
                            os.remove(txt_path)
                            print(f"[DOC] LibreOffice success, extracted {len(text)} chars")
                            # Changed from >= 10 to >= 1 for ultra-lenient parsing
                            if len(text.strip()) >= 1:
                                return text.strip()
                        else:
                            print(f"[DOC] LibreOffice ran but no output file at {txt_path}")
                    else:
                        stderr = result.stderr.decode('utf-8', errors='ignore')
                        print(f"[DOC] LibreOffice failed: {stderr[:200]}")

                except FileNotFoundError:
                    continue
                except subprocess.TimeoutExpired:
                    print(f"[DOC] LibreOffice timed out with {lo_path}")
                except Exception as e:
                    print(f"[DOC] LibreOffice error with {lo_path}: {e}")

            # Method 3: Try OLE file parsing (Python fallback)
            try:
                import olefile
                print("[DOC] Trying OLE file parsing")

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
                        text = '\n'.join(extracted_parts)
                        print(f"[DOC] OLE parsing extracted {len(text)} chars")

                ole.close()

            except ImportError:
                print("[DOC] olefile not installed, skipping OLE parsing")
            except Exception as e:
                print(f"[DOC] OLE parsing error: {e}")

            # Method 4: Last resort - try to read as binary and extract text
            if len(text.strip()) < 10:
                try:
                    print("[DOC] Trying binary text extraction")
                    # Try UTF-16 LE (common in .doc files)
                    try:
                        decoded = file_content.decode('utf-16-le', errors='ignore')
                        # Filter to printable ASCII and common characters
                        text = ''.join(c for c in decoded if c.isprintable() or c in '\n\t\r ')
                        text = ' '.join(text.split())  # Normalize whitespace
                        if len(text) > 50:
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
            # Cleanup temp file
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except:
                    pass

        # Method 5: If we still have insufficient text OR text looks like binary garbage, try OCR
        # Check text quality - if less than 30% alphabetic, it's likely binary garbage
        alpha_count = sum(1 for c in text if c.isalpha())
        alpha_ratio = alpha_count / len(text) if text else 0
        needs_ocr = len(text.strip()) < 50 or (len(text) > 100 and alpha_ratio < 0.3)

        if needs_ocr:
            print(f"[DOC] Text quality check: {len(text.strip())} chars, {alpha_ratio:.1%} alphabetic - attempting OCR...")
            ocr_text = self.extract_images_from_doc_ocr(file_content)
            if ocr_text:
                text = text + "\n" + ocr_text if text.strip() else ocr_text
                print(f"[DOC] OCR added {len(ocr_text)} chars from embedded images")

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
                rtf_content = file_content.decode('utf-8', errors='ignore')
                if RTF_SUPPORT:
                    # Use striprtf for proper RTF parsing
                    text = rtf_to_text(rtf_content)
                else:
                    # Fallback: basic RTF control code removal
                    import re
                    text = re.sub(r'\\[a-z]+\d*\s?', '', rtf_content)
                    text = re.sub(r'[{}]', '', text)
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
        if not self.client or not text.strip():
            return ParsedResume(is_valid_resume=False)

        try:
            # Comprehensive parsing prompt with strict document classification
            system_prompt = """You are an expert resume parser and information extractor.

You will receive text extracted from a document file (PDF, DOC, DOCX).
The text may have formatting issues, noise, or special characters due to file conversion.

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
INVALID DOCUMENT TYPES (REJECT ONLY THESE)
━━━━━━━━━━━━━━━━━━━━━━
Mark as INVALID only if the document is CLEARLY one of these:
• Interview scorecards or assessment forms with ratings
• Performance reviews written BY an employer ABOUT an employee
• Job descriptions or job postings
• Invoices, receipts, or financial documents
• News articles or blog posts
• Legal contracts or agreements
• Random text with no career information

━━━━━━━━━━━━━━━━━━━━━━
HANDLING MESSY TEXT
━━━━━━━━━━━━━━━━━━━━━━
Old .DOC files often extract with noise. Look past:
• Random symbols or formatting characters
• Garbled text mixed with readable content
• Missing line breaks or merged words
If you can identify resume content despite noise → is_valid_resume = true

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
DECISION RULE
━━━━━━━━━━━━━━━━━━━━━━
When uncertain but resume content is present → is_valid_resume = true
Accept resumes with images, photos, or minimal text extraction
Only reject when CLEARLY not a resume.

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
When uncertain but resume-like content exists → is_valid_resume = true.
Be lenient - only reject documents that are CLEARLY not resumes.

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
            system_prompt = """You are an expert resume parser and information extractor.

You will receive text extracted from a document file (PDF, DOC, DOCX).
The text may have formatting issues, noise, or special characters due to file conversion.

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
INVALID DOCUMENT TYPES (REJECT ONLY THESE)
━━━━━━━━━━━━━━━━━━━━━━
Mark as INVALID only if the document is CLEARLY one of these:
• Interview scorecards or assessment forms with ratings
• Performance reviews written BY an employer ABOUT an employee
• Job descriptions or job postings
• Invoices, receipts, or financial documents
• News articles or blog posts
• Legal contracts or agreements
• Random text with no career information

━━━━━━━━━━━━━━━━━━━━━━
HANDLING MESSY TEXT
━━━━━━━━━━━━━━━━━━━━━━
Old .DOC files often extract with noise. Look past:
• Random symbols or formatting characters
• Garbled text mixed with readable content
• Missing line breaks or merged words
If you can identify resume content despite noise → is_valid_resume = true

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
DECISION RULE
━━━━━━━━━━━━━━━━━━━━━━
When uncertain but resume content is present → is_valid_resume = true
Accept resumes with images, photos, or minimal text extraction
Only reject when CLEARLY not a resume.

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
When uncertain but resume-like content exists → is_valid_resume = true.
Be lenient - only reject documents that are CLEARLY not resumes.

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
