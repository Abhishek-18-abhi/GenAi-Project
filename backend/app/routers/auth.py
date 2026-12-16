"""Authentication, email/phone OTP registration, password reset, and quota routes."""

import base64
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import secrets

from fastapi import APIRouter, Depends, HTTPException, Request, status

from app.config import Settings, get_settings, resolve_hmac_secret
from app.dependencies import AuthenticatedUser, get_current_user, get_store
from app.models import (
    AuthCredentials,
    AuthModeResponse,
    AuthTokenResponse,
    ForgotPasswordStartRequest,
    ForgotPasswordStartResponse,
    ForgotPasswordSubmitRequest,
    ForgotPasswordSubmitResponse,
    ForgotPasswordVerifyRequest,
    MessageResponse,
    NeonForgotResetRequest,
    NeonForgotVerifyRequest,
    NeonRegisterRequest,
    NeonVerifyEmailRequest,
    PhoneOtpStartRequest,
    PhoneOtpStartResponse,
    PhoneOtpVerifyRequest,
    PhoneOtpVerifyResponse,
    RegisterStartRequest,
    RegisterStartResponse,
    RegisterVerifyRequest,
    UserProfile,
    WorkspaceBootstrapResponse,
)
from app.services.neon_auth_client import (
    neon_request_password_reset,
    neon_reset_password_and_send_verify,
    neon_sign_in,
    neon_sign_up_and_send_email_otp,
    neon_verify_email_otp,
)
from app.services.notifier import (
    TwilioTrialUnverifiedError,
    check_twilio_verify_sms,
    format_e164_phone,
    is_twilio_verify_enabled,
    send_email_notification,
    send_phone_otp,
    start_twilio_verify_sms,
    validate_password_strength,
    validate_phone_number,
    validate_real_email,
)
from app.services.store import BaseStore, LocalSQLiteStore, NeonPostgresStore

router = APIRouter(prefix="/api/auth", tags=["auth"])


def _require_app_auth_store(
    store: BaseStore, settings: Settings
) -> LocalSQLiteStore | NeonPostgresStore:
    if settings.is_neon_auth_enabled:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Use Neon Managed Auth when NEON_AUTH_JWKS_URL is enabled.",
        )
    if not isinstance(store, (LocalSQLiteStore, NeonPostgresStore)):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="App-managed auth is unavailable on this storage backend.",
        )
    return store


@router.get("/me", response_model=UserProfile)
async def get_profile(
    user: AuthenticatedUser = Depends(get_current_user),
    store: BaseStore = Depends(get_store),
) -> UserProfile:
    """Return active authenticated user profile and daily usage stats."""
    usage = await store.get_usage(user.id)
    return UserProfile(
        id=user.id,
        email=user.email,
        phone=user.phone,
        email_verified=True,
        phone_verified=True,
        mode=user.mode,
        usage=usage,
    )


@router.get("/bootstrap", response_model=WorkspaceBootstrapResponse)
async def get_workspace_bootstrap(
    user: AuthenticatedUser = Depends(get_current_user),
    store: BaseStore = Depends(get_store),
) -> WorkspaceBootstrapResponse:
    """Return user profile, daily usage, and PDF library in a single round trip."""
    usage, documents = await store.get_workspace_snapshot(user.id)
    return WorkspaceBootstrapResponse(
        user=UserProfile(
            id=user.id,
            email=user.email,
            phone=user.phone,
            email_verified=True,
            phone_verified=True,
            mode=user.mode,
            usage=usage,
        ),
        documents=documents,
    )


def _get_otp_hmac_secret(settings: Settings) -> bytes:
    return resolve_hmac_secret(settings)


def _sign_otp_token(settings: Settings, payload_obj: dict) -> str:
    payload = json.dumps(payload_obj).encode("utf-8")
    payload_b64 = base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")
    sig = hmac.new(
        _get_otp_hmac_secret(settings), payload_b64.encode("ascii"), hashlib.sha256
    ).hexdigest()
    return f"{payload_b64}.{sig}"


