"""Pure Python HTML page builders for PaperLens SaaS web interface (Figma Community aesthetic)."""

from __future__ import annotations

import html
import json
from typing import Any

# Crisp inline SVG icons (zero external icon runtime required)
ICON_BRAND = '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M14 2H7a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 19 8"/><circle cx="11.5" cy="14" r="3.2" stroke="#38bdf8"/><path d="m14 16.5 2 2" stroke="#38bdf8"/></svg>'
ICON_SPARKLES = '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m12 3-1.9 5.8a2 2 0 0 1-1.3 1.3L3 12l5.8 1.9a2 2 0 0 1 1.3 1.3L12 21l1.9-5.8a2 2 0 0 1 1.3-1.3L21 12l-5.8-1.9a2 2 0 0 1-1.3-1.3Z"/></svg>'
ICON_LOCK = '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect width="18" height="11" x="3" y="11" rx="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/></svg>'
ICON_MAIL = '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect width="20" height="16" x="2" y="4" rx="2"/><path d="m22 7-8.97 5.7a1.94 1.94 0 0 1-2.06 0L2 7"/></svg>'
ICON_PHONE = '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M22 16.92v3a2 2 0 0 1-2.18 2 19.79 19.79 0 0 1-8.63-3.07 19.5 19.5 0 0 1-6-6 19.79 19.79 0 0 1-3.07-8.67A2 2 0 0 1 4.11 2h3a2 2 0 0 1 2 1.72 12.84 12.84 0 0 0 .7 2.81 2 2 0 0 1-.45 2.11L8.09 9.91a16 16 0 0 0 6 6l1.27-1.27a2 2 0 0 1 2.11-.45 12.84 12.84 0 0 0 2.81.7A2 2 0 0 1 22 16.92z"/></svg>'
ICON_KEY = '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="7.5" cy="15.5" r="5.5"/><path d="m21 2-9.6 9.6"/><path d="m15.5 7.5 3 3L22 7l-3-3"/></svg>'
ICON_SHIELD = '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M20 13c0 5-3.5 7.5-7.66 8.95a1 1 0 0 1-.67-.01C7.5 20.5 4 18 4 13V6a1 1 0 0 1 1-1c2 0 4.5-1.2 6.24-2.72a1.17 1.17 0 0 1 1.52 0C14.51 3.81 17 5 19 5a1 1 0 0 1 1 1z"/><path d="m9 12 2 2 4-4"/></svg>'
ICON_BOOK = '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M2 3h6a4 4 0 0 1 4 4v14a3 3 0 0 0-3-3H2z"/><path d="M22 3h-6a4 4 0 0 0-4 4v14a3 3 0 0 1 3-3h7z"/></svg>'
ICON_CHAT = '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/></svg>'
ICON_GRAD = '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M22 10v6M2 10l10-5 10 5-10 5z"/><path d="M6 12v5c3 3 9 3 12 0v-5"/></svg>'
ICON_UPLOAD = '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M4 14.899A7 7 0 1 1 15.71 8h1.79a4.5 4.5 0 0 1 2.5 8.242"/><path d="M12 12v9"/><path d="m16 16-4-4-4 4"/></svg>'
ICON_FILE = '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7Z"/><path d="M14 2v4a2 2 0 0 0 2 2h4"/></svg>'
ICON_SEARCH = '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="11" cy="11" r="8"/><path d="m21 21-4.3-4.3"/></svg>'
ICON_EYE = '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M2 12s3-7 10-7 10 7 10 7-3 7-10 7-10-7-10-7Z"/><circle cx="12" cy="12" r="3"/></svg>'
ICON_LOGOUT = '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4"/><polyline points="16 17 21 12 16 7"/><line x1="21" x2="9" y1="12" y2="12"/></svg>'
ICON_USER_DEL = '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><line x1="17" x2="22" y1="8" y2="13"/><line x1="22" x2="17" y1="8" y2="13"/></svg>'
ICON_GRID = '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect width="7" height="7" x="3" y="3" rx="1"/><rect width="7" height="7" x="14" y="3" rx="1"/><rect width="7" height="7" x="14" y="14" rx="1"/><rect width="7" height="7" x="3" y="14" rx="1"/></svg>'
ICON_MENU = '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><line x1="3" x2="21" y1="6" y2="6"/><line x1="3" x2="21" y1="12" y2="12"/><line x1="3" x2="21" y1="18" y2="18"/></svg>'
ICON_CLOSE = '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><line x1="18" x2="6" y1="6" y2="18"/><line x1="6" x2="18" y1="6" y2="18"/></svg>'

SHOWCASE_WORKFLOWS: list[dict[str, Any]] = [
    {
        "id": "exec-brief",
        "category": "summaries",
        "theme": "thumb-indigo",
        "tag": "SUMMARIES",
        "title": "Executive Brief Generator",
        "desc": "Distill 50+ page papers or reports into crisp objectives, findings, and cited takeaways.",
        "badge": "4 Modes",
        "stat": "Instant Export",
        "highlights": ["Direct & Map-Reduce synthesis", "Clickable [Page X] citations", "1-click Markdown export"],
    },
    {
        "id": "cited-qa",
        "category": "qa",
        "theme": "thumb-violet",
        "tag": "CITED Q&A",
        "title": "Grounded Hybrid RRF Chat",
        "desc": "Ask complex questions backed by semantic embeddings + BM25 lexical fusion with page proof.",
        "badge": "Hybrid RAG",
        "stat": "Live Streaming",
        "highlights": ["Page-verified source snippets", "Relevance scoring per passage", "Zero-hallucination prompting"],
    },
    {
        "id": "study-quiz",
        "category": "quiz",
        "theme": "thumb-emerald",
        "tag": "STUDY QUIZ",
        "title": "Active-Recall Flashcard Deck",
        "desc": "Turn lecture notes or chapters into interactive flip cards and track mastery progress.",
        "badge": "Active Recall",
        "stat": "Mastery Bar",
        "highlights": ["Flip front/back study cards", "Track Learned vs Review", "Jump to cited textbook page"],
    },
    {
        "id": "cross-pdf",
        "category": "qa",
        "theme": "thumb-cyan",
        "tag": "MULTI-DOC",
        "title": "Workspace-Wide PDF Search",
        "desc": "Query across every PDF in your library at once via Ctrl+K or All-PDFs chat scope.",
        "badge": "Cross-PDF",
        "stat": "Ctrl + K",
        "highlights": ["Full library semantic + keyword search", "Compare facts across files", "Instant passage navigation"],
    },
    {
        "id": "reader-sync",
        "category": "reader",
        "theme": "thumb-amber",
        "tag": "READER",
        "title": "Fast Citation Reader Pane",
        "desc": "Lightweight text-first reader with word highlighting, zoom controls, and full PDF preview.",
        "badge": "Low-Internet",
        "stat": "Offline Cache",
        "highlights": ["In-page keyword highlight search", "1-click page copy & font zoom", "Seamless text/PDF toggle"],
    },
    {
        "id": "study-pack",
        "category": "summaries",
        "theme": "thumb-rose",
        "tag": "EXPORT KIT",
        "title": "Complete Study Pack (.md)",
        "desc": "Bundle all summaries, Q&A transcripts, and flashcards into one portable study guide.",
        "badge": "All-in-One",
        "stat": "1-Click Pack",
        "highlights": ["Combines Summary + Chat + Quiz", "Clean Markdown formatting", "Ready for Notion / Docs"],
    },
]


