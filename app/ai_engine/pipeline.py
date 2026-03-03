"""High-level streaming pipeline orchestration."""

from typing import Optional, Any

from app.ai_engine.models.deep_agent import DeepInterviewAgent


class StreamingPipeline:
    """
    High-level orchestrator for the ASR -> LLM -> TTS streaming pipeline.

    Manages model lifecycle and provides utility methods.
    Stored on app.state.ai_pipeline at startup.
    """

    def __init__(self, settings):
        self.settings = settings
        self.asr: Optional[Any] = None
        self.llm: Optional[DeepInterviewAgent] = None
        self.tts: Optional[Any] = None
        self.noise_filter: Optional[Any] = None
        self._initialized = False

    async def initialize(self) -> None:
        """Initialize and preload all models."""
        if self._initialized:
            return

        print("Initializing AI Interview streaming pipeline...")

        # Initialize ASR (OpenAI Whisper)
        from app.ai_engine.models.asr_openai import OpenAIASR
        print(f"Using OpenAI ASR: {self.settings.AI_ASR_MODEL}")
        self.asr = OpenAIASR(
            api_key=self.settings.OPENAI_API_KEY,
            model=self.settings.AI_ASR_MODEL,
            sample_rate=self.settings.AI_ASR_SAMPLE_RATE,
            language="en",  # Default; overridden per-call via transcribe_final(language=...)
        )
        await self.asr.load()

        # Initialize TTS (OpenAI)
        from app.ai_engine.models.tts_openai import OpenAITTS
        print(f"Using OpenAI TTS: {self.settings.AI_TTS_MODEL}")
        self.tts = OpenAITTS(
            api_key=self.settings.OPENAI_API_KEY,
            model=self.settings.AI_TTS_MODEL,
            voice=self.settings.AI_TTS_VOICE,
            sample_rate=self.settings.AI_TTS_SAMPLE_RATE,
            chunk_duration_ms=self.settings.AI_TTS_CHUNK_MS,
        )
        await self.tts.load()

        # Initialize LLM client (DeepAgent — OpenAI gpt-4o-mini)
        print(f"Initializing DeepAgent: {self.settings.AI_LLM_MODEL_OPENAI}")
        self.llm = DeepInterviewAgent(
            openai_api_key=self.settings.OPENAI_API_KEY,
            model_id=self.settings.AI_LLM_MODEL_OPENAI,
            max_tokens=self.settings.AI_LLM_MAX_TOKENS,
            temperature=self.settings.AI_LLM_TEMPERATURE,
        )

        # Initialize Noise Filter (DeepFilterNet) — optional, non-fatal
        if getattr(self.settings, 'AI_NOISE_SUPPRESSION_ENABLED', False):
            try:
                from app.ai_engine.models.noise_filter import DeepFilterNoise
                print("Loading DeepFilterNet noise suppression...")
                self.noise_filter = DeepFilterNoise(sample_rate=self.settings.AI_ASR_SAMPLE_RATE)
                await self.noise_filter.load()
                if self.noise_filter._loaded:
                    self.asr.noise_filter = self.noise_filter
                else:
                    self.noise_filter = None
            except Exception as e:
                print(f"[Pipeline] Noise suppression unavailable: {e}")
                self.noise_filter = None

        self._initialized = True
        print("AI Interview pipeline ready!")

    async def shutdown(self) -> None:
        """Cleanup and release resources."""
        print("Shutting down AI Interview pipeline...")

        if self.noise_filter:
            await self.noise_filter.unload()
        if self.asr:
            await self.asr.unload()
        if self.tts:
            await self.tts.unload()

        self._initialized = False
        print("AI Interview pipeline shutdown complete")

    def is_ready(self) -> bool:
        """Check if pipeline is ready for processing."""
        return self._initialized and self.asr and self.llm and self.tts

    def get_audio_config(self) -> dict:
        """Get audio configuration for client."""
        return {
            "asr": {
                "sample_rate": self.settings.AI_ASR_SAMPLE_RATE,
                "chunk_ms": self.settings.AI_ASR_CHUNK_MS,
                "format": "pcm_s16le",
                "channels": 1,
            },
            "tts": {
                "sample_rate": self.settings.AI_TTS_SAMPLE_RATE,
                "chunk_ms": self.settings.AI_TTS_CHUNK_MS,
                "format": "pcm_s16le",
                "channels": 1,
            },
        }