@router.post("/phone-otp/start", response_model=PhoneOtpStartResponse)
async def start_phone_otp(
    body: PhoneOtpStartRequest,
    settings: Settings = Depends(get_settings),
) -> PhoneOtpStartResponse:
    """Validate optional email + phone and issue a stateless HMAC-signed Phone OTP."""
    try:
        if body.email is not None:
            validate_real_email(body.email)
        valid_phone = validate_phone_number(body.phone)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    exp = int((datetime.now(timezone.utc) + timedelta(minutes=10)).timestamp())
    if is_twilio_verify_enabled(settings):
        try:
            to_e164 = await start_twilio_verify_sms(settings, valid_phone)
        except TwilioTrialUnverifiedError:
            to_e164 = format_e164_phone(valid_phone, settings.default_phone_country_code)
            return PhoneOtpStartResponse(
                challenge_token=_sign_otp_token(
                    settings, {"phone": to_e164, "provider": "email_fallback", "exp": exp}
                ),
                phone=to_e164,
                message=(
                    f"Twilio Trial only sends SMS to verified caller IDs, so SMS for {to_e164} "
                    "was skipped — verifying via Email OTP instead."
                ),
                phone_delivery="email_fallback",
                preview_phone_code=None,
            )
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"Could not deliver SMS OTP to {valid_phone}: {exc}",
            ) from exc
        return PhoneOtpStartResponse(
            challenge_token=_sign_otp_token(
                settings, {"phone": to_e164, "provider": "twilio_verify", "exp": exp}
            ),
            phone=to_e164,
            message=f"SMS verification code sent to {to_e164}. Check your phone.",
            phone_delivery="sms",
            preview_phone_code=None,
        )

    code = f"{secrets.randbelow(900000) + 100000}"
    code_hash = hashlib.sha256(code.encode("utf-8")).hexdigest()
    challenge_token = _sign_otp_token(
        settings, {"phone": valid_phone, "hash": code_hash, "exp": exp}
    )

    try:
        phone_sent = await send_phone_otp(settings, valid_phone, code)
    except TwilioTrialUnverifiedError:
        to_e164 = format_e164_phone(valid_phone, settings.default_phone_country_code)
        return PhoneOtpStartResponse(
            challenge_token=_sign_otp_token(
                settings, {"phone": to_e164, "provider": "email_fallback", "exp": exp}
            ),
            phone=to_e164,
            message=(
                f"Twilio Trial only sends SMS to verified caller IDs, so SMS for {to_e164} "
                "was skipped — verifying via Email OTP instead."
            ),
            phone_delivery="email_fallback",
            preview_phone_code=None,
        )
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Could not deliver SMS OTP to {valid_phone}: {exc}",
        ) from exc

    if not phone_sent and not settings.dev_otp_preview:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "Real SMS OTP delivery is not configured yet. Add Twilio "
                "(TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN, TWILIO_FROM_NUMBER), "
                "FAST2SMS_API_KEY, or SMS_WEBHOOK_URL in backend/.env."
            ),
        )

    return PhoneOtpStartResponse(
        challenge_token=challenge_token,
        phone=valid_phone,
        message=(
            f"SMS verification code sent to {valid_phone}. Check your phone."
            if phone_sent
            else f"Phone OTP generated for {valid_phone}."
        ),
        phone_delivery="sms" if phone_sent else "preview",
        preview_phone_code=None if phone_sent or not settings.dev_otp_preview else code,
    )


async def _verify_phone_otp_token(
    settings: Settings, challenge_token: str, code: str
) -> str:
    try:
        payload_b64, sig = challenge_token.split(".", 1)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid OTP session."
        ) from exc

    expected_sig = hmac.new(
        _get_otp_hmac_secret(settings), payload_b64.encode("ascii"), hashlib.sha256
    ).hexdigest()
    if not hmac.compare_digest(sig, expected_sig):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid OTP verification token."
        )

    padding = "=" * (-len(payload_b64) % 4)
    payload = json.loads(base64.urlsafe_b64decode(payload_b64 + padding).decode("utf-8"))
    if int(payload.get("exp", 0)) < int(datetime.now(timezone.utc).timestamp()):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Phone OTP expired. Request a new code."
        )

    if payload.get("provider") == "email_fallback":
        return str(payload["phone"])

    if payload.get("provider") == "twilio_verify":
        approved = await check_twilio_verify_sms(settings, str(payload["phone"]), code)
        if not approved:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail="Phone OTP code is incorrect."
            )
    else:
        candidate_hash = hashlib.sha256(code.strip().encode("utf-8")).hexdigest()
        if not hmac.compare_digest(candidate_hash, str(payload.get("hash", ""))):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail="Phone OTP code is incorrect."
            )

    return str(payload["phone"])


@router.get("/mode", response_model=AuthModeResponse)
async def get_auth_mode(settings: Settings = Depends(get_settings)) -> AuthModeResponse:
    """Return active auth mode so Python-served UI picks the right auth flow."""
    return AuthModeResponse(
        neon_auth_enabled=settings.is_neon_auth_enabled,
        twilio_sms_enabled=is_twilio_verify_enabled(settings),
    )


