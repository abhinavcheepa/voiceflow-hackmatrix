"""Offline unit & fixture tests for IndicVoice Phase 1 data pipeline."""

from __future__ import annotations

import io
import json
import sys
import tarfile
from pathlib import Path
from typing import Dict, List

import numpy as np
import pytest
import soundfile as sf

# Make `indic_tts` and `scripts` importable cleanly without installing editable package.
INDIC_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = INDIC_ROOT.parent
if str(INDIC_ROOT) not in sys.path:
    sys.path.insert(0, str(INDIC_ROOT))
if str(INDIC_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(INDIC_ROOT / "scripts"))

import download_common_voice  # noqa: E402
import download_indicvoices_r  # noqa: E402
import prepare_data  # noqa: E402
from indic_tts.data.audio_io import (  # noqa: E402
    compute_audio_metrics,
    load_audio_mono_24k,
    save_pcm16_wav,
    split_long_segment,
    trim_silence_vad,
)
from indic_tts.data.pipeline import DataPipelineConfig, prepare_dataset  # noqa: E402

CONFIG_PATH = INDIC_ROOT / "configs" / "data_hi.yaml"


def _make_speech_wave(
    duration_sec: float,
    sr: int = 24000,
    amp: float = 0.35,
    lead_silence_sec: float = 0.25,
    trail_silence_sec: float = 0.25,
    noise_amp: float = 0.0,
    freq_hz: float = 220.0,
    seed: int = 42,
) -> np.ndarray:
    """Create a synthetic speech-like AM sine tone with clean or noisy silent margins."""
    rng = np.random.default_rng(seed)
    n_speech = int(round(duration_sec * sr))
    t = np.arange(n_speech, dtype=np.float32) / float(sr)
    # Slow syllable-like amplitude envelope (3 Hz) + harmonic carrier.
    env = 0.55 + 0.45 * np.sin(2.0 * np.pi * 3.0 * t)
    speech = amp * env * np.sin(2.0 * np.pi * freq_hz * t)
    lead = np.zeros(int(round(lead_silence_sec * sr)), dtype=np.float32)
    trail = np.zeros(int(round(trail_silence_sec * sr)), dtype=np.float32)
    full = np.concatenate([lead, speech.astype(np.float32), trail])
    if noise_amp > 0.0:
        full = full + rng.normal(0.0, noise_amp, size=full.shape).astype(np.float32)
    return full.astype(np.float32)


def _write_wav(path: Path, samples: np.ndarray, sr: int = 24000, stereo: bool = False) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = np.column_stack([samples, samples * 0.9]) if stereo else samples
    sf.write(str(path), data, sr, subtype="PCM_16", format="WAV")
    return path


def test_resample_stereo_to_24k_mono_pcm16(tmp_path: Path) -> None:
    wave_48k = _make_speech_wave(4.0, sr=48000, lead_silence_sec=0.1, trail_silence_sec=0.1)
    src_path = _write_wav(tmp_path / "stereo_48k.wav", wave_48k, sr=48000, stereo=True)

    loaded = load_audio_mono_24k(src_path, target_sr=24000)
    assert loaded.ndim == 1
    assert abs(loaded.size - int(4.2 * 24000)) < 100

    out_wav = save_pcm16_wav(loaded, tmp_path / "out_24k.wav", sr=24000)
    info = sf.info(str(out_wav))
    assert info.samplerate == 24000
    assert info.channels == 1
    assert info.subtype == "PCM_16"


