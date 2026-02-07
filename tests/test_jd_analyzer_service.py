"""
Unit Tests for JD Analyzer Service

Tests the JD metadata extraction logic independently from the assessment service.
"""
import pytest
from unittest.mock import Mock
from app.services.jd_analyzer import JDAnalyzerService


class TestJDAnalyzerService:
    """Test suite for JD Analyzer Service."""

    def setup_method(self):
        """Setup test fixtures."""
        self.analyzer = JDAnalyzerService()

    def test_determine_experience_level_from_job_level(self):
        """Test experience level determination using job_level field."""
        # Entry level
        jd = Mock()
        jd.job_level = "entry"
        jd.experience_min = None
        assert self.analyzer.determine_experience_level(jd) == "junior"

        # Senior level
        jd.job_level = "senior"
        assert self.analyzer.determine_experience_level(jd) == "senior"

        # Principal level (maps to expert)
        jd.job_level = "principal"
        assert self.analyzer.determine_experience_level(jd) == "expert"

    def test_determine_experience_level_from_experience_years(self):
        """Test experience level determination using experience_min."""
        jd = Mock()
        jd.job_level = None

        # Junior (0-1 years)
        jd.experience_min = 1
        assert self.analyzer.determine_experience_level(jd) == "junior"

        # Mid (2-3 years)
        jd.experience_min = 3
        assert self.analyzer.determine_experience_level(jd) == "mid"

        # Senior (4-6 years)
        jd.experience_min = 5
        assert self.analyzer.determine_experience_level(jd) == "senior"

        # Lead (7-10 years)
        jd.experience_min = 8
        assert self.analyzer.determine_experience_level(jd) == "lead"

        # Expert (10+ years)
        jd.experience_min = 12
        assert self.analyzer.determine_experience_level(jd) == "expert"

    def test_determine_experience_level_default(self):
        """Test default experience level when no data available."""
        jd = Mock()
        jd.job_level = None
        jd.experience_min = None
        assert self.analyzer.determine_experience_level(jd) == "mid"

    def test_determine_complexity_all_factors(self):
        """Test complexity calculation with all factors."""
        jd = Mock()

        # High complexity: many skills + high experience + coding + certs
        jd.must_have_skills = ["Python", "AWS", "Docker", "Kubernetes", "React", "Node.js", "PostgreSQL", "Redis", "GraphQL", "TypeScript", "MongoDB"]  # 11 skills = 3 points
        jd.experience_min = 8  # 3 points
        jd.coding_required = True  # 1 point
        jd.certifications = ["AWS Certified Solutions Architect"]  # 1 point
        # Total: 8 points → expert
        assert self.analyzer.determine_complexity(jd) == "expert"

    def test_determine_complexity_medium(self):
        """Test medium complexity calculation."""
        jd = Mock()
        jd.must_have_skills = ["Python", "SQL", "Git"]  # 3 skills = 1 point
        jd.experience_min = 3  # 2 points
        jd.coding_required = False  # 0 points
        jd.certifications = []  # 0 points
        # Total: 3 points → medium
        assert self.analyzer.determine_complexity(jd) == "medium"

    def test_determine_complexity_low(self):
        """Test low complexity calculation."""
        jd = Mock()
        jd.must_have_skills = ["Communication"]  # 1 skill = 1 point
        jd.experience_min = 1  # 0 points
        jd.coding_required = False  # 0 points
        jd.certifications = None  # 0 points
        # Total: 1 point → low
        assert self.analyzer.determine_complexity(jd) == "low"

    def test_analyze_complete_jd(self):
        """Test full analysis of a complete JD."""
        jd = Mock()
        jd.job_level = "senior"
        jd.experience_min = 5
        jd.must_have_skills = ["Python", "AWS", "Docker", "Kubernetes", "React", "PostgreSQL"]  # 6 skills
        jd.coding_required = True
        jd.certifications = ["AWS Certified"]
        jd.industry_type = "Technology"
        jd.supported_languages = ["Python", "JavaScript"]

        result = self.analyzer.analyze(jd)

        assert result["experience_level"] == "senior"
        assert result["complexity"] == "high"  # 2 + 2 + 1 + 1 = 6 points
        assert result["primary_domain"] == "Technology"
        assert len(result["skill_depth"]) == 6
        assert result["coding_required"] is True
        assert result["supported_languages"] == ["Python", "JavaScript"]

    def test_analyze_minimal_jd(self):
        """Test analysis with minimal JD data."""
        jd = Mock()
        jd.job_level = None
        jd.experience_min = None
        jd.must_have_skills = None
        jd.coding_required = None
        jd.certifications = None
        jd.industry_type = None
        jd.supported_languages = None

        result = self.analyzer.analyze(jd)

        assert result["experience_level"] == "mid"  # Default
        assert result["complexity"] == "low"  # 0 points
        assert result["primary_domain"] is None
        assert result["skill_depth"] == []
        assert result["coding_required"] is False
        assert result["supported_languages"] == []

    def test_analyze_none_jd(self):
        """Test analysis when JD is None."""
        result = self.analyzer.analyze(None)

        assert result["experience_level"] == "mid"
        assert result["complexity"] == "low"
        assert result["primary_domain"] is None
        assert result["skill_depth"] == []
        assert result["coding_required"] is False
        assert result["supported_languages"] == []

    def test_validate_for_assessment_valid_jd(self):
        """Test validation with valid JD."""
        jd = Mock()
        jd.title = "Senior Python Developer"
        jd.description = "Detailed job description..."
        jd.must_have_skills = ["Python", "AWS"]
        jd.coding_required = True
        jd.supported_languages = ["Python"]

        is_valid, error = self.analyzer.validate_for_assessment(jd)

        assert is_valid is True
        assert error is None

    def test_validate_for_assessment_missing_title(self):
        """Test validation with missing title."""
        jd = Mock()
        jd.title = ""
        jd.description = "Description..."
        jd.must_have_skills = ["Python"]
        jd.coding_required = False
        jd.supported_languages = []

        is_valid, error = self.analyzer.validate_for_assessment(jd)

        assert is_valid is False
        assert "title" in error.lower()

    def test_validate_for_assessment_missing_description(self):
        """Test validation with missing description."""
        jd = Mock()
        jd.title = "Developer"
        jd.description = "   "  # Empty/whitespace
        jd.must_have_skills = ["Python"]
        jd.coding_required = False
        jd.supported_languages = []

        is_valid, error = self.analyzer.validate_for_assessment(jd)

        assert is_valid is False
        assert "description" in error.lower()

    def test_validate_for_assessment_no_skills(self):
        """Test validation with no required skills."""
        jd = Mock()
        jd.title = "Developer"
        jd.description = "Description..."
        jd.must_have_skills = []
        jd.coding_required = False
        jd.supported_languages = []

        is_valid, error = self.analyzer.validate_for_assessment(jd)

        assert is_valid is False
        assert "skill" in error.lower()

    def test_validate_for_assessment_coding_no_languages(self):
        """Test validation when coding required but no languages specified."""
        jd = Mock()
        jd.title = "Developer"
        jd.description = "Description..."
        jd.must_have_skills = ["Python"]
        jd.coding_required = True
        jd.supported_languages = []

        is_valid, error = self.analyzer.validate_for_assessment(jd)

        assert is_valid is False
        assert "programming languages" in error.lower()

    def test_validate_for_assessment_none_jd(self):
        """Test validation when JD is None."""
        is_valid, error = self.analyzer.validate_for_assessment(None)

        assert is_valid is False
        assert "not found" in error.lower()

    def test_get_analysis_summary(self):
        """Test analysis summary generation."""
        jd = Mock()
        jd.title = "Senior Python Developer"
        jd.job_level = "senior"
        jd.experience_min = 5
        jd.must_have_skills = ["Python", "AWS", "Docker"]
        jd.coding_required = True
        jd.certifications = []
        jd.industry_type = "Technology"
        jd.supported_languages = ["Python"]

        summary = self.analyzer.get_analysis_summary(jd)

        assert "Senior Python Developer" in summary
        assert "senior" in summary
        assert "Technology" in summary
        assert "Coding Required: Yes" in summary
        assert "Python" in summary

    def test_get_analysis_summary_none_jd(self):
        """Test analysis summary when JD is None."""
        summary = self.analyzer.get_analysis_summary(None)
        assert "No JD provided" in summary


# Run tests with: pytest tests/test_jd_analyzer_service.py -v
