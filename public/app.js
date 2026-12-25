"use strict";
const $ = (id) => document.getElementById(id),
  main = $("main"),
  nav = $("nav"),
  account = $("account");
const esc = (v) =>
  String(v ?? "").replace(
    /[&<>"']/g,
    (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[
        c
      ],
  );
let viewVersion = 0;
let closeHistoryDrawer = null;
let currentTitle = "Workspace";
const themePreference = window.matchMedia("(prefers-color-scheme: dark)");
function applyTheme() {
  const saved = localStorage.getItem("documind-theme") || "system";
  const dark = saved === "system" ? themePreference.matches : saved === "dark";
  document.documentElement.dataset.theme = dark ? "dark" : "light";
  for (const choice of document.querySelectorAll("#appearance input")) {
    choice.checked = choice.value === saved;
  }
}
function setTheme(value) {
  if (value === "system") localStorage.removeItem("documind-theme");
  else localStorage.setItem("documind-theme", value);
  applyTheme();
}
themePreference.addEventListener("change", applyTheme);
applyTheme();
const accountButton = $("accountButton"), accountMenu = $("accountMenu");
function closeAccountMenu() {
  accountMenu.hidden = true;
  accountButton.setAttribute("aria-expanded", "false");
}
accountButton.onclick = () => {
  if (!accountMenu.hidden) return closeAccountMenu();
  closeMenu();
  closeHistoryDrawer?.();
  accountMenu.hidden = false;
  accountButton.setAttribute("aria-expanded", "true");
  $("accountProfile").focus();
};
function dismissOutside(event) {
  if (!accountMenu.hidden && !$("accountControls").contains(event.target)) closeAccountMenu();
}
document.addEventListener("pointerdown", dismissOutside);
document.addEventListener("focusin", dismissOutside);
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && !accountMenu.hidden) {
    closeAccountMenu();
    accountButton.focus();
  }
});
for (const [id, action] of [["accountProfile", profile], ["accountSettings", settings], ["accountSignOut", signOut]]) {
  click(id, () => {
    closeAccountMenu();
    accountButton.focus();
    return action();
  });
}
const menuDialog = $("menuDialog"), menuButton = $("menuButton");
function closeMenu() {
  if (menuDialog.open) {
    menuDialog.close();
    menuButton.setAttribute("aria-expanded", "false");
    document.body.classList.remove("drawer-open");
    if (!menuButton.hidden && menuButton.getClientRects().length) menuButton.focus();
  }
}
menuButton.onclick = () => {
  closeAccountMenu();
  closeHistoryDrawer?.();
  menuDialog.showModal();
  menuButton.setAttribute("aria-expanded", "true");
  document.body.classList.add("drawer-open");
};
$("closeMenu").onclick = closeMenu;
menuDialog.addEventListener("close", () => {
  if (menuDialog.open) return;
  menuButton.setAttribute("aria-expanded", "false");
  document.body.classList.remove("drawer-open");
  if (!menuButton.hidden && menuButton.getClientRects().length) menuButton.focus();
});
menuDialog.addEventListener("keydown", e => {
  if (e.key !== "Tab") return;
  const targets = [...menuDialog.querySelectorAll("button:not(:disabled)")];
  if (e.shiftKey && document.activeElement === targets[0]) {
    e.preventDefault(); targets.at(-1).focus();
  } else if (!e.shiftKey && document.activeElement === targets.at(-1)) {
    e.preventDefault(); targets[0].focus();
  }
});
menuDialog.addEventListener("click", e => {
  if (e.target === menuDialog) closeMenu();
});
window.addEventListener("popstate", () => { closeAccountMenu(); closeMenu(); closeHistoryDrawer?.(); });
window.matchMedia("(min-width: 1024px)").addEventListener("change", e => {
  if (e.matches) closeMenu();
});
let recentPage = null;
let libraryMetadata;
let libraryVersion = 0;
let me,
  tokens = JSON.parse(sessionStorage.getItem("session") || "null"),
  timer,
  docs = [],
  refreshing;
function notify(msg) {
  clearTimeout(timer);
  $("notice").textContent = msg;
  $("notice").hidden = false;
  timer = setTimeout(() => ($("notice").hidden = true), 5500);
}
function limitPrompt(error) {
  if (
    error.status !== 402 &&
    !(
      error.status === 429 &&
      /daily summary|monthly question/i.test(error.message)
    )
  )
    return;
  notify(error.message);
  const link = document.createElement("button");
  link.textContent = "View limits & upgrade options";
  link.onclick = () => {
    $("notice").hidden = true;
    run(billing);
  };
  $("notice").append(link);
  return true;
}
function invalidateLibrary() {
  libraryMetadata = null;
  libraryVersion++;
}
function save(pair) {
  invalidateLibrary();
  tokens = pair;
  if (pair) sessionStorage.setItem("session", JSON.stringify(pair));
  else sessionStorage.removeItem("session");
}
function reset() {
  closeMenu();
  closeHistoryDrawer?.();
  menuButton.hidden = true;
  $("pageTitle").textContent = "Workspace";
  $("drawerNav").replaceChildren();
  recentPage = null;
  save(null);
  me = null;
  docs = [];
  nav.replaceChildren();
  auth(false);
}
async function api(
  path,
  method = "GET",
  body = null,
  stream = false,
  retry = true,
  extra = {},
) {
  const headers = { "X-Documind-Client": "browser", ...extra };
  if (tokens?.session_id) headers["X-Session-ID"] = tokens.session_id;
  if (tokens) headers.Authorization = "Bearer " + tokens.access_token;
  if (body && !(body instanceof FormData) && !(body instanceof Blob)) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(body);
  }
  const res = await fetch("/api/v1/" + path, {
    method,
    headers,
    body,
    cache: "no-store",
  });
  if (res.status === 401 && retry && tokens) {
    refreshing ??= api(
      "auth/refresh",
      "POST",
      tokens.refresh_token ? { refresh_token: tokens.refresh_token } : null,
      false,
      false,
    )
      .then(save)
      .finally(() => (refreshing = null));
    try {
      await refreshing;
    } catch {
      reset();
      throw Error("Session expired. Sign in again.");
    }
    return api(
      path,
      method,
      typeof body === "string" ? JSON.parse(body) : body,
      stream,
      false,
      extra,
    );
  }
  if (method === "GET" && retry && [502, 503, 504].includes(res.status)) {
    await new Promise((resolve) => setTimeout(resolve, 250));
    if (headers.Authorization !== (tokens ? "Bearer " + tokens.access_token : undefined))
      throw Error("Session changed. Please reload.");
    return api(path, method, null, stream, false, extra);
  }
  if (!res.ok) {
    const note = await res.json().catch(() => ({}));
    throw Object.assign(
      Error(
        note.detail ||
          (res.status === 413
            ? "This file is too large for a single request."
            : "Request failed. Please try again."),
      ),
      { status: res.status },
    );
  }
  if (method !== "GET" && (path === "documents" || path.startsWith("documents/"))) {
    invalidateLibrary();
  }
  return stream ? res : res.json();
}
const indexing = (d) => d.status === "pending" || d.status === "processing";
async function libraryDocuments() {
  if (libraryMetadata && libraryMetadata.expires > Date.now()) {
    return libraryMetadata.files;
  }
  const version = libraryVersion;
  const files = await api("documents");
  if (version === libraryVersion && tokens && !files.some(indexing)) {
    libraryMetadata = { files, expires: Date.now() + 10000 };
  }
  return files;
}
async function run(fn, button) {
  if (button) button.disabled = true;
  try {
    await fn();
  } catch (e) {
    if (!limitPrompt(e)) notify(e.message);
  } finally {
    if (button) button.disabled = false;
  }
}
function click(id, fn) {
  $(id).onclick = (e) => run(fn, e.currentTarget);
}
function form(id, fn) {
  $(id).onsubmit = (e) => {
    e.preventDefault();
    run(fn, e.currentTarget.querySelector("button[type=submit]"));
  };
}
function passwordField(isNew, label = "Password") {
  return `<label for="pass">${label}</label>
    <div class="password-field">
      <input type="password" id="pass" minlength="8" maxlength="128" autocomplete="${isNew ? "new" : "current"}-password" placeholder="At least 8 characters" required>
      <button type="button" id="togglePassword" class="plain" aria-controls="pass" aria-label="Show password">Show</button>
    </div>`;
}
function bindPasswordToggle() {
  const input = $("pass");
  const button = $("togglePassword");
  button.onclick = () => {
    const reveal = input.type === "password";
    input.type = reveal ? "text" : "password";
    button.textContent = reveal ? "Hide" : "Show";
    button.setAttribute("aria-label", button.textContent + " password");
  };
}
function auth(signup) {
  closeAccountMenu();
  $("accountControls").hidden = true;
  account.hidden = false;
  for (const id of ["accountName", "accountFullName", "accountInitial", "accountRole", "accountEmail"]) {
    $(id).textContent = "";
  }
  menuButton.hidden = true;
  viewVersion++;
  main.innerHTML = `<div class="login"><section class="intro"><span class="eyebrow">Your PDF workspace</span>
 <h1>Ask a question.<br><em>Find the page.</em></h1><p>Read across documents, trace answers to their sources and keep the key points close.</p>
 <svg viewBox="0 0 430 197" aria-hidden="true"><g transform="translate(60 30) rotate(-9 94 80)"><rect width="180" height="210" rx="10" fill="#86bb9b"/><rect x="14" y="10" width="180" height="210" rx="10" fill="#f7f7e7"/><path stroke="#bdd7c4" stroke-width="6" d="M37 43h80M37 72h130M37 88h118M37 104h120M37 120h125M37 136h87"/><path stroke="#b9e778" stroke-width="11" d="M37 88h105"/></g><rect x="177" y="65" width="235" height="99" rx="15" fill="#e9f5e7"/><text x="198" y="96" font-size="13" font-weight="700" fill="#235547">SOURCE · PAGE 12</text><path stroke="#739d8e" stroke-width="5" d="M199 116h173M199 131h124"/><path d="M326 12q0 27 25 27-25 0-25 27 0-27-25-27 25 0 25-27" fill="#caed95"/></svg></section>
 <form id="login"><h2>${signup ? "Create your account" : "Welcome back"}</h2><p class="sub">${signup ? "Create a free account to start your PDF library." : "Sign in to your document library."}</p>
 ${signup ? '<label for="name">Full name</label><input id="name" autocomplete="name" maxlength="80" required>' : ""}
 <label for="email">Email address</label><input type="email" autocomplete="email" id="email" placeholder="you@example.com" required>
 ${passwordField(signup)}
 ${signup ? "" : '<button type="button" id="forgot" class="plain">Forgot password?</button>'}
 <button type="submit" class="primary">${signup ? "Create account" : "Sign in"} &nbsp; →</button>
 <button type="button" id="switch" class="plain">${signup ? "Already registered? Sign in" : "New here? Create account"}</button><button type="button" id="verify-link" class="plain">Verify an existing email</button></form></div>`;
  googleButton($("login"),false);
  bindPasswordToggle();
  if (!signup) click("forgot", () => forgotPassword($("email").value.trim()));
  click("switch", () => auth(!signup));
  click("verify-link", () => {
    if (!$("email").reportValidity()) return;
    return verify($("email").value.trim());
  });
  form("login", async () => {
    const data = { email: $("email").value.trim(), password: $("pass").value };
    if (signup) data.name = $("name").value.trim();
    try {
      const result = await api(
        "auth/" + (signup ? "signup" : "login"),
        "POST",
        data,
      );
      if (result.verification_required) return verify(data.email);
      save(result);
    } catch (error) {
      if (error.status === 403) return verify(data.email);
      throw error;
    }
    await start();
  });
}
function forgotPassword(email) {
  const box = $("login");
  const back = () => {
    auth(false);
    $("email").value = email;
    $("email").focus();
  };
  box.innerHTML = `<h2>Reset your password</h2>
    <p class="sub">Enter your email address to request a reset code.</p>
    <label for="email">Email address</label><input type="email" id="email" autocomplete="email" required>
    <button type="submit" class="primary">Send reset code</button>
    <button type="button" class="plain" id="back">Back to sign in</button>`;
  $("email").value = email;
  $("email").focus();
  click("back", () => {
    email = $("email").value.trim();
    back();
  });
  const send = () => api("auth/forgot-password", "POST", { email });
  form("login", async () => {
    email = $("email").value.trim();
    await send();
    if (!box.isConnected) return;
    box.innerHTML = `<h2>Choose a new password</h2>
      <p id="resetStatus" role="status"></p>
      <label for="otp">Reset code</label><input id="otp" inputmode="numeric" autocomplete="one-time-code" minlength="4" maxlength="12" required>
      ${passwordField(true, "New password")}
      <button type="submit" class="primary">Reset password</button>
      <button type="button" id="again">Resend code</button>
      <button type="button" id="changeEmail" class="plain">Change email</button>
      <button type="button" class="plain" id="back">Back to sign in</button>`;
    const status = $("resetStatus");
    const message = "If an account can be reset for this email, we’ll send a code. Check your inbox and spam folder.";
    status.textContent = message;
    $("otp").focus();
    bindPasswordToggle();
    click("back", back);
    click("changeEmail", () => forgotPassword(email));
    click("again", async () => {
      await send();
      if (!status.isConnected) return;
      status.textContent = "Code requested again. " + message;
      $("otp").value = "";
      $("otp").focus();
    });
    form("login", async () => {
      const result = await api("auth/reset-password", "POST", {
        email,
        otp: $("otp").value.trim(),
        password: $("pass").value,
      });
      if (result.ok !== true) throw Error("Could not reset your password. Please try again.");
      if (!status.isConnected) return;
      back();
      $("pass").focus();
      notify("Password reset. Sign in with your new password.");
    });
  });
}
async function verify(email) {
  const box = $("login");
  box.innerHTML =
    '<h2>Verify your email</h2><p id="recipient"></p><label for="otp">Verification code</label><input required id="otp" inputmode="numeric" autocomplete="one-time-code" minlength="4" maxlength="12"><button type="submit" class="primary">Verify email</button><button type="button" id="again">Resend code</button><button type="button" id="back" class="plain">Back to sign in</button>';
  const send = async () => {
    const status = $("recipient");
    status.textContent = "Requesting your code…";
    try {
      await api("auth/send-code", "POST", { email });
      status.textContent =
        "Enter the code sent to " + email + ". Check your spam folder too.";
    } catch (e) {
      status.textContent = e.message;
    }
  };
  click("again", send);
  click("back", () => auth(false));
  form("login", async () => {
    await api("auth/verify-email", "POST", {
      email,
      otp: $("otp").value.trim(),
    });
    auth(false);
    $("email").value = email;
    notify("Email verified. Sign in with your password.");
  });
  await send();
}
async function googleButton(container, erase) {
  try {
    const config = await api("auth/google");
    if (!config.enabled || !container.isConnected) return;
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = erase ? "Verify with Google instead" : "Continue with Google";
    button.onclick = () => run(async () => {
      const {state, url} = await api("auth/google/start", "POST");
      sessionStorage.setItem("dm_google", JSON.stringify({state, erase}));
      location.assign(url);
    }, button);
    container.append(button);
  } catch { /* Keep email login available. */ }
}