@router.post("/phone-otp/verify", response_model=PhoneOtpVerifyResponse)
async def verify_phone_otp(
    body: PhoneOtpVerifyRequest,
    settings: Settings = Depends(get_settings),
) -> PhoneOtpVerifyResponse:
    """Verify stateless HMAC Phone OTP token."""
    phone = await _verify_phone_otp_token(settings, body.challenge_token, body.code)
    return PhoneOtpVerifyResponse(verified=True, phone=phone)


@router.post("/register/start", response_model=RegisterStartResponse)
async def start_registration(
    body: RegisterStartRequest,
    store: BaseStore = Depends(get_store),
    settings: Settings = Depends(get_settings),
) -> RegisterStartResponse:
    """Validate real email, phone, and password match, then send Email + Phone OTPs."""
    app_store = _require_app_auth_store(store, settings)
    try:
        valid_email = validate_real_email(body.email)
        valid_phone = validate_phone_number(body.phone)
        validate_password_strength(body.password, body.confirm_password)
        challenge_id, email_code, phone_code = app_store.create_registration_challenge(
            valid_email, valid_phone, body.password
        )
    except ValueError as exc:
        code = (
            status.HTTP_409_CONFLICT
            if "already registered" in str(exc).lower()
            else status.HTTP_400_BAD_REQUEST
        )
        raise HTTPException(status_code=code, detail=str(exc)) from exc

    email_sent = await send_email_notification(
        settings,
        valid_email,
        "PaperLens — Verify Your Email Address",
        (
            f"Welcome to PaperLens!\n\n"
            f"Your Email Authorization Code is: {email_code}\n"
            f"This code expires in 10 minutes."
        ),
    )
    phone_fallback = False
    try:
        phone_sent = await send_phone_otp(settings, valid_phone, phone_code)
    except TwilioTrialUnverifiedError as exc:
        if not (email_sent or settings.dev_otp_preview):
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"Could not deliver SMS OTP to {valid_phone}: {exc}",
            ) from exc
        app_store.allow_email_fallback_for_registration(challenge_id)
        phone_sent = False
        phone_fallback = True
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Could not deliver SMS OTP to {valid_phone}: {exc}",
        ) from exc

    if not phone_sent and not phone_fallback and not settings.dev_otp_preview:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "Real SMS OTP delivery is not configured yet. Add Twilio "
                "(TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN, TWILIO_FROM_NUMBER), "
                "FAST2SMS_API_KEY, or SMS_WEBHOOK_URL in backend/.env."
            ),
        )

    return RegisterStartResponse(
        challenge_id=challenge_id,
        email=valid_email,
        phone=valid_phone,
        message=(
            "Twilio Trial SMS only delivers to verified caller IDs, so SMS was skipped — "
            "enter the Email Authorization Code to finish creating your account."
            if phone_fallback
            else (
                "Verification codes sent to your email and phone number. "
                "Enter both codes to complete registration."
            )
        ),
        email_delivery="smtp" if email_sent else "preview",
        phone_delivery="sms" if phone_sent else ("email_fallback" if phone_fallback else "preview"),
        preview_email_code=None if email_sent or not settings.dev_otp_preview else email_code,
        preview_phone_code=(
            None if phone_sent or phone_fallback or not settings.dev_otp_preview else phone_code
        ),
    )


@router.post("/register/verify", response_model=AuthTokenResponse, status_code=status.HTTP_201_CREATED)
async def verify_registration(
    body: RegisterVerifyRequest,
    store: BaseStore = Depends(get_store),
    settings: Settings = Depends(get_settings),
) -> AuthTokenResponse:
    """Verify both Email and Phone OTP codes to activate account and issue session token."""
    app_store = _require_app_auth_store(store, settings)
    try:
        token, user_id, email, phone = app_store.complete_registration(
            body.challenge_id, body.email_code.strip(), body.phone_code.strip()
        )
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    await send_email_notification(
        settings,
        email,
        "PaperLens — Registration Confirmed",
        "Your email and phone number have been verified. Your PaperLens account is now active.",
    )
    usage = await app_store.get_usage(user_id)
    return AuthTokenResponse(
        access_token=token,
        user=UserProfile(
            id=user_id,
            email=email,
            phone=phone,
            email_verified=True,
            phone_verified=body.phone_code.strip() != "EMAIL_OTP",
            mode="local_auth",
            usage=usage,
        ),
    )