def test_vad_trim_and_long_segment_split() -> None:
    # 5s speech padded with 2.5s silence on each side -> should trim down near ~5.24s.
    padded = _make_speech_wave(5.0, sr=24000, lead_silence_sec=2.5, trail_silence_sec=2.5)
    trimmed = trim_silence_vad(padded, sr=24000)
    trimmed_dur = trimmed.size / 24000.0
    assert 5.0 <= trimmed_dur <= 5.6

    # Build a 24.5s active speech signal with a genuine 0.6s pause around 12s.
    part1 = _make_speech_wave(12.0, sr=24000, lead_silence_sec=0.1, trail_silence_sec=0.3, freq_hz=210.0)
    part2 = _make_speech_wave(12.0, sr=24000, lead_silence_sec=0.3, trail_silence_sec=0.1, freq_hz=260.0)
    long_wave = np.concatenate([part1, part2])
    chunks = split_long_segment(long_wave, sr=24000, min_sec=3.0, max_sec=20.0)
    assert len(chunks) == 2
    for chunk_arr, start_s, end_s in chunks:
        dur = end_s - start_s
        assert 3.0 <= dur <= 20.0
        assert chunk_arr.size >= 3 * 24000

    # Short clip < 3s must be dropped.
    short = _make_speech_wave(1.5, sr=24000, lead_silence_sec=0.1, trail_silence_sec=0.1)
    assert split_long_segment(short, sr=24000, min_sec=3.0, max_sec=20.0) == []


