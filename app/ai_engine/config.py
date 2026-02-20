"""Maps TalentFlow settings to AI engine pipeline config."""


def get_ai_config(settings):
    """Extract AI engine config from TalentFlow Settings object."""
    return {
        "openai_api_key": settings.OPENAI_API_KEY,
        "groq_api_key": settings.GROQ_API_KEY,
        "llm_provider": settings.AI_LLM_PROVIDER,
        "llm_model_groq": settings.AI_LLM_MODEL_GROQ,
        "llm_model_openai": settings.AI_LLM_MODEL_OPENAI,
        "max_llm_tokens": settings.AI_LLM_MAX_TOKENS,
        "llm_temperature": settings.AI_LLM_TEMPERATURE,
        "asr_model": settings.AI_ASR_MODEL,
        "asr_sample_rate": settings.AI_ASR_SAMPLE_RATE,
        "tts_model": settings.AI_TTS_MODEL,
        "tts_voice": settings.AI_TTS_VOICE,
        "tts_sample_rate": settings.AI_TTS_SAMPLE_RATE,
        "tts_chunk_ms": settings.AI_TTS_CHUNK_MS,
        "silence_threshold": settings.AI_SILENCE_THRESHOLD,
        "silence_duration_ms": settings.AI_SILENCE_DURATION_MS,
    }
