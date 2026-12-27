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
let avatarObjectUrl = null;
let cachedThreads = [];
let unreadNotifCount = 0;
let cachedNotifications = [];
let libraryViewMode = localStorage.getItem("documind-library-view") || "grid";
let sidebarCollapsed = localStorage.getItem("documind-sidebar") === "1";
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
const notifButton = $("notifButton"), notifMenu = $("notifMenu");
const commandDialog = $("commandDialog"), commandInput = $("commandInput"), commandResults = $("commandResults");
const sidebar = $("sidebar"), sidebarToggle = $("sidebarToggle");
function applySidebarState() {
  if (!sidebar || !sidebarToggle) return;
  sidebar.classList.toggle("collapsed", sidebarCollapsed);
  sidebarToggle.setAttribute("aria-expanded", String(!sidebarCollapsed));
  sidebarToggle.setAttribute("aria-label", sidebarCollapsed ? "Expand sidebar" : "Collapse sidebar");
}
if (sidebarToggle) {
  sidebarToggle.onclick = () => {
    sidebarCollapsed = !sidebarCollapsed;
    localStorage.setItem("documind-sidebar", sidebarCollapsed ? "1" : "0");
    applySidebarState();
  };
}
applySidebarState();
function closeAccountMenu() {
  accountMenu.hidden = true;
  accountButton.setAttribute("aria-expanded", "false");
}
function closeNotifMenu() {
  if (!notifMenu || !notifButton) return;
  notifMenu.hidden = true;
  notifButton.setAttribute("aria-expanded", "false");
}
accountButton.onclick = () => {
  if (!accountMenu.hidden) return closeAccountMenu();
  closeNotifMenu();
  closeMenu();
  closeHistoryDrawer?.();
  accountMenu.hidden = false;
  accountButton.setAttribute("aria-expanded", "true");
  $("accountProfile").focus();
};
if (notifButton) {
  notifButton.onclick = () => {
    if (!notifMenu.hidden) return closeNotifMenu();
    closeAccountMenu();
    closeMenu();
    closeHistoryDrawer?.();
    notifMenu.hidden = false;
    notifButton.setAttribute("aria-expanded", "true");
    run(loadNotifications);
  };
}
if ($("notifReadAll")) {
  click("notifReadAll", async () => {
    await api("notifications/read-all", "POST");
    cachedNotifications = cachedNotifications.map((n) => ({ ...n, is_read: true, read_at: n.read_at || new Date().toISOString() }));
    unreadNotifCount = 0;
    renderNotifications();
  });
}
function renderNotifications() {
  const badge = $("notifBadge"), list = $("notifList");
  if (!badge || !list) return;
  badge.hidden = unreadNotifCount <= 0;
  badge.textContent = unreadNotifCount > 99 ? "99+" : String(unreadNotifCount);
  list.replaceChildren();
  if (!cachedNotifications.length) {
    const empty = document.createElement("p");
    empty.className = "notif-empty";
    empty.textContent = "No notifications yet.";
    list.append(empty);
    return;
  }
  for (const item of cachedNotifications) {
    const isRead = Boolean(item.is_read || item.read_at);
    const row = document.createElement("div");
    row.className = "notif-item" + (isRead ? "" : " unread");
    const body = document.createElement("div");
    const msg = document.createElement("p");
    msg.textContent = item.title || item.message || item.body || "Notification";
    body.append(msg);
    if (item.body && item.title) {
      const sub = document.createElement("small");
      sub.textContent = item.body;
      body.append(sub);
    } else if (item.created_at) {
      const sub = document.createElement("small");
      sub.textContent = new Date(item.created_at).toLocaleString();
      body.append(sub);
    }
    row.append(body);
    if (!isRead && item.id) {
      const mark = document.createElement("button");
      mark.type = "button";
      mark.className = "plain";
      mark.textContent = "Read";
      mark.onclick = () => run(async () => {
        await api("notifications/" + encodeURIComponent(item.id) + "/read", "PATCH");
        item.is_read = true;
        item.read_at = new Date().toISOString();
        unreadNotifCount = Math.max(0, unreadNotifCount - 1);
        renderNotifications();
      }, mark);
      row.append(mark);
    }
    list.append(row);
  }
}
async function loadNotifications() {
  if (!tokens) return;
  try {
    const res = await api("notifications");
    const items = Array.isArray(res) ? res : (res.items || []);
    cachedNotifications = items;
    unreadNotifCount = typeof res.unread_count === "number"
      ? res.unread_count
      : items.filter((n) => !n.is_read && !n.read_at).length;
    renderNotifications();
  } catch {
    renderNotifications();
  }
}
let cmdTimer = null;
let cmdSelectedIndex = 0;
let cmdOptions = [];
let cmdReturnFocus = null;
let adminMode = false;
const adminSections = ["Dashboard", "Users", "Plans & Subscriptions",
  "Team Plan Inquiries", "Support Tickets", "Announcements", "Activity History"];