@router.post("/login", response_model=AuthTokenResponse)
async def login_user(
    body: AuthCredentials,
    store: BaseStore = Depends(get_store),
    settings: Settings = Depends(get_settings),
) -> AuthTokenResponse:
    """Sign into a verified account and return a bearer token."""
    app_store = _require_app_auth_store(store, settings)
    try:
        token, user_id, email, phone = app_store.authenticate_local_user(
            body.email, body.password
        )
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=str(exc)) from exc

    usage = await app_store.get_usage(user_id)
    return AuthTokenResponse(
        access_token=token,
        user=UserProfile(
            id=user_id,
            email=email,
            phone=phone,
            email_verified=True,
            phone_verified=True,
            mode="local_auth",
            usage=usage,
        ),
    )


@router.post("/forgot-password/start", response_model=ForgotPasswordStartResponse)
async def forgot_password_start(
    body: ForgotPasswordStartRequest,
    store: BaseStore = Depends(get_store),
    settings: Settings = Depends(get_settings),
) -> ForgotPasswordStartResponse:
    """Step 1: Send a password reset code to the user's registered email address."""
    app_store = _require_app_auth_store(store, settings)
    try:
        valid_email = validate_real_email(body.email)
        challenge_id, email, reset_code = app_store.create_password_reset_challenge(valid_email)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

    email_sent = await send_email_notification(
        settings,
        email,
        "PaperLens — Password Reset Authorization Code",
        (
            f"We received a password reset request for {email}.\n\n"
            f"Your Password Reset Code is: {reset_code}\n"
            f"Enter this code to create your new password. Expires in 10 minutes."
        ),
    )

    return ForgotPasswordStartResponse(
        challenge_id=challenge_id,
        email=email,
        message=f"Password reset code sent to your registered email ({email}).",
        email_delivery="smtp" if email_sent else "preview",
        preview_code=None if email_sent or not settings.dev_otp_preview else reset_code,
    )


@router.post("/forgot-password/submit", response_model=ForgotPasswordSubmitResponse)
async def forgot_password_submit(
    body: ForgotPasswordSubmitRequest,
    store: BaseStore = Depends(get_store),
    settings: Settings = Depends(get_settings),
) -> ForgotPasswordSubmitResponse:
    """Step 2: Validate reset code + new password, then send email verification code."""
    app_store = _require_app_auth_store(store, settings)
    try:
        validate_password_strength(body.new_password, body.confirm_password)
        verify_id, email, verify_code = app_store.stage_new_password_with_email_verification(
            body.challenge_id, body.reset_code.strip(), body.new_password
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    email_sent = await send_email_notification(
        settings,
        email,
        "PaperLens — Verify Your New Password",
        (
            f"A new password was created for your PaperLens account ({email}).\n\n"
            f"Enter this Email Verification Code to activate your new password: {verify_code}\n"
            f"Expires in 10 minutes."
        ),
    )

    return ForgotPasswordSubmitResponse(
        verify_challenge_id=verify_id,
        email=email,
        message=f"Verification code sent to {email}. Enter it to verify and activate your new password.",
        email_delivery="smtp" if email_sent else "preview",
        preview_code=None if email_sent or not settings.dev_otp_preview else verify_code,
    )


@router.post("/forgot-password/verify", response_model=MessageResponse)
async def forgot_password_verify(
    body: ForgotPasswordVerifyRequest,
    store: BaseStore = Depends(get_store),
    settings: Settings = Depends(get_settings),
) -> MessageResponse:
    """Step 3: Verify email confirmation code to activate the new password."""
    app_store = _require_app_auth_store(store, settings)
    try:
        email = app_store.confirm_password_reset_verification(
            body.verify_challenge_id, body.verification_code.strip()
        )
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    await send_email_notification(
        settings,
        email,
        "PaperLens — Password Updated Successfully",
        "Your password change has been verified and activated. You can now sign in with your new password.",
    )
    return MessageResponse(message="New password verified and updated! You can now sign in.")


@router.delete("/account", response_model=MessageResponse)
async def delete_account(
    user: AuthenticatedUser = Depends(get_current_user),
    store: BaseStore = Depends(get_store),
) -> MessageResponse:
    """Permanently delete the authenticated user's account, documents, and usage data."""
    deleted_docs = await store.delete_user_account(user.id)
    return MessageResponse(
        message=f"Account permanently deleted ({deleted_docs} document(s) removed)."
    )


def _request_origin(request: Request) -> str:
    origin = request.headers.get("origin") or str(request.base_url).rstrip("/")
    return origin or "http://localhost:8000"


@router.post("/neon/login", response_model=AuthTokenResponse)
async def neon_login(
    body: AuthCredentials,
    request: Request,
    store: BaseStore = Depends(get_store),
    settings: Settings = Depends(get_settings),
) -> AuthTokenResponse:
    """Sign in against Managed Neon Auth from Python backend and return JWT."""
    if not settings.is_neon_auth_enabled:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Neon Auth is not enabled.")
    try:
        token, uid, email = await neon_sign_in(
            settings, body.email, body.password, _request_origin(request)
        )
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=str(exc)) from exc
    usage = await store.get_usage(uid)
    return AuthTokenResponse(
        access_token=token,
        user=UserProfile(
            id=uid,
            email=email,
            phone="",
            email_verified=True,
            phone_verified=True,
            mode="neon_auth",
            usage=usage,
        ),
    )


