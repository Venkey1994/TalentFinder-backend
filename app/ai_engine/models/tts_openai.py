"""OpenAI TTS - Fast cloud-based text-to-speech."""

import os
from openai import AsyncOpenAI
from typing import AsyncIterator
import time


class OpenAITTS:
    """
    OpenAI TTS - Very fast (~1-2 seconds for most text).

    Voices: alloy, echo, fable, onyx, nova, shimmer
    """

    def __init__(
        self,
        api_key: str = None,
        voice: str = "coral",
        model: str = "gpt-4o-mini-tts",
        sample_rate: int = 24000,
        chunk_duration_ms: int = 250,
        instructions: str = "Speak at a slow, measured pace — never rush. Clear, professional, and warm tone as a friendly AI interviewer. Pause naturally between sentences.",
        **kwargs,
    ):
        self.api_key = api_key or os.getenv("OPENAI_API_KEY")
        self.voice = voice
        self.model = model
        self.sample_rate = sample_rate
        self.chunk_duration_ms = chunk_duration_ms
        self.samples_per_chunk = int(sample_rate * chunk_duration_ms / 1000)
        self.instructions = instructions
        self.client = None

    async def load(self) -> None:
        """Initialize OpenAI client."""
        if not self.api_key:
            print("Warning: OPENAI_API_KEY not set for TTS")
            return

        try:
            import httpx
            http_client = httpx.AsyncClient()
            self.client = AsyncOpenAI(api_key=self.api_key, http_client=http_client)
        except Exception as e:
            print(f"Warning: Could not create custom http_client: {e}")
            self.client = AsyncOpenAI(api_key=self.api_key, max_retries=0)

        print(f"OpenAI TTS ready (voice: {self.voice}, model: {self.model})")

    def get_instructions_for_language(self, language: str = None) -> str:
        """Get TTS instructions with optional language override."""
        if language and language != "English":
            return f"Speak in {language} with a clear, professional, and conversational tone as a friendly AI interviewer."
        return self.instructions

    async def synthesize_streaming(self, text: str, language: str = None) -> AsyncIterator[bytes]:
        """Synthesize text and yield PCM audio chunks as they stream from the API."""
        if not text.strip():
            return

        if not self.client:
            return

        effective_instructions = self.get_instructions_for_language(language)
        start_time = time.time()
        chunk_size = self.samples_per_chunk * 2  # 2 bytes per int16 sample
        buffer = bytearray()
        chunk_count = 0
        total_bytes = 0

        try:
            async with self.client.audio.speech.with_streaming_response.create(
                model=self.model,
                voice=self.voice,
                input=text,
                instructions=effective_instructions,
                response_format="pcm",
            ) as response:
                async for raw_chunk in response.iter_bytes():
                    buffer.extend(raw_chunk)
                    total_bytes += len(raw_chunk)

                    # Yield aligned PCM chunks as soon as we have enough data
                    while len(buffer) >= chunk_size:
                        chunk_count += 1
                        yield bytes(buffer[:chunk_size])
                        buffer = buffer[chunk_size:]

            # Yield any remaining bytes
            if buffer:
                chunk_count += 1
                yield bytes(buffer)

            elapsed = time.time() - start_time
            print(f"[TTS] Streamed {chunk_count} chunks ({total_bytes} bytes) in {elapsed:.2f}s")

        except Exception as e:
            print(f"TTS Error: {type(e).__name__}: {e}")
            raise

    async def synthesize_full(self, text: str, language: str = None) -> bytes:
        """Synthesize text to complete audio."""
        if not text.strip() or not self.client:
            return b""

        effective_instructions = self.get_instructions_for_language(language)
        response = await self.client.audio.speech.create(
            model=self.model,
            voice=self.voice,
            input=text,
            instructions=effective_instructions,
            response_format="pcm",
            speed=0.85,
        )
        return response.read()

    def get_audio_info(self) -> dict:
        """Get audio format information."""
        return {
            "sample_rate": self.sample_rate,
            "channels": 1,
            "bit_depth": 16,
            "format": "pcm_s16le",
        }

    async def unload(self) -> None:
        """Nothing to unload."""
        pass
