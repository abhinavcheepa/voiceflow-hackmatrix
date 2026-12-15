"""Unified neural audio codec interface & adapters (SNAC 24kHz, DAC 24kHz, Mimi 24kHz).

Every codec returns integer token tensors / arrays of unified shape ``[K, T]`` where
``K == num_codebooks`` and ``T`` is the frame count at ``frame_rate_hz``.

SNAC Multi-Rate ``[K, T]`` Arrangement
--------------------------------------
``hubertsiuzdak/snac_24khz`` uses residual quantizers at ``vq_strides = [4, 2, 1]`` on a
base 46.875 Hz latent grid (24,000 Hz / 512 downsample):
  - Level 0 (coarse): ~11.72 Hz  (``T_c`` frames)
  - Level 1 (mid):    ~23.44 Hz  (``2 * T_c`` frames)
  - Level 2 (fine):   ~46.88 Hz  (``4 * T_c`` frames)

For our non-autoregressive masked-token model, SNACCodecAdapter exposes two lossless
arrangements preserving exact round-trip decoding:

1. ``layout_mode="grouped_12hz"`` (default, ``K = 7``, ``frame_rate_hz = 11.71875 Hz``):
   Each coarse timestep ``t`` packs one aligned group of 7 codes:
   ``[c0[t], c1[2t], c1[2t+1], c2[4t], c2[4t+1], c2[4t+2], c2[4t+3]]``.
   - Model cost: ``T`` shrinks by **4x** vs fine rate (``16x`` cheaper self-attention
     on a 10–20 s sequence), at the cost of ``7`` parallel output linear heads
     (compared to ``3``) and summing 7 codebook embeddings per frame.
2. ``layout_mode="upsampled_47hz"`` (``K = 3``, ``frame_rate_hz = 46.875 Hz``):
   Coarse/mid streams are repeated via ``repeat_interleave(4)`` / ``repeat_interleave(2)``
   into ``[3, 4 * T_c]``; decoding subsamples ``c0[:, ::4]`` and ``c1[:, ::2]``.
   - Model cost: ``3`` small output heads, but ``4x`` longer transformer sequence.
"""

from __future__ import annotations

import abc
import math
from typing import Dict, List, Optional, Sequence, Tuple, Union

import numpy as np
import torch
from scipy.signal import resample_poly

AudioArray = Union[np.ndarray, torch.Tensor]

SNAC_BASE_STRIDE = 512
SNAC_COARSE_STRIDE = SNAC_BASE_STRIDE * 4  # 2048 samples per coarse frame