async function boot() {
  const query = new URLSearchParams(location.search);
  if (!query.has("dm_state") && !query.has("neon_auth_session_verifier")) return start();
  history.replaceState(null, "", location.pathname);
  const pending = JSON.parse(sessionStorage.getItem("dm_google") || "null");
  sessionStorage.removeItem("dm_google");
  const proof = {state:query.get("dm_state"),verifier:query.get("neon_auth_session_verifier")};
  if (!pending || !proof.verifier || pending.state !== proof.state) {
    await start();
    return notify("Google sign-in expired or cancelled. Please try again.");
  }
  if (pending.erase) {
    await start();
    if (me && tokens) profile(proof);
    return;
  }
  try {
    save(await api("auth/google/finish", "POST", proof, false, false));
  } catch (e) {
    auth(false);
    return notify(e.message);
  }
  await start();
}

async function start() {
  if (!tokens) return auth(false);
  me = await api("auth/me");
  const name = me.name?.trim() || me.email;
  $("accountName").textContent = $("accountFullName").textContent = name;
  $("accountInitial").textContent = Array.from(name)[0].toUpperCase();
  $("accountEmail").textContent = me.email;
  $("accountRole").textContent = me.role;
  account.hidden = true;
  $("accountControls").hidden = false;
  menuButton.hidden = false;
  const links = {
    Library: library,
    Chat: chat,
    Summaries: summaries,
    Tools: tools,
    Workspaces: spaces,
    "Plan & usage": billing,
  };
  if (me.role === "admin") links.Admin = admin;
  nav.replaceChildren();
  $("drawerNav").replaceChildren();
  for (const [title, fn] of Object.entries(links)) {
    for (const container of [nav, $("drawerNav")]) {
      const b = document.createElement("button");
      b.type = "button";
      b.textContent = title;
      b.onclick = () => {
        closeMenu();
        closeHistoryDrawer?.();
        run(() => fn(), b);
      };
      container.append(b);
    }
  }
  await library();
}
function show(title, html) {
  closeAccountMenu();
  closeMenu();
  closeHistoryDrawer?.();
  currentTitle = title === "Plan" ? "Plan & usage" : title;
  $("pageTitle").textContent = currentTitle;
  recentPage = null;
  viewVersion++;
  for (const b of [...nav.children, ...$("drawerNav").children]) {
    const active = b.textContent === currentTitle;
    b.classList.toggle("active", active);
    if (active) b.setAttribute("aria-current", "page");
    else b.removeAttribute("aria-current");
  }
  main.innerHTML = html;
  scrollTo(0, 0);
}
function stats(items) {
  return (
    '<div class="stats">' +
    items
      .map(
        ([k, v]) =>
          `<div class="stat"><small>${esc(k)}</small><b>${esc(v)}</b></div>`,
      )
      .join("") +
    "</div>"
  );
}
async function library(query = "", visible = 20) {
  show(
    "Library",
    `<div class="row"><h1>Document library</h1><button id="add" class="primary">＋ Upload PDF</button></div>
 <div id="library-stats"></div>
 <input id="search" type="search" placeholder="Search your library" aria-label="Search your library">
 <div id="library-status" aria-live="polite">Loading documents…</div>
 <div id="list" aria-busy="true"><div class="item" aria-hidden="true"><progress></progress></div></div>`,
  );
  click("add", upload);
  const active = viewVersion;
  const search = $("search");
  const status = $("library-status");
  const list = $("list");
  search.value = query;
  const drawUsage = (u) => {
    $("library-stats").innerHTML = stats([
      ["PDFs this month", u.documents_processed + " / " + u.monthly_documents],
      ["Pages", u.pages_processed],
      ["Questions", u.questions_asked],
    ]);
  };
  const reload = () => {
    if (active === viewVersion) return library(search.value, visible);
  };
  let files;
  try {
    const [{ usage }, documents] = await Promise.all([api("usage"), libraryDocuments()]);
    if (active !== viewVersion) return;
    drawUsage(usage);
    files = documents;
  } catch {
    if (active !== viewVersion) return;
    list.replaceChildren();
    status.innerHTML =
      '<p role="alert">Could not load your library.</p><button id="retry-library">Retry loading library</button>';
    click("retry-library", reload);
    return;
  } finally {
    list.removeAttribute("aria-busy");
  }
  status.textContent = "";
  function draw() {
    const matches = files.filter((d) =>
      d.filename.toLowerCase().includes(search.value.toLowerCase()),
    );
    const items = matches.slice(0, visible);
    list.innerHTML =
      items
        .map((d) => {
          const progress = d.managed && indexing(d)
            ? `<div><progress aria-label="Pages indexed" value="${d.processed}" max="${d.page_count}"></progress> ${d.processed} / ${d.page_count} pages ${d.attempts > 1 ? "· retry " + (d.attempts - 1) : ""}</div>`
            : "";
          const action = d.status === "ready"
            ? `<button class="primary" id="c${d.id}">Chat</button><button id="s${d.id}">Summarize</button>`
            : d.managed
              ? `<button id="j${d.id}">${d.status === "failed" ? "Retry" : "Cancel"}</button>`
              : "";
          return `<div class="item row">
            <div class="name"><strong>${esc(d.filename)}</strong><br>
              <small>${d.page_count} pages · ${esc(d.created_at.slice(0, 10))} &nbsp;</small>
              <span class="badge ${d.status === "failed" ? "failed" : ""}">${esc(d.status)}</span>
              ${progress}${d.error ? "<p>" + esc(d.error) + "</p>" : ""}
            </div>
            <div class="actions">${action}<button id="r${d.id}">Rename</button><button class="danger" id="d${d.id}">Delete</button></div>
          </div>`;
        })
        .join("") ||
      '<div class="empty"><h3>' +
        (files.length ? "No matching documents" : "Your library is ready") +
        "</h3><p>" +
        (files.length
          ? "Try a different filename."
          : "Add a PDF to start asking questions.") +
        "</p></div>";
    if (matches.length > visible) {
      list.insertAdjacentHTML("beforeend", '<button id="more-documents">Show more documents</button>');
      click("more-documents", () => {
        visible += 20;
        draw();
        const firstNew = list.children[visible - 20];
        firstNew?.querySelector("button")?.focus();
      });
    }
    for (const d of items) {
      if (d.status === "ready") {
        click("c" + d.id, () => chat(d.id));
        click("s" + d.id, () => summaries(d.id));
      }
      if ($("j" + d.id))
        click("j" + d.id, async () => {
          await api(
            "documents/" + d.id + (d.status === "failed" ? "/retry" : "/cancel"),
            "POST",
          );
          await reload();
        });
      click("r" + d.id, async () => {
        const filename = prompt("Filename", d.filename)?.trim();
        if (filename) {
          await api("documents/" + d.id, "PATCH", { filename });
          await reload();
        }
      });
      click("d" + d.id, async () => {
        if (confirm("Permanently delete " + d.filename + " and its document chats?")) {
          await api("documents/" + d.id, "DELETE");
          await reload();
        }
      });
    }
  }
  search.oninput = () => {
    visible = 20;
    draw();
  };
  draw();
  const pending = () => files.some((d) => d.managed && indexing(d));
  async function poll() {
    if (active !== viewVersion) return;
    status.textContent = "";
    try {
      const stalled = files.find((d) => d.stalled);
      if (stalled) {
        await api("documents/" + stalled.id + "/resume", "POST").catch(() => {});
        if (active !== viewVersion) return;
      }
      const next = await libraryDocuments();
      if (active !== viewVersion) return;
      files = next;
      draw();
      if (pending()) {
        setTimeout(poll, 3000);
      } else {
        const { usage } = await api("usage");
        if (active === viewVersion) drawUsage(usage);
      }
    } catch {
      if (active !== viewVersion) return;
      status.innerHTML =
        '<p role="alert">Could not refresh indexing status.</p><button id="retry-status">Retry status refresh</button>';
      click("retry-status", poll);
    }
  }
  if (pending()) setTimeout(poll, 1500);
}
async function upload() {
  const view = ++viewVersion;
  const { usage: u } = await api("usage");
  if (view !== viewVersion) return;
  show(
    "Library",
    `<h1>Upload a PDF</h1><form class="panel" id="fileform"><p>${esc(u.name)} plan · up to ${u.max_pages} pages · ${u.max_mb} MB per upload</p><input type="file" id="upload" accept="application/pdf" required><label for="upload">Choose an unlocked PDF. English scans are read with OCR.</label><p class="sub">Files and text are stored in Neon. AI runs in the Vercel function. The first question may take longer while the model loads. Check answers against the original PDF.</p><button type="submit" class="primary">Add to library</button><p role="status" id="progress"></p></form>`,
  );
  form("fileform", async () => {
    const file = $("upload").files[0];
    if (!file.size) throw Error("Choose a non-empty PDF.");
    if (file.size > u.max_mb * 1048576)
      throw Object.assign(Error("PDF exceeds this plan’s upload limit."), {
        status: 402,
      });
    const data = new FormData();
    data.append("file", file);
    $("progress").textContent = "Uploading PDF…";
    try {
      if (file.size <= 4 * 1048576) {
        await api("documents", "POST", data);
      } else {
        const hash = await crypto.subtle.digest(
          "SHA-256",
          await file.arrayBuffer(),
        );
        const checksum = Array.from(new Uint8Array(hash), (b) =>
          b.toString(16).padStart(2, "0"),
        ).join("");
        const job = await api("documents/uploads", "POST", {
          name: file.name,
          size: file.size,
          checksum,
        });
        const path = "documents/uploads/" + job.id;
        try {
          for (let i = 0; i < file.size; i += job.part_size) {
            const part = await api(
              path + "/" + i,
              "POST",
              file.slice(i, i + job.part_size),
              false,
              true,
              { "X-Upload-Ticket": job.ticket },
            );
            if ($("progress"))
              $("progress").textContent =
                "Uploaded " +
                Math.round((part.received * 100) / file.size) +
                "%";
          }
          await api(path, "POST");
        } catch (e) {
          await api(path, "DELETE").catch(() => {});
          throw e;
        }
      }
      await library();
      notify("PDF queued for indexing.");
    } finally {
      if ($("progress")) $("progress").textContent = "";
    }
  });
}
function options(items, id) {
  return items
    .map(
      ([value, text]) =>
        `<option value="${esc(value)}" ${value === id ? "selected" : ""}>${esc(text)}</option>`,
    )
    .join("");
}
async function sources(view, title) {
  const files = await libraryDocuments();
  if (view !== viewVersion) return false;
  docs = files.filter((d) => d.status === "ready");
  if (!docs.length) {
    show(
      title,
      '<div class="empty"><h2>Add a document first</h2><button class="primary" id="go">Upload PDF</button></div>',
    );
    click("go", upload);
    return false;
  }
  return true;
}
function exports(text, name = "") {
  $("exports").innerHTML =
    '<button id="md">Markdown ↓</button><button id="pdf">Print / Save PDF</button>';
  const slug = String(name || "")
    .replace(/\.pdf$/i, "")
    .replace(/[^a-zA-Z0-9_-]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 48);
  click("md", () => {
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([text], { type: "text/markdown" }));
    a.download = slug ? `DocuMind-${slug}.md` : "DocuMind.md";
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  });
  click("pdf", () => {
    const collapsed = document.querySelectorAll("#turns article details:not([open])");
    collapsed.forEach((item) => (item.open = true));
    window.addEventListener("afterprint", () => {
      collapsed.forEach((item) => (item.open = false));
    }, { once: true });
    print();
  });
}
function openCitation(ref) {
  const view = viewVersion;
  const dialog = document.createElement("dialog");
  dialog.className = "reader";
  dialog.setAttribute("aria-labelledby", "source-title");
  dialog.innerHTML =
    '<div class="reader-bar"><strong id="source-title"></strong><button id="dismiss" aria-label="Close PDF viewer">Close ×</button></div><div class="reader-body"><div role="status" id="page-state"></div><img id="page-image" hidden alt=""></div><div class="reader-bar reader-controls"><button id="prev" aria-label="Previous page">←</button><span id="page-number"></span><button id="next" aria-label="Next page">→</button><button id="cited">Cited page</button><button id="zoom" aria-pressed="false">Zoom</button><button id="save-page">Save PDF page</button></div><details><summary>Quoted passage</summary><span></span></details>';
  document.body.append(dialog);
  dialog.querySelector("details span").textContent = ref.snippet;
  $("source-title").textContent = ref.document;
  const image = $("page-image"),
    state = $("page-state");
  let page = ref.page,
    count = page,
    url = "";
  function path(n, type, highlight = true) {
    const params = new URLSearchParams({ format: type });
    if (highlight && n === ref.page) {
      params.set("chunk_id", ref.chunk_id);
      params.set("offset", ref.offset);
      params.set("length", Array.from(ref.snippet).length);
    }
    return "documents/" + ref.document_id + "/pages/" + n + "?" + params;
  }
  function buttons(busy) {
    $("prev").disabled = busy || page <= 1;
    $("next").disabled = busy || page >= count;
    $("cited").disabled = busy || page === ref.page;
    $("save-page").disabled = busy || image.hidden;
    $("zoom").disabled = busy || image.hidden;
  }
  async function load(n) {
    buttons(true);
    state.textContent = "Opening page " + n + "…";
    // A slow scan can display the authorized page before OCR finishes.
    let settled = false;
    const preview = n === ref.page && setTimeout(async () => {
      if (settled || !dialog.open || view !== viewVersion) return;
      try {
        const response = await api(path(n, "image", false), "GET", null, true, false);
        const blob = await response.blob();
        if (settled || !dialog.open || view !== viewVersion) return;
        if (url) URL.revokeObjectURL(url);
        image.src = url = URL.createObjectURL(blob);
        image.alt = ref.document + ", page " + n;
        image.hidden = false;
        page = n;
        count = Number(response.headers.get("X-Page-Count"));
        $("page-number").textContent = page + " / " + count;
        state.textContent = "Locating the highlighted passage\u2026";
      } catch { /* Primary request reports any error. */ }
    }, 450);
    try {
      // Keep only the last rendered citation in this view, never in persistent storage.
      const reuse = n === ref.page && recentPage?.ref === ref &&
        recentPage.view === view && performance.now() < recentPage.expires;
      const response = reuse ? recentPage : await api(path(n, "image"), "GET", null, true);
      const blob = reuse ? response.image : await response.blob();
      if (!dialog.open || view !== viewVersion) return;
      if (!reuse && n === ref.page && blob.size <= 4 * 1024 * 1024 &&
          response.headers.get("X-Highlighted") === "1") {
        recentPage = { ref, view, image: blob, headers: response.headers, expires: performance.now() + 60000 };
        setTimeout(() => {
          if (recentPage && performance.now() >= recentPage.expires) recentPage = null;
        }, 60001);
      }
      if (url) URL.revokeObjectURL(url);
      image.src = url = URL.createObjectURL(blob);
      image.hidden = false;
      page = n;
      count = Number(response.headers.get("X-Page-Count"));
      $("page-number").textContent = page + " / " + count;
      const marked = response.headers.get("X-Highlighted") === "1";
      image.alt =
        ref.document +
        ", page " +
        page +
        (marked ? ". Highlighted passage: " + ref.snippet : "");
      state.textContent =
        page === ref.page && !marked
          ? "The exact highlight is unavailable. See the quoted passage below."
          : "";
      image.parentNode.scrollTo(0, 0);
    } catch (error) {
      state.textContent = error.message;
    } finally {
      settled = true;
      if (preview) clearTimeout(preview);
      if (dialog.open) buttons(false);
    }
  }
  $("dismiss").onclick = () => dialog.close();
  dialog.onclose = () => {
    if (url) URL.revokeObjectURL(url);
    dialog.remove();
  };
  $("prev").onclick = () => load(page - 1);
  $("next").onclick = () => load(page + 1);
  $("cited").onclick = () => load(ref.page);
  $("zoom").onclick = () =>
    $("zoom").setAttribute(
      "aria-pressed",
      String(image.classList.toggle("enlarged")),
    );
  $("save-page").onclick = async () => {
    buttons(true);
    try {
      const response = await api(path(page, "pdf"), "GET", null, true);
      const a = document.createElement("a");
      a.href = URL.createObjectURL(await response.blob());
      a.download = "DocuMind-page-" + page + ".pdf";
      if (dialog.open) a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 3000);
    } catch (error) {
      state.textContent = error.message;
    } finally {
      if (dialog.open) buttons(false);
    }
  };
  dialog.showModal();
  load(page);
}
function cite(ref, label) {
  const button = document.createElement("button");
  button.className = "citation";
  button.setAttribute(
    "aria-label",
    "View highlighted PDF page " + ref.page + " in " + ref.document,
  );
  button.textContent = label;
  button.onclick = () => openCitation(ref);
  return button;
}
const translationCodes = {
  Hindi: "hi",
  Gujarati: "gu",
  Marathi: "mr",
  Spanish: "es",
  French: "fr",
  German: "de",
  Tamil: "ta",
  Bengali: "bn",
  Telugu: "te",
  Kannada: "kn",
  Portuguese: "pt",
};
async function searchTranslation(question, language) {
  if (language === "Original") return null;
  const supplied = $("translation").value.trim();
  if (supplied) return supplied;
  const pair = { sourceLanguage: translationCodes[language], targetLanguage: "en" };
  let translator;
  try {
    if (await globalThis.Translator?.availability(pair) === "available") {
      translator = await Translator.create(pair);
      return await translator.translate(question);
    }
  } catch {
    // The backend can translate using a metered generative provider.
  } finally {
    translator?.destroy();
  }
  return null;
}
async function translateQuote(el, text, language, refs = []) {
  const targetLanguage = translationCodes[language];
  const box = document.createElement("div");
  box.className = "translation";
  el.append(box);
  const options = { sourceLanguage: "en", targetLanguage };
  async function translate() {
    let translator;
    try {
      box.textContent =
        "Preparing " + language + " translation on this device…";
      translator = await Translator.create({
        ...options,
        signal: AbortSignal.timeout(180000),
        monitor(m) {
          m.addEventListener("downloadprogress", (event) => {
            box.textContent =
              "Downloading " +
              language +
              " language pack · " +
              Math.round(event.loaded * 100) +
              "%";
          });
        },
      });
      const result = document.createDocumentFragment();
      for (const part of text.split(/(\[\d{1,2}\]|\n)/g)) {
        const ref = refs.find((r) => "[" + r.number + "]" === part);
        if (ref?.chunk_id && ref.document_id) result.append(cite(ref, part));
        else if (!part.trim() || /^\[\d{1,2}\]$/.test(part)) result.append(part);
        else result.append(" " + (await translator.translate(part.trim())) + " ");
      }
      box.replaceChildren(language + " · ", result);
      box.lang = targetLanguage;
    } catch (error) {
      if (error.name === "TimeoutError") {
        box.textContent =
          "Language pack download timed out. Reopen this chat to try again.";
      } else unavailable();
    } finally {
      translator?.destroy();
    }
  }
  function unavailable() {
    box.textContent =
      "On-device translation from English to " +
      language +
      " is unavailable here. The original passage is shown above.";
  }
  try {
    const state = await Translator.availability(options);
    if (state === "unavailable") return unavailable();
    if (state === "available") return translate();
    const b = document.createElement("button");
    b.textContent = "Download language pack and translate to " + language;
    b.onclick = translate;
    box.append(b);
  } catch {
    unavailable();
  }
}

