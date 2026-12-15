"""Reconstruction acoustic distortion, WER, and speaker-similarity helpers."""

from __future__ import annotations

import math
import re
import unicodedata
from typing import Callable, Dict, List, Optional, Tuple

import numpy as np
import torch
import torchaudio
from scipy.signal import resample_poly

_PUNCT_SPACE_RE = re.compile(r"[^\w\s]", re.UNICODE)
_WS_RE = re.compile(r"\s+")


def normalize_for_wer(text: str) -> List[str]:
    """Normalize Indic/Latin text to clean space-separated word tokens for WER."""
    nfc = unicodedata.normalize("NFC", text or "").casefold()
    stripped = _PUNCT_SPACE_RE.sub(" ", nfc)
    collapsed = _WS_RE.sub(" ", stripped).strip()
    return collapsed.split() if collapsed else []


def compute_wer(reference: str, hypothesis: str) -> float:
    """Compute word error rate using Levenshtein distance on normalized words."""
    ref = normalize_for_wer(reference)
    hyp = normalize_for_wer(hypothesis)
    if not ref:
        return 0.0 if not hyp else 1.0

    prev = list(range(len(hyp) + 1))
    for i, r_tok in enumerate(ref, start=1):
        curr = [i]
        for j, h_tok in enumerate(hyp, start=1):
            cost = 0 if r_tok == h_tok else 1
            curr.append(min(curr[-1] + 1, prev[j] + 1, prev[j - 1] + cost))
        prev = curr
    return float(prev[-1]) / float(len(ref))


def multi_res_stft_and_mel_distance(
    ref_wav: np.ndarray,
    recon_wav: np.ndarray,
    sr: int = 24000,
    fft_sizes: Tuple[int, ...] = (512, 1024, 2048),
) -> Tuple[float, float]:
    """Compute multi-resolution STFT loss (SC + log-mag L1) and 80-bin log-mel L1."""
    n = min(ref_wav.size, recon_wav.size)
    if n < 512:
        return 0.0, 0.0

    ref_t = torch.from_numpy(ref_wav[:n].astype(np.float32, copy=False))
    rec_t = torch.from_numpy(recon_wav[:n].astype(np.float32, copy=False))
    eps = 1e-6

    stft_losses: List[float] = []
    for n_fft in fft_sizes:
        if n < n_fft:
            continue
        hop = n_fft // 4
        win = torch.hann_window(n_fft)
        mag_ref = torch.abs(torch.stft(ref_t, n_fft=n_fft, hop_length=hop, window=win, return_complex=True))
        mag_rec = torch.abs(torch.stft(rec_t, n_fft=n_fft, hop_length=hop, window=win, return_complex=True))
        sc = torch.norm(mag_ref - mag_rec, p="fro") / (torch.norm(mag_ref, p="fro") + eps)
        log_l1 = torch.mean(torch.abs(torch.log(mag_ref + eps) - torch.log(mag_rec + eps)))
        stft_losses.append(float((sc + log_l1).item()))

    mel_transform = torchaudio.transforms.MelSpectrogram(
        sample_rate=sr,
        n_fft=1024,
        hop_length=256,
        n_mels=80,
        f_min=20.0,
        f_max=float(sr // 2),
    )
    mel_ref = torch.log(mel_transform(ref_t.unsqueeze(0)) + eps)
    mel_rec = torch.log(mel_transform(rec_t.unsqueeze(0)) + eps)
    mel_l1 = float(torch.mean(torch.abs(mel_ref - mel_rec)).item())
    mean_stft = float(sum(stft_losses) / max(1, len(stft_losses)))
    return mean_stft, mel_l1


def cosine_similarity(a: np.ndarray, b: np.ndarray) -> float:
    """Compute bounded cosine similarity between two speaker vectors."""
    a_v = np.asarray(a, dtype=np.float64).ravel()
    b_v = np.asarray(b, dtype=np.float64).ravel()
    denom = float(np.linalg.norm(a_v) * np.linalg.norm(b_v))
    if denom <= 1e-12:
        return 0.0
    return float(np.clip(np.dot(a_v, b_v) / denom, -1.0, 1.0))


class OpenSpeakerEmbedder:
    """Apache-2.0 open speaker-verification embedder (SpeechBrain ECAPA -> Resemblyzer fallback)."""

    def __init__(self, device: str = "cpu") -> None:
        self.device = device
        self.backend_name: Optional[str] = None
        self._model = None

    def _load(self) -> None:
        if self._model is not None:
            return
        try:
            from speechbrain.inference.speaker import EncoderClassifier

            self._model = EncoderClassifier.from_hparams(
                source="speechbrain/spkrec-ecapa-voxceleb",
                run_opts={"device": self.device},
            )
            self.backend_name = "speechbrain/spkrec-ecapa-voxceleb (Apache-2.0)"
            return
        except Exception:
            pass
        try:
            from resemblyzer import VoiceEncoder

            self._model = VoiceEncoder(device=self.device)
            self.backend_name = "resemblyzer (Apache-2.0)"
            return
        except Exception as exc:
            raise RuntimeError(
                "No Apache-2.0 speaker embedder installed (install `speechbrain` or `resemblyzer`)"
            ) from exc

    def __call__(self, wav: np.ndarray, sr: int) -> np.ndarray:
        self._load()
        mono = np.asarray(wav, dtype=np.float32)
        if sr != 16000 and mono.size > 0:
            divisor = math.gcd(sr, 16000)
            mono = resample_poly(mono, 16000 // divisor, sr // divisor).astype(np.float32)
        if "speechbrain" in (self.backend_name or ""):
            tensor = torch.from_numpy(mono).unsqueeze(0).to(self.device)
            with torch.inference_mode():
                emb = self._model.encode_batch(tensor)
            return emb.squeeze().detach().cpu().numpy()
        return self._model.embed_utterance(mono)