function navEntries() {
  if (adminMode && me?.role === "admin") {
    return [...adminSections.map(title => [title, () => admin(title)]),
      ["Switch to User Mode", exitAdmin]];
  }
  const entries = [
    ["Dashboard", () => dashboard()],
    ["Library", () => library()],
    ["Chat", () => chat()],
    ["Summaries", () => summaries()],
    ["Study Center", () => studyCenter()],
    ["Tools", () => tools()],
    ["Intelligence", () => intelligence()],
    ["Workspaces", () => spaces()],
    ["Favorites", () => favoritesView()],
    ["Recent", () => recentView()],
    ["Trash", () => trashView()],
    ["Plan & usage", () => billing()],
    ["Help & Support", () => supportCenter()],
  ];

  return entries;
}
function closeCommandPalette() {
  if (commandDialog?.open) {
    commandDialog.close();
    if (cmdReturnFocus?.isConnected) cmdReturnFocus.focus();
    cmdReturnFocus = null;
  }
}
function openCommandPalette() {
  if (!tokens || !me || !commandDialog) return;
  closeAccountMenu();
  closeNotifMenu();
  closeMenu();
  closeHistoryDrawer?.();
  if (!commandDialog.open) {
    cmdReturnFocus = document.activeElement;
    commandDialog.showModal();
  }
  commandInput.value = "";
  renderCommandResults("");
  commandInput.focus();
}
function highlightCommandOption(index) {
  cmdSelectedIndex = index;
  const nodes = commandResults.querySelectorAll(".command-option");
  nodes.forEach((n, i) => {
    n.classList.toggle("selected", i === index);
    n.setAttribute("aria-selected", String(i === index));
  });
  nodes[index]?.scrollIntoView({ block: "nearest" });
}
function addCommandGroup(title, items) {
  if (!items.length) return;
  const heading = document.createElement("div");
  heading.className = "command-group";
  heading.textContent = title;
  commandResults.append(heading);
  for (const item of items) {
    const idx = cmdOptions.length;
    cmdOptions.push(item);
    const b = document.createElement("button");
    b.type = "button";
    b.className = "command-option" + (idx === 0 ? " selected" : "");
    b.setAttribute("role", "option");
    b.setAttribute("aria-selected", String(idx === 0));
    const label = document.createElement("span");
    label.textContent = item.label;
    b.append(label);
    if (item.meta) {
      const small = document.createElement("small");
      small.textContent = item.meta;
      b.append(small);
    }
    b.onclick = () => {
      closeCommandPalette();
      run(item.action);
    };
    commandResults.append(b);
  }
}
async function renderCommandResults(rawQuery) {
  const q = rawQuery.trim();
  const ql = q.toLowerCase();
  commandResults.replaceChildren();
  cmdOptions = [];
  cmdSelectedIndex = 0;
  const navMatches = navEntries()
    .filter(([title]) => !ql || title.toLowerCase().includes(ql))
    .map(([title, fn]) => ({ label: title, meta: "Jump to", action: fn }));
  if (adminMode) {
    addCommandGroup("Admin navigation", navMatches);
    return;
  }
  if (!ql) {
    addCommandGroup("Quick navigation", [
      { label: "Upload PDF", meta: "Action", action: upload },
      ...navMatches,
      { label: "Profile", meta: "Account", action: () => profile() },
      { label: "Settings", meta: "Account", action: settings },
    ]);
    return;
  }
  try {
    const res = await api("search?q=" + encodeURIComponent(q));
    if (commandInput.value.trim() !== q) return;
    const docsFound = (res.documents || []).map((d) => ({
      label: d.filename,
      meta: d.page_count ? d.page_count + " pages" : "Document",
      action: () => d.status === "ready" ? openReader(d, null) : library(d.filename),
    }));
    const chatsFound = (res.conversations || []).map((c) => ({
      label: c.title,
      meta: "Conversation",
      action: () => chat(c.document_id || "", c.id),
    }));
    const foldersFound = (res.folders || []).map((f) => ({
      label: f.name,
      meta: f.kind === "chat" ? "Chat folder" : "Folder",
      action: () => f.kind === "chat" ? chat() : library("", 20, "all", f.id),
    }));
    const notesFound = (res.annotations || res.notes || []).map((a) => {
      const pNum = a.page_number || a.page || 1;
      return {
        label: (a.content || a.note || a.quote || a.snippet || "Note").slice(0, 80),
        meta: "Note · p. " + pNum,
        action: () => a.document_id ? openReader({ id: a.document_id, filename: a.filename || "Document", page_count: pNum }, null, pNum, "notes") : library(),
      };
    });
    addCommandGroup("Documents", docsFound);
    addCommandGroup("Conversations", chatsFound);
    addCommandGroup("Folders", foldersFound);
    addCommandGroup("Notes & bookmarks", notesFound);
    addCommandGroup("Navigation", navMatches);
  } catch {
    if (commandInput.value.trim() !== q) return;
    const files = await libraryDocuments().catch(() => []);
    const docsFound = files
      .filter((d) => d.filename.toLowerCase().includes(ql))
      .slice(0, 6)
      .map((d) => ({
        label: d.filename,
        meta: "Document",
        action: () => d.status === "ready" ? openReader(d, null) : library(d.filename),
      }));
    const chatsFound = cachedThreads
      .filter((c) => (c.title || "").toLowerCase().includes(ql))
      .slice(0, 5)
      .map((c) => ({ label: c.title, meta: "Conversation", action: () => chat(c.document_id || "", c.id) }));
    addCommandGroup("Documents", docsFound);
    addCommandGroup("Conversations", chatsFound);
    addCommandGroup("Navigation", navMatches);
  }
  if (!cmdOptions.length) {
    const empty = document.createElement("div");
    empty.className = "command-empty";
    empty.textContent = "No matching documents, chats, folders or notes.";
    commandResults.append(empty);
  }
}
if ($("commandButton")) $("commandButton").onclick = openCommandPalette;
if ($("closeCommand")) $("closeCommand").onclick = closeCommandPalette;
if (commandInput) {
  commandInput.oninput = () => {
    clearTimeout(cmdTimer);
    cmdTimer = setTimeout(() => renderCommandResults(commandInput.value), 160);
  };
  commandDialog.addEventListener("click", (e) => {
    if (e.target === commandDialog) closeCommandPalette();
  });
  commandDialog.addEventListener("close", () => {
    if (cmdReturnFocus?.isConnected) cmdReturnFocus.focus();
    cmdReturnFocus = null;
  });
  commandDialog.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      e.preventDefault();
      closeCommandPalette();
    } else if (e.key === "ArrowDown") {
      e.preventDefault();
      if (cmdOptions.length) highlightCommandOption((cmdSelectedIndex + 1) % cmdOptions.length);
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      if (cmdOptions.length) highlightCommandOption((cmdSelectedIndex - 1 + cmdOptions.length) % cmdOptions.length);
    } else if (e.key === "Enter" && cmdOptions[cmdSelectedIndex]) {
      e.preventDefault();
      const chosen = cmdOptions[cmdSelectedIndex];
      closeCommandPalette();
      run(chosen.action);
    }
  });
}
function dismissOutside(event) {
  if (!accountMenu.hidden && !$("accountControls").contains(event.target)) closeAccountMenu();
  if (notifMenu && !notifMenu.hidden && !$("notifWrap").contains(event.target)) closeNotifMenu();
}
document.addEventListener("pointerdown", dismissOutside);
document.addEventListener("focusin", dismissOutside);
document.addEventListener("keydown", (event) => {
  if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
    if (tokens && me) {
      event.preventDefault();
      if (commandDialog?.open) closeCommandPalette();
      else openCommandPalette();
    }
    return;
  }
  if (event.key === "Escape") {
    if (!accountMenu.hidden) {
      closeAccountMenu();
      accountButton.focus();
    } else if (notifMenu && !notifMenu.hidden) {
      closeNotifMenu();
      notifButton.focus();
    }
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
window.addEventListener("popstate", () => { closeAccountMenu(); closeNotifMenu(); closeCommandPalette(); closeMenu(); closeHistoryDrawer?.(); });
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
function formatBytes(bytes) {
  const n = Number(bytes || 0);
  if (n < 1024) return n + " B";
  if (n < 1048576) return (n / 1024).toFixed(1) + " KB";
  if (n < 1073741824) return (n / 1048576).toFixed(1) + " MB";
  return (n / 1073741824).toFixed(2) + " GB";
}
function setAccountInitial(name, url = null) {
  const slot = $("accountInitial");
  if (!slot) return;
  slot.replaceChildren();
  if (url) {
    const img = document.createElement("img");
    img.src = url;
    img.alt = "";
    img.className = "account-avatar-img";
    slot.append(img);
  } else {
    slot.textContent = Array.from(name || "?")[0].toUpperCase();
  }
}
async function refreshAvatar() {
  if (!tokens || !me) return;
  const name = me.name?.trim() || me.email;
  if (avatarObjectUrl) {
    URL.revokeObjectURL(avatarObjectUrl);
    avatarObjectUrl = null;
  }
  const dataUrl = me.avatar_data || me.avatar_url;
  if (dataUrl && /^(data:image\/(png|jpeg|webp);base64,|https?:\/\/)/i.test(dataUrl)) {
    setAccountInitial(name, dataUrl);
    return;
  }
  setAccountInitial(name, null);
}
function reset() {
  adminMode = false;
  for (const key of Object.keys(sessionStorage)) {
    if (key.startsWith("documind-draft:") || key === "dm_admin_mask") sessionStorage.removeItem(key);
  }
  $("accountMode").hidden = true;
  closeAccountMenu();
  closeNotifMenu();
  closeCommandPalette();
  closeMenu();
  closeHistoryDrawer?.();
  if (avatarObjectUrl) {
    URL.revokeObjectURL(avatarObjectUrl);
    avatarObjectUrl = null;
  }
  document.body.classList.remove("signed-in");
  if (sidebar) sidebar.hidden = true;
  if ($("headerUtils")) $("headerUtils").hidden = true;
  menuButton.hidden = true;
  $("pageTitle").textContent = "Workspace";
  $("drawerNav").replaceChildren();
  recentPage = null;
  cachedThreads = [];
  cachedNotifications = [];
  unreadNotifCount = 0;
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
  closeNotifMenu();
  closeCommandPalette();
  document.body.classList.remove("signed-in");
  if (sidebar) sidebar.hidden = true;
  if ($("headerUtils")) $("headerUtils").hidden = true;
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

const NAV_ICONS = {
  "Plans & Subscriptions": "M2 5h20v14H2zM2 10h20M5 15h5",
  Announcements: "M3 9v6h5l12 5V4L8 9H3M6 15l2 6h4l-2-5",
  "Support Tickets": "M4 13v-2a8 8 0 0 1 16 0v6a4 4 0 0 1-4 4h-4M4 12h4v6H4zM20 12h-4v6h4z",
  Overview: "M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z",
  Users: "M3 20v-2a6 6 0 0 1 12 0v2M13 7a4 4 0 1 1-8 0 4 4 0 1 1 8 0M17 4a4 4 0 0 1 0 7M17 13q5 1 5 7",
  "Team Plan Inquiries": "M2 5h20v14H2zM2 5l10 8 10-8",
  "Activity History": "M3 12a9 9 0 1 0 3-6L3 9m0-5v5h5M12 7v5l4 2",
  Analytics: "M18 20V10M12 20V4M6 20v-6",
  "Support Tickets": "M4 6h16v12H4zM4 10h16M8 14h4",
  Platform: "M12 3v3m0 12v3M3 12h3m12 0h3M5.6 5.6l2.1 2.1m8.6 8.6 2.1 2.1M18.4 5.6l-2.1 2.1M7.7 16.3l-2.1 2.1M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8z",
  "Switch to User Mode": "M4 7h16l-4-4M20 17H4l4 4",
  Dashboard: "M3 12 12 3l9 9M5 10v10h14V10",
  Library: "M4 5a2 2 0 0 1 2-2h12a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2zM8 7h8M8 11h8M8 15h5",
  Chat: "M21 11a9 9 0 0 1-9 9H3l2-4a9 9 0 1 1 16-5z",
  Summaries: "M4 6h16M4 12h12M4 18h8",
  "Study Center": "M22 10v6M2 10l10-5 10 5-10 5zM6 12v5c0 1.7 2.7 3 6 3s6-1.3 6-3v-5",
  Tools: "M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.7-3.7a6 6 0 0 1-7.9 7.9l-6.9 6.9a2.1 2.1 0 0 1-3-3l6.9-6.9a6 6 0 0 1 7.9-7.9z",
  Intelligence: "M12 2 2 7l10 5 10-5-10-5zM2 17l10 5 10-5M2 12l10 5 10-5",
  Workspaces: "M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2M9 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8M23 21v-2a4 4 0 0 0-3-3.87",
  Favorites: "M12 2l3.09 6.26L22 9.27l-5 4.87 1.18 6.88L12 17.77l-6.18 3.25L7 14.14 2 9.27l6.91-1.01L12 2z",
  Recent: "M12 8v4l3 3M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0z",
  Trash: "M3 6h18M8 6V4h8v2M19 6l-1 14H6L5 6",
  "Plan & usage": "M18 20V10M12 20V4M6 20v-6",
  "Help & Support": "M4 13v-2a8 8 0 0 1 16 0v6a4 4 0 0 1-4 4h-4M4 12h4v6H4zM20 12h-4v6h4z",
  Admin: "M12 2l7 4v6c0 5-3.5 9-7 10-3.5-1-7-5-7-10V6l7-4z",
};
function navIconSvg(title) {
  const d = NAV_ICONS[title] || NAV_ICONS.Library;
  return `<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${d}"/></svg>`;
}
let platformBannerText = "";
let platformBannerDismissed = false;
function renderPlatformBanner() {
  const existing = document.getElementById("platformBanner");
  if (existing) existing.remove();
  if (!platformBannerText || platformBannerDismissed || !main) return;
  const bar = document.createElement("div");
  bar.id = "platformBanner";
  bar.className = "platform-banner no-print";
  bar.setAttribute("role", "status");
  bar.setAttribute("aria-live", "polite");
  const msg = document.createElement("span");
  msg.className = "platform-banner-text";
  msg.textContent = platformBannerText;
  const dismiss = document.createElement("button");
  dismiss.type = "button";
  dismiss.className = "plain platform-banner-dismiss";
  dismiss.setAttribute("aria-label", "Dismiss announcement");
  dismiss.textContent = "×";
  dismiss.onclick = () => {
    platformBannerDismissed = true;
    bar.remove();
  };
  bar.append(msg, dismiss);
  main.prepend(bar);
}
async function loadPlatformBanner() {
  try {
    const res = await api("platform/banner");
    const next = String(res?.announcement || "").trim();
    if (next !== platformBannerText) {
      platformBannerText = next;
      platformBannerDismissed = false;
    }
    renderPlatformBanner();
  } catch {
    // Fail silently if endpoint is unavailable or empty.
  }
}
async function start() {
  if (!tokens) return auth(false);
  me = await api("auth/me");
  const name = me.name?.trim() || me.email;
  $("accountName").textContent = $("accountFullName").textContent = name;
  setAccountInitial(name, null);
  $("accountEmail").textContent = me.email;
  $("accountRole").textContent = me.role;
  account.hidden = true;
  $("accountControls").hidden = false;
  if ($("headerUtils")) $("headerUtils").hidden = false;
  if (sidebar) sidebar.hidden = false;
  document.body.classList.add("signed-in");
  menuButton.hidden = false;
  applySidebarState();
  $("accountMode").hidden = me.role !== "admin";
  click("accountMode", () => {
    closeAccountMenu();
    return adminMode ? exitAdmin() : admin();
  });
  renderNavigation(false);
  run(loadNotifications);
  run(refreshAvatar);
  run(loadPlatformBanner);
  await dashboard();
}
function exitAdmin() {
  renderNavigation(false);
  return dashboard();
}
function renderNavigation(isAdmin) {
  adminMode = isAdmin && me?.role === "admin";
  $("accountMode").textContent = adminMode ? "Switch to User Mode" : "Switch to Admin Panel";
  sidebar.setAttribute("aria-label", adminMode ? "Admin navigation" : "Workspace navigation");
  $("headerUtils").hidden = adminMode;
  const links = navEntries();
  nav.replaceChildren();
  $("drawerNav").replaceChildren();
  for (const [title, fn] of links) {
    const desk = document.createElement("button");
    desk.type = "button";
    desk.innerHTML = navIconSvg(title) + `<span>${esc(title)}</span>`;
    desk.title = title;
    desk.onclick = () => {
      closeMenu();
      closeHistoryDrawer?.();
      run(() => fn(), desk);
    };
    nav.append(desk);
    const mob = document.createElement("button");
    mob.type = "button";
    mob.textContent = title;
    mob.onclick = () => {
      closeMenu();
      closeHistoryDrawer?.();
      run(() => fn(), mob);
    };
    $("drawerNav").append(mob);
  }
}
function show(title, html) {
  if (adminMode && !adminSections.includes(title) && !["Profile", "Settings"].includes(title)) {
    renderNavigation(false);
  }
  closeAccountMenu();
  closeNotifMenu();
  closeMenu();
  closeHistoryDrawer?.();
  clearStudyExamTimer();
  currentTitle = title === "Plan" ? "Plan & usage" : title;
  $("pageTitle").textContent = currentTitle;
  recentPage = null;
  viewVersion++;
  for (const b of [...nav.children, ...$("drawerNav").children]) {
    const active = b.textContent.trim() === currentTitle;
    b.classList.toggle("active", active);
    if (active) b.setAttribute("aria-current", "page");
    else b.removeAttribute("aria-current");
  }
  main.innerHTML = html;
  renderPlatformBanner();
  scrollTo(0, 0);
}
function pct(value, max) {
  const m = Math.max(1, Number(max || 0));
  return Math.min(100, Math.round((Number(value || 0) * 100) / m));
}
async function dashboard() {
  if (adminMode) renderNavigation(false);
  const firstName = (me?.name?.trim() || me?.email || "there").split(/\s+/)[0];
  show(
    "Dashboard",
    `<div class="dash-hero">
       <div><span class="eyebrow">Workspace overview</span><h1>Welcome back, ${esc(firstName)}</h1></div>
       <button id="dashUpload" class="primary">＋ Upload PDF</button>
     </div>
     <div id="dashBody" aria-busy="true"><div class="panel" role="status"><progress></progress><p class="sub m-0">Loading your dashboard…</p></div></div>`,
  );
  click("dashUpload", upload);
  const active = viewVersion;
  const body = $("dashBody");
  let data = null;
  try {
    data = await api("dashboard");
  } catch {
    try {
      const [usageRes, files, threads] = await Promise.all([
        api("usage"),
        libraryDocuments(),
        api("chat").catch(() => []),
      ]);
      if (active !== viewVersion) return;
      cachedThreads = Array.isArray(threads) ? threads : [];
      const u = usageRes.usage || {};
      const a = usageRes.activity || {};
      const ready = files.filter((d) => !d.deleted_at);
      const continueDoc = [...ready]
        .filter((d) => d.status === "ready" && (d.last_opened_at || d.last_page))
        .sort((x, y) => String(y.last_opened_at || "").localeCompare(String(x.last_opened_at || "")))[0]
        || ready.find((d) => d.status === "ready")
        || null;
      data = {
        stats: {
          documents: ready.length,
          pages_indexed: ready.reduce((sum, d) => sum + Number(d.page_count || 0), 0),
          questions_asked: Number(u.questions_asked || 0),
          storage_bytes: Number(a.storage_bytes || 0),
        },
        usage: {
          documents_processed: Number(u.documents_processed || 0),
          monthly_documents: Number(u.monthly_documents || 1),
          questions_asked: Number(u.questions_asked || 0),
          monthly_questions: Number(u.monthly_questions || u.fair_use || 1),
          storage_bytes: Number(a.storage_bytes || 0),
          stored_mb: Number(u.stored_mb || 1),
          tokens_used: Number(a.budget_tokens || 0),
          monthly_tokens: Number(u.monthly_tokens || 1),
          plan_name: u.name || "Free",
        },
        continue_reading: continueDoc,
        favorites: ready.filter((d) => d.is_favorite).slice(0, 6),
        recent_documents: ready.slice(0, 5),
        recent_conversations: cachedThreads.slice(0, 5),
      };
    } catch {
      if (active !== viewVersion) return;
      body.removeAttribute("aria-busy");
      body.innerHTML = `<div class="panel" role="alert"><p>Could not load your dashboard right now.</p><button id="retryDash" class="primary">Retry</button></div>`;
      click("retryDash", dashboard);
      return;
    }
  }
  if (active !== viewVersion) return;
  body.removeAttribute("aria-busy");
  const st = data.stats || {};
  const u = data.usage || {};
  const totalDocs = Number(st.documents ?? st.documents_total ?? 0);
  const pagesIndexed = Number(st.pages ?? st.pages_indexed ?? 0);
  const questionsAsked = Number(st.questions ?? st.questions_asked ?? u.questions_asked ?? 0);
  const storageBytes = Number(st.storage_bytes ?? u.storage_bytes ?? 0);
  if (data.greeting_name && main.querySelector("h1")) {
    main.querySelector("h1").textContent = "Welcome back, " + String(data.greeting_name).split(/\s+/)[0];
  }
  const storedMb = Number(u.stored_mb || 1);
  const docsUsed = Number(u.documents_processed ?? totalDocs);
  const docsLimit = Number(u.monthly_documents || 1);
  const qUsed = Number(u.questions_asked ?? questionsAsked);
  const qLimit = Number(u.monthly_questions || u.fair_use || 1);
  const tokensUsed = Number(u.tokens_used ?? u.budget_tokens ?? 0);
  const tokensLimit = Number(u.monthly_tokens || 1);
  const cont = data.continue_reading || null;
  const favs = data.favorites || [];
  const recDocs = data.recent_documents || [];
  const recChats = data.recent_conversations || [];
  const metersHtml = `<div class="meters panel">
    <label>PDFs (${esc(docsUsed)} / ${esc(docsLimit)})<small>${pct(docsUsed, docsLimit)}% of monthly allowance</small><progress max="${Math.max(1, docsLimit)}" value="${Math.min(docsUsed, docsLimit)}"></progress></label>
    <label>Questions (${esc(qUsed)} / ${esc(qLimit)})<small>${pct(qUsed, qLimit)}% used</small><progress max="${Math.max(1, qLimit)}" value="${Math.min(qUsed, qLimit)}"></progress></label>
    <label>Storage (${esc(formatBytes(storageBytes))} / ${esc(storedMb)} MB)<small>${pct(storageBytes / 1048576, storedMb)}% used</small><progress max="${Math.max(1, Math.round(storedMb * 100))}" value="${Math.round((storageBytes / 1048576) * 100)}"></progress></label>
    <label>Tokens (${tokensUsed.toLocaleString()} / ${tokensLimit.toLocaleString()})<small>${pct(tokensUsed, tokensLimit)}% used</small><progress max="${Math.max(1, tokensLimit)}" value="${Math.min(tokensUsed, tokensLimit)}"></progress></label>
  </div>`;
  const quickHtml = `<div class="quick-actions">
    <button type="button" class="quick-action" id="qaUpload"><strong>Upload PDF</strong><small>Add &amp; index documents</small></button>
    <button type="button" class="quick-action" id="qaChat"><strong>Ask AI Chat</strong><small>Cited Q&amp;A across PDFs</small></button>
    <button type="button" class="quick-action" id="qaSum"><strong>Summaries</strong><small>Briefs &amp; key points</small></button>
    <button type="button" class="quick-action" id="qaStudy"><strong>Study Center</strong><small>Notes, exams &amp; flashcards</small></button>
    <button type="button" class="quick-action" id="qaTools"><strong>Document Tools</strong><small>Extract, quiz &amp; compare</small></button>
  </div>`;
  const continueHtml = cont
    ? `<section class="continue-card">
         <div>
           <span class="eyebrow">Continue reading</span>
           <h3>${esc(cont.filename)}</h3>
           <small>${Number(cont.page_count || 0)} pages · Last on page ${Number(cont.last_page || 1)}</small>
         </div>
         <button type="button" class="primary" id="resumeReading">Resume page ${Number(cont.last_page || 1)}</button>
       </section>`
    : "";
  const onboardHtml = totalDocs === 0 && !recDocs.length
    ? `<section class="onboarding-card">
         <h2>Get started with DocuMind AI</h2>
         <p>Upload your first PDF to unlock cited Q&amp;A, side-by-side split reading, summaries, flashcards, and instant search across pages.</p>
         <button type="button" class="primary" id="onboardUpload">Upload your first PDF →</button>
       </section>`
    : "";
  const favHtml = favs.length
    ? `<section class="panel"><div class="row"><h2 class="m-0">Favorites</h2><button type="button" class="plain" id="dashAllFavs">View all</button></div>
         <div class="fav-strip mt-3">${favs.map((d, i) => `<button type="button" class="fav-chip" id="dfav${i}">★ ${esc(d.filename)}</button>`).join("")}</div>
       </section>`
    : "";
  body.innerHTML = `
    <div class="dash-stats">
      <div class="stat"><small>Documents</small><b>${esc(totalDocs)}</b></div>
      <div class="stat"><small>Pages indexed</small><b>${esc(pagesIndexed)}</b></div>
      <div class="stat"><small>Questions asked</small><b>${esc(questionsAsked)}</b></div>
      <div class="stat"><small>Storage used</small><b>${esc(formatBytes(storageBytes))}</b></div>
    </div>
    ${onboardHtml}
    ${continueHtml}
    ${quickHtml}
    ${metersHtml}
    ${favHtml}
    <div class="dash-grid">
      <section class="panel">
        <div class="row"><h2 class="m-0">Recent documents</h2><button type="button" class="plain" id="dashAllDocs">Open library</button></div>
        <div id="dashRecDocs"></div>
      </section>
      <section class="panel">
        <div class="row"><h2 class="m-0">Recent conversations</h2><button type="button" class="plain" id="dashAllChats">Open chat</button></div>
        <div id="dashRecChats"></div>
      </section>
      <section class="panel"><h2>Recent activity</h2><div id="dashActivity"></div></section>
      <section class="panel"><h2>Continue learning</h2><div id="dashStudy" role="status">Loading study progress…</div></section>
    </div>`;
  click("qaUpload", upload);
  click("qaChat", () => chat());
  click("qaSum", () => summaries());
  click("qaStudy", () => studyCenter());
  click("qaTools", tools);
  if ($("onboardUpload")) click("onboardUpload", upload);
  if ($("resumeReading") && cont) click("resumeReading", () => openReader(cont, null, Number(cont.last_page || 1)));
  if ($("dashAllFavs")) click("dashAllFavs", favoritesView);
  click("dashAllDocs", () => library());
  click("dashAllChats", () => chat());
  favs.forEach((d, i) => click("dfav" + i, () => d.status === "ready" ? openReader(d, null) : library(d.filename)));
  const docsBox = $("dashRecDocs");
  if (!recDocs.length) {
    docsBox.innerHTML = '<p class="sub mt-3 mb-0">No documents yet. Upload a PDF to begin.</p>';
  } else {
    for (const d of recDocs) {
      const row = document.createElement("div");
      row.className = "dash-list-item";
      row.innerHTML = `<div><strong>${esc(d.filename)}</strong><small>${Number(d.page_count || 0)} pages · ${esc(d.status || "ready")}</small></div><div class="actions"></div>`;
      if (d.status === "ready") {
        const readBtn = document.createElement("button");
        readBtn.type = "button";
        readBtn.textContent = "Read";
        readBtn.onclick = () => openReader(d, null, Number(d.last_page || 1));
        const chatBtn = document.createElement("button");
        chatBtn.type = "button";
        chatBtn.className = "plain";
        chatBtn.textContent = "Chat";
        chatBtn.onclick = () => run(() => chat(d.id), chatBtn);
        row.lastElementChild.append(readBtn, chatBtn);
      }
      docsBox.append(row);
    }
  }
  const chatsBox = $("dashRecChats");
  if (!recChats.length) {
    chatsBox.innerHTML = '<p class="sub mt-3 mb-0">No conversations yet. Ask a question about your PDFs.</p>';
  } else {
    for (const c of recChats) {
      const row = document.createElement("div");
      row.className = "dash-list-item";
      row.innerHTML = `<div><strong>${esc(c.title || "Untitled chat")}</strong><small>${c.is_pinned ? "Pinned · " : ""}${esc(c.updated_at ? c.updated_at.slice(0, 10) : "Recent")}</small></div>`;
      const openBtn = document.createElement("button");
      openBtn.type = "button";
      openBtn.textContent = "Open";
      openBtn.onclick = () => run(() => chat(c.document_id || "", c.id), openBtn);
      row.append(openBtn);
      chatsBox.append(row);
    }
  }
  const activity = $("dashActivity"), study = $("dashStudy");
  const events = [
    ...recDocs.map(d => [d.last_opened_at || d.created_at, (d.last_opened_at ? "Opened " : "Uploaded ") + d.filename]),
    ...recChats.map(c => [c.updated_at, "Updated chat · " + (c.title || "Untitled chat")]),
  ];
  function drawActivity() {
    activity.replaceChildren();
    const recent = events.filter(([date]) => Number.isFinite(Date.parse(date)))
      .sort(([a], [b]) => Date.parse(b) - Date.parse(a)).slice(0, 5);
    if (!recent.length) activity.textContent = "Your reading, chats and study activity will appear here.";
    for (const [date, label] of recent) {
      const row = document.createElement("div");
      row.className = "dash-list-item";
      const item = document.createElement("div");
      const title = document.createElement("strong");
      title.textContent = label;
      const time = document.createElement("small");
      time.textContent = new Date(date).toLocaleString();
      item.append(title, time);
      row.append(item);
      activity.append(row);
    }
  }
  drawActivity();
  try {
    const overview = await api("study/overview");
    if (active !== viewVersion || !study.isConnected) return;
    const latest = overview.recent_materials?.[0];
    for (const m of overview.recent_materials || []) events.push([m.created_at, "Saved " + m.title]);
    drawActivity();
    const label = document.createElement("p");
    label.textContent = latest?.title || (overview.due_cards ? overview.due_cards + " flashcards due" : "Create your first study guide.");
    const resume = document.createElement("button");
    resume.id = "resumeStudy";
    resume.type = "button";
    resume.textContent = latest ? "Resume study" : overview.due_cards ? "Review flashcards" : "Create guide";
    resume.onclick = () => run(() => studyCenter(latest ? "overview" : overview.due_cards ? "flashcards" : "notes", latest?.id), resume);
    study.replaceChildren(label, resume);
  } catch {
    study.textContent = "Study progress is unavailable. Open Study Center to try again.";
  }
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
function favoritesView() {
  return library("", 20, "favorites");
}
function recentView() {
  return library("", 20, "recent");
}
function trashView() {
  return library("", 20, "trash");
}
function parseTags(raw) {
  return String(raw || "")
    .split(",")
    .map((t) => t.trim())
    .filter(Boolean)
    .slice(0, 12);
}
async function library(query = "", visible = 20, mode = "all", activeFolder = "") {
  const isTrash = mode === "trash";
  const isFav = mode === "favorites";
  const isRecent = mode === "recent";
  const titleMap = { all: "Library", favorites: "Favorites", recent: "Recent", trash: "Trash" };
  const headingMap = { all: "Document library", favorites: "Favorite documents", recent: "Recently opened", trash: "Trash" };
  show(
    titleMap[mode] || "Library",
    `<div class="row"><h1>${esc(headingMap[mode] || "Document library")}</h1>
       <div class="actions">
         ${isTrash ? "" : '<button id="toggleSelect" type="button">Select</button><button id="add" class="primary">＋ Upload PDF</button>'}
         ${isTrash ? '<button id="toggleSelect" type="button">Select</button>' : ""}
       </div>
     </div>
     ${isTrash ? '<div class="trash-notice" role="note">Items in Trash are retained for 30 days. Permanent deletion removes PDFs, text and vectors immediately. Account deletion overrides Trash retention.</div>' : ""}
     ${mode === "all" ? '<div id="library-stats"></div><div id="folderBar" class="folder-bar" aria-label="Folders"></div>' : ""}
     <div class="lib-toolbar">
       <input id="search" type="search" placeholder="Search your library" aria-label="Search your library">
       <select id="sortDocs" aria-label="Sort documents">
         <option value="newest">Newest</option>
         <option value="oldest">Oldest</option>
         <option value="name">Name</option>
         <option value="pages">Pages</option>
         <option value="recent" ${isRecent ? "selected" : ""}>Recently opened</option>
       </select>
       <select id="catFilter" aria-label="Filter by category"><option value="">All categories</option></select>
       <select id="tagFilter" aria-label="Filter by tag"><option value="">All tags</option></select>
       <div class="view-toggle" role="group" aria-label="Layout view">
         <button type="button" id="viewGrid" class="${libraryViewMode === "grid" ? "active" : ""}" aria-pressed="${libraryViewMode === "grid"}">Grid</button>
         <button type="button" id="viewList" class="${libraryViewMode === "list" ? "active" : ""}" aria-pressed="${libraryViewMode === "list"}">List</button>
       </div>
     </div>
     <div id="bulkBar" class="bulk-bar" hidden role="region" aria-label="Bulk actions"></div>
     <div id="library-status" aria-live="polite">Loading documents…</div>
     <div id="list" aria-busy="true"><div class="item" aria-hidden="true"><progress></progress></div></div>`,
  );
  if ($("add")) click("add", upload);
  const active = viewVersion;
  const search = $("search");
  const status = $("library-status");
  const list = $("list");
  search.value = query;
  let folders = [];
  let selecting = false;
  const selectedIds = new Set();
  const drawUsage = (u) => {
    if (!$("library-stats")) return;
    $("library-stats").innerHTML = stats([
      ["PDFs this month", u.documents_processed + " / " + u.monthly_documents],
      ["Pages", u.pages_processed],
      ["Questions", u.questions_asked],
    ]);
  };
  const reload = () => {
    if (active === viewVersion) return library(search.value, visible, mode, activeFolder);
  };
  let files;
  try {
    const fetchDocs = isTrash
      ? api("documents?trashed=true").catch(async () => (await libraryDocuments()).filter((d) => d.deleted_at))
      : libraryDocuments();
    const tasks = [fetchDocs];
    if (mode === "all") {
      tasks.push(api("usage").catch(() => null));
      tasks.push(api("folders?kind=document").catch(() => []));
    }
    const [documents, usageRes, folderRes] = await Promise.all(tasks);
    if (active !== viewVersion) return;
    if (usageRes?.usage) drawUsage(usageRes.usage);
    files = Array.isArray(documents) ? documents : [];
    if (!isTrash) files = files.filter((d) => !d.deleted_at);
    folders = Array.isArray(folderRes) ? folderRes : (folderRes?.items || []);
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

  const categories = [...new Set(files.map((d) => d.category).filter(Boolean))].sort();
  const tags = [...new Set(files.flatMap((d) => Array.isArray(d.tags) ? d.tags : []).filter(Boolean))].sort();
  $("catFilter").innerHTML = options([["", "All categories"], ...categories.map((c) => [c, c[0].toUpperCase() + c.slice(1)])], "");
  $("tagFilter").innerHTML = options([["", "All tags"], ...tags.map((t) => [t, "#" + t])], "");

  function renderFolders() {
    const bar = $("folderBar");
    if (!bar) return;
    bar.replaceChildren();
    const allBtn = document.createElement("button");
    allBtn.type = "button";
    allBtn.className = "folder-chip" + (!activeFolder ? " active" : "");
    allBtn.textContent = "All files";
    allBtn.onclick = () => { activeFolder = ""; renderFolders(); draw(); };
    bar.append(allBtn);
    const byParent = new Map();
    for (const f of folders) {
      const key = f.parent_id || "";
      if (!byParent.has(key)) byParent.set(key, []);
      byParent.get(key).push(f);
    }
    const ordered = [];
    function walk(parent, depth) {
      for (const f of byParent.get(parent) || []) {
        ordered.push({ ...f, depth });
        walk(f.id, depth + 1);
      }
    }
    walk("", 0);
    for (const f of ordered) {
      const chip = document.createElement("span");
      chip.className = "folder-chip" + (activeFolder === f.id ? " active" : "");
      const openBtn = document.createElement("button");
      openBtn.type = "button";
      openBtn.className = "plain";
      openBtn.textContent = (f.depth > 0 ? "↳ " : "") + f.name;
      openBtn.onclick = () => { activeFolder = f.id; renderFolders(); draw(); };
      chip.append(openBtn);
      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "folder-del";
      delBtn.setAttribute("aria-label", "Delete folder " + f.name);
      delBtn.textContent = "×";
      delBtn.onclick = () => run(async () => {
        if (!confirm("Delete folder \"" + f.name + "\"? Documents inside will stay in your library.")) return;
        await api("folders/" + encodeURIComponent(f.id), "DELETE");
        folders = folders.filter((x) => x.id !== f.id && x.parent_id !== f.id);
        if (activeFolder === f.id) activeFolder = "";
        renderFolders();
        draw();
      }, delBtn);
      chip.append(delBtn);
      bar.append(chip);
    }
    const addBtn = document.createElement("button");
    addBtn.type = "button";
    addBtn.className = "folder-chip";
    addBtn.id = "newFolderBtn";
    addBtn.textContent = "＋ New folder";
    addBtn.onclick = () => openFolderDialog();
    bar.append(addBtn);
  }
  function openFolderDialog() {
    const dlg = document.createElement("dialog");
    dlg.className = "dialog-card";
    dlg.setAttribute("aria-labelledby", "newFolderHeading");
    dlg.innerHTML = `<form id="newFolderForm"><h2 id="newFolderHeading">New folder</h2>
      <label for="folderNameInput">Folder name</label><input id="folderNameInput" maxlength="60" required>
      <label for="folderParentSelect">Parent folder (optional)</label>
      <select id="folderParentSelect">${options([["", "None (top-level)"], ...folders.map((f) => [f.id, f.name])], activeFolder)}</select>
      <div class="actions mt-4"><button type="button" id="cancelFolder">Cancel</button><button type="submit" class="primary">Create folder</button></div></form>`;
    document.body.append(dlg);
    dlg.querySelector("#cancelFolder").onclick = () => dlg.close();
    dlg.onclose = () => dlg.remove();
    dlg.querySelector("#newFolderForm").onsubmit = (e) => {
      e.preventDefault();
      run(async () => {
        const name = dlg.querySelector("#folderNameInput").value.trim();
        const parent_id = dlg.querySelector("#folderParentSelect").value || null;
        const created = await api("folders", "POST", { name, kind: "document", parent_id });
        if (created?.id) folders.push(created);
        dlg.close();
        renderFolders();
        notify("Folder created.");
      });
    };
    dlg.showModal();
  }
  function openOrganizeDialog(d) {
    const dlg = document.createElement("dialog");
    dlg.className = "dialog-card";
    dlg.setAttribute("aria-labelledby", "orgHeading");
    dlg.innerHTML = `<form id="orgForm"><h2 id="orgHeading">Organize document</h2>
      <p class="sub m-0">${esc(d.filename)}</p>
      <label for="orgFolder">Folder</label>
      <select id="orgFolder">${options([["", "No folder"], ...folders.map((f) => [f.id, f.name])], d.folder_id || "")}</select>
      <label for="orgTags">Tags (comma-separated)</label>
      <input id="orgTags" maxlength="200" placeholder="finance, q4, contract" value="${esc((d.tags || []).join(", "))}">
      <label for="orgCat">Category</label>
      <select id="orgCat">${options(["", "academic", "finance", "legal", "technical", "report", "personal", "other"].map((c) => [c, c ? c[0].toUpperCase() + c.slice(1) : "Auto / none"]), d.category || "")}</select>
      <div class="actions mt-4"><button type="button" id="cancelOrg">Cancel</button><button type="submit" class="primary">Save</button></div></form>`;
    document.body.append(dlg);
    dlg.querySelector("#cancelOrg").onclick = () => dlg.close();
    dlg.onclose = () => dlg.remove();
    dlg.querySelector("#orgForm").onsubmit = (e) => {
      e.preventDefault();
      run(async () => {
        const payload = {
          folder_id: dlg.querySelector("#orgFolder").value || null,
          tags: parseTags(dlg.querySelector("#orgTags").value),
          category: dlg.querySelector("#orgCat").value || null,
        };
        await api("documents/" + d.id, "PATCH", payload);
        Object.assign(d, payload);
        dlg.close();
        draw();
        notify("Document updated.");
      });
    };
    dlg.showModal();
  }
  function renderBulkBar(matches) {
    const bar = $("bulkBar");
    if (!selecting && !selectedIds.size) {
      bar.hidden = true;
      bar.replaceChildren();
      return;
    }
    bar.hidden = false;
    bar.innerHTML = `<strong>${selectedIds.size} selected</strong>
      <button type="button" id="bulkAll">Select all (${matches.length})</button>
      ${isTrash
        ? '<button type="button" id="bulkRestore" class="primary">Restore</button><button type="button" id="bulkPurge" class="danger">Delete permanently</button>'
        : `<button type="button" id="bulkFav">★ Favorite</button>
           ${folders.length ? `<select id="bulkFolder" aria-label="Target folder">${options([["", "Move to folder…"], ...folders.map((f) => [f.id, f.name])])}</select><button type="button" id="bulkMove">Move</button>` : ""}
           <button type="button" id="bulkTrash">Move to Trash</button>`}
      <button type="button" id="bulkClear">Clear</button>`;
    click("bulkAll", () => {
      matches.forEach((d) => selectedIds.add(d.id));
      renderBulkBar(matches);
      draw();
    });
    click("bulkClear", () => {
      selectedIds.clear();
      selecting = false;
      $("toggleSelect").textContent = "Select";
      renderBulkBar(matches);
      draw();
    });
    const ids = [...selectedIds];
    if (!ids.length) return;
    if (isTrash) {
      click("bulkRestore", async () => {
        await api("documents/bulk", "POST", { ids, action: "restore" });
        selectedIds.clear();
        notify(ids.length + " document(s) restored.");
        await reload();
      });
      click("bulkPurge", async () => {
        if (!confirm("Permanently delete " + ids.length + " document(s), text and vectors immediately? This cannot be undone.")) return;
        await api("documents/bulk", "POST", { ids, action: "delete" });
        selectedIds.clear();
        notify(ids.length + " document(s) permanently deleted.");
        await reload();
      });
    } else {
      click("bulkFav", async () => {
        await api("documents/bulk", "POST", { ids, action: "favorite" });
        selectedIds.clear();
        notify(ids.length + " document(s) starred.");
        await reload();
      });
      if ($("bulkMove")) click("bulkMove", async () => {
        const fid = $("bulkFolder").value;
        if (!fid) return notify("Choose a folder first.");
        await api("documents/bulk", "POST", { ids, action: "move", folder_id: fid });
        selectedIds.clear();
        notify("Moved " + ids.length + " document(s).");
        await reload();
      });
      click("bulkTrash", async () => {
        if (!confirm("Move " + ids.length + " document(s) to Trash? You can restore them within 30 days.")) return;
        await api("documents/bulk", "POST", { ids, action: "trash" });
        selectedIds.clear();
        notify(ids.length + " document(s) moved to Trash.");
        await reload();
      });
    }
  }
  function getMatches() {
    const q = search.value.trim().toLowerCase();
    const cat = $("catFilter").value;
    const tag = $("tagFilter").value;
    let out = files.filter((d) => {
      if (isFav && !d.is_favorite) return false;
      if (activeFolder && d.folder_id !== activeFolder) return false;
      if (cat && d.category !== cat) return false;
      if (tag && !(Array.isArray(d.tags) && d.tags.includes(tag))) return false;
      if (q && !d.filename.toLowerCase().includes(q) && !(d.category || "").toLowerCase().includes(q) && !(d.tags || []).some((t) => t.toLowerCase().includes(q))) return false;
      return true;
    });
    const sort = $("sortDocs").value;
    out = [...out].sort((a, b) => {
      if (sort === "oldest") return String(a.created_at || "").localeCompare(String(b.created_at || ""));
      if (sort === "name") return String(a.filename || "").localeCompare(String(b.filename || ""));
      if (sort === "pages") return Number(b.page_count || 0) - Number(a.page_count || 0);
      if (sort === "recent") return String(b.last_opened_at || b.created_at || "").localeCompare(String(a.last_opened_at || a.created_at || ""));
      return String(b.created_at || "").localeCompare(String(a.created_at || ""));
    });
    return out;
  }
  const previews = new IntersectionObserver(entries => {
    for (const {target, isIntersecting} of entries) {
      if (!isIntersecting || !target.isConnected) continue;
      previews.unobserve(target);
      api("documents/" + target.dataset.thumb + "/pages/1?format=thumbnail", "GET", null, true)
        .then(response => response.blob()).then(blob => {
          if (!target.isConnected) return;
          const url = URL.createObjectURL(blob);
          target.onload = target.onerror = () => URL.revokeObjectURL(url);
          target.src = url;
        }).catch(() => { target.hidden = true; });
    }
  });
  function draw() {
    previews.disconnect();
    const matches = getMatches();
    const items = matches.slice(0, visible);
    list.className = libraryViewMode === "grid" && items.length ? "doc-grid" : "";
    renderBulkBar(matches);
    list.innerHTML =
      items
        .map((d) => {
          const progress = d.managed && indexing(d)
            ? `<div><progress aria-label="Pages indexed" value="${d.processed}" max="${d.page_count}"></progress> ${d.processed} / ${d.page_count} pages ${d.attempts > 1 ? "· retry " + (d.attempts - 1) : ""}</div>`
            : "";
          const metaBadges = [
            d.category ? `<span class="cat-badge">${esc(d.category)}</span>` : "",
            ...(Array.isArray(d.tags) ? d.tags.map((t) => `<span class="tag-chip">#${esc(t)}</span>`) : []),
          ].filter(Boolean).join("");
          const action = isTrash
            ? `<button class="primary" id="res${d.id}">Restore</button><button class="danger" id="perm${d.id}">Delete forever</button>`
            : d.status === "ready"
              ? `<button class="primary" id="rd${d.id}">Read</button><button id="c${d.id}">Chat</button><button id="s${d.id}">Summarize</button><button id="org${d.id}">Organize</button>`
              : d.managed
                ? `<button id="j${d.id}">${d.status === "failed" ? "Retry" : "Cancel"}</button>`
                : "";
          const chk = selecting ? `<input type="checkbox" class="doc-check" id="sel${d.id}" aria-label="Select ${esc(d.filename)}" ${selectedIds.has(d.id) ? "checked" : ""}>` : "";
          const star = !isTrash ? `<button type="button" class="star-btn ${d.is_favorite ? "is-fav" : ""}" id="fav${d.id}" aria-label="${d.is_favorite ? "Remove from favorites" : "Add to favorites"}" aria-pressed="${Boolean(d.is_favorite)}">${d.is_favorite ? "★" : "☆"}</button>` : "";
          return `<div class="item ${libraryViewMode === "grid" ? "" : "row"}">
            <div class="name">
              ${libraryViewMode === "grid" && !isTrash && d.status === "ready" && (!d.source_format || d.source_format === "pdf")
                ? `<img alt="" class="library-preview" data-thumb="${esc(d.id)}">` : ""}
              <div class="doc-card-head">
                <div class="flex items-start gap-2 min-w-0">${chk}<strong>${esc(d.filename)}</strong></div>
                ${star}
              </div>
              <small>${d.page_count} pages · ${esc((d.created_at || "").slice(0, 10))} &nbsp;</small>
              <span class="badge ${d.status === "failed" ? "failed" : ""}">${esc(d.status)}</span>
              ${d.last_page ? `<small> · p. ${Number(d.last_page)}</small>` : ""}
              ${metaBadges ? `<div class="tag-row">${metaBadges}</div>` : ""}
              ${progress}${d.error ? "<p>" + esc(d.error) + "</p>" : ""}
            </div>
            <div class="actions">${!isTrash && d.needs_index ? `<button id="repair${d.id}">Index for chat</button>` : ""}${action}${isTrash ? "" : `<button id="r${d.id}">Rename</button><button class="danger" id="d${d.id}">Delete</button>`}</div>
          </div>`;
        })
        .join("") ||
      '<div class="empty"><h3>' +
        (isTrash ? "Trash is empty" : isFav ? "No favorites yet" : files.length ? "No matching documents" : "Your library is ready") +
        "</h3><p>" +
        (isTrash ? "Deleted PDFs appear here for 30 days." : isFav ? "Star any PDF in your library to keep it close." : files.length ? "Try a different filter or filename." : "Add a PDF to start asking questions.") +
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
    list.querySelectorAll("[data-thumb]").forEach(img => previews.observe(img));
    for (const d of items) {
      if ($("repair" + d.id)) click("repair" + d.id, async () => {
        await api("intelligence/reindex/" + encodeURIComponent(d.id), "POST");
        invalidateLibrary();
        notify("Document indexed for chat.");
        if (list.isConnected) await reload();
      });
      if ($("sel" + d.id)) {
        $("sel" + d.id).onchange = (e) => {
          if (e.target.checked) selectedIds.add(d.id);
          else selectedIds.delete(d.id);
          renderBulkBar(matches);
        };
      }
      if ($("fav" + d.id)) {
        click("fav" + d.id, async () => {
          const nextFav = !d.is_favorite;
          await api("documents/" + d.id, "PATCH", { is_favorite: nextFav });
          d.is_favorite = nextFav;
          draw();
        });
      }
      if (isTrash) {
        click("res" + d.id, async () => {
          await api("documents/" + d.id + "/restore", "POST");
          notify("Document restored.");
          await reload();
        });
        click("perm" + d.id, async () => {
          if (confirm("Permanently delete " + d.filename + ", its text and vectors immediately? This cannot be undone.")) {
            await api("documents/" + d.id, "DELETE");
            await reload();
          }
        });
        continue;
      }
      if (d.status === "ready") {
        click("rd" + d.id, () => openReader(d, null, Number(d.last_page || 1)));
        click("c" + d.id, () => chat(d.id));
        click("s" + d.id, () => summaries(d.id));
        click("org" + d.id, () => openOrganizeDialog(d));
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
        if (confirm("Move " + d.filename + " to Trash? Items in Trash are retained for 30 days.")) {
          await api("documents/" + d.id + "/trash", "POST");
          await reload();
        }
      });
    }
  }
  $("toggleSelect").onclick = () => {
    selecting = !selecting;
    if (!selecting) selectedIds.clear();
    $("toggleSelect").textContent = selecting ? "Done selecting" : "Select";
    draw();
  };
  $("viewGrid").onclick = () => {
    libraryViewMode = "grid";
    localStorage.setItem("documind-library-view", "grid");
    $("viewGrid").classList.add("active"); $("viewGrid").setAttribute("aria-pressed", "true");
    $("viewList").classList.remove("active"); $("viewList").setAttribute("aria-pressed", "false");
    draw();
  };
  $("viewList").onclick = () => {
    libraryViewMode = "list";
    localStorage.setItem("documind-library-view", "list");
    $("viewList").classList.add("active"); $("viewList").setAttribute("aria-pressed", "true");
    $("viewGrid").classList.remove("active"); $("viewGrid").setAttribute("aria-pressed", "false");
    draw();
  };
  search.oninput = () => { visible = 20; draw(); };
  $("sortDocs").onchange = $("catFilter").onchange = $("tagFilter").onchange = () => { visible = 20; draw(); };
  renderFolders();
  draw();
  const pending = () => !isTrash && files.some((d) => d.managed && indexing(d));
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
      files = next.filter((d) => !d.deleted_at);
      draw();
      if (pending()) {
        setTimeout(poll, 3000);
      } else if (mode === "all") {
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
    `<div class="row"><h1>Upload PDFs</h1><button id="backToLib" type="button" class="plain">← Back to library</button></div>
     <form class="panel" id="fileform">
       <p>${esc(u.name)} plan · ${u.max_pages == null ? "Unlimited pages" : "up to " + u.max_pages + " pages"} · ${u.max_mb} MB per upload</p>
       <div id="dropZone" class="drop-zone">
         <p class="m-0"><strong>Drag &amp; drop one or more PDFs here</strong></p>
         <label for="upload" class="sub">Or choose files from your device (unlocked PDFs; English scans use OCR).</label>
         <input type="file" id="upload" accept="application/pdf" multiple>
       </div>
       <div id="uploadQueue" class="upload-queue" aria-live="polite"></div>
       <p class="sub mt-4">Files and text are stored in Neon. Check answers against the original PDF. Duplicate files are flagged automatically.</p>
       <div class="actions"><button type="submit" id="startUpload" class="primary" disabled>Add to library</button></div>
       <p role="status" id="progress"></p>
     </form>`,
  );
  click("backToLib", () => library());
  let queued = [];
  const zone = $("dropZone"), fileInput = $("upload"), queueEl = $("uploadQueue"), startBtn = $("startUpload");
  function renderQueue() {
    queueEl.replaceChildren();
    startBtn.disabled = !queued.length;
    queued.forEach((entry, i) => {
      const card = document.createElement("div");
      card.className = "upload-queue-item" + (entry.duplicate ? " dup" : "");
      card.innerHTML = `<div class="upload-queue-head"><strong>${esc(entry.file.name)}</strong><small>${formatBytes(entry.file.size)}</small></div>
        <div class="sub">${esc(entry.status)}</div>
        ${entry.pct != null ? `<progress max="100" value="${entry.pct}"></progress>` : ""}`;
      if (entry.state === "queued") {
        const rm = document.createElement("button");
        rm.type = "button";
        rm.className = "plain";
        rm.textContent = "Remove";
        rm.onclick = () => { queued.splice(i, 1); renderQueue(); };
        card.firstElementChild.append(rm);
      }
      queueEl.append(card);
    });
  }
  function addFiles(fileList) {
    for (const file of fileList) {
      if (file.type !== "application/pdf" && !file.name.toLowerCase().endsWith(".pdf")) {
        notify("Skipped " + file.name + " (not a PDF).");
        continue;
      }
      queued.push({ file, status: "Ready to upload", state: "queued", pct: null, duplicate: false });
    }
    renderQueue();
  }
  fileInput.onchange = () => {
    addFiles(fileInput.files || []);
    fileInput.value = "";
  };
  for (const evt of ["dragenter", "dragover"]) {
    zone.addEventListener(evt, (e) => { e.preventDefault(); zone.classList.add("drag-over"); });
  }
  for (const evt of ["dragleave", "drop"]) {
    zone.addEventListener(evt, (e) => { e.preventDefault(); zone.classList.remove("drag-over"); });
  }
  zone.addEventListener("drop", (e) => addFiles(e.dataTransfer?.files || []));

  form("fileform", async () => {
    if (!queued.length) throw Error("Choose at least one PDF.");
    let uploadedCount = 0;
    let dupCount = 0;
    for (const entry of queued) {
      if (entry.state === "done") continue;
      const file = entry.file;
      if (!file.size) { entry.status = "Error: empty PDF."; entry.state = "error"; renderQueue(); continue; }
      if (file.size > u.max_mb * 1048576) { entry.status = "Exceeds plan upload limit (" + u.max_mb + " MB)."; entry.state = "error"; renderQueue(); continue; }
      entry.state = "uploading";
      entry.status = "Uploading…";
      entry.pct = 10;
      renderQueue();
      try {
        let result;
        if (file.size <= 4 * 1048576) {
          const data = new FormData();
          data.append("file", file);
          result = await api("documents", "POST", data);
          entry.pct = 100;
        } else {
          const hash = await crypto.subtle.digest("SHA-256", await file.arrayBuffer());
          const checksum = Array.from(new Uint8Array(hash), (b) => b.toString(16).padStart(2, "0")).join("");
          const job = await api("documents/uploads", "POST", { name: file.name, size: file.size, checksum });
          const path = "documents/uploads/" + job.id;
          try {
            for (let i = 0; i < file.size; i += job.part_size) {
              const part = await api(path + "/" + i, "POST", file.slice(i, i + job.part_size), false, true, { "X-Upload-Ticket": job.ticket });
              entry.pct = Math.round((part.received * 100) / file.size);
              entry.status = "Uploaded " + entry.pct + "%";
              renderQueue();
            }
            result = await api(path, "POST");
          } catch (e) {
            await api(path, "DELETE").catch(() => {});
            throw e;
          }
        }
        entry.state = "done";
        uploadedCount++;
        if (result?.duplicate_of) {
          dupCount++;
          entry.duplicate = true;
          const dupLabel = typeof result.duplicate_of === "object"
            ? (result.duplicate_of.filename || result.duplicate_of.id)
            : (result.duplicate_filename || result.duplicate_of);
          entry.status = "Duplicate detected — matches an existing document (" + dupLabel + "). Queued for indexing.";
        } else {
          entry.status = "Queued for indexing";
        }
      } catch (err) {
        entry.state = "error";
        entry.status = err.message;
        limitPrompt(err);
      }
      renderQueue();
    }
    if (uploadedCount && !dupCount) {
      notify(uploadedCount + " PDF(s) queued for indexing.");
      await library();
    } else if (uploadedCount && dupCount) {
      notify(uploadedCount + " uploaded (" + dupCount + " duplicate warning).");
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
function showEvidence(node, status) {
  const labels = {supported:"Supported by excerpts", partial:"Partial support", unsupported:"No matching evidence"};
  if (!Object.hasOwn(labels,status)) return;
  const badge = document.createElement("small");
  badge.className = "badge";
  badge.textContent = labels[status];
  badge.title = "Estimated by comparing answer text with cited passages.";
  node.append(badge);
}
function openCitation(ref) {
  openReader(
    { id: ref.document_id, filename: ref.document, page_count: ref.page },
    ref,
    ref.page,
    "chat",
  );
}
function openReader(doc, ref = null, startPage = 1, initialSideTab = "chat") {
  const view = viewVersion;
  const docId = ref?.document_id || doc.id;
  const docName = ref?.document || doc.filename || "Document";
  const format = ref?.source_format || doc.source_format;
  const imported = format ? format !== "pdf" : /\.(docx|pptx|csv|xlsx|txt|md|png|jpe?g|html?)$/i.test(docName);
  let textView = imported;
  const citedPage = ref?.page || null;
  let page = Math.max(1, Number(citedPage || startPage || doc.last_page || 1));
  let count = Math.max(page, Number(doc.page_count || page));
  let rotation = 0;
  let url = "";
  let miniCid = "";
  const dialog = document.createElement("dialog");
  dialog.className = "reader reader-split";
  dialog.setAttribute("aria-labelledby", "source-title");
  dialog.innerHTML =
    `<div class="reader-bar">
       <strong id="source-title"></strong>
       <div class="actions">
         <div class="preset-btns no-print" role="group" aria-label="Split width presets">
           <button type="button" data-split="split-50" class="active" aria-pressed="true">50/50</button>
           <button type="button" data-split="split-60" aria-pressed="false">60/40</button>
           <button type="button" data-split="split-70" aria-pressed="false">70/30</button>
         </div>
         <button id="dismiss" type="button" aria-label="Close PDF viewer">Close ×</button>
       </div>
     </div>
     <div class="reader-split-tabs no-print" role="tablist" aria-label="Reader panes">
       <button type="button" role="tab" data-mobile-pane="pdf" class="active" aria-selected="true">PDF</button>
       <button type="button" role="tab" data-mobile-pane="chat" aria-selected="false">Chat</button>
       <button type="button" role="tab" data-mobile-pane="notes" aria-selected="false">Notes</button>
     </div>
     <div class="reader-workspace split-50" id="readerWorkspace" data-pane="pdf">
       <div class="reader-pdf-pane">
         <form class="reader-search-bar no-print" id="docSearchForm">
           <input id="docSearchInput" type="search" placeholder="Search inside this PDF…" aria-label="Search inside this PDF">
           <button type="submit">Find</button>
         </form>
         <div id="docSearchResults" class="reader-search-results no-print" hidden></div>
         <div class="reader-body">
           <div role="status" id="page-state"></div>
           <img id="page-image" hidden alt="">
           <article id="page-text" hidden tabindex="0" aria-label="Selectable page text"></article>
         </div>
         <div class="reader-bar reader-controls">
           <button id="prev" type="button" aria-label="Previous page">←</button>
           <span id="page-number"></span>
           <input id="jump-page" class="jump-input" type="number" min="1" aria-label="Jump to page" placeholder="#">
           <button id="next" type="button" aria-label="Next page">→</button>
           <button id="cited" type="button" ${citedPage ? "" : "hidden"}>Cited page</button>
           <button id="text-mode" type="button" ${imported ? "hidden" : ""}>Select text</button>
           <button id="zoom" type="button" aria-pressed="false">Zoom</button>
           <button id="rotate" type="button" aria-label="Rotate page 90 degrees">Rotate 90°</button>
           <button id="save-page" type="button">Save PDF page</button>
         </div>
         <div id="passage-actions" class="actions" hidden>
           <small>Select text above, then choose an action.</small>
           <button type="button" data-excerpt="Explain">Explain</button>
           <button type="button" data-excerpt="Summarize">Summarize</button>
           <button type="button" data-excerpt="Translate">Translate</button>
           <button type="button" data-excerpt="Ask">Ask</button>
           <button type="button" data-excerpt="Save">Save passage</button>
         </div>
         ${ref?.snippet ? '<details><summary>Quoted passage</summary><span></span></details>' : ""}
       </div>
       <div class="reader-divider no-print" id="readerDivider" role="separator" aria-orientation="vertical" aria-label="Resize reader panels" tabindex="0"></div>
       <aside class="reader-side-pane no-print">
         <div class="reader-side-tabs" role="tablist" aria-label="Assistant and notes">
           <button type="button" role="tab" data-side-tab="chat" class="${initialSideTab === "chat" ? "active" : ""}" aria-selected="${initialSideTab === "chat"}">Chat</button>
           <button type="button" role="tab" data-side-tab="notes" class="${initialSideTab === "notes" ? "active" : ""}" aria-selected="${initialSideTab === "notes"}">Notes</button>
         </div>
         <div class="reader-side-content" data-tab-panel="chat" ${initialSideTab === "chat" ? "" : "hidden"}>
           <div class="row"><strong>Ask this PDF</strong><button type="button" class="plain" id="readerOpenFullChat">Open full chat</button></div>
           <div class="reader-quick-chips">
             <button type="button" data-qprompt="Explain this passage simply">Explain</button>
             <button type="button" data-qprompt="Summarize the key points on this page">Summarize</button>
             <button type="button" data-qprompt="List important numbers, dates or facts">Key facts</button>
           </div>
           <div id="readerChatLog" class="reader-chat-log" aria-live="polite">
             <p class="sub m-0">Ask a question about ${esc(docName)} while reading.</p>
           </div>
           <form id="readerAskForm" class="reader-ask-form">
             <input id="readerAskInput" placeholder="Ask about this document or passage…" maxlength="1200" required>
             <button type="submit" class="primary">Ask</button>
           </form>
         </div>
         <div class="reader-side-content" data-tab-panel="notes" ${initialSideTab === "notes" ? "" : "hidden"}>
           <div class="row"><strong>Notes &amp; Bookmarks</strong><button type="button" id="quickBookmark">★ Bookmark page</button></div>
           <form id="annForm">
             <div class="options">
               <div><label for="annKind">Type</label><select id="annKind"><option value="note">Note</option><option value="bookmark">Bookmark</option><option value="saved_passage">Saved passage</option></select></div>
               <div><label for="annPage">Page</label><input id="annPage" type="number" min="1" value="${page}"></div>
             </div>
             <label for="annContent">Text</label>
             <textarea id="annContent" rows="2" maxlength="2000" placeholder="Add a note or paste a passage…"></textarea>
             <button type="submit" class="primary mt-2">Save note</button>
           </form>
           <div id="annList" aria-live="polite"><p class="sub">Loading notes…</p></div>
         </div>
       </aside>
     </div>`;
  document.body.append(dialog);
  if (ref?.snippet) dialog.querySelector("details span").textContent = ref.snippet;
  dialog.querySelector("#source-title").textContent = docName;
  const workspaceEl = dialog.querySelector("#readerWorkspace");
  const image = dialog.querySelector("#page-image"),
    state = dialog.querySelector("#page-state");
  function setSplitClass(cls) {
    workspaceEl.classList.remove("split-40", "split-50", "split-60", "split-70", "split-80");
    workspaceEl.classList.add(cls);
    dialog.querySelectorAll(".preset-btns button").forEach((b) => {
      const on = b.dataset.split === cls;
      b.classList.toggle("active", on);
      b.setAttribute("aria-pressed", String(on));
    });
  }
  dialog.querySelectorAll(".preset-btns button").forEach((b) => {
    b.onclick = () => setSplitClass(b.dataset.split);
  });
  const divider = dialog.querySelector("#readerDivider");
  const snapClasses = ["split-40", "split-50", "split-60", "split-70", "split-80"];
  const snapPcts = [40, 50, 60, 70, 80];
  let dragging = false;
  divider.addEventListener("pointerdown", (e) => {
    dragging = true;
    divider.setPointerCapture(e.pointerId);
  });
  divider.addEventListener("pointermove", (e) => {
    if (!dragging) return;
    const rect = workspaceEl.getBoundingClientRect();
    const pctLeft = ((e.clientX - rect.left) / Math.max(1, rect.width)) * 100;
    let best = 1, bestDiff = Infinity;
    snapPcts.forEach((v, i) => {
      const diff = Math.abs(v - pctLeft);
      if (diff < bestDiff) { bestDiff = diff; best = i; }
    });
    setSplitClass(snapClasses[best]);
  });
  divider.addEventListener("pointerup", () => { dragging = false; });
  divider.addEventListener("keydown", (e) => {
    const idx = snapClasses.findIndex((c) => workspaceEl.classList.contains(c));
    if (e.key === "ArrowLeft") setSplitClass(snapClasses[Math.max(0, (idx === -1 ? 1 : idx) - 1)]);
    if (e.key === "ArrowRight") setSplitClass(snapClasses[Math.min(snapClasses.length - 1, (idx === -1 ? 1 : idx) + 1)]);
  });
  function setSideTab(tab) {
    dialog.querySelectorAll("[data-side-tab]").forEach((b) => {
      const on = b.dataset.sideTab === tab;
      b.classList.toggle("active", on);
      b.setAttribute("aria-selected", String(on));
    });
    dialog.querySelectorAll("[data-tab-panel]").forEach((p) => {
      p.hidden = p.dataset.tabPanel !== tab;
    });
  }
  dialog.querySelectorAll("[data-side-tab]").forEach((b) => {
    b.onclick = () => setSideTab(b.dataset.sideTab);
  });
  dialog.querySelectorAll("[data-mobile-pane]").forEach((b) => {
    b.onclick = () => {
      const pane = b.dataset.mobilePane;
      workspaceEl.dataset.pane = pane;
      dialog.querySelectorAll("[data-mobile-pane]").forEach((x) => {
        const on = x.dataset.mobilePane === pane;
        x.classList.toggle("active", on);
        x.setAttribute("aria-selected", String(on));
      });
      if (pane === "chat" || pane === "notes") setSideTab(pane);
    };
  });
  function path(n, type, highlight = true) {
    const params = new URLSearchParams({ format: type });
    if (highlight && ref && n === ref.page) {
      params.set("chunk_id", ref.chunk_id);
      params.set("offset", ref.offset);
      params.set("length", Array.from(ref.snippet).length);
    }
    return "documents/" + docId + "/pages/" + n + "?" + params;
  }
  const pageText = dialog.querySelector("#page-text");
  const textToggle = dialog.querySelector("#text-mode");
  const passageActions = dialog.querySelector("#passage-actions");
  let selection = "";
  const capture = () => {
    const sel = window.getSelection();
    if (sel?.rangeCount && pageText.contains(sel.anchorNode) && pageText.contains(sel.focusNode)) {
      selection = sel.toString().trim().slice(0, 1900);
    }
  };
  pageText.onmouseup = pageText.onkeyup = capture;
  for (const button of passageActions.querySelectorAll("button")) {
    button.onpointerdown = capture;
    button.onclick = () => {
      if (!selection) { state.textContent = "Select a passage from this page first."; return; }
      const action = button.dataset.excerpt;
      const pane = action === "Save" ? "notes" : "chat";
      dialog.querySelector('[data-mobile-pane="' + pane + '"]').click();
      if (action === "Save") {
        dialog.querySelector("#annKind").value = "saved_passage";
        dialog.querySelector("#annContent").value = selection;
        dialog.querySelector("#annContent").focus();
      } else {
        const input = dialog.querySelector("#readerAskInput");
        const prefix = action === "Translate" ? "Translate into " + (me.preferences?.language || "English")
          : action === "Ask" ? "What does this mean?" : action;
        input.value = prefix + " (page " + page + '): "' + selection.slice(0,1050) + '"';
        input.focus();
        input.select();
      }
    };
  }
  textToggle.onclick = () => { textView = !textView; load(page); };
  if (imported) {
    dialog.querySelector('[data-mobile-pane="pdf"]').textContent = "Text";
    for (const id of ["zoom","rotate","save-page"]) dialog.querySelector("#" + id).hidden = true;
  }
  function buttons(busy) {
    textToggle.disabled = busy;
    dialog.querySelector("#prev").disabled = busy || page <= 1;
    dialog.querySelector("#next").disabled = busy || page >= count;
    dialog.querySelector("#cited").disabled = busy || !citedPage || page === citedPage;
    dialog.querySelector("#save-page").disabled = busy || image.hidden;
    dialog.querySelector("#zoom").disabled = busy || image.hidden;
    dialog.querySelector("#rotate").disabled = busy || image.hidden;
  }
  function persistOpen(n) {
    api("documents/" + docId + "/open", "POST", { last_page: n }).catch(() => {});
  }
  async function load(n) {
    n = Math.max(1, Math.min(count, Number(n) || 1));
    buttons(true);
    selection = "";
    pageText.hidden = true;
    passageActions.hidden = true;
    textToggle.textContent = textView ? "Show PDF" : "Select text";
    state.textContent = "Opening page " + n + "…";
    if (textView) {
      image.hidden = true;
      try {
        const result = await api("intelligence/pages/" + encodeURIComponent(docId) + "/" + n);
        if (!dialog.open || view !== viewVersion) return;
        const content = result.content || "";
        const quote = ref?.page === n ? ref.snippet : "";
        const pos = quote ? content.indexOf(quote) : -1;
        pageText.textContent = content;
        if (pos >= 0) {
          const mark = document.createElement("mark");
          mark.textContent = quote;
          pageText.replaceChildren(content.slice(0,pos), mark, content.slice(pos+quote.length));
        }
        page = n;
        count = Number(result.page_count) || count;
        dialog.querySelector("#page-number").textContent = sourcePosition(result.source_format || format, page) + " / " + count;
        dialog.querySelector("#jump-page").value = String(page);
        dialog.querySelector("#jump-page").max = String(count);
        dialog.querySelector("#annPage").value = String(page);
        pageText.hidden = passageActions.hidden = false;
        pageText.parentNode.scrollTo(0,0);
        pageText.querySelector("mark")?.scrollIntoView({block:"center"});
        state.textContent = content ? "" : "No extracted text on this page.";
        persistOpen(page);
      } catch (error) { state.textContent = error.message; }
      finally { buttons(false); }
      return;
    }
    let settled = false;
    const isCited = Boolean(ref && n === ref.page);
    const preview = isCited && setTimeout(async () => {
      if (settled || !dialog.open || view !== viewVersion) return;
      try {
        const response = await api(path(n, "image", false), "GET", null, true, false);
        const blob = await response.blob();
        if (settled || !dialog.open || view !== viewVersion) return;
        if (url) URL.revokeObjectURL(url);
        image.src = url = URL.createObjectURL(blob);
        image.alt = docName + ", page " + n;
        image.hidden = false;
        page = n;
        count = Number(response.headers.get("X-Page-Count")) || count;
        dialog.querySelector("#page-number").textContent = page + " / " + count;
        dialog.querySelector("#jump-page").value = String(page);
        dialog.querySelector("#jump-page").max = String(count);
        dialog.querySelector("#annPage").value = String(page);
        state.textContent = "Locating the highlighted passage\u2026";
      } catch { /* Primary request reports any error. */ }
    }, 450);
    try {
      const reuse = isCited && recentPage?.ref === ref &&
        recentPage.view === view && performance.now() < recentPage.expires;
      const response = reuse ? recentPage : await api(path(n, "image", isCited), "GET", null, true);
      const blob = reuse ? response.image : await response.blob();
      if (!dialog.open || view !== viewVersion) return;
      if (!reuse && isCited && blob.size <= 4 * 1024 * 1024 &&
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
      count = Number(response.headers.get("X-Page-Count")) || count;
      dialog.querySelector("#page-number").textContent = page + " / " + count;
      dialog.querySelector("#jump-page").value = String(page);
      dialog.querySelector("#jump-page").max = String(count);
      dialog.querySelector("#annPage").value = String(page);
      const marked = isCited && response.headers.get("X-Highlighted") === "1";
      image.alt = docName + ", page " + page + (marked ? ". Highlighted passage: " + ref.snippet : "");
      state.textContent = isCited && !marked
        ? "The exact highlight is unavailable. See the quoted passage below."
        : "";
      image.parentNode.scrollTo(0, 0);
      persistOpen(page);
    } catch (error) {
      state.textContent = error.message;
    } finally {
      settled = true;
      if (preview) clearTimeout(preview);
      if (dialog.open) buttons(false);
    }
  }
  async function loadAnnotations() {
    const box = dialog.querySelector("#annList");
    try {
      const res = await api("annotations?document_id=" + encodeURIComponent(docId));
      const items = Array.isArray(res) ? res : (res.items || []);
      if (!dialog.open) return;
      box.replaceChildren();
      if (!items.length) {
        box.innerHTML = '<p class="sub">No notes or bookmarks yet.</p>';
        return;
      }
      for (const a of items) {
        const card = document.createElement("div");
        card.className = "ann-card";
        const head = document.createElement("div");
        head.className = "row";
        const badge = document.createElement("span");
        badge.className = "badge";
        badge.textContent = a.kind || "note";
        const pNum = Number(a.page_number || a.page || 1);
        const jump = document.createElement("button");
        jump.type = "button";
        jump.className = "plain";
        jump.textContent = "Page " + pNum;
        jump.onclick = () => load(pNum);
        const del = document.createElement("button");
        del.type = "button";
        del.className = "plain danger";
        del.textContent = "Delete";
        del.onclick = () => run(async () => {
          await api("annotations/" + encodeURIComponent(a.id), "DELETE");
          await loadAnnotations();
        }, del);
        head.append(badge, jump, del);
        card.append(head);
        if (a.content || a.note || a.snippet) {
          const p = document.createElement("p");
          p.textContent = a.content || a.note || a.snippet;
          card.append(p);
        }
        box.append(card);
      }
    } catch {
      if (dialog.open) box.innerHTML = '<p class="sub">Notes are unavailable for this document.</p>';
    }
  }
  dialog.querySelector("#annForm").onsubmit = (e) => {
    e.preventDefault();
    run(async () => {
      const kind = dialog.querySelector("#annKind").value;
      const page_number = Math.max(1, Number(dialog.querySelector("#annPage").value) || page);
      const content = dialog.querySelector("#annContent").value.trim() || (kind === "bookmark" ? "Bookmarked page " + page_number : "");
      if (!content && kind !== "bookmark") throw Error("Enter note text first.");
      await api("annotations", "POST", {
        document_id: docId,
        page_number,
        kind,
        content,
        quote: kind === "saved_passage" ? content.slice(0, 1900) : "",
      });
      dialog.querySelector("#annContent").value = "";
      await loadAnnotations();
      notify("Saved " + kind.replace("_", " ") + ".");
    });
  };
  dialog.querySelector("#quickBookmark").onclick = () => run(async () => {
    await api("annotations", "POST", { document_id: docId, page_number: page, kind: "bookmark", content: "Bookmarked page " + page, quote: "" });
    await loadAnnotations();
    notify("Bookmarked page " + page + ".");
  });
  dialog.querySelector("#docSearchForm").onsubmit = (e) => {
    e.preventDefault();
    run(async () => {
      const q = dialog.querySelector("#docSearchInput").value.trim();
      const box = dialog.querySelector("#docSearchResults");
      if (!q) { box.hidden = true; return; }
      box.hidden = false;
      box.textContent = "Searching document…";
      try {
        const res = await api("documents/" + encodeURIComponent(docId) + "/search?q=" + encodeURIComponent(q));
        const hits = Array.isArray(res) ? res : (res.items || res.results || []);
        box.replaceChildren();
        if (!hits.length) {
          box.textContent = "No matches found in this PDF.";
          return;
        }
        for (const hit of hits) {
          const hitPage = Number(hit.page_number || hit.page || hit.page_start || 1);
          const b = document.createElement("button");
          b.type = "button";
          b.className = "reader-search-hit";
          b.innerHTML = `<span class="badge">p. ${hitPage}</span> ${esc((hit.snippet || hit.content || "").slice(0, 140))}`;
          b.onclick = () => load(hitPage);
          box.append(b);
        }
      } catch (err) {
        box.textContent = err.message || "Search unavailable.";
      }
    });
  };
  dialog.querySelector("#readerOpenFullChat").onclick = () => {
    dialog.close();
    run(() => chat(docId, miniCid));
  };
  let readerSending = false;
  async function askInReader(questionText) {
    if (readerSending) return;
    const q = questionText.trim();
    if (!q) return;
    readerSending = true;
    const log = dialog.querySelector("#readerChatLog");
    if (log.querySelector("p.sub")) log.replaceChildren();
    const userEl = document.createElement("div");
    userEl.className = "reader-chat-msg user";
    userEl.textContent = q;
    const ansEl = document.createElement("div");
    ansEl.className = "reader-chat-msg md-body";
    ansEl.textContent = "Thinking…";
    log.append(userEl, ansEl);
    ansEl.scrollIntoView({ block: "end" });
    let text = "";
    try {
      const response = await api("chat", "POST", {
        document_id: docId,
        conversation_id: miniCid || null,
        question: q,
        question_language: "Original",
        search_translation: null,
        language: me?.preferences?.language || "English",
        beginner: Boolean(me?.preferences?.beginner),
      }, true);
      const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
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
          if (event.error) throw Object.assign(Error(event.error), { status: event.status });
          if (event.delta) {
            text += event.delta;
            ansEl.textContent = text;
          }
          if (event.conversation_id) miniCid = event.conversation_id;
          if (Array.isArray(event.citations) && text) {
            renderMarkdownSafe(ansEl, text, event.citations);
            showEvidence(ansEl, event.evidence_status);
          }
        }
      }
      if (!text) ansEl.textContent = "No answer returned.";
    } catch (err) {
      ansEl.textContent = err.message;
      limitPrompt(err);
    } finally {
      readerSending = false;
    }
  }
  dialog.querySelector("#readerAskForm").onsubmit = (e) => {
    e.preventDefault();
    if (readerSending) return;
    const input = dialog.querySelector("#readerAskInput");
    const q = input.value.trim();
    if (!q) return;
    input.value = "";
    run(() => askInReader(q));
  };
  dialog.querySelectorAll("[data-qprompt]").forEach((b) => {
    b.onclick = () => {
      const snippet = ref?.snippet ? ` Passage: "${ref.snippet.slice(0, 260)}"` : ` (focus on page ${page})`;
      run(() => askInReader(b.dataset.qprompt + snippet));
    };
  });
  dialog.querySelector("#dismiss").onclick = () => dialog.close();
  dialog.onclose = () => {
    if (url) URL.revokeObjectURL(url);
    dialog.remove();
  };
  dialog.querySelector("#prev").onclick = () => load(page - 1);
  dialog.querySelector("#next").onclick = () => load(page + 1);
  dialog.querySelector("#cited").onclick = () => citedPage && load(citedPage);
  dialog.querySelector("#jump-page").addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      load(Number(e.target.value));
    }
  });
  dialog.querySelector("#jump-page").addEventListener("change", (e) => {
    if (e.target.value) load(Number(e.target.value));
  });
  dialog.querySelector("#zoom").onclick = () =>
    dialog.querySelector("#zoom").setAttribute(
      "aria-pressed",
      String(image.classList.toggle("enlarged")),
    );
  dialog.querySelector("#rotate").onclick = () => {
    image.classList.remove("rot-90", "rot-180", "rot-270");
    rotation = (rotation + 90) % 360;
    if (rotation) image.classList.add("rot-" + rotation);
  };
  dialog.querySelector("#save-page").onclick = async () => {
    buttons(true);
    try {
      const response = await api(path(page, "pdf", Boolean(ref && page === ref.page)), "GET", null, true);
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
  run(loadAnnotations);
}
function cite(ref, label) {
  const button = document.createElement("button");
  button.className = "citation";
  button.setAttribute(
    "aria-label",
    ref.source_format && ref.source_format !== "pdf"
      ? "View " + intelFormatCitation(ref)
      : "View highlighted PDF page " + ref.page + " in " + ref.document,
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

function appendFormula(parent, expression) {
  const formula = document.createElement("span");
  formula.setAttribute("role", "math");
  formula.setAttribute("aria-label", expression);
  formula.className = "font-serif";
  const symbols = new Map(Object.entries({
    alpha: "α", beta: "β", gamma: "γ", delta: "δ", pi: "π", theta: "θ", sigma: "σ",
    sum: "∑", int: "∫", times: "×", div: "÷", cdot: "·", leq: "≤", geq: "≥", infty: "∞",
  }));
  const plain = expression.replace(/\\([a-z]+)\b/g, (raw, word) => symbols.get(word) || raw)
    .replace(/\\frac\{([^{}]+)\}\{([^{}]+)\}/g, "($1)⁄($2)")
    .replace(/\\sqrt\{([^{}]+)\}/g, "√($1)");
  let start = 0;
  for (const match of plain.matchAll(/([\^_])(?:\{([^{}]+)\}|([a-zA-Z0-9]))/g)) {
    const script = document.createElement(match[1] === "^" ? "sup" : "sub");
    script.textContent = match[2] || match[3];
    formula.append(plain.slice(start, match.index), script);
    start = match.index + match[0].length;
  }
  formula.append(plain.slice(start));
  parent.append(formula);
}
function appendInlineSafe(parent, text, refs = []) {
  // Require a tight closing delimiter so prices such as "$5 to $10" stay literal.
  const tokens = String(text ?? "").split(/(\$\$[^$\n]+\$\$|(?<![\\$])\$(?!\s)[^$\n]+(?<!\s)\$(?![\d$])|\\\([^\n]+?\\\)|\\\[[^\n]+?\\\]|\[\d{1,2}\]|\*\*[^*]+\*\*|`[^`]+`|\*[^*\n]+\*)/g);
  for (const part of tokens) {
    if (!part) continue;
    if (/^(?:\$\$[^$\n]+\$\$|\$(?!\s)[^$\n]+(?<!\s)\$|\\\(.+\\\)|\\\[.+\\\])$/.test(part)) {
      const edge = part.startsWith("$") && !part.startsWith("$$") ? 1 : 2;
      appendFormula(parent, part.slice(edge, -edge));
    } else if (/^\[\d{1,2}\]$/.test(part)) {
      const ref = refs.find((r) => "[" + r.number + "]" === part);
      parent.append(ref?.chunk_id ? cite(ref, part) : document.createTextNode(part));
    } else if (part.length > 4 && part.startsWith("**") && part.endsWith("**")) {
      const strong = document.createElement("strong");
      appendInlineSafe(strong, part.slice(2, -2), refs);
      parent.append(strong);
    } else if (part.length > 2 && part.startsWith("`") && part.endsWith("`")) {
      const code = document.createElement("code");
      code.textContent = part.slice(1, -1);
      parent.append(code);
    } else if (part.length > 2 && part.startsWith("*") && part.endsWith("*")) {
      const em = document.createElement("em");
      em.textContent = part.slice(1, -1);
      parent.append(em);
    } else {
      parent.append(document.createTextNode(part));
    }
  }
}
function renderMarkdownSafe(el, text, refs = []) {
  el.replaceChildren();
  const lines = String(text ?? "").split(/\r?\n/);
  let i = 0;
  const parseCells = (row) => row.trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim());
  while (i < lines.length) {
    const line = lines[i];
    if (/^\s*```/.test(line)) {
      i++;
      const codeLines = [];
      while (i < lines.length && !/^\s*```/.test(lines[i])) {
        codeLines.push(lines[i]);
        i++;
      }
      if (i < lines.length) i++;
      const pre = document.createElement("pre");
      const code = document.createElement("code");
      code.textContent = codeLines.join("\n");
      pre.append(code);
      el.append(pre);
      continue;
    }
    if (line.includes("|") && i + 1 < lines.length && /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)+\|?\s*$/.test(lines[i + 1])) {
      const headers = parseCells(line);
      i += 2;
      const bodyRows = [];
      while (i < lines.length && lines[i].includes("|") && lines[i].trim() !== "") {
        bodyRows.push(parseCells(lines[i]));
        i++;
      }
      const wrap = document.createElement("div");
      wrap.className = "grid-scroll";
      const table = document.createElement("table");
      const thead = document.createElement("thead");
      const hr = document.createElement("tr");
      for (const h of headers) {
        const th = document.createElement("th");
        appendInlineSafe(th, h, refs);
        hr.append(th);
      }
      thead.append(hr);
      table.append(thead);
      const tbody = document.createElement("tbody");
      for (const r of bodyRows) {
        const tr = document.createElement("tr");
        for (let c = 0; c < headers.length; c++) {
          const td = document.createElement("td");
          appendInlineSafe(td, r[c] ?? "", refs);
          tr.append(td);
        }
        tbody.append(tr);
      }
      table.append(tbody);
      wrap.append(table);
      el.append(wrap);
      continue;
    }
    const heading = /^#{1,6}\s+(.+)$/.exec(line);
    if (heading) {
      const h = document.createElement("h3");
      appendInlineSafe(h, heading[1], refs);
      el.append(h);
      i++;
      continue;
    }
    if (/^\s*[-*]\s+/.test(line)) {
      const ul = document.createElement("ul");
      while (i < lines.length && /^\s*[-*]\s+/.test(lines[i])) {
        const li = document.createElement("li");
        appendInlineSafe(li, lines[i].replace(/^\s*[-*]\s+/, ""), refs);
        ul.append(li);
        i++;
      }
      el.append(ul);
      continue;
    }
    if (/^\s*\d+[.)]\s+/.test(line)) {
      const ol = document.createElement("ol");
      while (i < lines.length && /^\s*\d+[.)]\s+/.test(lines[i])) {
        const li = document.createElement("li");
        appendInlineSafe(li, lines[i].replace(/^\s*\d+[.)]\s+/, ""), refs);
        ol.append(li);
        i++;
      }
      el.append(ol);
      continue;
    }
    if (!line.trim()) {
      i++;
      continue;
    }
    const p = document.createElement("p");
    appendInlineSafe(p, line, refs);
    el.append(p);
    i++;
  }
}
function draftKey(cid, did) {
  return "documind-draft:" + me.id + ":" + (cid || "new") + ":" + (did || "all");
}
async function chat(
  did = "",
  cid = "",
  follow = [],
  lang = null,
  simple = null,
  translateLatest = false,
  sourceLang = "Original",
  draftInput = null,
  saved = null,
) {
  lang = lang ?? me?.preferences?.language ?? "English";
  simple = simple ?? Boolean(me?.preferences?.beginner);
  const view = ++viewVersion;
  const [ready, allThreads, messages, chatFoldersRes] = saved
    ? [...saved, []]
    : await Promise.all([
        sources(view, "Chat"),
        api("chat"),
        cid ? api("chat/" + cid) : [],
        api("folders?kind=chat").catch(() => []),
      ]);
  if (!ready) return;
  if (view !== viewVersion) return;
  cachedThreads = Array.isArray(allThreads) ? allThreads : [];
  let chatFolders = Array.isArray(chatFoldersRes) ? chatFoldersRes : (chatFoldersRes?.items || []);
  let activeChatFolder = "";
  let showingSavedAnswers = false;
  const selected = cachedThreads.find((t) => t.id === cid);
  const icons = {
    edit: "M14 5l5 5M4 20l5-1L21 7l-5-5L4 14z",
    chat: "M21 11a9 9 0 0 1-9 9H3l2-4a9 9 0 1 1 16-5z",
    menu: "M3 6h18M3 12h18M3 18h18",
    send: "M12 20V4M5 11l7-7 7 7",
    pin: "M12 17v5M9 10.76a2 2 0 0 1-1.11 1.79l-1.78.9A2 2 0 0 0 5 15.24V16h14v-.76a2 2 0 0 0-1.11-1.79l-1.78-.9A2 2 0 0 1 15 10.76V6h1a2 2 0 0 0 0-4H8a2 2 0 0 0 0 4h1z",
  };
  const icon = (key) => `<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${icons[key]}"/></svg>`;
  show(
    "Chat",
    `<div class="chat-layout">
    <aside class="history no-print" id="history">
      <div class="row"><strong>Chats</strong><button id="closeHistory" aria-label="Close chats">×</button></div>
      <button class="primary" id="newChat">＋ New chat</button>
      <input type="search" placeholder="Search chats" aria-label="Search chats" id="findChat">
      <button type="button" id="savedAnswersBtn" class="saved-filter-btn">★ Saved answers</button>
      <div id="chatFolderBar" class="chat-folder-bar" aria-label="Chat folders"></div>
      <h2 id="historyHeading">Conversations</h2><div id="recent"></div>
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
      ${cid ? `<button type="button" id="pinCurrentChat" title="${selected?.is_pinned ? "Unpin chat" : "Pin chat"}">${icon("pin")} ${selected?.is_pinned ? "Unpin" : "Pin"}</button>` : ""}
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
 <label for="sourceLang">Question language</label><select id="sourceLang">${options([["Original", "Use original question"], ...Object.keys(translationCodes).map((l) => [l, l])], sourceLang)}</select>
 <div id="translationBox"><label for="translation">English search translation (optional)</label><input id="translation" maxlength="1200" placeholder="Leave blank for automatic translation"></div></details>
 <label class="no-print"><input type="checkbox" id="easy" ${simple ? "checked" : ""}> Explain like I’m a beginner</label>
 <div id="turns"></div><div class="actions" id="suggest"></div>
 <form class="ask" id="ask"><input id="question" aria-label="Question" placeholder="Ask a question about your sources" required maxlength="1200"><button type="submit" class="primary" aria-label="Send" title="Send">${icon("send")}</button></form></section></div>`,
  );
  const qInput = $("question");
  const dKey = draftKey(cid, did);
  if (draftInput) {
    qInput.value = draftInput.value;
    qInput.focus({ preventScroll: true });
    $("ask").scrollIntoView({ block: "end" });
  } else {
    const savedDraft = sessionStorage.getItem(dKey);
    if (savedDraft) qInput.value = savedDraft;
  }
  qInput.addEventListener("input", () => {
    if (qInput.value) sessionStorage.setItem(dKey, qInput.value);
    else sessionStorage.removeItem(dKey);
  });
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
      .filter((el) => el.getClientRects().length);
    const first = targets[0], last = targets[targets.length - 1];
    if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
    else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
  }
  function toggleHistory(open) {
    if (open && !mobileHistory.matches) return;
    if (open) {
      closeMenu();
      closeAccountMenu();
      closeNotifMenu();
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
  $("titleInput").oninput = (e) => e.target.setCustomValidity("");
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
  function renderChatFolders() {
    const bar = $("chatFolderBar");
    if (!bar) return;
    bar.replaceChildren();
    const allB = document.createElement("button");
    allB.type = "button";
    allB.className = !activeChatFolder ? "active" : "";
    allB.textContent = "All";
    allB.onclick = () => { activeChatFolder = ""; showingSavedAnswers = false; $("savedAnswersBtn").classList.remove("active"); renderChatFolders(); renderHistory(); };
    bar.append(allB);
    for (const f of chatFolders) {
      const b = document.createElement("button");
      b.type = "button";
      b.className = activeChatFolder === f.id ? "active" : "";
      b.textContent = f.name;
      b.onclick = () => { activeChatFolder = f.id; showingSavedAnswers = false; $("savedAnswersBtn").classList.remove("active"); renderChatFolders(); renderHistory(); };
      bar.append(b);
    }
    const addB = document.createElement("button");
    addB.type = "button";
    addB.textContent = "＋ Folder";
    addB.onclick = () => run(async () => {
      const name = prompt("New chat folder name:")?.trim();
      if (!name) return;
      const created = await api("folders", "POST", { name, kind: "chat" });
      if (created?.id) chatFolders.push(created);
      renderChatFolders();
    });
    bar.append(addB);
  }
  async function showSavedAnswers() {
    showingSavedAnswers = !showingSavedAnswers;
    $("savedAnswersBtn").classList.toggle("active", showingSavedAnswers);
    if (!showingSavedAnswers) return chat(did, cid, follow, $("lang").value, $("easy").checked);
    $("chatTitle").textContent = "Saved answers";
    const turns = $("turns");
    turns.innerHTML = '<p class="sub">Loading saved answers…</p>';
    $("suggest").replaceChildren();
    try {
      const res = await api("messages/saved");
      const items = Array.isArray(res) ? res : (res.items || []);
      if (!showingSavedAnswers) return;
      turns.replaceChildren();
      if (!items.length) {
        turns.innerHTML = '<div class="empty"><h3>No saved answers yet</h3><p>Click “Save” on any assistant answer to bookmark it here.</p></div>';
        return;
      }
      for (const m of items) {
        const el = document.createElement("article");
        el.className = "assistant";
        const label = document.createElement("b");
        label.textContent = "DocuMind · Saved";
        const body = document.createElement("div");
        body.className = "md-body";
        renderMarkdownSafe(body, m.content || "", m.citations || []);
        const bar = document.createElement("div");
        bar.className = "msg-toolbar no-print";
        const unsave = document.createElement("button");
        unsave.type = "button";
        unsave.textContent = "Unsave";
        unsave.onclick = () => run(async () => {
          await api("messages/" + encodeURIComponent(m.id), "PATCH", { is_saved: false });
          el.remove();
          notify("Removed from saved answers.");
        }, unsave);
        bar.append(unsave);
        el.append(label, body, bar);
        turns.append(el);
      }
    } catch {
      turns.innerHTML = '<div class="empty"><h3>Saved answers unavailable</h3><p>Try again later.</p></div>';
    }
  }
  $("savedAnswersBtn").onclick = () => run(showSavedAnswers);
  const names = new Map(docs.map((d) => [d.id, d.filename]));
  function renderHistory() {
    const list = $("recent");
    list.replaceChildren();
    const search = $("findChat").value.trim().toLowerCase();
    const counts = new Map();
    const filtered = cachedThreads
      .filter((t) => {
        if (activeChatFolder && t.folder_id !== activeChatFolder) return false;
        const source = t.document_id ? names.get(t.document_id) || "PDF" : "All documents";
        return (t.title + " " + source).toLowerCase().includes(search);
      })
      .sort((a, b) => Number(Boolean(b.is_pinned)) - Number(Boolean(a.is_pinned)));
    for (const thread of filtered) {
      const source = thread.document_id ? names.get(thread.document_id) || "PDF" : "All documents";
      const key = JSON.stringify([thread.title, thread.document_id]);
      const index = (counts.get(key) || 0) + 1;
      counts.set(key, index);
      const row = document.createElement("div");
      row.className = "thread-row" + (thread.id === cid ? " current" : "");
      row.innerHTML = `<button class="open-thread">${icon("chat")}<span><strong>${thread.is_pinned ? "📌 " : ""}${esc(thread.title)}</strong><small>${esc(source)}${index > 1 ? " · " + index : ""}</small></span></button>
        <button type="button" class="pin-thread ${thread.is_pinned ? "pinned" : ""}" title="${thread.is_pinned ? "Unpin chat" : "Pin chat"}" aria-label="${thread.is_pinned ? "Unpin chat" : "Pin chat"}">${icon("pin")}</button>
        <button class="edit-thread" title="Rename chat" aria-label="Rename chat">${icon("edit")}</button>`;
      const open = row.firstElementChild;
      open.title = thread.title;
      open.onclick = () => run(() => chat(thread.document_id || "", thread.id, [], $("lang").value, $("easy").checked), open);
      const pinBtn = row.querySelector(".pin-thread");
      pinBtn.onclick = () => run(async () => {
        const nextPin = !thread.is_pinned;
        await api("chat/" + thread.id, "PATCH", { is_pinned: nextPin });
        thread.is_pinned = nextPin;
        renderHistory();
      }, pinBtn);
      row.querySelector(".edit-thread").onclick = () => rename(thread);
      list.append(row);
    }
    if (!list.children.length) list.textContent = search ? "No matching chats" : "Your saved chats will appear here.";
  }
  $("findChat").oninput = renderHistory;
  renderChatFolders();
  renderHistory();
  if (selected) {
    $("renameChat").onclick = () => rename(selected);
    if ($("pinCurrentChat")) {
      click("pinCurrentChat", async () => {
        const nextPin = !selected.is_pinned;
        await api("chat/" + cid, "PATCH", { is_pinned: nextPin });
        selected.is_pinned = nextPin;
        $("pinCurrentChat").innerHTML = `${icon("pin")} ${nextPin ? "Unpin" : "Pin"}`;
        renderHistory();
      });
    }
  }
  if (cid) click("deleteChat", async () => {
    const button = $("deleteChat");
    if (!confirm("Permanently delete this conversation and its messages? The PDF will stay in your library.")) return;
    await api("chat/" + cid, "DELETE");
    if (button.isConnected) await chat(did, "", [], lang, simple);
  });
  $("doc").onchange = (e) => run(() => chat(e.target.value, "", [], $("lang").value, $("easy").checked));
  let report = "";
  async function sendQuestion(questionText) {
    const input = $("question");
    const question = questionText.trim();
    if (!question || input.dataset.sending) return;
    input.dataset.sending = "1";
    input.value = "";
    sessionStorage.removeItem(dKey);
    input.focus();
    $("turns").querySelector(".empty")?.remove();
    const language = $("lang").value,
      questionLanguage = $("sourceLang").value,
      beginner = $("easy").checked;
    const reqStart = performance.now();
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
      translateLatestFlag = false,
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
          if (event.translate_from === "en") translateLatestFlag = true;
          if (event.followups) suggestions = event.followups;
          if (Array.isArray(event.citations)) committed = event;
        }
      }
      if (!text) throw Error("The model returned an empty response.");
      const latencyMs = Math.round(performance.now() - reqStart);
      if (answer.isConnected) {
        const savedTurn = committed && next ? [
          true,
          [selected || { id: next, document_id: did || null, title: committed.title || question.slice(0, 70) },
            ...cachedThreads.filter((t) => t.id !== next)],
          [...messages, { role: "user", content: question },
            { id: committed.message_id || null, role: "assistant", content: text, citations: committed.citations, evidence_status: committed.evidence_status, latency_ms: committed.latency_ms ?? latencyMs }],
        ] : null;
        await chat(did, next, suggestions, language, beginner, translateLatestFlag, questionLanguage, input, savedTurn);
      }
    } catch (err) {
      answer.textContent = err.message;
      answer.removeAttribute("id");
      if (!input.value && !text) input.value = question;
      limitPrompt(err);
    } finally {
      delete input.dataset.sending;
    }
  }
  for (let idx = 0; idx < messages.length; idx++) {
    const m = messages[idx];
    const el = document.createElement("article");
    el.className = m.role;
    const who = document.createElement("b");
    who.textContent = m.role === "user" ? "You" : "DocuMind";
    el.append(who);
    const refs = m.citations || [];
    if (m.role === "assistant") {
      const md = document.createElement("div");
      md.className = "md-body";
      renderMarkdownSafe(md, m.content, refs);
      el.append(md);
      showEvidence(el, m.evidence_status);
    } else {
      el.append(document.createElement("br"), document.createTextNode(m.content));
    }
    report += "## " + m.role + "\n\n" + m.content + "\n\n";
    for (const ref of refs) {
      const label = "[" + ref.number + "] " + intelFormatCitation(ref);
      const block = document.createElement("details");
      const heading = document.createElement("summary");
      heading.textContent = label;
      block.append(heading, document.createTextNode(ref.snippet));
      if (ref.chunk_id && ref.document_id) {
        block.append(document.createElement("br"), cite(ref, ref.source_format && ref.source_format !== "pdf" ? "View source ↗" : "View highlighted page ↗"));
      }
      el.append(block);
      report += label + "\n" + ref.snippet + "\n\n";
    }
    if (m.role === "assistant") {
      const toolbar = document.createElement("div");
      toolbar.className = "msg-toolbar no-print";
      const copyBtn = document.createElement("button");
      copyBtn.type = "button";
      copyBtn.textContent = "Copy";
      copyBtn.onclick = async () => {
        try {
          await navigator.clipboard.writeText(m.content);
          copyBtn.textContent = "Copied";
          setTimeout(() => { copyBtn.textContent = "Copy"; }, 1800);
        } catch {
          notify("Could not copy to clipboard.");
        }
      };
      toolbar.append(copyBtn);
      if (m.id) {
        const saveBtn = document.createElement("button");
        saveBtn.type = "button";
        saveBtn.className = m.is_saved ? "is-active" : "";
        saveBtn.textContent = m.is_saved ? "★ Saved" : "☆ Save";
        saveBtn.setAttribute("aria-pressed", String(Boolean(m.is_saved)));
        saveBtn.onclick = () => run(async () => {
          const nextSave = !m.is_saved;
          await api("messages/" + encodeURIComponent(m.id), "PATCH", { is_saved: nextSave });
          m.is_saved = nextSave;
          saveBtn.classList.toggle("is-active", nextSave);
          saveBtn.textContent = nextSave ? "★ Saved" : "☆ Save";
          saveBtn.setAttribute("aria-pressed", String(nextSave));
        }, saveBtn);
        toolbar.append(saveBtn);
      }
      const prevUser = [...messages.slice(0, idx)].reverse().find((x) => x.role === "user");
      if (prevUser) {
        const regenBtn = document.createElement("button");
        regenBtn.type = "button";
        regenBtn.textContent = "Regenerate";
        regenBtn.onclick = () => run(() => sendQuestion(prevUser.content), regenBtn);
        toolbar.append(regenBtn);
      }
      if ("speechSynthesis" in window) {
        const speak = document.createElement("button");
        speak.type = "button";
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
        toolbar.append(speak);
      }
      if (m.id) {
        const up = document.createElement("button");
        up.type = "button";
        up.textContent = "👍";
        up.setAttribute("aria-label", "Helpful answer");
        up.className = m.feedback === "up" || m.feedback === 1 ? "is-active" : "";
        const down = document.createElement("button");
        down.type = "button";
        down.textContent = "👎";
        down.setAttribute("aria-label", "Unhelpful answer");
        down.className = m.feedback === "down" || m.feedback === -1 ? "is-active" : "";
        const setFb = (val) => run(async () => {
          const nextFb = m.feedback === val ? null : val;
          await api("messages/" + encodeURIComponent(m.id), "PATCH", { feedback: nextFb });
          m.feedback = nextFb;
          up.classList.toggle("is-active", nextFb === "up");
          down.classList.toggle("is-active", nextFb === "down");
        });
        up.onclick = () => setFb("up");
        down.onclick = () => setFb("down");
        toolbar.append(up, down);
      }
      if (m.latency_ms != null && Number(m.latency_ms) > 0) {
        const lat = document.createElement("span");
        lat.className = "latency-badge";
        lat.textContent = (Number(m.latency_ms) / 1000).toFixed(1) + "s";
        toolbar.append(lat);
      }
      el.append(toolbar);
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
  form("ask", () => sendQuestion($("question").value));
}
function displaySummary(el, text) {
  renderMarkdownSafe(el, text, []);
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
    const qrSvg = `<svg viewBox="0 0 180 180" width="168" height="168" role="img" aria-label="Test mode QR code — not a real payment code" class="bg-white p-2.5 rounded-xl border-2 border-dashed border-gray-500 mx-auto">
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
 <div class="panel border-2 border-amber-600">
   <strong>TEST MODE — NO REAL MONEY WILL BE DEDUCTED</strong>
   <p class="mt-1.5 mb-0">No card, CVV, UPI or bank details are collected here. This simulation runs locally in your browser without contacting any bank or payment gateway, and your actual subscription remains unchanged.</p>
 </div>
 <div class="panel">
   <div class="row items-baseline">
     <h2 class="m-0">${esc(displayName)} Plan</h2>
     <strong class="text-2xl">${amount} <small class="font-normal text-sm">/ month (test amount)</small></strong>
   </div>
   <p>${isBusiness ? "1,000 PDFs per month · Unlimited pages · Shared workspaces & priority support." : `${Number(planObj?.monthly_documents || 100)} PDFs per month · ${Number(planObj?.max_pages || 300)} pages per PDF · ${Number(planObj?.max_mb || 50)} MB per upload`}</p>
   <p>${isBusiness ? "Need more than 1,000 PDFs/month or custom seats? Contact our team or request access from an admin." : planObj?.monthly_questions ? Number(planObj.monthly_questions) + " questions per month" : "Unlimited questions subject to fair use"}</p>
   <div class="actions">
     <button id="backPlans">← Back to plans</button>
     ${isBusiness ? '<button id="openTeamInquiry">Contact our team</button>' : ""}
   </div>
 </div>
 <section class="panel" id="testPayPanel">
   <h2>Choose simulated payment method</h2>
   <div class="actions mb-3.5" role="tablist" aria-label="Test payment methods">
     <button type="button" id="tabQr" class="primary" role="tab" aria-selected="true">Scan QR Code</button>
     <button type="button" id="tabUpi" role="tab" aria-selected="false">UPI (Fictional)</button>
     <button type="button" id="tabCard" role="tab" aria-selected="false">Card (Fictional)</button>
   </div>
   <div id="methodQr" class="text-center py-3">
     ${qrSvg}
     <p><strong>Amount: ${amount}</strong></p>
     <small>Placeholder QR graphic for Test Mode only. Contains no real payment instructions.</small>
   </div>
   <div id="methodUpi" hidden class="py-2">
     <p class="m-0"><strong>Predefined fictional UPI handle</strong></p>
     <p class="mt-1 mb-1"><code>demo-sandbox@documind.test</code> <span class="badge">TEST ONLY</span></p>
     <small>Pre-selected fictional method. No UPI ID is collected, stored or transmitted.</small>
   </div>
   <div id="methodCard" hidden class="py-2">
     <p class="m-0"><strong>Predefined fictional test card</strong></p>
     <p class="mt-1 mb-1"><code>Demo Visa •••• 4242 · Exp 12/30</code> <span class="badge">TEST ONLY</span></p>
     <small>Pre-selected fictional card. No real card number, expiry or CVV is ever collected.</small>
   </div>
   <div class="actions mt-4">
     <button type="button" id="simSuccess" class="primary">Simulate success</button>
     <button type="button" id="simFailure">Simulate failure</button>
     <button type="button" id="simCancel">Simulate cancellation</button>
   </div>
   <div id="demoStatus" role="status" aria-live="polite" class="mt-3.5"></div>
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
    function recordOutcome(outcome) {
      const methodLabel = activeMethod === "upi" ? "Fictional UPI (demo-sandbox@documind.test)" : activeMethod === "card" ? "Fictional Card (•••• 4242)" : "Placeholder Test QR";
      const copy = {
        success: "Simulated payment success.",
        failure: "Simulated payment failure.",
        cancellation: "Simulated payment cancellation.",
      }[outcome];
      $("demoStatus").innerHTML = `<div class="panel border-2 border-brand">
        <strong>Payment Mode is currently in Test Mode — ${esc(copy)}</strong>
        <p class="mt-1.5 mb-0">Plan: <strong>${esc(displayName)}</strong> · Method: <strong>${esc(methodLabel)}</strong> · Amount shown: <strong>${amount}</strong> · No money was deducted, no payment gateway was contacted, and your actual subscription remains unchanged.</p>
      </div>`;
    }
    click("tabQr", () => selectMethod("qr"));
    click("tabUpi", () => selectMethod("upi"));
    click("tabCard", () => selectMethod("card"));
    click("simSuccess", () => recordOutcome("success"));
    click("simFailure", () => recordOutcome("failure"));
    click("simCancel", () => recordOutcome("cancellation"));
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
   <small>${p.name === "Team" ? "₹20,000 / month · 1,000 PDFs per month · Unlimited pages. Need more? Contact team or request admin." : p.name === "Pro" ? "₹2,499 / month · " + p.monthly_documents + " PDFs per month · " + p.max_pages + " pages each" : p.active ? p.monthly_documents + " PDFs per month · " + p.max_pages + " pages each" : "Coming soon"}${(p.name === "Team" ? "Business" : p.name) === u.name ? " · Current plan" : ""}</small>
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
    $("billing").textContent = `Your administrator has granted you complimentary ${u.name === "Business" ? "Business" : "Pro"} access.`;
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
        <h1 tabindex="-1">Request Business plan access</h1>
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
  const prefs = me?.preferences || {};
  const initChar = Array.from(me?.name?.trim() || me?.email || "?")[0].toUpperCase();
  show(
    "Profile",
    `<div class="profile-section">
       <div class="panel" id="profile">
         <h1 tabindex="-1">Profile</h1>
         <div class="profile-avatar-row">
           <div class="profile-avatar-box" id="profileAvatarPreview">${esc(initChar)}</div>
           <div>
             <div class="actions">
               <label for="avatarInput" class="m-0"><input type="file" id="avatarInput" accept="image/png,image/jpeg,image/webp" hidden><span class="cat-badge">Upload photo</span></label>
               <button type="button" id="removeAvatar">Remove photo</button>
             </div>
             <small>PNG, JPEG or WEBP · max 100 KB</small>
           </div>
         </div>
         <p class="sub m-0">${esc(me.email)} · ${esc(me.role)}</p>
         <form id="profileForm">
           <label for="profileName">Display name</label>
           <input id="profileName" required maxlength="80" value="${esc(me.name || "")}">
           <label for="prefLang">Default answer language</label>
           <select id="prefLang">${options(["English", ...Object.keys(translationCodes)].map((l) => [l, l]), prefs.language || "English")}</select>
           <label class="check-label"><input type="checkbox" id="prefBeginner" ${prefs.beginner ? "checked" : ""}> Explain answers like I’m a beginner by default</label>
           <div class="actions mt-3"><button type="submit" class="primary">Save profile</button></div>
           <p id="profileStatus" role="status" class="sub m-0 mt-2"></p>
         </form>
       </div>
       <section class="panel sec-panel" id="securityPrivacy" aria-labelledby="securityPrivacyHeading">
         <h2 id="securityPrivacyHeading">Security &amp; Privacy</h2>
         <p class="sub m-0">Manage active devices, review recent account security events, export your data, and control retention preferences.</p>

         <div class="sec-block">
           <div class="sec-block-head">
             <div>
               <h3>Active sessions &amp; devices</h3>
               <small>Revoke unfamiliar sessions immediately.</small>
             </div>
             <div class="sec-block-actions">
               <button type="button" id="secRefreshSessions">Refresh</button>
               <button type="button" id="secRevokeAll" class="danger">Sign out all devices</button>
             </div>
           </div>
           <div id="secSessions" class="sec-list" aria-live="polite">
             <p class="sec-empty">Loading active sessions&hellip;</p>
           </div>
         </div>

         <div class="sec-block">
           <div class="sec-block-head">
             <div>
               <h3>Two-factor authentication (MFA)</h3>
               <small>Account sign-in protection status.</small>
             </div>
           </div>
           <div id="secMfa" class="sec-mfa-box" aria-live="polite">
             <p class="sec-empty m-0">Checking MFA status&hellip;</p>
           </div>
         </div>

         <div class="sec-block">
           <div class="sec-block-head">
             <div>
               <h3>Security activity</h3>
               <small>Recent logins, session revocations, privacy updates, and data exports.</small>
             </div>
             <div class="sec-block-actions">
               <button type="button" id="secRefreshEvents">Refresh</button>
             </div>
           </div>
           <div id="secEvents" class="sec-list" aria-live="polite">
             <p class="sec-empty">Loading security events&hellip;</p>
           </div>
         </div>

         <div class="sec-block">
           <div class="sec-block-head">
             <div>
               <h3>Export My Data (JSON)</h3>
               <small>Download a copy of your account profile, documents metadata, study items, and settings.</small>
             </div>
             <div class="sec-block-actions">
               <button type="button" id="secExportBtn">Download JSON export</button>
             </div>
           </div>
           <p id="secExportStatus" class="sec-status-text sub" role="status"></p>
         </div>

         <div class="sec-block">
           <div class="sec-block-head">
             <div>
               <h3>Document retention &amp; privacy preferences</h3>
               <small>Leave retention blank or 0 to keep documents indefinitely, or set 7&ndash;3650 days.</small>
             </div>
           </div>
           <form id="privacyPrefsForm">
             <div class="sec-retention-row">
               <label for="privRetentionDays">Document retention (days)</label>
               <input type="number" id="privRetentionDays" min="0" max="3650" step="1" placeholder="Keep indefinitely (0 or blank)">
             </div>
             <div class="sec-toggle-list">
               <label><input type="checkbox" id="privEssentialOnly"> Essential storage &amp; cookies only</label>
               <label><input type="checkbox" id="privAnalyticsOptIn"> Opt in to privacy-safe product analytics</label>
               <label><input type="checkbox" id="privProductEmails"> Receive occasional product update emails</label>
             </div>
             <div class="actions">
               <button type="submit" class="primary" id="privSaveBtn">Save privacy preferences</button>
             </div>
             <p id="privStatus" class="sec-status-text sub" role="status"></p>
           </form>
         </div>

         <nav aria-label="Legal and service status links" class="sec-legal-footer">
           <a href="/privacy.html" target="_blank" rel="noopener">Privacy policy</a>
           <a href="/terms.html" target="_blank" rel="noopener">Terms &amp; Conditions</a>
           <a href="/status.html" target="_blank" rel="noopener">Service status</a>
         </nav>
       </section>
       <details id="eraseDetails"><summary class="danger">Delete my account and all data</summary>
         <form id="erase"><p>This permanently removes your login, PDFs, vectors, chats, summaries, workspaces and receipts. Save receipts first. Cancel recurring billing or pending checkout in Plan. You lose any remaining paid access. <a href="/privacy.html" target="_blank" rel="noopener">Privacy policy</a></p>
         <label for="erasePassword">Current password</label><input type="password" autocomplete="current-password" required minlength="8" maxlength="128" id="erasePassword">
         <label for="confirmDelete">Type DELETE to confirm</label><input required pattern="DELETE" autocomplete="off" id="confirmDelete">
         <button class="danger" type="submit">Permanently delete account</button></form>
       </details>
     </div>`,
  );
  function formatSecTime(value) {
    if (!value) return "—";
    const d = new Date(value);
    return Number.isNaN(d.getTime()) ? String(value) : d.toLocaleString();
  }
  function makeSecMessage(text, className = "sec-empty") {
    const p = document.createElement("p");
    p.className = className;
    p.textContent = text;
    return p;
  }
  function applyPrivacyPrefsToForm(raw) {
    const prefsObj = raw && typeof raw === "object" ? raw : {};
    const daysInput = $("privRetentionDays");
    const essentialBox = $("privEssentialOnly");
    const analyticsBox = $("privAnalyticsOptIn");
    const emailsBox = $("privProductEmails");
    if (!daysInput || !essentialBox || !analyticsBox || !emailsBox) return;
    const days = prefsObj.retention_days;
    daysInput.value = days === null || days === undefined || Number(days) === 0 ? "" : String(days);
    essentialBox.checked = prefsObj.essential_only !== undefined ? Boolean(prefsObj.essential_only) : true;
    analyticsBox.checked = Boolean(prefsObj.analytics_opt_in);
    emailsBox.checked = Boolean(prefsObj.product_emails);
  }
  async function loadSessions() {
    const container = $("secSessions");
    if (!container) return;
    container.replaceChildren(makeSecMessage("Loading active sessions…"));
    try {
      const data = await api("auth/sessions");
      if (!$("secSessions")) return;
      const list = Array.isArray(data) ? data : (data?.sessions || data?.items || []);
      container.replaceChildren();
      if (!list.length) {
        container.append(makeSecMessage("No active sessions found."));
        return;
      }
      for (const s of list) {
        const sid = s?.sid || s?.id || s?.session_id || "";
        const isCurrent = Boolean(
          s?.current ||
            s?.is_current ||
            (tokens?.session_id && sid && sid === tokens.session_id),
        );
        const row = document.createElement("div");
        row.className = "sec-row";

        const info = document.createElement("div");
        info.className = "sec-row-main";

        const titleRow = document.createElement("div");
        titleRow.className = "sec-row-title";
        const strong = document.createElement("strong");
        strong.textContent = String(s?.label || s?.device_label || s?.user_agent || "Browser session");
        titleRow.append(strong);
        if (isCurrent) {
          const badge = document.createElement("span");
          badge.className = "badge sec-badge-current";
          badge.textContent = "Current";
          titleRow.append(badge);
        }
        info.append(titleRow);

        const ua = s?.user_agent && s?.label ? String(s.user_agent) : "";
        const ipHint = s?.ip_hint || s?.ip || "—";
        const lastUsed = formatSecTime(s?.last_used_at || s?.last_used || s?.updated_at || s?.created_at);
        const meta = document.createElement("small");
        meta.className = "sec-meta";
        const parts = [`IP: ${ipHint}`, `Last used: ${lastUsed}`];
        if (ua) parts.unshift(ua);
        meta.textContent = parts.join(" · ");
        info.append(meta);

        row.append(info);
        if (sid) {
          const revokeBtn = document.createElement("button");
          revokeBtn.type = "button";
          revokeBtn.className = "danger";
          revokeBtn.textContent = isCurrent ? "Sign out" : "Revoke";
          revokeBtn.setAttribute(
            "aria-label",
            `${isCurrent ? "Sign out current" : "Revoke"} session ${strong.textContent}`,
          );
          revokeBtn.onclick = () =>
            run(async () => {
              if (
                isCurrent &&
                !confirm("Sign out of your current session?")
              ) {
                return;
              }
              await api("auth/sessions/" + encodeURIComponent(sid), "DELETE");
              if (isCurrent) {
                reset();
                notify("Signed out of this session.");
                return;
              }
              notify("Session revoked.");
              loadSessions();
              loadSecurityEvents();
            }, revokeBtn);
          row.append(revokeBtn);
        }
        container.append(row);
      }
    } catch (err) {
      if (!$("secSessions")) return;
      container.replaceChildren(
        makeSecMessage(err?.message || "Could not load active sessions.", "sec-error"),
      );
    }
  }
  async function loadSecurityEvents() {
    const container = $("secEvents");
    if (!container) return;
    container.replaceChildren(makeSecMessage("Loading security events…"));
    try {
      const data = await api("auth/security-events");
      if (!$("secEvents")) return;
      const list = Array.isArray(data) ? data : (data?.events || data?.items || []);
      container.replaceChildren();
      if (!list.length) {
        container.append(makeSecMessage("No recent security events recorded."));
        return;
      }
      for (const ev of list.slice(0, 20)) {
        const row = document.createElement("div");
        row.className = "sec-row";

        const info = document.createElement("div");
        info.className = "sec-row-main";

        const titleRow = document.createElement("div");
        titleRow.className = "sec-row-title";
        const rawType = String(ev?.event_type || ev?.type || ev?.action || "event");
        const badge = document.createElement("span");
        badge.className = "badge sec-event-badge";
        badge.textContent = rawType.replaceAll("_", " ").replaceAll(".", " ");
        titleRow.append(badge);

        const summaryText = ev?.summary || ev?.detail || ev?.message || "";
        if (summaryText) {
          const span = document.createElement("span");
          span.textContent = String(summaryText);
          titleRow.append(span);
        }
        info.append(titleRow);

        const meta = document.createElement("small");
        meta.className = "sec-meta";
        const metaParts = [formatSecTime(ev?.created_at || ev?.timestamp || ev?.at)];
        if (ev?.ip_hint || ev?.ip) metaParts.push(`IP: ${ev.ip_hint || ev.ip}`);
        meta.textContent = metaParts.join(" · ");
        info.append(meta);

        row.append(info);
        container.append(row);
      }
    } catch (err) {
      if (!$("secEvents")) return;
      container.replaceChildren(
        makeSecMessage(err?.message || "Could not load security activity.", "sec-error"),
      );
    }
  }
  async function loadSecurityStatus() {
    const mfaBox = $("secMfa");
    if (!mfaBox) return;
    mfaBox.replaceChildren(makeSecMessage("Checking MFA status…", "sec-empty m-0"));
    try {
      const data = await api("auth/security-status");
      if (!$("secMfa")) return;
      mfaBox.replaceChildren();

      const head = document.createElement("div");
      head.className = "sec-mfa-head";
      const label = document.createElement("strong");
      label.textContent = "MFA status:";
      head.append(label);

      const mfaEnabled = Boolean(data?.mfa_enabled ?? data?.two_factor_enabled);
      const badge = document.createElement("span");
      badge.className = mfaEnabled ? "badge sec-badge-current" : "badge sec-event-badge";
      badge.textContent = mfaEnabled
        ? "Enabled via identity provider"
        : (data?.mfa_status ? String(data.mfa_status) : "Managed by identity provider");
      head.append(badge);
      mfaBox.append(head);

      const note = document.createElement("p");
      note.className = "sec-mfa-note";
      note.textContent =
        data?.mfa_guidance ||
        data?.mfa_message ||
        data?.guidance ||
        "DocuMind does not store custom TOTP secrets. Two-factor authentication is managed through your connected identity provider (for example, Google or Neon Auth).";
      mfaBox.append(note);

      if (data?.privacy || data?.preferences) {
        applyPrivacyPrefsToForm(data.privacy || data.preferences);
      }
    } catch (err) {
      if (!$("secMfa")) return;
      mfaBox.replaceChildren(
        makeSecMessage(
          err?.message || "Could not load security status right now.",
          "sec-error m-0",
        ),
      );
    }
  }
  applyPrivacyPrefsToForm(me?.privacy || me?.privacy_preferences || {});
  click("secRefreshSessions", loadSessions);
  click("secRefreshEvents", loadSecurityEvents);
  click("secRevokeAll", async () => {
    if (
      !confirm(
        "Sign out of all devices and revoke every active session? You will need to sign in again.",
      )
    ) {
      return;
    }
    await api("auth/sessions/revoke-all", "POST");
    reset();
    notify("Signed out of all devices.");
  });
  click("secExportBtn", async () => {
    const statusEl = $("secExportStatus");
    if (statusEl) statusEl.textContent = "Preparing JSON export…";
    const data = await api("account/export");
    const blob = new Blob([JSON.stringify(data, null, 2)], {
      type: "application/json;charset=utf-8",
    });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "documind-data-export.json";
    document.body.append(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    if (statusEl) statusEl.textContent = "Export downloaded as documind-data-export.json.";
    notify("Personal data export downloaded.");
    loadSecurityEvents();
  });
  form("privacyPrefsForm", async () => {
    const statusEl = $("privStatus");
    const rawDays = $("privRetentionDays").value.trim();
    let retentionDays = 0;
    if (rawDays !== "") {
      const parsed = Number(rawDays);
      if (!Number.isInteger(parsed) || (parsed !== 0 && (parsed < 7 || parsed > 3650))) {
        if (statusEl) {
          statusEl.textContent = "Enter 0 (or leave blank) to keep indefinitely, or between 7 and 3650 days.";
        }
        return;
      }
      retentionDays = parsed;
    }
    const payload = {
      retention_days: retentionDays,
      essential_only: $("privEssentialOnly").checked,
      analytics_opt_in: $("privAnalyticsOptIn").checked,
      product_emails: $("privProductEmails").checked,
    };
    const res = await api("account/privacy", "PATCH", payload);
    me.privacy = res?.privacy || res || payload;
    applyPrivacyPrefsToForm(me.privacy);
    if (statusEl) statusEl.textContent = "Privacy preferences saved.";
    notify("Privacy preferences updated.");
    loadSecurityEvents();
  });
  loadSessions();
  loadSecurityStatus();
  loadSecurityEvents();
  function syncAvatarPreview() {
    const box = $("profileAvatarPreview");
    if (!box) return;
    box.replaceChildren();
    const src = avatarObjectUrl || me.avatar_data || me.avatar_url;
    if (src && /^(blob:|data:image\/(png|jpeg|webp);base64,|https?:\/\/)/i.test(src)) {
      const img = document.createElement("img");
      img.src = src;
      img.alt = "Profile avatar";
      box.append(img);
    } else {
      box.textContent = Array.from(me?.name?.trim() || me?.email || "?")[0].toUpperCase();
    }
  }
  syncAvatarPreview();
  $("avatarInput").onchange = () => {
    const file = $("avatarInput").files?.[0];
    $("avatarInput").value = "";
    if (!file) return;
    if (!["image/png", "image/jpeg", "image/webp"].includes(file.type)) {
      return notify("Choose a PNG, JPEG, or WEBP image.");
    }
    if (file.size > 100 * 1024) {
      return notify("Avatar must be 100 KB or smaller.");
    }
    run(async () => {
      const fd = new FormData();
      fd.append("file", file);
      const res = await api("profile/avatar", "POST", fd);
      me.avatar_data = res?.avatar_data || null;
      me.avatar_url = null;
      if (avatarObjectUrl) URL.revokeObjectURL(avatarObjectUrl);
      avatarObjectUrl = me.avatar_data ? null : URL.createObjectURL(file);
      setAccountInitial(me.name || me.email, me.avatar_data || avatarObjectUrl);
      syncAvatarPreview();
      notify("Profile photo updated.");
    });
  };
  click("removeAvatar", async () => {
    await api("profile/avatar", "DELETE");
    me.avatar_data = null;
    me.avatar_url = null;
    if (avatarObjectUrl) {
      URL.revokeObjectURL(avatarObjectUrl);
      avatarObjectUrl = null;
    }
    setAccountInitial(me.name || me.email, null);
    syncAvatarPreview();
    notify("Profile photo removed.");
  });
  form("profileForm", async () => {
    const name = $("profileName").value.trim();
    const preferences = {
      language: $("prefLang").value,
      beginner: $("prefBeginner").checked,
    };
    const updated = await api("profile", "PATCH", { name, preferences });
    me.name = updated?.name || name;
    me.preferences = updated?.preferences || preferences;
    $("accountName").textContent = $("accountFullName").textContent = me.name;
    if (!avatarObjectUrl && !me.avatar_url) setAccountInitial(me.name, null);
    $("profileStatus").textContent = "Profile saved.";
    notify("Profile updated.");
  });
  if (proof) {
    $("eraseDetails").open = true;
    $("erasePassword").required = false;
    $("erasePassword").hidden = true;
    document.querySelector('label[for="erasePassword"]').textContent = "Google confirmation will be checked on submission.";
    $("confirmDelete").focus();
  } else {
    googleButton($("erase"), true);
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
      ...(proof ? { google: proof } : { password }),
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
  const s = String(value ?? "").replace(/\x00/g, "");
  const normalized = s.normalize("NFKC");
  const stripped = normalized.replace(/^[\s\u0000-\u001f\u007f-\u009f\u200b-\u200f\u202a-\u202e\u2060\ufeff]+/, "");
  const dangerous = /^[\t\r\n]/.test(s) || /^[=+\-@\uff1d\uff0b\uff0d\uff20]/.test(stripped);
  const safe = dangerous ? "'" + s : s;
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
function renderBusinessOverview(initial) {
  const formEl = $("businessRange");
  const box = $("businessMetrics");
  const accounts = $("newAccounts");
  const activity = $("recentActions");
  const range = $("rangeDays");
  const start = $("rangeStart"), end = $("rangeEnd");
  const bar = (label, value, total) => `<div class="business-bar">
    <span>${esc(label)}</span>
    <progress aria-label="${esc(label)}" value="${Number(value)}" max="${Math.max(1,total)}"></progress>
    <b>${Number(value)}</b></div>`;
  function draw(data) {
    if (!box.isConnected) return;
    const growth = data.growth || [];
    const peak = Math.max(1,...growth.map(row => Number(row.count)));
    box.innerHTML = stats([["Registered users", data.users], ["Last active in period", data.active],
      ["New registrations", data.new_users], ["Open inquiries", data.open_inquiries],
      ["Open tickets", data.open_tickets]]) +
      `<div class="business-grid">
        <section class="panel"><h2>Registrations</h2>
          <div class="business-trend">${growth.map(row => bar(row.date,row.count,peak)).join("") || "No registrations in this period."}</div>
        </section>
        <section class="panel"><h2>Current plans</h2>
          ${bar("Free",data.free,data.users)}${bar("Pro",data.pro,data.users)}${bar("Business",data.business,data.users)}
        </section>
      </div>`;
    accounts.replaceChildren();
    for (const item of data.recent || []) {
      const p = document.createElement("p");
      p.textContent = (item.name || "Member") + " · " + new Date(item.created_at).toISOString().slice(0, 10);
      accounts.append(p);
    }
    if (!accounts.childElementCount) accounts.textContent = "No new accounts in this period.";
  }
  draw(initial);
  range.onchange = () => {
    for (const input of [start,end]) input.disabled = input.parentElement.hidden = range.value !== "custom";
  };
  form("businessRange", async () => {
    if (range.value === "custom" && end.value < start.value) return notify("Choose an end date on or after the start.");
    const params = range.value === "custom" ? {start:start.value,end:end.value} : {days:range.value};
    draw(await api("admin/overview?" + new URLSearchParams(params)));
  });
  run(async () => {
    try {
      const {items} = await api("admin/audit?offset=0");
      if (!activity.isConnected) return;
      for (const entry of items.slice(0,4)) {
        const p = document.createElement("p");
        p.textContent = entry.action.replaceAll(".", " ") + " · " + new Date(entry.created_at).toISOString().slice(0, 10);
        activity.append(p);
      }
      if (!items.length) activity.textContent = "No activity yet.";
    } catch { activity.textContent = "Could not load recent activity."; }
  });
}

async function admin(section = "Dashboard") {
  if (me?.role !== "admin" || !adminSections.includes(section)) return;
  const view = ++viewVersion;
  const data = section === "Dashboard" ? await api("admin/overview?days=30") : {};
  if (view !== viewVersion || me?.role !== "admin") return;
  if (!adminMode) renderNavigation(true);
  const openCount = Number(data.open_inquiries || 0);
  let maskEmails = sessionStorage.getItem("dm_admin_mask") === "1";
  let latestAudit = [];
  let latestAnalytics = null;
  const onAuditRows = rows => { latestAudit = rows; };
  show(section, `<div class="row">
    <div><span class="eyebrow">Admin Panel</span><h1>${esc(section)}</h1></div>
    <label ${["Dashboard", "Announcements", "Plans & Subscriptions"].includes(section) ? "hidden" : ""}><input type="checkbox" id="maskEmailsToggle" class="w-auto" ${maskEmails ? "checked" : ""}> Mask email fields</label>
    </div>
    <section id="adminOverview">
      <form class="actions" id="businessRange">
        <label>Reporting period (UTC)<select id="rangeDays">
          <option value="1">Today</option><option value="7">Last 7 days</option>
          <option value="30" selected>Last 30 days</option><option value="90">Last 90 days</option>
          <option value="custom">Custom dates</option></select></label>
        <label hidden>From<input type="date" id="rangeStart" disabled required></label>
        <label hidden>Through<input type="date" id="rangeEnd" disabled required></label>
        <button type="submit">Apply</button>
      </form>
      <div id="businessMetrics" aria-live="polite"></div>
      <div class="actions"><button id="manageUsers">Manage users</button>
        <button id="manageRequests">Review inquiries</button><button id="manageTickets">Support tickets</button></div>
      <div class="business-grid"><section class="panel"><h2>Recent registrations</h2><div id="newAccounts"></div></section>
      <section class="panel"><h2>Recent activity</h2><div id="recentActions"></div>
        <button id="reviewHistory" class="plain">View activity history</button></section></div>
    </section>
    <section id="adminUsers"><h2>User directory</h2>
        <form id="userSearch">
          <label for="userQuery">Search by name or email</label>
          <div class="actions">
            <input type="search" id="userQuery" maxlength="320">
            <button type="submit">Search</button>
          </div>
          <details><summary>Filter and sort</summary><div class="business-grid">
            <label>Plan<select name="plan"><option value="">All plans</option><option>Free</option><option>Pro</option><option>Business</option></select></label>
            <label>Status<select name="status"><option value="">All accounts</option><option value="active">Active</option><option value="suspended">Suspended</option></select></label>
            <label>Email<select name="verified"><option value="">All</option><option value="true">Verified</option><option value="false">Unverified</option></select></label>
            <label>Sort by<select name="sort"><option value="newest">Newest</option><option value="oldest">Oldest</option><option value="name">Name</option><option value="last_active">Last active</option><option value="email">Email</option><option value="status">Status</option><option value="plan">Plan</option></select></label>
            <label>Registered from<input type="date" name="registered_from"></label>
            <label>Registered through<input type="date" name="registered_to"></label>
            <button type="submit">Apply filters</button>
          </div></details>
        </form>
        <div id="users" aria-live="polite"></div></section>
    <section id="adminInquiries"><h2>Team Plan Inquiries <span class="badge" id="openInquiryCount">${openCount} open</span></h2>
        <form id="inquirySearch" class="actions">
          <label>Search inquiries<input type="search" id="inquiryQuery" maxlength="320"></label>
          <label for="inquiryFilter">Show</label>
          <select id="inquiryFilter">
            <option value="open" selected>Open</option>
            <option value="handled">Handled</option>
            <option value="all">All</option>
            ${inquiryStates.map(s => `<option>${s}</option>`).join("")}
          </select>
          <button type="submit">Search</button>
        </form>
        <div id="inquiries" aria-live="polite">Loading inquiries…</div></section>
    <section id="adminAudit"><div class="row"><h2>Admin audit log</h2><button id="exportAuditCsv">Export Audit CSV ↓</button></div><form class="actions" id="auditSearch">
      <label>Search activity<input id="auditQ" type="search" maxlength="200" placeholder="Action, email or ID"></label>
      <label>From (UTC)<input type="date" id="auditFrom"></label>
      <label>Through (UTC)<input type="date" id="auditTo"></label>
      <button type="submit">Filter activity</button>
      </form><div id="auditLog" aria-live="polite">Loading audit log…</div></section>
    <section id="adminAnalytics">
      <div class="row"><h2>Membership trends</h2><button id="exportAnalyticsCsv">Export Analytics CSV ↓</button></div>
      <div id="analyticsBody" aria-live="polite">Loading analytics…</div>
    </section>
    <section id="adminTickets">
      <h2>Support Tickets</h2>
      <form id="ticketSearch" class="actions panel">
        <label>Search tickets<input name="q" type="search" placeholder="Subject, email or ticket ID" maxlength="200"></label>
        <label>Status<select name="status" id="ticketStatusFilter"><option value="all">All statuses</option>${supportOptions(supportStatuses)}</select></label>
        <label>Priority<select name="priority" id="ticketPriorityFilter"><option value="all">All priorities</option>${supportOptions(supportPriorities)}</select></label>
        <button type="submit">Search tickets</button>
      </form>
      <div id="ticketsList" aria-live="polite">Loading tickets…</div>
    </section>
    <section id="adminPlatform">
      <form class="panel" id="newsEditor"></form>
      <h2>Announcement history</h2>
      <div id="newsList" aria-live="polite"></div>
      <details class="panel" id="platformSettingsPanel">
        <summary>Site-wide banner</summary>
        <div id="platformSettingsBody" aria-live="polite">Loading banner…</div>
      </details>
    </section><section id="adminPlans">
      <div class="panel" id="adminMatrixCard">
        <div class="row">
          <h2>Proposed Plan Matrix</h2>
          <span class="badge admin-proposal-badge">Proposal Only · Not Enforced</span>
        </div>
        <div id="subscriptionMatrixBody" aria-live="polite">Loading plan matrix…</div>
      </div>
    </section>`);
  for (const [id, title] of Object.entries({
    adminOverview:"Dashboard", adminUsers:"Users", adminAudit:"Activity History",
    adminInquiries:"Team Plan Inquiries", adminAnalytics:"Plans & Subscriptions",
    adminPlans:"Plans & Subscriptions", adminTickets:"Support Tickets", adminPlatform:"Announcements"
  })) $(id).hidden = title !== section;
  click("manageUsers", () => admin("Users"));
  click("manageRequests", () => admin("Team Plan Inquiries"));
  click("manageTickets", () => admin("Support Tickets"));
  click("reviewHistory", () => admin("Activity History"));
  if (section === "Dashboard") renderBusinessOverview(data);
  const refresh = () => {
    if (section === "Users") return listUsers(0, $("userQuery").value.trim(), maskEmails, onAuditRows);
    if (section === "Team Plan Inquiries") return listInquiries(0, $("inquiryFilter").value, maskEmails);
    if (section === "Activity History") return listAudit(0, maskEmails, onAuditRows);
    if (section === "Plans & Subscriptions") return Promise.all([loadAdminAnalytics(res => { latestAnalytics = res; }), loadSubscriptionMatrix(maskEmails)]);
    if (section === "Support Tickets") return loadTickets(true, maskEmails);
    if (section === "Announcements") {
      editNews();
      return Promise.all([listNews(),loadPlatformSettings()]);
    }
  };
  form("auditSearch", async () => {
    if ($("auditFrom").value && $("auditTo").value && $("auditFrom").value > $("auditTo").value)
      return notify("Choose an end date on or after the start date.");
    await listAudit(0, maskEmails, onAuditRows);
  });
  click("exportAuditCsv", () =>
    downloadCsv(
      "documind-admin-audit.csv",
      ["Date", "Action", "Administrator", "Target", "Result"],
      latestAudit.map((e) => [e.created_at, e.action, maskEmail(e.actor_email, maskEmails), e.details?.target_email ? maskEmail(e.details.target_email, maskEmails) : e.target || "—", e.result || "Completed"]),
    ),
  );
  click("exportAnalyticsCsv", () => {
    const a = latestAnalytics || {};
    const conv = a.conversions || a.conversion_breakdown || {};
    downloadCsv(
      "documind-admin-analytics.csv",
      ["Metric", "Value"],
      [
        ["DAU", a.active_users?.dau ?? a.dau ?? 0],
        ["MAU", a.active_users?.mau ?? a.mau ?? 0],
        ["Conversions (simulated)", conv.simulated ?? a.simulated_conversions ?? 0],
        ["Conversions (complimentary)", conv.complimentary ?? a.complimentary_conversions ?? 0],
        ["Conversions (paid)", conv.paid ?? a.paid_conversions ?? 0],
        ...Object.entries(a.features || {}),
      ],
    );
  });
  $("maskEmailsToggle").onchange = (e) => {
    maskEmails = e.target.checked;
    sessionStorage.setItem("dm_admin_mask", maskEmails ? "1" : "0");
    run(refresh);
  };
  form("userSearch", refresh);
  form("inquirySearch", refresh);
  $("inquiryFilter").onchange = () => run(refresh);
  form("ticketSearch", refresh);
  $("ticketPriorityFilter").onchange = $("ticketStatusFilter").onchange = () => run(refresh);
  await refresh();
}
async function listUsers(offset, query, mask = false, onAuditRows = null) {
  const node = $("users");
  node.textContent = "Loading users…";
  $("userSearch").inert = true;
  try {
    const params = new URLSearchParams({ offset, q: query, details: true });
    for (const [key, value] of new FormData($("userSearch"))) {
      if (value) params.set(key, value);
    }
    const { items, more } = await api("admin/users?" + params);
    if (!node.isConnected) return;
    if (offset && !items.length) return await listUsers(0, query, mask, onAuditRows);
    node.textContent = items.length ? "" : "No matching users.";
    for (const user of items) {
      const shownEmail = maskEmail(user.email, mask);
      const isSuspended = Boolean(user.suspended || user.status === "suspended");
      const card = document.createElement("div");
      card.className = "item row";
      const info = document.createElement("div");
      const strong = document.createElement("strong");
      strong.textContent = user.name || shownEmail;
      const emailDiv = document.createElement("div");
      emailDiv.textContent = shownEmail;
      const meta = document.createElement("small");
      meta.textContent =
        `${user.plan}${user.complimentary ? " · Complimentary" : ""}` +
        `${user.temp_pro_until ? " · Temp Pro until " + new Date(user.temp_pro_until).toLocaleDateString() : ""}` +
        ` · ${user.verified ? "Verified" : "Email unverified"}`;
      info.append(strong, emailDiv, meta);
      const detail = document.createElement("details");
      const date = v => v ? new Date(v).toLocaleDateString() : "—";
      detail.innerHTML = `<summary>Account details</summary>
        <p>Registered ${esc(date(user.created_at))} · Last active ${esc(date(user.last_active_at))}</p>
        <p>This month · ${Number(user.documents || 0)} uploads · ${Number(user.questions || 0)} questions</p>
        <p>Storage · ${esc(formatBytes(user.storage_bytes || 0))}</p>`;
      const history = document.createElement("div");
      detail.insertAdjacentHTML("beforeend", `<p>Access · ${!user.period_end ? "No expiry recorded" :
        user.period_end.startsWith("9999") ? "Until revoked" : "Expires " + esc(date(user.period_end))}</p>
        <button>Account activity</button>`);
      detail.append(history);
      const activity = detail.querySelector("button");
      activity.onclick = () => run(async () => {
        const {items} = await api("admin/audit?" + new URLSearchParams({q:user.id, offset:0}));
        history.textContent = items.length ? "Recent administrative activity" : "No recorded account changes.";
        for (const item of items) {
          const line = document.createElement("div");
          line.textContent = date(item.created_at) + " · " + item.action;
          history.append(line);
        }
      }, activity);
      info.append(detail);
      if (isSuspended) {
        const sBadge = document.createElement("span");
        sBadge.className = "badge failed ws-inline-badge";
        sBadge.textContent = "Suspended";
        info.append(document.createTextNode(" "), sBadge);
      }
      const btnWrap = document.createElement("div");
      btnWrap.className = "actions";
      const editable = user.role !== "admin" && user.id !== me.id && user.email !== me.email;
      if (editable && user.plan !== "Business" && (user.complimentary || user.can_grant)) {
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
              await listUsers(offset, query, mask, onAuditRows);
              if (card.isConnected && !$("adminAudit").hidden) await listAudit(0, mask, onAuditRows);
            }
          } finally {
            node.inert = false;
            if (node.isConnected) $("userSearch").inert = false;
          }
        }, button);
        btnWrap.append(button);
      }
      const tempBtn = document.createElement("button");
      tempBtn.type = "button";
      tempBtn.textContent = "Temp Pro (days)";
      tempBtn.setAttribute("aria-label", "Grant temporary Pro days for " + shownEmail);
      tempBtn.onclick = () => run(async () => {
        const daysInput = prompt(`Temporary Pro duration in days (1–365) for ${shownEmail}:`, "7");
        if (daysInput === null) return;
        const days = Number(daysInput.trim());
        if (!Number.isInteger(days) || days < 1 || days > 365) {
          notify("Enter a whole number of days between 1 and 365.");
          return;
        }
        const reason = prompt("Optional reason (saved to audit log):", "");
        if (reason === null) return;
        const payload = { days };
        if (reason.trim()) payload.reason = reason.trim().slice(0, 240);
        await api("admin/users/" + encodeURIComponent(user.id) + "/pro-temp", "PATCH", payload);
        notify(`Granted ${days} day(s) of temporary Pro.`);
        if (card.isConnected) await listUsers(offset, query, mask, onAuditRows);
      }, tempBtn);
      if (editable && user.can_grant && !isSuspended) btnWrap.append(tempBtn);
      if (editable && (user.can_grant || user.complimentary)) {
        const controls = document.createElement("details");
        controls.innerHTML = `<summary>Manage access</summary>
          <form>
            <label>Complimentary plan<select name="tier">
              <option>Business</option><option ${user.plan === "Pro" ? "selected" : ""}>Pro</option>
              ${user.complimentary ? '<option value="Free">Revoke premium access</option>' : ""}
            </select></label>
            <label>Access through (UTC)<input type="date" name="expires"></label>
            <small>Leave blank for access until revoked. Choose a date within one year for a trial.</small>
            <button type="submit">Apply access</button>
          </form>`;
        const editor = controls.querySelector("form");
        editor.elements.tier.onchange = () => editor.elements.expires.disabled = editor.elements.tier.value === "Free";
        editor.onsubmit = event => {
          event.preventDefault();
          const plan = editor.elements.tier.value;
          const expires = plan === "Free" ? "" : editor.elements.expires.value;
          const change = plan === "Free" ? "Revoke premium access" : `Grant ${plan} ${expires ? "through " + expires : "until revoked"}`;
          if (!confirm(`${change} for ${shownEmail}? This replaces current complimentary access.`)) return;
          run(async () => {
            await api("admin/users/" + encodeURIComponent(user.id) + "/access", "PATCH",
              {plan, expected:user.plan, expires:expires || null});
            notify("Access updated.");
            if (card.isConnected) await listUsers(offset, query, mask, onAuditRows);
          },editor.querySelector("button"));
        };
        btnWrap.append(controls);
      }
      const suspBtn = document.createElement("button");
      suspBtn.type = "button";
      suspBtn.className = isSuspended ? "" : "danger";
      suspBtn.textContent = isSuspended ? "Reactivate" : "Suspend";
      suspBtn.setAttribute("aria-label", suspBtn.textContent + " " + shownEmail);
      suspBtn.onclick = () => run(async () => {
        const verb = isSuspended ? "Reactivate" : "Suspend";
        if (!confirm(`${verb} account ${shownEmail}?`)) return;
        const reason = prompt("Optional reason (saved to audit log):", "");
        if (reason === null) return;
        const payload = { suspended: !isSuspended };
        if (reason.trim()) payload.reason = reason.trim().slice(0, 240);
        await api("admin/users/" + encodeURIComponent(user.id) + "/status", "PATCH", payload);
        notify(`Account ${isSuspended ? "reactivated" : "suspended"}.`);
        if (card.isConnected) await listUsers(offset, query, mask, onAuditRows);
      }, suspBtn);
      if (user.role && user.role !== "admin" && user.id !== me.id && user.email !== me.email) {
        btnWrap.append(suspBtn);
        for (const [action, label, question, success] of [
          ["revoke-sessions", "Revoke sessions", "Sign " + shownEmail + " out on all devices?", "Sessions revoked."],
          ["password-reset", "Send password reset", "Request a password reset email for " + shownEmail + "?", "Password reset requested."],
        ]) {
          const btn = document.createElement("button");
          btn.type = "button";
          btn.textContent = label;
          btn.setAttribute("aria-label", label + " for " + shownEmail);
          btn.onclick = () => run(async () => {
            if (!confirm(question)) return;
            await api("admin/users/" + encodeURIComponent(user.id) + "/" + action, "POST");
            notify(success);
          }, btn);
          btnWrap.append(btn);
        }
      }
      card.append(info, btnWrap);
      node.append(card);
    }
    pager(node, offset, 20, more, (next) => listUsers(next, query, mask, onAuditRows));
  } catch {
    node.innerHTML = '<p role="alert">Could not load users.</p><button id="retryUsers">Retry</button>';
    if (node.isConnected) click("retryUsers", () => listUsers(offset, query, mask, onAuditRows));
  } finally {
    if (node.isConnected) $("userSearch").inert = false;
  }
}
function adminMetricTile(label, value, sub = "") {
  const tile = document.createElement("div");
  tile.className = "stat";
  const lbl = document.createElement("small");
  lbl.textContent = label;
  const val = document.createElement("b");
  val.textContent = String(value);
  tile.append(lbl, val);
  if (sub) {
    const s = document.createElement("small");
    s.textContent = sub;
    tile.append(s);
  }
  return tile;
}
async function loadAdminAnalytics(onLoaded = null) {
  const body = $("analyticsBody");
  if (!body) return;
  body.textContent = "Loading analytics…";
  try {
    const data = await api("admin/analytics");
    if (!body.isConnected) return;
    if (onLoaded) onLoaded(data);
    body.replaceChildren();
    const conv = data.conversions || data.conversion_breakdown || {};
    const topGrid = document.createElement("div");
    topGrid.className = "stats admin-analytics-grid";
    topGrid.append(
      adminMetricTile("DAU (Daily Active Users)", Number(data.active_users?.dau ?? data.dau ?? 0)),
      adminMetricTile("MAU (Monthly Active Users)", Number(data.active_users?.mau ?? data.mau ?? 0)),
    );
    const convPanel = document.createElement("div");
    convPanel.className = "panel";
    const convHeading = document.createElement("h3");
    convHeading.textContent = "Conversion Breakdown";
    const convNote = document.createElement("p");
    convNote.className = "sub";
    convNote.textContent = "Privacy-safe aggregate counts separating Test Mode simulated, admin-granted complimentary, and real paid upgrades.";
    const convGrid = document.createElement("div");
    convGrid.className = "stats";
    convGrid.append(
      adminMetricTile("Simulated (Test Mode)", Number(conv.simulated ?? data.simulated_conversions ?? 0)),
      adminMetricTile("Complimentary (Admin)", Number(conv.complimentary ?? data.complimentary_conversions ?? 0)),
      adminMetricTile("Paid (Live)", Number(conv.paid ?? data.paid_conversions ?? 0)),
    );
    convPanel.append(convHeading, convNote, convGrid);
    body.append(topGrid, convPanel);
    if (data.retention) {
      const retained = document.createElement("p");
      retained.textContent = data.retention.returning + " of " + data.retention.eligible +
        " accounts older than 30 days were active in the last 30 days.";
      body.append(retained);
    }
    if (data.features) {
      const usage = document.createElement("section");
      usage.className = "panel";
      usage.innerHTML = "<h3>Feature use</h3>";
      const entries = Object.entries(data.features).sort((a,b) => b[1]-a[1]);
      for (const [name,count] of entries) {
        const label = document.createElement("label");
        label.textContent = name.replaceAll("_"," ") + " · " + count;
        const bar = document.createElement("progress");
        bar.max = Math.max(1, entries[0][1]);
        bar.value = count;
        label.append(bar);
        usage.append(label);
      }
      body.append(usage);
    }
  } catch (err) {
    if (!body.isConnected) return;
    body.replaceChildren();
    const p = document.createElement("p");
    p.setAttribute("role", "alert");
    p.textContent = err?.message || "Could not load analytics.";
    body.append(p);
  }
}
const supportStatuses = {open:"Open", in_progress:"In progress", awaiting_user:"Awaiting user", resolved:"Resolved", closed:"Closed"};
const supportPriorities = {low:"Low", normal:"Normal", high:"High", urgent:"Urgent"};
const newsKinds = {general:"General announcement", feature:"New feature", maintenance:"Maintenance notice", important:"Important update", subscription:"Subscription update"};
function supportOptions(labels, selected) {
  return Object.entries(labels).map(([value, label]) =>
    `<option value="${esc(value)}" ${value === selected ? "selected" : ""}>${esc(label)}</option>`).join("");
}
async function supportCenter() {
  show("Help & Support", `<h1>Help &amp; Support</h1>
    <form id="newTicket" class="panel">
      <h2>Create a ticket</h2>
      <label>Category<select name="category"><option>Account and login</option><option>PDF upload</option>
        <option>AI answers</option><option>Subscription</option><option>Technical issue</option>
        <option>Feature request</option><option>Other</option></select></label>
      <label>Subject<input name="subject" required maxlength="200"></label>
      <label>Describe the problem<textarea rows="4" name="message" required maxlength="4000"></textarea></label>
      <p class="sub">Leave out passwords, payment details and private document contents.</p>
      <button type="submit" class="primary">Submit ticket</button>
    </form>
    <div class="row"><h2>My tickets</h2><button id="refreshSupport">Refresh</button></div>
    <div id="ticketsList" aria-live="polite"></div>`);
  const editor = $("newTicket");
  form("newTicket", async () => {
    await api("tickets", "POST", Object.fromEntries(new FormData(editor)));
    if (!editor.isConnected) return;
    editor.reset();
    notify("Ticket submitted.");
    await loadTickets();
  });
  click("refreshSupport", () => loadTickets());
  await loadTickets();
}
async function loadTickets(isAdmin = false, mask = false, offset = 0) {
  const node = $("ticketsList");
  const params = new URLSearchParams(isAdmin ? new FormData($("ticketSearch")) : undefined);
  params.set("offset", offset);
  const draw = n => loadTickets(isAdmin, mask, n);
  const loading = document.createElement("p");
  loading.textContent = "Loading tickets…";
  node.replaceChildren(loading);
  try {
    const {items,more} = await api((isAdmin ? "admin/" : "") + "tickets?" + params);
    if (!loading.isConnected) return;
    node.textContent = items.length ? "" : isAdmin ? "No support tickets match these filters." : "Your submitted tickets will appear here.";
    for (const t of items) {
      const path = "tickets/" + encodeURIComponent(t.id);
      const card = document.createElement("article");
      card.className = "panel admin-ticket-card break-words";
      card.innerHTML = `<div class="row"><strong>${esc(t.subject)}</strong>
          <span class="badge admin-ticket-badge is-${esc(t.status)}">${esc(supportStatuses[t.status])}</span></div>
        <small>${isAdmin ? esc(maskEmail(t.user_email, mask)) + " · " : ""}${esc(t.category)} · ${esc(supportPriorities[t.priority])} priority · ${new Date(t.created_at).toLocaleString()}</small>
        <p class="whitespace-pre-wrap">${esc(t.message)}</p>
        ${t.admin_note ? `<p class="whitespace-pre-wrap"><strong>Latest support reply</strong><br>${esc(t.admin_note)}</p>` : ""}
        <details><summary>Conversation history</summary><div aria-live="polite"></div></details>
        ${isAdmin || t.status !== "closed" ? `<form>
          ${isAdmin ? `<div class="actions">
            <label>Status<select name="status">${supportOptions(supportStatuses,t.status)}</select></label>
            <label>Priority<select name="priority">${supportOptions(supportPriorities,t.priority)}</select></label></div>` : ""}
          <label>${isAdmin ? "Reply to user (optional)" : "Reply"}<textarea name="message" maxlength="4000" rows="2" ${isAdmin ? "" : "required"}></textarea></label>
          <div class="actions"><button class="primary" type="submit">${isAdmin ? "Update ticket" : "Send reply"}</button>
          ${isAdmin ? "" : '<button type="button">Close ticket</button>'}</div></form>` : ""}`;
      node.append(card);
      const details = card.querySelector("details");
      const history = details.querySelector("div");
      async function thread(before) {
        const {items,more} = await api(path + "/replies" + (before ? "?before=" + before : ""));
        history.querySelector("button")?.remove();
        if (!before) history.textContent = items.length ? "" : "No further replies.";
        for (const reply of items.reverse()) {
          const p = document.createElement("p");
          p.className = "whitespace-pre-wrap";
          p.textContent = (reply.from_admin ? "Support" : isAdmin ? "User" : "You") +
            " · " + new Date(reply.created_at).toLocaleString() + "\n" + reply.message;
          history.prepend(p);
        }
        if (more) {
          const older = document.createElement("button");
          older.textContent = "Earlier replies";
          older.onclick = () => run(() => thread(items.at(-1).id), older);
          history.prepend(older);
        }
      }
      details.ontoggle = () => {
        if (details.open) {
          history.textContent = "Loading…";
          run(() => thread().catch(err => { history.textContent = err.message; }));
        }
      };
      const editor = card.querySelector("form");
      if (!editor) continue;
      const close = editor.querySelector("button[type=button]");
      if (close) close.onclick = () => run(async () => {
        if (!confirm("Close this ticket? Only support can reopen it.")) return;
        await api(path + "/close", "POST");
        if (card.isConnected) await draw(0);
      }, close);
      editor.onsubmit = e => {
        e.preventDefault();
        const {message,status,priority} = Object.fromEntries(new FormData(editor));
        run(async () => {
          if (isAdmin) {
            if (!confirm(message.trim() ? "Send this reply and update the ticket?" : "Update this ticket?")) return;
            await api("admin/" + path, "PATCH", {status, priority, admin_note:message.trim() || null});
          } else await api(path + "/replies", "POST", {message});
          notify("Ticket updated.");
          if (card.isConnected) await draw(0);
        }, editor.querySelector("button[type=submit]"));
      };
    }
    pager(node, offset, 50, more, draw);
  } catch (error) {
    if (loading.isConnected) loading.textContent = error.message || "Could not load tickets.";
  }
}
function editNews(item = {}) {
  const editor = $("newsEditor");
  const local = value => {
    if (!value) return "";
    const date = new Date(value);
    return new Date(date.getTime() - date.getTimezoneOffset()*60000).toISOString().slice(0,16);
  };
  editor.innerHTML = `<h2>${item.id ? "Edit announcement" : "New announcement"}</h2>
    <div class="actions"><label>Type<select name="kind">${supportOptions(newsKinds,item.kind)}</select></label>
      <label>Audience<select name="audience">${supportOptions({All:"All users",Free:"Free",Pro:"Pro",Business:"Business"},item.audience)}</select></label></div>
    <label>Title<input name="title" maxlength="140" required value="${esc(item.title)}"></label>
    <label>Message<textarea name="body" rows="4" maxlength="4000" required>${esc(item.body)}</textarea></label>
    <div class="actions"><label>Publication<select name="action">${supportOptions({draft:"Save draft",publish:"Publish now",schedule:"Schedule"},item.status === "Scheduled" ? "schedule" : item.status === "Published" ? "publish" : "draft")}</select></label>
      <label>Publish at<input name="publish_at" type="datetime-local" value="${local(item.publish_at)}"></label>
      <label>Expires at (optional)<input name="expires_at" type="datetime-local" value="${local(item.expires_at)}"></label></div>
    <p class="sub">Times use your local time zone. Saving a draft removes it from notification centers.</p>
    <article class="item break-words"><small>Notification preview</small><p class="whitespace-pre-wrap"></p></article>
    <div class="actions"><button type="submit" class="primary"></button>${item.id ? '<button type="button">Cancel edit</button>' : ""}</div>`;
  const fields = editor.elements;
  editor.oninput = () => {
    const scheduled = fields.action.value === "schedule";
    fields.publish_at.parentElement.hidden = !scheduled;
    fields.publish_at.required = scheduled;
    editor.querySelector("article p").textContent = fields.title.value + "\n" + fields.body.value;
    editor.querySelector("button").textContent = fields.action.selectedOptions[0].textContent;
  };
  editor.oninput();
  if (item.id) editor.querySelector("button[type=button]").onclick = () => editNews();
  form("newsEditor", async () => {
    const data = Object.fromEntries(new FormData(editor));
    data.publish_at = data.action === "schedule" ? new Date(data.publish_at).toISOString() : null;
    data.expires_at = data.expires_at ? new Date(data.expires_at).toISOString() : null;
    if (!confirm(fields.action.selectedOptions[0].textContent + " · " + fields.audience.selectedOptions[0].textContent + "?")) return;
    await api("admin/announcements" + (item.id ? "/" + encodeURIComponent(item.id) : ""), item.id ? "PATCH" : "POST", data);
    if (!editor.isConnected) return;
    notify("Announcement saved.");
    editNews();
    await Promise.all([listNews(),loadNotifications()]);
  });
}
async function listNews(offset = 0) {
  const list = $("newsList");
  list.textContent = "Loading announcements…";
  try {
    const {items, more} = await api("admin/announcements?offset=" + offset);
    if (!list.isConnected) return;
    list.textContent = items.length ? "" : "No announcements yet.";
    for (const n of items) {
      const article = document.createElement("article");
      article.className = "panel break-words";
      article.innerHTML = `<div class="row"><strong>${esc(n.title)}</strong><span class="badge">${esc(n.status)}</span></div>
        <small>${esc(newsKinds[n.kind])} · ${esc(n.audience)}${n.publish_at ? " · " + new Date(n.publish_at).toLocaleString() : ""}
        ${n.expires_at ? " · Expires " + new Date(n.expires_at).toLocaleString() : ""}</small>
        <p class="whitespace-pre-wrap">${esc(n.body)}</p>`;
      if (!n.archived) {
        const actions = document.createElement("div");
        actions.className = "actions";
        actions.innerHTML = "<button>Edit</button><button>Archive</button>";
        actions.firstChild.onclick = () => { editNews(n); $("newsEditor").elements.title.focus(); };
        actions.lastChild.onclick = () => run(async () => {
          if (!confirm("Archive this announcement and remove it from notification centers?")) return;
          await api("admin/announcements/" + encodeURIComponent(n.id) + "/archive","POST");
          if (list.isConnected) { editNews(); await Promise.all([listNews(offset),loadNotifications()]); }
        }, actions.lastChild);
        article.append(actions);
      }
      list.append(article);
    }
    pager(list,offset,20,more,listNews);
  } catch (error) { list.textContent = error.message; }
}
async function loadPlatformSettings() {
  const body = $("platformSettingsBody");
  if (!body) return;
  body.textContent = "Loading platform settings…";
  try {
    const s = await api("admin/platform/settings");
    if (!body.isConnected) return;
    body.replaceChildren();
    const frm = document.createElement("form");
    frm.id = "platformSettingsForm";

    frm.innerHTML = `<label>Message<textarea maxlength="500" id="pmAnnouncement" rows="4"></textarea></label>
      <p class="sub">Leave the message empty to remove the current announcement.</p>
      <button type="submit" class="primary">Save announcement</button>
      <p role="status" id="pmStatus"></p>`;
    frm.querySelector("textarea").value = s.announcement || "";
    frm.onsubmit = event => {
      event.preventDefault();
      const announcement = frm.querySelector("textarea").value.trim();
      if (!confirm(announcement ? "Publish this announcement to all users?" : "Remove the announcement?")) return;
      run(async () => {
        await api("admin/platform/settings", "PATCH", { announcement });
        if (!frm.isConnected) return;
        frm.querySelector("#pmStatus").textContent = "Announcement saved.";
        platformBannerText = announcement;
        platformBannerDismissed = false;
        renderPlatformBanner();
      }, frm.querySelector("button"));
    };
    body.append(frm);
  } catch (err) {
    if (!body.isConnected) return;
    body.replaceChildren();
    const p = document.createElement("p");
    p.setAttribute("role", "alert");
    p.textContent = err?.message || "Could not load platform settings.";
    body.append(p);
  }
}
const inquiryStates = ["New","Under review","Awaiting response","Approved","Rejected","Resolved"];

async function loadSubscriptionMatrix(mask = false) {
  const body = $("subscriptionMatrixBody");
  try {
    const {items} = await api("admin/plans");
    if (!body.isConnected) return;
    body.innerHTML = "<p>Review proposed prices, allowances and features. Saving a draft leaves customer access and billing unchanged.</p>";
    for (const p of items) {
      const row = document.createElement("details");
      const features = ["multi_format_import","priority_indexing","branding","audit_exports"];
      row.innerHTML = `<summary>${esc(p.plan)} · ₹${Number(p.price).toLocaleString("en-IN")}/month · ${Number(p.documents)} PDFs · ${p.pages == null ? "Unlimited" : Number(p.pages)} pages per PDF</summary>
        <form><div class="business-grid">
          <label>Monthly price (₹)<input required name="price" type="number" min="${p.plan === "Free" ? 0 : 1}" max="1000000" value="${Number(p.price)}" ${p.plan === "Free" ? "readonly" : ""}></label>
          <label>PDFs per month<input required name="documents" type="number" min="1" max="1000" value="${Number(p.documents)}"></label>
          ${p.pages == null ? "<small>Business retains its page policy and processing safeguards.</small>" : `<label>Pages per PDF<input required name="pages" type="number" min="1" max="300" value="${Number(p.pages)}"></label>`}
          <label>Trial days<input required name="trial_days" type="number" min="1" max="365" value="${Number(p.trial_days)}"></label>
          ${features.map(k=>`<label><input type="checkbox" name="features" value="${k}" ${p.features.includes(k)?"checked":""}> ${k.replaceAll("_"," ")}</label>`).join("")}
        </div><button type="submit">Save ${esc(p.plan)} draft</button></form>`;
      body.append(row);
      const editor = row.querySelector("form");
      editor.onsubmit = event => {
        event.preventDefault();
        if (!confirm("Save the " + p.plan + " proposal for review?")) return;
        const data = new FormData(editor);
        run(async () => {
          await api("admin/plans/" + encodeURIComponent(p.plan), "PATCH", {
            price:Number(data.get("price")), documents:Number(data.get("documents")),
            pages:data.has("pages") ? Number(data.get("pages")) : null,
            trial_days:Number(data.get("trial_days")), features:data.getAll("features")
          });
          notify("Draft saved. Live plans are unchanged.");
          if (body.isConnected) await loadSubscriptionMatrix(mask);
        },editor.querySelector("button"));
      };
    }
    body.insertAdjacentHTML("beforeend",'<h3>Subscription history</h3><button>Manage complimentary access</button><div id="subscriptionHistory"></div>');
    body.querySelector(":scope > button").onclick = () => run(() => admin("Users"));
    const history = body.querySelector("#subscriptionHistory");
    async function page(offset) {
      const {items,more} = await api("admin/subscriptions?offset=" + offset);
      history.textContent = items.length ? "" : "No subscription history yet.";
      for (const entry of items) {
        const line = document.createElement("div");
        line.className = "item";
        const expiry = entry.expires?.startsWith("9999") ? "until revoked" : entry.expires ? new Date(entry.expires).toLocaleString() : "no expiry recorded";
        line.textContent = [maskEmail(entry.email,mask),entry.plan,entry.complimentary ? "Complimentary" : "Standard",entry.status,new Date(entry.started).toLocaleString() + " – " + expiry].join(" · ");
        history.append(line);
      }
      pager(history,offset,20,more,page);
    }
    await page(0);
  } catch {
    if (body.isConnected) body.insertAdjacentHTML("beforeend",'<p role="alert">Unable to load all plan details. Reopen Plans to retry.</p>');
  }
}
async function listInquiries(offset, status = "open", mask = false) {
  const node = $("inquiries");
  node.inert = true;
  node.setAttribute("aria-busy", "true");
  try {
    const params = new URLSearchParams({ offset, status, details:true, q:$("inquiryQuery").value.trim() });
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
      <div>${esc(item.name || "Applicant")} · Request ${esc(item.id)}</div>
      <p>${esc(item.message)}</p>
      <span class="badge">${esc(item.status)}</span>
      <details><summary>Review inquiry</summary>
        ${item.response ? `<div>Last response · ${esc(item.response)}</div>` : ""}
        <form>
          <label>Status<select name="status">${inquiryStates.map(s=>`<option ${s === item.status ? "selected" : ""}>${s}</option>`).join("")}</select></label>
          <label>In-app reply<textarea name="response" maxlength="1500"></textarea></label>
          <small>Choose Awaiting response to request more information. Approval leaves access unchanged.</small>
          <button type="submit">Notify applicant</button>
        </form>
        <button type="button">Grant Business separately</button>
      </details>`;
      const editor = card.querySelector("form");
      editor.onsubmit = event => {
        event.preventDefault();
        const response = editor.elements.response.value.trim();
        const next = editor.elements.status.value;
        if (next === "Awaiting response" && !response) return notify("Include a question for the applicant.");
        if (next === item.status && !response) return notify("Change status or enter a reply.");
        if (!confirm(`Send the ${next} update to ${maskEmail(item.email,mask)}?`)) return;
        run(async () => {
          await api("admin/inquiries/" + encodeURIComponent(item.id),"PATCH",{status:next,response});
          if (card.isConnected) await listInquiries(offset,status,mask);
        },editor.querySelector("button"));
      };
      const grant = card.querySelector('button[type="button"]');
      grant.onclick = () => run(async () => {
        if (!confirm(`Grant complimentary Business until revoked for ${maskEmail(item.email,mask)}? Only Free accounts qualify here.`)) return;
        await api("admin/users/" + encodeURIComponent(item.user_id) + "/access","PATCH",{plan:"Business",expected:"Free"});
        notify("Business granted. Inquiry status is unchanged.");
      },grant);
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
    const params = new URLSearchParams({offset});
    for (const [key,id] of [["q","auditQ"],["start","auditFrom"],["end","auditTo"]]) {
      if ($(id)?.value) params.set(key, $(id).value.trim());
    }
    const revision = node.dataset.revision = String(Number(node.dataset.revision || 0) + 1);
    if (onRows) onRows([]);
    const { items, more } = await api("admin/audit?" + params);
    if (node.dataset.revision !== revision) return;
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
        <div><small>Actor: ${esc(maskEmail(entry.actor_email, mask))} · Target: ${esc(details.target_email ? maskEmail(details.target_email, mask) : entry.target || details.target_user_id || "—")}</small></div>
        <small>${esc(entry.result || "Completed")}</small>
        ${details.reason && !mask ? `<small>Reason: ${esc(details.reason)}</small>` : ""}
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

function appendMentionText(container, text) {
  const raw = String(text ?? "");
  const re = /(@[A-Za-z0-9._%+-]+(?:@[A-Za-z0-9.-]+\.[A-Za-z]{2,})?)/g;
  let last = 0;
  let m;
  while ((m = re.exec(raw)) !== null) {
    if (m.index > last) {
      container.append(document.createTextNode(raw.slice(last, m.index)));
    }
    const span = document.createElement("span");
    span.className = "ws-mention";
    span.textContent = m[1];
    container.append(span);
    last = re.lastIndex;
  }
  if (last < raw.length) {
    container.append(document.createTextNode(raw.slice(last)));
  }
}

async function workspace(id) {
  const view = ++viewVersion;
  const path = "workspaces/" + id, w = await api(path);
  if (view !== viewVersion) return;
  const canManage = Boolean(w.owned || w.role === "admin");
  const deptLabel = [w.brand_name,w.department].filter(Boolean).join(" · ");
  show("Workspaces", `<button id="spacesBack" class="plain">← Workspaces</button>
    <div class="row ws-header-row">
      <h1>${esc(w.name)}</h1>
      <div class="actions" id="wsHeaderBadges"></div>
    </div>
    <div id="management"></div>
    <div id="wsSettings"></div>
    <section class="panel">
      <h2>Workspace knowledge</h2>
      <form id="wsSearch" class="actions">
        <input id="wsQuestion" aria-label="Search shared documents" placeholder="Search shared documents" required minlength="2" maxlength="300">
        <select id="wsCollection" aria-label="Department"></select>
        <button type="submit">Find passages</button>
      </form>
      <div id="wsHits" aria-live="polite"></div>
    </section>
    <h2>Shared documents</h2>
    <div id="sharedDocs"></div>
    <section id="readerText" hidden class="panel"></section>
    <section id="wsCommentsPanel" class="panel">
      <h2>Comments &amp; Mentions</h2>
      <form id="wsCommentForm" class="ws-comment-form">
        <label for="wsCommentBody">Add a comment (use @email to mention a teammate)</label>
        <textarea id="wsCommentBody" rows="2" maxlength="2000" required placeholder="Share feedback or @mention a teammate…"></textarea>
        <div class="actions ws-comment-actions">
          <select id="wsCommentDoc" aria-label="Related document" class="w-auto"></select>
          <select id="wsKind" aria-label="Post type"><option value="comment">Comment</option></select>
          <label id="wsPageLabel" hidden>Page <input type="number" id="wsPage" min="1" max="300" value="1"></label>
          <select id="wsThread" aria-label="Reply to"><option value="">New conversation</option></select>
          <button type="submit" class="primary">Post comment</button>
        </div>
      </form>
      <div id="wsCommentsList" aria-live="polite">Loading comments…</div>
    </section>
    <section id="wsActivityPanel" class="panel">
      <h2>Activity History</h2>
      <div id="wsActivityList" aria-live="polite">Loading activity…</div>
    </section>`);
  click("spacesBack", spaces);
  const collection = $("wsCollection");
  collection.add(new Option("All departments",""));
  for (const dept of new Set(w.documents.map(d => d.department).filter(Boolean))) collection.add(new Option(dept,dept));
  const hits = $("wsHits");
  form("wsSearch", async () => {
    const query = new URLSearchParams({q:$("wsQuestion").value.trim(), department:collection.value});
    const result = await api(path + "/knowledge?" + query);
    if (!hits.isConnected) return;
    hits.replaceChildren();
    for (const hit of result.items) {
      const doc = w.documents.find(d => d.id === hit.document_id);
      if (!doc) continue;
      const excerpt = document.createElement("p");
      excerpt.textContent = hit.excerpt.replace(/<\/?b>/gi,"");
      const open = document.createElement("button");
      open.textContent = doc.filename + " · Page " + hit.page_number;
      open.onclick = () => read(doc,hit.page_number);
      hits.append(open,excerpt);
    }
    if (!hits.children.length) hits.textContent = "No matching passages in accessible documents.";
  });
  if (canManage) {
    const settings = $("wsSettings");
    settings.innerHTML = `<details class="panel"><summary>Team settings and usage</summary>
      <form class="actions" id="wsBrand">
        <label>Team name <input id="wsBrandName" maxlength="120"></label>
        <label>Department <input id="wsDept" maxlength="120"></label>
        <label>Accent <input id="wsColor" type="color"></label>
        <button type="submit">Save branding</button>
      </form><p id="wsUsage"></p></details>`;
    $("wsBrandName").value = w.brand_name || "";
    $("wsDept").value = w.department || "";
    $("wsColor").value = w.brand_color || "#3866cc";
    form("wsBrand",async () => {
      await api(path + "/settings","PATCH",{brand_name:$("wsBrandName").value, department:$("wsDept").value, brand_color:$("wsColor").value});
      await workspace(id);
    });
    const usage = $("wsUsage");
    run(async () => {
      const stats = await api(path + "/usage");
      usage.textContent = "Last 30 days · " + stats.active_members + " active members · " + stats.reads + " page reads · " + stats.searches + " searches · " + stats.posts + " posts";
    });
  }
  const badgeWrap = $("wsHeaderBadges");
  if (deptLabel) {
    const deptBadge = document.createElement("span");
    deptBadge.className = "badge ws-brand-badge";
    deptBadge.textContent = deptLabel;
    if (w.brand_color) deptBadge.style.borderLeft = "6px solid " + w.brand_color;
    badgeWrap.append(deptBadge);
  }
  const myRoleBadge = document.createElement("span");
  myRoleBadge.className = "badge";
  myRoleBadge.textContent = w.owned ? "Owner" : (w.role ? String(w.role) : "Reader");
  badgeWrap.append(myRoleBadge);

  const list = $("sharedDocs"), reader = $("readerText");
  let revision = 0;
  async function read(d, page) {
    const turn = ++revision;
    reader.hidden = false;
    reader.textContent = "Reading…";
    try {
      const data = await api(path + "/documents/" + d.id + "/pages/" + page);
      if (!reader.isConnected || turn !== revision) return;
      reader.innerHTML = `<h3>${esc(data.filename)} · ${page} / ${d.page_count}</h3><div class="actions"><button id="earlier">Previous</button><button id="later">Next</button></div><article></article>`;
      reader.querySelector("article").textContent = data.content || "No text on this page.";
      $("earlier").disabled = page <= 1;
      $("later").disabled = page >= d.page_count;
      click("earlier", () => read(d, page - 1));
      click("later", () => read(d, page + 1));
      reader.scrollIntoView({ block: "start" });
    } catch (e) { if (turn === revision) reader.textContent = e.message; }
  }
  for (const d of (w.documents || [])) {
    const row = document.createElement("section");
    row.className = "item row";
    const info = document.createElement("div");
    const title = document.createElement("strong");
    title.textContent = d.filename;
    const br = document.createElement("br");
    const detail = document.createElement("small");
    detail.textContent = [d.page_count + " pages", d.department, d.minimum_role && d.minimum_role + " and above"].filter(Boolean).join(" · ");
    info.append(title, br, detail);
    if (d.approval_status) {
      const apStatus = String(d.approval_status).toLowerCase();
      const apBadge = document.createElement("span");
      apBadge.className = "badge ws-inline-badge ws-approval-" + apStatus.replace(/[^a-z]/g, "");
      apBadge.textContent = apStatus;
      info.append(document.createTextNode(" "), apBadge);
    }
    const actionsWrap = document.createElement("div");
    actionsWrap.className = "actions";
    const readBtn = document.createElement("button");
    readBtn.type = "button";
    readBtn.textContent = "Read";
    readBtn.onclick = () => run(() => read(d, 1), readBtn);
    actionsWrap.append(readBtn);
    if (canManage) {
      const approveBtn = document.createElement("button");
      approveBtn.type = "button";
      approveBtn.textContent = "Approve";
      approveBtn.onclick = () => run(async () => {
        await api(path + "/documents/" + encodeURIComponent(d.id) + "/approval", "PATCH", { status: "approved" });
        notify("Document approved.");
        await workspace(id);
      }, approveBtn);
      const rejectBtn = document.createElement("button");
      rejectBtn.type = "button";
      rejectBtn.className = "danger";
      rejectBtn.textContent = "Reject";
      rejectBtn.onclick = () => run(async () => {
        await api(path + "/documents/" + encodeURIComponent(d.id) + "/approval", "PATCH", { status: "rejected" });
        notify("Document rejected.");
        await workspace(id);
      }, rejectBtn);
      actionsWrap.append(approveBtn, rejectBtn);
    }
    if (w.owned) {
      const access = document.createElement("select");
      access.setAttribute("aria-label","Minimum role for " + d.filename);
      for (const role of ["viewer","editor","admin"]) access.add(new Option(role,role));
      access.value = d.minimum_role || "viewer";
      const dept = document.createElement("input");
      dept.setAttribute("aria-label","Department for " + d.filename);
      dept.maxLength = 120;
      dept.placeholder = "Department";
      dept.value = d.department || "";
      const save = document.createElement("button");
      save.textContent = "Save access";
      save.onclick = () => run(async () => {
        await api(path + "/documents/" + d.id + "/permissions","PATCH",{minimum_role:access.value,department:dept.value.trim()});
        await workspace(id);
      },save);
      actionsWrap.append(access,dept,save);
      const stopBtn = document.createElement("button");
      stopBtn.type = "button";
      stopBtn.textContent = "Stop sharing";
      stopBtn.onclick = () => run(async () => {
        if (!confirm("Stop sharing and delete this document’s workspace discussion?")) return;
        await api(path + "/documents/" + d.id, "DELETE");
        await workspace(id);
      }, stopBtn);
      actionsWrap.append(stopBtn);
    }
    row.append(info, actionsWrap);
    list.append(row);
  }
  if (!list.children.length) list.textContent = "No PDFs shared yet.";

  // Populate comment document selector safely
  const docSel = $("wsCommentDoc");
  if (docSel) {
    const allOpt = document.createElement("option");
    allOpt.value = "";
    allOpt.textContent = "General workspace comment";
    docSel.append(allOpt);
    for (const d of (w.documents || [])) {
      const opt = document.createElement("option");
      opt.value = d.id;
      opt.textContent = d.filename;
      docSel.append(opt);
    }
  }

  const thread = $("wsThread"), kind = $("wsKind");
  if (canManage || w.role === "editor") {
    kind.add(new Option("Shared note","note"));
    kind.add(new Option("Page annotation","annotation"));
  }
  kind.onchange = () => { $("wsPageLabel").hidden = kind.value !== "annotation"; };
  thread.onchange = () => {
    docSel.disabled = Boolean(thread.value);
    if (thread.value) docSel.value = thread.selectedOptions[0].dataset.doc || "";
  };
  async function loadComments() {
    const cList = $("wsCommentsList");
    if (!cList) return;
    try {
      const res = await api(path + "/comments");
      if (!cList.isConnected) return;
      const items = Array.isArray(res) ? res : (res?.items || []);
      cList.replaceChildren();
      thread.length = 1;
      thread.onchange();
      for (const root of items.filter(c => !c.parent_id)) {
        const opt = new Option("Reply to " + root.body.slice(0,40),root.id);
        opt.dataset.doc = root.document_id || "";
        thread.add(opt);
      }
      const cards = new Map();
      if (!items.length) {
        const empty = document.createElement("small");
        empty.textContent = "No comments yet. Start the discussion above.";
        cList.append(empty);
        return;
      }
      for (const c of items) {
        const card = document.createElement("article");
        card.className = "ws-comment-item";
        const head = document.createElement("div");
        head.className = "row";
        const author = document.createElement("strong");
        author.textContent = c.author_name || c.author_email || "Member";
        const ts = document.createElement("small");
        ts.textContent = c.created_at ? new Date(c.created_at).toLocaleString() : "";
        head.append(author, ts);
        const bodyP = document.createElement("p");
        bodyP.className = "ws-comment-body";
        appendMentionText(bodyP, c.body || c.content || "");
        card.append(head);
        const context = document.createElement("small");
        context.textContent = c.parent_id ? "Reply" : (c.kind || "comment");
        if (c.page_number) context.textContent += " · Page " + c.page_number;
        card.append(context);
        const documentName = (w.documents || []).find(d => d.id === c.document_id)?.filename;
        if (documentName) {
          const dbadge = document.createElement("span");
          dbadge.className = "badge ws-inline-badge";
          dbadge.textContent = documentName;
          card.append(dbadge);
        }
        card.append(bodyP);
        cards.set(c.id,card);
        if (!c.parent_id) cList.append(card);
      }
      for (const c of items.filter(c => c.parent_id).reverse()) {
        (cards.get(c.parent_id) || cList).append(cards.get(c.id));
      }
    } catch {
      if (!cList.isConnected) return;
      cList.textContent = "Comments unavailable.";
    }
  }

  async function loadActivity() {
    const aList = $("wsActivityList");
    if (!aList) return;
    try {
      const res = await api(path + "/activity");
      if (!aList.isConnected) return;
      const items = Array.isArray(res) ? res : (res?.items || []);
      aList.replaceChildren();
      if (!items.length) {
        const empty = document.createElement("small");
        empty.textContent = "No activity recorded yet.";
        aList.append(empty);
        return;
      }
      for (const ev of items) {
        const row = document.createElement("div");
        row.className = "item ws-activity-item";
        const top = document.createElement("div");
        top.className = "row";
        const act = document.createElement("strong");
        act.textContent = ev.action || "Event";
        const ts = document.createElement("small");
        ts.textContent = ev.created_at ? new Date(ev.created_at).toLocaleString() : "";
        top.append(act, ts);
        const meta = document.createElement("small");
        meta.textContent = (ev.actor_email || ev.actor_name || "System") + (ev.summary ? " · " + ev.summary : "");
        row.append(top, meta);
        aList.append(row);
      }
    } catch {
      if (!aList.isConnected) return;
      aList.textContent = "Activity history unavailable.";
    }
  }

  form("wsCommentForm", async () => {
    const textVal = $("wsCommentBody").value.trim();
    if (!textVal) return;
    const docId = $("wsCommentDoc").value || null;
    await api(path + "/comments", "POST", { body: textVal, document_id: docId, kind:kind.value, parent_id:thread.value || null, page_number:kind.value === "annotation" ? Number($("wsPage").value) : null });
    $("wsCommentBody").value = "";
    notify("Comment posted.");
    await Promise.all([loadComments(), loadActivity()]);
  });

  run(loadComments);
  run(loadActivity);

  if (!w.owned) return;
  const available = (await libraryDocuments()).filter(d => d.status === "ready" && !w.documents.some(x => x.id === d.id));
  if (!list.isConnected) return;
  $("management").innerHTML = `<form class="actions panel" id="invite"><label for="readerEmail">Reader email</label><input id="readerEmail" type="email" required><button type="submit">Invite in app</button></form>
    <p>Invitations appear under Workspaces. Invitations expire in seven days. You can remove a pending invitation at any time.</p>
    <div id="readers"></div>
    <form class="actions panel" id="shareDoc"><label for="sharedId">Ready PDF</label><select id="sharedId">${options(available.map(d => [d.id, d.filename]))}</select>
      <label>Minimum role <select id="wsMinimum"><option>viewer</option><option>editor</option><option>admin</option></select></label>
      <label>Department <input id="wsDepartment" maxlength="120"></label>
      <label><input id="wsPending" type="checkbox"> Require approval</label>
      <button type="submit" ${available.length ? "" : "disabled"}>Share with readers</button></form>
    <section id="wsTransferPanel" class="panel">
      <h3>Transfer Ownership</h3><p>Stop sharing all documents first. Your files stay private and you become a workspace administrator.</p>
      <form id="wsTransferForm" class="actions ws-transfer-form">
        <label for="wsTransferTarget">New owner (accepted member)</label>
        <select id="wsTransferTarget"></select>
        <label for="wsTransferConfirm">Type TRANSFER to confirm</label>
        <input id="wsTransferConfirm" type="text" placeholder="TRANSFER" autocomplete="off">
        <button type="submit" id="wsTransferBtn" class="danger">Transfer ownership</button>
      </form>
    </section>
    <button class="plain danger" id="removeSpace">Delete workspace</button>`;
  const readersEl = $("readers");
  const acceptedMembers = [];
  for (const m of (w.members || [])) {
    if (m.accepted) acceptedMembers.push(m);
    const mRow = document.createElement("section");
    mRow.className = "item row";
    const info = document.createElement("div");
    const strong = document.createElement("strong");
    strong.textContent = m.email;
    const br = document.createElement("br");
    const detail = document.createElement("small");
    detail.textContent = (m.accepted ? "Accepted" : "Pending") + (m.role ? " · " + m.role : "") + (m.expires_at ? " · Expires " + new Date(m.expires_at).toLocaleString() : "");
    info.append(strong, br, detail);
    const acts = document.createElement("div");
    acts.className = "actions";
    const roleSel = document.createElement("select");
    roleSel.className = "ws-role-select w-auto";
    roleSel.setAttribute("aria-label", "Role for " + m.email);
    const curRole = String(m.role || "viewer").toLowerCase();
    for (const r of ["admin", "editor", "viewer"]) {
      const opt = document.createElement("option");
      opt.value = r;
      opt.textContent = r;
      if (r === curRole) opt.selected = true;
      roleSel.append(opt);
    }
    roleSel.onchange = () => run(async () => {
      await api(path + "/members/" + encodeURIComponent(m.user_id) + "/role", "PATCH", { role: roleSel.value });
      notify("Member role updated to " + roleSel.value + ".");
      await loadActivity();
    }, roleSel);
    const rmBtn = document.createElement("button");
    rmBtn.type = "button";
    rmBtn.textContent = "Remove";
    rmBtn.onclick = () => run(async () => {
      await api(path + "/members/" + m.user_id, "DELETE");
      await workspace(id);
    }, rmBtn);
    acts.append(roleSel, rmBtn);
    mRow.append(info, acts);
    readersEl.append(mRow);
  }
  const transferSel = $("wsTransferTarget");
  if (transferSel) {
    if (!acceptedMembers.length) {
      const opt = document.createElement("option");
      opt.value = "";
      opt.textContent = "No accepted members available";
      transferSel.append(opt);
      $("wsTransferBtn").disabled = true;
    } else {
      for (const m of acceptedMembers) {
        const opt = document.createElement("option");
        opt.value = m.user_id;
        opt.textContent = m.email;
        transferSel.append(opt);
      }
    }
  }
  form("wsTransferForm", async () => {
    const targetId = $("wsTransferTarget").value;
    const confirmText = $("wsTransferConfirm").value.trim();
    if (!targetId) {
      notify("Select an accepted member to transfer ownership.");
      return;
    }
    if (confirmText !== "TRANSFER") {
      notify("Type TRANSFER in all caps to confirm ownership transfer.");
      return;
    }
    await api(path + "/transfer", "POST", { new_owner_id: targetId, confirm: "TRANSFER" });
    notify("Workspace ownership transferred.");
    await workspace(id);
  });
  form("invite", async () => {
    await api(path + "/members", "POST", { email: $("readerEmail").value.trim() });
    await workspace(id);
  });
  form("shareDoc", async () => {
    await api(path + "/documents/" + $("sharedId").value, "POST", {minimum_role:$("wsMinimum").value,department:$("wsDepartment").value.trim(),approval_status:$("wsPending").checked ? "pending" : "approved"});
    await workspace(id);
  });
  click("removeSpace", async () => {
    if (!confirm("Remove this workspace and all reader access? Your original PDFs will be kept.")) return;
    await api(path, "DELETE");
    await spaces();
  });
}

/* ============================================================
   Phase 7: Study Center (Student & Examination Mode)
   ============================================================ */
let studyExamTimerId = null;
function clearStudyExamTimer() {
  if (studyExamTimerId !== null) {
    clearInterval(studyExamTimerId);
    studyExamTimerId = null;
  }
}
function downloadMarkdownFile(filename, markdown) {
  const safeName = String(filename || "study-notes")
    .replace(/[^a-z0-9._-]+/gi, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 80) || "study-notes";
  const blob = new Blob([String(markdown ?? "")], { type: "text/markdown;charset=utf-8" });
  const link = document.createElement("a");
  link.href = URL.createObjectURL(blob);
  link.download = safeName.endsWith(".md") ? safeName : safeName + ".md";
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}
function downloadRevisionCalendar(plan, time) {
  const escape = text => String(text).replace(/\\/g, "\\\\").replace(/[\r\n]+/g, "\\n").replace(/[,;]/g, "\\$&");
  const stamp = new Date().toISOString().replace(/[-:]/g, "").split(".")[0] + "Z";
  const lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//DocuMind//Study Planner//EN"];
  for (const day of plan.schedule) {
    const date = day.date.replaceAll("-", "");
    lines.push("BEGIN:VEVENT", "UID:" + plan.id + "-" + date + "@documind",
      "DTSTAMP:" + stamp, "DTSTART:" + date + "T" + time.replace(":", "") + "00",
      "DURATION:PT" + plan.daily_goal_minutes + "M", "SUMMARY:Revise " + escape(plan.subject),
      "DESCRIPTION:" + escape(day.topics.join(", ")), "BEGIN:VALARM", "TRIGGER:-PT10M",
      "ACTION:DISPLAY", "DESCRIPTION:Revision in 10 minutes", "END:VALARM", "END:VEVENT");
  }
  lines.push("END:VCALENDAR", "");
  // Calendar lines wrap at 75 bytes without splitting Unicode characters.
  const encoder = new TextEncoder();
  const calendar = lines.map(line => {
    let folded = "", bytes = 0;
    for (const char of line) {
      const size = encoder.encode(char).length;
      if (bytes + size > 75) {
        folded += "\r\n ";
        bytes = 1;
      }
      folded += char;
      bytes += size;
    }
    return folded;
  }).join("\r\n");
  const link = document.createElement("a");
  link.href = URL.createObjectURL(new Blob([calendar], { type: "text/calendar;charset=utf-8" }));
  link.download = "revision.ics";
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}
function formatStudyCountdown(totalSeconds) {
  const s = Math.max(0, Math.floor(Number(totalSeconds) || 0));
  const m = Math.floor(s / 60);
  const rem = s % 60;
  return String(m).padStart(2, "0") + ":" + String(rem).padStart(2, "0");
}
function renderMindmapNodeEl(node, depth = 0) {
  const label = node?.root || node?.title || node?.label || node?.topic || node?.name || String(node ?? "Topic");
  const children = Array.isArray(node?.children)
    ? node.children
    : Array.isArray(node?.subtopics)
      ? node.subtopics
      : Array.isArray(node?.branches)
        ? node.branches
        : [];
  const page = node?.page || node?.page_number || null;
  if (!children.length) {
    const leaf = document.createElement("div");
    leaf.className = "mindmap-leaf";
    leaf.textContent = label;
    if (page) {
      const citeSpan = document.createElement("span");
      citeSpan.className = "mindmap-cite";
      citeSpan.textContent = "(p. " + page + ")";
      leaf.append(citeSpan);
    }
    return leaf;
  }
  const details = document.createElement("details");
  details.className = "mindmap-node";
  if (depth < 2) details.open = true;
  const summary = document.createElement("summary");
  summary.textContent = label;
  if (page) {
    const citeSpan = document.createElement("span");
    citeSpan.className = "mindmap-cite";
    citeSpan.textContent = "(p. " + page + ")";
    summary.append(citeSpan);
  }
  const box = document.createElement("div");
  box.className = "mindmap-children";
  for (const child of children) {
    box.append(renderMindmapNodeEl(child, depth + 1));
  }
  details.append(summary, box);
  return details;
}
function renderStudyMarkdownFromData(material) {
  const content = material.content;
  if (typeof content === "string") return content;
  const parts = ["# " + material.title];
  const page = n => n ? " (p. " + n + ")" : "";
  const line = (text, n) => parts.push("- " + text + page(n));
  const point = p => line(p.text || p.summary || p.detail, p.page_number);
  for (const section of content.sections || []) {
    if (!(section.points?.length || section.bullets?.length)) continue;
    parts.push("## " + section.heading + page(section.page_number));
    for (const bullet of section.bullets || []) line(bullet);
    for (const p of section.points || []) point(p);
  }
  for (const c of content.concepts || []) line(c.term + " (" + c.frequency + " mentions, pp. " + c.pages.join(", ") + ") — " + c.context);
  for (const d of content.definitions || []) line(d.term + " — " + d.definition, d.page_number);
  for (const f of content.formulas || []) line(f.expression, f.page_number);
  for (const p of content.bullets || content.points || []) {
    point(p);
    if (p.plain_tip) line(p.plain_tip);
    if (p.keywords?.length) line("Keywords: " + p.keywords.join(", "));
  }
  if (content.important_questions?.length) {
    parts.push("## Important questions for exam practice");
    if (content.priority_basis) parts.push(content.priority_basis);
    for (const q of content.important_questions) {
      line(q.question + (q.frequency ? " · " + q.frequency + " matching passages" : ""), q.page_number);
      line("Evidence: " + q.evidence, q.page_number);
    }
  }
  for (const branch of content.children || []) {
    parts.push("## " + branch.label + page(branch.page));
    for (const leaf of branch.children || []) line(leaf.label, leaf.page);
  }
  for (const t of content.topics || []) {
    const sources = t.matches?.map(m => m.filename + page(m.page_number)).join(", ");
    line(t.topic + " — " + (t.status || t.frequency + " appearances, " + t.priority + " priority") + (sources ? " — " + sources : ""));
  }
  for (const c of content.clusters || []) {
    line(c.question + " (" + c.frequency + " appearances)");
    for (const o of c.occurrences || []) line(o.filename, o.page_number);
  }
  if (parts.length === 1) parts.push("No matching material found. Try a different topic or document.");
  if (content.disclaimer) parts.push("", content.disclaimer);
  return parts.join("\n");
}
function renderStudyChips(container, items, variant = "") {
  container.replaceChildren();
  if (!items || !items.length) {
    const none = document.createElement("small");
    none.textContent = "None recorded yet.";
    container.append(none);
    return;
  }
  for (const item of items) {
    const chip = document.createElement("span");
    chip.className = "study-chip" + (variant ? " " + variant : "");
    chip.textContent = typeof item === "string" ? item : (item.name || item.title || item.label || item.topic || String(item));
    container.append(chip);
  }
}
function makeStatusBadge(status) {
  const s = String(status || "partial").toLowerCase();
  const badge = document.createElement("span");
  const cls = s === "covered" ? "status-covered" : s === "missing" ? "status-missing" : "status-partial";
  badge.className = "status-badge " + cls;
  badge.textContent = s === "covered" ? "Covered" : s === "missing" ? "Missing" : "Partial";
  return badge;
}
function makePriorityBadge(prio) {
  const p = String(prio || "medium").toLowerCase();
  const badge = document.createElement("span");
  const cls = p === "high" ? "prio-high" : p === "low" ? "prio-low" : "prio-medium";
  badge.className = "status-badge " + cls;
  badge.textContent = p === "high" ? "High" : p === "low" ? "Low" : "Medium";
  return badge;
}
function buildDocCheckList(container, docsList, prefix, preselected = []) {
  container.replaceChildren();
  if (!docsList.length) {
    const p = document.createElement("p");
    p.className = "sub m-0";
    p.textContent = "Upload and index at least one ready PDF first.";
    container.append(p);
    return;
  }
  for (const d of docsList) {
    const label = document.createElement("label");
    label.className = "study-check-item";
    const cb = document.createElement("input");
    cb.type = "checkbox";
    cb.value = d.id;
    cb.id = prefix + "-" + d.id;
    if (preselected.includes(d.id)) cb.checked = true;
    const span = document.createElement("span");
    span.textContent = d.filename;
    span.title = d.filename;
    label.append(cb, span);
    container.append(label);
  }
}
function selectedCheckValues(container) {
  return [...container.querySelectorAll('input[type="checkbox"]:checked')].map((el) => el.value);
}

async function studyCenter(initialTab = "overview", resumeId = null) {
  clearStudyExamTimer();
  const previousView = viewVersion;
  const allDocs = await libraryDocuments().catch(() => []);
  if (previousView !== viewVersion) return;
  const readyDocs = allDocs.filter((d) => d.status === "ready" && !d.deleted_at);
  docs = readyDocs;
  const docChoices = readyDocs.map((d) => [d.id, d.filename]);
  const tabs = [
    ["overview", "Overview"],
    ["notes", "Notes & Guides"],
    ["syllabus", "Syllabus & PYQ"],
    ["exams", "Mock Exam & Viva"],
    ["flashcards", "Flashcards & Planner"],
  ];
  let activeTab = tabs.some(([k]) => k === initialTab) ? initialTab : "overview";
  show(
    "Study Center",
    `<div class="study-hero">
       <div>
         <span class="eyebrow">Student &amp; examination mode</span>
         <h1>Study Center</h1>
       </div>
       <button type="button" id="studyRefresh" class="plain">Refresh</button>
     </div>
     <div class="study-tabs" role="tablist" aria-label="Study Center sections" id="studyTabs"></div>
     <div id="studyBody" role="tabpanel"></div>`,
  );
  const myView = viewVersion;
  const tabsEl = $("studyTabs");
  const bodyEl = $("studyBody");

  function drawTabStrip() {
    tabsEl.replaceChildren();
    for (const [key, label] of tabs) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.role = "tab";
      btn.className = "study-tab" + (key === activeTab ? " active" : "");
      btn.setAttribute("aria-selected", String(key === activeTab));
      btn.dataset.studyTab = key;
      btn.textContent = label;
      btn.onclick = () => {
        if (key === activeTab) return;
        if ($("examActiveForm") && !confirm("Leave the exam? Unsubmitted answers will be lost.")) return;
        clearStudyExamTimer();
        activeTab = key;
        drawTabStrip();
        run(() => renderActiveTab(), btn);
      };
      tabsEl.append(btn);
    }
  }
  click("studyRefresh", () => {
    if ($("examActiveForm") && !confirm("Refresh and discard this exam?")) return;
    return renderActiveTab();
  });

  async function renderActiveTab() {
    if (myView !== viewVersion || !bodyEl.isConnected) return;
    clearStudyExamTimer();
    bodyEl.replaceChildren();
    if (activeTab === "overview") return renderStudyOverview();
    if (activeTab === "notes") return renderStudyNotes();
    if (activeTab === "syllabus") return renderStudySyllabus();
    if (activeTab === "exams") return renderStudyExams();
    if (activeTab === "flashcards") return renderStudyFlashcardsPlanner();
  }

  function jumpTab(tabKey) {
    activeTab = tabKey;
    drawTabStrip();
    run(() => renderActiveTab());
  }

  /* ---------- TAB 1: Overview ---------- */
  async function renderStudyOverview() {
    bodyEl.innerHTML = `<div class="panel" role="status"><p class="sub m-0">Loading study overview…</p></div>`;
    const [ov, materials] = await Promise.all([api("study/overview"), api("study/materials")]);
    if (myView !== viewVersion || activeTab !== "overview" || !bodyEl.isConnected) return;
    const dueCount = ov.due_cards;
    const avgScore = ov.exams_count ? ov.avg_exam_score : null;
    const streak = ov.streak_days;
    const badges = ov.achievements.map(b => b.earned ? b.title : b.title + " (" + b.progress + "/" + b.target + ")");
    const weakTopics = ov.weak_topics;
    const rec = ov.recommended_next;

    bodyEl.innerHTML = `
      <div class="study-stats-grid">
        <div class="stat"><small>Due flashcards</small><b id="ovDue">${esc(dueCount)}</b></div>
        <div class="stat"><small>Average exam score</small><b id="ovAvg">${avgScore !== null && avgScore !== undefined ? esc(avgScore + "%") : "—"}</b></div>
        <div class="stat"><small>Study streak</small><b id="ovStreak">${esc(streak)} day${streak === 1 ? "" : "s"}</b></div>
        <div class="stat"><small>Saved materials</small><b id="ovMatCount">${esc(materials.length)}</b></div>
      </div>
      <section class="study-rec-card" id="ovRec">
        <div>
          <span class="eyebrow">Recommended next action</span>
          <h3>${esc(rec?.label || "Review your weak topics and take a short quiz")}</h3>
          <p>${esc(rec?.reason || "Build notes, map your syllabus, or drill flashcards from your PDFs.")}</p>
        </div>
        <button type="button" class="primary" id="ovRecBtn">Start now</button>
      </section>
      <div class="study-grid-2">
        <section class="panel m-0">
          <h2>Weak topics</h2>
          <div class="study-chips" id="ovWeak"></div>
        </section>
        <section class="panel m-0">
          <h2>Streak &amp; badges</h2>
          <div class="study-chips" id="ovBadges"></div>
        </section>
      </div>
      <section class="panel">
        <div class="row">
          <h2 class="m-0">Saved study materials</h2>
          <button type="button" class="plain" id="ovNewNotes">＋ New guide</button>
        </div>
        <article id="studyPreview" tabindex="-1" hidden></article>
        <div id="ovMaterials"></div>
      </section>`;
    click("ovRecBtn", () => {
      jumpTab(rec?.action === "take_mock_exam" ? "exams" : rec?.action === "review_flashcards" ? "flashcards" : "notes");
      if (rec?.action === "practice_weak_topic" && $("studyTopic")) {
        $("studyMode").value = "revision";
        $("studyTopic").value = weakTopics[0] || "";
      }
    });
    const daily = (ov.active_plans || []).filter(p => p.schedule?.length);
    if (daily.length) {
      const reminders = document.createElement("section");
      reminders.className = "panel";
      reminders.innerHTML = '<h2>Revision reminders</h2>';
      for (const p of daily) {
        const day = p.schedule[0];
        const reminder = document.createElement("p");
        reminder.textContent = day.date + " · " + p.subject + " · " + p.daily_goal_minutes + " min — " + day.topics.join(", ");
        reminders.append(reminder);
      }
      const open = document.createElement("button");
      open.textContent = "Open planner";
      open.onclick = () => jumpTab("flashcards");
      reminders.append(open);
      $("ovRec").after(reminders);
    }
    click("ovNewNotes", () => jumpTab("notes"));
    renderStudyChips($("ovWeak"), weakTopics, "weak");
    const badgeList = [...(streak > 0 ? ["🔥 " + streak + "-day streak"] : []), ...badges];
    renderStudyChips($("ovBadges"), badgeList, "badge-chip");
    const matBox = $("ovMaterials");
    function preview(m) {
      const pane = $("studyPreview");
      if (m.kind === "mindmap" && m.content.children?.length) {
        pane.replaceChildren(renderMindmapNodeEl(m.content));
      } else {
        renderMarkdownSafe(pane, renderStudyMarkdownFromData(m));
      }
      pane.hidden = false;
      pane.focus();
      pane.scrollIntoView({block: "start"});
    }
    if (resumeId) {
      const material = materials.find(m => m.id === resumeId);
      resumeId = null;
      if (material) preview(material);
      else notify("That study material is no longer available.");
    }
    if (!materials.length) {
      const empty = document.createElement("p");
      empty.className = "sub mt-3 mb-0";
      empty.textContent = "No saved study materials yet. Generate notes, mind maps, or guides in Notes & Guides.";
      matBox.append(empty);
    } else {
      for (const m of materials) {
        const row = document.createElement("div");
        row.className = "study-material-row";
        const meta = document.createElement("div");
        meta.className = "study-material-meta";
        const title = document.createElement("strong");
        title.textContent = m.title || m.kind || "Study material";
        const sub = document.createElement("small");
        sub.textContent = [m.kind, m.document_name || m.filename, m.created_at ? String(m.created_at).slice(0, 10) : ""].filter(Boolean).join(" · ");
        meta.append(title, sub);
        const actions = document.createElement("div");
        actions.className = "actions";
        const dl = document.createElement("button");
        dl.type = "button";
        dl.textContent = "Download .md";
        dl.onclick = () => downloadMarkdownFile(m.title || m.kind || "study-notes", renderStudyMarkdownFromData(m));
        const del = document.createElement("button");
        del.type = "button";
        del.className = "plain danger";
        del.textContent = "Delete";
        del.onclick = () => run(async () => {
          await api("study/materials/" + encodeURIComponent(m.id), "DELETE");
          notify("Study material deleted.");
          await renderStudyOverview();
        }, del);
        const read = document.createElement("button");
        read.type = "button";
        read.textContent = "Read";
        read.onclick = () => preview(m);
        actions.append(read, dl, del);
        row.append(meta, actions);
        matBox.append(row);
      }
    }
  }

  /* ---------- TAB 2: Notes & Guides ---------- */
  async function renderStudyNotes() {
    if (!readyDocs.length) {
      bodyEl.innerHTML = `<div class="panel"><h2>No ready PDFs yet</h2><p class="sub">Upload and index a PDF to generate structured notes, formulas, and mind maps.</p><button type="button" class="primary" id="studyGoUpload">Upload PDF</button></div>`;
      click("studyGoUpload", upload);
      return;
    }
    bodyEl.innerHTML = `
      <form class="panel" id="studyGenForm">
        <h2>Generate notes &amp; study guides</h2>
        <p class="sub">Guides use passages from your document. Exam prep highlights practice questions, without predicting future exam questions.</p>
        <div class="study-form-grid">
          <div>
            <label for="studyDocId">Source PDF</label>
            <select id="studyDocId">${options(docChoices)}</select>
          </div>
          <div>
            <label for="studyMode">Study mode</label>
            <select id="studyMode">
              <option value="notes">Structured Notes</option>
              <option value="concepts">Key Concepts</option>
              <option value="definitions">Definitions Glossary</option>
              <option value="formulas">Formulas &amp; Equations</option>
              <option value="mindmap">Interactive Mind Map</option>
              <option value="revision">Exam prep · Revision sheet &amp; important questions</option>
              <option value="beginner">Beginner Explanation</option>
              <option value="advanced">Advanced Deep Dive</option>
              <option value="marks">Marks-based answer outline</option>
            </select>
          </div>
          <div id="studyMarksWrap" hidden>
            <label for="studyMarks">Marks weightage</label>
            <select id="studyMarks">
              <option value="2">2 marks</option>
              <option value="5" selected>5 marks</option>
              <option value="8">8 marks</option>
              <option value="10">10 marks</option>
            </select>
          </div>
          <div>
            <label for="studyTopic">Topic focus (optional)</label>
            <input id="studyTopic" maxlength="120" type="text" placeholder="e.g., Thermodynamics laws" />
          </div>
        </div>
        <div class="actions mt-4">
          <button type="submit" class="primary" id="studyGenBtn">Generate guide</button>
        </div>
      </form>
      <section id="studyGenOut" aria-live="polite"></section>`;
    const modeSel = $("studyMode");
    const marksWrap = $("studyMarksWrap");
    const syncMarks = () => { marksWrap.hidden = modeSel.value !== "marks"; };
    modeSel.onchange = syncMarks;
    syncMarks();

    form("studyGenForm", async () => {
      const out = $("studyGenOut");
      const mode = modeSel.value;
      const payload = {
        document_id: $("studyDocId").value,
        kind: mode,
        topic: $("studyTopic").value.trim() || undefined,
        marks: mode === "marks" ? Number($("studyMarks").value) : undefined,
      };
      out.innerHTML = `<div class="panel" role="status"><p class="sub m-0">Generating ${esc(mode)} from your PDF…</p></div>`;
      const res = await api("study/generate", "POST", payload);
      if (myView !== viewVersion || activeTab !== "notes" || !out.isConnected) return;
      const md = renderStudyMarkdownFromData(res);
      const panel = document.createElement("div");
      panel.className = "panel";
      const head = document.createElement("div");
      head.className = "study-output-head";
      const h2 = document.createElement("h2");
      h2.textContent = res.title || (mode === "mindmap" ? "Interactive Mind Map" : "Generated " + mode);
      const actions = document.createElement("div");
      actions.className = "actions";
      const dl = document.createElement("button");
      dl.type = "button";
      dl.id = "studyDownloadMd";
      dl.textContent = "Download Markdown";
      dl.onclick = () => downloadMarkdownFile(res.title || ("study-" + mode), md);
      actions.append(dl);
      head.append(h2, actions);
      panel.append(head);

      if (mode === "mindmap") {
        const treeData = res.content.children?.length ? [res.content] : [];
        const treeEl = document.createElement("div");
        treeEl.className = "mindmap-tree";
        treeEl.id = "mindmapTree";
        const expandBtn = document.createElement("button");
        expandBtn.type = "button";
        expandBtn.className = "plain";
        expandBtn.textContent = "Toggle all branches";
        let expanded = true;
        expandBtn.onclick = () => {
          expanded = !expanded;
          for (const d of treeEl.querySelectorAll("details")) d.open = expanded;
        };
        actions.prepend(expandBtn);
        if (treeData.length) {
          for (const node of treeData) treeEl.append(renderMindmapNodeEl(node, 0));
          panel.append(treeEl);
        } else {
          const mdBox = document.createElement("div");
          mdBox.className = "md-body";
          renderMarkdownSafe(mdBox, md, res.citations || []);
          panel.append(mdBox);
        }
      } else {
        const mdBox = document.createElement("div");
        mdBox.className = "md-body";
        renderMarkdownSafe(mdBox, md, res.citations || []);
        panel.append(mdBox);
      }
      out.replaceChildren(panel);
    });
  }

  /* ---------- TAB 3: Syllabus & PYQ ---------- */
  async function renderStudySyllabus() {
    if (!readyDocs.length) {
      bodyEl.innerHTML = `<div class="panel"><h2>No ready PDFs yet</h2><p class="sub">Upload syllabus PDFs, notes, and past question papers to map coverage and analyze PYQs.</p><button id="studyUpload">Upload PDFs</button></div>`;
      click("studyUpload", upload);
      return;
    }
    bodyEl.innerHTML = `
      <form class="panel" id="syllabusMapForm">
        <div class="study-output-head"><h2>Syllabus Mapper</h2><button type="button" class="plain" id="studyUpload">Upload PDFs</button></div>
        <p class="sub">Compare your syllabus PDF against reference notes to identify Covered, Partial, and Missing topics with page citations.</p>
        <label for="syllabusDocId">Syllabus PDF</label>
        <select id="syllabusDocId">${options(docChoices)}</select>
        <label>Reference PDFs</label>
        <div class="study-check-list" id="syllabusRefs"></div>
        <button type="submit" class="primary" id="syllabusMapBtn">Map syllabus coverage</button>
        <div id="syllabusMapOut" class="mt-4" aria-live="polite"></div>
      </form>
      <form class="panel" id="pyqForm">
        <h2>PYQ Analyzer</h2>
        <div class="study-disclaimer" role="note">
          <strong>Disclaimer:</strong> Frequency analysis highlights historical patterns from your uploaded past papers only. It <strong>never guarantees future exam questions</strong>.
        </div>
        <label>Past question paper PDFs</label>
        <div class="study-check-list" id="pyqDocs"></div>
        <button type="submit" class="primary" id="pyqAnalyzeBtn">Analyze past papers</button>
        <div id="pyqOut" class="mt-4" aria-live="polite"></div>
      </form>`;
    click("studyUpload", upload);
    function updateReferences() {
      const refs = readyDocs.filter(d => d.id !== $("syllabusDocId").value);
      $("syllabusMapBtn").disabled = !refs.length;
      if (refs.length) buildDocCheckList($("syllabusRefs"), refs, "sylref", [refs[0].id]);
      else $("syllabusRefs").textContent = "Upload a separate reference document to check coverage.";
      $("syllabusMapOut").replaceChildren();
    }
    $("syllabusDocId").onchange = updateReferences;
    updateReferences();
    buildDocCheckList($("pyqDocs"), readyDocs, "pyqdoc", readyDocs.slice(0, 1).map((d) => d.id));

    form("syllabusMapForm", async () => {
      const refIds = selectedCheckValues($("syllabusRefs"));
      if (!refIds.length || refIds.length > 10) return notify("Select 1–10 reference PDFs.");
      const out = $("syllabusMapOut");
      out.innerHTML = `<p class="sub">Mapping syllabus topics…</p>`;
      const res = await api("study/syllabus-map", "POST", {
        syllabus_document_id: $("syllabusDocId").value,
        reference_document_ids: refIds,
      });
      if (myView !== viewVersion || activeTab !== "syllabus" || !out.isConnected) return;
      const items = res.content.topics;
      out.replaceChildren();
      if (!items.length) {
        const p = document.createElement("p");
        p.className = "sub";
        p.textContent = "No syllabus topics could be matched.";
        out.append(p);
        return;
      }
      const wrap = document.createElement("div");
      wrap.className = "grid-scroll";
      const table = document.createElement("table");
      const thead = document.createElement("thead");
      const hr = document.createElement("tr");
      for (const h of ["Topic", "Status", "Matched citations"]) {
        const th = document.createElement("th");
        th.textContent = h;
        hr.append(th);
      }
      thead.append(hr);
      const tbody = document.createElement("tbody");
      for (const t of items) {
        const tr = document.createElement("tr");
        const tdTopic = document.createElement("td");
        tdTopic.textContent = t.topic || t.title || t.name || "Topic";
        const tdStatus = document.createElement("td");
        tdStatus.append(makeStatusBadge(t.status || t.coverage));
        const tdCite = document.createElement("td");
        const cites = t.matches;
        if (cites.length) {
          tdCite.textContent = cites.map((c) => (c.document || c.filename || "PDF") + " p. " + (c.page || c.page_number || 1)).join("; ");
        } else if (Array.isArray(t.pages) && t.pages.length) {
          tdCite.textContent = "p. " + t.pages.join(", ");
        } else {
          tdCite.textContent = t.matched_reference || "—";
        }
        tr.append(tdTopic, tdStatus, tdCite);
        tbody.append(tr);
      }
      table.append(thead, tbody);
      wrap.append(table);
      out.append(wrap);
    });

    form("pyqForm", async () => {
      const ids = selectedCheckValues($("pyqDocs"));
      if (!ids.length || ids.length > 10) return notify("Select 1–10 past papers.");
      const out = $("pyqOut");
      out.innerHTML = `<p class="sub">Analyzing past question papers…</p>`;
      const { content: res } = await api("study/pyq-analyze", "POST", { paper_document_ids: ids });
      if (myView !== viewVersion || activeTab !== "syllabus" || !out.isConnected) return;
      out.replaceChildren();
      if (res.disclaimer) {
        const note = document.createElement("div");
        note.className = "study-disclaimer";
        note.textContent = res.disclaimer;
        out.append(note);
      }
      const freqs = res.topic_frequency || res.topics || [];
      if (freqs.length) {
        const h3 = document.createElement("h3");
        h3.textContent = "Topic frequency";
        out.append(h3);
        const wrap = document.createElement("div");
        wrap.className = "grid-scroll";
        const table = document.createElement("table");
        const thead = document.createElement("thead");
        const hr = document.createElement("tr");
        for (const h of ["Topic", "Appearances", "Priority"]) {
          const th = document.createElement("th");
          th.textContent = h;
          hr.append(th);
        }
        thead.append(hr);
        const tbody = document.createElement("tbody");
        for (const f of freqs) {
          const tr = document.createElement("tr");
          const td1 = document.createElement("td");
          td1.textContent = f.topic || f.name || "Topic";
          const td2 = document.createElement("td");
          td2.textContent = String(f.count ?? f.frequency ?? 1);
          const td3 = document.createElement("td");
          td3.append(makePriorityBadge(f.priority));
          tr.append(td1, td2, td3);
          tbody.append(tr);
        }
        table.append(thead, tbody);
        wrap.append(table);
        out.append(wrap);
      }
      const repeated = res.clusters.filter(c => c.frequency > 1);
      if (repeated.length) {
        const h3 = document.createElement("h3");
        h3.className = "mt-4";
        h3.textContent = "Repeated questions";
        out.append(h3);
        const ul = document.createElement("ul");
        for (const rq of repeated) {
          const li = document.createElement("li");
          const txt = typeof rq === "string" ? rq : (rq.question || rq.text || "");
          const count = " (" + rq.frequency + "×)";
          const sources = (rq.occurrences || []).map(o => o.filename + " p. " + o.page_number);
          li.textContent = txt + count + (sources.length ? " — " + sources.join(", ") : "");
          ul.append(li);
        }
        out.append(ul);
      } else {
        const empty = document.createElement("p");
        empty.textContent = freqs.length ? "No repeated questions found." : "No questions detected in the selected papers.";
        out.append(empty);
      }
    });
  }

  /* ---------- TAB 4: Mock Exam & Viva ---------- */
  async function renderStudyExams() {
    if (!readyDocs.length) {
      bodyEl.innerHTML = `<div class="panel"><h2>No ready PDFs yet</h2><p class="sub">Upload and index a PDF to start a timed mock exam or viva practice.</p></div>`;
      return;
    }
    bodyEl.innerHTML = `
      <form class="panel" id="examSetupForm">
        <h2>Mock Exam &amp; Viva Simulator</h2>
        <p class="sub">Written answers are checked for keyword overlap with the source. Viva practice uses typed responses. Stay on this tab until submission.</p>
        <div class="study-form-grid">
          <div>
            <label for="examDocId">Source PDF</label>
            <select id="examDocId">${options(docChoices)}</select>
          </div>
          <div>
            <label for="examMode">Mode</label>
            <select id="examMode">
              <option value="mock">Mixed Mock Exam</option>
              <option value="mcq">MCQ Quiz</option>
              <option value="short">Short Answer</option>
              <option value="descriptive">Descriptive</option>
              <option value="viva">Viva Voce</option>
            </select>
          </div>
          <div>
            <label for="examDiff">Difficulty</label>
            <select id="examDiff">
              <option value="easy">Easy</option>
              <option value="medium" selected>Medium</option>
              <option value="hard">Hard</option>
            </select>
          </div>
          <div>
            <label for="examCount">Questions (5–20)</label>
            <input id="examCount" type="number" min="5" max="20" value="5" required />
          </div>
          <div>
            <label for="examMins">Time limit (mins)</label>
            <input id="examMins" type="number" min="1" max="180" value="15" required />
          </div>
        </div>
        <div class="actions mt-4">
          <button type="submit" class="primary" id="examStartBtn">Start exam</button>
        </div>
      </form>
      <section id="examStage" aria-live="polite"></section>
      <section class="panel" id="examHistoryPanel">
        <h2>Attempt history</h2>
        <div id="examHistory"><p class="sub m-0">Loading attempt history…</p></div>
      </section>`;

    async function loadExamHistory() {
      const box = $("examHistory");
      if (!box) return;
      try {
        const res = await api("study/exams/attempts");
        if (myView !== viewVersion || activeTab !== "exams" || !box.isConnected) return;
        const items = Array.isArray(res) ? res : (res.items || []);
        box.replaceChildren();
        if (!items.length) {
          const p = document.createElement("p");
          p.className = "sub m-0";
          p.textContent = "No completed exam attempts yet.";
          box.append(p);
          return;
        }
        const wrap = document.createElement("div");
        wrap.className = "grid-scroll";
        const table = document.createElement("table");
        const thead = document.createElement("thead");
        const hr = document.createElement("tr");
        for (const h of ["Date", "Source", "Mode", "Score", "Weak topics"]) {
          const th = document.createElement("th");
          th.textContent = h;
          hr.append(th);
        }
        thead.append(hr);
        const tbody = document.createElement("tbody");
        const byDocument = new Map();
        for (const e of items) {
          const tr = document.createElement("tr");
          const td1 = document.createElement("td");
          td1.textContent = String(e.created_at || e.submitted_at || "").slice(0, 10) || "—";
          const td2 = document.createElement("td");
          td2.textContent = [e.mode || "mock", e.difficulty || ""].filter(Boolean).join(" · ");
          const td3 = document.createElement("td");
          const pctVal = e.score_pct ?? e.percentage ?? (e.total ? Math.round(((e.score || 0) * 100) / e.total) : 0);
          td3.textContent = (e.score !== undefined && e.total ? e.score + "/" + e.total + " (" + pctVal + "%)" : pctVal + "%");
          const td4 = document.createElement("td");
          td4.textContent = Array.isArray(e.weak_topics) && e.weak_topics.length ? e.weak_topics.join(", ") : "—";
          const source = document.createElement("td");
          source.textContent = readyDocs.find(d => d.id === e.document_id)?.filename || e.title;
          if (e.document_id && e.total) {
            const stats = byDocument.get(e.document_id) || { name: source.textContent, scores: [] };
            stats.scores.push(100 * e.score / e.total);
            byDocument.set(e.document_id, stats);
          }
          tr.append(td1, source, td2, td3, td4);
          tbody.append(tr);
        }
        table.append(thead, tbody);
        wrap.append(table);
        for (const { name, scores } of byDocument.values()) {
          const summary = document.createElement("p");
          const average = Math.round(scores.reduce((sum, n) => sum + n, 0) / scores.length);
          summary.textContent = name + " · " + scores.length + " recent attempts · Average " + average + "% · Best " + Math.round(Math.max(...scores)) + "%";
          box.append(summary);
        }
        box.append(wrap);
      } catch {
        if (box.isConnected) box.innerHTML = `<p class="sub m-0">Attempt history is unavailable right now.</p>`;
      }
    }
    loadExamHistory();

    form("examSetupForm", async () => {
      clearStudyExamTimer();
      const stage = $("examStage");
      const payload = {
        document_id: $("examDocId").value,
        mode: $("examMode").value,
        difficulty: $("examDiff").value,
        count: Math.max(5, Math.min(20, Number($("examCount").value) || 5)),
        time_limit_minutes: Math.max(1, Math.min(180, Number($("examMins").value) || 15)),
      };
      stage.innerHTML = `<div class="panel" role="status"><p class="sub m-0">Preparing exam questions…</p></div>`;
      let exam;
      try {
        exam = await api("study/exams/generate", "POST", payload);
      } catch (error) {
        stage.textContent = error.message;
        return;
      }
      if (myView !== viewVersion || activeTab !== "exams" || !stage.isConnected) return;
      const questions = Array.isArray(exam.questions) ? exam.questions : (Array.isArray(exam.items) ? exam.items : []);
      if (!questions.length) {
        stage.textContent = "No exam questions could be generated. Try another document.";
        return;
      }
      const setup = $("examSetupForm");
      setup.hidden = true;
      const duration = exam.time_limit_minutes * 60;
      const started = Date.now();
      const elapsed = () => Math.max(0, Math.floor((Date.now() - started) / 1000));
      let remaining = duration;
      const answers = {};
      stage.replaceChildren();

      const timerBar = document.createElement("div");
      timerBar.className = "exam-timer-bar";
      const info = document.createElement("span");
      info.textContent = (exam.title || "Practice exam") + " · " + questions.length + " questions";
      const clock = document.createElement("strong");
      clock.className = "exam-clock";
      clock.id = "examClock";
      clock.textContent = formatStudyCountdown(remaining);
      timerBar.append(info, clock);
      stage.append(timerBar);

      if (questions.length < payload.count) {
        const note = document.createElement("p");
        note.textContent = "The source supported " + questions.length + " of the " + payload.count + " questions requested.";
        stage.append(note);
      }
      const qForm = document.createElement("form");
      qForm.id = "examActiveForm";
      questions.forEach((q, idx) => {
        const qId = q.id || "q" + (idx + 1);
        const card = document.createElement("div");
        card.className = "exam-q-card";
        const meta = document.createElement("div");
        meta.className = "exam-q-meta";
        const left = document.createElement("span");
        left.textContent = "Question " + (idx + 1) + (q.topic ? " · " + q.topic : "");
        const right = document.createElement("span");
        right.textContent = q.page_number ? "p. " + q.page_number : (q.marks ? q.marks + " marks" : "");
        meta.append(left, right);
        const h3 = document.createElement("h3");
        h3.textContent = q.prompt || q.question || "Question";
        card.append(meta, h3);

        const choices = Array.isArray(q.choices) ? q.choices : (Array.isArray(q.options) ? q.options : []);
        if (choices.length >= 2) {
          const group = document.createElement("div");
          group.className = "exam-choices";
          choices.forEach((choiceText, ci) => {
            const label = document.createElement("label");
            label.className = "exam-choice";
            const radio = document.createElement("input");
            radio.type = "radio";
            radio.name = "ans-" + qId;
            radio.value = choiceText;
            radio.id = "ans-" + qId + "-" + ci;
            radio.onchange = () => { answers[qId] = choiceText; };
            const span = document.createElement("span");
            span.textContent = choiceText;
            label.append(radio, span);
            group.append(label);
          });
          card.append(group);
        } else {
          const ta = document.createElement("textarea");
          ta.rows = 3;
          ta.id = "ans-" + qId;
          ta.setAttribute("aria-label", "Answer to question " + (idx + 1));
          ta.maxLength = 4000;
          ta.placeholder = "Type your answer here…";
          ta.oninput = () => { answers[qId] = ta.value; };
          card.append(ta);
        }
        qForm.append(card);
      });

      const submitBtn = document.createElement("button");
      submitBtn.type = "submit";
      submitBtn.className = "primary";
      submitBtn.id = "examSubmitBtn";
      submitBtn.textContent = "Submit exam";
      qForm.append(submitBtn);
      stage.append(qForm);

      let submitted = false;
      async function submitExamNow() {
        if (submitted) return;
        submitted = true;
        qForm.querySelectorAll("input, textarea").forEach(el => { el.disabled = true; });
        clearStudyExamTimer();
        submitBtn.disabled = true;
        try {
          const result = await api("study/exams/submit", "POST", {
            exam_id: exam.exam_id,
            answers,
          });
          if (myView !== viewVersion || activeTab !== "exams" || !stage.isConnected) return;
          setup.hidden = false;
          const scoreCard = document.createElement("div");
          scoreCard.className = "exam-score-card";
          scoreCard.id = "examScoreCard";
          const pctScore = result.score_pct ?? result.percentage ?? (result.total ? Math.round(((result.score || 0) * 100) / result.total) : 0);
          const num = document.createElement("div");
          num.className = "exam-score-num";
          num.textContent = (result.score !== undefined && result.total ? result.score + " / " + result.total + " (" + pctScore + "%)" : pctScore + "%");
          const sumP = document.createElement("p");
          sumP.className = "m-0 mt-2";
          sumP.textContent = result.rubric || "Transparent score breakdown with source page citations.";
          scoreCard.append(num, sumP);
          if (Array.isArray(result.weak_topics) && result.weak_topics.length) {
            const wt = document.createElement("div");
            wt.className = "study-chips";
            renderStudyChips(wt, result.weak_topics, "weak");
            scoreCard.append(wt);
          }
          const wrap = document.createElement("div");
          wrap.append(scoreCard);
          for (const b of result.results) {
            const item = document.createElement("div");
            item.className = "exam-breakdown-item " + (b.correct ? "is-correct" : "is-wrong");
            const title = document.createElement("strong");
            title.textContent = (b.correct ? "✓ " : "✕ ") + (questions.find(q => q.id === b.id)?.prompt || b.topic || "Question");
            const ansLine = document.createElement("p");
            ansLine.className = "sub m-0 mt-1";
            ansLine.textContent = "Your answer: " + (b.given || "—") + " · Expected: " + b.expected;
            item.append(title, ansLine);
            if (b.rubric) {
              const detail = document.createElement("p");
              detail.textContent = b.score + "/1 · " + b.rubric;
              item.append(detail);
            }
            if (b.explanation && b.evidence && b.evidence !== b.expected) {
              const quote = document.createElement("p");
              quote.textContent = "Source: " + b.evidence;
              item.append(quote);
            }
            if (b.explanation || b.evidence) {
              const exp = document.createElement("small");
              exp.textContent = (b.explanation || b.evidence) + (b.page_number ? " (p. " + b.page_number + ")" : "");
              item.append(exp);
            }
            wrap.append(item);
          }
          stage.replaceChildren(wrap);
          loadExamHistory();
        } catch (err) {
          if (!stage.isConnected) return;
          if (err.status === 410 || err.status === 404 || err.status === 409) {
            setup.hidden = false;
            stage.textContent = err.status === 410 ? "Time expired before submission reached the server. Start a new exam." : err.message;
            loadExamHistory();
            return;
          }
          submitted = false;
          submitBtn.textContent = "Retry submission";
          submitBtn.disabled = false;
          notify(err.message);
        }
      }
      qForm.onsubmit = (e) => {
        e.preventDefault();
        run(submitExamNow, submitBtn);
      };
      studyExamTimerId = setInterval(() => {
        if (myView !== viewVersion || activeTab !== "exams" || !clock.isConnected) {
          clearStudyExamTimer();
          return;
        }
        remaining = Math.max(0, duration - elapsed());
        clock.textContent = formatStudyCountdown(remaining);
        timerBar.classList.toggle("urgent", remaining <= 60);
        if (remaining <= 0) {
          clearStudyExamTimer();
          run(submitExamNow);
        }
      }, 1000);
    });
  }

  /* ---------- TAB 5: Flashcards (SM-2) & Study Planner ---------- */
  async function renderStudyFlashcardsPlanner() {
    bodyEl.innerHTML = `
      <section class="panel" id="fcPanel">
        <div class="row">
          <h2 class="m-0">Spaced-Repetition Flashcards (SM-2)</h2>
          <small id="fcDueLabel"></small>
        </div>
        <form id="fcGenForm" class="study-form-grid mt-2">
          <div>
            <label for="fcDocId">Generate deck from PDF</label>
            <select id="fcDocId">${options(docChoices)}</select>
          </div>
          <div>
            <label for="fcCount">Cards</label>
            <input id="fcCount" type="number" min="3" max="20" value="8" />
          </div>
          <div class="actions items-end">
            <button type="submit" class="primary" id="fcGenBtn" ${readyDocs.length ? "" : "disabled"}>Generate deck</button>
          </div>
        </form>
        <div id="fcStage"></div>
      </section>
      <section class="panel" id="planPanel">
        <h2>Study Planner</h2>
        <form id="planCreateForm">
          <div class="study-form-grid">
            <div>
              <label for="planSubject">Subject</label>
              <input id="planSubject" type="text" maxlength="120" required placeholder="e.g., Operating Systems" />
            </div>
            <div>
              <label for="planDate">Exam date</label>
              <input id="planDate" type="date" required />
            </div>
            <div>
              <label for="planMinutes">Daily goal (minutes)</label>
              <input id="planMinutes" type="number" min="10" max="600" value="60" required />
            </div>
          </div>
          <label for="planTopics">Topics (comma or newline separated)</label>
          <textarea id="planTopics" rows="2" required placeholder="Processes, Threads, Deadlocks, Virtual Memory"></textarea>
          <button type="submit" class="primary mt-3" id="planCreateBtn">Create study plan</button>
        </form>
        <div id="planList" class="mt-4"></div>
      </section>`;

    const deckStage = $("fcStage");
    let deck = [];
    let cardIdx = 0;
    let flipped = false;

    function renderFlashcard() {
      const stage = deckStage;
      if (!stage.isConnected) return;
      const dueLbl = $("fcDueLabel");
      if (dueLbl) dueLbl.textContent = deck.length + " card" + (deck.length === 1 ? "" : "s") + " in deck";
      stage.replaceChildren();
      if (!deck.length) {
        const p = document.createElement("p");
        p.className = "sub mt-3 mb-0";
        p.textContent = "No cards due. Generate a deck or come back for your next review.";
        stage.append(p);
        return;
      }
      if (cardIdx >= deck.length) cardIdx = 0;
      const c = deck[cardIdx];
      const box = document.createElement("div");
      box.className = "flashcard-stage";
      const meta = document.createElement("div");
      meta.className = "row";
      const pos = document.createElement("small");
      pos.textContent = "Card " + (cardIdx + 1) + " of " + deck.length + (c.page_number ? " · p. " + c.page_number : "");
      const due = document.createElement("small");
      due.id = "fcCardDue";
      due.textContent = c.due_at ? "Due: " + String(c.due_at).slice(0, 10) : "Due now";
      meta.append(pos, due);

      const face = document.createElement("div");
      face.className = "flashcard-face";
      const prompt = document.createElement("h3");
      prompt.textContent = c.prompt || c.front || c.question || "Flashcard";
      face.append(prompt);
      if (flipped) {
        const ans = document.createElement("div");
        ans.className = "flashcard-answer";
        const ansP = document.createElement("p");
        ansP.className = "m-0";
        ansP.textContent = c.answer || c.back || "";
        ans.append(ansP);
        if (c.evidence || c.snippet) {
          const ev = document.createElement("blockquote");
          ev.className = "flashcard-evidence";
          ev.textContent = (c.evidence || c.snippet) + (c.page_number ? " (p. " + c.page_number + ")" : "");
          ans.append(ev);
        }
        face.append(ans);
      }
      box.append(meta, face);

      if (!flipped) {
        const flipBtn = document.createElement("button");
        flipBtn.type = "button";
        flipBtn.className = "primary";
        flipBtn.id = "fcFlipBtn";
        flipBtn.textContent = "Flip card";
        flipBtn.onclick = () => {
          flipped = true;
          renderFlashcard();
        };
        box.append(flipBtn);
      } else {
        const ratings = document.createElement("div");
        ratings.className = "sm2-ratings";
        const labels = [
          [1, "Again"],
          [2, "Hard"],
          [3, "Good"],
          [4, "Easy"],
          [5, "Mastered"],
        ];
        for (const [score, name] of labels) {
          const btn = document.createElement("button");
          btn.type = "button";
          btn.className = "sm2-btn sm2-" + score;
          btn.dataset.sm2Rating = String(score);
          btn.innerHTML = `<strong>${esc(score)} · ${esc(name)}</strong>`;
          btn.onclick = () => run(async () => {
            const buttons = ratings.querySelectorAll("button");
            buttons.forEach(b => { b.disabled = true; });
            let res;
            try {
              res = await api("study/flashcards/" + encodeURIComponent(c.id) + "/review", "POST", { rating: score });
            } finally {
              buttons.forEach(b => { b.disabled = false; });
            }
            if (!box.isConnected) return;
            const nextDue = res.due_at || res.next_due || res.next_review_at || "";
            if (nextDue) {
              c.due_at = nextDue;
              notify("Rated " + name + ". Next due: " + String(nextDue).slice(0, 10));
            } else {
              notify("Rated " + name + ".");
            }
            flipped = false;
            deck.splice(cardIdx, 1);
            renderFlashcard();
          }, btn);
          ratings.append(btn);
        }
        box.append(ratings);
      }
      stage.append(box);
    }

    async function loadDeck() {
      try {
        const res = await api("study/flashcards?due_only=true");
        if (myView !== viewVersion || activeTab !== "flashcards") return;
        deck = Array.isArray(res) ? res : (res.items || []);
        cardIdx = 0;
        flipped = false;
        renderFlashcard();
      } catch {
        deckStage.textContent = "Could not load due flashcards. Refresh to try again.";
      }
    }

    form("fcGenForm", async () => {
      const res = await api("study/flashcards/generate", "POST", {
        document_id: $("fcDocId").value,
        count: Math.max(3, Math.min(20, Number($("fcCount").value) || 8)),
      });
      const created = Array.isArray(res) ? res : (res.items || res.cards || []);
      if (!deckStage.isConnected) return;
      if (!created.length) return notify("No new cards. Existing cards keep their review dates.");
      deck = [...created, ...deck.filter(c => !created.some(item => item.id === c.id))];
      cardIdx = 0;
      flipped = false;
      notify("Generated " + created.length + " flashcards.");
      renderFlashcard();
    });

    async function loadPlans() {
      const list = $("planList");
      if (!list) return;
      try {
        const res = await api("study/plans");
        if (myView !== viewVersion || activeTab !== "flashcards" || !list.isConnected) return;
        const plans = Array.isArray(res) ? res : (res.items || []);
        list.replaceChildren();
        if (!plans.length) {
          const p = document.createElement("p");
          p.className = "sub m-0";
          p.textContent = "No study plans yet. Create one above to track daily progress.";
          list.append(p);
          return;
        }
        for (const p of plans) {
          const card = document.createElement("div");
          card.className = "plan-card";
          const head = document.createElement("div");
          head.className = "plan-head";
          const title = document.createElement("h3");
          title.textContent = p.subject || "Study Plan";
          const chips = document.createElement("div");
          chips.className = "study-chips m-0";
          const dateChip = document.createElement("span");
          dateChip.className = "study-chip";
          dateChip.textContent = "Exam: " + String(p.exam_date || "").slice(0, 10);
          const goalChip = document.createElement("span");
          goalChip.className = "study-chip";
          goalChip.textContent = (p.daily_goal_minutes || 60) + " min/day";
          const streakChip = document.createElement("span");
          streakChip.className = "study-chip streak";
          streakChip.textContent = "🔥 " + (p.streak_days || 0) + "d streak";
          chips.append(dateChip, goalChip, streakChip);
          head.append(title, chips);
          card.append(head);

          const topics = Array.isArray(p.topics) ? p.topics : [];
          const doneCount = topics.filter(t => p.completed_topics.includes(t)).length;
          const prog = document.createElement("progress");
          prog.max = Math.max(1, topics.length);
          prog.value = doneCount;
          const progLbl = document.createElement("small");
          progLbl.textContent = doneCount + " / " + topics.length + " topics completed";
          card.append(progLbl, prog);

          const tList = document.createElement("div");
          tList.className = "plan-topic-list";
          topics.forEach((t) => {
            const label = document.createElement("label");
            const isDone = p.completed_topics.includes(t);
            label.className = "plan-topic-row" + (isDone ? " plan-topic-done" : "");
            const cb = document.createElement("input");
            cb.type = "checkbox";
            cb.checked = isDone;
            cb.onchange = () => run(async () => {
              const done = new Set(p.completed_topics);
              if (cb.checked) done.add(t);
              else done.delete(t);
              const fields = tList.querySelectorAll("input");
              fields.forEach(input => { input.disabled = true; });
              try {
                await api("study/plans/" + encodeURIComponent(p.id), "PATCH", {
                  completed_topics: [...done],
                });
                await loadPlans();
              } catch (error) {
                cb.checked = isDone;
                throw error;
              } finally {
                fields.forEach(input => { input.disabled = false; });
              }
            });
            const span = document.createElement("span");
            span.textContent = typeof t === "string" ? t : (t.title || t.name || t.topic || "Topic");
            label.append(cb, span);
            tList.append(label);
          });
          card.append(tList);

          if (Array.isArray(p.schedule) && p.schedule.length) {
            const sh = document.createElement("small");
            sh.textContent = "Daily schedule";
            const grid = document.createElement("div");
            grid.className = "plan-schedule-grid";
            for (const day of p.schedule) {
              const dCard = document.createElement("div");
              dCard.className = "plan-day-card";
              const st = document.createElement("strong");
              st.textContent = day.date || day.day || "Day";
              const body = document.createElement("span");
              body.textContent = Array.isArray(day.topics) ? day.topics.join(", ") : (day.task || day.topic || "");
              dCard.append(st, body);
              grid.append(dCard);
            }
            const calendar = document.createElement("form");
            calendar.className = "plan-reminder";
            calendar.innerHTML = '<label>Local start time<input type="time" value="18:00" required></label><button type="submit">Download reminders (.ics)</button><small>Import into your calendar for a 10-minute alert before each session. Download again if the schedule changes.</small>';
            calendar.onsubmit = event => {
              event.preventDefault();
              downloadRevisionCalendar(p, calendar.querySelector("input").value);
            };
            card.append(sh, grid, calendar);
          }
          list.append(card);
        }
      } catch {
        if (list.isConnected) list.innerHTML = `<p class="sub m-0">Study plans are unavailable right now.</p>`;
      }
    }

    form("planCreateForm", async () => {
      const rawTopics = $("planTopics").value
        .split(/[\n,]+/)
        .map((s) => s.trim())
        .filter(Boolean);
      if (!rawTopics.length || new Set(rawTopics).size > 60 || rawTopics.some(t => t.length > 120)) {
        return notify("Enter 1–60 topics of up to 120 characters each.");
      }
      await api("study/plans", "POST", {
        subject: $("planSubject").value.trim(),
        exam_date: $("planDate").value,
        daily_goal_minutes: Math.max(10, Number($("planMinutes").value) || 60),
        topics: [...new Set(rawTopics)],
      });
      if (!deckStage.isConnected) return;
      $("planCreateForm").reset();
      notify("Study plan created.");
      await loadPlans();
    });

    await Promise.all([loadDeck(), loadPlans()]);
  }

  drawTabStrip();
  await renderActiveTab();
}

/* ============================================================
   Phase 8: Multi-Format & Intelligence Hub
   ============================================================ */
function sourcePosition(format, page) {
  const units = {
    pptx: "Slide", xlsx: "Sheet", csv: "CSV section", url: "Web section", html: "Web section",
    md: "Markdown section", txt: "Text section", docx: "Word section",
    png: "OCR section", jpg: "OCR section", jpeg: "OCR section",
  };
  return (units[format] || "p.") + " " + page;
}

function intelFormatCitation(item) {
  if (!item || typeof item !== "object") return "";
  const doc = item.document || item.filename || item.doc || "";
  const p = item.page ?? item.page_number;
  const format = item.source_format || doc.split(".").pop().toLowerCase();
  if (p) return (doc ? doc + " · " : "") + sourcePosition(format, p);
  return doc;
}

function intelRenderCitations(parent, cites) {
  const list = Array.isArray(cites) ? cites : [];
  if (!list.length) return;
  const row = document.createElement("div");
  row.className = "intel-cite-row";
  for (const c of list) {
    const label = typeof c === "string" ? c : intelFormatCitation(c);
    if (!label) continue;
    const page = c.page_number || c.page;
    const linked = c.document_id && page;
    const chip = document.createElement(linked ? "button" : "span");
    if (linked) {
      chip.type = "button";
      chip.onclick = () => openReader({id: c.document_id, filename: c.filename || c.document, source_format: c.source_format, page_count: page}, null, page);
    }
    chip.className = "intel-cite-chip";
    chip.textContent = label;
    row.append(chip);
  }
  if (row.childNodes.length) parent.append(row);
}

function intelNormalizeValue(val) {
  if (val === null || val === undefined) return "—";
  if (typeof val === "string" || typeof val === "number" || typeof val === "boolean") return String(val);
  if (Array.isArray(val)) return val.map(intelNormalizeValue).join(", ");
  if (typeof val === "object") {
    if (val.term && val.definition) return val.term + " — " + val.definition;
    return val.line || val.expression || val.text || val.value || val.name || val.term || val.equation || val.label || JSON.stringify(val);
  }
  return String(val);
}

async function intelligence(initialTab = "formats") {
  clearStudyExamTimer();
  const allDocs = await libraryDocuments().catch(() => []);
  const readyDocs = allDocs.filter((d) => d.status === "ready" && !d.deleted_at);
  docs = readyDocs;
  const docChoices = readyDocs.map((d) => [d.id, d.filename]);
  const tabs = [
    ["formats", "Import Formats"],
    ["entities", "Entities & Equations"],
    ["compare", "Compare & Conflicts"],
    ["diff", "Version Diff"],
    ["evaluation", "Evaluation Dashboard"],
  ];
  let activeTab = tabs.some(([k]) => k === initialTab) ? initialTab : "formats";
  show(
    "Intelligence",
    `<div class="study-hero">
       <div>
         <span class="eyebrow">Advanced RAG &amp; multi-format analysis</span>
         <h1>Intelligence Hub</h1>
       </div>
       <button type="button" id="intelRefresh" class="plain">Refresh</button>
     </div>
     <div class="study-tabs" role="tablist" aria-label="Intelligence sections" id="intelTabs"></div>
     <div id="intelBody" role="tabpanel"></div>`,
  );
  const myView = viewVersion;
  const tabsEl = $("intelTabs");
  const bodyEl = $("intelBody");

  function drawTabStrip() {
    tabsEl.replaceChildren();
    for (const [key, label] of tabs) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.role = "tab";
      btn.className = "study-tab" + (key === activeTab ? " active" : "");
      btn.setAttribute("aria-selected", String(key === activeTab));
      btn.dataset.intelTab = key;
      btn.textContent = label;
      btn.onclick = () => {
        if (key === activeTab) return;
        activeTab = key;
        drawTabStrip();
        run(() => renderActiveTab(), btn);
      };
      tabsEl.append(btn);
    }
  }
  click("intelRefresh", () => intelligence(activeTab));

  async function renderActiveTab() {
    if (myView !== viewVersion || !bodyEl.isConnected) return;
    bodyEl.replaceChildren();
    if (activeTab === "formats") return renderIntelFormats();
    if (activeTab === "entities") return renderIntelEntities();
    if (activeTab === "compare") return renderIntelCompare();
    if (activeTab === "diff") return renderIntelDiff();
    if (activeTab === "evaluation") return renderIntelEvaluation();
  }

  /* ---------- TAB 1: Import Formats & Safe Webpage URL ---------- */
  async function renderIntelFormats() {
    const supported = [
      ".pdf",
      ".docx",
      ".pptx",
      ".txt",
      ".md",
      ".csv",
      ".xlsx",
      ".png / .jpg (OCR)",
    ];
    bodyEl.innerHTML = `
      <section class="panel">
        <span class="eyebrow">Supported formats</span>
        <h2 class="mt-1">Multi-format document ingestion</h2>
        <div class="intel-format-strip" id="intelFormatStrip"></div>
        <div class="intel-notice mt-3" role="note">
          <strong>Audio transcription disabled:</strong> Audio/video transcription is intentionally disabled because no paid speech-to-text service is configured on this deployment.
        </div>
      </section>
      <div class="study-grid-2">
        <form class="panel m-0" id="intelFormatForm">
          <h2>Upload a document</h2>
          <p class="sub">Import Word, PowerPoint, Markdown, spreadsheets, text or images. Upload PDFs from the Library.</p>
          <label for="intelFile">Choose file</label>
          <input id="intelFile" type="file" accept=".docx,.pptx,.txt,.md,.csv,.xlsx,.png,.jpg,.jpeg" required />
          <label id="ocrChoice" hidden>OCR language<select id="ocrLang"><option value="eng">English</option></select></label>
          <div class="actions mt-4">
            <button type="submit" class="primary" id="intelUploadBtn">Upload &amp; index</button>
          </div>
          <div id="intelUploadOut" class="mt-3" aria-live="polite"></div>
        </form>
        <form class="panel m-0" id="intelUrlForm">
          <h2>Import Webpage URL</h2>
          <div class="intel-notice intel-notice-safe" role="note">
            <strong>SSRF-safe HTTPS only:</strong> Only public <code>https://</code> webpages are accepted. Localhost, private IP ranges, and non-HTTPS schemes are blocked server-side.
          </div>
          <label for="intelUrl">Public HTTPS URL</label>
          <input id="intelUrl" type="url" placeholder="https://example.org/article" pattern="https://.*" required />
          <div class="actions mt-4">
            <button type="submit" class="primary" id="intelUrlBtn">Import webpage</button>
          </div>
          <div id="intelUrlOut" class="mt-3" aria-live="polite"></div>
        </form>
      </div>`;
    const strip = $("intelFormatStrip");
    for (const ext of supported) {
      const b = document.createElement("span");
      b.className = "intel-format-badge";
      b.textContent = ext;
      strip.append(b);
    }
    const disabledBadge = document.createElement("span");
    disabledBadge.className = "intel-format-badge intel-format-disabled";
    disabledBadge.textContent = "Audio (disabled)";
    strip.append(disabledBadge);

    function renderImportResult(container, res, heading) {
      container.replaceChildren();
      const card = document.createElement("div");
      card.className = "intel-result-card";
      const h = document.createElement("strong");
      h.textContent = res.duplicate ? "Already in your library. No new import." : heading;
      const meta = document.createElement("p");
      meta.className = "sub m-0 mt-1";
      const docName = res.filename || res.title || res.url || "Document";
      const parts = [docName];
      if (res.source_format || res.format || res.file_type) parts.push("Format: " + (res.source_format || res.format || res.file_type));
      if (res.page_count !== undefined) parts.push(res.page_count + " page(s)");
      if (res.chunk_count !== undefined || res.chunks !== undefined) parts.push((res.chunk_count ?? res.chunks) + " chunk(s)");
      if (res.status) parts.push("Status: " + res.status);
      meta.textContent = parts.join(" · ");
      card.append(h, meta);
      container.append(card);
      if (res.id && res.status === "ready" && !readyDocs.some(d => d.id === res.id)) {
        readyDocs.push(res);
        docChoices.push([res.id, docName]);
      }
    }

    $("intelFile").onchange = async (event) => {
      const choice = $("ocrChoice"), languages = $("ocrLang");
      choice.hidden = !/\.(png|jpe?g)$/i.test(event.target.files?.[0]?.name || "");
      if (choice.hidden || languages.options.length > 1) return;
      try {
        const {ocr_languages: available} = await api("intelligence/formats");
        if (available?.length) languages.replaceChildren(...available.map(code => new Option(code === "eng" ? "English" : code, code)));
      } catch { if (choice.isConnected) notify("Could not load OCR languages. Using English."); }
    };
    form("intelFormatForm", async () => {
      const fileInput = $("intelFile");
      const file = fileInput.files?.[0];
      if (!file) return notify("Select a file to upload.");
      const out = $("intelUploadOut");
      out.innerHTML = `<p class="sub m-0">Uploading and parsing ${esc(file.name)}…</p>`;
      const fd = new FormData();
      fd.append("file", file);
      if (!$("ocrChoice").hidden) fd.append("ocr_language", $("ocrLang").value || "eng");
      const res = await api("intelligence/import-format", "POST", fd);
      invalidateLibrary();
      if (myView !== viewVersion || activeTab !== "formats" || !out.isConnected) return;
      renderImportResult(out, res, "Imported successfully");
      fileInput.value = "";
      $("ocrChoice").hidden = true;
      if (!res.duplicate) notify("Imported " + (res.filename || file.name) + ".");
    });

    form("intelUrlForm", async () => {
      const rawUrl = $("intelUrl").value.trim();
      if (!/^https:\/\//i.test(rawUrl)) {
        return notify("Only public https:// URLs are allowed.");
      }
      const out = $("intelUrlOut");
      out.innerHTML = `<p class="sub m-0">Fetching and indexing webpage safely…</p>`;
      const res = await api("intelligence/import-url", "POST", { url: rawUrl });
      invalidateLibrary();
      if (myView !== viewVersion || activeTab !== "formats" || !out.isConnected) return;
      renderImportResult(out, res, "Webpage imported");
      $("intelUrl").value = "";
      if (!res.duplicate) notify("Webpage imported into your library.");
    });
  }

  /* ---------- TAB 2: Entities, Equations & Suggested Prompts ---------- */
  async function renderIntelEntities() {
    if (!readyDocs.length) {
      bodyEl.innerHTML = `<div class="panel"><h2>No ready documents yet</h2><p class="sub">Upload a document in Library or Import Formats to extract entities, definitions, and equations.</p></div>`;
      return;
    }
    bodyEl.innerHTML = `
      <form class="panel" id="intelEntityForm">
        <h2>Structured Extraction &amp; Prompts</h2>
        <p class="sub">Extract dates, numbers, named entities, definitions, and equations with page citations from any indexed document.</p>
        <div class="study-form-grid">
          <div>
            <label for="intelEntityDoc">Document</label>
            <select id="intelEntityDoc">${options(docChoices)}</select>
          </div>
          <div class="actions items-end">
            <button type="submit" class="primary" id="intelExtractBtn">Extract entities &amp; equations</button>
          </div>
        </div>
      </form>
      <section class="panel" id="intelPromptsPanel">
        <div class="row">
          <h2 class="m-0">Suggested document prompts</h2>
          <button type="button" class="plain" id="intelLoadPromptsBtn">Reload prompts</button>
        </div>
        <div id="intelPromptsOut" class="intel-prompt-strip mt-3" aria-live="polite"></div>
      </section>
      <section id="intelEntitiesOut" aria-live="polite"></section>`;

    async function loadPrompts(docId) {
      const box = $("intelPromptsOut");
      if (!box || !docId) return;
      box.innerHTML = `<p class="sub m-0">Loading suggested prompts…</p>`;
      try {
        const res = await api("intelligence/prompts/" + encodeURIComponent(docId));
        if (myView !== viewVersion || activeTab !== "entities" || !box.isConnected || docId !== docSel.value) return;
        const prompts = Array.isArray(res) ? res : (res.prompts || res.items || []);
        box.replaceChildren();
        if (!prompts.length) {
          const p = document.createElement("p");
          p.className = "sub m-0";
          p.textContent = "No suggested prompts available for this document.";
          box.append(p);
          return;
        }
        for (const item of prompts) {
          const text = typeof item === "string" ? item : (item.prompt || item.text || item.question || "");
          if (!text) continue;
          const btn = document.createElement("button");
          btn.type = "button";
          btn.className = "intel-prompt-chip";
          btn.textContent = text;
          btn.onclick = () => {
            const existing = sessionStorage.getItem(draftKey("", docId));
            const value = existing ? existing + "\n" + text : text;
            return run(() => chat(docId, "", [], null, null, false, "Original", {value}), btn);
          };
          box.append(btn);
        }
      } catch {
        if (box.isConnected && docId === docSel.value) box.innerHTML = `<p class="sub m-0">Suggested prompts are unavailable right now.</p>`;
      }
    }

    const docSel = $("intelEntityDoc");
    docSel.onchange = () => {
      $("intelEntitiesOut").replaceChildren();
      loadPrompts(docSel.value);
    };
    click("intelLoadPromptsBtn", () => loadPrompts(docSel.value));
    loadPrompts(docSel.value);

    function renderEntityBucket(title, items) {
      const card = document.createElement("section");
      card.className = "panel m-0 intel-bucket";
      const h3 = document.createElement("h3");
      h3.textContent = title;
      const count = document.createElement("span");
      count.className = "badge";
      count.textContent = String(items.length);
      const head = document.createElement("div");
      head.className = "row mb-2";
      head.append(h3, count);
      card.append(head);
      if (!items.length) {
        const p = document.createElement("p");
        p.className = "sub m-0";
        p.textContent = "None detected.";
        card.append(p);
        return card;
      }
      const list = document.createElement("ul");
      list.className = "intel-item-list";
      for (const entry of items) {
        const li = document.createElement("li");
        li.className = "intel-item-row";
        const mainText = document.createElement("span");
        if (entry && typeof entry === "object") {
          const headTxt = entry.field || entry.term || entry.name || entry.expression || entry.equation || entry.value || entry.text || "";
          const tailTxt = entry.field ? entry.value : entry.definition || entry.context || entry.description || entry.label || "";
          if (headTxt && tailTxt) {
            const strong = document.createElement("strong");
            strong.textContent = headTxt;
            const sep = document.createTextNode(" — " + tailTxt);
            mainText.append(strong, sep);
          } else {
            mainText.textContent = headTxt || tailTxt || intelNormalizeValue(entry);
          }
          li.append(mainText);
          const doc = readyDocs.find(d => d.id === docSel.value);
          if (entry.page_number || entry.page) intelRenderCitations(li, [{...entry, document_id: doc.id, filename: doc.filename, source_format: doc.source_format}]);
        } else {
          mainText.textContent = String(entry);
          li.append(mainText);
        }
        list.append(li);
      }
      card.append(list);
      return card;
    }

    form("intelEntityForm", async () => {
      const docId = docSel.value;
      const out = $("intelEntitiesOut");
      out.innerHTML = `<div class="panel" role="status"><p class="sub m-0">Extracting structured entities &amp; equations…</p></div>`;
      const res = await api("intelligence/entities", "POST", { document_id: docId });
      if (myView !== viewVersion || activeTab !== "entities" || !out.isConnected || docId !== docSel.value) return;
      const grid = document.createElement("div");
      grid.className = "intel-entity-grid";
      if (res.fields?.length) grid.append(renderEntityBucket("Structured fields", res.fields));
      grid.append(
        renderEntityBucket("Dates", Array.isArray(res.dates) ? res.dates : []),
        renderEntityBucket("Numbers", res.figures || res.numbers || []),
        renderEntityBucket("Emails", res.emails || []),
        renderEntityBucket("Codes", res.codes || []),
        renderEntityBucket("Entities", Array.isArray(res.entities) ? res.entities : []),
        renderEntityBucket("Definitions", Array.isArray(res.definitions) ? res.definitions : []),
        renderEntityBucket("Equations", Array.isArray(res.equations) ? res.equations : []),
      );
      out.replaceChildren(grid);
      if (res.truncated) out.prepend("Only part of the document was analyzed.");
    });
  }

  /* ---------- TAB 3: Compare, Conflicts & Cross-Document Summary ---------- */
  async function renderIntelCompare() {
    if (readyDocs.length < 2) {
      bodyEl.innerHTML = `<div class="panel"><h2>At least 2 ready documents required</h2><p class="sub">Upload and index at least two documents to run Comparison Matrix, Contradictions &amp; Agreements, or Cross-Document Summary.</p></div>`;
      return;
    }
    bodyEl.innerHTML = `
      <section class="panel">
        <h2>Multi-document Intelligence</h2>
        <p class="sub">Select 2 to 5 documents to compare side by side, detect contradictions/agreements, or generate a cited cross-document synthesis.</p>
        <div class="study-check-list" id="intelCompareDocs"></div>
        <div class="actions mt-3">
          <button type="button" class="primary" id="intelMatrixBtn">Comparison Matrix</button>
          <button type="button" id="intelConflictsBtn">Contradictions &amp; Agreements</button>
          <button type="button" id="intelCrossBtn">Cross-Document Summary</button>
        </div>
      </section>
      <section id="intelCompareOut" aria-live="polite"></section>`;
    buildDocCheckList($("intelCompareDocs"), readyDocs, "cmpdoc", readyDocs.slice(0, 2).map((d) => d.id));

    function getSelectedIds() {
      const ids = selectedCheckValues($("intelCompareDocs"));
      if (ids.length < 2 || ids.length > 5) {
        notify("Select between 2 and 5 documents.");
        return null;
      }
      return ids;
    }

    click("intelMatrixBtn", async () => {
      const ids = getSelectedIds();
      if (!ids) return;
      const out = $("intelCompareOut");
      out.innerHTML = `<div class="panel" role="status"><p class="sub m-0">Building comparison matrix…</p></div>`;
      const res = await api("intelligence/compare-matrix", "POST", { document_ids: ids });
      if (myView !== viewVersion || activeTab !== "compare" || !out.isConnected) return;
      const panel = document.createElement("div");
      panel.className = "panel";
      const h2 = document.createElement("h2");
      h2.textContent = "Comparison Matrix";
      panel.append(h2);
      const cols = Array.isArray(res.columns) ? res.columns : (Array.isArray(res.documents) ? res.documents : []);
      const rows = Array.isArray(res.rows) ? res.rows : (Array.isArray(res.matrix) ? res.matrix : res.fields || []);
      if (!rows.length) {
        const p = document.createElement("p");
        p.className = "sub m-0";
        p.textContent = "No comparable aspects returned.";
        panel.append(p);
      } else {
        const wrap = document.createElement("div");
        wrap.className = "grid-scroll";
        const table = document.createElement("table");
        const thead = document.createElement("thead");
        const hr = document.createElement("tr");
        const headers = cols.length ? ["Aspect", ...cols.map((c) => typeof c === "string" ? c : (c.filename || c.title || c.id || "Doc"))] : ["Aspect", "Comparison"];
        for (const h of headers) {
          const th = document.createElement("th");
          th.textContent = h;
          hr.append(th);
        }
        thead.append(hr);
        const tbody = document.createElement("tbody");
        for (const r of rows) {
          const tr = document.createElement("tr");
          const tdAspect = document.createElement("td");
          const aspectStrong = document.createElement("strong");
          aspectStrong.textContent = r.field || r.aspect || r.topic || r.dimension || "Aspect";
          tdAspect.append(aspectStrong);
          if (r.status) tdAspect.append(document.createTextNode(" · " + r.status));
          tr.append(tdAspect);
          const vals = r.values || r.cells;
          if (Array.isArray(vals)) {
            for (const v of vals) {
              const td = document.createElement("td");
              td.textContent = v?.present === false ? "—" : intelNormalizeValue(v);
              if (v?.page_number && !v.citations) intelRenderCitations(td, [v]);
              if (v && typeof v === "object" && v.citations) intelRenderCitations(td, v.citations);
              tr.append(td);
            }
          } else if (vals && typeof vals === "object") {
            for (const col of cols) {
              const key = typeof col === "string" ? col : (col.id || col.filename || col.title);
              const td = document.createElement("td");
              const cellVal = vals[key] ?? vals[typeof col === "object" ? col.filename : key];
              td.textContent = intelNormalizeValue(cellVal);
              if (cellVal && typeof cellVal === "object" && cellVal.citations) intelRenderCitations(td, cellVal.citations);
              tr.append(td);
            }
          } else {
            const td = document.createElement("td");
            td.textContent = intelNormalizeValue(r.summary || r.detail || r.text || "—");
            tr.append(td);
          }
          tbody.append(tr);
        }
        table.append(thead, tbody);
        wrap.append(table);
        panel.append(wrap);
      }
      out.replaceChildren(panel);
    });

    click("intelConflictsBtn", async () => {
      const ids = getSelectedIds();
      if (!ids) return;
      const out = $("intelCompareOut");
      out.innerHTML = `<div class="panel" role="status"><p class="sub m-0">Analyzing contradictions and agreements…</p></div>`;
      const res = await api("intelligence/conflicts", "POST", { document_ids: ids });
      if (myView !== viewVersion || activeTab !== "compare" || !out.isConnected) return;
      const grid = document.createElement("div");
      grid.className = "study-grid-2";

      function buildCard(title, items, variant) {
        const card = document.createElement("section");
        card.className = "panel m-0 intel-conflict-card " + variant;
        const h2 = document.createElement("h2");
        h2.textContent = title + " (" + items.length + ")";
        card.append(h2);
        if (!items.length) {
          const p = document.createElement("p");
          p.className = "sub m-0";
          p.textContent = "None identified.";
          card.append(p);
          return card;
        }
        for (const item of items) {
          const row = document.createElement("div");
          row.className = "intel-finding-item";
          const st = document.createElement("strong");
          st.textContent = item.field || item.topic || item.claim || item.title || "Finding";
          const body = document.createElement("p");
          body.className = "m-0 mt-1";
          body.textContent = item.detail || item.description || item.summary || (Array.isArray(item.values) ? item.values.map(v => v.filename + ' · ' + v.value).join(' / ') : intelNormalizeValue(item));
          row.append(st, body);
          intelRenderCitations(row, item.citations || item.sources || item.values);
          card.append(row);
        }
        return card;
      }

      grid.append(
        buildCard("Contradictions", Array.isArray(res.conflicts) ? res.conflicts : Array.isArray(res.contradictions) ? res.contradictions : [], "is-conflict"),
        buildCard("Agreements", Array.isArray(res.agreements) ? res.agreements : [], "is-agree"),
      );
      out.replaceChildren(grid);
    });

    click("intelCrossBtn", async () => {
      const ids = getSelectedIds();
      if (!ids) return;
      const out = $("intelCompareOut");
      out.innerHTML = `<div class="panel" role="status"><p class="sub m-0">Synthesizing cross-document summary…</p></div>`;
      const res = await api("intelligence/cross-summary", "POST", { document_ids: ids });
      if (myView !== viewVersion || activeTab !== "compare" || !out.isConnected) return;
      const panel = document.createElement("div");
      panel.className = "panel";
      const h2 = document.createElement("h2");
      h2.textContent = "Cross-Document Summary";
      panel.append(h2);
      const mdBox = document.createElement("div");
      mdBox.className = "md-body";
      renderMarkdownSafe(mdBox, res.summary || res.text || res.markdown || "", res.citations || []);
      panel.append(mdBox);
      intelRenderCitations(panel, res.citations || res.sources);
      for (const point of res.summary_points || []) {
        const paragraph = document.createElement("p");
        paragraph.textContent = point.text;
        panel.append(paragraph);
        intelRenderCitations(panel, point.citations);
      }
      out.replaceChildren(panel);
    });
  }

  /* ---------- TAB 4: Version Diff ---------- */
  async function renderIntelDiff() {
    if (!readyDocs.length) {
      bodyEl.innerHTML = `<div class="panel"><h2>No ready documents yet</h2><p class="sub">Upload at least two document versions to compare line-by-line changes.</p></div>`;
      return;
    }
    bodyEl.innerHTML = `
      <form class="panel" id="intelDiffForm">
        <h2>Document Version Diff</h2>
        <p class="sub">Compare two documents side by side to inspect added, removed, and unchanged lines.</p>
        <div class="study-form-grid">
          <div>
            <label for="intelDiffLeft">Left (baseline)</label>
            <select id="intelDiffLeft">${options(docChoices)}</select>
          </div>
          <div>
            <label for="intelDiffRight">Right (updated)</label>
            <select id="intelDiffRight">${options(docChoices)}</select>
          </div>
          <div class="actions items-end">
            <button type="submit" class="primary" id="intelDiffBtn">Compare versions</button>
          </div>
        </div>
      </form>
      <section id="intelDiffOut" aria-live="polite"></section>`;
    if (readyDocs.length > 1) $("intelDiffRight").value = readyDocs[1].id;

    form("intelDiffForm", async () => {
      const leftId = $("intelDiffLeft").value;
      const rightId = $("intelDiffRight").value;
      const out = $("intelDiffOut");
      out.innerHTML = `<div class="panel" role="status"><p class="sub m-0">Computing document version diff…</p></div>`;
      const res = await api("intelligence/version-diff", "POST", {
        left_id: leftId,
        right_id: rightId,
      });
      if (myView !== viewVersion || activeTab !== "diff" || !out.isConnected) return;
      const added = Array.isArray(res.added) ? res.added : (Array.isArray(res.added_lines) ? res.added_lines : []);
      const removed = Array.isArray(res.removed) ? res.removed : (Array.isArray(res.removed_lines) ? res.removed_lines : []);
      const unchangedCount = Number(res.unchanged_count ?? res.unchanged ?? 0);
      const rawRatio = Number(res.change_ratio ?? 0);
      const ratioPct = rawRatio <= 1 && rawRatio > 0 ? Math.round(rawRatio * 1000) / 10 : Math.round(rawRatio * 10) / 10;

      const panel = document.createElement("div");
      panel.className = "panel";
      const badges = document.createElement("div");
      badges.className = "study-chips mb-3";
      const ratioBadge = document.createElement("span");
      ratioBadge.className = "intel-diff-badge intel-diff-ratio";
      ratioBadge.textContent = "Change ratio: " + ratioPct + "%";
      const addBadge = document.createElement("span");
      addBadge.className = "intel-diff-badge intel-diff-add";
      addBadge.textContent = "+" + (res.added_count ?? added.length) + " added";
      const remBadge = document.createElement("span");
      remBadge.className = "intel-diff-badge intel-diff-del";
      remBadge.textContent = "−" + (res.removed_count ?? removed.length) + " removed";
      const unchBadge = document.createElement("span");
      unchBadge.className = "intel-diff-badge";
      unchBadge.textContent = unchangedCount + " unchanged";
      badges.append(ratioBadge, addBadge, remBadge, unchBadge);
      panel.append(badges);

      const grid = document.createElement("div");
      grid.className = "study-grid-2";

      function buildDiffList(title, lines, cls, prefix) {
        const box = document.createElement("div");
        const h3 = document.createElement("h3");
        h3.textContent = title;
        box.append(h3);
        if (!lines.length) {
          const p = document.createElement("p");
          p.className = "sub m-0";
          p.textContent = "No lines in this section.";
          box.append(p);
          return box;
        }
        const pre = document.createElement("div");
        pre.className = "intel-diff-lines";
        for (const line of lines) {
          const row = document.createElement("div");
          row.className = "intel-diff-line " + cls;
          row.textContent = prefix + " " + intelNormalizeValue(line);
          if (line.page_number) intelRenderCitations(row, [{...(prefix === "+" ? res.right : res.left), ...line}]);
          pre.append(row);
        }
        box.append(pre);
        return box;
      }

      grid.append(
        buildDiffList("Removed lines", removed, "is-del", "−"),
        buildDiffList("Added lines", added, "is-add", "+"),
      );
      panel.append(grid);
      out.replaceChildren(panel);
    });
  }

  /* ---------- TAB 5: Evaluation Dashboard ---------- */
  async function renderIntelEvaluation() {
    bodyEl.innerHTML = `<div class="panel" role="status"><p class="sub m-0">Loading evaluation metrics…</p></div>`;
    let data = null;
    try {
      data = await api("intelligence/evaluation");
    } catch (e) {
      if (myView !== viewVersion || activeTab !== "evaluation" || !bodyEl.isConnected) return;
      bodyEl.innerHTML = `<div class="panel" role="alert"><p class="m-0">Could not load evaluation dashboard: ${esc(e.message)}</p></div>`;
      return;
    }
    if (myView !== viewVersion || activeTab !== "evaluation" || !bodyEl.isConnected) return;
    const fb = data.live_feedback || data.feedback || data.feedback_trends || {};
    const up = Number(fb.up ?? fb.thumbs_up ?? fb.positive ?? 0);
    const down = Number(fb.down ?? fb.thumbs_down ?? fb.negative ?? 0);
    const lat = data.latency || data.latency_ms || {};
    const p50 = lat.p50 ?? lat.p50_ms ?? null;
    const p95 = lat.p95 ?? lat.p95_ms ?? null;
    const cache = me?.role === "admin" ? (data.cache || data.query_cache || {}) : {};
    const history = data.historical_benchmarks;
    const benchmarks = Array.isArray(history) ? history : [];
    if (history && !Array.isArray(history)) {
      const labels = {
        hit_at_1: "Rank-1 retrieval", citation_accuracy: "Citation accuracy",
        citation_coverage: "Citation coverage", answer_evidence_match: "Answer evidence",
        not_found_accuracy: "Missing evidence", original_checks: "Original PDF checks",
        additional_layout_checks: "Additional layout checks",
      };
      for (const [key, split] of [["full_104", "Full 104"], ["holdout_56", "Holdout 56"], ["real_pdf_checks", "Real PDFs"]]) {
        for (const [metric, score] of Object.entries(history[key] || {})) {
          benchmarks.push({suite: labels[metric] || metric, split, score, notes: "Offline baseline"});
        }
      }
    } else if (!history && Array.isArray(data.benchmarks)) {
      benchmarks.push(...data.benchmarks);
    }

    bodyEl.replaceChildren();

    const stats = document.createElement("div");
    stats.className = "study-stats-grid";
    const statCards = [
      ["Your feedback", "👍 " + up + "  ·  👎 " + down],
      ["Your latency p50", p50 !== null ? p50 + " ms" : "—"],
      ["Your latency p95", p95 !== null ? p95 + " ms" : "—"],
      ...(cache.hits != null ? [["Cache hits / misses", cache.hits + " / " + cache.misses]] : []),
    ];
    for (const [label, value] of statCards) {
      const card = document.createElement("div");
      card.className = "stat";
      const s = document.createElement("small");
      s.textContent = label;
      const b = document.createElement("b");
      b.textContent = value;
      card.append(s, b);
      stats.append(card);
    }
    bodyEl.append(stats);

    function metricTable(title, columns, rows, note) {
      if (!rows?.length) return;
      const panel = document.createElement("section");
      panel.className = "panel";
      const heading = document.createElement("h2");
      heading.textContent = title;
      const wrap = document.createElement("div");
      wrap.className = "grid-scroll";
      const table = document.createElement("table");
      table.setAttribute("aria-label", title);
      const head = table.createTHead().insertRow();
      for (const label of Object.values(columns)) {
        const th = document.createElement("th");
        th.textContent = label;
        head.append(th);
      }
      const body = table.createTBody();
      for (const row of rows) {
        const tr = body.insertRow();
        for (const key of Object.keys(columns)) tr.insertCell().textContent = row[key] ?? "—";
      }
      wrap.append(table);
      panel.append(heading, wrap);
      if (note) {
        const caption = document.createElement("p");
        caption.className = "sub";
        caption.textContent = note;
        panel.append(caption);
      }
      bodyEl.append(panel);
    }
    metricTable("Feedback by message date (UTC)", {date: "Date", up: "Helpful", down: "Needs work"}, data.feedback_trend);
    metricTable("Library resources", {documents: "Documents", pages: "Pages", chunks: "Chunks", source_bytes: "Source bytes"}, data.resources && [data.resources]);
    metricTable("Historical retrieval comparison · 48 questions", {
      pipeline: "Pipeline", hit_at_1: "Rank-1 retrieval", citation_accuracy: "Citation accuracy", not_found_accuracy: "Missing evidence accuracy",
    }, data.comparison, data.model_note);

    const benchPanel = document.createElement("section");
    benchPanel.className = "panel";
    const benchHead = document.createElement("div");
    benchHead.className = "row";
    const h2 = document.createElement("h2");
    h2.className = "m-0";
    h2.textContent = "Historical Offline Benchmark";
    const tag = document.createElement("span");
    tag.className = "badge";
    tag.textContent = "Offline snapshot · not live confidence";
    benchHead.append(h2, tag);
    benchPanel.append(benchHead);

    const note = document.createElement("p");
    note.className = "sub mt-2";
    note.textContent = "These scores come from earlier test runs (Full 104 / Holdout 56).";
    benchPanel.append(note);

    const wrap = document.createElement("div");
    wrap.className = "grid-scroll";
    const table = document.createElement("table");
    const thead = document.createElement("thead");
    const hr = document.createElement("tr");
    for (const col of ["Suite", "Split / Scope", "Score", "Notes"]) {
      const th = document.createElement("th");
      th.textContent = col;
      hr.append(th);
    }
    thead.append(hr);
    const tbody = document.createElement("tbody");
    if (benchmarks.length) {
      for (const row of benchmarks) {
        const tr = document.createElement("tr");
        for (const val of [row.suite || row.name || "Benchmark", row.split || row.scope || "—", row.score || row.result || "—", row.notes || "—"]) {
          const td = document.createElement("td");
          td.textContent = String(val);
          tr.append(td);
        }
        tbody.append(tr);
      }
    } else {
      const tr = document.createElement("tr");
      const td = document.createElement("td");
      td.colSpan = 4;
      td.textContent = "No historical benchmark entries returned.";
      tr.append(td);
      tbody.append(tr);
    }
    table.append(thead, tbody);
    wrap.append(table);
    benchPanel.append(wrap);
    bodyEl.append(benchPanel);

    if (cache.hits == null) return;
    const cachePanel = document.createElement("section");
    cachePanel.className = "panel";
    const ch2 = document.createElement("h2");
    ch2.textContent = "Query Cache Statistics";
    cachePanel.append(ch2);
    const cp = document.createElement("p");
    cp.className = "sub m-0";
    const size = cache.entries ?? cache.size ?? 0;
    cp.textContent = "Entries: " + size + " · Hits: " + (cache.hits ?? 0) + " · Misses: " + (cache.misses ?? 0) + (cache.hit_rate !== undefined && cache.hit_rate !== null ? " · Hit ratio: " + cache.hit_rate : "");
    cachePanel.append(cp);
    bodyEl.append(cachePanel);
  }

  drawTabStrip();
  await renderActiveTab();
}
window.addEventListener("pagehide", () => $("secret")?.remove());
run(boot);
