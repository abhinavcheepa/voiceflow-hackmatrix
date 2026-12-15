"""Offline tests for Phase 6 consent workflow, safeguards, synthetic tags & eval gates."""

from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf
import torch

INDIC_ROOT = Path(__file__).resolve().parents[1]
if str(INDIC_ROOT) not in sys.path:
    sys.path.insert(0, str(INDIC_ROOT))
if str(INDIC_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(INDIC_ROOT / "scripts"))

import evaluate as eval_cli  # noqa: E402
from indic_tts.audio.codec import AudioCodec  # noqa: E402
from indic_tts.consent import (  # noqa: E402
    ConsentConfig,
    ConsentError,
    ConsentManager,
    ConsentVerificationError,
    RateLimitExceededError,
    consent_phrase_matches,
    read_riff_info_tags,
    save_synthetic_tagged_wav,
)
from indic_tts.eval import evaluate_model  # noqa: E402
from indic_tts.frontend.config import FrontendConfig  # noqa: E402
from indic_tts.frontend.tokenizer import GraphemeTokenizer  # noqa: E402
from indic_tts.infer import IndicVoiceSynthesizer  # noqa: E402
from indic_tts.model import IndicVoiceModel, ModelConfig  # noqa: E402


class _FakeEvalCodec(AudioCodec):
    name = "fake_mimi"
    licence = "MIT"

    @property
    def sample_rate(self) -> int:
        return 24000

    @property
    def frame_rate_hz(self) -> float:
        return 12.5

    @property
    def num_codebooks(self) -> int:
        return 8

    @property
    def codebook_size(self) -> int:
        return 64

    def encode(self, wav, sr: int) -> np.ndarray:
        n = max(4, int(np.ceil(len(wav) / 1920.0)))
        return np.zeros((8, n), dtype=np.int32)

    def decode(self, tokens) -> np.ndarray:
        t = self.validate_tokens(tokens)
        samples = t.shape[1] * 1920
        return (0.2 * np.sin(2.0 * np.pi * 220.0 * (np.arange(samples, dtype=np.float32) / 24000.0))).astype(np.float32)


def test_consent_enrollment_asr_speaker_acl_audit_and_rate_limit(tmp_path: Path) -> None:
    store = ConsentManager(
        storage_dir=tmp_path / "consent_store",
        config=ConsentConfig(min_speaker_cosine=0.75, max_enrolls_per_hour=5, max_synth_per_hour=2),
    )

    c_wav = tmp_path / "consent.wav"
    r_wav = tmp_path / "ref.wav"
    audio = 0.25 * np.sin(2.0 * np.pi * 220.0 * (np.arange(3 * 24000, dtype=np.float32) / 24000.0))
    sf.write(str(c_wav), audio, 24000, subtype="PCM_16")
    sf.write(str(r_wav), audio * 0.9, 24000, subtype="PCM_16")

    challenge = store.issue_challenge(owner_id="owner_1", tenant="clinic_a", language="hi")
    assert "कोड" in challenge["phrase"]

    # 1. ASR mismatch must be rejected
    with pytest.raises(ConsentVerificationError):
        store.enroll_voice(
            owner_id="owner_1",
            name="Dr Sharma",
            language="hi",
            challenge_id=challenge["challenge_id"],
            consent_audio_path=c_wav,
            ref_audio_path=r_wav,
            asr_fn=lambda _p, _l: ("कुछ बिल्कुल अलग वाक्य", 0.9),
            speaker_fn=lambda _w, _s: np.array([1.0, 0.0, 0.0]),
            tenant="clinic_a",
        )

    # 2. Different speaker between consent_audio and ref_audio must be rejected
    def mismatched_speaker(wav: np.ndarray, _sr: int) -> np.ndarray:
        # Distinguish consent vs ref clip cleanly by peak amplitude
        return np.array([1.0, 0.0, 0.0]) if float(np.max(np.abs(wav))) > 0.235 else np.array([0.0, 1.0, 0.0])

    with pytest.raises(ConsentVerificationError):
        store.enroll_voice(
            owner_id="owner_1",
            name="Dr Sharma",
            language="hi",
            challenge_id=challenge["challenge_id"],
            consent_audio_path=c_wav,
            ref_audio_path=r_wav,
            asr_fn=lambda _p, _l: (challenge["phrase"], 0.95),
            speaker_fn=mismatched_speaker,
            tenant="clinic_a",
        )

    # 3. Matching ASR + matching speaker succeeds and writes consent artifacts + audit log
    rec = store.enroll_voice(
        owner_id="owner_1",
        name="Dr Sharma",
        language="hi",
        challenge_id=challenge["challenge_id"],
        consent_audio_path=c_wav,
        ref_audio_path=r_wav,
        asr_fn=lambda _p, _l: (challenge["phrase"], 0.95),
        speaker_fn=lambda _w, _s: np.array([0.8, 0.6, 0.0]),
        tenant="clinic_a",
    )
    vid = rec["id"]
    assert (tmp_path / "consent_store" / "clinic_a" / f"{vid}_consent.wav").exists()
    assert (tmp_path / "consent_store" / "clinic_a" / f"{vid}_ref.wav").exists()

    # Non-owner access strictly blocked
    with pytest.raises(ConsentError):
        store.require_voice_access(vid, actor_id="intruder_2", tenant="clinic_a")

    # Missing/nonexistent consent blocked
    with pytest.raises(ConsentError):
        store.require_voice_access("nonexistent-voice-id", actor_id="owner_1", tenant="clinic_a")

    # Owner access works up to rate limit (2/hour), 3rd blocked
    access1 = store.require_voice_access(vid, actor_id="owner_1", tenant="clinic_a", target_language="ta")
    assert Path(access1["resolved_ref_audio_path"]).exists()
    store.require_voice_access(vid, actor_id="owner_1", tenant="clinic_a", target_language="te")
    with pytest.raises(RateLimitExceededError):
        store.require_voice_access(vid, actor_id="owner_1", tenant="clinic_a", target_language="hi")

    # Revoke deletes audio files and blocks further access
    store.revoke_voice(vid, actor_id="owner_1", tenant="clinic_a")
    with pytest.raises(ConsentError):
        store.require_voice_access(vid, actor_id="owner_1", tenant="clinic_a", consume_quota=False)

    audit_lines = (tmp_path / "consent_store" / "clinic_a" / "audit_log.jsonl").read_text(encoding="utf-8").splitlines()
    events = [json.loads(ln)["event"] for ln in audit_lines]
    assert "voice_enrolled" in events
    assert "voice_use_denied" in events
    assert "voice_used" in events
    assert "voice_revoked" in events


