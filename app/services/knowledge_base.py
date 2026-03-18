"""
Agno Knowledge Base Service
Vector-based resume storage for semantic search using Agno with PgVector

Based on Agno pattern:
- Uses PgVector for vector storage
- Supports PDF and DOCX files
- Tenant-scoped knowledge bases

Set ENABLE_KNOWLEDGE_BASE=false in .env to disable this feature.
"""
import os
import traceback
from typing import Optional, Any, List, Dict
from uuid import UUID
from sqlalchemy.ext.asyncio import AsyncSession

# Check if knowledge base is enabled via environment variable
KNOWLEDGE_BASE_ENABLED = os.getenv("ENABLE_KNOWLEDGE_BASE", "false").lower() == "true"

# Try to import agno modules only if enabled
AGNO_AVAILABLE = False
if KNOWLEDGE_BASE_ENABLED:
    try:
        from agno.knowledge.knowledge import Knowledge
        from agno.knowledge.embedder.openai import OpenAIEmbedder
        from agno.vectordb.pgvector import PgVector, SearchType
        AGNO_AVAILABLE = True
        print("[INFO] Agno knowledge base loaded successfully.")
    except ImportError as e:
        print(f"[WARNING] Agno not available: {e}. Knowledge base features disabled.")
        print("[INFO] Install with: pip install agno pypdf python-docx psycopg pgvector sqlalchemy")
        Knowledge = None
        OpenAIEmbedder = None
        PgVector = None
        SearchType = None
else:
    print("[INFO] Knowledge base disabled (ENABLE_KNOWLEDGE_BASE=false)")
    Knowledge = None
    OpenAIEmbedder = None
    PgVector = None
    SearchType = None

from app.config import settings


# Upload directory for resumes
UPLOAD_DIR = settings.UPLOAD_DIR


def get_database_url_sync() -> str:
    """Get synchronous database URL for Agno (uses psycopg, not asyncpg)"""
    return f"postgresql+psycopg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{settings.DATABASE_NAME}"


def get_tenant_database_url_sync(database_name: str) -> str:
    """Get synchronous database URL for a specific tenant database"""
    return f"postgresql+psycopg://{settings.DATABASE_USER}:{settings.DATABASE_PASSWORD}@{settings.DATABASE_HOST}:{settings.DATABASE_PORT}/{database_name}"


def get_openai_embedder() -> Any:
    """Get OpenAI embedder instance"""
    if not AGNO_AVAILABLE:
        raise RuntimeError("Agno not available. Install with: pip install agno")

    api_key = settings.OPENAI_API_KEY
    if not api_key:
        raise ValueError("OPENAI_API_KEY is required for embeddings")

    return OpenAIEmbedder(
        id=getattr(settings, 'EMBEDDING_MODEL', 'text-embedding-3-small'),
        api_key=api_key,
        dimensions=1536
    )


