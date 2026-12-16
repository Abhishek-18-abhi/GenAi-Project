(function () {
  "use strict";

  const BOOT = window.DOCUMIND_BOOT || {};
  const AUTH_TOKEN_KEY = "documind_auth_token";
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

  function readFreshToken() {
    try {
      const tok = window.localStorage.getItem(AUTH_TOKEN_KEY);
      if (!tok) return null;
      const parts = tok.split(".");
      if (parts.length !== 2 && parts.length !== 3) return null;
      const payloadSeg = parts.length === 2 ? parts[0] : parts[1];
      const padded = payloadSeg.replace(/-/g, "+").replace(/_/g, "/");
      const jsonStr = atob(padded + "=".repeat((4 - (padded.length % 4)) % 4));
      const payload = JSON.parse(jsonStr);
      const exp = Number(payload && payload.exp ? payload.exp : 0);
      if (exp > Math.floor(Date.now() / 1000) + 60) {
        return tok;
      }
    } catch (_) {
      return null;
    }
    return null;
  }

  function clearAllLocalData() {
    try {
      window.localStorage.removeItem(AUTH_TOKEN_KEY);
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
  }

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
    try {
      return await fetch(url, { ...init, signal: controller.signal });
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
    const token = readFreshToken();
    if (token) {
      window.location.replace("/");
      return;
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
        const data = await apiJson(url, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ email, password }),
        });
        window.localStorage.setItem(AUTH_TOKEN_KEY, data.access_token);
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
          const res = await apiJson("/api/auth/register/verify", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              challenge_id: state.challengeId,
              email_code: emailCode,
              phone_code: phoneCode,
            }),
          });
          window.localStorage.setItem(AUTH_TOKEN_KEY, res.access_token);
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
          window.localStorage.setItem(AUTH_TOKEN_KEY, res.access_token);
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

  // ==========================================================
  // PAGE 2: LANDING MARKETPLACE OR AUTHENTICATED WORKSPACE
  // ==========================================================
  const token = readFreshToken();
  if (!token) {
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
    token,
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
  };

  function authHeaders(extra = {}) {
    return { Authorization: "Bearer " + ws.token, ...extra };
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

  function renderSidebar() {
    const docs = ws.documents;
    $("doc-count-label").textContent = "Your PDFs (" + docs.length + ")";
    const listEl = $("doc-list");
    if (!docs.length) {
      listEl.innerHTML =
        '<div style="padding:20px 10px; text-align:center; font-size:12px; color:#64748b;">No PDFs uploaded yet. Upload a document to summarize and ask questions.</div>';
    } else {
      listEl.innerHTML = docs
        .map((d) => {
          const active = d.id === ws.selectedDocId ? " active" : "";
          const pg = d.page_count === 1 ? "page" : "pages";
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
      bodyEl.innerHTML = renderMarkdown(activeText);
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
                  '<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:4px;">' +
                  '<button type="button" class="cite-pill" data-jump-page="' +
                  escHtml(s.page_number) +
                  '">' +
                  escHtml(s.filename) +
                  " &bull; Page " +
                  escHtml(s.page_number) +
                  "</button>" +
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
        const actionRow = msg.content
          ? '<div class="msg-actions"><button type="button" class="msg-action-btn" data-copy-msg="' +
            escHtml(msg.id) +
            '">Copy Answer</button></div>'
          : "";
        return '<div class="msg-ai">' + contentHtml + sourcesHtml + actionRow + "</div>";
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
    bodyEl.innerHTML =
      '<div style="max-width:560px;margin:10px auto;">' +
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
    ws.quizMastered = {};
    ws.quizFlipped = false;
    ws.quizIdx = 0;
    renderSidebar();
    renderTopAndVisibility();
    renderSummaryPanel();
    renderQuizPanel();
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
    ["summarize", "chat", "quiz"].forEach((t) => {
      $("panel-" + t).classList.toggle("hidden", t !== tab);
    });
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
      jumpToPage(Number(jumpBtn.getAttribute("data-jump-page") || 1));
      return;
    }
    const modeBtn = ev.target.closest("[data-summary-mode]");
    if (modeBtn) {
      ws.summaryMode = modeBtn.getAttribute("data-summary-mode");
      ws.summaryError = "";
      renderSummaryPanel();
    }
  });

  // Upload PDF(s) with persistent status/error feedback
  function setUploadStatus(mode, text) {
    const box = $("upload-status");
    if (!box) return;
    if (!mode || !text) {
      box.innerHTML = "";
      box.className = "upload-status hidden";
      return;
    }
    box.className = "upload-status " + (mode === "err" ? "err" : "busy");
    box.innerHTML =
      "<span>" +
      escHtml(text) +
      "</span>" +
      (mode === "err"
        ? '<button type="button" id="btn-dismiss-upload-err" style="font-weight:700;padding:0 4px;">&times;</button>'
        : "");
    const dismiss = $("btn-dismiss-upload-err");
    if (dismiss) dismiss.addEventListener("click", () => setUploadStatus(null, null));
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

        setUploadStatus("busy", "Uploading & indexing " + file.name + "...");
        const form = new FormData();
        form.append("file", file);
        try {
          const doc = await apiJson(
            "/api/documents/upload",
            { method: "POST", headers: authHeaders(), body: form },
            0,
            120000
          );
          ws.documents.unshift(doc);
          selectDocument(doc.id, 1);
          uploadedCount += 1;
          setUploadStatus(null, null);
          showToast("Indexed " + doc.filename + " (" + doc.page_count + "p)");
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
          body: JSON.stringify({ mode: ws.summaryMode, force_refresh: hasExisting }),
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
          body: JSON.stringify({ question: q, scope: ws.chatScope, top_k: 5 }),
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
              } else if (currentEvent === "token") {
                aiMsg.content += payload.text || "";
              } else if (currentEvent === "done" && payload.answer) {
                aiMsg.content = payload.answer;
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

  // Copy Answer in Chat
  $("chat-messages").addEventListener("click", async (ev) => {
    const copyBtn = ev.target.closest("[data-copy-msg]");
    if (!copyBtn) return;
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
  $("btn-signout").addEventListener("click", () => {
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
})();