def _layout(title: str, body_html: str, boot_config: dict) -> str:
    cfg_json = json.dumps(boot_config).replace("</", "<\\/")
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{html.escape(title)}</title>
  <link rel="icon" type="image/svg+xml" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'%3E%3Cdefs%3E%3ClinearGradient id='g' x1='0' y1='0' x2='1' y2='1'%3E%3Cstop offset='0' stop-color='%231e1b4b'/%3E%3Cstop offset='0.55' stop-color='%234338ca'/%3E%3Cstop offset='1' stop-color='%230284c7'/%3E%3C/linearGradient%3E%3C/defs%3E%3Crect width='32' height='32' rx='8' fill='url(%23g)'/%3E%3Cpath d='M18 6H11a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V11l-5-5Z' fill='none' stroke='%23ffffff' stroke-width='1.8' stroke-linejoin='round'/%3E%3Ccircle cx='15.5' cy='17.5' r='3.5' fill='none' stroke='%2338bdf8' stroke-width='1.8'/%3E%3Cpath d='m18.2 20.2 2.2 2.2' stroke='%2338bdf8' stroke-width='1.8' stroke-linecap='round'/%3E%3C/svg%3E" />
  <link rel="stylesheet" href="/static/styles.css?v=13" />
</head>
<body>
  {body_html}
  <div id="toast" class="toast hidden" role="status"></div>
  <script id="documind-boot" type="application/json">{cfg_json}</script>
  <script src="/static/app.js?v=14" defer></script>
