"""OpenAI ASR - Cloud-based speech recognition using Whisper API."""

import asyncio
import os
import io
import wave
import numpy as np
from openai import AsyncOpenAI
from typing import AsyncIterator, Optional
from dataclasses import dataclass


@dataclass
class ASRResult:
    """ASR transcription result."""
    text: str
    is_final: bool
    confidence: float = 1.0


class OpenAIASR:
    """
    OpenAI ASR using Whisper API.

    Buffers audio chunks and transcribes using OpenAI's Whisper model.
    Compatible with the StreamingASR interface.
    """

    def __init__(
        self,
        api_key: str = None,
        model: str = None,
        sample_rate: int = 16000,
        language: str = "en",
        **kwargs,
    ):
        self.api_key = api_key or os.getenv("OPENAI_API_KEY")

        if not model:
            raise ValueError("ASR model must be explicitly specified in config (e.g., gpt-4o-mini-transcribe-2025-03-20)")

        self.model = model
        self.sample_rate = sample_rate
        self.language = language
        self.client = None
        self._loaded = False
        self.noise_filter = None  # Set by pipeline when noise suppression is enabled

        self._audio_buffer = np.array([], dtype=np.float32)

    async def load(self) -> None:
        """Initialize OpenAI client."""
        if self._loaded:
            return

        if not self.api_key:
            raise ValueError("OPENAI_API_KEY not set for ASR")

        try:
            import httpx
            http_client = httpx.AsyncClient()
            self.client = AsyncOpenAI(api_key=self.api_key, http_client=http_client)
        except Exception as e:
            print(f"Warning: Could not create custom http_client: {e}")
            self.client = AsyncOpenAI(api_key=self.api_key, max_retries=0)

        self._loaded = True
        print(f"OpenAI ASR ready (model: {self.model}, language: {self.language})")

    def _bytes_to_array(self, audio_bytes: bytes) -> np.ndarray:
        """Convert raw PCM int16 bytes to float32 numpy array."""
        int16_array = np.frombuffer(audio_bytes, dtype=np.int16)
        float32_array = int16_array.astype(np.float32) / 32768.0
        return float32_array

    def _array_to_wav_bytes(self, audio: np.ndarray) -> bytes:
        """Convert float32 numpy array to WAV format bytes for OpenAI API."""
        int16_audio = (audio * 32767).astype(np.int16)

        wav_buffer = io.BytesIO()
        with wave.open(wav_buffer, 'wb') as wav_file:
            wav_file.setnchannels(1)
            wav_file.setsampwidth(2)
            wav_file.setframerate(self.sample_rate)
            wav_file.writeframes(int16_audio.tobytes())

        wav_buffer.seek(0)
        return wav_buffer.read()

    # Max audio length to send to Whisper (60s) — longer clips hang the API
    MAX_AUDIO_SECONDS = 60

    async def _transcribe_audio(self, audio: np.ndarray, language: str = None, prompt: str = None) -> str:
        """Transcribe audio array using OpenAI API. Language and prompt can be overridden per-call."""
        if not self.client:
            print("ASR: OpenAI client not initialized")
            return ""

        if len(audio) == 0:
            return ""

        # Cap audio length to prevent API hangs on very long recordings
        max_samples = self.MAX_AUDIO_SECONDS * self.sample_rate
        if len(audio) > max_samples:
            duration = len(audio) / self.sample_rate
            print(f"ASR: Trimming {duration:.1f}s audio to last {self.MAX_AUDIO_SECONDS}s")
            audio = audio[-max_samples:]

        try:
            wav_bytes = self._array_to_wav_bytes(audio)

            audio_file = io.BytesIO(wav_bytes)
            audio_file.name = "audio.wav"

            effective_language = language or self.language
            duration = len(audio) / self.sample_rate
            print(f"ASR: Transcribing {duration:.2f}s of audio (language: {effective_language})...")

            # Use caller-supplied prompt if provided, otherwise use a default.
            # A domain-specific prompt dramatically improves recognition of technical terms.
            if prompt:
                transcription_prompt = prompt
            elif effective_language == "en":
                transcription_prompt = "Transcribe in English only. Interview conversation."
            else:
                transcription_prompt = "Transcribe the interview conversation accurately. The candidate may mix languages."

            response = await asyncio.wait_for(
                self.client.audio.transcriptions.create(
                    model=self.model,
                    file=audio_file,
                    language=effective_language,
                    response_format="text",
                    prompt=transcription_prompt,
                ),
                timeout=30.0,  # 30s timeout — prevents hanging
            )

            text = response.strip() if isinstance(response, str) else ""
            print(f"ASR: Transcribed: {text[:100]}...")
            return text

        except asyncio.TimeoutError:
            print(f"ASR: Timed out after 30s — returning empty")
            return ""
        except Exception as e:
            print(f"ASR Error: {type(e).__name__}: {e}")
            return ""

    async def transcribe_streaming(
        self,
        audio_bytes: bytes,
    ) -> AsyncIterator[ASRResult]:
        """Process audio chunk and add to buffer."""
        audio = self._bytes_to_array(audio_bytes)
        self._audio_buffer = np.concatenate([self._audio_buffer, audio])

        yield ASRResult(
            text="",
            is_final=False,
        )

    async def transcribe_final(
        self,
        audio_bytes: Optional[bytes] = None,
        language: str = None,
        prompt: str = None,
    ) -> AsyncIterator[ASRResult]:
        """Process final audio chunk and transcribe the full buffer. Language and prompt can be overridden per-call."""
        if audio_bytes:
            audio = self._bytes_to_array(audio_bytes)
            self._audio_buffer = np.concatenate([self._audio_buffer, audio])

        # Denoise before transcription if noise filter is available
        buffer_to_transcribe = self._audio_buffer
        if self.noise_filter and self.noise_filter._loaded:
            print(f"ASR: Denoising {len(buffer_to_transcribe)/self.sample_rate:.2f}s of audio...")
            buffer_to_transcribe = await self.noise_filter.denoise_async(
                buffer_to_transcribe, self.sample_rate
            )

        text = await self._transcribe_audio(buffer_to_transcribe, language=language, prompt=prompt)

        self._audio_buffer = np.array([], dtype=np.float32)

        yield ASRResult(
            text=text,
            is_final=True,
        )

    def reset_context(self) -> None:
        """Reset the audio buffer for a new utterance."""
        self._audio_buffer = np.array([], dtype=np.float32)

    async def unload(self) -> None:
        """Cleanup resources."""
        self.client = None
        self._audio_buffer = np.array([], dtype=np.float32)
        self._loaded = False