async function chat(
  did = "",
  cid = "",
  follow = [],
  lang = "English",
  simple = false,
  translateLatest = false,
  sourceLang = "Original",
  draftInput = null,
  saved = null,
) {
  const view = ++viewVersion;
  const [ready, allThreads, messages] = saved || await Promise.all([
    sources(view, "Chat"), api("chat"), cid ? api("chat/" + cid) : [],
  ]);
  if (!ready) return;
  if (view !== viewVersion) return;
  const selected = allThreads.find(t => t.id === cid);
  const icons = {
    edit: "M14 5l5 5M4 20l5-1L21 7l-5-5L4 14z",
    chat: "M21 11a9 9 0 0 1-9 9H3l2-4a9 9 0 1 1 16-5z",
    menu: "M3 6h18M3 12h18M3 18h18",
    send: "M12 20V4M5 11l7-7 7 7",
  };
  const icon = key => `<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${icons[key]}"/></svg>`;
  show(
    "Chat",
    `<div class="chat-layout">
    <aside class="history no-print" id="history">
      <div class="row"><strong>Chats</strong><button id="closeHistory" aria-label="Close chats">×</button></div>
      <button class="primary" id="newChat">＋ New chat</button>
      <input type="search" placeholder="Search chats" aria-label="Search chats" id="findChat">
      <h2>Recent conversations</h2><div id="recent"></div>
    </aside>
    <dialog class="no-print" id="renameDialog" aria-labelledby="renameHeading">
      <form id="renameForm"><h2 id="renameHeading">Rename chat</h2>
      <label for="titleInput">Chat name</label><input required maxlength="70" id="titleInput" autocomplete="off">
      <div class="actions"><button type="button" id="cancelRename">Cancel</button><button type="submit" class="primary">Save name</button></div></form>
    </dialog>
    <section class="chat-room">
    <div class="chat-top">
      <button id="openHistory" aria-expanded="false" aria-controls="history">${icon("menu")} Chats</button>
      <h1 id="chatTitle">${esc(selected?.title || "New chat")}</h1>
      ${cid ? `<button id="renameChat">${icon("edit")} Rename</button>` : ""}
      <div class="actions" id="exports"></div>
      ${cid ? '<button class="danger" id="deleteChat">Delete chat</button>' : ""}
    </div>
    <div class="options"><div><label for="doc">Source</label><select id="doc">${options([["", "All documents"], ...docs.map((d) => [d.id, d.filename])], did)}</select></div>
 <div><label for="lang">Answer language</label><select id="lang">${options(
   ["English", ...Object.keys(translationCodes)].map((l) => [l, l]),
   lang,
 )}</select></div></div>
 <details class="no-print" ${sourceLang !== "Original" ? "open" : ""}><summary>Search English PDFs in another language</summary>
 <label for="sourceLang">Question language</label><select id="sourceLang">${options([["Original", "Use original question"], ...Object.keys(translationCodes).map(l => [l, l])], sourceLang)}</select>
 <div id="translationBox"><label for="translation">English search translation (optional)</label><input id="translation" maxlength="1200" placeholder="Leave blank for automatic translation"></div></details>
 <label class="no-print"><input type="checkbox" id="easy" ${simple ? "checked" : ""}> Explain like I’m a beginner</label>
 <div id="turns"></div><div class="actions" id="suggest"></div>
 <form class="ask" id="ask"><input id="question" aria-label="Question" placeholder="Ask a question about your sources" required maxlength="1200"><button type="submit" class="primary" aria-label="Send" title="Send">${icon("send")}</button></form></section></div>`,
  );
  if (draftInput) {
    $("question").value = draftInput.value;
    $("question").focus({ preventScroll: true });
    $("ask").scrollIntoView({ block: "end" });
  }
  $("sourceLang").onchange = () => {
    $("translationBox").hidden = $("sourceLang").value === "Original";
    $("translation").value = "";
  };
  $("sourceLang").onchange();
  const historyPanel = $("history");
  const mobileHistory = window.matchMedia("(max-width: 850px)");
  const background = document.querySelectorAll("header, .chat-room, footer");
  let historyOverlay;
  function closeHistory() {
    toggleHistory(false);
  }
  function trapHistory(e) {
    if (e.key === "Escape") { e.preventDefault(); toggleHistory(false); return; }
    if (e.key !== "Tab") return;
    const targets = [...historyPanel.querySelectorAll("button:not(:disabled), input:not(:disabled), [tabindex='0']")]
      .filter(el => el.getClientRects().length);
    const first = targets[0], last = targets[targets.length - 1];
    if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
    else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
  }
  function toggleHistory(open) {
    if (open && !mobileHistory.matches) return;
    if (open) {
      closeMenu();
      closeAccountMenu();
    }
    for (const element of background) element.inert = open;
    historyPanel.classList.toggle("expanded", open);
    $("openHistory").setAttribute("aria-expanded", String(open));
    if (open) {
      historyPanel.setAttribute("role", "dialog");
      historyPanel.setAttribute("aria-modal", "true");
      historyPanel.setAttribute("aria-label", "Chat history");
      historyOverlay = document.createElement("div");
      historyOverlay.className = "history-overlay";
      historyOverlay.onclick = closeHistory;
      document.body.append(historyOverlay);
      document.body.classList.add("drawer-open");
      historyPanel.addEventListener("keydown", trapHistory);
      mobileHistory.addEventListener("change", closeHistory);
      closeHistoryDrawer = closeHistory;
    } else {
      historyPanel.removeAttribute("role");
      historyPanel.removeAttribute("aria-modal");
      historyPanel.removeAttribute("aria-label");
      historyOverlay?.remove();
      document.body.classList.remove("drawer-open");
      historyPanel.removeEventListener("keydown", trapHistory);
      mobileHistory.removeEventListener("change", closeHistory);
      closeHistoryDrawer = null;
    }
    (open ? $("findChat") : $("openHistory")).focus();
  }
  $("openHistory").onclick = () => toggleHistory(true);
  $("closeHistory").onclick = closeHistory;
  click("newChat", () => chat(did, "", [], $("lang").value, $("easy").checked));
  const dialog = $("renameDialog");
  let editing;
  function rename(thread) {
    editing = thread;
    $("titleInput").value = thread.title;
    dialog.showModal();
    $("titleInput").select();
  }
  $("cancelRename").onclick = () => dialog.close();
  $("titleInput").oninput = e => e.target.setCustomValidity("");
  form("renameForm", async () => {
    const title = $("titleInput").value.trim();
    if (!title) {
      $("titleInput").setCustomValidity("Enter a chat name.");
      $("titleInput").reportValidity();
      return;
    }
    const thread = editing;
    await api("chat/" + thread.id, "PATCH", { title });
    if (!dialog.isConnected) return;
    thread.title = title;
    if (thread.id === cid) $("chatTitle").textContent = title;
    dialog.close();
    $("findChat").value = "";
    renderHistory();
  });
  const names = new Map(docs.map(d => [d.id, d.filename]));
  function renderHistory() {
    const list = $("recent");
    list.replaceChildren();
    const search = $("findChat").value.trim().toLowerCase();
    const counts = new Map();
    for (const thread of allThreads) {
      const source = thread.document_id ? names.get(thread.document_id) || "PDF" : "All documents";
      const key = JSON.stringify([thread.title, thread.document_id]);
      const index = (counts.get(key) || 0) + 1;
      counts.set(key, index);
      if (!(thread.title + " " + source).toLowerCase().includes(search)) continue;
      const row = document.createElement("div");
      row.className = "thread-row" + (thread.id === cid ? " current" : "");
      row.innerHTML = `<button class="open-thread">${icon("chat")}<span><strong>${esc(thread.title)}</strong><small>${esc(source)}${index > 1 ? " · " + index : ""}</small></span></button><button class="edit-thread" title="Rename chat" aria-label="Rename chat">${icon("edit")}</button>`;
      const open = row.firstElementChild;
      open.title = thread.title;
      open.onclick = () => run(() => chat(thread.document_id || "", thread.id, [], $("lang").value, $("easy").checked), open);
      row.lastElementChild.onclick = () => rename(thread);
      list.append(row);
    }
    if (!list.children.length) list.textContent = search ? "No matching chats" : "Your saved chats will appear here.";
  }
  $("findChat").oninput = renderHistory;
  renderHistory();
  if (selected) $("renameChat").onclick = () => rename(selected);
  if (cid) click("deleteChat", async () => {
    const button = $("deleteChat");
    if (!confirm("Permanently delete this conversation and its messages? The PDF will stay in your library.")) return;
    await api("chat/" + cid, "DELETE");
    if (button.isConnected) await chat(did, "", [], lang, simple);
  });
  $("doc").onchange = (e) => run(() => chat(e.target.value, "", [], $("lang").value, $("easy").checked));
  let report = "";
  for (const m of messages) {
    const el = document.createElement("article");
    el.className = m.role;
    el.innerHTML =
      "<b>" + (m.role === "user" ? "You" : "DocuMind") + "</b><br>";
    const refs = m.citations || [];
    for (const piece of m.content.split(/(\[\d{1,2}\])/g)) {
      const ref =
        m.role === "assistant" &&
        refs.find((r) => "[" + r.number + "]" === piece);
      el.append(
        ref?.chunk_id ? cite(ref, piece) : document.createTextNode(piece),
      );
    }
    report += "## " + m.role + "\n\n" + m.content + "\n\n";
    for (const ref of m.citations || []) {
      const label =
        "[" + ref.number + "] " + ref.document + " · p. " + ref.page;
      const block = document.createElement("details");
      const heading = document.createElement("summary");
      heading.textContent = label;
      block.append(heading, document.createTextNode(ref.snippet));
      if (ref.chunk_id && ref.document_id) {
        block.append(
          document.createElement("br"),
          cite(ref, "View highlighted page ↗"),
        );
      }
      el.append(block);
      report += label + "\n" + ref.snippet + "\n\n";
    }
    if (m.role === "assistant") {
      if ("speechSynthesis" in window) {
        const speak = document.createElement("button");
        speak.type = "button";
        speak.className = "plain no-print";
        speak.textContent = "Read aloud";
        speak.onclick = () => {
          window.speechSynthesis.cancel();
          if (speak.dataset.speaking === "1") {
            delete speak.dataset.speaking;
            speak.textContent = "Read aloud";
            return;
          }
          const utter = new SpeechSynthesisUtterance(m.content.replace(/\[\d{1,2}\]/g, ""));
          utter.onend = utter.onerror = () => {
            delete speak.dataset.speaking;
            speak.textContent = "Read aloud";
          };
          speak.dataset.speaking = "1";
          speak.textContent = "Stop reading";
          window.speechSynthesis.speak(utter);
        };
        el.append(speak);
      }
      if (translateLatest && m === messages.at(-1))
        translateQuote(el, m.content, lang, refs);
      else if ("Translator" in window) {
        const bar = document.createElement("div"),
          pick = document.createElement("select");
        pick.setAttribute("aria-label", "Translate English answer");
        pick.innerHTML = options([
          ["", "Translate English answer…"],
          ...Object.keys(translationCodes).map((l) => [l, l]),
        ]);
        bar.className = "no-print";
        bar.append(pick);
        el.append(bar);
        pick.onchange = () => {
          el.querySelector(".translation")?.remove();
          if (pick.value) translateQuote(el, m.content, pick.value, refs);
        };
      }
    }
    $("turns").append(el);
  }
  if (messages.length) exports(report, selected?.title || "chat");
  else
    $("turns").innerHTML =
      '<div class="empty"><img src="/favicon.svg" alt="" width="48" height="48"><h3>What would you like to know?</h3>Ask a question and follow the citations back to your PDF.</div>';
  for (const text of follow.length
    ? follow
    : ["What are the main ideas?", "Which facts are most important?"]) {
    const b = document.createElement("button");
    b.textContent = text;
    b.onclick = () => {
      $("sourceLang").value = "Original";
      $("sourceLang").onchange();
      $("question").value = text;
      $("question").focus();
    };
    $("suggest").append(b);
  }
  form("ask", async () => {
    const input = $("question");
    const question = input.value.trim();
    if (!question || input.dataset.sending) return;
    input.dataset.sending = "1";
    input.value = "";
    input.focus();
    $("turns").querySelector(".empty")?.remove();
    const language = $("lang").value,
      questionLanguage = $("sourceLang").value,
      beginner = $("easy").checked;
    $("turns").insertAdjacentHTML(
      "beforeend",
      '<article class="user">' +
        esc(question) +
        '</article><article id="answer">Finding passages…</article>',
    );
    const answer = $("answer");
    answer.scrollIntoView();
    let text = "",
      next = cid,
      translateLatest = false,
      suggestions = [],
      committed = null;
    try {
      const response = await api(
        "chat",
        "POST",
        {
          document_id: did || null,
          conversation_id: cid || null,
          question,
          question_language: questionLanguage,
          search_translation: await searchTranslation(question, questionLanguage),
          language,
          beginner,
        },
        true,
      );
      const reader = response.body
        .pipeThrough(new TextDecoderStream())
        .getReader();
      let buffer = "";
      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += value;
        const lines = buffer.split("\n");
        buffer = lines.pop();
        for (const line of lines) {
          if (!line) continue;
          const event = JSON.parse(line);
          if (event.error)
            throw Object.assign(Error(event.error), { status: event.status });
          if (event.delta) {
            text += event.delta;
            answer.textContent = text;
          }
          if (event.conversation_id) next = event.conversation_id;
          if (event.translate_from === "en") translateLatest = true;
          if (event.followups) suggestions = event.followups;
          if (Array.isArray(event.citations)) committed = event;
        }
      }
      if (!text) throw Error("The model returned an empty response.");
      if (answer.isConnected) {
        // The final event follows the database commit. Use it instead of refetching
        // the library, history and every message after each answer.
        const savedTurn = committed && next ? [
          true,
          [selected || { id: next, document_id: did || null, title: committed.title || question.slice(0, 70) },
            ...allThreads.filter(t => t.id !== next)],
          [...messages, { role: "user", content: question },
            { role: "assistant", content: text, citations: committed.citations }],
        ] : null;
        await chat(did, next, suggestions, language, beginner, translateLatest, questionLanguage, input, savedTurn);
      }
    } catch (err) {
      answer.textContent = err.message;
      answer.removeAttribute("id");
      if (!input.value && !text) input.value = question;
      limitPrompt(err);
    } finally {
      delete input.dataset.sending;
    }
  });
}
function displaySummary(el, text) {
  // Render headings, emphasis and bullets only. PDF-derived HTML stays inert.
  el.replaceChildren();
  for (const line of text.split(/\r?\n/)) {
    const heading = /^#{1,6}\s+(.+)$/.exec(line);
    const block = document.createElement(heading ? "h3" : "div");
    const body = heading ? heading[1] : line.replace(/^\s*[-*]\s+/, "• ");
    if (!body) block.append(document.createElement("br"));
    for (const part of body.split(/(\*\*[^*]+\*\*)/g)) {
      if (part.length > 4 && part.startsWith("**") && part.endsWith("**")) {
        const bold = document.createElement("strong");
        bold.textContent = part.slice(2, -2);
        block.append(bold);
      } else block.append(part);
    }
    el.append(block);
  }
}
async function summaries(did) {
  const view = ++viewVersion;
  if (!(await sources(view, "Summaries"))) return;
  show(
    "Summaries",
    `<h1>Summaries</h1><form id="summarize" class="panel"><div class="options"><div><label for="doc">Document</label><select id="doc">${options(
      docs.map((d) => [d.id, d.filename]),
      did,
    )}</select></div><div><label for="mode">Format</label><select id="mode"><option value="short">Short overview</option><option value="detailed">Detailed</option><option value="bullets">Key points</option><option value="sections">By section</option><option value="executive">Executive brief</option><option value="beginner">Beginner guide</option></select></div></div><p id="modeHelp" hidden></p><br><button type="submit" class="primary">Get summary</button> <button type="button" id="regenerate" hidden>Regenerate summary</button></form><div class="actions" id="exports"></div><article id="summary" hidden></article>`,
  );
  let version = 0;
  let rawSummary = "";
  $("mode").onchange = () => {
    rawSummary = "";
    version++;
    const help = {
      executive: "Look for key figures, risks and next steps stated in the PDF.",
      beginner: "Start with the main idea, definitions and examples from the PDF.",
    }[$("mode").value];
    $("modeHelp").hidden = !help;
    $("modeHelp").textContent = help || "";
    $("summary").hidden = true;
    $("regenerate").hidden = true;
    $("exports").replaceChildren();
  };
  $("doc").onchange = $("mode").onchange;
  form("summarize", () => generateSummary(false));
  click("regenerate", () => {
    if (confirm("Regenerate this summary? This counts toward your daily allowance.")) return generateSummary(true);
  });
  async function generateSummary(regenerate) {
    const current = ++version;
    const el = $("summary");
    const refresh = $("regenerate");
    const previous = refresh.hidden ? "" : rawSummary;
    const controls = [...$("summarize").querySelectorAll("button")];
    controls.forEach(b => b.disabled = true);
    el.hidden = false;
    el.textContent = "Reading your document…";
    $("exports").replaceChildren();
    try {
      const { text } = await api("summaries/" + $("doc").value, "POST", {
        mode: $("mode").value,
        regenerate,
      });
      if (current !== version || !el.isConnected) return;
      rawSummary = text;
      displaySummary(el, text);
      refresh.hidden = false;
      exports(text, $("doc").selectedOptions[0]?.text || "summary");
    } catch (e) {
      if (current !== version || !el.isConnected) return;
      if (previous) displaySummary(el, previous);
      else el.textContent = e.message;
      if (previous) exports(previous, $("doc").selectedOptions[0]?.text || "summary");
      throw e;
    } finally {
      controls.forEach(b => b.disabled = false);
    }
  }
}
async function tools() {
  const view = ++viewVersion;
  if (!(await sources(view, "Tools"))) return;
  const choices = docs.map((d) => [d.id, d.filename]);
  show(
    "Tools",
    '<h1>Document tools</h1><form id="tool" class="panel"><div class="options"><div><label for="action">Tool</label><select id="action"><option value="extract">Extract data</option><option value="study">Flashcards &amp; quiz</option><option value="compare">Compare PDFs</option></select></div><div><label for="first">Source PDF</label><select id="first">' +
      options(choices) +
      '</select></div><div id="secondBox" hidden><label for="second">Compare with</label><select id="second"></select></div></div><label><input type="checkbox" id="fieldsOnly"> Only labeled fields and table cells</label><p id="hint"></p><button type="submit" class="primary" id="build">Run tool</button></form><section id="result" aria-live="polite"></section>',
  );
  const action = $("action"),
    first = $("first"),
    second = $("second"),
    result = $("result");
  let version = 0;
  function update() {
    version++;
    result.replaceChildren();
    const comparing = action.value === "compare";
    $("secondBox").hidden = !comparing;
    second.innerHTML = options(
      choices.filter(([id]) => id !== first.value),
      second.value,
    );
    const missing = comparing && !second.value;
    $("build").disabled = missing;
    $("hint").textContent = missing
      ? "Add a second ready PDF to compare."
      : {
          extract:
            "Review labeled fields, table values and passages before exporting.",
          study:
            "Practice with up to 20 prompts drawn from the PDF. Reveal answers or take a scored quiz.",
          compare:
            "Match field names and passages side by side. Reworded passages appear separately.",
        }[action.value];
  }
  first.onchange = second.onchange = action.onchange = $("fieldsOnly").onchange = update;
  update();
  form("tool", async () => {
    const current = ++version,
      kind = action.value;
    result.textContent = "Reading indexed pages…";
    try {
      const data = await api("tools", "POST", {
        document_id: first.value,
        action: kind,
        fields_only: $("fieldsOnly").checked,
        other_id: kind === "compare" ? second.value : null,
      });
      if (!result.isConnected || current !== version) return;
      result.innerHTML =
        (data.partial
          ? "<p><strong>Partial results.</strong> Only the first 500 entries or 120,000 characters per PDF are included.</p>"
          : "") +
        '<div class="actions" id="controls"></div><div id="output"></div>';
      const items = data.items,
        out = $("output");
      if (!items.length) {
        out.textContent = "No suitable entries found. Try another PDF.";
        return;
      }
      if (kind === "study") {
        practice(items);
        return;
      }
      const table = (labels, rows) => {
        out.innerHTML =
          '<div class="grid-scroll" tabindex="0"><table><thead><tr>' +
          labels.map((k) => "<th>" + esc(k) + "</th>").join("") +
          "</tr></thead><tbody>" +
          rows
            .map(
              (row) =>
                "<tr>" +
                row.map((cell) => "<td>" + esc(cell) + "</td>").join("") +
                "</tr>",
            )
            .join("") +
          "</tbody></table></div>";
      };
      if (kind === "extract") {
        $("controls").innerHTML =
          "<strong>" +
          items.length +
          ' entries</strong><button id="json">JSON ↓</button><button id="csv">CSV ↓</button>';
        for (const type of ["json", "csv"])
          click(type, () => {
            const link = document.createElement("a"),
              csv = type === "csv";
            link.href = URL.createObjectURL(
              new Blob(
                [csv ? "\ufeff" + data.csv : JSON.stringify(items, null, 2)],
                { type: csv ? "text/csv;charset=utf-8" : "application/json" },
              ),
            );
            link.download = "DocuMind." + type;
            link.click();
            setTimeout(() => URL.revokeObjectURL(link.href), 1000);
          });
        table(
          ["Page", "Row", "Field", "Value"],
          items.map((r) => [r.page, r.row, r.field, r.value]),
        );
      } else {
        const side = (rows) =>
          rows.map((r) => r.value + " (p. " + r.page + ")").join("\n") || "—";
        $("controls").innerHTML =
          '<label for="filter">Show</label><select id="filter">' +
          options(
            ["All", "Changed", "Left only", "Right only", "Same"].map((s) => [
              s,
              s +
                " (" +
                items.filter((i) => s === "All" || i.status === s).length +
                ")",
            ]),
          ) +
          '</select><label><input id="deltaOnly" type="checkbox"> Hide unchanged values in changed fields</label>';
        const draw = () =>
          table(
            [
              "Match",
              "Field",
              "Left · " + first.selectedOptions[0].text,
              "Right · " + second.selectedOptions[0].text,
            ],
            items
              .filter(
                (i) =>
                  $("filter").value === "All" || i.status === $("filter").value,
              )
              .map((i) => {
                const delta = $("deltaOnly").checked && i.status === "Changed";
                return [i.status, i.field, side(delta ? i.removed : i.left), side(delta ? i.added : i.right)];
              }),
          );
        $("filter").onchange = $("deltaOnly").onchange = draw;
        draw();
      }
    } catch (e) {
      if (current === version) result.textContent = e.message;
    }
  });
}

