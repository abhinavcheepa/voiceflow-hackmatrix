"""Iterative confidence-based unmasking synthesizer and streaming API for IndicVoice."""

from __future__ import annotations

import math
import time
from pathlib import Path
from typing import Iterator, Optional, Tuple, Union

import numpy as np
import torch
import torch.nn.functional as F

from indic_tts.audio.codec import AudioCodec, build_codec
from indic_tts.data.audio_io import load_audio_mono_24k, trim_silence_vad
from indic_tts.frontend.config import FrontendConfig
from indic_tts.frontend.normalize import normalize_utterance
from indic_tts.frontend.tokenizer import GraphemeTokenizer
from indic_tts.model.indic_voice import IndicVoiceModel, ModelConfig

from .streaming import StreamChunk, crossfade_chunks, split_sentences

RefAudioInput = Union[str, Path, np.ndarray, Tuple[np.ndarray, int]]


def _sample_or_argmax(logits: torch.Tensor, temperature: float, generator: Optional[torch.Generator]) -> Tuple[torch.Tensor, torch.Tensor]:
    """Sample or greedily pick tokens ``[K, T]`` and return chosen probabilities ``[K, T]``."""
    if temperature <= 0.0:
        probs = torch.softmax(logits, dim=-1)
        max_p, ids = probs.max(dim=-1)
        return ids, max_p

    scaled = logits / float(temperature)
    probs = torch.softmax(scaled, dim=-1)
    k, t_len, vocab = probs.shape
    flat_probs = probs.reshape(k * t_len, vocab)
    picked = torch.multinomial(flat_probs, num_samples=1, generator=generator).reshape(k, t_len)
    chosen_p = torch.gather(probs, dim=-1, index=picked.unsqueeze(-1)).squeeze(-1)
    return picked, chosen_p


