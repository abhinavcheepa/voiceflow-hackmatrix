# voice-core Security, Data Privacy & Legal Compliance

## 1. Service-to-Service Authentication & Tenant Isolation

### 1.1 Machine-to-Machine Authentication
- `voice-core` rejects all traffic lacking a high-entropy internal token:
  - Header: `Authorization: Bearer <VOICE_CORE_SERVICE_KEY>`
  - Key Entropy: Minimum 32 bytes (256-bit cryptographically secure random string, rotation interval: 90 days).
  - Validation: Constant-time comparison via `hmac.compare_digest` to prevent timing attacks.

### 1.2 Tenant Segregation & Access Control
- Every API invocation requires an authenticated per-tenant API key.
- Tenant Isolation is enforced at the application and query layer:
  - All database queries for voices, audio assets, and telemetry are strictly scoped by `tenant_id` resolved from the validated API key.
  - Client-supplied `X-Tenant-ID` headers are ignored to prevent tenant spoofing.
- Storage Segregation: Assets are compartmentalized by tenant prefixes:
  `s3://voiceflow-assets/tenants/{tenant_id}/voices/{voice_id}/`
- Service boundary blocks cross-tenant access; attempting to synthesize audio or retrieve assets belonging to another tenant returns `HTTP 404 Not Found`.

---

## 2. Personal Data Protection & Consent Workflows (Legal Review Pending)

> [!CAUTION]
> **FLAG FOR LEGAL COUNSEL REVIEW**: Voice biometric data constitutes sensitive personal identifiable information (PII). All consent workflows and data retention rules must undergo formal legal audit prior to production launch. No statutory compliance under DPDP Act 2023 or IT Act 2000 is claimed or verified at this stage.

### 2.1 Acoustic Consent Declaration (Draft - Subject to Legal Review)
Before any voice clone model can be generated or utilized, the business owner must record the following declaration:

> *"Main [Owner Name], [Business Name] ka maalik, VoiceFlow AI ko apni aawaaz clone karne aur grahakon ko automated WhatsApp voice notes va call par jawab dene ki anumati deta hoon. Main ise kabhi bhi dashboard se revoke kar sakta hoon."*
>
> *(English: "I [Owner Name], owner of [Business Name], hereby grant consent to VoiceFlow AI to clone my voice for automated WhatsApp voice notes and phone calls to my customers. I retain the right to revoke this consent at any time.")*

### 2.2 Consent Verification Gate (Roadmap Implementation)
1. **Consent Record**: Current core implementation persists `consent_text`, `sample_audio_sha256`, `consent_audio_sha256`, client IP, user agent, and timestamp into `voice_consents`.
2. **Planned Verification Gates**:
   - Verbatim transcript matching via STT against the recorded declaration.
   - Acoustic speaker similarity verification against the reference sample.
   - Cloning is blocked if consent record is missing or revoked.

### 2.3 Right to Erasure & Immediate Revocation
- When an owner revokes consent in the dashboard:
  - Status is updated to `revoked`.
  - All downstream TTS requests referencing the `voice_id` immediately fail with `HTTP 403 Forbidden` / `404 Not Found`.
  - Background worker deletes associated audio files and database records.

---

## 3. Synthetic Audio Watermarking & Provenance (Planned Architecture)

> [!NOTE]
> Synthetic audio watermarking is a planned capability on the roadmap. It is not currently implemented in voice-core.

1. **Planned Acoustic Watermarking**:
   - Psychoacoustically masked spread-spectrum signals (e.g., AudioSeal / WavMark algorithm).
   - Robustness across lossy codecs (Opus, MP3).
2. **Provenance Metadata**:
   - Audio metadata tags indicating synthetic generation timestamp and tenant identifier.

---

## 4. Secrets Management & Operational Security

| Secret / Credential | Scope | Storage Mechanism | Access Restrictions |
| :--- | :--- | :--- | :--- |
| `VOICE_CORE_SERVICE_KEY` | `voice-core` / Backend | AWS Secrets Manager / Vault | App & voice-core runtime containers only |
| `SARVAM_API_KEY` | `voice-core` | Environment variable (Vault injected) | voice-core adapter only |
| `ELEVENLABS_API_KEY` | `voice-core` | Environment variable (Vault injected) | voice-core fallback adapter only |
| `DB_PASSWORD` (Postgres) | Backend / `voice-core` | Secrets Manager | Private VPC access only |
| `AWS_S3_SECRET_KEY` | Asset storage | IAM Instance Profile / Pod Identity | Zero hardcoded keys |