function practice(cards) {
  const out = $("output");
  $("controls").innerHTML =
    '<button id="flash">Flashcards</button><button id="quiz">Take quiz</button>';
  function start(quiz, deck = cards) {
    const missed = [];
    let index = 0,
      score = 0;
    function draw() {
      const c = deck[index];
      if (!c) {
        out.innerHTML =
          "<h2>" +
          (quiz ? "Score " + score + " / " + deck.length : "Deck complete") +
          "</h2>";
        if (missed.length) {
          const retry = document.createElement("button");
          retry.textContent = "Retry missed questions (" + missed.length + ")";
          retry.onclick = () => start(true, missed);
          out.append(retry);
        }
        return;
      }
      out.innerHTML =
        '<div class="panel"><small>' +
        (quiz ? "Quiz" : "Flashcard") +
        " " +
        (index + 1) +
        " of " +
        deck.length +
        " · Page " +
        c.page +
        "</small><h2>" +
        esc(c.prompt) +
        '</h2><div class="actions" id="answers"></div><p id="feedback"></p><button class="primary" id="advance" hidden>Next →</button></div>';
      function reveal(value) {
        const correct = value === c.answer;
        if (correct) score++;
        else if (quiz) missed.push(c);
        $("answers").replaceChildren();
        $("feedback").textContent =
          (quiz ? (correct ? "Correct · " : "Answer · ") : "") + c.answer;
        if (c.evidence) {
          const passage = document.createElement("blockquote");
          passage.textContent = c.evidence + " (p. " + c.page + ")";
          $("feedback").after(passage);
        }
        $("advance").hidden = false;
        $("advance").focus();
      }
      if (quiz && c.choices.length < 2) {
        $("answers").innerHTML =
          '<form id="typed"><label for="guess">Your answer</label><input required id="guess"><button type="submit">Check</button></form>';
        form("typed", () =>
          reveal(
            $("guess").value.trim().toLowerCase() === c.answer.toLowerCase()
              ? c.answer
              : null,
          ),
        );
      } else
        for (const value of quiz ? c.choices : ["Reveal answer"]) {
          const b = document.createElement("button");
          b.textContent = value;
          b.onclick = () => reveal(value);
          $("answers").append(b);
        }
      click("advance", () => {
        index++;
        draw();
      });
    }
    draw();
  }
  click("flash", () => start(false));
  click("quiz", () => start(true));
  start(false);
}

