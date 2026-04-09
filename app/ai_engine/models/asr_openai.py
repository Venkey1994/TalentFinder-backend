"""OpenAI ASR - Cloud-based speech recognition using Whisper API."""

import asyncio
import os
import io
import re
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

    # Minimum duration (seconds) below which we skip ASR entirely.
    # 0.8s: rejects pure noise bursts (< 800ms) while accepting short answers
    # like "Yes" (0.3s speech + 0.8s silence = 1.1s total — passes this check).
    MIN_AUDIO_SECONDS = 0.8

    # Minimum overall RMS energy.  Near-silent audio → Whisper hallucinates.
    # 0.003 ≈ -50 dBFS — typical background-noise floor.
    MIN_RMS_ENERGY = 0.003

    # Speech content detection (20ms frames).
    # The frontend VAD uses mean-abs > 0.005 (≈ RMS 0.006) to confirm speech before
    # sending audio.  This threshold must be LOWER than the frontend's effective RMS
    # so that audio the frontend already confirmed as speech is not rejected here.
    # 0.004 ≈ -48 dBFS — well below typical voiced speech (0.02–0.15 RMS) but
    # above true silence and most ambient noise.
    _SPEECH_FRAME_RMS = 0.004

    # Minimum fraction of 20ms frames that must exceed _SPEECH_FRAME_RMS.
    # 8% ≈ 160ms of voice in a 2s clip — accepts brief answers while rejecting
    # recordings that are almost entirely silence or low-level ambient noise.
    _MIN_SPEECH_FRAME_RATIO = 0.08

    # Known Whisper hallucination patterns: phrases it invents on silent/short audio.
    _HALLUCINATION_PATTERNS = [
        re.compile(r"^\s*$"),                                       # empty / whitespace only
        re.compile(r"^(uh+|um+|hmm+|mm+|oh+|ah+|er+|huh+)[.!?]?\s*$", re.I),
        re.compile(r"^(thanks?|thank you(?: so much)?)[.!?]?\s*$", re.I),
        re.compile(r"^(yes|no|yeah|yep|nope|okay|ok|sure|right|alright)[.!?]?\s*$", re.I),
        re.compile(r"^(bye|goodbye|see you(?: later)?)[.!?]?\s*$", re.I),
        re.compile(r"^\[.*\]\s*$"),                                 # [Music], [Applause], etc.
        re.compile(r"(subtitles|captions).*amara", re.I),
        re.compile(r"thank you for (watching|listening)", re.I),
        re.compile(r"please (like|subscribe|follow)", re.I),
        # Whisper frequently produces this exact phrase on silent interview audio
        re.compile(r"interview\s+for\s+\w+.*role", re.I),
        re.compile(r"^(transcribed|translated)\s+by", re.I),
        # Whisper echoes its own prompt text — catch these even if no prompt is sent,
        # as a defence against cached/stale prompt state in the API or future regressions.
        re.compile(r"^interview\s+conversation[.,]?\s*$", re.I),
        re.compile(r"^transcribe\s+in\s+english", re.I),
        re.compile(r"^the\s+candidate\s+may\s+mix\s+languages", re.I),
        # NOTE: interview/CV phrases like "proficient in programming", "years of experience",
        # "software engineer" etc. are intentionally NOT filtered here — they are valid
        # candidate speech. Near-silent/ambient audio is already rejected upstream by
        # _is_meaningful_audio() (RMS + speech-frame checks) before this runs.
    ]

    def _is_meaningful_audio(self, audio: np.ndarray) -> tuple[bool, str]:
        """Return (ok, reason) — False if audio is too short, silent, or lacks speech content."""
        duration = len(audio) / self.sample_rate
        if duration < self.MIN_AUDIO_SECONDS:
            return False, f"too short ({duration:.2f}s < {self.MIN_AUDIO_SECONDS}s)"

        # Overall energy check
        rms = float(np.sqrt(np.mean(audio ** 2))) if len(audio) > 0 else 0.0
        if rms < self.MIN_RMS_ENERGY:
            return False, f"near-silent (RMS {rms:.5f} < {self.MIN_RMS_ENERGY})"

        # Speech-content check: split into 20ms frames, count those with speech-level
        # energy.  Ambient-noise recordings have uniformly low frame RMS; real speech
        # produces bursts clearly above the noise floor.
        frame_size = int(self.sample_rate * 0.02)  # 20ms frames
        if frame_size > 0:
            n_frames = len(audio) // frame_size
            if n_frames > 0:
                speech_frames = sum(
                    1 for i in range(n_frames)
                    if float(np.sqrt(np.mean(audio[i * frame_size:(i + 1) * frame_size] ** 2)))
                    > self._SPEECH_FRAME_RMS
                )
                speech_ratio = speech_frames / n_frames
                if speech_ratio < self._MIN_SPEECH_FRAME_RATIO:
                    return False, (
                        f"insufficient speech content "
                        f"({speech_ratio:.1%} speech frames < {self._MIN_SPEECH_FRAME_RATIO:.0%})"
                    )

        return True, ""

    def _is_hallucination(self, text: str) -> bool:
        """Return True if the transcript looks like a Whisper hallucination."""
        t = text.strip()
        if len(t) < 3:
            return True
        words = t.split()
        if len(words) < 2:
            return True
        for pattern in self._HALLUCINATION_PATTERNS:
            if pattern.search(t):
                return True
        return False

    async def _transcribe_audio(self, audio: np.ndarray, language: str = None, prompt: str = None) -> str:
        """Transcribe audio array using OpenAI API. Language and prompt can be overridden per-call."""
        if not self.client:
            print("ASR: OpenAI client not initialized")
            return ""

        if len(audio) == 0:
            return ""

        # Pre-flight: reject audio that is too short or near-silent.
        # These clips reliably cause Whisper to hallucinate filler phrases.
        ok, reason = self._is_meaningful_audio(audio)
        if not ok:
            print(f"ASR: Skipping transcription — {reason}")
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

            # No prompt is sent to Whisper.
            # The Whisper `prompt` parameter primes the decoder's context window and
            # causes the model to regurgitate prompt tokens verbatim when audio is
            # ambiguous or near-silent.  Any text we put here — including innocuous
            # phrases like "Interview conversation" — will occasionally appear in the
            # transcript as a hallucination.  The language= parameter already locks
            # the output language; a prompt gives no additional accuracy benefit for
            # short conversational speech and the echo risk outweighs any upside.
            response = await asyncio.wait_for(
                self.client.audio.transcriptions.create(
                    model=self.model,
                    file=audio_file,
                    language=effective_language,
                    response_format="text",
                ),
                timeout=30.0,  # 30s timeout — prevents hanging
            )

            text = response.strip() if isinstance(response, str) else ""
            print(f"ASR: Transcribed: {text[:100]}...")

            # Post-flight: discard known hallucination phrases
            if text and self._is_hallucination(text):
                print(f"ASR: Discarding hallucination: {text[:80]!r}")
                return ""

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
        """Transcribe a complete audio turn.

        When audio_bytes is provided (the normal per-turn path), those bytes are
        transcribed directly WITHOUT touching the shared _audio_buffer.  This makes
        the method safe for concurrent sessions that share the same OpenAIASR
        singleton — each session's audio is fully self-contained in its local
        bytearray and never mingles with another session's data.

        The _audio_buffer is only used by transcribe_streaming() for incremental
        chunk accumulation (not used in the current pipeline).  It is always cleared
        at the end of this method so stale data can never bleed into the next call.
        """
        # Always clear the shared buffer first — prevents stale data from a previous
        # turn (e.g. a call that was cancelled before reaching the reset below) from
        # being included in this transcription.
        self._audio_buffer = np.array([], dtype=np.float32)

        if audio_bytes:
            audio = self._bytes_to_array(audio_bytes)
        else:
            # No bytes provided — nothing to transcribe
            yield ASRResult(text="", is_final=True)
            return

        # Denoise before transcription if noise filter is available
        audio_to_transcribe = audio
        if self.noise_filter and self.noise_filter._loaded:
            print(f"ASR: Denoising {len(audio_to_transcribe)/self.sample_rate:.2f}s of audio...")
            audio_to_transcribe = await self.noise_filter.denoise_async(
                audio_to_transcribe, self.sample_rate
            )

        text = await self._transcribe_audio(audio_to_transcribe, language=language, prompt=prompt)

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
