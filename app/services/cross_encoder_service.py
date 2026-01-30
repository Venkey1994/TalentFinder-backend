"""
Cross-Encoder Service for Candidate Reranking
Production-grade, multi-tenant SaaS implementation

STEP 2 OF MATCHING PIPELINE:
- Input: Top 50 candidates from bi-encoder retrieval
- Model: ms-marco-MiniLM-L-6-v2 (cross-encoder)
- Output: Top 10 candidates with relevance scores
- Latency: ~500ms for 50 candidates

NO OpenAI or paid API - uses local model only.

Author: TalentFlow RMS
"""
from typing import List, Dict, Any, Tuple, Optional
from dataclasses import dataclass
import time

# Cross-encoder model
try:
    from sentence_transformers import CrossEncoder
    CE_AVAILABLE = True
except ImportError:
    CE_AVAILABLE = False
    print("Warning: sentence-transformers not installed. Run: pip install sentence-transformers")


# ============================================================
# CROSS-ENCODER MODEL CONFIGURATION
# ============================================================
# Primary model: ms-marco-MiniLM-L-6-v2
# This is a cross-encoder model that scores (query, document) pairs
# Much more accurate than bi-encoders but slower
# ============================================================

@dataclass
class CrossEncoderConfig:
    """Configuration for a cross-encoder model"""
    model_id: str           # Internal identifier
    model_name: str         # HuggingFace name
    max_length: int         # Maximum sequence length


# Available cross-encoder models
CROSS_ENCODER_MODELS: Dict[str, CrossEncoderConfig] = {
    "ms-marco-MiniLM-L-6-v2": CrossEncoderConfig(
        model_id="ms-marco-MiniLM-L-6-v2",
        model_name="cross-encoder/ms-marco-MiniLM-L-6-v2",
        max_length=512
    ),
    "ms-marco-MiniLM-L-12-v2": CrossEncoderConfig(
        model_id="ms-marco-MiniLM-L-12-v2",
        model_name="cross-encoder/ms-marco-MiniLM-L-12-v2",
        max_length=512
    ),
}

# DEFAULT: ms-marco-MiniLM-L-6-v2 (fast and accurate)
DEFAULT_CROSS_ENCODER = "ms-marco-MiniLM-L-6-v2"

# Cache loaded models
_ce_model_cache: Dict[str, CrossEncoder] = {}


def get_cross_encoder_model(model_id: str = DEFAULT_CROSS_ENCODER) -> "CrossEncoder":
    """Load and cache cross-encoder model"""
    if not CE_AVAILABLE:
        raise ValueError("sentence-transformers not installed. Run: pip install sentence-transformers")

    if model_id not in _ce_model_cache:
        config = CROSS_ENCODER_MODELS.get(model_id)
        if not config:
            raise ValueError(f"Unknown model: {model_id}. Available: {list(CROSS_ENCODER_MODELS.keys())}")

        print(f"[CROSS-ENCODER] Loading model: {config.model_name}")
        _ce_model_cache[model_id] = CrossEncoder(config.model_name, max_length=config.max_length)

    return _ce_model_cache[model_id]


@dataclass
class RerankResult:
    """Result of cross-encoder reranking"""
    candidate_id: str           # Resume/candidate ID
    candidate_name: str         # Candidate name
    raw_score: float            # Raw cross-encoder score
    normalized_score: float     # Score normalized to 1-10 scale
    rank: int                   # Rank after reranking (1 = best)
    resume_text: str            # Resume text used for scoring
    metadata: Dict[str, Any]    # Additional candidate metadata