</body>
</html>"""


def _password_field(
    field_id: str,
    label: str,
    placeholder: str,
    right_link: str = "",
    autocomplete: str = "current-password",
) -> str:
    return f"""
    <div class="field">
      <div class="field-head">
        <label for="{html.escape(field_id)}">{html.escape(label)}</label>
        {right_link}
      </div>
      <div class="input-wrap">
        <span class="input-icon">{ICON_LOCK}</span>
        <input id="{html.escape(field_id)}" name="{html.escape(field_id)}" type="password" required minlength="6"
               autocomplete="{html.escape(autocomplete)}"
               placeholder="{html.escape(placeholder)}" class="input input-with-eye" />
        <button type="button" class="eye-btn" data-toggle-pw="{html.escape(field_id)}"
                aria-label="Show or hide password">{ICON_EYE}</button>
      </div>
    </div>"""


def render_login_page(
    *,
    app_name: str,
    neon_auth_enabled: bool,
    twilio_sms_enabled: bool,
    initial_mode: str = "login",
) -> str:
    """Render clean Login, Registration (real email + phone SMS OTP), and Forgot Password page."""
    init_view = "register_form" if initial_mode == "register" else "login"
    body = f"""
  <div class="auth-shell bg-studio bg-dot-grid" data-page="login">
    <div class="auth-wrap">
      <a href="/" class="back-link">&larr; Back to Home</a>
      <div class="auth-card">
        <div class="brand-row" style="margin-bottom: 18px;">
          <div class="brand-icon">{ICON_BRAND}</div>
          <div>
            <span class="brand-title">{html.escape(app_name)}</span>
            <span id="auth-subtitle" class="brand-sub">Sign in to access Document Intelligence</span>
          </div>
        </div>

        <div id="auth-error" class="alert alert-err hidden"></div>
        <div id="auth-notice" class="alert alert-ok hidden"></div>
        <div id="auth-preview" class="alert alert-warn hidden"></div>

        <!-- 1. Sign In -->
        <form id="form-login" class="auth-view hidden">
          <div class="field">
            <div class="field-head"><label for="login-email">Registered Email Address</label></div>
            <div class="input-wrap">
              <span class="input-icon">{ICON_MAIL}</span>
              <input id="login-email" name="email" type="email" autocomplete="username" required placeholder="you@gmail.com" class="input input-with-icon" />
            </div>
          </div>
          {_password_field(
              "login-password",
              "Password",
              "Enter your password",
              '<button type="button" id="btn-goto-forgot" class="link-accent">Forgot password?</button>',
              autocomplete="current-password",
          )}
          <button type="submit" id="btn-login-submit" class="btn btn-primary btn-full" style="padding:11px;">
            Sign In to Workspace
          </button>
          <p style="text-align:center; font-size:12px; color:#94a3b8; margin-top:16px;">
            New to {html.escape(app_name)}?
            <button type="button" id="btn-goto-register" class="link-accent">Create account</button>
          </p>
        </form>

        <!-- 2. Create Account Form -->
        <form id="form-register" class="auth-view hidden">
          <div class="field">
            <div class="field-head"><label for="reg-email">Valid Email Address</label></div>
            <div class="input-wrap">
              <span class="input-icon">{ICON_MAIL}</span>
              <input id="reg-email" name="email" type="email" autocomplete="username" required placeholder="your.name@gmail.com" class="input input-with-icon" />
            </div>
          </div>
          <div class="field">
            <div class="field-head"><label for="reg-phone">Phone Number (for SMS OTP Verification)</label></div>
            <div class="input-wrap">
              <span class="input-icon">{ICON_PHONE}</span>
              <input id="reg-phone" name="phone" type="tel" autocomplete="tel" required placeholder="+91 Enter 10-digit mobile" class="input input-with-icon" />
            </div>
          </div>
          {_password_field("reg-password", "Create Password", "Min 8 chars (letters + numbers)", autocomplete="new-password")}
          {_password_field("reg-confirm", "Confirm Password", "Re-enter password", autocomplete="new-password")}
          <div id="reg-pw-checklist" class="pw-rules">
            <span id="rule-len" class="pw-rule">8+ chars</span>
            <span id="rule-mix" class="pw-rule">Letters + numbers</span>
            <span id="rule-match" class="pw-rule">Passwords match</span>
          </div>
          <button type="submit" id="btn-reg-start" class="btn btn-primary btn-full" style="padding:11px;">
            Continue to OTP Verification
          </button>
          <p style="text-align:center; font-size:12px; color:#94a3b8; margin-top:16px;">
            Already have an account?
            <button type="button" class="link-accent btn-goto-login">Sign in</button>
          </p>
        </form>

        <!-- 3. Verify Phone + Email OTP -->
        <form id="form-register-otp" class="auth-view hidden">
          <div id="wrap-reg-email-otp" class="field hidden">
            <div class="field-head"><label for="reg-email-code">Email Authorization Code</label></div>
            <div class="input-wrap">
              <span class="input-icon">{ICON_KEY}</span>
              <input id="reg-email-code" name="email_otp" type="text" inputmode="numeric" maxlength="6" placeholder="6-digit code sent to email" class="input input-with-icon" />
            </div>
          </div>
          <div id="wrap-reg-phone-otp" class="field">
            <div class="field-head"><label for="reg-phone-code">Phone SMS OTP Code</label></div>
            <div class="input-wrap">
              <span class="input-icon">{ICON_PHONE}</span>
              <input id="reg-phone-code" name="phone_otp" type="text" required inputmode="numeric" maxlength="12" placeholder="6-digit SMS code sent to phone" class="input input-with-icon" />
            </div>
          </div>
          <button type="submit" id="btn-reg-verify" class="btn btn-primary btn-full" style="padding:11px;">
            Verify &amp; Continue
          </button>
          <p style="text-align:center; margin-top:14px;">
            <button type="button" id="btn-back-reg" class="link-accent">Edit email or phone number</button>
          </p>
        </form>

        <!-- 4. Neon Email OTP Verification -->
        <form id="form-neon-email-verify" class="auth-view hidden">
          <div class="field">
            <div class="field-head"><label for="neon-email-code">Email Verification Code</label></div>
            <div class="input-wrap">
              <span class="input-icon">{ICON_KEY}</span>
              <input id="neon-email-code" name="verify_otp" type="text" required inputmode="numeric" maxlength="6" placeholder="6-digit code from your email" class="input input-with-icon" />
            </div>
          </div>
          <button type="submit" id="btn-neon-email-verify" class="btn btn-primary btn-full" style="padding:11px;">
            Verify Email &amp; Enter Workspace
          </button>
          <p style="text-align:center; margin-top:14px;">
            <button type="button" class="link-accent btn-goto-login">Back to Sign In</button>
          </p>
        </form>

        <!-- 5. Forgot Password Step 1 -->
        <form id="form-forgot-email" class="auth-view hidden">
          <div class="field">
            <div class="field-head"><label for="forgot-email-input">Registered Email Address</label></div>
            <div class="input-wrap">
              <span class="input-icon">{ICON_MAIL}</span>
              <input id="forgot-email-input" name="forgot_email" type="email" autocomplete="email" required placeholder="your.name@gmail.com" class="input input-with-icon" />
            </div>
          </div>
          <button type="submit" id="btn-forgot-start" class="btn btn-primary btn-full" style="padding:11px;">
            Send Reset Code to Email
          </button>
          <p style="text-align:center; margin-top:14px;">
            <button type="button" class="link-accent btn-goto-login">Back to Sign In</button>
          </p>
        </form>

        <!-- 6. Forgot Password Step 2 -->
        <form id="form-forgot-reset" class="auth-view hidden">
          <div class="field">
            <div class="field-head"><label for="forgot-reset-code">Reset Code from Email</label></div>
            <div class="input-wrap">
              <span class="input-icon">{ICON_KEY}</span>
              <input id="forgot-reset-code" name="reset_otp" type="text" required inputmode="numeric" maxlength="6" placeholder="6-digit reset code" class="input input-with-icon" />
            </div>
          </div>
          {_password_field("forgot-new-pw", "Create New Password", "Min 8 chars (letters + numbers)", autocomplete="new-password")}
          {_password_field("forgot-confirm-pw", "Confirm New Password", "Re-enter new password", autocomplete="new-password")}
          <button type="submit" id="btn-forgot-reset" class="btn btn-primary btn-full" style="padding:11px;">
            Save New Password &amp; Send Email Verification
          </button>
        </form>

        <!-- 7. Forgot Password Step 3 -->
        <form id="form-forgot-verify" class="auth-view hidden">
          <div class="field">
            <div class="field-head"><label for="forgot-final-code">Email Confirmation Code (New Password)</label></div>
            <div class="input-wrap">
              <span class="input-icon">{ICON_SHIELD}</span>
              <input id="forgot-final-code" name="final_otp" type="text" required inputmode="numeric" maxlength="6" placeholder="6-digit verification code" class="input input-with-icon" />
            </div>
          </div>
          <button type="submit" id="btn-forgot-final" class="btn btn-primary btn-full" style="padding:11px;">
            Confirm Verification &amp; Sign In
          </button>
        </form>
      </div>
    </div>
  </div>"""
    return _layout(
        title=f"Sign In — {app_name}",
        body_html=body,
        boot_config={
            "page": "login",
            "initial_view": init_view,
            "neon_auth_enabled": neon_auth_enabled,
            "twilio_sms_enabled": twilio_sms_enabled,
        },
    )


def _render_showcase_cards() -> str:
    cards: list[str] = []
    for item in SHOWCASE_WORKFLOWS:
        cards.append(
            f"""
          <article class="tpl-card" data-wf-card="{html.escape(item['id'])}" data-wf-cat="{html.escape(item['category'])}">
            <div class="tpl-thumb">
              <img src="/static/cards/{html.escape(item['id'])}.svg" alt="{html.escape(item['title'])}" class="tpl-img" loading="lazy" />
              <div class="tpl-tag-overlay">
                <span class="tpl-tag">{html.escape(item['tag'])}</span>
                <span class="tpl-tag" style="color:#a5b4fc;">{html.escape(item['badge'])}</span>
              </div>
            </div>
            <div class="tpl-meta">
              <h3 class="tpl-title">{html.escape(item['title'])}</h3>
              <p class="tpl-desc">{html.escape(item['desc'])}</p>
              <div class="tpl-footer">
                <span style="display:inline-flex; align-items:center; gap:6px;">
                  <span class="avatar-dot" style="width:20px; height:20px; font-size:10px;">P</span>
                  PaperLens Studio
                </span>
                <span style="color:#a5b4fc; font-weight:600;">{html.escape(item['stat'])} &rarr;</span>
              </div>
            </div>
          </article>"""
        )
    return "\n".join(cards)


def render_app_shell(
    *,
    app_name: str,
    neon_auth_enabled: bool,
    twilio_sms_enabled: bool,
    force_workspace: bool = False,
) -> str:
    """Render Figma Community-inspired Landing Hub + Authenticated Document Library & AI Studio."""
    cards_html = _render_showcase_cards()
    body = f"""
  <!-- ================================================================== -->
  <!-- VIEW A: PUBLIC LANDING MARKETPLACE HUB (unauthenticated)           -->
  <!-- ================================================================== -->
  <div id="landing-view" class="landing-shell bg-studio{' hidden' if force_workspace else ''}">
    <header class="market-header">
      <div class="market-header-inner">
        <div class="brand-row">
          <div class="brand-icon">{ICON_BRAND}</div>
          <div>
            <span class="brand-title">{html.escape(app_name)}</span>
            <span class="brand-sub">Document Intelligence</span>
          </div>
        </div>

        <div class="global-search-bar">
          <span style="color:#94a3b8; display:flex;">{ICON_SEARCH}</span>
          <input id="landing-search-input" name="landing_search" type="search" aria-label="Search AI PDF workflows"
                 placeholder="Search AI PDF workflows, summaries, Q&amp;A, study tools..." />
          <kbd class="kbd-badge">Filter</kbd>
        </div>

        <div class="header-auth-actions">
          <a href="/login" class="btn btn-ghost">Sign In</a>
          <a href="/login?mode=register" class="btn btn-white">Get Started</a>
        </div>
      </div>
    </header>

    <nav class="category-strip" aria-label="Workflow categories">
      <div class="category-strip-inner">
        <div id="landing-cat-pills" class="pill-row">
          <button type="button" class="filter-pill active" data-cat="all">All Workflows</button>
          <button type="button" class="filter-pill" data-cat="summaries">{ICON_BOOK} Summaries</button>
          <button type="button" class="filter-pill" data-cat="qa">{ICON_CHAT} Cited Q&amp;A</button>
          <button type="button" class="filter-pill" data-cat="quiz">{ICON_GRAD} Study Quiz</button>
          <button type="button" class="filter-pill" data-cat="reader">{ICON_FILE} Document Reader</button>
        </div>
        <span style="font-size:11px; color:#64748b; white-space:nowrap;">6 Interactive Tools</span>
      </div>
    </nav>

    <main class="bg-dot-grid" style="flex:1;">
      <section class="hero-market">
        <div>
          <div class="hero-badge">{ICON_SPARKLES} AI-Powered PDF Summarization &amp; Cited Q&amp;A</div>
          <h1>Understand any PDF faster with <span class="grad-text">cited AI workflows</span></h1>
          <p class="hero-sub">
            Upload research papers, lecture notes, or project reports to generate structured summaries,
            ask page-grounded questions, and turn dense reading into interactive study flashcards.
          </p>
          <div class="hero-actions">
            <a href="/login?mode=register" class="btn btn-primary btn-lg">Create Account &amp; Start Free &rarr;</a>
            <a href="/login" class="btn btn-ghost btn-lg">{ICON_LOCK} Sign In to Workspace</a>
          </div>
          <p style="font-size:11.5px; color:#64748b; display:inline-flex; align-items:center; gap:6px;">
            <span style="color:#10b981; display:inline-flex;">{ICON_SHIELD}</span>
            Verified email &amp; phone account required before accessing workspace tools
          </p>
        </div>

        <div class="studio-mockup">
          <div class="mockup-bar">
            <div class="dots"><span></span><span></span><span></span></div>
            <span>{html.escape(app_name)} Studio</span>
            <span style="color:#10b981;">Live Citations</span>
          </div>
          <div class="mockup-body">
            <div class="mockup-tile">
              <p style="font-size:11px; font-weight:700; color:#a5b4fc; margin-bottom:4px;">Executive Summary</p>
              <p style="font-size:11px; color:#cbd5e1; line-height:1.45;">Synthesizes key chapters and findings with clickable <span class="cite-pill">Page 2</span> markers.</p>
            </div>
            <div class="mockup-tile">
              <p style="font-size:11px; font-weight:700; color:#c4b5fd; margin-bottom:4px;">Hybrid RAG Chat</p>
              <p style="font-size:11px; color:#cbd5e1; line-height:1.45;">Combines semantic vectors + BM25 search to cite exact pages.</p>
            </div>
            <div class="mockup-tile">
              <p style="font-size:11px; font-weight:700; color:#6ee7b7; margin-bottom:4px;">Study Flashcards</p>
              <p style="font-size:11px; color:#cbd5e1; line-height:1.45;">Auto-creates interactive flip cards with mastery tracking.</p>
            </div>
            <div class="mockup-tile">
              <p style="font-size:11px; font-weight:700; color:#fcd34d; margin-bottom:4px;">Fast Reader Pane</p>
              <p style="font-size:11px; color:#cbd5e1; line-height:1.45;">In-page word search, zoom, and instant PDF split view.</p>
            </div>
          </div>
        </div>
      </section>

      <section class="market-section">
        <div class="section-head">
          <h2>Featured AI Workspace Workflows</h2>
          <span id="landing-count-label" style="font-size:12px; color:#94a3b8;">Showing 6 workflows</span>
        </div>
        <div id="landing-wf-grid" class="template-grid">
          {cards_html}
        </div>
      </section>

      <section class="market-section" style="padding-top:0;">
        <div class="steps-inner">
          <h2 style="font-size:15px; font-weight:600; color:#fff; text-align:center; margin-bottom:20px;">How {html.escape(app_name)} Works</h2>
          <div class="steps-grid">
            <div>
              <div class="step-badge">{ICON_SHIELD}</div>
              <p style="font-size:12.5px; font-weight:600; color:#fff; margin-bottom:4px;">1. Verify &amp; Sign In</p>
              <p style="font-size:11.5px; color:#94a3b8;">Register with your email and phone OTP to unlock your private workspace.</p>
            </div>
            <div>
              <div class="step-badge">{ICON_UPLOAD}</div>
              <p style="font-size:12.5px; font-weight:600; color:#fff; margin-bottom:4px;">2. Upload Your PDFs</p>
              <p style="font-size:11.5px; color:#94a3b8;">Drag &amp; drop papers, notes, or reports up to 25 MB for instant indexing.</p>
            </div>
            <div>
              <div class="step-badge">{ICON_FILE}</div>
              <p style="font-size:12.5px; font-weight:600; color:#fff; margin-bottom:4px;">3. Summarize, Ask &amp; Study</p>
              <p style="font-size:11.5px; color:#94a3b8;">Generate cited summaries, stream answers, and export full study packs.</p>
            </div>
          </div>
        </div>
      </section>
    </main>

    <footer class="landing-footer">
      {html.escape(app_name)} &bull; AI-Based PDF Summarization &amp; Question Answering System
    </footer>
  </div>

  <!-- Workflow Template Preview Modal (Figma Community Drawer Style) -->
  <div id="wf-preview-modal" class="modal-backdrop hidden">
    <div class="modal-card" style="max-width:560px; overflow:hidden;">
      <div style="position:relative; aspect-ratio:16/9; background:#0c101b; border-bottom:1px solid var(--border-subtle);">
        <img id="wf-modal-img" src="" alt="" style="width:100%; height:100%; object-fit:cover; display:block;" />
        <button type="button" id="btn-close-wf-modal" class="btn btn-ghost btn-sm" style="position:absolute; top:12px; right:12px;">Close</button>
      </div>
      <div style="padding:22px 24px;">
        <span id="wf-modal-tag" class="tpl-tag" style="display:inline-block; margin-bottom:8px;"></span>
        <h3 id="wf-modal-title" style="font-size:18px; font-weight:700; color:#fff; margin-bottom:8px;"></h3>
        <p id="wf-modal-desc" style="font-size:13.5px; color:#cbd5e1; line-height:1.6; margin-bottom:14px;"></p>
        <ul id="wf-modal-list" style="margin-left:18px; color:#94a3b8; font-size:13px; line-height:1.7; margin-bottom:18px;"></ul>
        <div style="display:flex; gap:10px; justify-content:flex-end;">
          <a href="/login" class="btn btn-ghost">Sign In</a>
          <a href="/login?mode=register" class="btn btn-primary">Use Workflow Free &rarr;</a>
        </div>
      </div>
    </div>
  </div>

  <!-- ================================================================== -->
  <!-- VIEW B: AUTHENTICATED SAAS WORKSPACE                                -->
  <!-- ================================================================== -->
  <div id="workspace-view" class="workspace-shell{' hidden' if not force_workspace else ''}">
    <div id="sidebar-backdrop" class="sidebar-backdrop hidden"></div>
    <aside id="workspace-sidebar" class="sidebar">
      <div class="sidebar-head">
        <div class="brand-row">
          <div class="brand-icon">{ICON_BRAND}</div>
          <div>
            <span class="brand-title">{html.escape(app_name)}</span>
            <span class="brand-sub">Document Intelligence</span>
          </div>
        </div>
        <div style="display:flex; align-items:center; gap:6px;">
          <button type="button" id="btn-library-view" class="btn btn-ghost btn-sm" title="All Documents Library Grid">
            {ICON_GRID} Library
          </button>
          <button type="button" id="btn-close-sidebar" class="btn btn-ghost btn-sm mobile-only-btn" aria-label="Close sidebar">
            {ICON_CLOSE}
          </button>
        </div>
      </div>

      <input id="pdf-file-input" type="file" accept=".pdf,application/pdf" multiple class="hidden" aria-label="Upload PDF files" />
      <div id="pdf-dropzone" class="dropzone">
        <div style="color:#818cf8; margin-bottom:4px;">{ICON_UPLOAD}</div>
        <p id="dropzone-label" style="font-size:12px; font-weight:600; color:#e2e8f0;">+ Upload PDF Document</p>
        <p style="font-size:11px; color:#94a3b8; margin-top:2px;">Drag &amp; drop or click (up to 25 MB)</p>
      </div>
      <div id="upload-status" class="upload-status hidden"></div>

      <div class="sidebar-sec-title" style="display:flex; justify-content:space-between; align-items:center;">
        <span id="doc-count-label">Your PDFs (0)</span>
        <button type="button" id="btn-new-folder" class="btn btn-ghost btn-sm" style="padding:2px 8px; font-size:10.5px;">+ Folder</button>
      </div>
      <div id="new-folder-row" class="hidden" style="display:flex; gap:4px; margin:0 12px 6px;">
        <input id="new-folder-input" type="text" aria-label="New folder name" placeholder="Folder name..." class="input" style="padding:5px 8px; font-size:11.5px; flex:1;" />
        <button type="button" id="btn-save-folder" class="btn btn-primary btn-sm">Add</button>
      </div>
      <div id="folder-strip" class="folder-strip"></div>
      <div id="doc-list" class="doc-list"></div>

      <div class="sidebar-foot">
        <div class="usage-card">
          <div style="display:flex; justify-content:space-between; font-size:11px;">
            <span id="plan-name" style="font-weight:600; color:#a5b4fc;">Free Plan</span>
            <span style="color:#94a3b8;">Daily Usage</span>
          </div>
          <div>
            <div class="usage-row-label"><span>PDF Uploads</span><span id="usage-uploads-txt">0/10</span></div>
            <div class="progress-track"><div id="usage-uploads-bar" class="progress-fill-indigo" style="width:0%"></div></div>
          </div>
          <div>
            <div class="usage-row-label"><span>AI Questions</span><span id="usage-queries-txt">0/100</span></div>
            <div class="progress-track"><div id="usage-queries-bar" class="progress-fill-violet" style="width:0%"></div></div>
          </div>
        </div>

        <div style="display:flex; align-items:center; justify-content:space-between; gap:8px;">
          <div style="display:flex; align-items:center; gap:8px; min-width:0;">
            <span id="user-avatar-dot" class="avatar-dot">U</span>
            <div style="min-width:0;">
              <p id="user-email-label" style="font-size:12px; font-weight:500; color:#e2e8f0; overflow:hidden; text-overflow:ellipsis; white-space:nowrap;"></p>
              <p style="font-size:10px; color:#34d399;">Verified Account</p>
            </div>
          </div>
          <button type="button" id="btn-signout" class="btn btn-ghost btn-sm">{ICON_LOGOUT} Sign out</button>
        </div>

        <button type="button" id="btn-delete-acct-prompt" class="btn btn-danger-soft btn-sm btn-full">
          {ICON_USER_DEL} Delete Account
        </button>
        <div id="delete-acct-confirm" class="hidden" style="border-radius:10px; border:1px solid rgba(244,63,94,0.35); background:rgba(244,63,94,0.1); padding:10px;">
          <p style="font-size:11px; color:#fecdd3; margin-bottom:8px;">Permanently delete your account, PDFs, and chat history? This cannot be undone.</p>
          <div style="display:flex; gap:8px;">
            <button type="button" id="btn-delete-acct-cancel" class="btn btn-ghost btn-sm" style="flex:1;">Cancel</button>
            <button type="button" id="btn-delete-acct-confirm" class="btn btn-danger btn-sm" style="flex:1;">Delete Forever</button>
          </div>
        </div>
      </div>
    </aside>

    <main class="workspace-main">
      <div class="topbar">
        <div class="topbar-left">
          <button type="button" id="btn-mobile-sidebar" class="btn btn-ghost btn-sm mobile-only-btn" aria-label="Open workspace menu">
            {ICON_MENU} Menu
          </button>
          <button type="button" id="btn-back-library" class="btn btn-ghost btn-sm hidden">&larr; Library</button>
          <div id="topbar-meta" class="topbar-meta">Workspace &bull; Library</div>
        </div>

        <button type="button" id="btn-open-palette" class="topbar-search-btn">
          <span style="display:inline-flex; align-items:center; gap:7px; min-width:0; overflow:hidden; text-overflow:ellipsis; white-space:nowrap;">{ICON_SEARCH} Search PDFs &amp; passages...</span>
          <kbd class="kbd-badge">Ctrl K</kbd>
        </button>

        <div class="topbar-actions">
          <button type="button" id="btn-topbar-upload" class="btn btn-primary btn-sm">{ICON_UPLOAD} Upload</button>
          <button type="button" id="btn-open-compare" class="btn btn-ghost btn-sm">Compare PDFs</button>
          <button type="button" id="btn-open-eval" class="btn btn-ghost btn-sm">Eval Review</button>
          <button type="button" id="btn-open-share" class="btn btn-ghost btn-sm hidden">Share</button>
          <button type="button" id="btn-export-pdf" class="btn btn-ghost btn-sm hidden">Export .pdf</button>
          <button type="button" id="btn-export-pack" class="btn btn-ghost btn-sm hidden">Export .md</button>
          <button type="button" id="btn-toggle-pdf" class="btn btn-ghost btn-sm hidden">Hide PDF</button>
          <span id="signed-in-pill" style="display:none;"></span>
        </div>
      </div>

      <div id="sync-banner" class="banner-bar hidden">
        <span id="sync-banner-msg"></span>
        <button type="button" id="btn-retry-sync" class="btn btn-ghost btn-sm">Retry</button>
      </div>

      <!-- Empty Workspace Onboarding -->
      <div id="workspace-empty" class="scroll-pane">
        <div style="max-width:740px; margin:40px auto; text-align:center;">
          <div class="hero-badge" style="margin-bottom:14px;">{ICON_SPARKLES} AI Summaries &bull; Cited Q&amp;A &bull; Study Flashcards</div>
          <h2 style="font-size:28px; color:#fff; margin-bottom:10px;">Understand any PDF <span class="grad-text">in seconds</span></h2>
          <p style="font-size:13px; color:#94a3b8; max-width:520px; margin:0 auto 20px;">
            Upload any research paper, lecture notes, or report to generate clear summaries, ask questions with clickable page citations, and practice with study flashcards.
          </p>
          <div style="display:flex; justify-content:center; gap:10px; flex-wrap:wrap;">
            <button type="button" id="btn-empty-upload" class="btn btn-primary">{ICON_UPLOAD} Upload Your PDF</button>
            <button type="button" id="btn-load-sample" class="btn btn-ghost">{ICON_SPARKLES} Load Sample RAG PDF</button>
          </div>
        </div>
      </div>

      <!-- Figma Marketplace-Style PDF Library Overview -->
      <div id="workspace-library" class="scroll-pane hidden">
        <div class="library-toolbar">
          <div id="lib-filter-pills" class="pill-row">
            <button type="button" class="filter-pill active" data-lib-filter="all">All Files</button>
            <button type="button" class="filter-pill" data-lib-filter="summarized">Summarized</button>
            <button type="button" class="filter-pill" data-lib-filter="unsummarized">Needs Summary</button>
          </div>
          <div style="display:flex; gap:8px; align-items:center;">
            <select id="lib-sort-select" name="lib_sort" aria-label="Sort documents" class="input" style="padding:6px 10px; font-size:12px; width:auto;">
              <option value="newest">Newest First</option>
              <option value="pages">Most Pages</option>
              <option value="name">Name (A-Z)</option>
            </select>
          </div>
        </div>
        <div id="library-grid" class="library-grid"></div>
      </div>

      <!-- Active Document Studio -->
      <div id="workspace-active" class="split-body hidden">
        <div class="primary-pane">
          <div class="tabs-bar" style="justify-content:space-between; flex-wrap:wrap;">
            <div style="display:flex; gap:6px; flex-wrap:wrap;">
              <button type="button" class="tab-btn active" data-tab="summarize">{ICON_BOOK} Summarize</button>
              <button type="button" class="tab-btn" data-tab="chat">{ICON_CHAT} Ask AI</button>
              <button type="button" class="tab-btn" data-tab="quiz">{ICON_GRAD} Study Quiz</button>
              <button type="button" class="tab-btn" data-tab="insights">{ICON_SPARKLES} Insights &amp; Map</button>
            </div>
            <div style="display:flex; align-items:center; gap:6px;">
              <select id="doc-folder-select" class="lang-select" title="Assign document to folder" aria-label="Assign document to folder">
                <option value="">No Folder</option>
              </select>
              <select id="ai-lang-select" class="lang-select" title="AI response language" aria-label="AI response language">
                <option value="auto">Lang: Auto</option>
                <option value="en">English</option>
                <option value="hi">हिन्दी (Hindi)</option>
                <option value="mr">मराठी (Marathi)</option>
              </select>
            </div>
          </div>

          <!-- Summarize Panel -->
          <section id="panel-summarize" class="tab-content">
            <div style="padding:14px 18px; border-bottom:1px solid var(--border-subtle); background:rgba(18,23,35,0.45);">
              <div id="summary-modes" class="modes-grid"></div>
              <div style="display:flex; justify-content:space-between; align-items:center; gap:8px; flex-wrap:wrap;">
                <button type="button" id="btn-gen-summary" class="btn btn-primary">{ICON_SPARKLES} Generate Summary</button>
                <div id="summary-actions" class="hidden" style="display:flex; gap:8px;">
                  <button type="button" id="btn-copy-summary" class="btn btn-ghost btn-sm">Copy</button>
                  <button type="button" id="btn-export-summary" class="btn btn-ghost btn-sm">Export .md</button>
                  <button type="button" id="btn-export-summary-pdf" class="btn btn-ghost btn-sm">Export .pdf</button>
                </div>
              </div>
            </div>
            <div id="summary-body" class="scroll-pane"></div>
          </section>

          <!-- Chat Q&A Panel -->
          <section id="panel-chat" class="tab-content hidden">
            <div style="padding:10px 18px; border-bottom:1px solid var(--border-subtle); display:flex; justify-content:space-between; align-items:center; gap:10px; flex-wrap:wrap;">
              <div style="display:flex; gap:6px; align-items:center;">
                <button type="button" id="btn-scope-doc" class="btn btn-primary btn-sm">This PDF</button>
                <button type="button" id="btn-scope-all" class="btn btn-ghost btn-sm">All PDFs</button>
              </div>
              <button type="button" id="btn-clear-chat" class="btn btn-ghost btn-sm">Clear Chat</button>
            </div>
            <div id="chat-messages" class="chat-list"></div>
            <div class="chat-composer">
              <div style="display:flex; gap:6px; flex-wrap:wrap; margin-bottom:8px;">
                <button type="button" class="chip" data-prompt="What are the main findings and conclusions?">Main findings?</button>
                <button type="button" class="chip" data-prompt="Explain the methodology step by step with page citations.">Methodology?</button>
                <button type="button" class="chip" data-prompt="Create 5 likely exam / viva questions with concise answers from this PDF.">Exam questions?</button>
                <button type="button" class="chip" data-prompt="What limitations, risks, or future work are mentioned?">Limitations?</button>
              </div>
              <form id="chat-form" class="chat-form">
                <button type="button" id="btn-voice-input" class="btn btn-ghost btn-sm" title="Voice input (Speech-to-Text)">Mic</button>
                <input id="chat-input" name="chat_question" type="text" aria-label="Ask a question about your PDF" placeholder="Ask a question in English, हिन्दी, or मराठी..." class="input" style="flex:1;" />
                <button type="submit" id="btn-send-chat" class="btn btn-primary">Ask AI</button>
              </form>
            </div>
          </section>

          <!-- Study Quiz Panel -->
          <section id="panel-quiz" class="tab-content hidden">
            <div style="padding:12px 18px; border-bottom:1px solid var(--border-subtle); display:flex; justify-content:space-between; align-items:center; gap:10px;">
              <div>
                <p style="font-size:12px; font-weight:600; color:#fff;">Interactive Study Flashcards</p>
                <p id="quiz-status-sub" style="font-size:11px; color:#94a3b8;">Auto-generated active recall cards with page citations</p>
              </div>
              <button type="button" id="btn-gen-quiz" class="btn btn-primary">{ICON_SPARKLES} Generate Flashcards</button>
            </div>
            <div id="quiz-body" class="scroll-pane"></div>
          </section>

          <!-- Insights: Glossary & Document Outline Mind-Map -->
          <section id="panel-insights" class="tab-content hidden">
            <div style="padding:12px 18px; border-bottom:1px solid var(--border-subtle); display:flex; justify-content:space-between; align-items:center; gap:10px; flex-wrap:wrap;">
              <div>
                <p style="font-size:12px; font-weight:600; color:#fff;">Glossary &amp; Document Outline Mind-Map</p>
                <p style="font-size:11px; color:#94a3b8;">Auto-extracted key terms, definitions, and navigable section hierarchy</p>
              </div>
              <button type="button" id="btn-gen-insights" class="btn btn-primary">{ICON_SPARKLES} Extract Insights</button>
            </div>
            <div id="insights-body" class="scroll-pane"></div>
          </section>
        </div>

        <!-- Right PDF / Text Split Pane -->
        <aside id="pdf-pane" class="pdf-pane">
          <div class="pdf-toolbar">
            <div style="display:flex; gap:6px; align-items:center;">
              <button type="button" id="btn-view-text" class="btn btn-primary btn-sm">Fast Text View</button>
              <button type="button" id="btn-view-pdf" class="btn btn-ghost btn-sm">PDF Preview</button>
            </div>
            <div style="display:flex; gap:5px; align-items:center;">
              <button type="button" id="btn-font-dec" class="btn btn-ghost btn-sm" title="Smaller text">A-</button>
              <button type="button" id="btn-font-inc" class="btn btn-ghost btn-sm" title="Larger text">A+</button>
              <button type="button" id="btn-copy-page" class="btn btn-ghost btn-sm" title="Copy current page text">Copy</button>
              <button type="button" id="btn-prev-page" class="btn btn-ghost btn-sm">&larr;</button>
              <span id="pdf-page-indicator" style="font-size:11px; color:#cbd5e1; white-space:nowrap;">Page 1</span>
              <button type="button" id="btn-next-page" class="btn btn-ghost btn-sm">&rarr;</button>
            </div>
          </div>
          <div id="pdf-search-bar" class="pdf-search-bar">
            <span style="color:#64748b; display:flex;">{ICON_SEARCH}</span>
            <input id="pdf-find-input" name="pdf_find" type="text" aria-label="Find words inside extracted pages" placeholder="Find words inside extracted pages..."
                   style="flex:1; background:transparent; border:none; outline:none; font-size:12px;" />
            <span id="pdf-find-count" style="font-size:11px; color:#94a3b8;"></span>
          </div>
          <div id="pdf-highlight-box" class="highlight-preview-card hidden" style="margin:10px 12px 0;">
            <div style="display:flex; justify-content:space-between; align-items:center; gap:8px;">
              <span id="pdf-highlight-title" style="font-size:11.5px; font-weight:600; color:#fde047;">PyMuPDF Citation Highlight</span>
              <button type="button" id="btn-close-highlight" class="btn btn-ghost btn-sm" style="padding:2px 8px;">Dismiss</button>
            </div>
            <img id="pdf-highlight-img" src="" alt="Highlighted PDF citation page" class="hidden" />
          </div>
          <div id="pdf-text-container" class="scroll-pane"></div>
          <div id="pdf-frame-container" class="hidden" style="flex:1; display:flex; flex-direction:column;">
            <iframe id="pdf-iframe" title="PDF Viewer" style="width:100%; height:100%; border:none; flex:1; background:#0b101d;"></iframe>
          </div>
        </aside>
      </div>
    </main>
  </div>

  <!-- Ctrl+K Command Palette Modal -->
  <div id="palette-modal" class="modal-backdrop hidden">
    <div class="modal-card">
      <form id="palette-form" style="display:flex; gap:8px; align-items:center; padding:12px 14px; border-bottom:1px solid var(--border-subtle);">
        <span style="color:#818cf8; display:flex;">{ICON_SEARCH}</span>
        <input id="palette-input" name="palette_query" type="text" aria-label="Search PDFs and content" placeholder="Filter PDFs or press Enter to search content across all PDFs..."
               style="flex:1; background:transparent; border:none; outline:none; font-size:13px;" />
        <button type="submit" id="btn-palette-search" class="btn btn-primary btn-sm">Search Content</button>
        <button type="button" id="btn-close-palette" class="btn btn-ghost btn-sm">Esc</button>
      </form>
      <div id="palette-results" style="max-height:60vh; overflow-y:auto; padding:12px;"></div>
    </div>
  </div>

  <!-- Compare Two Documents Modal -->
  <div id="compare-modal" class="modal-backdrop hidden">
    <div class="modal-card" style="max-width:720px; max-height:86vh; display:flex; flex-direction:column;">
      <div style="padding:14px 18px; border-bottom:1px solid var(--border-subtle); display:flex; justify-content:space-between; align-items:center;">
        <div>
          <h3 style="font-size:15px; font-weight:700; color:#fff;">Compare Two PDF Documents</h3>
          <p style="font-size:11.5px; color:#94a3b8;">Identify similarities, differences, and contradictions with citations from both files</p>
        </div>
        <button type="button" id="btn-close-compare" class="btn btn-ghost btn-sm">Close</button>
      </div>
      <div style="padding:16px 18px; overflow-y:auto; flex:1;">
        <div style="display:grid; grid-template-columns:1fr 1fr; gap:10px; margin-bottom:10px;">
          <div>
            <label for="compare-doc-a" style="font-size:11px; color:#94a3b8; display:block; margin-bottom:4px;">Document A</label>
            <select id="compare-doc-a" class="input" style="padding:8px 10px;"></select>
          </div>
          <div>
            <label for="compare-doc-b" style="font-size:11px; color:#94a3b8; display:block; margin-bottom:4px;">Document B</label>
            <select id="compare-doc-b" class="input" style="padding:8px 10px;"></select>
          </div>
        </div>
        <div style="display:flex; gap:8px; margin-bottom:14px;">
          <input id="compare-focus-input" type="text" aria-label="Comparison focus topic" placeholder="Optional comparison topic (e.g. methodology, metrics, limitations)..." class="input" style="flex:1;" />
          <button type="button" id="btn-run-compare" class="btn btn-primary">Run Comparison</button>
        </div>
        <div id="compare-result" style="font-size:13px; color:#cbd5e1; line-height:1.6;"></div>
      </div>
    </div>
  </div>

  <!-- Read-Only Share Link Modal -->
  <div id="share-modal" class="modal-backdrop hidden">
    <div class="modal-card" style="max-width:520px;">
      <div style="padding:14px 18px; border-bottom:1px solid var(--border-subtle); display:flex; justify-content:space-between; align-items:center;">
        <h3 style="font-size:15px; font-weight:700; color:#fff;">Share Read-Only Snapshot</h3>
        <button type="button" id="btn-close-share" class="btn btn-ghost btn-sm">Close</button>
      </div>
      <div style="padding:16px 18px;">
        <p style="font-size:12.5px; color:#94a3b8; margin-bottom:12px;">Create a read-only link for this document&apos;s summary and Q&amp;A transcript (no edit access).</p>
        <div style="display:flex; gap:14px; margin-bottom:12px; font-size:12.5px; color:#cbd5e1;">
          <label><input type="checkbox" id="share-inc-summary" checked /> Include Summary</label>
          <label><input type="checkbox" id="share-inc-chat" checked /> Include Q&amp;A Transcript</label>
        </div>
        <button type="button" id="btn-create-share" class="btn btn-primary">Generate Share Link</button>
        <div id="share-link-output" class="hidden" style="margin-top:12px; padding:10px; border-radius:8px; background:rgba(16,185,129,0.1); border:1px solid rgba(16,185,129,0.35);">
          <p id="share-url-text" style="font-size:12px; color:#a7f3d0; word-break:break-all; margin-bottom:8px;"></p>
          <div style="display:flex; gap:8px;">
            <button type="button" id="btn-copy-share" class="btn btn-ghost btn-sm">Copy URL</button>
            <button type="button" id="btn-revoke-share" class="btn btn-danger-soft btn-sm">Revoke</button>
          </div>
        </div>
      </div>
    </div>
  </div>

  <!-- Admin / Workspace Eval Review Modal -->
  <div id="eval-modal" class="modal-backdrop hidden">
    <div class="modal-card" style="max-width:740px; max-height:86vh; display:flex; flex-direction:column;">
      <div style="padding:14px 18px; border-bottom:1px solid var(--border-subtle); display:flex; justify-content:space-between; align-items:center;">
        <div>
          <h3 style="font-size:15px; font-weight:700; color:#fff;">Evaluation &amp; Feedback Review</h3>
          <p style="font-size:11.5px; color:#94a3b8;">User answer ratings (thumbs up/down) and offline RAG benchmark snapshot</p>
        </div>
        <button type="button" id="btn-close-eval" class="btn btn-ghost btn-sm">Close</button>
      </div>
      <div id="eval-modal-body" style="padding:16px 18px; overflow-y:auto; flex:1; font-size:12.5px; color:#cbd5e1;"></div>
    </div>
  </div>"""

    return _layout(
        title=f"{app_name} — AI PDF Marketplace & Workspace",
        body_html=body,
        boot_config={
            "page": "workspace" if force_workspace else "app",
            "neon_auth_enabled": neon_auth_enabled,
            "twilio_sms_enabled": twilio_sms_enabled,
            "workflows": SHOWCASE_WORKFLOWS,
        },
    )


def render_shared_page(*, app_name: str, shared: object) -> str:
    """Render a read-only public HTML view of a shared document summary and/or chat transcript."""
    filename = html.escape(str(getattr(shared, "filename", "Shared Document")))
    page_count = int(getattr(shared, "page_count", 0))
    summary_mode = html.escape(str(getattr(shared, "summary_mode", "executive")))
    summary = str(getattr(shared, "summary", "") or "")
    messages = list(getattr(shared, "messages", []) or [])

    summary_block = (
        f'<section style="margin-bottom:24px; padding:18px; border-radius:12px; background:rgba(255,255,255,0.03); border:1px solid var(--border-subtle);">'
        f'<h2 style="font-size:14px; font-weight:700; color:#a5b4fc; margin-bottom:10px;">Summary ({summary_mode.title()})</h2>'
        f'<div class="shared-md-body" style="font-size:13.5px; color:#e2e8f0; line-height:1.65; white-space:pre-wrap;">{html.escape(summary)}</div>'
        f"</section>"
        if summary
        else ""
    )

    msg_cards: list[str] = []
    for m in messages:
        role = str(getattr(m, "role", "user"))
        content = html.escape(str(getattr(m, "content", "")))
        badge = "Question" if role == "user" else "AI Answer"
        border = "rgba(99,102,241,0.35)" if role == "user" else "rgba(255,255,255,0.1)"
        msg_cards.append(
            f'<div style="padding:12px 14px; border-radius:10px; border:1px solid {border}; background:rgba(15,23,42,0.7); margin-bottom:10px;">'
            f'<p style="font-size:11px; font-weight:700; color:#94a3b8; margin-bottom:4px;">{badge}</p>'
            f'<div class="shared-md-body" style="font-size:13px; color:#e2e8f0; line-height:1.6; white-space:pre-wrap;">{content}</div>'
            f"</div>"
        )
    chat_block = (
        '<section style="padding:18px; border-radius:12px; background:rgba(255,255,255,0.03); border:1px solid var(--border-subtle);">'
        '<h2 style="font-size:14px; font-weight:700; color:#c4b5fd; margin-bottom:12px;">Q&amp;A Transcript</h2>'
        + "".join(msg_cards)
        + "</section>"
        if msg_cards
        else ""
    )

    body = f"""
  <div class="bg-studio bg-dot-grid" style="min-height:100vh; padding:28px 18px;">
    <div style="max-width:860px; margin:0 auto;">
      <header style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:10px; margin-bottom:20px;">
        <div class="brand-row">
          <div class="brand-icon">{ICON_BRAND}</div>
          <div>
            <span class="brand-title">{html.escape(app_name)} &bull; Shared Snapshot</span>
            <span class="brand-sub">Read-Only View &bull; {filename} ({page_count} pages)</span>
          </div>
        </div>
        <a href="/" class="btn btn-ghost btn-sm">Open {html.escape(app_name)}</a>
      </header>
      {summary_block}
      {chat_block}
    </div>
  </div>"""
    return _layout(
        title=f"{filename} — Shared | {app_name}",
        body_html=body,
        boot_config={"page": "shared"},
    )
