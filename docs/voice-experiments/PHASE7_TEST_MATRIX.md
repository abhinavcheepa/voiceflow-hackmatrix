# Phase 7 Test Coverage Matrix (`feature/indic-tts-scratch`)

Every security, gating, fallback, consent, and microservice requirement from Phase 7 mapped to its exact automated test case (zero `MISSING` rows remain).

| # | Required Behaviour / Edge Case | Status | Exact Test Name |
|---|---|---|---|
| 1 | Service refuses to start without `INDIC_TTS_TOKEN` | Covered | `indic-tts/tests/test_phase7_service.py::test_service_refuses_to_start_without_token` |
| 2 | `INDIC_TTS_TOKEN` required on every route except `/healthz` | Covered | `indic-tts/tests/test_phase7_service.py::test_token_required_on_all_routes_except_healthz_and_constant_time_compare` |
| 3 | Constant-time compare (`hmac.compare_digest`) used for token auth | Covered | `indic-tts/tests/test_phase7_service.py::test_token_required_on_all_routes_except_healthz_and_constant_time_compare` |
| 4 | Text longer than the 1000-char limit rejected (`422`) | Covered | `indic-tts/tests/test_phase7_service.py::test_security_limits_consent_tenant_and_redacted_logs` |
| 5 | Oversize request body rejected (`413`) | Covered | `indic-tts/tests/test_phase7_service.py::test_oversize_body_rejected_413` |
| 6 | Per-voice and per-tenant rate limits return `429` (`Retry-After`) | Covered | `indic-tts/tests/test_phase7_service.py::test_per_voice_and_per_tenant_rate_limits_429` |
| 7 | Queue timeout / concurrency limit returns `503` | Covered | `indic-tts/tests/test_phase7_service.py::test_queue_timeout_and_synth_timeout_return_503` |
| 8 | Hard synthesis timeout returns `503` | Covered | `indic-tts/tests/test_phase7_service.py::test_queue_timeout_and_synth_timeout_return_503` |
| 9 | Missing consent blocks synthesis (`404`) | Covered | `indic-tts/tests/test_phase7_service.py::test_security_limits_consent_tenant_and_redacted_logs` |
| 10 | Revoked consent blocks synthesis (`403`) | Covered | `indic-tts/tests/test_phase7_service.py::test_security_limits_consent_tenant_and_redacted_logs` |
| 11 | Tenant mismatch blocked (`403`) | Covered | `indic-tts/tests/test_phase7_service.py::test_security_limits_consent_tenant_and_redacted_logs` & `voice-core/tests/test_voice_core.py::test_consent_verified_and_wer_score_require_trusted_service` |
| 12 | Client-supplied `X-Tenant-Id` ignored | Covered | `indic-tts/tests/test_phase7_service.py::test_security_limits_consent_tenant_and_redacted_logs` |
| 13 | Raw reference audio rejected on `/v1/synthesize` (`422`) | Covered | `indic-tts/tests/test_phase7_service.py::test_security_limits_consent_tenant_and_redacted_logs` |
| 14 | Unavailable language falls back to the base TTS provider | Covered | `backend/tests/test_indicvoice_provider.py::test_unavailable_language_and_timeout_fallback_and_channel_steps` |
| 15 | Consent failure does NOT fall back silently | Covered | `backend/tests/test_indicvoice_provider.py::test_consent_failure_never_falls_back` |
| 16 | Provider off by default (`VOICE_PROVIDER` unset / router excluded) | Covered | `backend/tests/test_indicvoice_provider.py::test_indicvoice_off_by_default` |
| 17 | Experimental language blocked unless owner explicitly opted in | Covered | `backend/tests/test_indicvoice_provider.py::test_language_badges_and_experimental_opt_in` |
| 18 | Language status badges come from `language_status.json` (`unavailable` without checkpoint) | Covered | `indic-tts/tests/test_phase7_service.py::test_languages_unavailable_without_checkpoint_even_when_status_file_says_stable` & `::test_languages_reads_badges_when_model_ready` |
| 19 | Audit log and logger records contain no token or customer text | Covered | `indic-tts/tests/test_phase7_service.py::test_security_limits_consent_tenant_and_redacted_logs` |
| 20 | `consent_verified` & `wer_score` restricted to trusted backend service (`403` otherwise) | Covered | `voice-core/tests/test_voice_core.py::test_consent_verified_and_wer_score_require_trusted_service` |
| 21 | Upload endpoint limits: auth, size (`413`), duration (`30s`), format decode, UUID filenames, temp cleanup, rate limit (`429`) | Covered | `backend/tests/test_indicvoice_provider.py::test_enroll_upload_security_limits_and_temp_cleanup` |