def test_pipeline_filters_asr_and_speaker_disjoint_splits(tmp_path: Path) -> None:
    cfg = DataPipelineConfig.from_yaml(CONFIG_PATH)
    raw_dir = tmp_path / "raw"

    records: List[Dict] = []

    # 6 valid Hindi speakers across indicvoices_r (high) & common_voice (medium).
    valid_texts = [
        "आज मौसम बहुत अच्छा है और हम शाम को क्लिनिक पर मिलेंगे।",
        "कृपया अपनी अपॉइंटमेंट की पुष्टि करने के लिए एक दबाएँ।",
        "कुल बिल पंद्रह सौ रुपये हुआ है, आप ऑनलाइन भुगतान कर सकते हैं।",
        "नमस्ते, मैं आपकी किस प्रकार सहायता कर सकता हूँ?",
        "हमारे डॉक्टर कल सुबह दस बजे से शाम पाँच बजे तक उपलब्ध रहेंगे।",
        "आपका बहुत-बहुत धन्यवाद, आपका दिन शुभ हो।",
    ]
    for i in range(6):
        source = "indicvoices_r" if i < 4 else "common_voice"
        licence = "CC-BY-4.0" if i < 4 else "CC0-1.0"
        spk = f"spk_{i:02d}"
        # Give speaker 0 two distinct utterances; missing text on spk_01 to trigger ASR fallback.
        wav_a = _write_wav(
            raw_dir / f"{spk}_a.wav",
            _make_speech_wave(4.5, sr=16000, freq_hz=180.0 + i * 25, seed=i),
            sr=16000,
        )
        records.append(
            {
                "id": f"valid_{i}_a",
                "audio_path": str(wav_a),
                "text": "" if i == 1 else valid_texts[i],
                "language": "hi",
                "speaker_id": spk,
                "source": source,
                "licence": licence,
            }
        )

    # Extra bad fixtures to verify every filter:
    # 1. Too short after VAD (< 3s)
    short_wav = _write_wav(raw_dir / "short.wav", _make_speech_wave(1.2), sr=24000)
    records.append(
        {
            "id": "bad_short",
            "audio_path": str(short_wav),
            "text": "छोटा ऑडियो क्लिप",
            "language": "hi",
            "speaker_id": "spk_bad1",
            "source": "indicvoices_r",
            "licence": "CC-BY-4.0",
        }
    )

    # 2. Clipped waveform
    clipped_wave = np.clip(_make_speech_wave(4.0, amp=1.8), -1.0, 1.0)
    clipped_wav = _write_wav(raw_dir / "clipped.wav", clipped_wave, sr=24000)
    records.append(
        {
            "id": "bad_clipped",
            "audio_path": str(clipped_wav),
            "text": "यह रिकॉर्डिंग बहुत ज़्यादा क्लिप हो गई है कृपया जाँच करें।",
            "language": "hi",
            "speaker_id": "spk_bad2",
            "source": "indicvoices_r",
            "licence": "CC-BY-4.0",
        }
    )

    # 3. Low SNR noisy clip
    noisy_wav = _write_wav(
        raw_dir / "noisy.wav",
        _make_speech_wave(4.0, amp=0.2, noise_amp=0.16, freq_hz=310.0, seed=99),
        sr=24000,
    )
    records.append(
        {
            "id": "bad_noisy",
            "audio_path": str(noisy_wav),
            "text": "इस क्लिप में बहुत अधिक शोर है इसलिए इसे हटाना होगा।",
            "language": "hi",
            "speaker_id": "spk_bad3",
            "source": "common_voice",
            "licence": "CC0-1.0",
        }
    )

    # 4. Script mismatch (pure English text tagged as Hindi)
    eng_wav = _write_wav(raw_dir / "english.wav", _make_speech_wave(4.0, freq_hz=330.0), sr=24000)
    records.append(
        {
            "id": "bad_script",
            "audio_path": str(eng_wav),
            "text": "Hello customer please confirm your appointment tomorrow morning at ten.",
            "language": "hi",
            "speaker_id": "spk_bad4",
            "source": "common_voice",
            "licence": "CC0-1.0",
        }
    )

    # 5. Low CPS (too few characters for 8s clip -> < 4.0 cps)
    slow_wav = _write_wav(raw_dir / "slow.wav", _make_speech_wave(8.0, freq_hz=350.0), sr=24000)
    records.append(
        {
            "id": "bad_cps",
            "audio_path": str(slow_wav),
            "text": "हाँ ठीक है",
            "language": "hi",
            "speaker_id": "spk_bad5",
            "source": "indicvoices_r",
            "licence": "CC-BY-4.0",
        }
    )

    # 6. Duplicate normalized text (distinct audio freq, identical transcript)
    dup_wav = _write_wav(raw_dir / "dup_txt.wav", _make_speech_wave(4.5, freq_hz=410.0), sr=24000)
    records.append(
        {
            "id": "bad_dup_text",
            "audio_path": str(dup_wav),
            "text": valid_texts[0],
            "language": "hi",
            "speaker_id": "spk_bad6",
            "source": "indicvoices_r",
            "licence": "CC-BY-4.0",
        }
    )

    # 7. Missing transcript + low-confidence ASR
    low_asr_wav = _write_wav(raw_dir / "low_asr.wav", _make_speech_wave(4.5, freq_hz=440.0), sr=24000)
    records.append(
        {
            "id": "bad_low_asr",
            "audio_path": str(low_asr_wav),
            "text": "",
            "language": "hi",
            "speaker_id": "spk_bad7",
            "source": "common_voice",
            "licence": "CC0-1.0",
        }
    )

    def fake_asr(audio_path: str, language: str):
        assert language == "hi"
        if "valid_1_a" in audio_path:
            return valid_texts[1], 0.91
        return "यह कम आत्मविश्वास वाला पाठ है", 0.41

    out_dir = tmp_path / "processed"
    stats_out = tmp_path / "stats.md"
    result = prepare_dataset(
        raw_records=records,
        config=cfg,
        out_dir=out_dir,
        stats_out=stats_out,
        asr_fn=fake_asr,
    )

    assert result["accepted"] == 6
    assert result["drop_counts"]["duration_out_of_range"] == 1
    assert result["drop_counts"]["clipping"] == 1
    assert result["drop_counts"]["low_snr"] == 1
    assert result["drop_counts"]["script_mismatch"] == 1
    assert result["drop_counts"]["bad_chars_per_sec"] == 1
    assert result["drop_counts"]["duplicate_text"] == 1
    assert result["drop_counts"]["low_asr_confidence"] == 1

    # Verify manifest files, exact fields, and zero speaker overlap.
    split_speakers = {}
    all_rows = []
    required_keys = {
        "path",
        "text",
        "language",
        "speaker_id",
        "duration",
        "source",
        "licence",
        "quality_tier",
    }
    for split_name in ("train", "val", "test"):
        rows = [
            json.loads(line)
            for line in (out_dir / f"{split_name}.jsonl").read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        assert len(rows) >= 1, f"{split_name} should get at least 1 of 6 speakers"
        split_speakers[split_name] = {r["speaker_id"] for r in rows}
        for row in rows:
            assert set(row.keys()) == required_keys
            assert (out_dir / row["path"]).exists()
            if row["source"] == "indicvoices_r":
                assert row["quality_tier"] == "high"
                assert row["licence"] == "CC-BY-4.0"
            else:
                assert row["quality_tier"] == "medium"
                assert row["licence"] == "CC0-1.0"
            all_rows.append(row)

    assert len(all_rows) == 6
    assert split_speakers["train"].isdisjoint(split_speakers["val"])
    assert split_speakers["train"].isdisjoint(split_speakers["test"])
    assert split_speakers["val"].isdisjoint(split_speakers["test"])

    stats_text = stats_out.read_text(encoding="utf-8")
    assert "`hi`" in stats_text
    assert "`indicvoices_r`" in stats_text
    assert "`common_voice`" in stats_text
    assert "`high`" in stats_text
    assert "`medium`" in stats_text


@pytest.mark.parametrize(
    "source,licence",
    [
        ("openslr_slr103", "UNVERIFIED"),
        ("slr64", "CC-BY-SA-4.0"),
        ("indicvoices_r", "CC-BY-SA-4.0"),
        ("indicvoices_r", "CC-BY-NC-4.0"),
    ],
)
def test_rejects_unapproved_sources_and_licences(tmp_path: Path, source: str, licence: str) -> None:
    cfg = DataPipelineConfig.from_yaml(CONFIG_PATH)
    wav_p = _write_wav(tmp_path / "x.wav", _make_speech_wave(4.0), sr=24000)
    with pytest.raises(ValueError):
        prepare_dataset(
            raw_records=[
                {
                    "id": "bad_lic",
                    "audio_path": str(wav_p),
                    "text": "यह परीक्षण के लिए एक वाक्य है।",
                    "language": "hi",
                    "speaker_id": "s1",
                    "source": source,
                    "licence": licence,
                }
            ],
            config=cfg,
            out_dir=tmp_path / "out",
        )


def test_config_driven_new_language_requires_zero_code_change(tmp_path: Path) -> None:
    cfg = DataPipelineConfig.from_yaml(CONFIG_PATH)
    wav_mr = _write_wav(tmp_path / "mr.wav", _make_speech_wave(4.0, freq_hz=250.0), sr=24000)
    res = prepare_dataset(
        raw_records=[
            {
                "id": "mr_001",
                "audio_path": str(wav_mr),
                "text": "नमस्कार, आज हवामान खूप छान आहे आणि आपण संध्याकाळी भेटूया.",
                "language": "mr",
                "speaker_id": "mr_spk_1",
                "source": "indicvoices_r",
                "licence": "CC-BY-4.0",
            }
        ],
        config=cfg,
        out_dir=tmp_path / "out_mr",
        languages_override=["mr"],
    )
    assert res["accepted"] == 1


def test_resumable_indicvoices_downloader_and_license_gate(tmp_path: Path) -> None:
    # Reject NC license in dataset card
    with pytest.raises(RuntimeError):
        download_indicvoices_r.download_indicvoices_r(
            language="hi",
            config_path=CONFIG_PATH,
            out_dir=tmp_path / "dl",
            max_hours=0.01,
            card_fetcher=lambda *_args: "---\nlicense: cc-by-nc-4.0\n---\n",
            row_iterator=[],
        )

    def make_wav_bytes(freq: float) -> bytes:
        buf = io.BytesIO()
        sf.write(buf, _make_speech_wave(4.0, freq_hz=freq), 24000, format="WAV", subtype="PCM_16")
        return buf.getvalue()

    fake_rows = [
        {
            "id": f"ivr_{i}",
            "audio_bytes": make_wav_bytes(200.0 + i * 20),
            "audio_ext": ".wav",
            "text": "आज का मौसम बहुत अच्छा है।",
            "speaker_id": f"spk_{i}",
            "duration": 4.0,
        }
        for i in range(4)
    ]

    # Cap max_hours at 0.002h = 7.2s -> first 2 clips (8s) downloaded, then stops.
    s1 = download_indicvoices_r.download_indicvoices_r(
        language="hi",
        config_path=CONFIG_PATH,
        out_dir=tmp_path / "dl",
        max_hours=0.002,
        card_fetcher=lambda *_args: "---\nlicense: cc-by-4.0\n---\n",
        row_iterator=fake_rows,
    )
    assert s1["added"] == 2
    assert s1["total_clips"] == 2

    # Resume with higher cap 0.01h -> adds ONLY the remaining 2 clips without duplication.
    s2 = download_indicvoices_r.download_indicvoices_r(
        language="hi",
        config_path=CONFIG_PATH,
        out_dir=tmp_path / "dl",
        max_hours=0.01,
        card_fetcher=lambda *_args: "---\nlicense: cc-by-4.0\n---\n",
        row_iterator=fake_rows,
    )
    assert s2["added"] == 2
    assert s2["total_clips"] == 4
    manifest_lines = Path(s2["manifest_path"]).read_text(encoding="utf-8").splitlines()
    assert len(manifest_lines) == 4


def test_resumable_common_voice_archive_extractor_and_cli_smoke(tmp_path: Path) -> None:
    archive_path = tmp_path / "cv_hi.tar.gz"
    tsv_lines = ["client_id\tpath\tsentence"]
    with tarfile.open(archive_path, "w:gz") as tf:
        for i in range(4):
            buf = io.BytesIO()
            sf.write(buf, _make_speech_wave(3.8, freq_hz=230.0 + i * 25), 24000, format="WAV", subtype="PCM_16")
            raw_bytes = buf.getvalue()
            info = tarfile.TarInfo(name=f"cv-corpus/hi/clips/clip_{i}.wav")
            info.size = len(raw_bytes)
            tf.addfile(info, io.BytesIO(raw_bytes))
            tsv_lines.append(
                f"client_{i}\tclip_{i}.wav\tकृपया अपनी परीक्षा की तारीख़ यहाँ स्पष्ट रूप से लिखें नंबर {i}।"
            )

        tsv_bytes = ("\n".join(tsv_lines) + "\n").encode("utf-8")
        tsv_info = tarfile.TarInfo(name="cv-corpus/hi/validated.tsv")
        tsv_info.size = len(tsv_bytes)
        tf.addfile(tsv_info, io.BytesIO(tsv_bytes))

    # First pass capped at 0.002h = 7.2s -> 2 clips
    cv1 = download_common_voice.prepare_common_voice_archive(
        language="hi",
        config_path=CONFIG_PATH,
        out_dir=tmp_path / "cv_raw",
        archive_path=archive_path,
        max_hours=0.002,
    )
    assert cv1["added"] == 2

    # Second pass resumes remaining 2 clips
    cv2 = download_common_voice.prepare_common_voice_archive(
        language="hi",
        config_path=CONFIG_PATH,
        out_dir=tmp_path / "cv_raw",
        archive_path=archive_path,
        max_hours=0.05,
    )
    assert cv2["added"] == 2
    assert cv2["total_clips"] == 4

    # Smoke test CLI prepare_data.py end-to-end on the extracted Common Voice fixture
    out_dir = tmp_path / "cli_out"
    stats_out = tmp_path / "cli_stats.md"
    exit_code = prepare_data.main(
        [
            "--config",
            str(CONFIG_PATH),
            "--inputs",
            str(tmp_path / "cv_raw" / "hi"),
            "--out_dir",
            str(out_dir),
            "--stats_out",
            str(stats_out),
            "--no-asr",
        ]
    )
    assert exit_code == 0
    assert stats_out.exists()
    assert (out_dir / "train.jsonl").exists()
    assert (out_dir / "val.jsonl").exists()
    assert (out_dir / "test.jsonl").exists()
