"""
Embedding Service for Vector Generation
Based on rag.py reference implementation
"""
import json
from typing import Optional, List, Dict, Any
from openai import AsyncOpenAI, OpenAI
from app.config import settings


class EmbeddingService:
    """Service for generating text embeddings using OpenAI"""

    def __init__(self):
        self.api_key = settings.OPENAI_API_KEY
        if self.api_key:
            self.client = AsyncOpenAI(api_key=self.api_key)
            self.sync_client = OpenAI(api_key=self.api_key)
        else:
            self.client = None
            self.sync_client = None

        # Using text-embedding-3-large for better quality (1536 dimensions)
        self.model = "text-embedding-3-large"
        self.dimensions = 1536

    def is_available(self) -> bool:
        """Check if embedding service is available"""
        return self.api_key is not None and len(self.api_key) > 0

    async def generate_embedding(self, text: str) -> Optional[List[float]]:
        """
        Generate embedding vector for text using OpenAI.
        Based on rag.py get_openai_embedding function.
        """
        if not self.is_available() or not text or not text.strip():
            return None

        try:
            # Clean and truncate text (8000 chars max for optimal results)
            clean_text = text.replace("\n", " ").strip()[:8000]

            response = await self.client.embeddings.create(
                model=self.model,
                input=clean_text
            )

            embedding = response.data[0].embedding

            # Ensure correct dimensions
            if len(embedding) < self.dimensions:
                embedding.extend([0.0] * (self.dimensions - len(embedding)))
            elif len(embedding) > self.dimensions:
                embedding = embedding[:self.dimensions]

            return embedding

        except Exception as e:
            print(f"Error generating embedding: {e}")
            return None

    def generate_embedding_sync(self, text: str) -> Optional[List[float]]:
        """
        Synchronous version of generate_embedding for Celery tasks.
        """
        if not self.is_available() or not self.sync_client or not text or not text.strip():
            return None

        try:
            # Clean and truncate text
            clean_text = text.replace("\n", " ").strip()[:8000]

            response = self.sync_client.embeddings.create(
                model=self.model,
                input=clean_text
            )

            embedding = response.data[0].embedding

            # Ensure correct dimensions
            if len(embedding) < self.dimensions:
                embedding.extend([0.0] * (self.dimensions - len(embedding)))
            elif len(embedding) > self.dimensions:
                embedding = embedding[:self.dimensions]

            return embedding

        except Exception as e:
            print(f"Error generating embedding (sync): {e}")
            return None

    def prepare_resume_text_for_embedding(self, parsed_data: Dict[str, Any]) -> str:
        """
        Prepare resume text for embedding generation.
        Combines key resume fields into a searchable text.
        """
        parts = []

        # Add candidate name and title
        if parsed_data.get('candidate_name'):
            parts.append(f"Name: {parsed_data['candidate_name']}")

        if parsed_data.get('current_title'):
            parts.append(f"Title: {parsed_data['current_title']}")

        # Add professional summary
        if parsed_data.get('professional_summary'):
            parts.append(f"Summary: {parsed_data['professional_summary']}")

        # Add all skills
        all_skills = []
        if parsed_data.get('skills'):
            all_skills.extend(parsed_data['skills'])
        if parsed_data.get('technical_skills'):
            all_skills.extend(parsed_data['technical_skills'])
        if parsed_data.get('soft_skills'):
            all_skills.extend(parsed_data['soft_skills'])

        if all_skills:
            parts.append(f"Skills: {', '.join(all_skills)}")

        # Add experience
        experience = parsed_data.get('experience', [])
        if experience:
            for exp in experience:
                if isinstance(exp, dict):
                    exp_text = []
                    if exp.get('job_title'):
                        exp_text.append(exp['job_title'])
                    if exp.get('company'):
                        exp_text.append(f"at {exp['company']}")
                    if exp.get('description'):
                        exp_text.append(f"- {exp['description']}")
                    if exp_text:
                        parts.append(f"Experience: {' '.join(exp_text)}")

        # Add education
        education = parsed_data.get('education', [])
        if education:
            for edu in education:
                if isinstance(edu, dict):
                    edu_text = []
                    if edu.get('degree'):
                        edu_text.append(edu['degree'])
                    if edu.get('institution'):
                        edu_text.append(f"from {edu['institution']}")
                    if edu_text:
                        parts.append(f"Education: {' '.join(edu_text)}")

        # Add certifications
        certifications = parsed_data.get('certifications', [])
        if certifications:
            cert_names = []
            for cert in certifications:
                if isinstance(cert, dict) and cert.get('name'):
                    cert_names.append(cert['name'])
                elif isinstance(cert, str):
                    cert_names.append(cert)
            if cert_names:
                parts.append(f"Certifications: {', '.join(cert_names)}")

        # Add location
        if parsed_data.get('location'):
            parts.append(f"Location: {parsed_data['location']}")

        return "\n".join(parts)

    def prepare_jd_text_for_embedding(self, jd_data: Dict[str, Any]) -> str:
        """
        Prepare job description text for embedding generation.
        Combines key JD fields into a searchable text.
        """
        parts = []

        # Add job title
        if jd_data.get('title'):
            parts.append(f"Job Title: {jd_data['title']}")

        # Add description
        if jd_data.get('description'):
            parts.append(f"Description: {jd_data['description']}")

        # Add required skills
        must_have = jd_data.get('must_have_skills', [])
        if must_have:
            parts.append(f"Required Skills: {', '.join(must_have)}")

        # Add nice-to-have skills
        nice_to_have = jd_data.get('nice_to_have_skills', [])
        if nice_to_have:
            parts.append(f"Preferred Skills: {', '.join(nice_to_have)}")

        # Add experience requirements
        exp_min = jd_data.get('experience_min')
        exp_max = jd_data.get('experience_max')
        if exp_min is not None or exp_max is not None:
            exp_text = f"Experience: {exp_min or 0} - {exp_max or 'any'} years"
            parts.append(exp_text)

        # Add education
        edu_req = jd_data.get('education_requirements', {})
        if edu_req:
            if isinstance(edu_req, dict):
                edu_parts = []
                if edu_req.get('degree'):
                    edu_parts.append(edu_req['degree'])
                if edu_req.get('field'):
                    edu_parts.append(f"in {edu_req['field']}")
                if edu_parts:
                    parts.append(f"Education: {' '.join(edu_parts)}")
            elif isinstance(edu_req, str):
                parts.append(f"Education: {edu_req}")

        # Add responsibilities
        responsibilities = jd_data.get('responsibilities', [])
        if responsibilities:
            parts.append(f"Responsibilities: {', '.join(responsibilities)}")

        return "\n".join(parts)


# Singleton instance
embedding_service = EmbeddingService()
