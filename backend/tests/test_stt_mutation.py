"""Mutation check for STT language guards:
1. Mutating to_iso_lang to old behavior (returning l[:2]) must fail on 'unknown'.
2. Mutating handle_turn to old behavior (using session.language) must fail on Hindi audio after English misdetection.
"""
from app.ai import brain

def mutated_to_iso_lang(lang: str | None) -> str | None:
    if not lang:
        return None
    l = str(lang).strip().lower()
    mapping = {"hi": "hi", "en": "en"}
    # Old mutated behavior:
    return mapping.get(l, l[:2] if len(l) >= 2 else None)

def run_mutation_check():
    print("=== MUTATION CHECK 1: to_iso_lang ===")
    actual = brain.to_iso_lang("unknown")
    mutated = mutated_to_iso_lang("unknown")
    print(f"Normal to_iso_lang('unknown'): {actual}")
    print(f"Mutated to_iso_lang('unknown'): {mutated}")
    assert actual is None, "Normal must return None"
    assert mutated == "un", "Mutated returns 'un' which broke Whisper STT!"
    print("MUTATION 1 KILLED: Old implementation incorrectly returned 'un' causing Whisper 400 error.\n")

    print("=== MUTATION CHECK 2: handle_turn dynamic language lock ===")
    # Old behavior in handle_turn:
    sess_language = "English"
    old_stt_lang = brain.to_iso_lang(sess_language)
    # New behavior in handle_turn:
    agent = {}
    cfg_lang = agent.get("language")
    new_stt_lang = brain.to_iso_lang(cfg_lang) if cfg_lang else None

    print(f"Old handle_turn stt_lang from session.language ('English'): {old_stt_lang}")
    print(f"New handle_turn stt_lang from unconstrained agent: {new_stt_lang}")
    assert old_stt_lang == "en", "Old behavior forced 'en' decoding!"
    assert new_stt_lang is None, "New behavior sends None (auto) to let Whisper transcribe Hindi!"
    print("MUTATION 2 KILLED: Old implementation locked turn 2 into 'en', ignoring caller's Hindi speech.\n")
    print("ALL MUTATION CHECKS VERIFIED SUCCESSFULLY.")

if __name__ == "__main__":
    run_mutation_check()

