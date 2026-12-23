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
function save(pair) {
  tokens = pair;
  if (pair) sessionStorage.setItem("session", JSON.stringify(pair));
  else sessionStorage.removeItem("session");
}
function reset() {
  save(null);
  me = null;
  docs = [];
  nav.replaceChildren();
  account.textContent = "PDF workspace";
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
  return stream ? res : res.json();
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
function auth(signup) {
  viewVersion++;
  main.innerHTML = `<div class="login"><section class="intro"><span class="eyebrow">Your PDF workspace</span>
 <h1>Ask a question.<br><em>Find the page.</em></h1><p>Read across documents, trace answers to their sources and keep the key points close.</p>
 <svg viewBox="0 0 430 197" aria-hidden="true"><g transform="translate(60 30) rotate(-9 94 80)"><rect width="180" height="210" rx="10" fill="#86bb9b"/><rect x="14" y="10" width="180" height="210" rx="10" fill="#f7f7e7"/><path stroke="#bdd7c4" stroke-width="6" d="M37 43h80M37 72h130M37 88h118M37 104h120M37 120h125M37 136h87"/><path stroke="#b9e778" stroke-width="11" d="M37 88h105"/></g><rect x="177" y="65" width="235" height="99" rx="15" fill="#e9f5e7"/><text x="198" y="96" font-size="13" font-weight="700" fill="#235547">SOURCE · PAGE 12</text><path stroke="#739d8e" stroke-width="5" d="M199 116h173M199 131h124"/><path d="M326 12q0 27 25 27-25 0-25 27 0-27-25-27 25 0 25-27" fill="#caed95"/></svg></section>
 <form id="login"><h2>${signup ? "Create your account" : "Welcome back"}</h2><p class="sub">${signup ? "Start with three PDFs a month for free." : "Sign in to your document library."}</p>
 ${signup ? '<label for="name">Full name</label><input id="name" autocomplete="name" maxlength="80" required>' : ""}
 <label for="email">Email address</label><input type="email" autocomplete="email" id="email" placeholder="you@example.com" required>
 <label for="pass">Password</label><input type="password" id="pass" minlength="8" maxlength="128" autocomplete="${signup ? "new" : "current"}-password" placeholder="At least 8 characters" required>
 <button type="submit" class="primary">${signup ? "Create account" : "Sign in"} &nbsp; →</button>
 <button type="button" id="switch" class="plain">${signup ? "Already registered? Sign in" : "New here? Create account"}</button><button type="button" id="verify-link" class="plain">Verify an existing email</button></form></div>`;
  googleButton($("login"),false);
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
  account.innerHTML = '<button id="profile" class="plain"></button>';
  $("profile").textContent = me.name;
  click("profile", () => profile());
  const links = {
    Library: library,
    Upload: upload,
    Chat: chat,
    Summaries: summaries,
    Tools: tools,
    Workspaces: spaces,
    Plan: billing,
  };
  if (me.role === "admin") links.Admin = admin;
  nav.replaceChildren();
  for (const [title, fn] of Object.entries(links)) {
    const b = document.createElement("button");
    b.textContent = title;
    b.onclick = () => run(() => fn(), b);
    nav.append(b);
  }
  await library();
}
function show(title, html) {
  viewVersion++;
  for (const b of nav.children)
    b.classList.toggle("active", b.textContent === title);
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
async function library() {
  const view = ++viewVersion;
  const { usage: u } = await api("usage");
  if (view !== viewVersion) return;
  const files = await api("documents");
  if (view !== viewVersion) return;
  docs = files;
  show(
    "Library",
    `<div class="row"><h1>Document library</h1><button id="add" class="primary">＋ Upload PDF</button></div>
 ${stats([
   ["PDFs this month", u.documents_processed + " / " + u.monthly_documents],
   ["Pages", u.pages_processed],
   ["Questions", u.questions_asked],
 ])}
 <input id="search" type="search" placeholder="Search your library" aria-label="Search your library"><div id="list"></div>`,
  );
  click("add", upload);
  function draw() {
    const items = docs.filter((d) =>
      d.filename.toLowerCase().includes($("search").value.toLowerCase()),
    );
    $("list").innerHTML =
      items
        .map(
          (d) =>
            `<div class="item row"><div class="name"><strong>${esc(d.filename)}</strong><br><small>${d.page_count} pages · ${esc(d.created_at.slice(0, 10))} &nbsp;</small><span class="badge ${d.status === "failed" ? "failed" : ""}">${esc(d.status)}</span>${d.managed && ["pending", "processing"].includes(d.status) ? `<div><progress aria-label="Pages indexed" value="${d.processed}" max="${d.page_count}"></progress> ${d.processed} / ${d.page_count} pages ${d.attempts > 1 ? "· retry " + (d.attempts - 1) : ""}</div>` : ""}${d.error ? "<p>" + esc(d.error) + "</p>" : ""}</div><div class="actions">${d.status === "ready" ? `<button class="primary" id="c${d.id}">Chat</button><button id="s${d.id}">Summarize</button>` : d.managed ? `<button id="j${d.id}">${d.status === "failed" ? "Retry" : "Cancel"}</button>` : ""}<button id="r${d.id}">Rename</button><button class="danger" id="d${d.id}">Delete</button></div></div>`,
        )
        .join("") ||
      '<div class="empty"><h3>' +
        (docs.length ? "No matching documents" : "Your library is ready") +
        "</h3><p>" +
        (docs.length
          ? "Try a different filename."
          : "Add a PDF to start asking questions.") +
        "</p></div>";
    for (const d of items) {
      if (d.status === "ready") {
        click("c" + d.id, () => chat(d.id));
        click("s" + d.id, () => summaries(d.id));
      }
      if ($("j" + d.id))
        click("j" + d.id, async () => {
          await api(
            "documents/" +
              d.id +
              (d.status === "failed" ? "/retry" : "/cancel"),
            "POST",
          );
          await library();
        });
      click("r" + d.id, async () => {
        const filename = prompt("Filename", d.filename)?.trim();
        if (filename) {
          await api("documents/" + d.id, "PATCH", { filename });
          await library();
        }
      });
      click("d" + d.id, async () => {
        if (
          confirm(
            "Permanently delete " + d.filename + " and its document chats?",
          )
        ) {
          await api("documents/" + d.id, "DELETE");
          await library();
        }
      });
    }
  }
  $("search").oninput = draw;
  draw();
  const list = $("list");
  const active = viewVersion;
  const pending = () =>
    docs.some((d) => d.managed && ["pending", "processing"].includes(d.status));
  async function poll() {
    if (!list.isConnected || active !== viewVersion) return;
    try {
      const stalled = docs.find((d) => d.stalled);
      if (stalled) await api("documents/" + stalled.id + "/resume", "POST");
      const next = await api("documents");
      if (!list.isConnected || active !== viewVersion) return;
      docs = next;
      if (!pending()) return await library();
      draw();
    } catch (e) {
      if (list.isConnected) notify(e.message);
    }
    if (list.isConnected) setTimeout(poll, 5000);
  }
  if (pending()) setTimeout(poll, 3500);
}
async function upload() {
  const view = ++viewVersion;
  const { usage: u } = await api("usage");
  if (view !== viewVersion) return;
  show(
    "Upload",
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
async function sources(view) {
  const files = await api("documents");
  if (view !== viewVersion) return false;
  docs = files.filter((d) => d.status === "ready");
  if (!docs.length) {
    show(
      "",
      '<div class="empty"><h2>Add a document first</h2><button class="primary" id="go">Upload PDF</button></div>',
    );
    click("go", upload);
    return false;
  }
  return true;
}
function exports(text) {
  $("exports").innerHTML =
    '<button id="md">Markdown ↓</button><button id="pdf">Print / Save PDF</button>';
  click("md", () => {
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([text], { type: "text/markdown" }));
    a.download = "DocuMind.md";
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
  function path(n, type) {
    const params = new URLSearchParams({ format: type });
    if (n === ref.page) {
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
    try {
      const response = await api(path(n, "image"), "GET", null, true);
      const blob = await response.blob();
      if (!dialog.open) return;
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
) {
  const view = ++viewVersion;
  if (!(await sources(view))) return;
  const threads = (await api("chat")).filter(
    (t) => (t.document_id || "") === did,
  );
  if (view !== viewVersion) return;
  const messages = cid ? await api("chat/" + cid) : [];
  if (view !== viewVersion) return;
  show(
    "Chat",
    `<div class="row"><h1>Ask your library</h1><div class="actions"><div class="actions" id="exports"></div>${cid ? '<button id="renameChat">Rename chat</button><button class="danger" id="deleteChat">Delete chat</button>' : ""}</div></div>
 <div class="options"><div><label for="doc">Source</label><select id="doc">${options([["", "All documents"], ...docs.map((d) => [d.id, d.filename])], did)}</select></div>
 <div><label for="thread">Conversation</label><select id="thread">${options([["", "New conversation"], ...threads.map((t) => [t.id, t.title])], cid)}</select></div>
 <div><label for="lang">Answer language</label><select id="lang">${options(
   ["English", ...Object.keys(translationCodes)].map((l) => [l, l]),
   lang,
 )}</select></div></div>
 <details class="no-print" ${sourceLang !== "Original" ? "open" : ""}><summary>Search English PDFs in another language</summary>
 <label for="sourceLang">Question language</label><select id="sourceLang">${options([["Original", "Use original question"], ...Object.keys(translationCodes).map(l => [l, l])], sourceLang)}</select>
 <div id="translationBox"><label for="translation">English search translation (optional)</label><input id="translation" maxlength="1200" placeholder="Leave blank for automatic translation"></div></details>
 <label class="no-print"><input type="checkbox" id="easy" ${simple ? "checked" : ""}> Explain like I’m a beginner</label>
 <div id="turns"></div><div class="actions" id="suggest"></div>
 <form class="ask" id="ask"><input id="question" aria-label="Question" placeholder="Ask a question about your sources" required maxlength="1200"><button type="submit" class="primary">Send</button></form>`,
  );
  $("sourceLang").onchange = () => {
    $("translationBox").hidden = $("sourceLang").value === "Original";
    $("translation").value = "";
  };
  $("sourceLang").onchange();
  if (cid) click("renameChat", async () => {
    const button = $("renameChat");
    const title = prompt("Conversation title (1–70 characters)", $("thread").selectedOptions[0].textContent)?.trim();
    if (title === undefined) return;
    if (!title || [...title].length > 70) throw new Error("Use 1–70 characters for the title.");
    await api("chat/" + cid, "PATCH", { title });
    if (button.isConnected) await chat(did, cid, [], $("lang").value, $("easy").checked);
  });
  if (cid) click("deleteChat", async () => {
    const button = $("deleteChat");
    if (!confirm("Permanently delete this conversation and its messages? The PDF will stay in your library.")) return;
    await api("chat/" + cid, "DELETE");
    if (button.isConnected) await chat(did, "", [], lang, simple);
  });
  $("doc").onchange = (e) => run(() => chat(e.target.value, "", [], $("lang").value, $("easy").checked));
  $("thread").onchange = (e) => run(() => chat(did, e.target.value, [], $("lang").value, $("easy").checked));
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
  if (messages.length) exports(report);
  else
    $("turns").innerHTML =
      '<div class="empty"><h3>What would you like to know?</h3>Ask about a finding, a number or an argument.</div>';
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
    const question = $("question").value.trim();
    if (!question) return;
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
      suggestions = [];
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
        }
      }
      if (!text) throw Error("The model returned an empty response.");
      if (answer.isConnected) {
        await chat(did, next, suggestions, language, beginner, translateLatest, questionLanguage);
        $("ask")?.scrollIntoView({ block: "end" });
      }
    } catch (err) {
      answer.textContent = err.message;
      limitPrompt(err);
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
  if (!(await sources(view))) return;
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
      exports(text);
    } catch (e) {
      if (current !== version || !el.isConnected) return;
      if (previous) displaySummary(el, previous);
      else el.textContent = e.message;
      if (previous) exports(previous);
      throw e;
    } finally {
      controls.forEach(b => b.disabled = false);
    }
  }
}
async function tools() {
  const view = ++viewVersion;
  if (!(await sources(view))) return;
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
  show(
    "Plan",
    `<h1>Plan & usage</h1><p>${esc(u.name)} plan · resets ${esc(u.period_end)}</p>
 ${meters(u, activity)}
 <p>Workspaces owned · ${Number(activity.owned_spaces || 0)} / 10 &nbsp; Active developer keys · ${Number(activity.active_keys || 0)}</p>
 <p>Usage resets in UTC. Storage includes reserved uploads. AI budget estimates include outstanding reservations and are separate from subscription payments.</p>
 <h2>Plans</h2>
 <div class="stats">${plans.map((p) => `<div class="stat"><b>${esc(p.name)}</b><small>${p.active ? p.monthly_documents + " PDFs per month · " + p.max_pages + " pages each" : "Coming soon"}</small></div>`).join("")}</div>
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
  if (!s.status && !billing_enabled) {
    $("billing").textContent = "Paid upgrades are currently unavailable.";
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
function profile(proof = null) {
  show(
    "",
    `<div class="panel"><h1>Profile</h1><h3>${esc(me.name)}</h3><p>${esc(me.email)} · ${esc(me.role)}</p><div class="actions"><button id="keys">Developer keys</button><button id="logout">Sign out</button></div></div>
 <details id="eraseDetails"><summary class="danger">Delete my account and all data</summary>
 <form id="erase"><p>This permanently removes your login, PDFs, vectors, chats, summaries, workspaces, API keys and receipts. Save receipts first. Cancel recurring billing or pending checkout in Plan. You lose any remaining paid access. <a href="/privacy.html" target="_blank" rel="noopener">Privacy policy</a></p>
 <label for="erasePassword">Current password</label><input type="password" autocomplete="current-password" required minlength="8" maxlength="128" id="erasePassword">
 <label for="confirmDelete">Type DELETE to confirm</label><input required pattern="DELETE" autocomplete="off" id="confirmDelete">
 <button class="danger" type="submit">Permanently delete account</button></form></details>`,
  );
  click("keys", developerKeys);
  if (proof) {
    $("eraseDetails").open = true;
    $("erasePassword").required = false;
    $("erasePassword").hidden = true;
    document.querySelector('label[for="erasePassword"]').textContent = "Google confirmation will be checked on submission.";
    $("confirmDelete").focus();
  } else googleButton($("erase"),true);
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
  click("logout", async () => {
    try {
      await api("auth/logout", "POST");
    } finally {
      reset();
    }
  });
}
async function admin() {
  const view = ++viewVersion;
  const data = await api("admin");
  if (view !== viewVersion) return;
  show(
    "Admin",
    "<h1>Service overview</h1>" +
      stats(Object.entries(data).map(([k, v]) => [k.replaceAll("_", " "), v])) +
      '<h2>Account costs this month</h2><p>Estimated USD based on token ceilings, including unsettled requests. Local inference records zero provider cost.</p><div id="costs"></div>',
  );
  const node = $("costs");
  async function draw(offset) {
    const { items, more } = await api("admin/costs?offset=" + offset);
    node.innerHTML = dataGrid(
      ["Account", "AI requests", "Tokens", "Estimated USD", "Unsettled"],
      items.map((i) => [
        i.email,
        i.requests,
        i.tokens,
        Number(i.estimated_usd).toFixed(6),
        i.unsettled,
      ]),
    );
    pager(node, offset, 50, more, draw);
  }
  await draw(0);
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

async function developerKeys(fresh) {
  show("", `<h1>Developer keys</h1>
    <p>Read-only access to your own ready documents. Use the X-API-Key header on <code>/api/v1/developer/documents</code>. Keep keys on a trusted server.</p>
    <section class="panel no-print" id="secret" hidden><strong>Save this key now. It is shown once.</strong>
    <input readonly id="oneKey" aria-label="New developer key"><div class="actions"><button id="copyKey">Copy</button><button id="dismissKey">Hide permanently</button></div></section>
    <form class="panel" id="makeKey"><div class="options"><div><label for="keyName">Name</label><input id="keyName" required maxlength="60"></div>
    <div><label for="scope">Access</label><select id="scope"><option value="metadata">Document metadata</option><option value="pages">Metadata and extracted page text</option></select></div>
    <div><label for="days">Expires after</label><select id="days"><option>7</option><option selected>30</option><option>90</option></select></div></div>
    <button class="primary" type="submit">Create key</button></form><h2>Issued keys</h2><div id="issued"></div>`);
  if (fresh) {
    $("secret").hidden = false;
    $("oneKey").value = fresh;

    click("copyKey", async () => {
      await navigator.clipboard.writeText($("oneKey").value);
      notify("Key copied.");
    });
    click("dismissKey", () => $("secret").remove());
  }
  const issued = $("issued");
  form("makeKey", async () => {
    const result = await api("keys","POST",{name:$("keyName").value.trim(),scope:$("scope").value,days:Number($("days").value)});
    if (issued.isConnected) await developerKeys(result.key);
  });
  for (const k of await api("keys")) {
    accessRow(issued,k.name,`${k.scope} · ${k.calls} calls · ${k.expired?"Expired":"Expires"} ${new Date(k.expires_at).toLocaleDateString()}`,[
      ["Revoke",async () => {
        if (!confirm("Revoke this key immediately?")) return;
        await api("keys/"+k.id,"DELETE");
        await developerKeys();
      }]
    ]);
  }
  if (!issued.children.length) issued.textContent="No developer keys.";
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
  const available=(await api("documents")).filter(d=>d.status==="ready"&&!w.documents.some(x=>x.id===d.id));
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
