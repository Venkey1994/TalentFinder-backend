"""
RAG Assistant for Resume Matching
Uses Agno to search and match resumes against job descriptions
"""
from typing import Optional, Any

# Try to import agno modules
AGNO_AVAILABLE = False
try:
    from agno.agent import Agent
    from agno.models.openai import OpenAIChat
    AGNO_AVAILABLE = True
except ImportError as e:
    print(f"[WARNING] Agno Agent not available: {e}. RAG features disabled.")
    Agent = None
    OpenAIChat = None

from app.config import settings
from app.services.knowledge_base import get_resume_knowledge_base, is_knowledge_base_available


def get_rag_resume_assistant(
    tenant_id: Optional[str] = None,
    run_id: Optional[str] = None,
    user_id: Optional[str] = None,
    debug_mode: bool = False,
) -> Any:
    """
    Get a RAG Assistant for resume matching.

    This assistant can search through the resume knowledge base
    to find candidates matching job descriptions or skill requirements.

    Args:
        tenant_id: Optional tenant ID for multi-tenant isolation
        run_id: Optional run ID for conversation tracking
        user_id: Optional user ID for personalization
        debug_mode: Enable debug logging

    Returns:
        Configured Agno Agent for resume matching
    """
    if not AGNO_AVAILABLE or not is_knowledge_base_available():
        raise RuntimeError("Agno not available. Install with: pip install agno")

    if not settings.OPENAI_API_KEY:
        raise ValueError("OPENAI_API_KEY is required for RAG assistant")

    # Get the knowledge base for this tenant
    knowledge_base = get_resume_knowledge_base(tenant_id)

    assistant = Agent(
        name="resume_matching_assistant",
        run_id=run_id,
        user_id=user_id,
        model=OpenAIChat(
            id=settings.LLM_MODEL,
            api_key=settings.OPENAI_API_KEY,
            max_tokens=4096,
            temperature=0.1,
        ),
        knowledge=knowledge_base,
        search_knowledge=True,
        markdown=True,
        show_tool_calls=debug_mode,
        debug_mode=debug_mode,
        description="You are an expert resume matching agent. Your role is to find the best matching resumes for a given job description or requirements.",
        instructions=[
            """
            Your task is to search the knowledge base for resumes that best match the user's requirements.

            When the user asks about candidates or provides a job description:

            1. Search the knowledge base for relevant resumes
            2. For each matching resume, provide:
               - The candidate's exact name (do not modify the name from the knowledge base)
               - Key skills that match the requirements
               - Relevant experience highlights
               - Any certifications or education relevant to the role

            3. Present results in a clear, concise format
            4. Rank candidates by relevance to the requirements
            5. Explain why each candidate is a good match

            Important:
            - Use the exact names provided by the knowledge base without modifications
            - Focus on skills and experience that directly match the job requirements
            - Be objective in your assessments
            - If no good matches are found, say so clearly
            """
        ],
    )

    return assistant


async def search_resumes_with_ai(
    query: str,
    tenant_id: Optional[str] = None,
    num_results: int = 10,
) -> dict:
    """
    Search for matching resumes using the RAG assistant.

    Args:
        query: Job description or search query
        tenant_id: Optional tenant ID for multi-tenant isolation
        num_results: Maximum number of results to return

    Returns:
        Dictionary containing:
        - matches: List of matching candidates with details
        - summary: AI-generated summary of the search results
    """
    assistant = get_rag_resume_assistant(tenant_id=tenant_id)

    # Build the search prompt
    search_prompt = f"""
    Find the top {num_results} resumes that best match these requirements:

    {query}

    For each matching candidate, provide:
    1. Name
    2. Matching skills
    3. Experience summary
    4. Why they're a good fit
    """

    # Run the assistant
    response = assistant.run(search_prompt)

    return {
        "query": query,
        "response": response.content if hasattr(response, 'content') else str(response),
        "num_results": num_results,
    }


def search_resumes_sync(
    query: str,
    tenant_id: Optional[str] = None,
    num_results: int = 10,
) -> dict:
    """
    Synchronous version of resume search.
    Use this when calling from non-async contexts.
    """
    assistant = get_rag_resume_assistant(tenant_id=tenant_id)

    search_prompt = f"""
    Find the top {num_results} resumes that best match these requirements:

    {query}

    For each matching candidate, provide:
    1. Name
    2. Matching skills
    3. Experience summary
    4. Why they're a good fit
    """

    response = assistant.run(search_prompt)

    return {
        "query": query,
        "response": response.content if hasattr(response, 'content') else str(response),
        "num_results": num_results,
    }