@router.post("/neon/register", response_model=MessageResponse)
async def neon_register(
    body: NeonRegisterRequest,
    request: Request,
    settings: Settings = Depends(get_settings),
) -> MessageResponse:
    """Verify phone OTP first, then create Neon Auth user and send email verification OTP."""
    if not settings.is_neon_auth_enabled:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Neon Auth is not enabled.")
    try:
        valid_email = validate_real_email(body.email)
        validate_password_strength(body.password, body.confirm_password)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    await _verify_phone_otp_token(settings, body.phone_challenge_token, body.phone_code)
    try:
        await neon_sign_up_and_send_email_otp(
            settings, valid_email, body.password, _request_origin(request)
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    return MessageResponse(
        message=f"Phone verified! A 6-digit verification code was emailed to {valid_email}."
    )


@router.post("/neon/verify-email")
async def neon_verify_email(
    body: NeonVerifyEmailRequest,
    request: Request,
    store: BaseStore = Depends(get_store),
    settings: Settings = Depends(get_settings),
) -> dict:
    """Verify Neon Auth email OTP and sign in automatically when password is supplied."""
    if not settings.is_neon_auth_enabled:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Neon Auth is not enabled.")
    origin = _request_origin(request)
    try:
        await neon_verify_email_otp(settings, body.email, body.otp, origin)
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    if body.password:
        try:
            token, uid, email = await neon_sign_in(settings, body.email, body.password, origin)
            usage = await store.get_usage(uid)
            return {
                "access_token": token,
                "token_type": "bearer",
                "user": UserProfile(
                    id=uid,
                    email=email,
                    phone="",
                    email_verified=True,
                    phone_verified=True,
                    mode="neon_auth",
                    usage=usage,
                ).model_dump(),
            }
        except PermissionError:
            pass
    return {"access_token": None, "message": "Email verified! Please sign in below."}


@router.post("/neon/forgot-start", response_model=MessageResponse)
async def neon_forgot_start(
    body: ForgotPasswordStartRequest,
    request: Request,
    settings: Settings = Depends(get_settings),
) -> MessageResponse:
    """Request password reset email OTP via Neon Auth."""
    if not settings.is_neon_auth_enabled:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Neon Auth is not enabled.")
    try:
        valid_email = validate_real_email(body.email)
        await neon_request_password_reset(settings, valid_email, _request_origin(request))
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return MessageResponse(message=f"Password reset OTP sent to your registered email ({valid_email}).")


@router.post("/neon/forgot-reset", response_model=MessageResponse)
async def neon_forgot_reset(
    body: NeonForgotResetRequest,
    request: Request,
    settings: Settings = Depends(get_settings),
) -> MessageResponse:
    """Apply new password via Neon Auth OTP and email final verification code."""
    if not settings.is_neon_auth_enabled:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Neon Auth is not enabled.")
    try:
        validate_password_strength(body.new_password, body.confirm_password)
        await neon_reset_password_and_send_verify(
            settings, body.email, body.otp, body.new_password, _request_origin(request)
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return MessageResponse(
        message=(
            f"New password saved! Enter the email verification code sent to {body.email.strip()} "
            "to verify your account."
        )
    )


@router.post("/neon/forgot-verify", response_model=MessageResponse)
async def neon_forgot_verify(
    body: NeonForgotVerifyRequest,
    request: Request,
    settings: Settings = Depends(get_settings),
) -> MessageResponse:
    """Verify final email OTP after Neon Auth password reset."""
    if not settings.is_neon_auth_enabled:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Neon Auth is not enabled.")
    try:
        await neon_verify_email_otp(settings, body.email, body.otp, _request_origin(request))
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return MessageResponse(message="New password verified! You can now sign in.")