function dataGrid(head, rows) {
  return (
    '<div class="grid-scroll" tabindex="0"><table><thead><tr>' +
    head.map((k) => "<th>" + esc(k) + "</th>").join("") +
    "</tr></thead><tbody>" +
    rows
      .map(
        (r) =>
          "<tr>" + r.map((v) => "<td>" + esc(v) + "</td>").join("") + "</tr>",
      )
      .join("") +
    "</tbody></table></div>"
  );
}
function pager(node, offset, step, more, draw) {
  const row = document.createElement("div");
  row.className = "actions";
  for (const [title, n] of [
    ["Previous", offset - step],
    ["Next", offset + step],
  ]) {
    if (n < 0 || (!more && n > offset)) continue;
    const b = document.createElement("button");
    b.textContent = title;
    b.onclick = () => run(() => draw(n), b);
    row.append(b);
  }
  node.append(row);
}
async function listReceipts(offset = 0) {
  const node = $("receipts");
  const { items, more } = await api("billing/receipts?offset=" + offset);
  node.textContent = items.length ? "" : "No captured payments yet.";
  for (const item of items) {
    const row = document.createElement("div");
    row.className = "row";
    row.textContent = item.date.slice(0, 10) + " · " + item.amount;
    const b = document.createElement("button");
    b.textContent = "Download receipt ↓";
    b.onclick = () => {
      const a = document.createElement("a");
      a.download = "DocuMind-" + item.id + ".txt";
      a.href = URL.createObjectURL(
        new Blob([item.text], { type: "text/plain;charset=utf-8" }),
      );
      a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 1000);
    };
    row.append(b);
    node.append(row);
  }
  pager(node, offset, 20, more, listReceipts);
}
function meters(u, a) {
  const rows = [
    ["Documents", u.documents_processed, u.monthly_documents],
    ["Questions", u.questions_asked, u.monthly_questions || u.fair_use],
    ["Tokens incl. reservations", a.budget_tokens, u.monthly_tokens],
    ["Summaries today", a.summaries_today, u.summaries_daily],
    ["Storage (MB)", +(a.storage_bytes / 1048576).toFixed(2), u.stored_mb],
    ["AI budget (USD)", a.budget_micros / 1000000, u.monthly_cents / 100],
  ];
  return (
    '<div class="meters panel">' +
    rows
      .map(
        ([title, v, max]) =>
          "<label>" +
          esc(title) +
          "<small>" +
          Number(v).toLocaleString(undefined, { maximumFractionDigits: 6 }) +
          " / " +
          Number(max).toLocaleString() +
          '</small><progress max="' +
          Math.max(1, Number(max) * 1000000) +
          '" value="' +
          Number(v) * 1000000 +
          '"></progress></label>',
      )
      .join("") +
    "</div>"
  );
}
async function billing() {
  const view = ++viewVersion;
  const {
    usage: u,
    plans,
    subscription: s,
    billing_enabled,
    activity,
    history,
  } = await api("usage");
  if (view !== viewVersion) return;
  const selectedPlan = sessionStorage.getItem("selectedPlan");
  const complimentary = s.provider === "complimentary";
  if ((selectedPlan === "Pro" || selectedPlan === "Team") && !s.status && !complimentary) {
    const isBusiness = selectedPlan === "Team";
    const displayName = isBusiness ? "Business" : "Pro";
    const planObj = plans.find((p) => p.name === selectedPlan);
    const amount = isBusiness ? "₹20,000" : "₹2,499";
    const qrSvg = `<svg viewBox="0 0 180 180" width="168" height="168" role="img" aria-label="Test mode QR code — not a real payment code" style="background:#fff;padding:10px;border-radius:12px;border:2px dashed #6b7280">
      <rect x="8" y="8" width="44" height="44" fill="none" stroke="#111" stroke-width="6"/><rect x="20" y="20" width="20" height="20" fill="#111"/>
      <rect x="128" y="8" width="44" height="44" fill="none" stroke="#111" stroke-width="6"/><rect x="140" y="20" width="20" height="20" fill="#111"/>
      <rect x="8" y="128" width="44" height="44" fill="none" stroke="#111" stroke-width="6"/><rect x="20" y="140" width="20" height="20" fill="#111"/>
      <path d="M64 16h12v12H64zm24 0h12v24H88zm16 12h12v12h-12zM64 40h12v12H64zm40 0h12v12h-12zM16 68h12v12H16zm20 0h24v12H36zm36 0h12v24H72zm24 12h24v12H96zm36-12h28v12h-28zM16 92h24v12H16zm40 0h12v24H56zm36 12h12v12H92zm24-12h12v24h-12zm24 12h24v12h-24zM64 120h24v12H64zm40 12h12v24h-12zm24-12h36v12h-36zm-64 28h12v20H64zm24 8h24v12H88zm44-12h20v24h-20z" fill="#111"/>
      <rect x="52" y="76" width="76" height="28" rx="6" fill="#fef3c7" stroke="#d97706" stroke-width="2"/>
      <text x="90" y="94" text-anchor="middle" font-size="11" font-weight="700" fill="#92400e">TEST ONLY</text>
    </svg>`;
    show(
      "Plan",
      `<h1>${esc(displayName)} checkout <span class="badge">TEST MODE</span></h1>
 <div class="panel" style="border:2px solid #d97706">
   <strong>TEST MODE — NO REAL MONEY WILL BE DEDUCTED</strong>
   <p style="margin:6px 0 0">Do not enter real card or bank details. Paying here runs locally in your browser without contacting any bank or payment gateway.</p>
 </div>
 <div class="panel">
   <div class="row" style="align-items:baseline">
     <h2 style="margin:0">${esc(displayName)} Plan</h2>
     <strong style="font-size:1.6rem">${amount} <small style="font-weight:400;font-size:.9rem">/ month (test amount)</small></strong>
   </div>
   <p>${isBusiness ? "1,000 PDFs per month · Unlimited pages · Shared workspaces & priority support." : `${Number(planObj?.monthly_documents || 100)} PDFs per month · ${Number(planObj?.max_pages || 300)} pages per PDF · ${Number(planObj?.max_mb || 50)} MB per upload`}</p>
   <p>${isBusiness ? "Need more than 1,000 PDFs/month or custom seats? Contact our team or request access from an admin." : planObj?.monthly_questions ? Number(planObj.monthly_questions) + " questions per month" : "Unlimited questions subject to fair use"}</p>
   <div class="actions">
     <button id="backPlans">← Back to plans</button>
     ${isBusiness ? '<button id="openTeamInquiry">Contact team / Request admin access</button>' : ""}
   </div>
 </div>
 <section class="panel" id="testPayPanel">
   <h2>Choose payment method</h2>
   <div class="actions" role="tablist" aria-label="Test payment methods" style="margin-bottom:14px">
     <button type="button" id="tabQr" class="primary" role="tab" aria-selected="true">Scan QR Code</button>
     <button type="button" id="tabUpi" role="tab" aria-selected="false">UPI ID</button>
     <button type="button" id="tabCard" role="tab" aria-selected="false">Card Details</button>
   </div>
   <form id="testPayForm" autocomplete="off">
     <div id="methodQr" style="text-align:center;padding:12px 0">
       ${qrSvg}
       <p><strong>Amount: ${amount}</strong></p>
       <small>Placeholder QR graphic for Test Mode only.</small>
     </div>
     <div id="methodUpi" hidden>
       <label for="testUpiId">UPI ID (test only)</label>
       <input id="testUpiId" type="text" placeholder="demo@upi" autocomplete="off" maxlength="100">
       <small>Use a fake UPI ID like <code>demo@upi</code>. Nothing is sent or stored.</small>
     </div>
     <div id="methodCard" hidden>
       <label for="testCardName">Cardholder name (test only)</label>
       <input id="testCardName" type="text" placeholder="Test User" autocomplete="off" maxlength="80">
       <label for="testCardNum">Card number (test only — do not use a real card)</label>
       <input id="testCardNum" type="text" inputmode="numeric" placeholder="4111 1111 1111 1111" autocomplete="off" maxlength="23">
       <div class="options">
         <div><label for="testCardExp">Expiry (MM/YY)</label><input id="testCardExp" type="text" placeholder="12/30" autocomplete="off" maxlength="7"></div>
         <div><label for="testCardCvv">CVV</label><input id="testCardCvv" type="password" inputmode="numeric" placeholder="123" autocomplete="off" maxlength="4"></div>
       </div>
       <small>Dummy inputs only. Cleared immediately on submit and never transmitted.</small>
     </div>
     <div class="actions" style="margin-top:16px">
       <button type="submit" id="testPayBtn" class="primary">Pay ${amount} (Test Mode)</button>
     </div>
   </form>
   <div id="demoStatus" role="status" aria-live="polite" style="margin-top:14px"></div>
 </section>`,
    );
    click("backPlans", () => {
      sessionStorage.removeItem("selectedPlan");
      billing();
    });
    if ($("openTeamInquiry")) click("openTeamInquiry", () => {
      sessionStorage.removeItem("selectedPlan");
      contactTeam();
    });
    let activeMethod = "qr";
    function selectMethod(method) {
      activeMethod = method;
      for (const [key, tabId, boxId] of [
        ["qr", "tabQr", "methodQr"],
        ["upi", "tabUpi", "methodUpi"],
        ["card", "tabCard", "methodCard"],
      ]) {
        const active = key === method;
        $(tabId).classList.toggle("primary", active);
        $(tabId).setAttribute("aria-selected", String(active));
        $(boxId).hidden = !active;
      }
      $("demoStatus").replaceChildren();
    }
    click("tabQr", () => selectMethod("qr"));
    click("tabUpi", () => selectMethod("upi"));
    click("tabCard", () => selectMethod("card"));
    form("testPayForm", () => {
      const entered =
        activeMethod === "upi"
          ? $("testUpiId").value.trim()
          : activeMethod === "card"
            ? $("testCardNum").value.trim()
            : "QR";
      if (activeMethod === "upi" && !entered) {
        $("demoStatus").innerHTML = '<p class="danger">Please enter a test UPI ID (for example, demo@upi).</p>';
        return;
      }
      if (activeMethod === "card" && (!$("testCardNum").value.trim() || !$("testCardExp").value.trim() || !$("testCardCvv").value.trim())) {
        $("demoStatus").innerHTML = '<p class="danger">Please fill in the dummy test card fields (do not use a real card).</p>';
        return;
      }
      // Immediately clear any entered test values; never store or transmit them.
      for (const id of ["testUpiId", "testCardName", "testCardNum", "testCardExp", "testCardCvv"]) {
        if ($(id)) $(id).value = "";
      }
      $("demoStatus").innerHTML = `<div class="panel" style="border:2px solid #087e6c">
        <strong>Payment Mode is currently in Test Mode</strong>
        <p style="margin:6px 0 0">Plan: <strong>${esc(displayName)}</strong> · Amount shown: <strong>${amount}</strong> · No money was deducted from your account and your plan was not changed.</p>
      </div>`;
    });
    return;
  }
  show(
    "Plan",
    `<h1>Plan & usage</h1><p>${esc(u.name)} plan · resets ${esc(u.period_end)}</p>
 ${meters(u, activity)}
 <p>Workspaces owned · ${Number(activity.owned_spaces || 0)} / 10</p>
 <p>Usage resets in UTC. Storage includes reserved uploads. AI budget estimates include outstanding reservations and are separate from subscription payments.</p>
 <h2>Plans</h2>
 <div class="stats plan-cards">${plans.map((p) => `<div class="stat">
   <b>${esc(p.name === "Team" ? "Business" : p.name)}</b>
   <small>${p.name === "Team" ? "₹20,000 / month · 1,000 PDFs per month · Unlimited pages. Need more? Contact team or request admin." : p.name === "Pro" ? "₹2,499 / month · " + p.monthly_documents + " PDFs per month · " + p.max_pages + " pages each" : p.active ? p.monthly_documents + " PDFs per month · " + p.max_pages + " pages each" : "Coming soon"}${p.name === u.name ? " · Current plan" : ""}</small>
   ${p.name === "Pro" && !s.status && !complimentary ? '<button id="choosePro" class="primary">Choose Pro</button>' : ""}
   ${p.name === "Team" ? '<button id="contactTeam">Choose Business</button>' : ""}
 </div>`).join("")}</div>
 <div id="billing"></div>
 <h2>Recent usage</h2>${dataGrid(
   ["Month", "PDFs", "Pages", "Questions", "Tokens"],
   history.map((r) => [
     r.period_start.slice(0, 7),
     r.documents_processed,
     r.pages_processed,
     r.questions_asked,
     r.tokens_used,
   ]),
 )}
 <h2>Payment receipts</h2><div id="receipts"></div>`,
  );
  run(() => listReceipts());
  if ($("contactTeam")) click("contactTeam", () => {
    sessionStorage.setItem("selectedPlan", "Team");
    billing();
  });
  if ($("choosePro")) click("choosePro", () => {
    sessionStorage.setItem("selectedPlan", "Pro");
    billing();
  });
  if (complimentary) {
    $("billing").textContent = "Your administrator has granted you complimentary Pro access.";
  } else if (!s.status && !billing_enabled) {
    $("billing").textContent = "";
  } else if (!s.status) {
    $("billing").innerHTML =
      '<button id="upgrade" class="primary">Upgrade to Pro</button>';
    click("upgrade", async () => {
      await api("billing/checkout", "POST");
      await billing();
    });
  } else if (s.status === "canceling")
    $("billing").textContent = "Switching to Free at the end of this period.";
  else {
    $("billing").innerHTML = '<button id="cancel">Cancel subscription</button>';
    if (s.status === "pending" && s.checkout_url?.startsWith("https://")) {
      const a = document.createElement("a");
      a.href = s.checkout_url;
      a.textContent = "Continue to Razorpay → ";
      $("billing").prepend(a);
    }
    click("cancel", async () => {
      if (
        confirm("Cancel checkout or downgrade to Free at the end of the cycle?")
      ) {
        await api("billing/cancel", "POST");
        await billing();
      }
    });
  }
}
function contactTeam() {
  show(
    "Plan",
    `<section class="team-contact">
      <button class="plain" id="backPlans">← Back to plans</button>
      <div class="panel">
        <h1 tabindex="-1">Request Team access</h1>
        <p>Tell us how your team would use DocuMind. An administrator will review your request and reply to <strong>${esc(me.email)}</strong>. You can send a request for free and keep your current plan during review.</p>
        <form id="teamForm">
          <fieldset>
            <div class="team-fields">
              <div>
                <label for="organization">Organization <small>(optional)</small></label>
                <input id="organization" autocomplete="organization" maxlength="120">
              </div>
              <div>
                <label for="teamSize">Team size</label>
                <input id="teamSize" type="number" min="1" max="100000" step="1" required>
              </div>
            </div>
            <label for="teamMessage">Message</label>
            <textarea id="teamMessage" rows="5" required maxlength="2000" aria-describedby="messageHint"></textarea>
            <small id="messageHint">10–2,000 characters</small>
            <p role="alert" id="teamError" class="danger"></p>
            <button type="submit" class="primary">Send request</button>
          </fieldset>
        </form>
        <p id="teamStatus" role="status"></p>
      </div>
    </section>`,
  );
  const inquiry = $("teamForm");
  const fields = inquiry.querySelector("fieldset");
  const status = $("teamStatus");
  const error = $("teamError");
  main.querySelector("h1").focus();
  click("backPlans", async () => {
    await billing();
    $("contactTeam")?.focus();
  });
  form("teamForm", async () => {
    const message = $("teamMessage").value.trim();
    if (Array.from(message).length < 10) {
      error.textContent = "Enter at least 10 characters, excluding spaces at the start and end.";
      $("teamMessage").focus();
      return;
    }
    error.textContent = "";
    fields.disabled = true;
    status.textContent = "Sending message…";
    try {
      const result = await api("contact", "POST", {
        organization: $("organization").value.trim(),
        team_size: Number($("teamSize").value),
        message,
      });
      if (result.ok !== true) throw Error();
      if (!inquiry.isConnected) return;
      inquiry.remove();
      status.textContent = "Team request sent for administrator review.";
      $("backPlans").focus();
    } catch (e) {
      status.textContent = "";
      error.textContent = e.status ? e.message : "Could not send your message. Please try again.";
    } finally {
      fields.disabled = false;
    }
  });
}
function settings() {
  show("Settings", `<h1 tabindex="-1">Settings</h1>
    <fieldset class="panel" id="appearance">
      <legend>Appearance</legend>
      <label><input type="radio" name="theme" value="system"> System</label>
      <label><input type="radio" name="theme" value="light"> Light</label>
      <label><input type="radio" name="theme" value="dark"> Dark</label>
    </fieldset>`);
  $("appearance").onchange = (event) => setTheme(event.target.value);
  applyTheme();
  main.querySelector("h1").focus();
}
function profile(proof = null) {
  show(
    "Profile",
    `<div class="panel" id="profile"><h1 tabindex="-1">Profile</h1><h3>${esc(me.name)}</h3><p>${esc(me.email)} · ${esc(me.role)}</p></div>
 <details id="eraseDetails"><summary class="danger">Delete my account and all data</summary>
 <form id="erase"><p>This permanently removes your login, PDFs, vectors, chats, summaries, workspaces and receipts. Save receipts first. Cancel recurring billing or pending checkout in Plan. You lose any remaining paid access. <a href="/privacy.html" target="_blank" rel="noopener">Privacy policy</a></p>
 <label for="erasePassword">Current password</label><input type="password" autocomplete="current-password" required minlength="8" maxlength="128" id="erasePassword">
 <label for="confirmDelete">Type DELETE to confirm</label><input required pattern="DELETE" autocomplete="off" id="confirmDelete">
 <button class="danger" type="submit">Permanently delete account</button></form></details>`,
  );
  if (proof) {
    $("eraseDetails").open = true;
    $("erasePassword").required = false;
    $("erasePassword").hidden = true;
    document.querySelector('label[for="erasePassword"]').textContent = "Google confirmation will be checked on submission.";
    $("confirmDelete").focus();
  } else {
    googleButton($("erase"),true);
    main.querySelector("h1").focus();
  }
  form("erase", async () => {
    if (
      !confirm(
        "Permanently delete your DocuMind account and all its data? This cannot be undone.",
      )
    )
      return;
    const password = $("erasePassword").value;
    $("erasePassword").value = "";
    await api("auth/delete-account", "POST", {
      ...(proof ? {google:proof} : {password}),
      confirmation: $("confirmDelete").value,
    });
    reset();
    notify("Your account has been deleted.");
  });
}
async function signOut() {
  try {
    await api("auth/logout", "POST");
  } finally {
    reset();
  }
}
function maskEmail(email, mask) {
  if (!mask || !email || !email.includes("@")) return email || "—";
  const [local, domain] = email.split("@", 2);
  return (local.slice(0, 1) || "*") + "***@" + domain;
}
function csvCell(value) {
  const s = String(value ?? "");
  const safe = /^[=+\-@\t\r]/.test(s) ? "'" + s : s;
  return '"' + safe.replaceAll('"', '""') + '"';
}
function downloadCsv(filename, headers, rows) {
  const body = [headers, ...rows].map((r) => r.map(csvCell).join(",")).join("\n");
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob(["\ufeff" + body], { type: "text/csv;charset=utf-8" }));
  a.download = filename;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}
