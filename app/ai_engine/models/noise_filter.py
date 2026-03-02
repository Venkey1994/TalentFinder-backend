"""DeepFilterNet noise suppression wrapper for AI interview audio."""

import asyncio
import numpy as np


class DeepFilterNoise:
    """
    Wraps DeepFilterNet to denoise audio before ASR transcription.

    DeepFilterNet operates at 48 kHz internally, so we resample
    16 kHz input up to 48 kHz, run enhancement, then resample back.
    """

    def __init__(self, sample_rate: int = 16000):
        self.sample_rate = sample_rate
        self.df_model = None
        self.df_state = None
        self._loaded = False

    async def load(self) -> None:
        """Load DeepFilterNet model in a thread to avoid blocking the event loop."""
        if self._loaded:
            return

        try:
            def _load():
                from df.enhance import init_df
                return init_df()

            self.df_model, self.df_state, _ = await asyncio.to_thread(_load)
            self._loaded = True
            print("DeepFilterNet loaded")
        except (ImportError, ModuleNotFoundError) as e:
            print(f"[NoiseFilter] DeepFilterNet not available ({e}), noise suppression disabled")
            self._loaded = False

    def denoise(self, audio: np.ndarray, sample_rate: int = 16000) -> np.ndarray:
        """Denoise a float32 audio array.

        1. Resample 16 kHz -> 48 kHz (DeepFilterNet native rate)
        2. Run enhance()
        3. Resample 48 kHz -> 16 kHz
        4. Return cleaned audio (same shape/dtype as input)
        """
        if not self._loaded or len(audio) == 0:
            return audio

        from df.enhance import enhance
        import torch

        df_sr = self.df_state.sr()  # DeepFilterNet native sample rate (48000)

        # Resample to DeepFilterNet native rate if needed
        if sample_rate != df_sr:
            num_samples_out = int(len(audio) * df_sr / sample_rate)
            audio_48k = np.interp(
                np.linspace(0, len(audio) - 1, num_samples_out),
                np.arange(len(audio)),
                audio,
            ).astype(np.float32)
        else:
            audio_48k = audio

        # DeepFilterNet expects a torch tensor of shape (channels, samples)
        audio_tensor = torch.from_numpy(audio_48k).unsqueeze(0)
        enhanced_tensor = enhance(self.df_model, self.df_state, audio_tensor)
        enhanced_48k = enhanced_tensor.squeeze(0).numpy()

        # Resample back to original rate
        if sample_rate != df_sr:
            num_samples_back = int(len(enhanced_48k) * sample_rate / df_sr)
            enhanced = np.interp(
                np.linspace(0, len(enhanced_48k) - 1, num_samples_back),
                np.arange(len(enhanced_48k)),
                enhanced_48k,
            ).astype(np.float32)
        else:
            enhanced = enhanced_48k

        return enhanced

    async def denoise_async(self, audio: np.ndarray, sample_rate: int = 16000) -> np.ndarray:
        """Run denoise in a thread pool (CPU-bound work)."""
        return await asyncio.to_thread(self.denoise, audio, sample_rate)

    async def unload(self) -> None:
        """Release model resources."""
        self.df_model = None
        self.df_state = None
        self._loaded = False
        print("DeepFilterNet unloaded")
