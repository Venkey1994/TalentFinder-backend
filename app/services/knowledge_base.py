"""
Agno Knowledge Base Service
Vector-based resume storage for semantic search using Agno

Note: This module requires the 'agno' package with proper configuration.
"""
import os
from typing import Optional, Any, List

# Try to import agno modules
AGNO_AVAILABLE = False
try:
    from agno.knowledge.knowledge import Knowledge
    from agno.knowledge.reader.pdf_reader import PDFReader
    from agno.knowledge.reader.docx_reader import DocxReader
    from agno.knowledge.embedder.openai import OpenAIEmbedder
    from agno.vectordb.pgvector import PgVector
    AGNO_AVAILABLE = True
    print("[INFO] Agno knowledge base loaded successfully.")
except ImportError as e:
    print(f"[WARNING] Agno not available: {e}. Knowledge base features disabled.")
    print("[INFO] Install with: pip install agno pypdf python-docx")
    Knowledge = None
    PDFReader = None
    DocxReader = None
    OpenAIEmbedder = None
    PgVector = None

from app.config import settings


# Upload directory for resumes
UPLOAD_DIR = settings.UPLOAD_DIR


def get_database_url_sync() -> str:
    """Get synchronous database URL for Agno (uses psycopg, not asyncpg)"""
    return f"postgresql+psycopg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{settings.DATABASE_NAME}"


def get_openai_embedder() -> Any:
    """Get OpenAI embedder instance"""
    if not AGNO_AVAILABLE:
        raise RuntimeError("Agno not available. Install with: pip install agno")
    if not settings.OPENAI_API_KEY:
        raise ValueError("OPENAI_API_KEY is required for embeddings")

    return OpenAIEmbedder(
        id=settings.EMBEDDING_MODEL,
        api_key=settings.OPENAI_API_KEY,
        dimensions=1536
    )


def get_pgvector_db(table_name: str) -> Any:
    """Get PgVector database instance"""
    if not AGNO_AVAILABLE:
        raise RuntimeError("Agno not available. Install with: pip install agno")

    db_url = get_database_url_sync()
    embedder = get_openai_embedder()

    return PgVector(
        db_url=db_url,
        table_name=table_name,
        embedder=embedder,
    )


def get_resume_knowledge_base(tenant_id: Optional[str] = None) -> Any:
    """
    Get knowledge base for resume storage.
    Supports PDF and DOCX files.
    Optionally scoped to a tenant.
    """
    if not AGNO_AVAILABLE:
        raise RuntimeError("Agno not available. Install with: pip install agno")

    # Path for resumes (can be tenant-scoped)
    if tenant_id:
        file_path = os.path.join(UPLOAD_DIR, tenant_id)
    else:
        file_path = UPLOAD_DIR

    # Ensure directory exists
    os.makedirs(file_path, exist_ok=True)

    table_name = f"resume_documents_{tenant_id}" if tenant_id else "resume_documents"

    # Create vector database
    vector_db = get_pgvector_db(table_name)

    # Create knowledge base with PDF and DOCX readers
    knowledge_base = Knowledge(
        path=file_path,
        vector_db=vector_db,
        reader=PDFReader(),  # Primary reader for PDFs
        num_documents=100,
    )

    return knowledge_base


class KnowledgeBaseService:
    """Service for managing resume knowledge bases"""

    def __init__(self, tenant_id: Optional[str] = None):
        self.tenant_id = tenant_id
        self._knowledge_base = None
        self._file_path = None

    @property
    def knowledge_base(self) -> Any:
        """Get or create knowledge base"""
        if self._knowledge_base is None:
            self._knowledge_base = get_resume_knowledge_base(self.tenant_id)
        return self._knowledge_base

    @property
    def file_path(self) -> str:
        """Get the file path for resumes"""
        if self._file_path is None:
            if self.tenant_id:
                self._file_path = os.path.join(UPLOAD_DIR, self.tenant_id)
            else:
                self._file_path = UPLOAD_DIR
            os.makedirs(self._file_path, exist_ok=True)
        return self._file_path

    def load_resumes(self, recreate: bool = False) -> None:
        """
        Load all resumes from the upload directory into the knowledge base.

        Args:
            recreate: If True, recreate the vector tables (drops existing data)
        """
        if not AGNO_AVAILABLE:
            print("[WARNING] Agno not available, skipping knowledge base load")
            return

        self.knowledge_base.load(recreate=recreate)

    def load_single_file(self, file_path: str) -> None:
        """
        Load a single resume file into the knowledge base.
        """
        if not AGNO_AVAILABLE:
            print("[WARNING] Agno not available, skipping file load")
            return

        # Reload the knowledge base to pick up the new file
        self.knowledge_base.load(recreate=False)

    def search(self, query: str, num_documents: int = 10) -> list:
        """
        Search for resumes matching the query.

        Args:
            query: Search query (job description, skills, etc.)
            num_documents: Maximum number of results to return

        Returns:
            List of matching document chunks with metadata
        """
        if not AGNO_AVAILABLE:
            return []

        return self.knowledge_base.search(query=query, num_documents=num_documents)


# Singleton instances for common use
_knowledge_base_instances: dict = {}


def is_knowledge_base_available() -> bool:
    """Check if the knowledge base feature is available"""
    return AGNO_AVAILABLE


def get_knowledge_base_service(tenant_id: Optional[str] = None) -> Optional[KnowledgeBaseService]:
    """
    Get or create a KnowledgeBaseService instance.
    Uses singleton pattern per tenant for efficiency.
    Returns None if Agno is not available.
    """
    if not AGNO_AVAILABLE:
        return None

    key = tenant_id or "default"
    if key not in _knowledge_base_instances:
        _knowledge_base_instances[key] = KnowledgeBaseService(tenant_id)
    return _knowledge_base_instances[key]