async function admin() {
  const view = ++viewVersion;
  const data = await api("admin");
  if (view !== viewVersion) return;
  let maskEmails = false;
  let latestCosts = [];
  let latestAudit = [];
  const openCount = Number(data.open_inquiries || 0);
  const budgetUsd = Number(data.global_monthly_usd || 0);
  const usedUsd = Number(data.monthly_estimated_usd || 0);
  const budgetTokens = Number(data.global_monthly_tokens || 0);
  const usedTokens = Number(data.tokens || 0);
  const hiddenKeys = new Set(["global_monthly_usd", "global_monthly_tokens"]);
  const statItems = Object.entries(data)
    .filter(([k]) => !hiddenKeys.has(k))
    .map(([k, v]) => [
      k.replaceAll("_", " "),
      k.endsWith("_usd") ? "$" + Number(v).toFixed(4) : v,
    ]);
  show(
    "Admin",
    `<div class="row"><h1>Service overview</h1><label style="display:flex;align-items:center;gap:6px;width:auto;font-size:.9rem"><input type="checkbox" id="maskEmailsToggle" style="width:auto"> Mask emails</label></div>` +
      stats(statItems) +
      (budgetUsd > 0 || budgetTokens > 0
        ? `<div class="meters panel">
            ${budgetUsd > 0 ? `<label>Global monthly AI budget <small>$${usedUsd.toFixed(4)} / $${budgetUsd.toFixed(2)}</small><progress max="${Math.max(1, Math.round(budgetUsd * 10000))}" value="${Math.round(Math.min(usedUsd, budgetUsd) * 10000)}"></progress></label>` : ""}
            ${budgetTokens > 0 ? `<label>Global monthly tokens <small>${usedTokens.toLocaleString()} / ${budgetTokens.toLocaleString()}</small><progress max="${Math.max(1, budgetTokens)}" value="${Math.min(usedTokens, budgetTokens)}"></progress></label>` : ""}
          </div>`
        : "") +
      `<section class="panel"><h2>System health</h2><div id="adminHealth" aria-live="polite">Checking runtime role…</div></section>` +
      `<h2>User directory</h2>
        <form id="userSearch">
          <label for="userQuery">Search by name or email</label>
          <div class="actions">
            <input type="search" id="userQuery" maxlength="320">
            <button type="submit">Search</button>
          </div>
        </form>
        <div id="users" aria-live="polite"></div>` +
      `<h2>Team Plan Inquiries <span class="badge" id="openInquiryCount">${openCount} open</span></h2>
        <div class="actions">
          <label for="inquiryFilter">Show</label>
          <select id="inquiryFilter">
            <option value="open" selected>Open</option>
            <option value="handled">Handled</option>
            <option value="all">All</option>
          </select>
        </div>
        <div id="inquiries" aria-live="polite">Loading inquiries…</div>` +
      `<div class="row"><h2>Admin audit log</h2><button id="exportAuditCsv">Export Audit CSV ↓</button></div><div id="auditLog" aria-live="polite">Loading audit log…</div>` +
      `<div class="row"><h2>Account costs this month</h2><button id="exportCostsCsv">Export Costs CSV ↓</button></div><p>Estimated USD based on token ceilings, including unsettled requests. Local inference records zero provider cost.</p><div id="costs"></div>`,
  );
  const redrawCosts = () => {
    const node = $("costs");
    if (!node) return;
    node.innerHTML = dataGrid(
      ["Account", "AI requests", "Tokens", "Estimated USD", "Unsettled"],
      latestCosts.map((i) => [
        maskEmail(i.email, maskEmails),
        i.requests,
        i.tokens,
        Number(i.estimated_usd).toFixed(6),
        i.unsettled,
      ]),
    );
  };
  click("exportCostsCsv", () =>
    downloadCsv(
      "documind-admin-costs.csv",
      ["Account", "AI requests", "Tokens", "Estimated USD", "Unsettled"],
      latestCosts.map((i) => [maskEmail(i.email, maskEmails), i.requests, i.tokens, Number(i.estimated_usd).toFixed(6), i.unsettled]),
    ),
  );
  click("exportAuditCsv", () =>
    downloadCsv(
      "documind-admin-audit.csv",
      ["Date", "Action", "Actor", "Target", "Reason"],
      latestAudit.map((e) => [e.created_at, e.action, maskEmail(e.actor_email, maskEmails), maskEmail(e.details?.target_email, maskEmails), e.details?.reason || ""]),
    ),
  );
  $("maskEmailsToggle").onchange = (e) => {
    maskEmails = e.target.checked;
    redrawCosts();
    run(() => listUsers(0, $("userQuery").value.trim(), maskEmails));
    run(() => listInquiries(0, $("inquiryFilter").value, maskEmails));
    run(() => listAudit(0, maskEmails, (rows) => (latestAudit = rows)));
  };
  run(async () => {
    const box = $("adminHealth");
    try {
      const h = await api("admin/health");
      if (!box.isConnected) return;
      const r = h.runtime_role || {};
      const ok = h.status === "ok" && !r.superuser && !r.bypassrls && !(r.owned_tenant_tables || []).length;
      box.innerHTML = `<span class="badge">${ok ? "Healthy · RLS Enforced" : "Warning · Check Role"}</span> <small>Role: <code>${esc(r.role || "—")}</code> · Superuser: ${r.superuser ? "Yes" : "No"} · BYPASSRLS: ${r.bypassrls ? "Yes" : "No"} · Owned tenant tables: ${(r.owned_tenant_tables || []).length}</small>`;
    } catch {
      if (box.isConnected) box.textContent = "Health check unavailable.";
    }
  });
  form("userSearch", () => listUsers(0, $("userQuery").value.trim(), maskEmails));
  $("inquiryFilter").onchange = () => run(() => listInquiries(0, $("inquiryFilter").value, maskEmails));
  run(() => listUsers(0, "", maskEmails));
  run(() => listInquiries(0, "open", maskEmails));
  run(() => listAudit(0, maskEmails, (rows) => (latestAudit = rows)));
  const node = $("costs");
  async function draw(offset) {
    const { items, more } = await api("admin/costs?offset=" + offset);
    latestCosts = items;
    redrawCosts();
    pager(node, offset, 50, more, draw);
  }
  await draw(0);
}
async function listUsers(offset, query, mask = false) {
  const node = $("users");
  node.textContent = "Loading users…";
  $("userSearch").inert = true;
  try {
    const params = new URLSearchParams({ offset, q: query });
    const { items, more } = await api("admin/users?" + params);
    if (!node.isConnected) return;
    if (offset && !items.length) return await listUsers(0, query, mask);
    node.textContent = items.length ? "" : "No matching users.";
    for (const user of items) {
      const shownEmail = maskEmail(user.email, mask);
      const card = document.createElement("div");
      card.className = "item row";
      card.innerHTML = `<div>
        <strong>${esc(user.name)}</strong>
        <div>${esc(shownEmail)}</div>
        <small>${esc(user.plan)}${user.complimentary ? " · Complimentary" : ""} · ${user.verified ? "Verified" : "Email unverified"}</small>
      </div>`;
      if (user.complimentary || user.can_grant) {
        const button = document.createElement("button");
        const action = user.complimentary ? "Revoke" : "Grant";
        button.textContent = action + " Pro";
        button.setAttribute("aria-label", button.textContent + " for " + shownEmail);
        button.onclick = () => run(async () => {
          if (!confirm(`${action} complimentary Pro access for ${shownEmail}?`)) return;
          const reason = prompt("Optional reason (saved to audit log):", "");
          if (reason === null) return;
          node.inert = true;
          $("userSearch").inert = true;
          try {
            const payload = { enabled: !user.complimentary };
            if (reason.trim()) payload.reason = reason.trim().slice(0, 240);
            await api("admin/users/" + encodeURIComponent(user.id) + "/pro", "PATCH", payload);
            if (card.isConnected) {
              await listUsers(offset, query, mask);
              run(() => listAudit(0, mask));
            }
          } finally {
            node.inert = false;
            if (node.isConnected) $("userSearch").inert = false;
          }
        }, button);
        card.append(button);
      }
      node.append(card);
    }
    pager(node, offset, 20, more, (next) => listUsers(next, query, mask));
  } catch {
    node.innerHTML = '<p role="alert">Could not load users.</p><button id="retryUsers">Retry</button>';
    if (node.isConnected) click("retryUsers", () => listUsers(offset, query, mask));
  } finally {
    if (node.isConnected) $("userSearch").inert = false;
  }
}
async function listInquiries(offset, status = "open", mask = false) {
  const node = $("inquiries");
  node.inert = true;
  node.setAttribute("aria-busy", "true");
  try {
    const params = new URLSearchParams({ offset, status });
    const { items, more, open_count } = await api("admin/inquiries?" + params);
    if (!node.isConnected) return;
    if ($("openInquiryCount") && typeof open_count === "number") {
      $("openInquiryCount").textContent = open_count + " open";
    }
    if (offset && !items.length) return await listInquiries(0, status, mask);
    node.textContent = items.length ? "" : status === "all" ? "No Team inquiries yet." : `No ${status} inquiries.`;
    for (const item of items) {
      const card = document.createElement("article");
      card.innerHTML = `<div class="row">
        <strong>${esc(maskEmail(item.email, mask))}</strong>
        <small>${esc(new Date(item.created_at).toLocaleString())}</small>
      </div>
      <small>${item.organization ? esc(item.organization) + " · " : ""}Team size ${esc(item.team_size)}</small>
      <p>${esc(item.message)}</p>
      <div class="actions">
        <span class="badge">${item.handled ? "Handled" : "Open"}</span>
        <button>${item.handled ? "Reopen" : "Mark handled"}</button>
      </div>`;
      const button = card.querySelector("button");
      button.onclick = () => run(async () => {
        await api("admin/inquiries/" + encodeURIComponent(item.id), "PATCH", {
          handled: !item.handled,
        });
        if (!card.isConnected) return;
        await listInquiries(offset, status, mask);
      }, button);
      node.append(card);
    }
    pager(node, offset, 20, more, (next) => listInquiries(next, status, mask));
  } catch {
    node.innerHTML = '<p role="alert">Could not load Team inquiries.</p><button id="retryInquiries">Retry</button>';
    if (node.isConnected) click("retryInquiries", () => listInquiries(offset, status, mask));
  } finally {
    node.inert = false;
    node.removeAttribute("aria-busy");
  }
}
async function listAudit(offset, mask = false, onRows = null) {
  const node = $("auditLog");
  if (!node) return;
  try {
    const { items, more } = await api("admin/audit?offset=" + offset);
    if (!node.isConnected) return;
    if (onRows) onRows(items);
    if (offset && !items.length) return await listAudit(0, mask, onRows);
    node.textContent = items.length ? "" : "No admin actions recorded yet.";
    for (const entry of items) {
      const details = entry.details || {};
      const label = entry.action === "pro.grant" ? "Granted Pro" : entry.action === "pro.revoke" ? "Revoked Pro" : entry.action;
      const card = document.createElement("div");
      card.className = "item row";
      card.innerHTML = `<div>
        <strong>${esc(label)}</strong> · <small>${esc(new Date(entry.created_at).toLocaleString())}</small>
        <div><small>Actor: ${esc(maskEmail(entry.actor_email, mask))} · Target: ${esc(maskEmail(details.target_email, mask) || details.target_user_id || "—")}</small></div>
        ${details.reason ? `<small>Reason: ${esc(details.reason)}</small>` : ""}
      </div>`;
      node.append(card);
    }
    pager(node, offset, 20, more, (next) => listAudit(next, mask, onRows));
  } catch {
    node.innerHTML = '<p role="alert">Could not load audit log.</p><button id="retryAudit">Retry</button>';
    if (node.isConnected) click("retryAudit", () => listAudit(offset, mask, onRows));
  }
}
function accessRow(parent, title, detail, actions) {
  const row = document.createElement("section");
  row.className = "item row";
  row.innerHTML = `<div><strong>${esc(title)}</strong><br><small>${esc(detail)}</small></div><div class="actions"></div>`;
  for (const [label, action] of actions) {
    const button = document.createElement("button");
    button.textContent = label;
    button.onclick = () => run(action, button);
    row.lastElementChild.append(button);
  }
  parent.append(row);
}

