"""Transactional email for one-time codes (sign-up, forgotten password), via Brevo's free tier.

OTP is only enforced when BOTH BREVO_API_KEY and BREVO_SENDER_EMAIL are set, so
until the owner configures a (free) Brevo account, signup stays open and no one
is locked out. The sender email must be a verified sender in the Brevo account.
"""
import logging
import os

import httpx

log = logging.getLogger("voiceflow.mailer")

BREVO_API_URL = "https://api.brevo.com/v3/smtp/email"


def otp_enabled() -> bool:
    return bool(os.getenv("BREVO_API_KEY", "").strip() and os.getenv("BREVO_SENDER_EMAIL", "").strip())


def send_otp(to_email: str, code: str, what: str = "verification") -> bool:
    """Send the 6-digit code. Returns True on success. Only call when otp_enabled()."""
    key = os.getenv("BREVO_API_KEY", "").strip()
    sender = os.getenv("BREVO_SENDER_EMAIL", "").strip()
    sender_name = (os.getenv("BREVO_SENDER_NAME", "") or "VoiceGuru AI").strip()
    if not key or not sender:
        log.error("[mailer] BREVO_API_KEY/BREVO_SENDER_EMAIL missing; cannot send OTP")
        return False
    try:
        r = httpx.post(
            BREVO_API_URL,
            headers={"api-key": key, "content-type": "application/json", "accept": "application/json"},
            json={
                "sender": {"name": sender_name, "email": sender},
                "to": [{"email": to_email}],
                "subject": f"Your VoiceGuru {what} code",
                "htmlContent": (
                    f"<p>Your VoiceGuru {what} code is <b style='font-size:20px'>{code}</b>.</p>"
                    "<p>It expires in 10 minutes. If you didn't request this, ignore this email.</p>"
                ),
                "textContent": f"Your VoiceGuru {what} code is {code}. It expires in 10 minutes.",
            },
            timeout=15,
        )
        if r.status_code // 100 == 2:
            return True
        log.error("[mailer] Brevo send failed: %s %s", r.status_code, r.text[:200])
        return False
    except Exception as e:  # network / DNS / timeout
        log.error("[mailer] Brevo send error: %s", e)
        return False