def test_synthetic_wav_metadata_tag_and_phrase_helper(tmp_path: Path) -> None:
    wav = 0.2 * np.sin(2.0 * np.pi * 220.0 * (np.arange(24000, dtype=np.float32) / 24000.0))
    out_wav = tmp_path / "tagged.wav"
    meta = save_synthetic_tagged_wav(wav, out_wav, sr=24000, voice_id="v123", language="hi")
    assert meta["synthetic_tts"] is True
    assert "TODO" in meta["watermark_status"]

    tags = read_riff_info_tags(out_wav)
    assert tags["ISFT"] == "IndicVoice Synthetic TTS"
    assert "synthetic_tts=true" in tags["ICMT"]
    assert "voice_id=v123" in tags["ICMT"]
    assert sf.info(str(out_wav)).frames == 24000

    assert consent_phrase_matches("यह मेरी आवाज है और कोड चार सात एक", "यह मेरी आवाज़ है कोड चार सात एक")
    assert not consent_phrase_matches("यह मेरी आवाज़ है कोड नौ नौ नौ", "यह मेरी आवाज़ है कोड चार सात एक")


def test_evaluate_gates_stable_vs_experimental_and_mos_sheet(tmp_path: Path) -> None:
    fe_cfg = FrontendConfig.from_yaml(INDIC_ROOT / "configs" / "frontend.yaml")
    tok = GraphemeTokenizer.from_config(fe_cfg)
    m_cfg = ModelConfig(
        text_vocab_size=tok.vocab_size,
        num_codebooks=8,
        codebook_size=64,
        frame_rate_hz=12.5,
        d_model=64,
        n_layers=2,
        n_heads=4,
        d_ff=128,
        dropout=0.0,
        max_seq_len=256,
    )
    synth = IndicVoiceSynthesizer(
        model=IndicVoiceModel(m_cfg),
        codec=_FakeEvalCodec(),
        tokenizer=tok,
        frontend_config=fe_cfg,
        device=torch.device("cpu"),
    )

    test_dir = tmp_path / "test_data"
    wav_dir = test_dir / "wavs"
    wav_dir.mkdir(parents=True)
    ref = 0.2 * np.sin(2.0 * np.pi * 220.0 * (np.arange(3 * 24000, dtype=np.float32) / 24000.0))

    rows = []
    # 22 Hindi test utterances -> enough for stable gate; 5 Marathi -> too few -> experimental
    for i in range(22):
        wp = wav_dir / f"hi_{i}.wav"
        sf.write(str(wp), ref, 24000, subtype="PCM_16")
        rows.append({"path": f"wavs/hi_{i}.wav", "text": "आज मौसम बहुत अच्छा है", "language": "hi", "speaker_id": f"s{i % 3}"})
    for i in range(5):
        wp = wav_dir / f"mr_{i}.wav"
        sf.write(str(wp), ref, 24000, subtype="PCM_16")
        rows.append({"path": f"wavs/mr_{i}.wav", "text": "आज हवामान खूप छान आहे", "language": "mr", "speaker_id": f"m{i % 2}"})

    manifest_p = test_dir / "test.jsonl"
    manifest_p.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")

    # Good ASR + good speaker similarity -> 'hi' passes all gates ('stable'), 'mr' has <20 utts ('experimental')
    def good_asr(_p: str, lang: str):
        return ("आज मौसम बहुत अच्छा है" if lang == "hi" else "आज हवामान खूप छान आहे", 0.95)

    res = evaluate_model(
        synthesizer=synth,
        test_manifest_path=manifest_p,
        gates_config_path=INDIC_ROOT / "configs" / "eval_gates.yaml",
        out_dir=tmp_path / "eval_out",
        languages=["hi", "mr", "ta"],
        asr_fn=good_asr,
        speaker_fn=lambda _w, _s: np.array([1.0, 0.2, 0.0]),
        golden_sentences_path=INDIC_ROOT / "tests" / "golden_frontend.json",
        steps=8,
        smoke=False,
    )
    assert res["languages"]["hi"]["status"] == "stable"
    assert res["languages"]["mr"]["status"] == "experimental"
    assert res["languages"]["ta"]["status"] == "experimental"
    assert res["languages"]["ta"]["n_cross_lingual"] > 0

    # Verify MOS sheet has >= 10 * 20 = 200 rows per evaluated language (3 langs * 200 = 600 rows)
    mos_rows = list(csv.DictReader((tmp_path / "eval_out" / "mos_sheet.csv").open("r", encoding="utf-8")))
    assert len(mos_rows) == 600
    assert (tmp_path / "eval_out" / "language_status.json").exists()
    assert (tmp_path / "eval_out" / "eval_report.md").exists()

    # Check tagged synthetic output WAV from eval
    tags = read_riff_info_tags(tmp_path / "eval_out" / "samples" / "hi" / "same_000.wav")
    assert tags["ISFT"] == "IndicVoice Synthetic TTS"

    # Bad ASR WER must downgrade 'hi' to experimental
    res_bad = evaluate_model(
        synthesizer=synth,
        test_manifest_path=manifest_p,
        gates_config_path=INDIC_ROOT / "configs" / "eval_gates.yaml",
        out_dir=tmp_path / "eval_bad",
        languages=["hi"],
        asr_fn=lambda _p, _l: ("गलत अनजान शब्द एक दो तीन चार", 0.9),
        speaker_fn=lambda _w, _s: np.array([1.0, 0.2, 0.0]),
        steps=8,
        smoke=False,
    )
    assert res_bad["languages"]["hi"]["status"] == "experimental"


