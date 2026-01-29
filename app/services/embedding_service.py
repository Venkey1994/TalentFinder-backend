"""
Embedding Service for Vector Generation
Production-grade, multi-tenant SaaS implementation

MANDATORY REQUIREMENTS:
- Uses ONLY local bge-small-en-v1.5 model (384 dimensions)
- NO OpenAI or paid API for embeddings
- Includes metadata for future model upgrades
- Supports versioned index naming

Author: TalentFlow RMS
"""
from typing import Optional, List, Dict, Any, Tuple
from datetime import datetime
from dataclasses import dataclass

# Local sentence-transformer models
try:
    from sentence_transformers import SentenceTransformer
    ST_AVAILABLE = True
except ImportError:
    SentenceTransformer = None  # type: ignore
    ST_AVAILABLE = False
    print("Warning: sentence-transformers not installed. Run: pip install sentence-transformers")


# ============================================================
# EMBEDDING MODEL CONFIGURATION
# ============================================================
# Primary model: bge-small-en-v1.5 (BAAI)
# Dimension: 384
# This is the ONLY model used for embeddings (no OpenAI)
# ============================================================

@dataclass
class EmbeddingModelConfig:
    """Configuration for an embedding model"""
    model_id: str           # Internal identifier (e.g., "bge-small-en-v1.5")
    model_name: str         # HuggingFace name (e.g., "BAAI/bge-small-en-v1.5")
    model_version: str      # Version string (e.g., "1.5")
    dimension: int          # Embedding dimension (e.g., 384)
    index_suffix: str       # For versioned index naming (e.g., "bge_small_en_v1_5")


# Available embedding models (for future upgrades)
EMBEDDING_MODELS: Dict[str, EmbeddingModelConfig] = {
    "bge-small-en-v1.5": EmbeddingModelConfig(
        model_id="bge-small-en-v1.5",
        model_name="BAAI/bge-small-en-v1.5",
        model_version="1.5",
        dimension=384,
        index_suffix="bge_small_en_v1_5"
    ),
    # Future models can be added here:
    # "bge-small-en-v1.6": EmbeddingModelConfig(
    #     model_id="bge-small-en-v1.6",
    #     model_name="BAAI/bge-small-en-v1.6",
    #     model_version="1.6",
    #     dimension=512,
    #     index_suffix="bge_small_en_v1_6"
    # ),
    # Fallback models (same dimension for compatibility)
    "all-MiniLM-L6-v2": EmbeddingModelConfig(
        model_id="all-MiniLM-L6-v2",
        model_name="all-MiniLM-L6-v2",
        model_version="2.0",
        dimension=384,
        index_suffix="all_minilm_l6_v2"
    ),
}

# DEFAULT: bge-small-en-v1.5 (as per requirements)
DEFAULT_MODEL_ID = "bge-small-en-v1.5"

# Cache loaded models to avoid reloading
_model_cache: Dict[str, SentenceTransformer] = {}


def get_embedding_model(model_id: str = DEFAULT_MODEL_ID) -> "SentenceTransformer":
    """Load and cache embedding model"""
    if not ST_AVAILABLE:
        raise ValueError("sentence-transformers not installed. Run: pip install sentence-transformers")

    if model_id not in _model_cache:
        config = EMBEDDING_MODELS.get(model_id)
        if not config:
            raise ValueError(f"Unknown model: {model_id}. Available: {list(EMBEDDING_MODELS.keys())}")

        print(f"[EMBEDDING] Loading model: {config.model_name} (dimension: {config.dimension})")
        _model_cache[model_id] = SentenceTransformer(config.model_name)

    return _model_cache[model_id]


