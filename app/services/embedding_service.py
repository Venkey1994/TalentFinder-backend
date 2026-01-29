"""
Embedding Service for Vector Generation
Uses local sentence-transformer models (no OpenAI cost)
Same models as AI Talent Match for compatibility
"""
from typing import Optional, List, Dict, Any

# Local sentence-transformer models
try:
    from sentence_transformers import SentenceTransformer
    ST_AVAILABLE = True
except ImportError:
    ST_AVAILABLE = False
    print("Warning: sentence-transformers not installed. Run: pip install sentence-transformers")

# ---- Local Embedding Models (same as ai_talent_match.py) ----
EMBEDDING_MODELS = {
    "all-MiniLM-L6-v2": {"name": "all-MiniLM-L6-v2", "dimension": 384},
    "all-MiniLM-L12-v2": {"name": "all-MiniLM-L12-v2", "dimension": 384},
    "all-mpnet-base-v2": {"name": "all-mpnet-base-v2", "dimension": 768},
    "bge-small-en-v1.5": {"name": "BAAI/bge-small-en-v1.5", "dimension": 384},
    "gte-small": {"name": "thenlper/gte-small", "dimension": 384},
}
DEFAULT_MODEL = "bge-small-en-v1.5"

# Cache loaded models
_model_cache: Dict[str, Any] = {}


def get_embedding_model(model_id: str = DEFAULT_MODEL) -> "SentenceTransformer":
    """Load and cache embedding model"""
    if not ST_AVAILABLE:
        raise ValueError("sentence-transformers not installed")

    if model_id not in _model_cache:
        config = EMBEDDING_MODELS.get(model_id, EMBEDDING_MODELS[DEFAULT_MODEL])
        print(f"[EMBEDDING] Loading model: {config['name']}")
        _model_cache[model_id] = SentenceTransformer(config["name"])

    return _model_cache[model_id]


class EmbeddingService:
    """
    Service for generating text embeddings using local sentence-transformer models.
    No OpenAI API cost - runs locally.
    """

    def __init__(self, model_id: str = DEFAULT_MODEL):
        self.model_id = model_id
        self.model_config = EMBEDDING_MODELS.get(model_id, EMBEDDING_MODELS[DEFAULT_MODEL])
        self.dimensions = self.model_config["dimension"]
        self._model = None

    def _get_model(self) -> "SentenceTransformer":
        """Lazy load the model"""
        if self._model is None:
            self._model = get_embedding_model(self.model_id)
        return self._model

    def is_available(self) -> bool:
        """Check if embedding service is available"""
        return ST_AVAILABLE

    async def generate_embedding(self, text: str) -> Optional[List[float]]:
        """Generate embedding using local sentence-transformer."""
        if not self.is_available() or not text or not text.strip():
            return None

        try:
            clean_text = text.replace("\n", " ").strip()[:8000]
            model = self._get_model()
            embedding = model.encode(clean_text, convert_to_numpy=True)
            return embedding.tolist()
        except Exception as e:
            print(f"Error generating embedding: {e}")
            return None

    def generate_embedding_sync(self, text: str) -> Optional[List[float]]:
        """Synchronous version for Celery tasks."""
        if not self.is_available() or not text or not text.strip():
            return None

        try:
            clean_text = text.replace("\n", " ").strip()[:8000]
            model = self._get_model()
            embedding = model.encode(clean_text, convert_to_numpy=True)
            return embedding.tolist()
        except Exception as e:
            print(f"Error generating embedding (sync): {e}")
            return None

    def prepare_resume_text_for_embedding(self, parsed_data: Dict[str, Any]) -> str:
        """Prepare resume text for embedding generation."""
        parts = []

        if parsed_data.get('candidate_name'):
            parts.append(f"Name: {parsed_data['candidate_name']}")
        if parsed_data.get('current_title'):
            parts.append(f"Title: {parsed_data['current_title']}")
        if parsed_data.get('professional_summary'):
            parts.append(f"Summary: {parsed_data['professional_summary']}")

        all_skills = []
        if parsed_data.get('skills'):
            all_skills.extend(parsed_data['skills'])
        if parsed_data.get('technical_skills'):
            all_skills.extend(parsed_data['technical_skills'])
        if parsed_data.get('soft_skills'):
            all_skills.extend(parsed_data['soft_skills'])
        if all_skills:
            parts.append(f"Skills: {', '.join(all_skills)}")

        for exp in parsed_data.get('experience', []):
            if isinstance(exp, dict):
                exp_text = []
                if exp.get('job_title'):
                    exp_text.append(exp['job_title'])
                if exp.get('company'):
                    exp_text.append(f"at {exp['company']}")
                if exp_text:
                    parts.append(f"Experience: {' '.join(exp_text)}")

        for edu in parsed_data.get('education', []):
            if isinstance(edu, dict):
                edu_text = []
                if edu.get('degree'):
                    edu_text.append(edu['degree'])
                if edu.get('institution'):
                    edu_text.append(f"from {edu['institution']}")
                if edu_text:
                    parts.append(f"Education: {' '.join(edu_text)}")

        if parsed_data.get('location'):
            parts.append(f"Location: {parsed_data['location']}")

        return "\n".join(parts)

    def prepare_jd_text_for_embedding(self, jd_data: Dict[str, Any]) -> str:
        """Prepare job description text for embedding generation."""
        parts = []

        if jd_data.get('title'):
            parts.append(f"Job Title: {jd_data['title']}")
        if jd_data.get('description'):
            parts.append(f"Description: {jd_data['description']}")

        if jd_data.get('must_have_skills'):
            parts.append(f"Required Skills: {', '.join(jd_data['must_have_skills'])}")
        if jd_data.get('nice_to_have_skills'):
            parts.append(f"Preferred Skills: {', '.join(jd_data['nice_to_have_skills'])}")

        return "\n".join(parts)


# Singleton instance (uses default model)
embedding_service = EmbeddingService()