class IndicVoiceSynthesizer:
    """Zero-shot multilingual Indic TTS synthesizer over a trained IndicVoice checkpoint."""

    def __init__(
        self,
        model: IndicVoiceModel,
        codec: AudioCodec,
        tokenizer: GraphemeTokenizer,
        frontend_config: FrontendConfig,
        device: Optional[torch.device] = None,
        max_prompt_sec: float = 10.0,
        max_target_sec: float = 20.0,
        seed: int = 42,
    ) -> None:
        self.device = device or next(model.parameters()).device
        self.model = model.to(self.device).eval()
        self.codec = codec
        self.tokenizer = tokenizer
        self.frontend_config = frontend_config
        self.max_prompt_sec = float(max_prompt_sec)
        self.max_target_sec = float(max_target_sec)
        self.seed = int(seed)

    def _encode_reference_prompt(self, ref_audio: RefAudioInput) -> torch.Tensor:
        """Load, VAD-trim, cap to <= max_prompt_sec, and codec-encode reference prompt."""
        target_sr = self.codec.sample_rate
        if isinstance(ref_audio, (str, Path)):
            wav = load_audio_mono_24k(ref_audio, target_sr=target_sr)
        elif isinstance(ref_audio, tuple):
            arr, orig_sr = ref_audio
            from indic_tts.data.audio_io import resample_audio

            mono = np.asarray(arr, dtype=np.float32)
            if mono.ndim == 2:
                mono = mono.mean(axis=0 if mono.shape[0] <= mono.shape[1] else 1)
            wav = resample_audio(mono, orig_sr=int(orig_sr), target_sr=target_sr)
        else:
            wav = np.asarray(ref_audio, dtype=np.float32)
            if wav.ndim == 2:
                wav = wav.mean(axis=0 if wav.shape[0] <= wav.shape[1] else 1)

        trimmed = trim_silence_vad(wav, sr=target_sr)
        if trimmed.size > 0:
            wav = trimmed
        max_samples = int(round(self.max_prompt_sec * target_sr))
        if wav.size > max_samples:
            wav = wav[:max_samples]

        codes = self.codec.encode(wav, target_sr)  # [K, T_prompt]
        return torch.as_tensor(codes, dtype=torch.long, device=self.device).unsqueeze(0)

    @torch.inference_mode()
    def _unmask_single_sentence(
        self,
        sentence: str,
        language: str,
        prompt_tokens: torch.Tensor,
        steps: int,
        cfg_scale: float,
        temperature: float,
        speed: float,
        min_target_frames: int = 4,
    ) -> np.ndarray:
        """Synthesize a single normalized sentence via iterative confidence-based unmasking."""
        norm_text = normalize_utterance(sentence, language=language, config=self.frontend_config)
        if not norm_text:
            return np.zeros(0, dtype=np.float32)

        text_ids_list = self.tokenizer.encode(
            norm_text,
            language=language,
            normalize=False,
            add_bos=False,
            add_eos=True,
            add_lang_token=True,
        )
        text_ids = torch.tensor([text_ids_list], dtype=torch.long, device=self.device)
        text_mask = torch.ones_like(text_ids, dtype=torch.bool)
        prompt_mask = torch.ones((1, prompt_tokens.shape[-1]), dtype=torch.bool, device=self.device)

        cfg = self.model.config
        pred_frames = self.model.predict_duration(text_ids, text_mask, prompt_tokens, prompt_mask, speed=speed)
        budget = cfg.max_seq_len - text_ids.shape[1] - prompt_tokens.shape[-1]
        cap_frames = max(min_target_frames, min(budget, int(round(self.max_target_sec * cfg.frame_rate_hz))))
        t_tgt = max(min_target_frames, min(cap_frames, int(round(float(pred_frames[0].item())))))

        gen = torch.Generator(device=self.device)
        gen.manual_seed(self.seed)

        canvas = torch.full((1, cfg.num_codebooks, t_tgt), cfg.mask_token_id, dtype=torch.long, device=self.device)
        target_mask = torch.ones((1, t_tgt), dtype=torch.bool, device=self.device)
        is_masked = torch.ones((t_tgt,), dtype=torch.bool, device=self.device)

        use_cfg = float(cfg_scale) != 1.0
        if use_cfg:
            uncond_text = torch.full_like(text_ids, self.tokenizer.pad_id)
            uncond_text[:, 0] = self.tokenizer.unk_id
            uncond_text_mask = torch.zeros_like(text_mask)
            uncond_text_mask[:, 0] = True
            uncond_prompt = torch.full_like(prompt_tokens, cfg.pad_token_id)
            uncond_prompt_mask = torch.zeros_like(prompt_mask)

            b_text = torch.cat([text_ids, uncond_text], dim=0)
            b_tmask = torch.cat([text_mask, uncond_text_mask], dim=0)
            b_prompt = torch.cat([prompt_tokens, uncond_prompt], dim=0)
            b_pmask = torch.cat([prompt_mask, uncond_prompt_mask], dim=0)
            b_tgt_mask = torch.cat([target_mask, target_mask], dim=0)

        for step_idx in range(max(1, int(steps))):
            if not is_masked.any():
                break

            if use_cfg:
                out = self.model(b_text, b_tmask, b_prompt, b_pmask, torch.cat([canvas, canvas], dim=0), b_tgt_mask)
                logits_cond = out["logits"][0]
                logits_uncond = out["logits"][1]
                guided = logits_uncond + float(cfg_scale) * (logits_cond - logits_uncond)
            else:
                out = self.model(text_ids, text_mask, prompt_tokens, prompt_mask, canvas, target_mask)
                guided = out["logits"][0]

            sampled_ids, chosen_probs = _sample_or_argmax(guided, temperature=float(temperature), generator=gen)
            # Confidence favors coarse semantic codebook alignment while averaging across codebooks.
            frame_conf = chosen_probs[0] * 0.4 + chosen_probs.mean(dim=0) * 0.6

            # Commit predicted tokens onto currently masked positions
            canvas = torch.where(is_masked[None, None, :].expand_as(canvas), sampled_ids.unsqueeze(0), canvas)

            if step_idx == int(steps) - 1:
                is_masked.zero_()
                break

            ratio_remain = math.cos(((step_idx + 1) / float(steps)) * math.pi * 0.5)
            n_remask = max(0, min(int(is_masked.sum().item()) - 1, int(round(ratio_remain * t_tgt))))
            if n_remask <= 0:
                is_masked.zero_()
                break

            # Already-committed frames get +inf confidence so they stay frozen cleanly.
            scores = torch.where(is_masked, frame_conf, torch.full_like(frame_conf, float("inf")))
            low_idx = torch.topk(scores, k=n_remask, largest=False).indices
            next_mask = torch.zeros_like(is_masked)
            next_mask[low_idx] = True
            canvas.masked_fill_(next_mask[None, None, :].expand_as(canvas), cfg.mask_token_id)
            is_masked = next_mask

        codes_np = canvas[0].detach().cpu().numpy().astype(np.int32)
        wav = self.codec.decode(codes_np)
        return np.asarray(wav, dtype=np.float32).ravel()

    def generate_stream(
        self,
        text: str,
        language: str,
        ref_audio: RefAudioInput,
        ref_text: Optional[str] = None,
        steps: int = 24,
        cfg_scale: float = 2.0,
        temperature: float = 0.7,
        speed: float = 1.0,
        min_target_frames: int = 4,
    ) -> Iterator[StreamChunk]:
        """Stream synthesized audio sentence-by-sentence for interactive voice calls."""
        _ = ref_text  # Reserved for future prompt-transcript alignment if needed
        sentences = split_sentences(text)
        if not sentences:
            return

        # Pre-encode reference audio once across all sentences to minimize first-audio latency.
        prompt_tokens = self._encode_reference_prompt(ref_audio)

        for idx, sent in enumerate(sentences):
            t0 = time.perf_counter()
            audio = self._unmask_single_sentence(
                sent,
                language=language,
                prompt_tokens=prompt_tokens,
                steps=steps,
                cfg_scale=cfg_scale,
                temperature=temperature,
                speed=speed,
                min_target_frames=min_target_frames,
            )
            dt = time.perf_counter() - t0
            if audio.size > 0:
                yield StreamChunk(
                    index=idx,
                    text=sent,
                    audio=audio,
                    sample_rate=self.codec.sample_rate,
                    synth_time_sec=dt,
                )

    def generate(
        self,
        text: str,
        language: str,
        ref_audio: RefAudioInput,
        ref_text: Optional[str] = None,
        steps: int = 24,
        cfg_scale: float = 2.0,
        temperature: float = 0.7,
        speed: float = 1.0,
        crossfade_ms: float = 40.0,
        pause_ms: float = 0.0,
    ) -> np.ndarray:
        """Synthesize full utterance/paragraph, splitting at sentences and cross-fading joins."""
        chunks = [
            ch.audio
            for ch in self.generate_stream(
                text=text,
                language=language,
                ref_audio=ref_audio,
                ref_text=ref_text,
                steps=steps,
                cfg_scale=cfg_scale,
                temperature=temperature,
                speed=speed,
            )
        ]
        return crossfade_chunks(
            chunks,
            crossfade_ms=crossfade_ms,
            pause_ms=pause_ms,
            sr=self.codec.sample_rate,
        )


