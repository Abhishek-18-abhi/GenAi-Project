"""Email validation, phone validation, and SMTP / SMS OTP delivery helpers."""

import asyncio
from email.message import EmailMessage
import logging
import re
import smtplib
import ssl

import httpx

from app.config import Settings

logger = logging.getLogger(__name__)

_EMAIL_REGEX = re.compile(r"^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$")

_DISPOSABLE_OR_PLACEHOLDER_DOMAINS = frozenset(
    {
        "example.com",
        "example.org",
        "example.net",
        "test.com",
        "test.org",
        "fake.com",
        "invalid.com",
        "localhost",
        "mailinator.com",
        "tempmail.com",
        "throwawaymail.com",
        "yopmail.com",
        "guerrillamail.com",
        "10minutemail.com",
        "trashmail.com",
        "university.edu",
    }
)


def validate_real_email(email: str) -> str:
    """Validate email syntax and reject known disposable or placeholder domains."""
    cleaned = email.strip().lower()
    if not _EMAIL_REGEX.match(cleaned) or ".." in cleaned:
        raise ValueError("Please enter a valid email address.")
    local_part, domain = cleaned.split("@", 1)
    if not local_part or domain.startswith(".") or domain.endswith("."):
        raise ValueError("Please enter a valid email address.")
    if domain in _DISPOSABLE_OR_PLACEHOLDER_DOMAINS:
        raise ValueError(
            f"Disposable or placeholder email domain '{domain}' is not allowed. Use a real email."
        )
    return cleaned


def validate_phone_number(phone: str) -> str:
    """Normalize and validate international/local mobile phone numbers (10-15 digits)."""
    cleaned = re.sub(r"[\s\-().]", "", phone.strip())
    if cleaned.startswith("+"):
        digits = cleaned[1:]
        if not digits.isdigit() or not (10 <= len(digits) <= 15):
            raise ValueError("Enter a valid phone number with country code (10-15 digits).")
        return f"+{digits}"
    if not cleaned.isdigit() or not (10 <= len(cleaned) <= 15):
        raise ValueError("Enter a valid 10 to 15 digit phone number.")
    return cleaned


def format_e164_phone(phone: str, default_country_code: str = "+91") -> str:
    """Format a validated phone number as E.164 (prepending default_country_code for 10-digit local numbers)."""
    cleaned = re.sub(r"[\s\-().]", "", phone.strip())
    if cleaned.startswith("+"):
        return cleaned
    cc = default_country_code.strip() or "+91"
    if not cc.startswith("+"):
        cc = f"+{cc}"
    if len(cleaned) == 10:
        return f"{cc}{cleaned}"
    if len(cleaned) == 11 and cleaned.startswith("0"):
        return f"{cc}{cleaned[1:]}"
    return f"+{cleaned}"


def validate_password_strength(password: str, confirm_password: str) -> None:
    """Ensure passwords match and meet minimum security rules."""
    if password != confirm_password:
        raise ValueError("Passwords do not match.")
    if len(password) < 8:
        raise ValueError("Password must be at least 8 characters long.")
    if not any(ch.isalpha() for ch in password) or not any(ch.isdigit() for ch in password):
        raise ValueError("Password must include at least one letter and one number.")


def _send_smtp_sync(settings: Settings, to_email: str, subject: str, body: str) -> None:
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = settings.smtp_from_email or settings.smtp_user
    msg["To"] = to_email
    msg.set_content(body)

    context = ssl.create_default_context()
    with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=15) as server:
        server.starttls(context=context)
        server.login(settings.smtp_user, settings.smtp_password)
        server.send_message(msg)


async def send_email_notification(
    settings: Settings, to_email: str, subject: str, body: str
) -> bool:
    """Send an email via SMTP if configured; returns True if delivered via SMTP."""
    if settings.smtp_host and settings.smtp_user and settings.smtp_password:
        await asyncio.to_thread(_send_smtp_sync, settings, to_email, subject, body)
        return True
    logger.info("[Email Preview -> %s] %s | %s", to_email, subject, body)
    return False


class TwilioTrialUnverifiedError(RuntimeError):
    """Raised when Twilio Free Trial restricts SMS to Verified Caller IDs (code 21608)."""


def is_twilio_verify_enabled(settings: Settings) -> bool:
    """Return True when Twilio Verify Service SID is configured."""
    return bool(
        settings.twilio_account_sid.strip()
        and settings.twilio_auth_token.strip()
        and settings.twilio_verify_service_sid.strip()
    )


