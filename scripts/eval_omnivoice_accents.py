"""Offline OmniVoice accent & similarity evaluation harness (F164).

Generates 12 fixed sentences per language (hi, mr, ta, en) using:
  (a) cloning from backend/tests/data/own_voice/sample.wav
  (b) voice design with accent instruction
Reports RTF, peak memory, speaker-embedding similarity (or NOT VERIFIED),
and emits a native-speaker listening-test sheet (1-5 scales).
"""
from __future__ import annotations

import argparse
import csv
import os
import sys
import tempfile
import time
import tracemalloc
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OWN_VOICE_DIR = ROOT / "backend" / "tests" / "data" / "own_voice"
OUT_DIR = ROOT / "eval_outputs"

SENTENCES: dict[str, list[str]] = {
    "hi": [
        "नमस्ते, वॉइसफ़्लो क्लिनिक में आपका स्वागत है।",
        "मेरा नाम राजेश शर्मा है और मैं मुंबई से बोल रहा हूँ।",
        "आपका अपॉइंटमेंट कल सुबह 10 बजकर 30 मिनट पर तय है।",
        "कुल बिल 1,450 रुपये 50 पैसे हुआ है।",
        "दुकान का पता 42 एमजी रोड, पुणे 411001 है।",
        "कृपया रोज़ सुबह 500 मिलीग्राम की एक गोली लें।",
        "हमारा क्लिनिक सोमवार से शनिवार सुबह 9 से शाम 7 बजे तक खुला रहता है।",
        "ऑर्डर नंबर VF-2048 सफलतापूर्वक दर्ज हो गया है।",
        "दिल्ली से जयपुर की दूरी लगभग 280 किलोमीटर है।",
        "कृपया अपनी बुकिंग की पुष्टि के लिए एक दबाएँ।",
        "अनीता वर्मा का पार्सल 3 किलोग्राम का है।",
        "धन्यवाद, आपका दिन शुभ हो।",
    ],
    "mr": [
        "नमस्कार, व्हॉइसफ्लो क्लिनिकमध्ये तुमचे स्वागत आहे.",
        "माझे नाव प्रिया देशमुख आहे आणि मी पुण्यातून बोलत आहे.",
        "तुमची भेट उद्या सकाळी 11 वाजून 15 मिनिटांनी निश्चित झाली आहे.",
        "एकूण रक्कम 2,300 रुपये झाली आहे.",
        "पत्ता 18 कर्वे रोड, कोथरूड, पुणे 411038 आहे.",
        "दररोज रात्री 250 मिलीलिटर कोमट पाणी प्या.",
        "आमचे केंद्र सोमवार ते शनिवार सकाळी 9 ते संध्याकाळी 8 पर्यंत सुरू असते.",
        "नोंदणी क्रमांक MH-9072 जतन केला आहे.",
        "पुणे ते नाशिक अंतर सुमारे 210 किलोमीटर आहे.",
        "कृपया पुष्टीसाठी होय म्हणा किंवा 2 दाबा.",
        "संदीप कुलकर्णी यांचे वजन 68 किलोग्रॅम आहे.",
        "धन्यवाद, पुन्हा भेटूया.",
    ],
    "ta": [
        "வணக்கம், வாய்ஸ்ஃப்ளோ கிளினிக்கிற்கு உங்களை வரவேற்கிறோம்.",
        "என் பெயர் கார்த்திக் சுப்பிரமணியன், நான் சென்னையிலிருந்து பேசுகிறேன்.",
        "உங்கள் சந்திப்பு நாளை காலை 10 மணி 45 நிமிடத்திற்கு உறுதியானது.",
        "மொத்த கட்டணம் 1,850 ரூபாய் ஆகும்.",
        "முகவரி 75 அண்ணா சாலை, சென்னை 600002.",
        "தினமும் 100 மில்லிகிராம் மருந்து எடுத்துக் கொள்ளவும்.",
        "எங்கள் மையம் திங்கள் முதல் சனி வரை காலை 9 முதல் இரவு 7 வரை திறந்திருக்கும்.",
        "பதிவு எண் TN-5519 வெற்றிகரமாக சேமிக்கப்பட்டது.",
        "சென்னையில் இருந்து மதுரை தூரம் சுமார் 460 கிலோமீட்டர்.",
        "உறுதிப்படுத்த ஒன்று அழுத்தவும்.",
        "மீனாட்சி சுந்தரம் அவர்களின் எடை 54 கிலோகிராம்.",
        "நன்றி, மீண்டும் சந்திப்போம்.",
    ],
    "en": [
        "Hello, welcome to VoiceGuru clinic.",
        "My name is Arjun Mehta, calling from Bengaluru.",
        "Your appointment is confirmed for tomorrow at 10:30 AM.",
        "The total invoice amount is 1,450 rupees and 50 paise.",
        "Our office is at 42 MG Road, Pune 411001.",
        "Please take one 500 milligram tablet after breakfast.",
        "We are open Monday to Saturday from 9 AM to 7 PM.",
        "Your order reference number VF-2048 has been recorded.",
        "The distance from Mumbai to Pune is about 150 kilometers.",
        "Press 1 to confirm or 2 to reschedule your booking.",
        "Priya Nair ordered 3 kilograms of fresh coffee beans.",
        "Thank you for calling, have a wonderful day.",
    ],
}