async function spaces() {
  show("Workspaces", `<h1>Workspaces</h1><p>Invite existing users to read extracted pages from selected PDFs. Your other documents and chats remain private.</p>
    <form class="panel actions" id="createSpace"><label for="spaceName">New workspace</label><input id="spaceName" maxlength="80" required><button type="submit" class="primary">Create</button></form>
    <h2>Your workspaces and invitations</h2><div id="spaces"></div>`);
  const list = $("spaces");
  form("createSpace",async () => {
    const result = await api("workspaces","POST",{name:$("spaceName").value.trim()});
    if (list.isConnected) await workspace(result.id);
  });
  for (const w of await api("workspaces")) {
    const path = "workspaces/"+w.id;
    const actions = w.accepted ? [["Open",() => workspace(w.id)]] : [["Accept",async () => {
      await api(path+"/accept","POST");
      await workspace(w.id);
    }]];
    if (!w.owned) actions.push([w.accepted?"Leave":"Decline",async () => {
      if (w.accepted && !confirm("Leave this workspace?")) return;
      await api(path+"/members/"+me.id,"DELETE");
      await spaces();
    }]);
    accessRow(list,w.name,w.owned?"Owner":(w.accepted?"Reader":"Invitation")+" · "+w.owner,actions);
  }
  if (!list.children.length) list.textContent="Create a workspace or ask an owner to invite your registered email.";
}

