(function () {
  "use strict";

  function readBootConfig() {
    if (window.DOCUMIND_BOOT) return window.DOCUMIND_BOOT;
    const node = document.getElementById("documind-boot");
    if (!node || !node.textContent) return {};
    try {
      return JSON.parse(node.textContent);
    } catch (_) {
      return {};
    }
  }

  const BOOT = readBootConfig();
  const LEGACY_TOKEN_KEY = "documind_auth_token";
  const WORKSPACE_CACHE_KEY = "documind_workspace_cache_v1";
  const PAGES_CACHE_PREFIX = "documind_pages_v1:";
  const CHAT_CACHE_PREFIX = "documind_chat_v1:";

  const SUMMARY_MODES = [
    { id: "executive", label: "Executive", desc: "Overview + key findings" },
    { id: "bullets", label: "Key Bullets", desc: "Structured takeaways" },
    { id: "detailed", label: "Detailed", desc: "Deep section synthesis" },
    { id: "study_notes", label: "Study Notes", desc: "Concepts + revision Q&A" },
  ];

  // ---------- Safe Utilities & Low-Internet Helpers ----------
  function $(id) {
    return document.getElementById(id);
  }

  function escHtml(val) {
    return String(val ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function showToast(msg) {
    const el = $("toast");
    if (!el) return;
    el.textContent = msg;
    el.classList.remove("hidden");
    window.clearTimeout(showToast._timer);
    showToast._timer = window.setTimeout(() => el.classList.add("hidden"), 2600);
  }

  function formatBytes(bytes) {
    const n = Number(bytes || 0);
    if (n < 1024) return n + " B";
    if (n < 1024 * 1024) return (n / 1024).toFixed(1) + " KB";
    return (n / (1024 * 1024)).toFixed(1) + " MB";
  }

  function getCookie(name) {
    const prefix = name + "=";
    const parts = (document.cookie || "").split(";");
    for (let i = 0; i < parts.length; i += 1) {
      const item = parts[i].trim();
      if (item.startsWith(prefix)) {
        try {
          return decodeURIComponent(item.slice(prefix.length));
        } catch (_) {
          return item.slice(prefix.length);
        }
      }
    }
    return "";
  }

  function hasSessionCookie() {
    return getCookie("paperlens_has_session") === "1";
  }

  function clearAllLocalData() {
    try {
      window.localStorage.removeItem(LEGACY_TOKEN_KEY);
      const keys = [];
      for (let i = 0; i < window.localStorage.length; i += 1) {
        const k = window.localStorage.key(i);
        if (
          k === WORKSPACE_CACHE_KEY ||
          (k && (k.startsWith(PAGES_CACHE_PREFIX) || k.startsWith(CHAT_CACHE_PREFIX)))
        ) {
          keys.push(k);
        }
      }
      keys.forEach((k) => window.localStorage.removeItem(k));
    } catch (_) {}
    try {
      document.cookie = "paperlens_has_session=; Path=/; Max-Age=0; SameSite=Lax";
      document.cookie = "paperlens_csrf=; Path=/; Max-Age=0; SameSite=Lax";
    } catch (_) {}
  }

  // Purge any pre-existing token stored in localStorage from older client versions
  try {
    window.localStorage.removeItem(LEGACY_TOKEN_KEY);
  } catch (_) {}

  function readJsonCache(key, fallback) {
    try {
      const raw = window.localStorage.getItem(key);
      return raw ? JSON.parse(raw) : fallback;
    } catch (_) {
      return fallback;
    }
  }

  function writeJsonCache(key, val) {
    try {
      window.localStorage.setItem(key, JSON.stringify(val));
    } catch (_) {}
  }

  async function fetchWithTimeout(url, init = {}, timeoutMs = 30000) {
    const controller = new AbortController();
    const timer = window.setTimeout(() => controller.abort(), timeoutMs);
    const method = String(init.method || "GET").toUpperCase();
    const headers = Object.assign({}, init.headers || {});
    if (method !== "GET" && method !== "HEAD" && method !== "OPTIONS") {
      const csrf = getCookie("paperlens_csrf");
      if (csrf && !headers["X-CSRF-Token"]) {
        headers["X-CSRF-Token"] = csrf;
      }
    }
    try {
      return await fetch(url, {
        ...init,
        headers,
        credentials: "same-origin",
        signal: controller.signal,
      });
    } finally {
      window.clearTimeout(timer);
    }
  }

  async function apiJson(url, options = {}, retries = 0, timeoutMs = 30000) {
    let lastErr = null;
    for (let attempt = 0; attempt <= retries; attempt += 1) {
      try {
        const res = await fetchWithTimeout(url, options, timeoutMs);
        if ((res.status === 502 || res.status === 503 || res.status === 504) && attempt < retries) {
          await new Promise((r) => window.setTimeout(r, 450 * (attempt + 1)));
          continue;
        }
        const text = await res.text();
        let body = null;
        try {
          body = text ? JSON.parse(text) : null;
        } catch (_) {
          body = null;
        }
        if (!res.ok) {
          const detail = (body && (body.detail || body.message)) || text || ("HTTP " + res.status);
          const err = new Error(detail);
          err.status = res.status;
          throw err;
        }
        return body;
      } catch (err) {
        lastErr = err;
        if (err && typeof err.status === "number" && err.status < 500) {
          throw err;
        }
        if (attempt < retries) {
          await new Promise((r) => window.setTimeout(r, 450 * (attempt + 1)));
        }
      }
    }
    throw lastErr || new Error("Network request failed.");
  }

  function renderInlineMarkdown(escapedLine) {
    let html = escapedLine;
    html = html.replace(/`([^`]+)`/g, "<code>$1</code>");
    html = html.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
    html = html.replace(/(^|[\s(])\*([^*\n]+)\*(?=[\s.,;:)!?]|$)/g, "$1<em>$2</em>");
    html = html.replace(
      /\[Page\s+(\d+)\]/gi,
      '<button type="button" class="cite-pill" data-jump-page="$1">Page $1</button>'
    );
    return html;
  }

  function renderMarkdown(mdText) {
    const lines = String(mdText || "").split(/\r?\n/);
    const out = [];
    let inList = null;

    function closeList() {
      if (inList) {
        out.push(inList === "ol" ? "</ol>" : "</ul>");
        inList = null;
      }
    }

    for (const rawLine of lines) {
      const trimmed = rawLine.trim();
      if (!trimmed) {
        closeList();
        continue;
      }
      const escaped = escHtml(trimmed);
      if (escaped.startsWith("#### ")) {
        closeList();
        out.push("<h4>" + renderInlineMarkdown(escaped.slice(5)) + "</h4>");
      } else if (escaped.startsWith("### ")) {
        closeList();
        out.push("<h3>" + renderInlineMarkdown(escaped.slice(4)) + "</h3>");
      } else if (escaped.startsWith("## ")) {
        closeList();
        out.push("<h2>" + renderInlineMarkdown(escaped.slice(3)) + "</h2>");
      } else if (escaped.startsWith("# ")) {
        closeList();
        out.push("<h1>" + renderInlineMarkdown(escaped.slice(2)) + "</h1>");
      } else if (escaped.startsWith("&gt; ")) {
        closeList();
        out.push("<blockquote>" + renderInlineMarkdown(escaped.slice(5)) + "</blockquote>");
      } else if (/^[-*]\s+/.test(escaped)) {
        if (inList !== "ul") {
          closeList();
          out.push("<ul>");
          inList = "ul";
        }
        out.push("<li>" + renderInlineMarkdown(escaped.replace(/^[-*]\s+/, "")) + "</li>");
      } else if (/^\d+\.\s+/.test(escaped)) {
        if (inList !== "ol") {
          closeList();
          out.push("<ol>");
          inList = "ol";
        }
        out.push("<li>" + renderInlineMarkdown(escaped.replace(/^\d+\.\s+/, "")) + "</li>");
      } else if (inList && out.length && out[out.length - 1].startsWith("<li>")) {
        out[out.length - 1] =
          out[out.length - 1].slice(0, -5) + "<br>" + renderInlineMarkdown(escaped) + "</li>";
      } else {
        closeList();
        out.push("<p>" + renderInlineMarkdown(escaped) + "</p>");
      }
    }
    closeList();
    return '<div class="prose-documind">' + out.join("") + "</div>";
  }

  // Bind eye hide/unhide toggles globally
  document.addEventListener("click", (ev) => {
    const eyeBtn = ev.target.closest("[data-toggle-pw]");
    if (eyeBtn) {
      const inp = $(eyeBtn.getAttribute("data-toggle-pw"));
      if (inp) {
        inp.type = inp.type === "password" ? "text" : "password";
      }
    }
  });

  // ==========================================================
  // PAGE 1: LOGIN / REGISTRATION / SMS OTP / FORGOT PASSWORD
  // ==========================================================
  if (BOOT.page === "login") {
    if (hasSessionCookie()) {
      fetch("/api/auth/me", { credentials: "same-origin" })
        .then((res) => {
          if (res.ok) {
            window.location.replace("/");
          } else {
            clearAllLocalData();
          }
        })
        .catch(() => {
          clearAllLocalData();
        });
    }

    const state = {
      view: BOOT.initial_view || "login",
      neonAuth: Boolean(BOOT.neon_auth_enabled),
      email: "",
      phone: "",
      password: "",
      confirmPassword: "",
      challengeId: "",
      phoneChallengeToken: "",
      phoneFallback: false,
      verifyChallengeId: "",
    };

    const viewForms = {
      login: "form-login",
      register_form: "form-register",
      register_otp: "form-register-otp",
      neon_email_verify: "form-neon-email-verify",
      forgot_email: "form-forgot-email",
      forgot_new_pw: "form-forgot-reset",
      forgot_verify: "form-forgot-verify",
    };

    const subtitles = {
      login: "Sign in to access your AI PDF workspace",
      register_form: "Create your verified PaperLens account",
      register_otp: state.neonAuth
        ? "Verify your phone number via SMS OTP"
        : "Verify both email & phone OTP codes",
      neon_email_verify: "Enter the verification code sent to your email",
      forgot_email: "Step 1: Verify your registered email address",
      forgot_new_pw: "Step 2: Enter reset code & choose new password",
      forgot_verify: "Step 3: Confirm your new password via email",
    };

    function setAlert(id, msg) {
      const el = $(id);
      if (!el) return;
      if (!msg) {
        el.textContent = "";
        el.classList.add("hidden");
      } else {
        el.textContent = msg;
        el.classList.remove("hidden");
      }
    }

    function clearAlerts() {
      setAlert("auth-error", null);
      setAlert("auth-notice", null);
      setAlert("auth-preview", null);
    }

    function setView(v) {
      state.view = v;
      Object.values(viewForms).forEach((fid) => {
        const el = $(fid);
        if (el) el.classList.add("hidden");
      });
      const activeId = viewForms[v];
      if (activeId && $(activeId)) $(activeId).classList.remove("hidden");
      if ($("auth-subtitle")) $("auth-subtitle").textContent = subtitles[v] || subtitles.login;
      if (window.history && window.history.replaceState) {
        const nextUrl = v === "register_form" ? "/login?mode=register" : "/login";
        if (window.location.pathname + window.location.search !== nextUrl) {
          window.history.replaceState(null, "", nextUrl);
        }
      }
      const emailWrap = $("wrap-reg-email-otp");
      const emailOtpInp = $("reg-email-code");
      if (emailWrap && emailOtpInp) {
        if (state.neonAuth) {
          emailWrap.classList.add("hidden");
          emailOtpInp.removeAttribute("required");
        } else {
          emailWrap.classList.remove("hidden");
          emailOtpInp.setAttribute("required", "required");
        }
      }
      const phoneWrap = $("wrap-reg-phone-otp");
      const phoneOtpInp = $("reg-phone-code");
      if (phoneWrap && phoneOtpInp) {
        if (!state.neonAuth && state.phoneFallback) {
          phoneWrap.classList.add("hidden");
          phoneOtpInp.removeAttribute("required");
        } else {
          phoneWrap.classList.remove("hidden");
          phoneOtpInp.setAttribute("required", "required");
        }
      }
    }

    setView(state.view);

    document.querySelectorAll(".btn-goto-login").forEach((btn) =>
      btn.addEventListener("click", () => {
        clearAlerts();
        setView("login");
      })
    );
    $("btn-goto-register").addEventListener("click", () => {
      clearAlerts();
      setView("register_form");
    });
    $("btn-goto-forgot").addEventListener("click", () => {
      clearAlerts();
      setView("forgot_email");
    });
    $("btn-back-reg").addEventListener("click", () => {
      clearAlerts();
      setView("register_form");
    });

    function updateRegPasswordRules() {
      const pw = $("reg-password").value;
      const cpw = $("reg-confirm").value;
      const lenOk = pw.length >= 8;
      const mixOk = /[a-zA-Z]/.test(pw) && /\d/.test(pw);
      const matchOk = Boolean(pw) && pw === cpw;
      if ($("rule-len")) $("rule-len").classList.toggle("ok", lenOk);
      if ($("rule-mix")) $("rule-mix").classList.toggle("ok", mixOk);
      if ($("rule-match")) $("rule-match").classList.toggle("ok", matchOk);
    }
    $("reg-password").addEventListener("input", updateRegPasswordRules);
    $("reg-confirm").addEventListener("input", updateRegPasswordRules);

    function checkPasswordRules(pw, confirmPw) {
      if (pw !== confirmPw) return "Passwords do not match.";
      if (pw.length < 8 || !/[a-zA-Z]/.test(pw) || !/\d/.test(pw)) {
        return "Password must be at least 8 characters and include letters and numbers.";
      }
      return null;
    }

    // Sign In
    $("form-login").addEventListener("submit", async (e) => {
      e.preventDefault();
      clearAlerts();
      const btn = $("btn-login-submit");
      btn.disabled = true;
      btn.textContent = "Signing in...";
      try {
        const email = $("login-email").value.trim();
        const password = $("login-password").value;
        const url = state.neonAuth ? "/api/auth/neon/login" : "/api/auth/login";
        await apiJson(url, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ email, password }),
        });
        window.location.replace("/");
      } catch (err) {
        setAlert("auth-error", err.message || "Sign in failed.");
      } finally {
        btn.disabled = false;
        btn.textContent = "Sign In to Workspace";
      }
    });

    // Register Step 1
    $("form-register").addEventListener("submit", async (e) => {
      e.preventDefault();
      clearAlerts();
      const email = $("reg-email").value.trim();
      const phone = $("reg-phone").value.trim();
      const pw = $("reg-password").value;
      const cpw = $("reg-confirm").value;
      const pwErr = checkPasswordRules(pw, cpw);
      if (pwErr) {
        setAlert("auth-error", pwErr);
        return;
      }
      state.email = email;
      state.phone = phone;
      state.password = pw;
      state.confirmPassword = cpw;

      const btn = $("btn-reg-start");
      btn.disabled = true;
      btn.textContent = "Sending OTP...";
      try {
        if (state.neonAuth) {
          const res = await apiJson("/api/auth/phone-otp/start", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ phone, email }),
          });
          state.phoneChallengeToken = res.challenge_token;
          state.phone = res.phone;
          state.phoneFallback = res.phone_delivery === "email_fallback";

          if (state.phoneFallback) {
            btn.textContent = "Sending Email Code...";
            const neonRes = await apiJson("/api/auth/neon/register", {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({
                email,
                password: pw,
                confirm_password: cpw,
                phone_challenge_token: res.challenge_token,
                phone_code: "EMAIL_OTP",
              }),
            });
            $("neon-email-code").value = "";
            setAlert(
              "auth-notice",
              "Twilio Trial SMS only sends to verified numbers, so SMS for " +
                res.phone +
                " was skipped. A 6-digit verification code has been emailed to " +
                email +
                "."
            );
            setAlert("auth-preview", null);
            setView("neon_email_verify");
            return;
          }

          $("reg-phone-code").value = "";
          setAlert("auth-notice", res.message);
          if (res.preview_phone_code) {
            setAlert("auth-preview", "Preview Phone OTP: " + res.preview_phone_code);
          }
          setView("register_otp");
        } else {
          const res = await apiJson("/api/auth/register/start", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              email,
              phone,
              password: pw,
              confirm_password: cpw,
            }),
          });
          state.challengeId = res.challenge_id;
          state.phoneFallback = res.phone_delivery === "email_fallback";
          $("reg-email-code").value = "";
          $("reg-phone-code").value = state.phoneFallback ? "EMAIL_OTP" : "";
          setAlert("auth-notice", res.message);
          const previews = [];
          if (res.preview_email_code) previews.push("Email OTP: " + res.preview_email_code);
          if (res.preview_phone_code) previews.push("Phone OTP: " + res.preview_phone_code);
          setAlert("auth-preview", previews.length ? previews.join("  |  ") : null);
          setView("register_otp");
        }
      } catch (err) {
        setAlert("auth-error", err.message || "Could not start registration.");
      } finally {
        btn.disabled = false;
        btn.textContent = "Continue to OTP Verification";
      }
    });

    // Register Step 2
    $("form-register-otp").addEventListener("submit", async (e) => {
      e.preventDefault();
      clearAlerts();
      const btn = $("btn-reg-verify");
      btn.disabled = true;
      btn.textContent = "Verifying...";
      try {
        const phoneCode = $("reg-phone-code").value.trim();
        if (state.neonAuth) {
          const res = await apiJson("/api/auth/neon/register", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              email: state.email,
              password: state.password,
              confirm_password: state.confirmPassword,
              phone_challenge_token: state.phoneChallengeToken,
              phone_code: phoneCode,
            }),
          });
          $("neon-email-code").value = "";
          setAlert("auth-notice", res.message);
          setView("neon_email_verify");
        } else {
          const emailCode = $("reg-email-code").value.trim();
          await apiJson("/api/auth/register/verify", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              challenge_id: state.challengeId,
              email_code: emailCode,
              phone_code: phoneCode,
            }),
          });
          window.location.replace("/");
        }
      } catch (err) {
        setAlert("auth-error", err.message || "Verification failed.");
      } finally {
        btn.disabled = false;
        btn.textContent = "Verify & Continue";
      }
    });

    // Neon Email Verify
    $("form-neon-email-verify").addEventListener("submit", async (e) => {
      e.preventDefault();
      clearAlerts();
      const btn = $("btn-neon-email-verify");
      btn.disabled = true;
      btn.textContent = "Verifying Email...";
      try {
        const otp = $("neon-email-code").value.trim();
        const res = await apiJson("/api/auth/neon/verify-email", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            email: state.email,
            otp,
            password: state.password || null,
          }),
        });
        if (res.access_token) {
          window.location.replace("/");
          return;
        }
        setAlert("auth-notice", res.message || "Email verified! Please sign in below.");
        setView("login");
      } catch (err) {
        setAlert("auth-error", err.message || "Email verification failed.");
      } finally {
        btn.disabled = false;
        btn.textContent = "Verify Email & Enter Workspace";
      }
    });

    // Forgot Password Step 1
    $("form-forgot-email").addEventListener("submit", async (e) => {
      e.preventDefault();
      clearAlerts();
      const email = $("forgot-email-input").value.trim();
      state.email = email;
      const btn = $("btn-forgot-start");
      btn.disabled = true;
      btn.textContent = "Sending Reset Code...";
      try {
        if (state.neonAuth) {
          const res = await apiJson("/api/auth/neon/forgot-start", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ email }),
          });
          setAlert("auth-notice", res.message);
        } else {
          const res = await apiJson("/api/auth/forgot-password/start", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ email }),
          });
          state.challengeId = res.challenge_id;
          setAlert("auth-notice", res.message);
          if (res.preview_code) setAlert("auth-preview", "Preview Reset Code: " + res.preview_code);
        }
        $("forgot-reset-code").value = "";
        $("forgot-new-pw").value = "";
        $("forgot-confirm-pw").value = "";
        setView("forgot_new_pw");
      } catch (err) {
        setAlert("auth-error", err.message || "Could not send reset code.");
      } finally {
        btn.disabled = false;
        btn.textContent = "Send Reset Code to Email";
      }
    });

    // Forgot Password Step 2
    $("form-forgot-reset").addEventListener("submit", async (e) => {
      e.preventDefault();
      clearAlerts();
      const otp = $("forgot-reset-code").value.trim();
      const newPw = $("forgot-new-pw").value;
      const confirmPw = $("forgot-confirm-pw").value;
      const pwErr = checkPasswordRules(newPw, confirmPw);
      if (pwErr) {
        setAlert("auth-error", pwErr);
        return;
      }
      const btn = $("btn-forgot-reset");
      btn.disabled = true;
      btn.textContent = "Updating Password...";
      try {
        if (state.neonAuth) {
          const res = await apiJson("/api/auth/neon/forgot-reset", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              email: state.email,
              otp,
              new_password: newPw,
              confirm_password: confirmPw,
            }),
          });
          setAlert("auth-notice", res.message);
        } else {
          const res = await apiJson("/api/auth/forgot-password/submit", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              challenge_id: state.challengeId,
              reset_code: otp,
              new_password: newPw,
              confirm_password: confirmPw,
            }),
          });
          state.verifyChallengeId = res.verify_challenge_id;
          setAlert("auth-notice", res.message);
          if (res.preview_code) setAlert("auth-preview", "Preview Verify Code: " + res.preview_code);
        }
        $("forgot-final-code").value = "";
        setView("forgot_verify");
      } catch (err) {
        setAlert("auth-error", err.message || "Could not update password.");
      } finally {
        btn.disabled = false;
        btn.textContent = "Save New Password & Send Email Verification";
      }
    });

    // Forgot Password Step 3
    $("form-forgot-verify").addEventListener("submit", async (e) => {
      e.preventDefault();
      clearAlerts();
      const btn = $("btn-forgot-final");
      btn.disabled = true;
      btn.textContent = "Verifying...";
      try {
        const otp = $("forgot-final-code").value.trim();
        let res;
        if (state.neonAuth) {
          res = await apiJson("/api/auth/neon/forgot-verify", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ email: state.email, otp }),
          });
        } else {
          res = await apiJson("/api/auth/forgot-password/verify", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              verify_challenge_id: state.verifyChallengeId,
              verification_code: otp,
            }),
          });
        }
        setAlert("auth-notice", res.message || "New password verified! You can now sign in.");
        setView("login");
      } catch (err) {
        setAlert("auth-error", err.message || "Email verification failed.");
      } finally {
        btn.disabled = false;
        btn.textContent = "Confirm Verification & Sign In";
      }
    });
    return;
  }

  if (BOOT.page === "shared") {
    document.querySelectorAll(".shared-md-body").forEach((el) => {
      const raw = el.textContent || "";
      el.style.whiteSpace = "normal";
      el.innerHTML = renderMarkdown(raw);
    });
    return;
  }

  // ==========================================================
  // PAGE 2: LANDING MARKETPLACE OR AUTHENTICATED WORKSPACE
  // ==========================================================
  if (!hasSessionCookie()) {
    if (BOOT.page === "workspace") {
      window.location.replace("/login");
    } else {
      $("landing-view").classList.remove("hidden");
      $("workspace-view").classList.add("hidden");
      initLandingMarketplace();
    }
    return;
  }

  function initLandingMarketplace() {
    let activeCat = "all";
    let query = "";
    const cards = Array.from(document.querySelectorAll("[data-wf-card]"));
    const workflows = Array.isArray(BOOT.workflows) ? BOOT.workflows : [];

    function applyFilter() {
      let visible = 0;
      const q = query.trim().toLowerCase();
      cards.forEach((card) => {
        const cat = card.getAttribute("data-wf-cat") || "";
        const txt = (card.textContent || "").toLowerCase();
        const matchCat = activeCat === "all" || cat === activeCat;
        const matchQ = !q || txt.includes(q);
        const show = matchCat && matchQ;
        card.classList.toggle("hidden", !show);
        if (show) visible += 1;
      });
      if ($("landing-count-label")) {
        $("landing-count-label").textContent = "Showing " + visible + " workflow" + (visible === 1 ? "" : "s");
      }
    }

    if ($("landing-cat-pills")) {
      $("landing-cat-pills").addEventListener("click", (ev) => {
        const btn = ev.target.closest("[data-cat]");
        if (!btn) return;
        activeCat = btn.getAttribute("data-cat") || "all";
        document.querySelectorAll("#landing-cat-pills .filter-pill").forEach((p) => {
          p.classList.toggle("active", p === btn);
        });
        applyFilter();
      });
    }

    if ($("landing-search-input")) {
      $("landing-search-input").addEventListener("input", (e) => {
        query = e.target.value;
        applyFilter();
      });
    }

    if ($("landing-wf-grid")) {
      $("landing-wf-grid").addEventListener("click", (ev) => {
        const card = ev.target.closest("[data-wf-card]");
        if (!card) return;
        const wfId = card.getAttribute("data-wf-card");
        const item = workflows.find((w) => w.id === wfId);
        if (!item || !$("wf-preview-modal")) return;
        $("wf-modal-tag").textContent = item.tag || "";
        $("wf-modal-title").textContent = item.title || "";
        $("wf-modal-desc").textContent = item.desc || "";
        if ($("wf-modal-img")) {
          $("wf-modal-img").src = "/static/cards/" + item.id + ".svg";
          $("wf-modal-img").alt = item.title || "";
        }
        $("wf-modal-list").innerHTML = (item.highlights || [])
          .map((h) => "<li>" + escHtml(h) + "</li>")
          .join("");
        $("wf-preview-modal").classList.remove("hidden");
      });
    }

    if ($("btn-close-wf-modal")) {
      $("btn-close-wf-modal").addEventListener("click", () =>
        $("wf-preview-modal").classList.add("hidden")
      );
    }
    if ($("wf-preview-modal")) {
      $("wf-preview-modal").addEventListener("click", (e) => {
        if (e.target === $("wf-preview-modal")) $("wf-preview-modal").classList.add("hidden");
      });
    }
  }

  $("landing-view").classList.add("hidden");
  $("workspace-view").classList.remove("hidden");

  const ws = {
    profile: null,
    documents: [],
    selectedDocId: null,
    viewMode: "studio", // "library" | "studio"
    libFilter: "all",
    libSort: "newest",
    activeTab: "summarize",
    summaryMode: "executive",
    summaryLoading: false,
    summaryError: "",
    lastSummaryMeta: null,
    chatMessages: [],
    chatScope: "document",
    chatStreaming: false,
    quizCards: [],
    quizModel: "",
    quizDegraded: false,
    quizDegradedReason: "",
    quizIdx: 0,
    quizFlipped: false,
    quizMastered: {},
    quizLoading: false,
    showPdfPane: typeof window !== "undefined" ? window.innerWidth > 960 : true,
    pdfViewMode: "text",
    activePage: 1,
    pagesData: [],
    pdfSearchQuery: "",
    readerFontSize: 12,
    pdfBlobCache: new Map(),
    uploading: false,
    collections: [],
    selectedCollectionId: "all",
    insights: null,
    insightsLoading: false,
    feedbackByMsg: {},
    lastShareToken: "",
    speakingMsgId: null,
    aiLang: "auto",
  };

  function authHeaders(extra = {}) {
    const csrf = getCookie("paperlens_csrf");
    return csrf ? { "X-CSRF-Token": csrf, ...extra } : { ...extra };
  }

  function selectedDoc() {
    return ws.documents.find((d) => d.id === ws.selectedDocId) || null;
  }

  function showBanner(msg, isOfflineWarn) {
    const bar = $("sync-banner");
    $("sync-banner-msg").textContent = msg;
    bar.classList.remove("hidden");
    bar.style.background = isOfflineWarn ? "rgba(245, 158, 11, 0.1)" : "rgba(244, 63, 94, 0.1)";
    bar.style.color = isOfflineWarn ? "#fde68a" : "#fda4af";
  }

  function hideBanner() {
    $("sync-banner").classList.add("hidden");
  }

  function renderFolders() {
    const strip = $("folder-strip");
    if (strip) {
      const pills = [
        '<button type="button" class="folder-pill' +
          (ws.selectedCollectionId === "all" ? " active" : "") +
          '" data-folder-id="all">All</button>',
      ].concat(
        (ws.collections || []).map(
          (c) =>
            '<button type="button" class="folder-pill' +
            (ws.selectedCollectionId === c.id ? " active" : "") +
            '" data-folder-id="' +
            escHtml(c.id) +
            '">' +
            escHtml(c.name) +
            " (" +
            escHtml(c.document_count || 0) +
            ")</button>"
        )
      );
      strip.innerHTML = pills.join("");
    }
    const sel = $("doc-folder-select");
    if (sel) {
      const curDoc = selectedDoc();
      const opts = ['<option value="">No Folder</option>'].concat(
        (ws.collections || []).map(
          (c) => '<option value="' + escHtml(c.id) + '">' + escHtml(c.name) + "</option>"
        )
      );
      sel.innerHTML = opts.join("");
      sel.value = curDoc && curDoc.collection_id ? String(curDoc.collection_id) : "";
    }
  }

  function renderSidebar() {
    renderFolders();
    const allDocs = ws.documents || [];
    const docs =
      ws.selectedCollectionId && ws.selectedCollectionId !== "all"
        ? allDocs.filter((d) => String(d.collection_id || "") === String(ws.selectedCollectionId))
        : allDocs;
    $("doc-count-label").textContent = "Your PDFs (" + docs.length + ")";
    const listEl = $("doc-list");
    if (!docs.length) {
      listEl.innerHTML =
        '<div style="padding:20px 10px; text-align:center; font-size:12px; color:#64748b;">No PDFs in this view yet.</div>';
    } else {
      listEl.innerHTML = docs
        .map((d) => {
          const active = d.id === ws.selectedDocId ? " active" : "";
          const pg = d.page_count === 1 ? "page" : "pages";
          const colTag = d.collection_name
            ? ' &bull; <span style="color:#a5b4fc;">' + escHtml(d.collection_name) + "</span>"
            : "";
          return (
            '<div class="doc-item' +
            active +
            '" data-select-doc="' +
            escHtml(d.id) +
            '">' +
            '<div style="min-width:0;">' +
            '<p class="doc-name">' +
            escHtml(d.filename) +
            "</p>" +
            '<p class="doc-meta">' +
            escHtml(d.page_count) +
            " " +
            pg +
            " &bull; " +
            escHtml(formatBytes(d.file_size_bytes)) +
            colTag +
            "</p></div>" +
            '<button type="button" class="doc-del" data-delete-doc="' +
            escHtml(d.id) +
            '" title="Delete document">&times;</button>' +
            "</div>"
          );
        })
        .join("");
    }

    if (ws.profile) {
      const u = ws.profile.usage || {};
      const upUsed = Number(u.uploads_used || 0);
      const upLim = Number(u.uploads_limit || 10);
      const qUsed = Number(u.queries_used || 0);
      const qLim = Number(u.queries_limit || 100);
      $("plan-name").textContent = u.plan || "Free Plan";
      $("usage-uploads-txt").textContent = upUsed + "/" + upLim;
      $("usage-queries-txt").textContent = qUsed + "/" + qLim;
      $("usage-uploads-bar").style.width = Math.min(100, (upUsed / upLim) * 100) + "%";
      $("usage-queries-bar").style.width = Math.min(100, (qUsed / qLim) * 100) + "%";
      $("user-email-label").textContent = ws.profile.email || "";
      if ($("user-avatar-dot")) {
        $("user-avatar-dot").textContent = ((ws.profile.email || "U")[0] || "U").toUpperCase();
      }
      $("signed-in-pill").textContent = "Signed in as " + (ws.profile.email || "");
    }
  }

  function renderLibraryGrid() {
    const grid = $("library-grid");
    if (!grid) return;
    let items = ws.documents.slice();
    if (ws.libFilter === "summarized") {
      items = items.filter((d) => d.summaries && Object.keys(d.summaries).length > 0);
    } else if (ws.libFilter === "unsummarized") {
      items = items.filter((d) => !d.summaries || Object.keys(d.summaries).length === 0);
    }
    if (ws.libSort === "pages") {
      items.sort((a, b) => Number(b.page_count || 0) - Number(a.page_count || 0));
    } else if (ws.libSort === "name") {
      items.sort((a, b) => String(a.filename || "").localeCompare(String(b.filename || "")));
    }

    if (!items.length) {
      grid.innerHTML =
        '<div style="grid-column:1/-1; padding:36px; text-align:center; border:1px dashed var(--border-strong); border-radius:14px; color:#94a3b8;">No documents match this filter.</div>';
      return;
    }

    grid.innerHTML = items
      .map((d) => {
        const sums = d.summaries || {};
        const chips = SUMMARY_MODES.map((m) => {
          const done = sums[m.id] ? " done" : "";
          return '<span class="status-chip' + done + '">' + escHtml(m.label) + "</span>";
        }).join("");
        return (
          '<article class="lib-card" data-lib-open="' +
          escHtml(d.id) +
          '">' +
          '<div class="lib-card-preview">' +
          '<div style="display:flex; justify-content:space-between; align-items:center;">' +
          '<span class="tpl-tag">' +
          escHtml(d.page_count) +
          " PAGES</span>" +
          '<span style="font-size:11px; color:#94a3b8;">' +
          escHtml(formatBytes(d.file_size_bytes)) +
          "</span></div>" +
          '<p style="font-size:13.5px; font-weight:600; color:#fff; word-break:break-word;">' +
          escHtml(d.filename) +
          "</p></div>" +
          '<div class="lib-card-body">' +
          '<div class="status-chips">' +
          chips +
          "</div>" +
          '<div style="display:flex; gap:6px; margin-top:auto; padding-top:6px;">' +
          '<button type="button" class="btn btn-primary btn-sm" style="flex:1;" data-lib-action="open" data-doc-id="' +
          escHtml(d.id) +
          '">Open Studio</button>' +
          '<button type="button" class="btn btn-ghost btn-sm" data-lib-action="chat" data-doc-id="' +
          escHtml(d.id) +
          '">Ask AI</button>' +
          '<button type="button" class="btn btn-ghost btn-sm" data-lib-action="quiz" data-doc-id="' +
          escHtml(d.id) +
          '">Quiz</button>' +
          "</div></div></article>"
        );
      })
      .join("");
  }

  function renderTopAndVisibility() {
    const doc = selectedDoc();
    if (!ws.documents.length) {
      $("workspace-empty").classList.remove("hidden");
      $("workspace-library").classList.add("hidden");
      $("workspace-active").classList.add("hidden");
      $("btn-back-library").classList.add("hidden");
      $("btn-toggle-pdf").classList.add("hidden");
      $("btn-export-pack").classList.add("hidden");
      if ($("btn-export-pdf")) $("btn-export-pdf").classList.add("hidden");
      if ($("btn-open-share")) $("btn-open-share").classList.add("hidden");
      $("topbar-meta").textContent = "Workspace • Overview";
      return;
    }

    if (ws.viewMode === "library" || !doc) {
      $("workspace-empty").classList.add("hidden");
      $("workspace-library").classList.remove("hidden");
      $("workspace-active").classList.add("hidden");
      $("btn-back-library").classList.add("hidden");
      $("btn-toggle-pdf").classList.add("hidden");
      $("btn-export-pack").classList.add("hidden");
      if ($("btn-export-pdf")) $("btn-export-pdf").classList.add("hidden");
      if ($("btn-open-share")) $("btn-open-share").classList.add("hidden");
      $("topbar-meta").innerHTML =
        '<strong style="color:#fff;">Document Library</strong> &bull; ' +
        escHtml(ws.documents.length) +
        " PDF(s)";
      renderLibraryGrid();
      return;
    }

    $("workspace-empty").classList.add("hidden");
    $("workspace-library").classList.add("hidden");
    $("workspace-active").classList.remove("hidden");
    $("btn-back-library").classList.remove("hidden");
    $("btn-toggle-pdf").classList.remove("hidden");
    $("btn-export-pack").classList.remove("hidden");
    if ($("btn-export-pdf")) $("btn-export-pdf").classList.remove("hidden");
    if ($("btn-open-share")) $("btn-open-share").classList.remove("hidden");
    if ($("doc-folder-select")) $("doc-folder-select").value = doc.collection_id || "";
    $("btn-toggle-pdf").textContent = ws.showPdfPane ? "Hide PDF" : "Show PDF";
    $("pdf-pane").classList.toggle("hidden", !ws.showPdfPane);
    $("topbar-meta").innerHTML =
      '<strong style="color:#fff;">' +
      escHtml(doc.filename) +
      "</strong> &bull; " +
      escHtml(doc.page_count) +
      "p &bull; " +
      escHtml(doc.chunk_count) +
      " chunks &bull; " +
      escHtml(formatBytes(doc.file_size_bytes));
  }

  function renderSummaryPanel() {
    const doc = selectedDoc();
    if (!doc) return;
    $("summary-modes").innerHTML = SUMMARY_MODES.map((m) => {
      const active = m.id === ws.summaryMode ? " active" : "";
      const savedDot =
        doc.summaries && doc.summaries[m.id]
          ? '<span style="width:7px;height:7px;border-radius:9999px;background:#34d399;display:inline-block;" title="Saved"></span>'
          : "";
      return (
        '<button type="button" class="mode-card' +
        active +
        '" data-summary-mode="' +
        m.id +
        '">' +
        '<div style="display:flex;justify-content:space-between;align-items:center;">' +
        '<span style="font-size:12px;font-weight:600;">' +
        escHtml(m.label) +
        "</span>" +
        savedDot +
        "</div>" +
        '<p style="font-size:11px;color:#94a3b8;margin-top:2px;">' +
        escHtml(m.desc) +
        "</p></button>"
      );
    }).join("");

    const activeText =
      ws.lastSummaryMeta &&
      ws.lastSummaryMeta.document_id === doc.id &&
      ws.lastSummaryMeta.mode === ws.summaryMode
        ? ws.lastSummaryMeta.content
        : (doc.summaries && doc.summaries[ws.summaryMode]) || "";

    const genBtn = $("btn-gen-summary");
    genBtn.disabled = ws.summaryLoading;
    genBtn.textContent = ws.summaryLoading
      ? activeText
        ? "Regenerating..."
        : "Summarizing PDF..."
      : activeText
        ? "Regenerate"
        : "Generate Summary";

    $("summary-actions").classList.toggle("hidden", !activeText);
    const bodyEl = $("summary-body");
    if (ws.summaryLoading) {
      bodyEl.innerHTML =
        '<div style="max-width:420px;margin:24px auto;text-align:center;">' +
        '<p style="font-size:13px;color:#c7d2fe;font-weight:500;">Analyzing PDF &amp; generating cited summary...</p></div>';
    } else if (ws.summaryError) {
      bodyEl.innerHTML =
        '<div class="alert alert-err" style="max-width:560px;margin:16px auto;">' +
        "<strong>Could not generate summary:</strong> " +
        escHtml(ws.summaryError) +
        "</div>";
    } else if (activeText) {
      const showFallback =
        ws.lastSummaryMeta &&
        ws.lastSummaryMeta.document_id === doc.id &&
        ws.lastSummaryMeta.mode === ws.summaryMode &&
        Boolean(ws.lastSummaryMeta.degraded);
      const badgeHtml = showFallback
        ? '<div class="fallback-badge" title="' +
          escHtml(ws.lastSummaryMeta.degraded_reason || "Local fallback model used") +
          '">Answered by local fallback model</div>'
        : "";
      bodyEl.innerHTML = badgeHtml + renderMarkdown(activeText);
      bodyEl.scrollTop = 0;
    } else {
      bodyEl.innerHTML =
        '<div style="max-width:420px;margin:24px auto;text-align:center;">' +
        '<h3 style="font-size:14px;color:#fff;margin-bottom:6px;">Ready to summarize ' +
        escHtml(doc.filename) +
        "</h3>" +
        '<p style="font-size:12px;color:#94a3b8;">Choose a summary mode above and click <strong>Generate Summary</strong> to create a cited breakdown.</p></div>';
    }
  }

  function renderChatPanel() {
    $("btn-scope-doc").className =
      ws.chatScope === "document" ? "btn btn-primary btn-sm" : "btn btn-ghost btn-sm";
    $("btn-scope-all").className =
      ws.chatScope === "workspace" ? "btn btn-primary btn-sm" : "btn btn-ghost btn-sm";

    const listEl = $("chat-messages");
    if (!ws.chatMessages.length) {
      listEl.innerHTML =
        '<div style="margin:auto;text-align:center;max-width:400px;padding:30px 10px;">' +
        '<h3 style="font-size:14px;color:#fff;margin-bottom:6px;">Ask anything about your PDF</h3>' +
        '<p style="font-size:12px;color:#94a3b8;">Hybrid semantic + BM25 retrieval grounds every answer in exact page citations.</p></div>';
      return;
    }

    listEl.innerHTML = ws.chatMessages
      .map((msg) => {
        if (msg.role === "user") {
          return '<div class="msg-user">' + escHtml(msg.content) + "</div>";
        }
        const sources = Array.isArray(msg.sources) ? msg.sources : [];
        let sourcesHtml = "";
        if (sources.length) {
          sourcesHtml =
            '<div class="sources-box"><p style="font-size:11px;font-weight:600;color:#a5b4fc;">Retrieved Evidence (' +
            sources.length +
            ")</p>" +
            sources
              .map(
                (s) =>
                  '<div class="source-card">' +
                  '<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:4px;gap:6px;">' +
                  '<div style="display:flex;align-items:center;gap:6px;">' +
                  '<button type="button" class="cite-pill" data-jump-page="' +
                  escHtml(s.page_number) +
                  '" data-cite-query="' +
                  escHtml((s.snippet || "").slice(0, 80)) +
                  '">' +
                  escHtml(s.filename) +
                  " &bull; Page " +
                  escHtml(s.page_number) +
                  "</button>" +
                  '<button type="button" class="fb-btn" data-highlight-page="' +
                  escHtml(s.page_number) +
                  '" data-highlight-q="' +
                  escHtml((s.snippet || "").slice(0, 90)) +
                  '">Highlight</button></div>' +
                  '<span style="color:#94a3b8;">Semantic ' +
                  Math.round(Number(s.semantic_score || 0) * 100) +
                  "% &bull; RRF " +
                  Number(s.hybrid_score || 0).toFixed(4) +
                  "</span></div>" +
                  '<p style="color:#cbd5e1;">' +
                  escHtml(s.snippet) +
                  "</p></div>"
              )
              .join("") +
            "</div>";
        }
        const contentHtml = msg.content
          ? renderMarkdown(msg.content)
          : '<p style="font-size:12px;color:#94a3b8;">Thinking...</p>';
        const isFallback = Boolean(msg.degraded) || msg.model_used === "paperlens-ml-v1";
        const fallbackBadge = isFallback
          ? '<div class="fallback-badge" title="' +
            escHtml(msg.degraded_reason || "Local fallback model used") +
            '">Answered by local fallback model</div>'
          : "";
        const fb = ws.feedbackByMsg[String(msg.id)] || "";
        const speaking = String(ws.speakingMsgId) === String(msg.id);
        const actionRow = msg.content
          ? '<div class="feedback-row">' +
            '<button type="button" class="msg-action-btn" data-copy-msg="' +
            escHtml(msg.id) +
            '">Copy Answer</button>' +
            '<button type="button" class="fb-btn" data-speak-msg="' +
            escHtml(msg.id) +
            '">' +
            (speaking ? "Stop Audio" : "Listen") +
            "</button>" +
            '<button type="button" class="fb-btn' +
            (fb === "up" ? " active-up" : "") +
            '" data-fb-msg="' +
            escHtml(msg.id) +
            '" data-fb-rating="up" title="Helpful answer">&#128077; Good</button>' +
            '<button type="button" class="fb-btn' +
            (fb === "down" ? " active-down" : "") +
            '" data-fb-msg="' +
            escHtml(msg.id) +
            '" data-fb-rating="down" title="Needs improvement">&#128078; Fix</button>' +
            "</div>"
          : "";
        return '<div class="msg-ai">' + fallbackBadge + contentHtml + sourcesHtml + actionRow + "</div>";
      })
      .join("");
    listEl.scrollTop = listEl.scrollHeight;
  }

  function renderQuizPanel() {
    const doc = selectedDoc();
    if (!doc) return;
    const cards = ws.quizCards;
    const masteredCount = Object.values(ws.quizMastered).filter(Boolean).length;
    $("quiz-status-sub").textContent = cards.length
      ? masteredCount + " of " + cards.length + " mastered • PaperLens"
      : "Auto-generated active recall cards with page citations";
    $("btn-gen-quiz").disabled = ws.quizLoading;
    $("btn-gen-quiz").textContent = ws.quizLoading
      ? "Generating Quiz..."
      : cards.length
        ? "New Flashcards"
        : "Generate Flashcards";

    const bodyEl = $("quiz-body");
    if (!cards.length) {
      bodyEl.innerHTML =
        '<div style="max-width:420px;margin:48px auto;text-align:center;">' +
        '<h3 style="font-size:14px;color:#fff;margin-bottom:8px;">Turn ' +
        escHtml(doc.filename) +
        " into an active study deck</h3>" +
        '<p style="font-size:12px;color:#94a3b8;margin-bottom:14px;">Generate grounded Q&amp;A flashcards, flip cards to test yourself, and jump straight to the cited page.</p></div>';
      return;
    }

    const card = cards[ws.quizIdx];
    const pct = Math.round((masteredCount / cards.length) * 100);
    const quizBadge = ws.quizDegraded
      ? '<div class="fallback-badge" title="' +
        escHtml(ws.quizDegradedReason || "Local fallback model used") +
        '">Answered by local fallback model</div>'
      : "";
    bodyEl.innerHTML =
      '<div style="max-width:560px;margin:10px auto;">' +
      quizBadge +
      '<div style="display:flex;justify-content:space-between;font-size:11px;color:#94a3b8;margin-bottom:6px;">' +
      "<span>Card " +
      (ws.quizIdx + 1) +
      " of " +
      cards.length +
      '</span><span style="color:#34d399;font-weight:600;">' +
      pct +
      "% Mastered</span></div>" +
      '<div class="progress-track" style="margin-bottom:16px;"><div class="progress-fill-emerald" style="width:' +
      pct +
      '%"></div></div>' +
      '<div id="flashcard-stage" class="flashcard">' +
      '<div style="display:flex;justify-content:space-between;align-items:center;">' +
      '<span class="hero-pill" style="margin:0;padding:3px 10px;">' +
      escHtml(card.topic || "Key Concept") +
      "</span>" +
      '<span style="font-size:11px;color:#94a3b8;">' +
      (ws.quizFlipped ? "Answer" : "Question — click card to flip") +
      "</span></div>" +
      '<div style="padding:20px 0;font-size:15px;color:#fff;line-height:1.6;">' +
      escHtml(ws.quizFlipped ? card.answer : card.question) +
      "</div>" +
      '<div style="display:flex;justify-content:space-between;align-items:center;">' +
      '<button type="button" class="cite-pill" data-jump-page="' +
      escHtml(card.page_number) +
      '">Source: Page ' +
      escHtml(card.page_number) +
      "</button>" +
      '<span style="font-size:11px;color:#64748b;">' +
      (ws.quizMastered[card.id] ? "Mastered" : "Tap to flip") +
      "</span></div></div>" +
      '<div style="display:flex;justify-content:space-between;align-items:center;margin-top:14px;gap:8px;flex-wrap:wrap;">' +
      '<div style="display:flex;gap:8px;">' +
      '<button type="button" id="btn-quiz-prev" class="btn btn-ghost btn-sm"' +
      (ws.quizIdx === 0 ? " disabled" : "") +
      ">&larr; Prev</button>" +
      '<button type="button" id="btn-quiz-next" class="btn btn-ghost btn-sm"' +
      (ws.quizIdx >= cards.length - 1 ? " disabled" : "") +
      ">Next &rarr;</button></div>" +
      '<div style="display:flex;gap:8px;">' +
      '<button type="button" id="btn-quiz-learning" class="btn btn-danger-soft btn-sm">Still Learning</button>' +
      '<button type="button" id="btn-quiz-mastered" class="btn btn-primary btn-sm">Mark Mastered</button>' +
      "</div></div></div>";
  }

  function highlightText(rawText, query) {
    const escaped = escHtml(rawText);
    if (!query) return escaped;
    const safeQ = query.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    try {
      return escaped.replace(new RegExp("(" + safeQ + ")", "gi"), '<mark class="pdf-hit">$1</mark>');
    } catch (_) {
      return escaped;
    }
  }

  function renderPdfTextPane() {
    const doc = selectedDoc();
    $("pdf-page-indicator").textContent =
      "Page " + ws.activePage + (doc ? " / " + doc.page_count : "");
    $("btn-view-text").className =
      ws.pdfViewMode === "text" ? "btn btn-primary btn-sm" : "btn btn-ghost btn-sm";
    $("btn-view-pdf").className =
      ws.pdfViewMode === "pdf" ? "btn btn-primary btn-sm" : "btn btn-ghost btn-sm";
    if ($("pdf-search-bar")) {
      $("pdf-search-bar").classList.toggle("hidden", ws.pdfViewMode !== "text");
    }

    if (ws.pdfViewMode === "text") {
      $("pdf-text-container").classList.remove("hidden");
      $("pdf-frame-container").classList.add("hidden");
      if (!ws.pagesData.length) {
        $("pdf-text-container").innerHTML =
          '<p style="font-size:12px;color:#94a3b8;">Loading extracted document pages...</p>';
        if ($("pdf-find-count")) $("pdf-find-count").textContent = "";
      } else {
        const q = ws.pdfSearchQuery.trim();
        let totalMatches = 0;
        if (q) {
          const lowerQ = q.toLowerCase();
          ws.pagesData.forEach((p) => {
            if ((p.text || "").toLowerCase().includes(lowerQ)) totalMatches += 1;
          });
          if ($("pdf-find-count")) {
            $("pdf-find-count").textContent = totalMatches + " page(s)";
          }
        } else if ($("pdf-find-count")) {
          $("pdf-find-count").textContent = "";
        }

        $("pdf-text-container").innerHTML = ws.pagesData
          .map((p) => {
            const hl = Number(p.page_number) === Number(ws.activePage) ? " highlight" : "";
            return (
              '<div id="pdf-text-page-' +
              escHtml(p.page_number) +
              '" class="page-text-card' +
              hl +
              '">' +
              '<p style="font-size:11px;font-weight:600;color:#818cf8;margin-bottom:6px;">Page ' +
              escHtml(p.page_number) +
              "</p>" +
              '<p style="font-size:' +
              ws.readerFontSize +
              'px;color:#cbd5e1;white-space:pre-wrap;line-height:1.6;">' +
              highlightText(p.text, q) +
              "</p></div>"
            );
          })
          .join("");
        const targetEl = $("pdf-text-page-" + ws.activePage);
        if (targetEl) targetEl.scrollIntoView({ block: "nearest", behavior: "smooth" });
      }
    } else {
      $("pdf-text-container").classList.add("hidden");
      $("pdf-frame-container").classList.remove("hidden");
    }
  }

  async function loadPagesForSelected(docId) {
    const cached = readJsonCache(PAGES_CACHE_PREFIX + docId, null);
    if (Array.isArray(cached) && cached.length) {
      ws.pagesData = cached;
      renderPdfTextPane();
    } else {
      ws.pagesData = [];
      renderPdfTextPane();
    }
    try {
      const pages = await apiJson(
        "/api/documents/" + encodeURIComponent(docId) + "/pages",
        { headers: authHeaders() },
        1
      );
      if (ws.selectedDocId === docId && Array.isArray(pages)) {
        ws.pagesData = pages;
        writeJsonCache(PAGES_CACHE_PREFIX + docId, pages);
        renderPdfTextPane();
      }
    } catch (_) {}
  }

  async function loadPdfBlobIfNeeded(docId) {
    if (!ws.showPdfPane || ws.pdfViewMode !== "pdf") return;
    let url = ws.pdfBlobCache.get(docId);
    if (!url) {
      try {
        const res = await fetchWithTimeout(
          "/api/documents/" + encodeURIComponent(docId) + "/file",
          { headers: authHeaders() },
          30000
        );
        if (!res.ok) throw new Error("PDF download failed");
        const blob = await res.blob();
        url = URL.createObjectURL(blob);
        if (ws.pdfBlobCache.size >= 6) {
          const oldestKey = ws.pdfBlobCache.keys().next().value;
          const oldestUrl = ws.pdfBlobCache.get(oldestKey);
          if (oldestUrl) URL.revokeObjectURL(oldestUrl);
          ws.pdfBlobCache.delete(oldestKey);
        }
        ws.pdfBlobCache.set(docId, url);
      } catch (_) {
        ws.pdfViewMode = "text";
        showToast("Switched to fast text view due to slow/offline connection.");
        renderPdfTextPane();
        return;
      }
    }
    $("pdf-iframe").src = url + "#page=" + ws.activePage;
  }

  async function loadChatForSelected(docId) {
    const cached = readJsonCache(CHAT_CACHE_PREFIX + docId, null);
    ws.chatMessages = Array.isArray(cached) ? cached : [];
    renderChatPanel();
    try {
      const rows = await apiJson(
        "/api/documents/" + encodeURIComponent(docId) + "/messages",
        { headers: authHeaders() },
        1
      );
      if (ws.selectedDocId === docId && Array.isArray(rows)) {
        ws.chatMessages = rows;
        writeJsonCache(CHAT_CACHE_PREFIX + docId, rows);
        renderChatPanel();
      }
    } catch (_) {}
  }

  function selectDocument(docId, page = 1) {
    ws.selectedDocId = docId;
    ws.viewMode = "studio";
    ws.activePage = page;
    ws.summaryError = "";
    ws.lastSummaryMeta = null;
    ws.quizCards = [];
    ws.quizDegraded = false;
    ws.quizDegradedReason = "";
    ws.quizMastered = {};
    ws.quizFlipped = false;
    ws.quizIdx = 0;
    ws.insights = null;
    ws.insightsLoading = false;
    ws.pdfSearchQuery = "";
    if ($("pdf-find-input")) $("pdf-find-input").value = "";
    if ($("pdf-highlight-box")) $("pdf-highlight-box").classList.add("hidden");
    renderSidebar();
    renderTopAndVisibility();
    renderSummaryPanel();
    renderQuizPanel();
    renderInsightsPanel();
    loadPagesForSelected(docId);
    loadChatForSelected(docId);
    loadPdfBlobIfNeeded(docId);
    closeMobileSidebar();
  }

  function openMobileSidebar() {
    const sb = $("workspace-sidebar");
    const bd = $("sidebar-backdrop");
    if (sb) sb.classList.add("open");
    if (bd) bd.classList.remove("hidden");
  }

  function closeMobileSidebar() {
    const sb = $("workspace-sidebar");
    const bd = $("sidebar-backdrop");
    if (sb) sb.classList.remove("open");
    if (bd) bd.classList.add("hidden");
  }

  function jumpToPage(page) {
    ws.activePage = Math.max(1, Number(page || 1));
    ws.showPdfPane = true;
    renderTopAndVisibility();
    renderPdfTextPane();
    if (ws.selectedDocId && ws.pdfViewMode === "pdf") {
      loadPdfBlobIfNeeded(ws.selectedDocId);
    }
    if (typeof window !== "undefined" && window.innerWidth <= 960 && $("pdf-pane")) {
      $("pdf-pane").scrollIntoView({ behavior: "smooth", block: "start" });
    }
  }

  function setActiveTab(tab) {
    ws.activeTab = tab;
    document.querySelectorAll(".tab-btn").forEach((b) => {
      b.classList.toggle("active", b.getAttribute("data-tab") === tab);
    });
    ["summarize", "chat", "quiz", "insights"].forEach((t) => {
      if ($("panel-" + t)) $("panel-" + t).classList.toggle("hidden", t !== tab);
    });
  }

  function renderOutlineHtml(node, depth = 0) {
    if (!node) return "";
    const children = (node.children || []).map((ch) => renderOutlineHtml(ch, depth + 1)).join("");
    return (
      '<li class="outline-node">' +
      '<div style="display:flex;justify-content:space-between;align-items:center;gap:8px;">' +
      '<span style="font-size:' +
      (depth === 0 ? "13.5" : "12.5") +
      "px;font-weight:" +
      (depth <= 1 ? "600" : "400") +
      ';color:#e2e8f0;">' +
      escHtml(node.title || "") +
      "</span>" +
      '<button type="button" class="cite-pill" data-jump-page="' +
      escHtml(node.page_number || 1) +
      '">Page ' +
      escHtml(node.page_number || 1) +
      "</button></div>" +
      (children ? '<ul class="outline-tree">' + children + "</ul>" : "") +
      "</li>"
    );
  }

  function renderInsightsPanel() {
    const body = $("insights-body");
    if (!body) return;
    const doc = selectedDoc();
    if (!doc) {
      body.innerHTML = "";
      return;
    }
    if (ws.insightsLoading) {
      body.innerHTML =
        '<div style="padding:36px 0;text-align:center;color:#94a3b8;font-size:13px;">Extracting glossary terms and section mind-map...</div>';
      return;
    }
    if (!ws.insights) {
      body.innerHTML =
        '<div style="padding:40px 20px;text-align:center;border:1px dashed var(--border-strong);border-radius:14px;">' +
        '<p style="font-size:14px;font-weight:600;color:#e2e8f0;margin-bottom:6px;">Glossary &amp; Outline Mind-Map</p>' +
        '<p style="font-size:12.5px;color:#94a3b8;">Click Extract Insights above to map sections and extract key terminology.</p></div>';
      return;
    }
    const badge = ws.insights.degraded
      ? '<div class="fallback-badge" title="' + escHtml(ws.insights.degraded_reason || "") + '">Answered by local fallback model</div>'
      : "";
    const terms = (ws.insights.glossary || [])
      .map(
        (g) =>
          '<div class="glossary-card">' +
          '<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:4px;gap:6px;">' +
          '<strong style="font-size:12.5px;color:#fff;">' +
          escHtml(g.term) +
          "</strong>" +
          '<button type="button" class="cite-pill" data-jump-page="' +
          escHtml(g.page_number) +
          '">p.' +
          escHtml(g.page_number) +
          "</button></div>" +
          '<p style="font-size:12px;color:#cbd5e1;line-height:1.5;">' +
          escHtml(g.definition) +
          "</p></div>"
      )
      .join("");
    body.innerHTML =
      badge +
      '<h4 style="font-size:13px;font-weight:700;color:#a5b4fc;margin:4px 0 10px;">Document Mind-Map &amp; Section Outline</h4>' +
      '<ul class="outline-tree">' +
      renderOutlineHtml(ws.insights.outline) +
      "</ul>" +
      '<h4 style="font-size:13px;font-weight:700;color:#c4b5fd;margin:18px 0 10px;">Extracted Key Terms &amp; Glossary (' +
      escHtml((ws.insights.glossary || []).length) +
      ")</h4>" +
      '<div class="glossary-grid">' +
      terms +
      "</div>";
  }

  async function refreshBootstrap() {
    if (typeof navigator !== "undefined" && navigator.onLine === false) {
      showBanner("You appear offline — showing saved workspace cache.", true);
      return;
    }
    try {
      const boot = await apiJson("/api/auth/bootstrap", { headers: authHeaders() }, 2, 30000);
      hideBanner();
      ws.profile = boot.user;
      ws.documents = boot.documents || [];
      writeJsonCache(WORKSPACE_CACHE_KEY, boot);
      loadCollections();
      if (!ws.selectedDocId && ws.documents.length) {
        selectDocument(ws.documents[0].id, 1);
      } else {
        if (ws.selectedDocId && !ws.documents.some((d) => d.id === ws.selectedDocId)) {
          ws.selectedDocId = ws.documents[0] ? ws.documents[0].id : null;
        }
        renderSidebar();
        renderTopAndVisibility();
        renderSummaryPanel();
      }
    } catch (err) {
      if (err && err.status === 401) {
        clearAllLocalData();
        window.location.replace("/login");
        return;
      }
      showBanner("Slow or offline connection — showing saved workspace cache.", true);
    }
  }

  // Hydrate cached workspace immediately before network finishes
  const cachedBoot = readJsonCache(WORKSPACE_CACHE_KEY, null);
  if (cachedBoot && cachedBoot.user) {
    ws.profile = cachedBoot.user;
    ws.documents = cachedBoot.documents || [];
    if (ws.documents.length) {
      selectDocument(ws.documents[0].id, 1);
    } else {
      renderSidebar();
      renderTopAndVisibility();
    }
  }
  refreshBootstrap();

  // ---------- Event Wiring ----------
  if ($("btn-mobile-sidebar")) {
    $("btn-mobile-sidebar").addEventListener("click", openMobileSidebar);
  }
  if ($("btn-close-sidebar")) {
    $("btn-close-sidebar").addEventListener("click", closeMobileSidebar);
  }
  if ($("sidebar-backdrop")) {
    $("sidebar-backdrop").addEventListener("click", closeMobileSidebar);
  }
  $("btn-library-view").addEventListener("click", () => {
    ws.viewMode = "library";
    renderTopAndVisibility();
    closeMobileSidebar();
  });
  $("btn-back-library").addEventListener("click", () => {
    ws.viewMode = "library";
    renderTopAndVisibility();
  });
  $("btn-topbar-upload").addEventListener("click", () => !ws.uploading && $("pdf-file-input").click());

  $("lib-filter-pills").addEventListener("click", (ev) => {
    const btn = ev.target.closest("[data-lib-filter]");
    if (!btn) return;
    ws.libFilter = btn.getAttribute("data-lib-filter") || "all";
    document.querySelectorAll("#lib-filter-pills .filter-pill").forEach((p) => {
      p.classList.toggle("active", p === btn);
    });
    renderLibraryGrid();
  });
  $("lib-sort-select").addEventListener("change", (e) => {
    ws.libSort = e.target.value;
    renderLibraryGrid();
  });
  $("library-grid").addEventListener("click", (ev) => {
    const actBtn = ev.target.closest("[data-lib-action]");
    if (actBtn) {
      ev.stopPropagation();
      const docId = actBtn.getAttribute("data-doc-id");
      const action = actBtn.getAttribute("data-lib-action");
      selectDocument(docId, 1);
      if (action === "chat") setActiveTab("chat");
      else if (action === "quiz") setActiveTab("quiz");
      else setActiveTab("summarize");
      return;
    }
    const card = ev.target.closest("[data-lib-open]");
    if (card) {
      selectDocument(card.getAttribute("data-lib-open"), 1);
      setActiveTab("summarize");
    }
  });
  $("btn-retry-sync").addEventListener("click", refreshBootstrap);

  document.querySelectorAll(".tab-btn").forEach((btn) =>
    btn.addEventListener("click", () => setActiveTab(btn.getAttribute("data-tab")))
  );

  // Event delegation for doc selection, deletion, summary modes, page pills, flashcards
  $("doc-list").addEventListener("click", async (ev) => {
    const delBtn = ev.target.closest("[data-delete-doc]");
    if (delBtn) {
      ev.stopPropagation();
      const docId = delBtn.getAttribute("data-delete-doc");
      try {
        await apiJson("/api/documents/" + encodeURIComponent(docId), {
          method: "DELETE",
          headers: authHeaders(),
        });
        ws.documents = ws.documents.filter((d) => d.id !== docId);
        if (ws.selectedDocId === docId) {
          ws.selectedDocId = ws.documents[0] ? ws.documents[0].id : null;
        }
        await loadCollections();
        renderSidebar();
        renderTopAndVisibility();
        if (ws.selectedDocId) selectDocument(ws.selectedDocId, 1);
        showToast("Deleted PDF.");
      } catch (err) {
        showToast(err.message || "Delete failed.");
      }
      return;
    }
    const row = ev.target.closest("[data-select-doc]");
    if (row) selectDocument(row.getAttribute("data-select-doc"), 1);
  });

  document.addEventListener("click", (ev) => {
    const jumpBtn = ev.target.closest("[data-jump-page]");
    if (jumpBtn) {
      const targetPg = Number(jumpBtn.getAttribute("data-jump-page") || 1);
      const citeQ = jumpBtn.getAttribute("data-cite-query") || "";
      if (citeQ) {
        highlightPageCitation(targetPg, citeQ);
      } else {
        jumpToPage(targetPg);
      }
      return;
    }
    const hlBtn = ev.target.closest("[data-highlight-page]");
    if (hlBtn) {
      highlightPageCitation(
        Number(hlBtn.getAttribute("data-highlight-page") || 1),
        hlBtn.getAttribute("data-highlight-q") || ""
      );
      return;
    }
    const modeBtn = ev.target.closest("[data-summary-mode]");
    if (modeBtn) {
      ws.summaryMode = modeBtn.getAttribute("data-summary-mode");
      ws.summaryError = "";
      renderSummaryPanel();
    }
  });

  // Upload PDF(s) with persistent status/error feedback and background progress for large PDFs
  function setUploadStatus(mode, text, progressPct = null) {
    const box = $("upload-status");
    if (!box) return;
    if (!mode || !text) {
      box.innerHTML = "";
      box.className = "upload-status hidden";
      return;
    }
    box.className = "upload-status " + (mode === "err" ? "err" : "busy");
    const barHtml =
      typeof progressPct === "number"
        ? '<div class="upload-progress-track"><div class="upload-progress-fill" style="width:' +
          Math.max(0, Math.min(100, progressPct)) +
          '%"></div></div>'
        : "";
    box.innerHTML =
      '<div style="flex:1;min-width:0;"><span>' +
      escHtml(text) +
      "</span>" +
      barHtml +
      "</div>" +
      (mode === "err"
        ? '<button type="button" id="btn-dismiss-upload-err" style="font-weight:700;padding:0 4px;">&times;</button>'
        : "");
    const dismiss = $("btn-dismiss-upload-err");
    if (dismiss) dismiss.addEventListener("click", () => setUploadStatus(null, null));
  }

  async function waitForIngestJob(jobId, filename) {
    for (let i = 0; i < 300; i++) {
      await new Promise((r) => setTimeout(r, 400));
      const job = await apiJson(
        "/api/documents/jobs/" + encodeURIComponent(jobId),
        { headers: authHeaders() },
        0,
        30000
      );
      setUploadStatus("busy", job.message || "Indexing " + filename + "...", job.progress_pct);
      if (job.status === "completed" && job.document) {
        return { doc: job.document, cacheHit: Boolean(job.cache_hit) };
      }
      if (job.status === "failed") {
        throw new Error(job.error || "Background ingestion failed.");
      }
    }
    throw new Error("Upload processing timed out waiting for completion.");
  }

  async function uploadPdfFiles(fileList) {
    const files = Array.from(fileList || []);
    if (!files.length) return;
    ws.uploading = true;
    $("dropzone-label").textContent = "Processing PDF...";
    let uploadedCount = 0;

    try {
      for (const file of files) {
        const isPdf =
          file.name.toLowerCase().endsWith(".pdf") || file.type === "application/pdf";
        if (!isPdf) {
          setUploadStatus("err", "Skipped " + file.name + ": only .pdf files are supported.");
          continue;
        }
        if (file.size === 0 || file.size > 25 * 1024 * 1024) {
          setUploadStatus("err", file.name + " must be non-empty and under 25 MB.");
          continue;
        }

        const useAsyncJob = file.size >= 512 * 1024;
        setUploadStatus("busy", "Uploading & indexing " + file.name + "...", useAsyncJob ? 5 : null);
        const form = new FormData();
        form.append("file", file);
        try {
          let doc = null;
          let cacheHit = false;
          if (useAsyncJob) {
            const job = await apiJson(
              "/api/documents/upload/async",
              { method: "POST", headers: authHeaders(), body: form },
              0,
              120000
            );
            setUploadStatus("busy", job.message || "Processing...", job.progress_pct || 5);
            const done = await waitForIngestJob(job.job_id, file.name);
            doc = done.doc;
            cacheHit = done.cacheHit;
          } else {
            doc = await apiJson(
              "/api/documents/upload",
              { method: "POST", headers: authHeaders(), body: form },
              0,
              120000
            );
          }
          ws.documents.unshift(doc);
          selectDocument(doc.id, 1);
          uploadedCount += 1;
          setUploadStatus(null, null);
          showToast(
            "Indexed " +
              doc.filename +
              " (" +
              doc.page_count +
              "p)" +
              (cacheHit ? " • cached" : "")
          );
        } catch (err) {
          if (err && err.status === 401) {
            clearAllLocalData();
            window.location.replace("/login");
            return;
          }
          setUploadStatus("err", "Upload failed (" + file.name + "): " + (err.message || "Unknown error"));
        }
      }
      if (uploadedCount > 0) {
        refreshBootstrap();
      }
    } finally {
      ws.uploading = false;
      $("dropzone-label").textContent = "+ Upload PDF Document";
    }
  }

  $("pdf-dropzone").addEventListener("click", () => !ws.uploading && $("pdf-file-input").click());
  $("btn-empty-upload").addEventListener("click", () => !ws.uploading && $("pdf-file-input").click());
  $("pdf-file-input").addEventListener("change", (e) => {
    if (e.target.files && e.target.files.length) uploadPdfFiles(e.target.files);
    e.target.value = "";
  });
  $("pdf-dropzone").addEventListener("dragover", (e) => {
    e.preventDefault();
    $("pdf-dropzone").classList.add("drag-over");
  });
  $("pdf-dropzone").addEventListener("dragleave", () =>
    $("pdf-dropzone").classList.remove("drag-over")
  );
  $("pdf-dropzone").addEventListener("drop", (e) => {
    e.preventDefault();
    $("pdf-dropzone").classList.remove("drag-over");
    if (e.dataTransfer.files && e.dataTransfer.files.length) uploadPdfFiles(e.dataTransfer.files);
  });

  $("btn-load-sample").addEventListener("click", async () => {
    const btn = $("btn-load-sample");
    btn.disabled = true;
    btn.textContent = "Loading Sample...";
    try {
      const doc = await apiJson("/api/documents/sample", {
        method: "POST",
        headers: authHeaders(),
      });
      ws.documents.unshift(doc);
      selectDocument(doc.id, 1);
      refreshBootstrap();
      showToast("Loaded sample RAG PDF.");
    } catch (err) {
      showToast(err.message || "Failed loading sample PDF.");
    } finally {
      btn.disabled = false;
      btn.textContent = "Load Sample RAG PDF";
    }
  });

  // Summarize
  $("btn-gen-summary").addEventListener("click", async () => {
    const doc = selectedDoc();
    if (!doc) return;
    const hasExisting = Boolean(
      (ws.lastSummaryMeta && ws.lastSummaryMeta.document_id === doc.id && ws.lastSummaryMeta.mode === ws.summaryMode) ||
        (doc.summaries && doc.summaries[ws.summaryMode])
    );
    ws.summaryLoading = true;
    ws.summaryError = "";
    renderSummaryPanel();
    try {
      const res = await apiJson(
        "/api/documents/" + encodeURIComponent(doc.id) + "/summarize",
        {
          method: "POST",
          headers: authHeaders({ "Content-Type": "application/json" }),
          body: JSON.stringify({ mode: ws.summaryMode, force_refresh: hasExisting, language: ws.aiLang }),
        },
        0,
        60000
      );
      ws.lastSummaryMeta = res;
      if (res && res.content) {
        doc.summaries = doc.summaries || {};
        doc.summaries[ws.summaryMode] = res.content;
        writeJsonCache(WORKSPACE_CACHE_KEY, { user: ws.profile, documents: ws.documents });
      }
      showToast("Summary ready.");
    } catch (err) {
      ws.summaryError = (err && err.message) || "Summary failed. Please try again.";
      showToast(ws.summaryError);
    } finally {
      ws.summaryLoading = false;
      renderSummaryPanel();
    }
  });

  $("btn-copy-summary").addEventListener("click", async () => {
    const doc = selectedDoc();
    const txt =
      (ws.lastSummaryMeta && ws.lastSummaryMeta.content) ||
      (doc && doc.summaries && doc.summaries[ws.summaryMode]);
    if (!txt) return;
    try {
      await navigator.clipboard.writeText(txt);
      showToast("Summary copied.");
    } catch (_) {
      showToast("Copy blocked by browser permissions.");
    }
  });

  $("btn-export-summary").addEventListener("click", () => {
    const doc = selectedDoc();
    const txt =
      (ws.lastSummaryMeta && ws.lastSummaryMeta.content) ||
      (doc && doc.summaries && doc.summaries[ws.summaryMode]);
    if (!doc || !txt) return;
    const blob = new Blob(["# " + doc.filename + " (" + ws.summaryMode + ")\n\n" + txt + "\n"], {
      type: "text/markdown;charset=utf-8",
    });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = doc.filename.replace(/\.pdf$/i, "") + "_" + ws.summaryMode + "_summary.md";
    a.click();
    URL.revokeObjectURL(url);
  });

  // Streaming Grounded Chat Q&A (SSE)
  $("btn-scope-doc").addEventListener("click", () => {
    ws.chatScope = "document";
    renderChatPanel();
  });
  $("btn-scope-all").addEventListener("click", () => {
    ws.chatScope = "workspace";
    renderChatPanel();
  });
  $("btn-clear-chat").addEventListener("click", async () => {
    const doc = selectedDoc();
    if (!doc) return;
    try {
      await apiJson("/api/documents/" + encodeURIComponent(doc.id) + "/messages", {
        method: "DELETE",
        headers: authHeaders(),
      });
      ws.chatMessages = [];
      writeJsonCache(CHAT_CACHE_PREFIX + doc.id, []);
      renderChatPanel();
    } catch (err) {
      showToast(err.message || "Could not clear chat.");
    }
  });

  document.querySelectorAll(".chip[data-prompt]").forEach((ch) =>
    ch.addEventListener("click", () => {
      $("chat-input").value = ch.getAttribute("data-prompt");
      $("chat-input").focus();
    })
  );

  $("chat-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const doc = selectedDoc();
    const q = $("chat-input").value.trim();
    if (!doc || !q || ws.chatStreaming) return;
    $("chat-input").value = "";
    ws.chatStreaming = true;
    $("btn-send-chat").disabled = true;

    const userMsg = { id: "u-" + Date.now(), role: "user", content: q, sources: [] };
    const aiMsg = { id: "a-" + Date.now(), role: "assistant", content: "", sources: [] };
    ws.chatMessages.push(userMsg, aiMsg);
    renderChatPanel();

    try {
      const res = await fetchWithTimeout(
        "/api/documents/" + encodeURIComponent(doc.id) + "/ask/stream",
        {
          method: "POST",
          headers: authHeaders({ "Content-Type": "application/json" }),
          body: JSON.stringify({ question: q, scope: ws.chatScope, top_k: 5, language: ws.aiLang }),
        },
        60000
      );
      if (!res.ok || !res.body) {
        const txt = await res.text();
        throw new Error(txt || "Stream failed (" + res.status + ")");
      }
      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buf = "";
      let currentEvent = "message";

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buf += decoder.decode(value, { stream: true });
        const lines = buf.split(/\r?\n/);
        buf = lines.pop() || "";

        for (const line of lines) {
          if (line.startsWith("event:")) {
            currentEvent = line.slice(6).trim();
          } else if (line.startsWith("data:")) {
            const raw = line.slice(5).trim();
            if (!raw) continue;
            try {
              const payload = JSON.parse(raw);
              if (currentEvent === "sources") {
                aiMsg.sources = payload.sources || [];
                if (payload.degraded) {
                  aiMsg.degraded = true;
                  aiMsg.degraded_reason = payload.degraded_reason || "";
                }
              } else if (currentEvent === "token") {
                aiMsg.content += payload.text || "";
              } else if (currentEvent === "done") {
                if (payload.message_id) aiMsg.id = payload.message_id;
                if (payload.answer) aiMsg.content = payload.answer;
                if (payload.model_used) aiMsg.model_used = payload.model_used;
                if (typeof payload.degraded === "boolean") aiMsg.degraded = payload.degraded;
                if (payload.degraded_reason) aiMsg.degraded_reason = payload.degraded_reason;
              } else if (currentEvent === "error") {
                aiMsg.content = "Error: " + (payload.message || "Streaming error");
              }
              renderChatPanel();
            } catch (_) {}
          }
        }
      }
      writeJsonCache(CHAT_CACHE_PREFIX + doc.id, ws.chatMessages);
      refreshBootstrap();
    } catch (err) {
      aiMsg.content = "Error: " + (err.message || "Could not answer question.");
      renderChatPanel();
    } finally {
      ws.chatStreaming = false;
      $("btn-send-chat").disabled = false;
    }
  });

  // Study Quiz Flashcards
  $("btn-gen-quiz").addEventListener("click", async () => {
    const doc = selectedDoc();
    if (!doc) return;
    ws.quizLoading = true;
    renderQuizPanel();
    try {
      const res = await apiJson(
        "/api/documents/" + encodeURIComponent(doc.id) + "/quiz",
        { method: "POST", headers: authHeaders() },
        0,
        60000
      );
      ws.quizCards = res.cards || [];
      ws.quizModel = res.model_used || "";
      ws.quizDegraded = Boolean(res.degraded);
      ws.quizDegradedReason = res.degraded_reason || "";
      ws.quizIdx = 0;
      ws.quizFlipped = false;
      ws.quizMastered = {};
    } catch (err) {
      showToast(err.message || "Could not generate flashcards.");
    } finally {
      ws.quizLoading = false;
      renderQuizPanel();
    }
  });

  $("quiz-body").addEventListener("click", (ev) => {
    if (ev.target.closest("[data-jump-page]")) return;
    if (ev.target.closest("#flashcard-stage")) {
      ws.quizFlipped = !ws.quizFlipped;
      renderQuizPanel();
      return;
    }
    if (ev.target.closest("#btn-quiz-prev") && ws.quizIdx > 0) {
      ws.quizIdx -= 1;
      ws.quizFlipped = false;
      renderQuizPanel();
    } else if (ev.target.closest("#btn-quiz-next") && ws.quizIdx < ws.quizCards.length - 1) {
      ws.quizIdx += 1;
      ws.quizFlipped = false;
      renderQuizPanel();
    } else if (ev.target.closest("#btn-quiz-learning")) {
      const c = ws.quizCards[ws.quizIdx];
      if (c) ws.quizMastered[c.id] = false;
      if (ws.quizIdx < ws.quizCards.length - 1) ws.quizIdx += 1;
      ws.quizFlipped = false;
      renderQuizPanel();
    } else if (ev.target.closest("#btn-quiz-mastered")) {
      const c = ws.quizCards[ws.quizIdx];
      if (c) ws.quizMastered[c.id] = true;
      if (ws.quizIdx < ws.quizCards.length - 1) ws.quizIdx += 1;
      ws.quizFlipped = false;
      renderQuizPanel();
    }
  });

  // PDF / Text Split Pane
  $("btn-toggle-pdf").addEventListener("click", () => {
    ws.showPdfPane = !ws.showPdfPane;
    renderTopAndVisibility();
    if (ws.showPdfPane) {
      if (ws.selectedDocId && ws.pdfViewMode === "pdf") {
        loadPdfBlobIfNeeded(ws.selectedDocId);
      }
      if (typeof window !== "undefined" && window.innerWidth <= 960 && $("pdf-pane")) {
        $("pdf-pane").scrollIntoView({ behavior: "smooth", block: "start" });
      }
    }
  });
  $("btn-view-text").addEventListener("click", () => {
    ws.pdfViewMode = "text";
    renderPdfTextPane();
  });
  $("btn-view-pdf").addEventListener("click", () => {
    ws.pdfViewMode = "pdf";
    renderPdfTextPane();
    if (ws.selectedDocId) loadPdfBlobIfNeeded(ws.selectedDocId);
  });
  $("btn-prev-page").addEventListener("click", () => {
    if (ws.activePage > 1) jumpToPage(ws.activePage - 1);
  });
  $("btn-next-page").addEventListener("click", () => {
    const doc = selectedDoc();
    if (doc && ws.activePage < doc.page_count) jumpToPage(ws.activePage + 1);
  });
  $("btn-font-dec").addEventListener("click", () => {
    ws.readerFontSize = Math.max(10, ws.readerFontSize - 1);
    renderPdfTextPane();
  });
  $("btn-font-inc").addEventListener("click", () => {
    ws.readerFontSize = Math.min(18, ws.readerFontSize + 1);
    renderPdfTextPane();
  });
  $("btn-copy-page").addEventListener("click", async () => {
    const pageObj = ws.pagesData.find((p) => Number(p.page_number) === Number(ws.activePage));
    if (!pageObj || !pageObj.text) return;
    try {
      await navigator.clipboard.writeText(pageObj.text);
      showToast("Copied Page " + ws.activePage + " text.");
    } catch (_) {
      showToast("Copy blocked by browser permissions.");
    }
  });
  $("pdf-find-input").addEventListener("input", (e) => {
    ws.pdfSearchQuery = e.target.value;
    const q = ws.pdfSearchQuery.trim().toLowerCase();
    if (q) {
      const hit = ws.pagesData.find((p) => (p.text || "").toLowerCase().includes(q));
      if (hit) ws.activePage = Number(hit.page_number);
    }
    renderPdfTextPane();
  });

  // Copy Answer, Answer Feedback (Thumbs Up/Down), & Read-Aloud TTS in Chat
  $("chat-messages").addEventListener("click", async (ev) => {
    const copyBtn = ev.target.closest("[data-copy-msg]");
    if (copyBtn) {
      const mid = copyBtn.getAttribute("data-copy-msg");
      const msg = ws.chatMessages.find((m) => String(m.id) === String(mid));
      if (msg && msg.content) {
        try {
          await navigator.clipboard.writeText(msg.content);
          showToast("Answer copied.");
        } catch (_) {
          showToast("Copy blocked by browser permissions.");
        }
      }
      return;
    }

    const speakBtn = ev.target.closest("[data-speak-msg]");
    if (speakBtn) {
      const mid = speakBtn.getAttribute("data-speak-msg");
      const msg = ws.chatMessages.find((m) => String(m.id) === String(mid));
      if (!msg || !msg.content || typeof window.speechSynthesis === "undefined") {
        showToast("Speech synthesis not supported in this browser.");
        return;
      }
      window.speechSynthesis.cancel();
      if (String(ws.speakingMsgId) === String(mid)) {
        ws.speakingMsgId = null;
        renderChatPanel();
        return;
      }
      const utter = new SpeechSynthesisUtterance(msg.content.replace(/\[Page\s+\d+\]/gi, ""));
      utter.lang = ws.aiLang === "hi" ? "hi-IN" : ws.aiLang === "mr" ? "mr-IN" : "en-US";
      utter.onend = () => {
        ws.speakingMsgId = null;
        renderChatPanel();
      };
      ws.speakingMsgId = mid;
      window.speechSynthesis.speak(utter);
      renderChatPanel();
      return;
    }

    const fbBtn = ev.target.closest("[data-fb-msg]");
    if (fbBtn) {
      const doc = selectedDoc();
      const mid = fbBtn.getAttribute("data-fb-msg");
      const rating = fbBtn.getAttribute("data-fb-rating");
      if (!doc || !mid || !rating) return;
      const comment = rating === "down" ? (window.prompt("Optional note on what to improve:") || "") : "";
      try {
        await apiJson("/api/documents/" + encodeURIComponent(doc.id) + "/feedback", {
          method: "POST",
          headers: authHeaders({ "Content-Type": "application/json" }),
          body: JSON.stringify({ message_id: String(mid), rating, comment }),
        });
        ws.feedbackByMsg[String(mid)] = rating;
        renderChatPanel();
        showToast("Feedback saved (" + rating + ").");
      } catch (err) {
        showToast(err.message || "Could not save feedback.");
      }
    }
  });

  // 1-Click Full Study Pack Export
  $("btn-export-pack").addEventListener("click", () => {
    const doc = selectedDoc();
    if (!doc) return;
    const parts = [
      "# " + doc.filename + " — PaperLens Study Pack",
      "",
      "- **Pages:** " + doc.page_count,
      "- **Chunks:** " + doc.chunk_count,
      "",
    ];
    const sums = doc.summaries || {};
    SUMMARY_MODES.forEach((m) => {
      const txt =
        ws.lastSummaryMeta && ws.lastSummaryMeta.document_id === doc.id && ws.lastSummaryMeta.mode === m.id
          ? ws.lastSummaryMeta.content
          : sums[m.id];
      if (txt) {
        parts.push("## Summary (" + m.label + ")", "", txt, "");
      }
    });
    if (ws.chatMessages.length) {
      parts.push("## Q&A Transcript", "");
      ws.chatMessages.forEach((m) => {
        parts.push(m.role === "user" ? "### Question: " + m.content : m.content, "");
      });
    }
    if (ws.quizCards.length) {
      parts.push("## Flashcards", "");
      ws.quizCards.forEach((c, i) => {
        parts.push(
          "**" + (i + 1) + ". " + c.question + "** (Page " + c.page_number + ")",
          "- Answer: " + c.answer,
          ""
        );
      });
    }
    const blob = new Blob([parts.join("\n")], { type: "text/markdown;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = doc.filename.replace(/\.pdf$/i, "") + "_study_pack.md";
    a.click();
    URL.revokeObjectURL(url);
    showToast("Exported Full Study Pack (.md).");
  });

  // Ctrl+K Command Palette
  function openPalette() {
    $("palette-modal").classList.remove("hidden");
    $("palette-input").value = "";
    renderPaletteResults([]);
    $("palette-input").focus();
  }
  function closePalette() {
    $("palette-modal").classList.add("hidden");
  }
  function renderPaletteResults(hits) {
    const q = $("palette-input").value.trim().toLowerCase();
    const docs = ws.documents.filter((d) => !q || d.filename.toLowerCase().includes(q));
    let html = "";
    if (hits.length) {
      html += '<p style="font-size:11px;font-weight:600;color:#a5b4fc;margin-bottom:6px;">Matching Passages</p>';
      html += hits
        .map(
          (h) =>
            '<button type="button" class="source-card" style="width:100%;text-align:left;margin-bottom:6px;" data-pal-doc="' +
            escHtml(h.document_id) +
            '" data-pal-page="' +
            escHtml(h.page_number) +
            '">' +
            '<div style="color:#a5b4fc;font-weight:600;margin-bottom:3px;">' +
            escHtml(h.filename) +
            " &bull; Page " +
            escHtml(h.page_number) +
            '</div><p style="color:#cbd5e1;">' +
            escHtml(h.snippet) +
            "</p></button>"
        )
        .join("");
    }
    html += '<p style="font-size:11px;font-weight:600;color:#94a3b8;margin:8px 0 6px;">Your PDFs</p>';
    html += docs
      .map(
        (d) =>
          '<button type="button" class="doc-item" style="width:100%;text-align:left;" data-pal-doc="' +
          escHtml(d.id) +
          '" data-pal-page="1">' +
          '<span class="doc-name">' +
          escHtml(d.filename) +
          '</span><span class="doc-meta">' +
          escHtml(d.page_count) +
          "p</span></button>"
      )
      .join("");
    $("palette-results").innerHTML = html || '<p style="font-size:12px;color:#64748b;">No matching documents.</p>';
  }

  $("btn-open-palette").addEventListener("click", openPalette);
  $("btn-close-palette").addEventListener("click", closePalette);
  $("palette-modal").addEventListener("click", (e) => {
    if (e.target === $("palette-modal")) closePalette();
  });
  $("palette-input").addEventListener("input", () => renderPaletteResults([]));
  $("palette-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const q = $("palette-input").value.trim();
    if (!q || !ws.documents.length) return;
    $("btn-palette-search").disabled = true;
    try {
      const hits = await apiJson("/api/documents/search", {
        method: "POST",
        headers: authHeaders({ "Content-Type": "application/json" }),
        body: JSON.stringify({ query: q, top_k: 6 }),
      });
      renderPaletteResults(Array.isArray(hits) ? hits : []);
    } catch (_) {
      renderPaletteResults([]);
    } finally {
      $("btn-palette-search").disabled = false;
    }
  });
  $("palette-results").addEventListener("click", (ev) => {
    const btn = ev.target.closest("[data-pal-doc]");
    if (btn) {
      selectDocument(btn.getAttribute("data-pal-doc"), Number(btn.getAttribute("data-pal-page") || 1));
      closePalette();
    }
  });
  document.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
      e.preventDefault();
      openPalette();
    } else if (e.key === "Escape") {
      closePalette();
      closeMobileSidebar();
    }
  });

  // Sign Out & Permanent Delete Account
  $("btn-signout").addEventListener("click", async () => {
    try {
      await apiJson("/api/auth/logout", { method: "POST", headers: authHeaders() });
    } catch (_) {}
    clearAllLocalData();
    window.location.replace("/");
  });
  $("btn-delete-acct-prompt").addEventListener("click", () => {
    $("btn-delete-acct-prompt").classList.add("hidden");
    $("delete-acct-confirm").classList.remove("hidden");
  });
  $("btn-delete-acct-cancel").addEventListener("click", () => {
    $("delete-acct-confirm").classList.add("hidden");
    $("btn-delete-acct-prompt").classList.remove("hidden");
  });
  $("btn-delete-acct-confirm").addEventListener("click", async () => {
    const btn = $("btn-delete-acct-confirm");
    btn.disabled = true;
    btn.textContent = "Deleting...";
    try {
      await apiJson("/api/auth/account", {
        method: "DELETE",
        headers: authHeaders(),
      });
      clearAllLocalData();
      window.location.replace("/");
    } catch (err) {
      showToast(err.message || "Could not delete account.");
      btn.disabled = false;
      btn.textContent = "Delete Forever";
    }
  });

  // =========================================================================
  // Phase 4 Handlers: Highlights, Export PDF, Multilingual, Voice, Folders, Compare, Share, Eval, Insights
  // =========================================================================
  async function loadCollections() {
    try {
      const res = await apiJson("/api/collections", { headers: authHeaders() }, 0, 15000);
      ws.collections = res.collections || [];
      renderFolders();
    } catch (_) {}
  }

  async function highlightPageCitation(page, query) {
    jumpToPage(page);
    if (query) {
      ws.pdfSearchQuery = query.split(/\s+/).slice(0, 5).join(" ");
      if ($("pdf-find-input")) $("pdf-find-input").value = ws.pdfSearchQuery;
      renderPdfTextPane();
    }
    const doc = selectedDoc();
    if (!doc || !query) return;
    try {
      const res = await apiJson(
        "/api/documents/" +
          encodeURIComponent(doc.id) +
          "/highlight?page=" +
          encodeURIComponent(page) +
          "&q=" +
          encodeURIComponent(query) +
          "&render=true",
        { headers: authHeaders() },
        0,
        20000
      );
      if ($("pdf-highlight-box")) {
        $("pdf-highlight-box").classList.remove("hidden");
        $("pdf-highlight-title").textContent =
          "Page " +
          res.page_number +
          " (" +
          (res.boxes ? res.boxes.length : 0) +
          " match box(es))";
        if (res.image_data_url && $("pdf-highlight-img")) {
          $("pdf-highlight-img").src = res.image_data_url;
          $("pdf-highlight-img").classList.remove("hidden");
        } else if ($("pdf-highlight-img")) {
          $("pdf-highlight-img").classList.add("hidden");
        }
      }
    } catch (_) {}
  }

  if ($("btn-close-highlight")) {
    $("btn-close-highlight").addEventListener("click", () => {
      if ($("pdf-highlight-box")) $("pdf-highlight-box").classList.add("hidden");
    });
  }

  async function downloadServerExport(format) {
    const doc = selectedDoc();
    if (!doc) return;
    try {
      const res = await fetchWithTimeout(
        "/api/documents/" + encodeURIComponent(doc.id) + "/export?format=" + encodeURIComponent(format),
        { headers: authHeaders() },
        30000
      );
      if (!res.ok) throw new Error("Export failed");
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = doc.filename.replace(/\.pdf$/i, "") + "_study_export." + format;
      a.click();
      URL.revokeObjectURL(url);
    } catch (err) {
      showToast(err.message || "Could not download export.");
    }
  }
  if ($("btn-export-pdf")) $("btn-export-pdf").addEventListener("click", () => downloadServerExport("pdf"));
  if ($("btn-export-summary-pdf")) {
    $("btn-export-summary-pdf").addEventListener("click", () => downloadServerExport("pdf"));
  }

  if ($("ai-lang-select")) {
    $("ai-lang-select").addEventListener("change", (e) => {
      ws.aiLang = e.target.value || "auto";
    });
  }

  // Voice Input (Browser Web Speech API STT)
  if ($("btn-voice-input")) {
    $("btn-voice-input").addEventListener("click", () => {
      const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
      if (!SR) {
        showToast("Voice dictation is not supported in this browser.");
        return;
      }
      const recog = new SR();
      recog.lang = ws.aiLang === "hi" ? "hi-IN" : ws.aiLang === "mr" ? "mr-IN" : "en-US";
      recog.interimResults = false;
      $("btn-voice-input").textContent = "Listening...";
      recog.onresult = (event) => {
        const transcript = event.results[0] && event.results[0][0] ? event.results[0][0].transcript : "";
        if (transcript && $("chat-input")) $("chat-input").value = transcript;
      };
      recog.onerror = () => showToast("Voice capture interrupted.");
      recog.onend = () => {
        $("btn-voice-input").textContent = "Mic";
      };
      recog.start();
    });
  }

  // Folders / Collections
  if ($("btn-new-folder")) {
    $("btn-new-folder").addEventListener("click", () => {
      if ($("new-folder-row")) $("new-folder-row").classList.toggle("hidden");
    });
  }
  if ($("btn-save-folder")) {
    $("btn-save-folder").addEventListener("click", async () => {
      const name = ($("new-folder-input") ? $("new-folder-input").value : "").trim();
      if (!name) return;
      try {
        await apiJson("/api/collections", {
          method: "POST",
          headers: authHeaders({ "Content-Type": "application/json" }),
          body: JSON.stringify({ name }),
        });
        $("new-folder-input").value = "";
        $("new-folder-row").classList.add("hidden");
        await loadCollections();
      } catch (err) {
        showToast(err.message || "Could not create folder.");
      }
    });
  }
  if ($("folder-strip")) {
    $("folder-strip").addEventListener("click", (ev) => {
      const pill = ev.target.closest("[data-folder-id]");
      if (!pill) return;
      ws.selectedCollectionId = pill.getAttribute("data-folder-id") || "all";
      renderSidebar();
    });
  }
  if ($("doc-folder-select")) {
    $("doc-folder-select").addEventListener("change", async (e) => {
      const doc = selectedDoc();
      if (!doc) return;
      const cid = e.target.value || null;
      try {
        const res = await apiJson("/api/documents/" + encodeURIComponent(doc.id) + "/collection", {
          method: "PATCH",
          headers: authHeaders({ "Content-Type": "application/json" }),
          body: JSON.stringify({ collection_id: cid }),
        });
        doc.collection_id = res.collection_id;
        doc.collection_name = res.collection_name || "";
        await loadCollections();
        renderSidebar();
      } catch (err) {
        showToast(err.message || "Could not update folder.");
      }
    });
  }

  // Document Insights & Mind-Map
  if ($("btn-gen-insights")) {
    $("btn-gen-insights").addEventListener("click", async () => {
      const doc = selectedDoc();
      if (!doc) return;
      ws.insightsLoading = true;
      renderInsightsPanel();
      try {
        ws.insights = await apiJson(
          "/api/documents/" + encodeURIComponent(doc.id) + "/insights",
          { method: "POST", headers: authHeaders() },
          0,
          45000
        );
      } catch (err) {
        showToast(err.message || "Could not extract insights.");
      } finally {
        ws.insightsLoading = false;
        renderInsightsPanel();
      }
    });
  }

  // Compare Two Documents Modal
  if ($("btn-open-compare")) {
    $("btn-open-compare").addEventListener("click", () => {
      if ((ws.documents || []).length < 2) {
        showToast("Upload at least 2 PDFs to compare them.");
        return;
      }
      const opts = ws.documents
        .map((d) => '<option value="' + escHtml(d.id) + '">' + escHtml(d.filename) + "</option>")
        .join("");
      $("compare-doc-a").innerHTML = opts;
      $("compare-doc-b").innerHTML = opts;
      $("compare-doc-b").selectedIndex = 1;
      $("compare-result").innerHTML = "";
      $("compare-modal").classList.remove("hidden");
    });
  }
  if ($("btn-close-compare")) {
    $("btn-close-compare").addEventListener("click", () => $("compare-modal").classList.add("hidden"));
  }
  if ($("btn-run-compare")) {
    $("btn-run-compare").addEventListener("click", async () => {
      const docA = $("compare-doc-a").value;
      const docB = $("compare-doc-b").value;
      if (!docA || !docB || docA === docB) {
        showToast("Choose two different documents.");
        return;
      }
      $("btn-run-compare").disabled = true;
      $("compare-result").innerHTML = '<p style="color:#94a3b8;">Comparing both documents...</p>';
      try {
        const res = await apiJson(
          "/api/documents/compare",
          {
            method: "POST",
            headers: authHeaders({ "Content-Type": "application/json" }),
            body: JSON.stringify({
              document_id_a: docA,
              document_id_b: docB,
              focus_query: ($("compare-focus-input").value || "").trim(),
              language: ws.aiLang,
            }),
          },
          0,
          45000
        );
        const badge = res.degraded
          ? '<div class="fallback-badge" title="' + escHtml(res.degraded_reason || "") + '">Answered by local fallback model</div>'
          : "";
        $("compare-result").innerHTML = badge + renderMarkdown(res.comparison_markdown || "");
        refreshBootstrap();
      } catch (err) {
        $("compare-result").innerHTML = '<p style="color:#fda4af;">' + escHtml(err.message || "Comparison failed.") + "</p>";
      } finally {
        $("btn-run-compare").disabled = false;
      }
    });
  }

  // Read-Only Share Link Modal
  if ($("btn-open-share")) {
    $("btn-open-share").addEventListener("click", () => {
      if ($("share-link-output")) $("share-link-output").classList.add("hidden");
      if ($("share-modal")) $("share-modal").classList.remove("hidden");
    });
  }
  if ($("btn-close-share")) {
    $("btn-close-share").addEventListener("click", () => $("share-modal").classList.add("hidden"));
  }
  if ($("btn-create-share")) {
    $("btn-create-share").addEventListener("click", async () => {
      const doc = selectedDoc();
      if (!doc) return;
      try {
        const res = await apiJson("/api/documents/" + encodeURIComponent(doc.id) + "/share", {
          method: "POST",
          headers: authHeaders({ "Content-Type": "application/json" }),
          body: JSON.stringify({
            include_summary: Boolean($("share-inc-summary").checked),
            include_chat: Boolean($("share-inc-chat").checked),
            summary_mode: ws.summaryMode,
          }),
        });
        ws.lastShareToken = res.token;
        const fullUrl = window.location.origin + res.share_url;
        $("share-url-text").textContent = fullUrl;
        $("share-link-output").classList.remove("hidden");
      } catch (err) {
        showToast(err.message || "Could not create share link.");
      }
    });
  }
  if ($("btn-copy-share")) {
    $("btn-copy-share").addEventListener("click", async () => {
      const txt = ($("share-url-text").textContent || "").trim();
      if (!txt) return;
      await navigator.clipboard.writeText(txt).catch(() => {});
      showToast("Share link copied.");
    });
  }
  if ($("btn-revoke-share")) {
    $("btn-revoke-share").addEventListener("click", async () => {
      const doc = selectedDoc();
      if (!doc || !ws.lastShareToken) return;
      try {
        await apiJson(
          "/api/documents/" + encodeURIComponent(doc.id) + "/share/" + encodeURIComponent(ws.lastShareToken),
          { method: "DELETE", headers: authHeaders() }
        );
        $("share-link-output").classList.add("hidden");
        showToast("Share link revoked.");
      } catch (err) {
        showToast(err.message || "Could not revoke link.");
      }
    });
  }

  // Eval Review Modal
  if ($("btn-open-eval")) {
    $("btn-open-eval").addEventListener("click", async () => {
      $("eval-modal").classList.remove("hidden");
      $("eval-modal-body").innerHTML = '<p style="color:#94a3b8;">Loading evaluation &amp; feedback metrics...</p>';
      try {
        const [fb, evData] = await Promise.all([
          apiJson("/api/eval/feedback", { headers: authHeaders() }, 0, 15000),
          apiJson("/api/eval", { headers: authHeaders() }, 0, 15000).catch(() => ({})),
        ]);
        const ratePct = Math.round(Number(fb.approval_rate || 0) * 100);
        const rowsHtml = (fb.items || []).length
          ? (fb.items || [])
              .map(
                (it) =>
                  '<div style="padding:10px;border-radius:8px;border:1px solid var(--border-subtle);margin-bottom:8px;background:rgba(255,255,255,0.03);">' +
                  '<div style="display:flex;justify-content:space-between;margin-bottom:4px;">' +
                  '<strong style="color:#fff;">' +
                  escHtml(it.filename || "PDF") +
                  "</strong>" +
                  '<span style="color:' +
                  (it.rating === "up" ? "#6ee7b7" : "#fda4af") +
                  ';font-weight:700;">' +
                  escHtml(it.rating.toUpperCase()) +
                  "</span></div>" +
                  '<p style="color:#cbd5e1;margin-bottom:4px;"><strong>Q:</strong> ' +
                  escHtml(it.question || "-") +
                  "</p>" +
                  '<p style="color:#94a3b8;"><strong>A:</strong> ' +
                  escHtml(it.answer_excerpt || "-") +
                  "</p>" +
                  (it.comment ? '<p style="color:#fde68a;margin-top:4px;">Note: ' + escHtml(it.comment) + "</p>" : "") +
                  "</div>"
              )
              .join("")
          : '<p style="color:#94a3b8;">No answer ratings recorded yet. Use Good / Fix buttons under AI answers.</p>';
        const ragSummary =
          evData && evData.retrieval
            ? '<p style="font-size:11.5px;color:#94a3b8;margin-bottom:12px;">Offline RAG Benchmark: Hit@3=' +
              escHtml(evData.retrieval.hit_at_3) +
              ", MRR=" +
              escHtml(evData.retrieval.mrr) +
              "</p>"
            : "";
        $("eval-modal-body").innerHTML =
          '<div style="display:grid;grid-template-columns:repeat(4,1fr);gap:8px;margin-bottom:12px;">' +
          '<div class="glossary-card"><strong>' + escHtml(fb.total) + '</strong><p style="font-size:11px;color:#94a3b8;">Rated</p></div>' +
          '<div class="glossary-card"><strong style="color:#6ee7b7;">' + escHtml(fb.thumbs_up) + '</strong><p style="font-size:11px;color:#94a3b8;">Thumbs Up</p></div>' +
          '<div class="glossary-card"><strong style="color:#fda4af;">' + escHtml(fb.thumbs_down) + '</strong><p style="font-size:11px;color:#94a3b8;">Thumbs Down</p></div>' +
          '<div class="glossary-card"><strong>' + escHtml(ratePct) + '%</strong><p style="font-size:11px;color:#94a3b8;">Approval</p></div>' +
          "</div>" +
          ragSummary +
          rowsHtml;
      } catch (err) {
        $("eval-modal-body").innerHTML = '<p style="color:#fda4af;">' + escHtml(err.message || "Could not load eval review.") + "</p>";
      }
    });
  }
  if ($("btn-close-eval")) {
    $("btn-close-eval").addEventListener("click", () => $("eval-modal").classList.add("hidden"));
  }
})();