def _to_mono_numpy(wav: AudioArray, orig_sr: int, target_sr: int) -> np.ndarray:
    """Convert waveform array/tensor to mono float32 resampled to target_sr."""
    if isinstance(wav, torch.Tensor):
        arr = wav.detach().cpu().float().numpy()
    else:
        arr = np.asarray(wav, dtype=np.float32)

    if arr.ndim == 2:
        # Handle [C, N] or [N, C] cleanly by averaging smaller channel axis.
        arr = arr.mean(axis=0) if arr.shape[0] <= arr.shape[1] else arr.mean(axis=1)
    elif arr.ndim != 1:
        raise ValueError(f"Expected 1D or 2D waveform, got shape {arr.shape}")

    if orig_sr <= 0:
        raise ValueError(f"orig_sr must be positive, got {orig_sr}")
    if orig_sr != target_sr and arr.size > 0:
        divisor = math.gcd(orig_sr, target_sr)
        arr = resample_poly(arr, target_sr // divisor, orig_sr // divisor)
    return arr.astype(np.float32, copy=False)


def _pad_multiple(samples: np.ndarray, multiple: int) -> Tuple[np.ndarray, int]:
    """Pad waveform cleanly at the end so encoder strides divide sample count."""
    orig_len = samples.size
    rem = orig_len % multiple
    if rem == 0:
        return samples, orig_len
    pad = multiple - rem
    return np.pad(samples, (0, pad), mode="constant"), orig_len


def pack_snac_levels(
    levels: Sequence[torch.Tensor],
    layout_mode: str = "grouped_12hz",
) -> torch.Tensor:
    """Arrange SNAC hierarchical codes ``[c0(T), c1(2T), c2(4T)]`` into ``[K, T_out]``."""
    if len(levels) != 3:
        raise ValueError(f"SNAC expects 3 codebook levels, got {len(levels)}")
    c0, c1, c2 = (lvl.squeeze(0).long() for lvl in levels)
    t_c = c0.shape[-1]
    if c1.shape[-1] != 2 * t_c or c2.shape[-1] != 4 * t_c:
        raise ValueError(
            f"Incompatible SNAC level lengths: {[int(c0.shape[-1]), int(c1.shape[-1]), int(c2.shape[-1])]}"
        )

    if layout_mode == "grouped_12hz":
        c1_pairs = c1.view(t_c, 2).transpose(0, 1)  # [2, T_c]
        c2_quads = c2.view(t_c, 4).transpose(0, 1)  # [4, T_c]
        return torch.cat([c0.unsqueeze(0), c1_pairs, c2_quads], dim=0)  # [7, T_c]

    if layout_mode == "upsampled_47hz":
        c0_up = c0.repeat_interleave(4)
        c1_up = c1.repeat_interleave(2)
        return torch.stack([c0_up, c1_up, c2], dim=0)  # [3, 4*T_c]

    raise ValueError(f"Unsupported SNAC layout_mode '{layout_mode}'")


def unpack_snac_levels(
    tokens: torch.Tensor,
    layout_mode: str = "grouped_12hz",
) -> List[torch.Tensor]:
    """Invert ``pack_snac_levels`` back into ``[[1, T_c], [1, 2*T_c], [1, 4*T_c]]``."""
    if tokens.ndim != 2:
        raise ValueError(f"Expected 2D [K, T] tokens, got shape {tuple(tokens.shape)}")

    if layout_mode == "grouped_12hz":
        if tokens.shape[0] != 7:
            raise ValueError(f"grouped_12hz requires K=7 rows, got {tokens.shape[0]}")
        t_c = tokens.shape[1]
        c0 = tokens[0].unsqueeze(0)
        c1 = tokens[1:3].transpose(0, 1).reshape(1, 2 * t_c)
        c2 = tokens[3:7].transpose(0, 1).reshape(1, 4 * t_c)
        return [c0.long(), c1.long(), c2.long()]

    if layout_mode == "upsampled_47hz":
        if tokens.shape[0] != 3:
            raise ValueError(f"upsampled_47hz requires K=3 rows, got {tokens.shape[0]}")
        t_fine = tokens.shape[1]
        if t_fine % 4 != 0:
            raise ValueError(f"upsampled_47hz frame count {t_fine} must be divisible by 4")
        c0 = tokens[0, ::4].unsqueeze(0)
        c1 = tokens[1, ::2].unsqueeze(0)
        c2 = tokens[2].unsqueeze(0)
        return [c0.long(), c1.long(), c2.long()]

    raise ValueError(f"Unsupported SNAC layout_mode '{layout_mode}'")


class AudioCodec(abc.ABC):
    """Common interface for neural audio codecs producing uniform ``[K, T]`` discrete tokens."""

    name: str
    licence: str
    layout_mode: str = "uniform"

    @property
    @abc.abstractmethod
    def sample_rate(self) -> int: ...

    @property
    @abc.abstractmethod
    def frame_rate_hz(self) -> float: ...

    @property
    @abc.abstractmethod
    def num_codebooks(self) -> int: ...

    @property
    @abc.abstractmethod
    def codebook_size(self) -> int: ...

    @property
    def tokens_per_second(self) -> float:
        return float(self.num_codebooks) * float(self.frame_rate_hz)

    def validate_tokens(self, tokens: AudioArray) -> torch.Tensor:
        """Verify shape ``[K, T]`` and token index range ``[0, codebook_size - 1]``."""
        t = tokens.detach() if isinstance(tokens, torch.Tensor) else torch.as_tensor(tokens)
        if t.ndim != 2:
            raise ValueError(f"{self.name}: expected 2D [K, T] tokens, got shape {tuple(t.shape)}")
        if int(t.shape[0]) != int(self.num_codebooks):
            raise ValueError(
                f"{self.name}: expected K={self.num_codebooks} codebooks, got {int(t.shape[0])}"
            )
        if t.numel() > 0:
            min_v = int(t.min().item())
            max_v = int(t.max().item())
            if min_v < 0 or max_v >= self.codebook_size:
                raise ValueError(
                    f"{self.name}: token values [{min_v}, {max_v}] out of range [0, {self.codebook_size - 1}]"
                )
        return t.long()

    @abc.abstractmethod
    def encode(self, wav: AudioArray, sr: int) -> np.ndarray:
        """Encode mono/stereo audio to ``int32`` tokens of shape ``[K, T]``."""

    @abc.abstractmethod
    def decode(self, tokens: AudioArray) -> np.ndarray:
        """Decode ``[K, T]`` tokens back to 1D ``float32`` waveform at ``self.sample_rate``."""

    def info(self) -> Dict[str, object]:
        return {
            "name": self.name,
            "licence": self.licence,
            "layout_mode": self.layout_mode,
            "sample_rate": self.sample_rate,
            "frame_rate_hz": round(self.frame_rate_hz, 4),
            "num_codebooks": self.num_codebooks,
            "codebook_size": self.codebook_size,
            "tokens_per_second": round(self.tokens_per_second, 2),
        }


class SNACCodecAdapter(AudioCodec):
    """Adapter for MIT-licensed ``hubertsiuzdak/snac_24khz``."""

    name = "snac"
    licence = "MIT"

    def __init__(
        self,
        num_codebooks: Optional[int] = None,
        device: str = "cpu",
        layout_mode: str = "grouped_12hz",
        repo_id: str = "hubertsiuzdak/snac_24khz",
        model: Optional[object] = None,
    ) -> None:
        if layout_mode not in {"grouped_12hz", "upsampled_47hz"}:
            raise ValueError(f"Unknown SNAC layout_mode '{layout_mode}'")
        expected_k = 7 if layout_mode == "grouped_12hz" else 3
        if num_codebooks is not None and num_codebooks != expected_k:
            raise ValueError(
                f"SNAC layout '{layout_mode}' exposes fixed K={expected_k} packed rows, got {num_codebooks}"
            )
        self.layout_mode = layout_mode
        self._num_codebooks = expected_k
        self.device = device
        self.repo_id = repo_id
        self._model = model

    def _load(self):
        if self._model is None:
            from snac import SNAC

            self._model = SNAC.from_pretrained(self.repo_id).eval().to(self.device)
        return self._model

    @property
    def sample_rate(self) -> int:
        return 24000

    @property
    def frame_rate_hz(self) -> float:
        return (24000.0 / SNAC_COARSE_STRIDE) if self.layout_mode == "grouped_12hz" else (24000.0 / SNAC_BASE_STRIDE)

    @property
    def num_codebooks(self) -> int:
        return self._num_codebooks

    @property
    def codebook_size(self) -> int:
        return 4096

    def encode(self, wav: AudioArray, sr: int) -> np.ndarray:
        mono = _to_mono_numpy(wav, orig_sr=sr, target_sr=self.sample_rate)
        padded, _ = _pad_multiple(mono, SNAC_COARSE_STRIDE)
        model = self._load()
        tensor = torch.from_numpy(padded).unsqueeze(0).unsqueeze(0).to(self.device)
        with torch.inference_mode():
            codes = model.encode(tensor)
        packed = pack_snac_levels(codes, layout_mode=self.layout_mode)
        return self.validate_tokens(packed).cpu().numpy().astype(np.int32, copy=False)

    def decode(self, tokens: AudioArray) -> np.ndarray:
        t = self.validate_tokens(tokens).to(self.device)
        levels = [lvl.to(self.device) for lvl in unpack_snac_levels(t, layout_mode=self.layout_mode)]
        model = self._load()
        with torch.inference_mode():
            recon = model.decode(levels)
        return recon.squeeze().detach().cpu().float().numpy()


class DACCodecAdapter(AudioCodec):
    """Adapter for MIT-licensed Descript Audio Codec 24 kHz with RVQ truncation ``K``."""

    name = "dac"
    licence = "MIT"
    layout_mode = "uniform"

    def __init__(
        self,
        num_codebooks: int = 32,
        device: str = "cpu",
        model: Optional[object] = None,
    ) -> None:
        if not 1 <= num_codebooks <= 32:
            raise ValueError(f"DAC 24kHz supports 1..32 codebooks, got {num_codebooks}")
        self._num_codebooks = int(num_codebooks)
        self.device = device
        self._model = model

    def _load(self):
        if self._model is None:
            import dac

            weights_path = dac.utils.download(model_type="24khz")
            self._model = dac.DAC.load(weights_path).eval().to(self.device)
        return self._model

    @property
    def sample_rate(self) -> int:
        return 24000

    @property
    def frame_rate_hz(self) -> float:
        return 75.0  # 24000 / 320 hop_length

    @property
    def num_codebooks(self) -> int:
        return self._num_codebooks

    @property
    def codebook_size(self) -> int:
        return 1024

    def encode(self, wav: AudioArray, sr: int) -> np.ndarray:
        mono = _to_mono_numpy(wav, orig_sr=sr, target_sr=self.sample_rate)
        padded, _ = _pad_multiple(mono, 320)
        model = self._load()
        tensor = torch.from_numpy(padded).unsqueeze(0).unsqueeze(0).to(self.device)
        with torch.inference_mode():
            # DAC encode returns (z, codes[B, n_codebooks, T], latents, commitment_loss, codebook_loss)
            _z, codes, *_rest = model.encode(tensor)
        sliced = codes[0, : self.num_codebooks, :].contiguous()
        return self.validate_tokens(sliced).cpu().numpy().astype(np.int32, copy=False)

    def decode(self, tokens: AudioArray) -> np.ndarray:
        t = self.validate_tokens(tokens).unsqueeze(0).to(self.device)
        model = self._load()
        with torch.inference_mode():
            z_q, *_ = model.quantizer.from_codes(t)
            recon = model.decode(z_q)
        return recon.squeeze().detach().cpu().float().numpy()


class MimiCodecAdapter(AudioCodec):
    """Adapter for CC-BY-4.0 Kyutai Mimi 24 kHz streaming codec (12.5 Hz, up to 32 codebooks)."""

    name = "mimi"
    licence = "CC-BY-4.0"
    layout_mode = "uniform"

    def __init__(
        self,
        num_codebooks: int = 8,
        device: str = "cpu",
        repo_id: str = "kyutai/mimi",
        model: Optional[object] = None,
    ) -> None:
        if not 1 <= num_codebooks <= 32:
            raise ValueError(f"Mimi 24kHz supports 1..32 codebooks, got {num_codebooks}")
        self._num_codebooks = int(num_codebooks)
        self.device = device
        self.repo_id = repo_id
        self._model = model

    def _load(self):
        if self._model is None:
            from transformers import MimiModel

            self._model = MimiModel.from_pretrained(self.repo_id).eval().to(self.device)
        return self._model

    @property
    def sample_rate(self) -> int:
        return 24000

    @property
    def frame_rate_hz(self) -> float:
        return 12.5  # 24000 / 1920 hop_length

    @property
    def num_codebooks(self) -> int:
        return self._num_codebooks

    @property
    def codebook_size(self) -> int:
        return 2048

    def encode(self, wav: AudioArray, sr: int) -> np.ndarray:
        mono = _to_mono_numpy(wav, orig_sr=sr, target_sr=self.sample_rate)
        padded, _ = _pad_multiple(mono, 1920)
        model = self._load()
        tensor = torch.from_numpy(padded).unsqueeze(0).unsqueeze(0).to(self.device)
        with torch.inference_mode():
            out = model.encode(tensor, num_quantizers=self.num_codebooks)
            codes = out.audio_codes if hasattr(out, "audio_codes") else out[0]
        sliced = codes[0, : self.num_codebooks, :].contiguous()
        return self.validate_tokens(sliced).cpu().numpy().astype(np.int32, copy=False)

    def decode(self, tokens: AudioArray) -> np.ndarray:
        t = self.validate_tokens(tokens).unsqueeze(0).to(self.device)
        model = self._load()
        with torch.inference_mode():
            out = model.decode(t)
            audio = out.audio_values if hasattr(out, "audio_values") else out[0]
        return audio.squeeze().detach().cpu().float().numpy()


_CODEC_REGISTRY = {
    "snac": SNACCodecAdapter,
    "dac": DACCodecAdapter,
    "mimi": MimiCodecAdapter,
}


def list_supported_codecs() -> Tuple[str, ...]:
    """Return approved commercial-permissive codec identifiers."""
    return tuple(sorted(_CODEC_REGISTRY))


def build_codec(
    name: str,
    num_codebooks: Optional[int] = None,
    device: str = "cpu",
    layout_mode: str = "grouped_12hz",
) -> AudioCodec:
    """Instantiate an approved AudioCodec adapter by name."""
    key = name.strip().lower()
    if key not in _CODEC_REGISTRY:
        raise ValueError(f"Unsupported codec '{name}'. Supported: {list_supported_codecs()}")
    if key == "snac":
        return SNACCodecAdapter(num_codebooks=num_codebooks, device=device, layout_mode=layout_mode)
    if key == "dac":
        return DACCodecAdapter(num_codebooks=num_codebooks or 32, device=device)
    return MimiCodecAdapter(num_codebooks=num_codebooks or 8, device=device)