async def start_twilio_verify_sms(settings: Settings, phone: str) -> str:
    """Send a 6-digit SMS OTP via Twilio Verify and return the formatted E.164 number."""
    to_e164 = format_e164_phone(phone, settings.default_phone_country_code)
    url = (
        f"https://verify.twilio.com/v2/Services/"
        f"{settings.twilio_verify_service_sid.strip()}/Verifications"
    )
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(
            url,
            data={"To": to_e164, "Channel": "sms"},
            auth=(settings.twilio_account_sid.strip(), settings.twilio_auth_token.strip()),
        )
        if resp.is_error:
            err_detail = resp.text
            try:
                err_json = resp.json()
                tw_code = err_json.get("code")
                tw_msg = err_json.get("message") or err_detail
                if tw_code == 21608 or "verified caller ids" in tw_msg.lower() or "verified tester" in tw_msg.lower():
                    raise TwilioTrialUnverifiedError(
                        f"Twilio Trial limit: verify {to_e164} in Twilio Console -> "
                        f"Verified Caller IDs ({tw_msg})."
                    )
                err_detail = f"Twilio Verify error {tw_code}: {tw_msg}"
            except ValueError:
                pass
            raise RuntimeError(err_detail)
    return to_e164


async def check_twilio_verify_sms(settings: Settings, phone: str, code: str) -> bool:
    """Check an SMS OTP code against Twilio Verify and return True if approved."""
    to_e164 = format_e164_phone(phone, settings.default_phone_country_code)
    url = (
        f"https://verify.twilio.com/v2/Services/"
        f"{settings.twilio_verify_service_sid.strip()}/VerificationCheck"
    )
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(
            url,
            data={"To": to_e164, "Code": code.strip()},
            auth=(settings.twilio_account_sid.strip(), settings.twilio_auth_token.strip()),
        )
        if resp.is_error:
            return False
        try:
            body = resp.json()
        except ValueError:
            return False
    return isinstance(body, dict) and body.get("status") == "approved"


async def send_phone_otp(settings: Settings, phone: str, code: str) -> bool:
    """Send SMS OTP to the user's phone via Twilio, Fast2SMS, or custom SMS webhook."""
    msg = f"Your PaperLens verification code is: {code}. Valid for 10 minutes."

    # 1. Twilio Programmable SMS (global E.164 delivery)
    if (
        settings.twilio_account_sid.strip()
        and settings.twilio_auth_token.strip()
        and settings.twilio_from_number.strip()
    ):
        to_e164 = format_e164_phone(phone, settings.default_phone_country_code)
        from_e164 = format_e164_phone(
            settings.twilio_from_number.strip(), settings.default_phone_country_code
        )
        url = (
            f"https://api.twilio.com/2010-04-01/Accounts/"
            f"{settings.twilio_account_sid.strip()}/Messages.json"
        )
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(
                url,
                data={
                    "To": to_e164,
                    "From": from_e164,
                    "Body": msg,
                },
                auth=(settings.twilio_account_sid.strip(), settings.twilio_auth_token.strip()),
            )
            if resp.is_error:
                err_detail = resp.text
                try:
                    err_json = resp.json()
                    tw_code = err_json.get("code")
                    tw_msg = err_json.get("message") or err_detail
                    if tw_code == 21608 or "verified caller ids" in tw_msg.lower() or "verified tester" in tw_msg.lower():
                        raise TwilioTrialUnverifiedError(
                            f"Twilio Trial limit: verify {to_e164} in Twilio Console -> "
                            f"Phone Numbers -> Verified Caller IDs ({tw_msg})."
                        )
                    if tw_code == 21408:
                        err_detail = (
                            f"Enable SMS Geo Permissions for {to_e164[:3]} in Twilio Console -> "
                            f"Messaging -> Settings -> Geo permissions ({tw_msg})."
                        )
                    else:
                        err_detail = f"Twilio error {tw_code}: {tw_msg}"
                except ValueError:
                    pass
                raise RuntimeError(err_detail)
        return True

    # 2. Fast2SMS (India quick SMS OTP route)
    if settings.fast2sms_api_key.strip():
        digits_only = re.sub(r"\D", "", phone)
        local_number = digits_only[-10:] if len(digits_only) >= 10 else digits_only
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(
                "https://www.fast2sms.com/dev/bulkV2",
                headers={
                    "authorization": settings.fast2sms_api_key.strip(),
                    "Content-Type": "application/json",
                },
                json={
                    "route": "q",
                    "message": msg,
                    "language": "english",
                    "flash": 0,
                    "numbers": local_number,
                },
            )
            if resp.is_error:
                raise RuntimeError(f"Fast2SMS delivery failed ({resp.status_code}): {resp.text}")
            try:
                body = resp.json()
            except ValueError:
                body = {}
            if isinstance(body, dict) and body.get("return") is False:
                raise RuntimeError(
                    f"Fast2SMS rejected request: {body.get('message') or resp.text}"
                )
        return True

    # 3. Custom SMS Webhook (MSG91 / AWS SNS proxy / etc.)
    if settings.sms_webhook_url.strip():
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(
                settings.sms_webhook_url.strip(),
                json={"phone": phone, "code": code, "message": msg},
            )
            resp.raise_for_status()
        return True

    logger.warning("[SMS NOT CONFIGURED -> %s] Real SMS provider required.", phone)
    return False
