"""
JD Analyzer Service

Provides intelligent analysis of Job Descriptions to extract metadata
used for assessment configuration, question generation, and scoring.

This service encapsulates all JD analysis logic in one place, making it
easy to upgrade from rule-based to ML-based analysis in the future.
"""
from typing import Optional, Dict, Any
from app.models.job_description import JobDescription


class JDAnalyzerService:
    """
    Service for analyzing Job Descriptions and extracting metadata.

    This service provides:
    - Experience level determination (junior, mid, senior, lead, expert)
    - Complexity scoring (low, medium, high, expert)
    - Skills categorization
    - Coding requirement validation

    Future enhancements could include:
    - ML-based complexity prediction
    - NLP-based skill extraction
    - Industry-specific analysis rules
    """

    def __init__(self):
        """Initialize the JD Analyzer Service."""
        pass

    def analyze(self, jd: JobDescription) -> Dict[str, Any]:
        """
        Perform complete analysis of a Job Description.

        Args:
            jd: JobDescription model instance

        Returns:
            Dictionary containing all extracted metadata:
            {
                "experience_level": str,  # junior, mid, senior, lead, expert
                "complexity": str,         # low, medium, high, expert
                "primary_domain": str,     # Industry type
                "skill_depth": List[str],  # Must-have skills
                "coding_required": bool,   # Whether coding is required
                "supported_languages": List[str],  # Programming languages
            }
        """
        if not jd:
            return self._get_default_metadata()

        return {
            "experience_level": self.determine_experience_level(jd),
            "complexity": self.determine_complexity(jd),
            "primary_domain": jd.industry_type,
            "skill_depth": jd.must_have_skills or [],
            "coding_required": jd.coding_required or False,
            "supported_languages": jd.supported_languages or [],
        }

    def determine_experience_level(self, jd: JobDescription) -> str:
        """
        Determine experience level from JD metadata.

        Priority:
        1. Explicit job_level field (if available)
        2. Derive from minimum experience years
        3. Default to 'mid'

        Args:
            jd: JobDescription model instance

        Returns:
            Experience level: 'junior', 'mid', 'senior', 'lead', 'expert'
        """
        if not jd:
            return 'mid'

        # Priority 1: Use explicit job_level if available
        if jd.job_level:
            level_map = {
                'entry': 'junior',
                'junior': 'junior',
                'mid': 'mid',
                'mid-level': 'mid',
                'senior': 'senior',
                'lead': 'lead',
                'principal': 'expert',
                'staff': 'expert',
                'expert': 'expert',
            }
            return level_map.get(jd.job_level.lower(), 'mid')

        # Priority 2: Derive from minimum experience years
        if jd.experience_min is not None:
            if jd.experience_min <= 1:
                return 'junior'   # 0-1 years
            elif jd.experience_min <= 3:
                return 'mid'      # 2-3 years
            elif jd.experience_min <= 6:
                return 'senior'   # 4-6 years
            elif jd.experience_min <= 10:
                return 'lead'     # 7-10 years
            else:
                return 'expert'   # 10+ years

        # Default fallback
        return 'mid'

    def determine_complexity(self, jd: JobDescription) -> str:
        """
        Determine job complexity from JD metadata using scoring algorithm.

        Complexity Score Calculation:
        - Factor 1: Must-have skills count (0-3 points)
          - 10+ skills: 3 points
          - 6-10 skills: 2 points
          - 1-5 skills: 1 point
        - Factor 2: Experience requirements (0-3 points)
          - 8+ years: 3 points
          - 5-7 years: 2 points
          - 2-4 years: 1 point
        - Factor 3: Coding requirement (0-1 points)
          - Required: 1 point
        - Factor 4: Certifications (0-1 points)
          - Any certs: 1 point

        Score Mapping:
        - 7-8 points: 'expert'
        - 5-6 points: 'high'
        - 3-4 points: 'medium'
        - 0-2 points: 'low'

        Args:
            jd: JobDescription model instance

        Returns:
            Complexity level: 'low', 'medium', 'high', 'expert'
        """
        if not jd:
            return 'low'

        complexity_score = 0

        # Factor 1: Number of must-have skills (0-3 points)
        if jd.must_have_skills:
            skill_count = len(jd.must_have_skills)
            if skill_count > 10:
                complexity_score += 3
            elif skill_count > 5:
                complexity_score += 2
            else:
                complexity_score += 1

        # Factor 2: Experience requirements (0-3 points)
        if jd.experience_min is not None:
            if jd.experience_min >= 8:
                complexity_score += 3
            elif jd.experience_min >= 5:
                complexity_score += 2
            elif jd.experience_min >= 2:
                complexity_score += 1

        # Factor 3: Coding requirement (0-1 points)
        if jd.coding_required:
            complexity_score += 1

        # Factor 4: Certifications (0-1 points)
        if jd.certifications and len(jd.certifications) > 0:
            complexity_score += 1

        # Map score to complexity level
        if complexity_score >= 7:
            return 'expert'
        elif complexity_score >= 5:
            return 'high'
        elif complexity_score >= 3:
            return 'medium'
        else:
            return 'low'

    def validate_for_assessment(self, jd: JobDescription) -> tuple[bool, Optional[str]]:
        """
        Validate if a JD is suitable for assessment creation.

        Checks:
        - JD has title
        - JD has description
        - JD has required skills
        - If coding required, has supported languages

        Args:
            jd: JobDescription model instance

        Returns:
            Tuple of (is_valid: bool, error_message: Optional[str])
        """
        if not jd:
            return False, "Job Description not found"

        if not jd.title or not jd.title.strip():
            return False, "JD title is required"

        if not jd.description or not jd.description.strip():
            return False, "JD description is required for quality question generation"

        if not jd.must_have_skills or len(jd.must_have_skills) == 0:
            return False, "JD must have at least one required skill"

        if jd.coding_required and (not jd.supported_languages or len(jd.supported_languages) == 0):
            return False, "JD requires coding but no programming languages are specified"

        return True, None

    def _get_default_metadata(self) -> Dict[str, Any]:
        """
        Get default metadata when JD is not available.

        Returns:
            Default metadata dictionary
        """
        return {
            "experience_level": "mid",
            "complexity": "low",
            "primary_domain": None,
            "skill_depth": [],
            "coding_required": False,
            "supported_languages": [],
        }

    def get_analysis_summary(self, jd: JobDescription) -> str:
        """
        Get human-readable summary of JD analysis.

        Useful for logging and debugging.

        Args:
            jd: JobDescription model instance

        Returns:
            Formatted analysis summary string
        """
        if not jd:
            return "No JD provided for analysis"

        metadata = self.analyze(jd)

        return (
            f"JD Analysis for '{jd.title}':\n"
            f"  - Experience Level: {metadata['experience_level']}\n"
            f"  - Complexity: {metadata['complexity']}\n"
            f"  - Primary Domain: {metadata['primary_domain'] or 'Not specified'}\n"
            f"  - Skill Count: {len(metadata['skill_depth'])}\n"
            f"  - Coding Required: {'Yes' if metadata['coding_required'] else 'No'}\n"
            f"  - Supported Languages: {', '.join(metadata['supported_languages']) if metadata['supported_languages'] else 'None'}"
        )