def load_synthesizer_from_checkpoint(
    checkpoint_path: str | Path,
    frontend_config_path: str | Path = "indic-tts/configs/frontend.yaml",
    codec_name: str = "mimi",
    device: str = "cpu",
    use_ema: bool = True,
    codec: Optional[AudioCodec] = None,
) -> IndicVoiceSynthesizer:
    """Load `IndicVoiceModel` (EMA weights if present), tokenizer, and codec cleanly."""
    dev = torch.device(device)
    payload = torch.load(checkpoint_path, map_location=dev, weights_only=False)
    model_cfg = ModelConfig(**payload["model_config"])
    model = IndicVoiceModel(model_cfg)
    model.load_state_dict(payload["model_state"])

    if use_ema and payload.get("ema_state") and payload["ema_state"].get("shadow"):
        shadow = payload["ema_state"]["shadow"]
        with torch.no_grad():
            for name, param in model.named_parameters():
                if name in shadow:
                    param.copy_(shadow[name].to(dev))

    fe_cfg = FrontendConfig.from_yaml(frontend_config_path)
    tokenizer = GraphemeTokenizer.from_config(fe_cfg)
    codec_obj = codec or build_codec(codec_name, num_codebooks=model_cfg.num_codebooks, device=str(dev))
    return IndicVoiceSynthesizer(
        model=model,
        codec=codec_obj,
        tokenizer=tokenizer,
        frontend_config=fe_cfg,
        device=dev,
    )