def test_evaluate_cli_smoke_offline(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fe_cfg = FrontendConfig.from_yaml(INDIC_ROOT / "configs" / "frontend.yaml")
    tok = GraphemeTokenizer.from_config(fe_cfg)
    m_cfg = ModelConfig(
        text_vocab_size=tok.vocab_size,
        num_codebooks=8,
        codebook_size=64,
        frame_rate_hz=12.5,
        d_model=64,
        n_layers=2,
        n_heads=4,
        d_ff=128,
        dropout=0.0,
        max_seq_len=256,
    )
    ckpt = tmp_path / "ckpt.pt"
    torch.save({"model_config": m_cfg.to_dict(), "model_state": IndicVoiceModel(m_cfg).state_dict()}, ckpt)

    test_dir = tmp_path / "td"
    test_dir.mkdir()
    wav_p = test_dir / "hi_0.wav"
    sf.write(str(wav_p), np.zeros(3 * 24000, dtype=np.float32), 24000, subtype="PCM_16")
    manifest_p = test_dir / "test.jsonl"
    manifest_p.write_text(
        json.dumps({"path": "hi_0.wav", "text": "नमस्ते।", "language": "hi", "speaker_id": "s1"}, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    monkeypatch.setattr("indic_tts.infer.synthesizer.build_codec", lambda *_a, **_kw: _FakeEvalCodec())
    out_dir = tmp_path / "cli_eval"
    rc = eval_cli.main(
        [
            "--checkpoint", str(ckpt),
            "--test-manifest", str(manifest_p),
            "--gates-config", str(INDIC_ROOT / "configs" / "eval_gates.yaml"),
            "--languages", "hi",
            "--steps", "8",
            "--out-dir", str(out_dir),
            "--device", "cpu",
            "--smoke",
            "--no-asr",
            "--no-spk",
        ]
    )
    assert rc == 0
    assert (out_dir / "eval_results.json").exists()
    assert (out_dir / "language_status.json").exists()