class KnowledgeBaseService:
    """
    Service for managing resume knowledge bases using Agno + PgVector.

    Each tenant gets their own vector table for isolation.
    Supports PDF, DOCX, DOC files.
    """

    def __init__(self, tenant_id: str, database_name: Optional[str] = None):
        """
        Initialize knowledge base service for a tenant.

        Args:
            tenant_id: Tenant UUID (used for table naming and file paths)
            database_name: Optional specific database name (defaults to landlord DB)
        """
        self.tenant_id = str(tenant_id)  # Ensure it's a string, not UUID object
        self.database_name = database_name
        self._knowledge = None
        self._vector_db = None
        self._file_path = None

    @property
    def file_path(self) -> str:
        """Get the file path for resumes"""
        if self._file_path is None:
            self._file_path = os.path.join(UPLOAD_DIR, self.tenant_id)
            os.makedirs(self._file_path, exist_ok=True)
        return self._file_path

    @property
    def vector_db(self) -> Any:
        """Get or create PgVector database instance"""
        if self._vector_db is None and AGNO_AVAILABLE:
            # Use tenant-specific table name for isolation
            table_name = f"resume_vectors_{self.tenant_id.replace('-', '_')}"

            # Get database URL
            if self.database_name:
                db_url = get_tenant_database_url_sync(self.database_name)
            else:
                db_url = get_database_url_sync()

            # Create PgVector with OpenAI embedder
            self._vector_db = PgVector(
                db_url=db_url,
                table_name=table_name,
                search_type=SearchType.hybrid,  # hybrid search for better results
                embedder=get_openai_embedder(),
            )
        return self._vector_db

    @property
    def knowledge(self) -> Any:
        """Get or create Knowledge instance"""
        if self._knowledge is None and AGNO_AVAILABLE:
            self._knowledge = Knowledge(
                name=f"Resume Knowledge Base - {self.tenant_id}",
                description="Knowledge base containing resume documents for AI talent matching",
                vector_db=self.vector_db,
                max_results=100,  # Max documents to return in search
            )
        return self._knowledge

    def add_resume_file(self, file_path: str, metadata: Optional[Dict] = None) -> bool:
        """
        Add a single resume file to the knowledge base (synchronous version).

        Args:
            file_path: Path to the resume file (PDF, DOCX, DOC)
            metadata: Optional metadata to attach to the document

        Returns:
            True if successful, False otherwise
        """
        if not AGNO_AVAILABLE:
            print("[WARNING] Agno not available, skipping file add")
            return False

        try:
            # Get file extension
            file_ext = os.path.splitext(file_path)[1].lower()

            # Validate file type
            allowed_extensions = ['.pdf', '.docx', '.doc', '.rtf', '.txt']
            if file_ext not in allowed_extensions:
                print(f"[WARNING] Unsupported file type: {file_ext}")
                return False

            # Add content to knowledge base
            default_metadata = {
                "tenant_id": self.tenant_id,
                "file_type": file_ext.lstrip('.'),
                "source": "resume_upload",
            }
            if metadata:
                default_metadata.update(metadata)

            self.knowledge.add_content(
                path=file_path,
                metadata=default_metadata,
                skip_if_exists=True,  # Don't re-process existing files
            )

            print(f"[KNOWLEDGE] Added resume to knowledge base: {file_path}")
            return True

        except Exception as e:
            print(f"[ERROR] Failed to add resume to knowledge base: {e}")
            return False

    async def add_resume_file_with_audit(
        self,
        file_path: str,
        resume_id: UUID,
        tenant_id: UUID,
        user_id: Optional[UUID],
        db: AsyncSession,
        metadata: Optional[Dict] = None,
        actor_role: Optional[str] = None,
    ) -> bool:
        """
        Add a single resume file to the knowledge base with audit logging.

        Args:
            file_path: Path to the resume file (PDF, DOCX, DOC)
            resume_id: Resume ID for audit tracking
            tenant_id: Tenant ID for audit tracking
            user_id: User ID who triggered the embedding (None for system operations)
            db: Database session for audit logging
            metadata: Optional metadata to attach to the document

        Returns:
            True if successful, False otherwise
        """
        from app.services.audit import log_audit
        from app.models.audit import AuditAction

        if not AGNO_AVAILABLE:
            print("[WARNING] Agno not available, skipping file add")
            return False

        try:
            # Get file extension
            file_ext = os.path.splitext(file_path)[1].lower()

            # Validate file type
            allowed_extensions = ['.pdf', '.docx', '.doc', '.rtf', '.txt']
            if file_ext not in allowed_extensions:
                print(f"[WARNING] Unsupported file type: {file_ext}")
                return False

            # Add content to knowledge base
            default_metadata = {
                "tenant_id": self.tenant_id,
                "file_type": file_ext.lstrip('.'),
                "source": "resume_upload",
                "resume_id": str(resume_id),
            }
            if metadata:
                default_metadata.update(metadata)

            # Generate embedding
            self.knowledge.add_content(
                path=file_path,
                metadata=default_metadata,
                skip_if_exists=True,  # Don't re-process existing files
            )

            print(f"[KNOWLEDGE] Added resume to knowledge base: {file_path}")

            # Log success to audit
            try:
                await log_audit(
                    db=db,
                    tenant_id=tenant_id,
                    user_id=user_id,
                    action=AuditAction.EMBEDDING_GENERATED,
                    entity_type="resume",
                    entity_id=resume_id,
                    details={
                        "file_path": os.path.basename(file_path),
                        "file_type": file_ext.lstrip('.'),
                        "embedding_model": "text-embedding-3-small",
                        "dimensions": 1536,
                        "source": "knowledge_base",
                        "vector_db": "pgvector",
                    },
                    actor_role=actor_role,
                )
            except Exception as audit_error:
                print(f"[WARNING] Failed to log embedding success audit: {audit_error}")

            return True

        except Exception as e:
            error_details = {
                "file_path": os.path.basename(file_path),
                "error": str(e),
                "error_type": type(e).__name__,
                "stack_trace": traceback.format_exc(),
            }

            print(f"[ERROR] Failed to add resume to knowledge base: {e}")
            print(f"[ERROR] Stack trace: {traceback.format_exc()}")

            # Log failure to audit
            try:
                await log_audit(
                    db=db,
                    tenant_id=tenant_id,
                    user_id=user_id,
                    action=AuditAction.EMBEDDING_FAILED,
                    entity_type="resume",
                    entity_id=resume_id,
                    details=error_details,
                    actor_role=actor_role,
                )
            except Exception as audit_error:
                print(f"[WARNING] Failed to log embedding failure audit: {audit_error}")

            return False

    def load_all_resumes(self, recreate: bool = False) -> bool:
        """
        Load all resumes from the tenant's upload directory.

        Args:
            recreate: If True, recreate the vector table (drops existing data)

        Returns:
            True if successful, False otherwise
        """
        if not AGNO_AVAILABLE:
            print("[WARNING] Agno not available, skipping load")
            return False

        try:
            # Add all files from the resume directory
            self.knowledge.add_content(
                path=self.file_path,
                metadata={"tenant_id": self.tenant_id, "source": "bulk_load"},
            )

            print(f"[KNOWLEDGE] Loaded all resumes from: {self.file_path}")
            return True

        except Exception as e:
            print(f"[ERROR] Failed to load resumes: {e}")
            return False

    def search_resumes(
        self,
        query: str,
        num_documents: int = 10,
        filters: Optional[Dict] = None
    ) -> List[Any]:
        """
        Search for resumes matching the query.

        Args:
            query: Search query (job description, skills, etc.)
            num_documents: Maximum number of results to return
            filters: Optional metadata filters

        Returns:
            List of matching document chunks with metadata
        """
        if not AGNO_AVAILABLE:
            print("[WARNING] Agno not available, returning empty results")
            return []

        try:
            results = self.knowledge.search(
                query=query,
                num_documents=num_documents,
            )
            return results

        except Exception as e:
            print(f"[ERROR] Search failed: {e}")
            return []

    def get_similar_resumes(
        self,
        resume_text: str,
        num_documents: int = 5,
        exclude_ids: Optional[List[str]] = None
    ) -> List[Any]:
        """
        Find resumes similar to the given resume text.

        Args:
            resume_text: Text content of a resume to find similar ones
            num_documents: Number of similar resumes to return
            exclude_ids: Optional list of document IDs to exclude

        Returns:
            List of similar documents
        """
        return self.search_resumes(resume_text, num_documents)


# Singleton instances for common use
_knowledge_base_instances: Dict[str, KnowledgeBaseService] = {}


def is_knowledge_base_available() -> bool:
    """Check if the knowledge base feature is available"""
    return AGNO_AVAILABLE


def get_knowledge_base_service(
    tenant_id: str,
    database_name: Optional[str] = None
) -> Optional[KnowledgeBaseService]:
    """
    Get or create a KnowledgeBaseService instance.
    Uses singleton pattern per tenant for efficiency.

    Args:
        tenant_id: Tenant UUID
        database_name: Optional specific database name

    Returns:
        KnowledgeBaseService instance or None if Agno not available
    """
    if not AGNO_AVAILABLE:
        return None

    key = f"{tenant_id}_{database_name or 'default'}"
    if key not in _knowledge_base_instances:
        _knowledge_base_instances[key] = KnowledgeBaseService(tenant_id, database_name)
    return _knowledge_base_instances[key]


def clear_knowledge_base_cache():
    """Clear all cached knowledge base instances"""
    global _knowledge_base_instances
    _knowledge_base_instances = {}