ACCENT_INSTRUCTS = {
    "hi": "Indian Hindi speaker, warm natural conversational accent",
    "mr": "Indian Marathi speaker, clear natural Pune accent",
    "ta": "Indian Tamil speaker, clear natural Chennai accent",
    "en": "Indian English speaker, warm clear conversational accent",
}


def write_listening_sheet(rows: list[dict], out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    csv_path = out_dir / "listening_sheet.csv"
    fieldnames = [
        "file", "mode", "lang", "text",
        "rtf", "gen_seconds", "audio_seconds", "rms",
        "accent_1to5", "similarity_1to5", "intelligibility_1to5", "rater", "notes",
    ]
    with csv_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow({k: row.get(k, "") for k in fieldnames})
    return csv_path


def merge_kaggle_outputs(kaggle_dir: Path, out_dir: Path) -> Path:
    """Merge Kaggle notebook results.json and listening_sheet.csv into one scored sheet (network-free)."""
    import json

    results_path = kaggle_dir / "results.json"
    sheet_path = kaggle_dir / "listening_sheet.csv"
    metrics_by_file: dict[str, dict] = {}
    if results_path.is_file():
        for item in json.loads(results_path.read_text(encoding="utf-8")):
            fname = os.path.basename(item.get("file", ""))
            if fname:
                metrics_by_file[fname] = item

    merged: list[dict] = []
    if sheet_path.is_file():
        with sheet_path.open("r", encoding="utf-8", newline="") as f:
            for row in csv.DictReader(f):
                fname = os.path.basename(row.get("file", ""))
                m = metrics_by_file.get(fname, {})
                merged.append({
                    "file": fname,
                    "mode": row.get("mode") or m.get("mode", ""),
                    "lang": row.get("lang") or m.get("lang", ""),
                    "text": row.get("text") or m.get("text", ""),
                    "rtf": m.get("rtf", ""),
                    "gen_seconds": m.get("gen_seconds", ""),
                    "audio_seconds": m.get("audio_seconds", ""),
                    "rms": m.get("rms", ""),
                    "accent_1to5": row.get("accent_1to5", ""),
                    "similarity_1to5": row.get("similarity_1to5", ""),
                    "intelligibility_1to5": row.get("intelligibility_1to5", ""),
                    "rater": row.get("rater", ""),
                    "notes": row.get("notes", ""),
                })
    else:
        for fname, m in metrics_by_file.items():
            merged.append({"file": fname, **m})

    out_path = write_listening_sheet(merged, out_dir)
    print(f"MERGED_KAGGLE_OK rows={len(merged)} sheet={out_path}")
    return out_path


def main() -> int:
    parser = argparse.ArgumentParser(description="OmniVoice offline accent & similarity evaluation harness")
    parser.add_argument("--device", default="cpu", choices=["cpu", "cuda"])
    parser.add_argument("--dry-run", action="store_true", help="Emit manifest and listening sheet without loading model")
    parser.add_argument("--merge-kaggle", type=Path, default=None, help="Directory with Kaggle results.json and listening_sheet.csv")
    args = parser.parse_args()

    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")

    if args.merge_kaggle is not None:
        merge_kaggle_outputs(args.merge_kaggle, OUT_DIR)
        return 0

    rows: list[dict] = []
    if args.dry_run:
        for mode in ("clone", "design"):
            for lang, sents in SENTENCES.items():
                for idx, text in enumerate(sents, 1):
                    rows.append({
                        "file": f"{mode}_{lang}_{idx:02d}.wav",
                        "mode": mode,
                        "lang": lang,
                        "text": text,
                        "rtf": "NOT_RUN",
                        "gen_seconds": "",
                        "audio_seconds": "",
                        "rms": "",
                        "accent_1to5": "",
                        "similarity_1to5": "",
                        "intelligibility_1to5": "",
                        "rater": "",
                        "notes": "",
                    })
        sheet = write_listening_sheet(rows, OUT_DIR)
        print(f"DRY_RUN_OK sentences={len(rows)} sheet={sheet}")
        return 0

    sample_wav = OWN_VOICE_DIR / "sample.wav"
    transcript_file = OWN_VOICE_DIR / "transcript.txt"
    consent_file = OWN_VOICE_DIR / "consent.txt"
    if not (sample_wav.is_file() and transcript_file.is_file() and consent_file.is_file()):
        print("NOT VERIFIED: missing backend/tests/data/own_voice/{sample.wav,transcript.txt,consent.txt}", file=sys.stderr)
        return 2

    import psutil
    import soundfile
    import torch
    from omnivoice import OmniVoice

    local_model = Path(tempfile.gettempdir()) / "voiceflow-omni-qa-model"
    model_path = os.getenv("OMNIVOICE_MODEL") or (str(local_model) if (local_model / "model.safetensors").is_file() else "")
    if not model_path:
        print("NOT VERIFIED: local OmniVoice checkpoint not found", file=sys.stderr)
        return 2

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    tracemalloc.start()
    proc = psutil.Process()
    engine = OmniVoice.from_pretrained(
        model_path,
        device_map=args.device,
        dtype=torch.float32 if args.device == "cpu" else torch.float16,
    )
    prompt = engine.create_voice_clone_prompt(
        ref_audio=str(sample_wav),
        ref_text=transcript_file.read_text(encoding="utf-8").strip(),
        preprocess_prompt=True,
    )

    for mode in ("clone", "design"):
        for lang, sents in SENTENCES.items():
            for idx, text in enumerate(sents, 1):
                t0 = time.perf_counter()
                if mode == "clone":
                    audio = engine.generate(text=text, language=lang, voice_clone_prompt=prompt)[0]
                else:
                    audio = engine.generate(text=text, language=lang, instruct=ACCENT_INSTRUCTS[lang])[0]
                elapsed = time.perf_counter() - t0
                dur = len(audio) / float(engine.sampling_rate)
                rtf = round(elapsed / max(dur, 1e-6), 3)
                peak_mb = round(proc.memory_info().rss / (1024 * 1024), 1)
                wav_out = OUT_DIR / f"{mode}_{lang}_{idx:02d}.wav"
                soundfile.write(str(wav_out), audio, engine.sampling_rate, format="WAV", subtype="PCM_16")
                rows.append({
                    "mode": mode,
                    "language": lang,
                    "sentence_idx": idx,
                    "text": text,
                    "wav_path": str(wav_out.relative_to(ROOT)),
                    "rtf": rtf,
                    "peak_mem_mb": peak_mb,
                    "speaker_similarity": "NOT VERIFIED (no local speaker-embedding model)",
                    "accent_naturalness_1_to_5": "",
                    "similarity_1_to_5": "",
                    "intelligibility_1_to_5": "",
                })

    sheet = write_listening_sheet(rows, OUT_DIR)
    print(f"EVAL_COMPLETE sentences={len(rows)} device={args.device} sheet={sheet}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