@dataclass
class EmbeddingResult:
    """Result of embedding generation with metadata"""
    embedding: List[float]          # The embedding vector
    model_name: str                 # Model identifier
    model_version: str              # Model version
    dimension: int                  # Embedding dimension
    created_at: datetime            # When embedding was generated
    index_name: str                 # Suggested index name for this model

    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary for storage"""
        return {
            "embedding": self.embedding,
            "model_name": self.model_name,
            "model_version": self.model_version,
            "dimension": self.dimension,
            "created_at": self.created_at.isoformat(),
            "index_name": self.index_name,
        }


class EmbeddingService:
    """
    Production-grade Embedding Service for TalentFlow RMS.

    MANDATORY: Uses ONLY local bge-small-en-v1.5 model (384 dimensions).
    NO OpenAI or paid API calls.

    Features:
    - Local sentence-transformer models (no API cost)
    - Embedding metadata for future model upgrades
    - Versioned index naming support
    - Resume and JD text preparation
    """

    def __init__(self, model_id: str = DEFAULT_MODEL_ID):
        """
        Initialize embedding service with specified model.

        Args:
            model_id: Model identifier (default: bge-small-en-v1.5)
        """
        self.model_id = model_id
        self.model_config = EMBEDDING_MODELS.get(model_id)

        if not self.model_config:
            raise ValueError(f"Unknown model: {model_id}. Available: {list(EMBEDDING_MODELS.keys())}")

        self._model = None

    @property
    def dimensions(self) -> int:
        """Get embedding dimension for current model"""
        return self.model_config.dimension

    @property
    def model_name(self) -> str:
        """Get model name"""
        return self.model_config.model_id

    @property
    def model_version(self) -> str:
        """Get model version"""
        return self.model_config.model_version

    def _get_model(self) -> "SentenceTransformer":
        """Lazy load the model"""
        if self._model is None:
            self._model = get_embedding_model(self.model_id)
        return self._model

    def is_available(self) -> bool:
        """Check if embedding service is available"""
        return ST_AVAILABLE

    def get_index_name(self, content_type: str = "resume") -> str:
        """
        Get versioned index name for vector storage.

        Args:
            content_type: "resume" or "jd"

        Returns:
            Index name like "resume_bge_small_en_v1_5" or "jd_bge_small_en_v1_5"
        """
        return f"{content_type}_{self.model_config.index_suffix}"

    def get_metadata(self) -> Dict[str, Any]:
        """
        Get embedding metadata for storage.

        Returns:
            Dict with model_name, model_version, embedding_dimension
        """
        return {
            "model_name": self.model_config.model_id,
            "model_version": self.model_config.model_version,
            "embedding_dimension": self.model_config.dimension,
        }

    async def generate_embedding(self, text: str) -> Optional[List[float]]:
        """
        Generate embedding using local sentence-transformer.

        Args:
            text: Input text to embed

        Returns:
            List of floats (embedding vector) or None on failure
        """
        if not self.is_available() or not text or not text.strip():
            return None

        try:
            clean_text = text.replace("\n", " ").strip()[:8000]
            model = self._get_model()
            embedding = model.encode(clean_text, convert_to_numpy=True)
            return embedding.tolist()
        except Exception as e:
            print(f"[EMBEDDING] Error generating embedding: {e}")
            return None

    def generate_embedding_sync(self, text: str) -> Optional[List[float]]:
        """
        Synchronous version for Celery tasks.

        Args:
            text: Input text to embed

        Returns:
            List of floats (embedding vector) or None on failure
        """
        if not self.is_available() or not text or not text.strip():
            return None

        try:
            clean_text = text.replace("\n", " ").strip()[:8000]
            model = self._get_model()
            embedding = model.encode(clean_text, convert_to_numpy=True)
            return embedding.tolist()
        except Exception as e:
            print(f"[EMBEDDING] Error generating embedding (sync): {e}")
            return None

    def generate_embedding_with_metadata(self, text: str) -> Optional[EmbeddingResult]:
        """
        Generate embedding with full metadata for storage.

        Args:
            text: Input text to embed

        Returns:
            EmbeddingResult with embedding and metadata, or None on failure
        """
        embedding = self.generate_embedding_sync(text)
        if embedding is None:
            return None

        return EmbeddingResult(
            embedding=embedding,
            model_name=self.model_config.model_id,
            model_version=self.model_config.model_version,
            dimension=self.model_config.dimension,
            created_at=datetime.utcnow(),
            index_name=self.get_index_name("resume"),
        )

    async def generate_embedding_with_metadata_async(self, text: str) -> Optional[EmbeddingResult]:
        """
        Async version of generate_embedding_with_metadata.

        Args:
            text: Input text to embed

        Returns:
            EmbeddingResult with embedding and metadata, or None on failure
        """
        embedding = await self.generate_embedding(text)
        if embedding is None:
            return None

        return EmbeddingResult(
            embedding=embedding,
            model_name=self.model_config.model_id,
            model_version=self.model_config.model_version,
            dimension=self.model_config.dimension,
            created_at=datetime.utcnow(),
            index_name=self.get_index_name("resume"),
        )

    def prepare_resume_text_for_embedding(self, parsed_data: Dict[str, Any]) -> str:
        """
        Prepare resume text for embedding generation.
        Combines relevant fields into a searchable text representation.

        Args:
            parsed_data: Parsed resume data dictionary

        Returns:
            Combined text string for embedding
        """
        parts = []

        # Name and Title (important for identity)
        if parsed_data.get('candidate_name'):
            parts.append(f"Name: {parsed_data['candidate_name']}")
        if parsed_data.get('current_title'):
            parts.append(f"Title: {parsed_data['current_title']}")

        # Professional Summary (key for matching)
        if parsed_data.get('professional_summary'):
            parts.append(f"Summary: {parsed_data['professional_summary']}")

        # Skills (critical for matching)
        all_skills = []
        if parsed_data.get('skills'):
            all_skills.extend(parsed_data['skills'])
        if parsed_data.get('technical_skills'):
            all_skills.extend(parsed_data['technical_skills'])
        if parsed_data.get('soft_skills'):
            all_skills.extend(parsed_data['soft_skills'])
        if all_skills:
            # Deduplicate skills
            unique_skills = list(dict.fromkeys(all_skills))
            parts.append(f"Skills: {', '.join(unique_skills)}")

        # Experience (important for context)
        for exp in parsed_data.get('experience', []):
            if isinstance(exp, dict):
                exp_text = []
                if exp.get('job_title') or exp.get('title'):
                    exp_text.append(exp.get('job_title') or exp.get('title'))
                if exp.get('company'):
                    exp_text.append(f"at {exp['company']}")
                if exp.get('description'):
                    exp_text.append(exp['description'][:200])  # Limit description
                if exp_text:
                    parts.append(f"Experience: {' '.join(exp_text)}")

        # Education
        for edu in parsed_data.get('education', []):
            if isinstance(edu, dict):
                edu_text = []
                if edu.get('degree'):
                    edu_text.append(edu['degree'])
                if edu.get('institution') or edu.get('school'):
                    edu_text.append(f"from {edu.get('institution') or edu.get('school')}")
                if edu.get('field'):
                    edu_text.append(f"in {edu['field']}")
                if edu_text:
                    parts.append(f"Education: {' '.join(edu_text)}")

        # Certifications
        for cert in parsed_data.get('certifications', []):
            if isinstance(cert, dict) and cert.get('name'):
                parts.append(f"Certification: {cert['name']}")
            elif isinstance(cert, str):
                parts.append(f"Certification: {cert}")

        # Location
        if parsed_data.get('location'):
            parts.append(f"Location: {parsed_data['location']}")

        return "\n".join(parts)

    def prepare_jd_text_for_embedding(self, jd_data: Dict[str, Any]) -> str:
        """
        Prepare job description text for embedding generation.

        Args:
            jd_data: Job description data dictionary

        Returns:
            Combined text string for embedding
        """
        parts = []

        # Job Title
        if jd_data.get('title'):
            parts.append(f"Job Title: {jd_data['title']}")

        # Department
        if jd_data.get('department'):
            parts.append(f"Department: {jd_data['department']}")

        # Description
        if jd_data.get('description'):
            parts.append(f"Description: {jd_data['description']}")

        # Required Skills (must have)
        if jd_data.get('must_have_skills'):
            skills = jd_data['must_have_skills']
            if isinstance(skills, list):
                parts.append(f"Required Skills: {', '.join(skills)}")
            else:
                parts.append(f"Required Skills: {skills}")

        # Preferred Skills (nice to have)
        if jd_data.get('nice_to_have_skills'):
            skills = jd_data['nice_to_have_skills']
            if isinstance(skills, list):
                parts.append(f"Preferred Skills: {', '.join(skills)}")
            else:
                parts.append(f"Preferred Skills: {skills}")

        # Experience requirement
        if jd_data.get('experience_min') or jd_data.get('experience_max'):
            exp_min = jd_data.get('experience_min', 0)
            exp_max = jd_data.get('experience_max', '')
            if exp_max:
                parts.append(f"Experience: {exp_min}-{exp_max} years")
            else:
                parts.append(f"Experience: {exp_min}+ years")

        # Location
        if jd_data.get('location'):
            parts.append(f"Location: {jd_data['location']}")

        return "\n".join(parts)


# ============================================================
# SINGLETON INSTANCE
# Uses default model: bge-small-en-v1.5 (384 dimensions)
# ============================================================
embedding_service = EmbeddingService(DEFAULT_MODEL_ID)


# ============================================================
# UTILITY FUNCTIONS FOR MODEL MANAGEMENT
# ============================================================

def get_available_models() -> List[str]:
    """Get list of available embedding model IDs"""
    return list(EMBEDDING_MODELS.keys())


def get_model_config(model_id: str) -> Optional[EmbeddingModelConfig]:
    """Get configuration for a specific model"""
    return EMBEDDING_MODELS.get(model_id)


def get_current_model_info() -> Dict[str, Any]:
    """Get information about the currently active model"""
    return {
        "model_id": embedding_service.model_id,
        "model_name": embedding_service.model_name,
        "model_version": embedding_service.model_version,
        "dimension": embedding_service.dimensions,
        "resume_index": embedding_service.get_index_name("resume"),
        "jd_index": embedding_service.get_index_name("jd"),
    }