class CrossEncoderService:
    """
    Cross-Encoder Reranking Service for TalentFlow RMS.

    STEP 2 OF MATCHING PIPELINE:
    - Takes top N candidates from bi-encoder retrieval
    - Scores each (JD, resume) pair using cross-encoder
    - Returns top K candidates with relevance scores

    Uses ms-marco-MiniLM-L-6-v2 model (no API cost).
    """

    def __init__(self, model_id: str = DEFAULT_CROSS_ENCODER):
        """
        Initialize cross-encoder service.

        Args:
            model_id: Model identifier (default: ms-marco-MiniLM-L-6-v2)
        """
        self.model_id = model_id
        self.model_config = CROSS_ENCODER_MODELS.get(model_id)

        if not self.model_config:
            raise ValueError(f"Unknown model: {model_id}. Available: {list(CROSS_ENCODER_MODELS.keys())}")

        self._model = None

    def _get_model(self) -> "CrossEncoder":
        """Lazy load the model"""
        if self._model is None:
            self._model = get_cross_encoder_model(self.model_id)
        return self._model

    def is_available(self) -> bool:
        """Check if cross-encoder service is available"""
        return CE_AVAILABLE

    def _normalize_score_1_to_10(
        self,
        score: float,
        min_score: float,
        max_score: float
    ) -> float:
        """
        Normalize score to 1-10 scale.

        Formula: Rating = 1 + 9 × (S - Smin) / (Smax - Smin)

        Rules:
        - Best candidate → 10
        - Worst candidate → 1
        - If Smax == Smin → all candidates get 10

        Args:
            score: Raw score to normalize
            min_score: Minimum score in the batch
            max_score: Maximum score in the batch

        Returns:
            Normalized score (1.0 to 10.0)
        """
        if max_score == min_score:
            return 10.0

        normalized = 1 + 9 * (score - min_score) / (max_score - min_score)
        return round(normalized, 2)

    def rerank_candidates(
        self,
        jd_text: str,
        candidates: List[Dict[str, Any]],
        top_k: int = 10,
        resume_text_field: str = "resume_text"
    ) -> List[RerankResult]:
        """
        Rerank candidates using cross-encoder.

        STEP 2 OF MATCHING PIPELINE:
        - Input: JD text + list of candidates (up to 50)
        - Process: Score each (JD, resume) pair
        - Output: Top K candidates with normalized scores

        Args:
            jd_text: Job description text
            candidates: List of candidate dicts with resume_text
            top_k: Number of top candidates to return (default: 10)
            resume_text_field: Field name containing resume text

        Returns:
            List of RerankResult objects, sorted by score (best first)
        """
        if not self.is_available():
            print("[CROSS-ENCODER] Service not available, returning candidates as-is")
            return self._fallback_results(candidates, top_k)

        if not jd_text or not candidates:
            return []

        start_time = time.time()

        try:
            model = self._get_model()

            # Prepare (JD, resume) pairs for scoring
            pairs = []
            valid_candidates = []

            for candidate in candidates:
                resume_text = candidate.get(resume_text_field, "")
                if not resume_text:
                    # Try alternative field names
                    resume_text = candidate.get("extracted_text", "") or candidate.get("text", "")

                if resume_text:
                    pairs.append([jd_text, resume_text])
                    valid_candidates.append(candidate)

            if not pairs:
                print("[CROSS-ENCODER] No valid resume texts found")
                return []

            # Score all pairs in batch
            print(f"[CROSS-ENCODER] Scoring {len(pairs)} candidates...")
            raw_scores = model.predict(pairs)

            # Get min/max for normalization
            min_score = float(min(raw_scores))
            max_score = float(max(raw_scores))

            # Create results with normalized scores
            results = []
            for i, (candidate, raw_score) in enumerate(zip(valid_candidates, raw_scores)):
                normalized = self._normalize_score_1_to_10(
                    float(raw_score), min_score, max_score
                )

                results.append(RerankResult(
                    candidate_id=str(candidate.get("id", "")),
                    candidate_name=candidate.get("candidate_name", candidate.get("name", "Unknown")),
                    raw_score=float(raw_score),
                    normalized_score=normalized,
                    rank=0,  # Will be set after sorting
                    resume_text=candidate.get(resume_text_field, ""),
                    metadata={
                        "email": candidate.get("email", candidate.get("candidate_email", "")),
                        "title": candidate.get("current_title", candidate.get("title", "")),
                        "skills": candidate.get("skills", []),
                        "experience_years": candidate.get("experience_years"),
                        "location": candidate.get("location", ""),
                        "similarity_score": candidate.get("similarity_score", 0),  # From bi-encoder
                    }
                ))

            # Sort by raw_score descending and assign ranks
            results.sort(key=lambda x: x.raw_score, reverse=True)
            for i, result in enumerate(results):
                result.rank = i + 1

            # Return top K
            top_results = results[:top_k]

            elapsed = time.time() - start_time
            print(f"[CROSS-ENCODER] Reranked {len(candidates)} → Top {len(top_results)} in {elapsed:.2f}s")

            return top_results

        except Exception as e:
            print(f"[CROSS-ENCODER] Error during reranking: {e}")
            return self._fallback_results(candidates, top_k)

    def _fallback_results(
        self,
        candidates: List[Dict[str, Any]],
        top_k: int
    ) -> List[RerankResult]:
        """
        Fallback when cross-encoder is unavailable.
        Uses similarity_score from bi-encoder if available.
        """
        results = []
        for i, candidate in enumerate(candidates[:top_k]):
            similarity = candidate.get("similarity_score", 0.5)
            # Convert similarity (0-1) to 1-10 scale
            normalized = 1 + 9 * similarity

            results.append(RerankResult(
                candidate_id=str(candidate.get("id", "")),
                candidate_name=candidate.get("candidate_name", candidate.get("name", "Unknown")),
                raw_score=similarity,
                normalized_score=round(normalized, 2),
                rank=i + 1,
                resume_text=candidate.get("resume_text", ""),
                metadata={
                    "email": candidate.get("email", candidate.get("candidate_email", "")),
                    "title": candidate.get("current_title", candidate.get("title", "")),
                    "skills": candidate.get("skills", []),
                    "experience_years": candidate.get("experience_years"),
                    "location": candidate.get("location", ""),
                    "similarity_score": similarity,
                    "fallback": True,  # Indicates cross-encoder was not used
                }
            ))

        return results

    def score_single_pair(
        self,
        jd_text: str,
        resume_text: str
    ) -> Tuple[float, float]:
        """
        Score a single (JD, resume) pair.

        Useful for real-time scoring of individual candidates.

        Args:
            jd_text: Job description text
            resume_text: Resume text

        Returns:
            Tuple of (raw_score, normalized_score_1_to_10)
        """
        if not self.is_available() or not jd_text or not resume_text:
            return (0.0, 5.0)  # Default middle score

        try:
            model = self._get_model()
            raw_score = float(model.predict([[jd_text, resume_text]])[0])

            # For single pair, normalize assuming typical score range
            # Cross-encoder scores typically range from -10 to 10
            # We map this to 1-10 scale
            normalized = max(1.0, min(10.0, 5.0 + raw_score / 2))

            return (raw_score, round(normalized, 2))

        except Exception as e:
            print(f"[CROSS-ENCODER] Error scoring single pair: {e}")
            return (0.0, 5.0)


# ============================================================
# SINGLETON INSTANCE
# Uses default model: ms-marco-MiniLM-L-6-v2
# ============================================================
cross_encoder_service = CrossEncoderService(DEFAULT_CROSS_ENCODER)


# ============================================================
# UTILITY FUNCTIONS
# ============================================================

def get_available_cross_encoders() -> List[str]:
    """Get list of available cross-encoder model IDs"""
    return list(CROSS_ENCODER_MODELS.keys())


def get_cross_encoder_info() -> Dict[str, Any]:
    """Get information about the currently active cross-encoder"""
    return {
        "model_id": cross_encoder_service.model_id,
        "model_name": cross_encoder_service.model_config.model_name,
        "max_length": cross_encoder_service.model_config.max_length,
        "available": cross_encoder_service.is_available(),
    }