async function workspace(id) {
  const view = ++viewVersion;
  const path = "workspaces/"+id, w = await api(path);
  if (view !== viewVersion) return;
  show("Workspaces", `<button id="spacesBack" class="plain">← Workspaces</button><h1>${esc(w.name)}</h1>
    <div id="management"></div><h2>Shared documents</h2><div id="sharedDocs"></div><section id="readerText" hidden class="panel"></section>`);
  click("spacesBack", spaces);
  const list=$("sharedDocs"), reader=$("readerText");
  let revision=0;
  async function read(d,page) {
    const turn=++revision;
    reader.hidden=false;
    reader.textContent="Reading…";
    try {
      const data=await api(path+"/documents/"+d.id+"/pages/"+page);
      if (!reader.isConnected || turn!==revision) return;
      reader.innerHTML=`<h3>${esc(data.filename)} · ${page} / ${d.page_count}</h3><div class="actions"><button id="earlier">Previous</button><button id="later">Next</button></div><article></article>`;
      reader.querySelector("article").textContent=data.content || "No text on this page.";
      $("earlier").disabled=page<=1;
      $("later").disabled=page>=d.page_count;
      click("earlier",()=>read(d,page-1));
      click("later",()=>read(d,page+1));
      reader.scrollIntoView({block:"start"});
    } catch(e) { if(turn===revision) reader.textContent=e.message; }
  }
  for(const d of w.documents) {
    const actions=[["Read",()=>read(d,1)]];
    if(w.owned) actions.push(["Stop sharing",async()=>{
      await api(path+"/documents/"+d.id,"DELETE");
      await workspace(id);
    }]);
    accessRow(list,d.filename,d.page_count+" pages",actions);
  }
  if (!list.children.length) list.textContent="No PDFs shared yet.";
  if (!w.owned) return;
  const available=(await libraryDocuments()).filter(d=>d.status==="ready"&&!w.documents.some(x=>x.id===d.id));
  if (!list.isConnected) return;
  $("management").innerHTML=`<form class="actions panel" id="invite"><label for="readerEmail">Reader email</label><input id="readerEmail" type="email" required><button type="submit">Invite in app</button></form>
    <p>Invitations appear under Workspaces. Accepted readers can read every PDF you add to this workspace.</p>
    <div id="readers"></div>
    <form class="actions panel" id="shareDoc"><label for="sharedId">Ready PDF</label><select id="sharedId">${options(available.map(d=>[d.id,d.filename]))}</select><button type="submit" ${available.length?"":"disabled"}>Share with readers</button></form>
    <button class="plain danger" id="removeSpace">Delete workspace</button>`;
  for(const m of w.members) accessRow($("readers"),m.email,m.accepted?"Reader":"Pending",[
    ["Remove",async()=>{await api(path+"/members/"+m.user_id,"DELETE");await workspace(id);}]
  ]);
  form("invite",async()=>{
    await api(path+"/members","POST",{email:$("readerEmail").value.trim()});
    await workspace(id);
  });
  form("shareDoc",async()=>{
    await api(path+"/documents/"+$("sharedId").value,"POST");
    await workspace(id);
  });
  click("removeSpace",async()=>{
    if(!confirm("Remove this workspace and all reader access? Your original PDFs will be kept."))return;
    await api(path,"DELETE");
    await spaces();
  });
}
window.addEventListener("pagehide", () => $("secret")?.remove());
run(boot);
