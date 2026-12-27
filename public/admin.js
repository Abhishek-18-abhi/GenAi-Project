(function () {
  "use strict";

  function supportOptions(labels, selected) {
    return Object.entries(labels || {})
      .map(
        ([val, label]) =>
          `<option value="${esc(val)}"${val === selected ? " selected" : ""}>${esc(label)}</option>`,
      )
      .join("");
  }

  const inquiryStates = [
    "New",
    "Under review",
    "Awaiting response",
    "Approved",
    "Rejected",
    "Resolved",
  ];
  const inquiryWorkflowLabels = {
    new: "New",
    in_review: "In review",
    need_info: "Need info",
    approved: "Approved",
    rejected: "Rejected",
    converted: "Converted",
  };
  const inquiryWorkflowMap = {
    New: "new",
    "Under review": "in_review",
    "Awaiting response": "need_info",
    Approved: "approved",
    Rejected: "rejected",
    Resolved: "converted",
    new: "new",
    in_review: "in_review",
    need_info: "need_info",
    approved: "approved",
    rejected: "rejected",
    converted: "converted",
  };
  const ticketAllowedTransitions = {
    open: ["open", "in_progress", "awaiting_user", "resolved", "closed"],
    in_progress: ["in_progress", "open", "awaiting_user", "resolved", "closed"],
    awaiting_user: ["awaiting_user", "open", "in_progress", "resolved", "closed"],
    resolved: ["resolved", "closed", "open"],
    closed: ["closed", "open"],
  };
  const announcementAudiences = {
    all: "All users",
    free: "Free",
    pro: "Pro",
    business: "Business",
    new_users: "New users",
  };
  const announcementSeverities = {
    info: "Info",
    warning: "Warning",
    critical: "Critical",
  };
  const announcementDeliveries = {
    banner: "Banner",
    notification: "Notification",
    both: "Banner & notification",
  };
  const newsKinds = {
    general: "General announcement",
    feature: "New feature",
    maintenance: "Maintenance notice",
    important: "Important update",
    subscription: "Subscription update",
  };
  const adminRoleLabels = {
    owner: "Owner",
    admin: "Admin",
    support: "Support",
    finance: "Finance",
    billing: "Billing",
    auditor: "Auditor",
    viewer: "Viewer",
  };
  const ADMIN_NOTIF_POLL_MS = 60000;

  let notifPollTimer = null;
  let mfaEnabledCache = null;
  let inquiryTemplatesCache = null;
  let cannedResponsesCache = null;
  let teamAssigneesCache = null;

  function normalizeInquiryStatus(raw) {
    if (!raw) return "new";
    return inquiryWorkflowMap[raw] || inquiryWorkflowMap[String(raw).toLowerCase()] || "new";
  }

  function formatSlaAge(createdAt) {
    const ts = new Date(createdAt).getTime();
    if (!Number.isFinite(ts)) return "";
    const hours = Math.max(0, Math.floor((Date.now() - ts) / 3600000));
    if (hours < 1) return "<1h";
    if (hours < 48) return hours + "h";
    return Math.floor(hours / 24) + "d";
  }

  function buildSlaBadge(record, createdAt, isClosed = false) {
    const rawState = String(record?.sla_status || record?.sla?.status || "").toLowerCase();
    const ageLabel = record?.sla_age || record?.sla?.age || formatSlaAge(createdAt);
    let state = "ok";
    if (["ok", "due_soon", "overdue"].includes(rawState)) {
      state = rawState;
    } else if (!isClosed && createdAt) {
      const ts = new Date(createdAt).getTime();
      const hours = Number.isFinite(ts) ? (Date.now() - ts) / 3600000 : 0;
      if (hours >= 72) state = "overdue";
      else if (hours >= 24) state = "due_soon";
      else state = "ok";
    }
    const textMap = { ok: "SLA OK", due_soon: "Due soon", overdue: "Overdue" };
    const badge = document.createElement("span");
    badge.className = "badge admin-sla-badge is-" + state;
    badge.textContent = ageLabel ? `${textMap[state]} · ${ageLabel}` : textMap[state];
    return badge;
  }

  function toLocalInputValue(value) {
    if (!value) return "";
    const date = new Date(value);
    if (!Number.isFinite(date.getTime())) return "";
    return new Date(date.getTime() - date.getTimezoneOffset() * 60000)
      .toISOString()
      .slice(0, 16);
  }

  function createAssigneeDatalist(id, emails) {
    let dl = document.getElementById(id);
    if (!dl) {
      dl = document.createElement("datalist");
      dl.id = id;
      document.body.append(dl);
    }
    dl.replaceChildren();
    for (const email of emails || []) {
      const opt = document.createElement("option");
      opt.value = email;
      dl.append(opt);
    }
    return dl;
  }

  async function ensureTeamAssignees() {
    if (Array.isArray(teamAssigneesCache)) return teamAssigneesCache;
    try {
      const res = await adminApi("admin/team");
      const items = res?.items || res?.members || (Array.isArray(res) ? res : []);
      teamAssigneesCache = items
        .map((m) => m.email || m.user_email)
        .filter(Boolean);
    } catch {
      teamAssigneesCache = [];
    }
    return teamAssigneesCache;
  }

  async function ensureInquiryTemplates(force = false) {
    if (!force && Array.isArray(inquiryTemplatesCache)) return inquiryTemplatesCache;
    try {
      const res = await adminApi("admin/inquiries/templates");
      const list = res?.items || res?.templates || (Array.isArray(res) ? res : []);
      inquiryTemplatesCache = list.filter((t) => t && (t.body || t.content || t.text));
    } catch {
      inquiryTemplatesCache = [];
    }
    return inquiryTemplatesCache;
  }

  async function ensureCannedResponses(force = false) {
    if (!force && Array.isArray(cannedResponsesCache)) return cannedResponsesCache;
    try {
      const res = await adminApi("admin/canned-responses");
      const list = res?.items || res?.responses || (Array.isArray(res) ? res : []);
      cannedResponsesCache = list;
    } catch {
      cannedResponsesCache = [];
    }
    return cannedResponsesCache;
  }

  function createInternalNoteBox(labelText, existingText = "") {
    const box = document.createElement("div");
    box.className = "admin-internal-note-box";
    const lbl = document.createElement("span");
    lbl.className = "admin-internal-note-label";
    lbl.textContent = labelText || "Internal only — never shown to user";
    box.append(lbl);
    if (existingText) {
      const p = document.createElement("p");
      p.className = "whitespace-pre-wrap";
      p.textContent = existingText;
      box.append(p);
    }
    return box;
  }

  function currentAdminRole() {
    return typeof me?.admin_role === "string" ? me.admin_role : "";
  }

  function hasRole(...allowed) {
    const r = currentAdminRole();
    if (!r) return true;
    return allowed.includes(r);
  }

  function isOwner() {
    return currentAdminRole() === "owner";
  }

  function canEditUsers() {
    return hasRole("owner", "admin", "super_admin");
  }

  function canManagePlans() {
    return hasRole("owner", "admin", "finance", "billing", "super_admin");
  }

  function canManageTickets() {
    return hasRole("owner", "admin", "support", "super_admin");
  }

  function canManageInquiries() {
    return hasRole("owner", "admin", "support", "sales", "finance", "super_admin");
  }

  function canManageAnnouncements() {
    return hasRole("owner", "admin", "super_admin");
  }

  function canExportAudit() {
    return hasRole("owner", "admin", "auditor", "security", "super_admin");
  }

  function maskEmail(email, mask) {
    if (!mask || !email || !email.includes("@")) return email || "—";
    const [local, domain] = email.split("@", 2);
    return (local.slice(0, 1) || "*") + "***@" + domain;
  }

  function downloadCsv(filename, headers, rows) {
    const body = [headers, ...rows]
      .map((r) => r.map(csvCell).join(","))
      .join("\n");
    const a = document.createElement("a");
    a.href = URL.createObjectURL(
      new Blob(["\ufeff" + body], { type: "text/csv;charset=utf-8" }),
    );
    a.download = filename;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  }

  function setLoading(node, text) {
    if (!node) return;
    node.replaceChildren();
    const p = document.createElement("p");
    p.className = "admin-state admin-state-loading";
    p.setAttribute("role", "status");
    p.textContent = text;
    node.append(p);
  }

  function setEmpty(node, text) {
    if (!node) return;
    node.replaceChildren();
    const p = document.createElement("p");
    p.className = "admin-state admin-state-empty";
    p.textContent = text;
    node.append(p);
  }

  function setError(node, message, onRetry) {
    if (!node) return;
    node.replaceChildren();
    const wrap = document.createElement("div");
    wrap.className = "admin-state admin-state-error";
    const p = document.createElement("p");
    p.setAttribute("role", "alert");
    p.textContent = message || "Something went wrong. Please try again.";
    wrap.append(p);
    if (typeof onRetry === "function") {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.textContent = "Retry";
      btn.onclick = () => run(onRetry, btn);
      wrap.append(btn);
    }
    node.append(wrap);
  }

  function promptStepUp() {
    return new Promise((resolve) => {
      const existing = document.getElementById("adminStepUpDialog");
      if (existing) existing.remove();

      const dialog = document.createElement("dialog");
      dialog.id = "adminStepUpDialog";
      dialog.className = "admin-stepup-dialog";
      dialog.setAttribute("aria-labelledby", "stepUpHeading");

      const formEl = document.createElement("form");
      formEl.className = "admin-stepup-form";
      formEl.noValidate = false;

      const heading = document.createElement("h2");
      heading.id = "stepUpHeading";
      heading.textContent = "Confirm your identity";

      const desc = document.createElement("p");
      desc.className = "sub";
      desc.textContent = mfaEnabledCache
        ? "Enter your password and 6-digit authenticator code to continue."
        : "Enter your password to confirm this sensitive action.";

      const passLabel = document.createElement("label");
      passLabel.textContent = "Password";
      const passInput = document.createElement("input");
      passInput.type = "password";
      passInput.name = "password";
      passInput.autocomplete = "current-password";
      passInput.required = true;
      passLabel.append(passInput);

      const codeLabel = document.createElement("label");
      codeLabel.textContent = mfaEnabledCache
        ? "Authenticator code"
        : "Authenticator code (if MFA is enabled)";
      const codeInput = document.createElement("input");
      codeInput.type = "text";
      codeInput.name = "code";
      codeInput.inputMode = "numeric";
      codeInput.autocomplete = "one-time-code";
      codeInput.maxLength = 12;
      codeInput.placeholder = "6-digit code";
      if (mfaEnabledCache) codeInput.required = true;
      codeLabel.append(codeInput);

      const errBox = document.createElement("p");
      errBox.className = "admin-stepup-error";
      errBox.setAttribute("role", "alert");
      errBox.hidden = true;

      const actions = document.createElement("div");
      actions.className = "actions admin-stepup-actions";
      const cancelBtn = document.createElement("button");
      cancelBtn.type = "button";
      cancelBtn.textContent = "Cancel";
      const submitBtn = document.createElement("button");
      submitBtn.type = "submit";
      submitBtn.className = "primary";
      submitBtn.textContent = "Verify and continue";
      actions.append(cancelBtn, submitBtn);

      formEl.append(heading, desc, passLabel, codeLabel, errBox, actions);
      dialog.append(formEl);
      document.body.append(dialog);

      let settled = false;
      const finish = (ok) => {
        if (settled) return;
        settled = true;
        if (dialog.open) dialog.close();
        dialog.remove();
        resolve(ok);
      };

      cancelBtn.onclick = () => finish(false);
      dialog.addEventListener("cancel", (e) => {
        e.preventDefault();
        finish(false);
      });

      if (mfaEnabledCache === null) {
        api("admin/mfa/status")
          .then((st) => {
            if (!dialog.isConnected) return;
            const enabled = Boolean(st?.enabled || st?.mfa_enabled);
            mfaEnabledCache = enabled;
            if (enabled) {
              desc.textContent =
                "Enter your password and 6-digit authenticator code to continue.";
              codeLabel.firstChild.textContent = "Authenticator code";
              codeInput.required = true;
            }
          })
          .catch(() => {});
      }

      formEl.onsubmit = async (e) => {
        e.preventDefault();
        errBox.hidden = true;
        const password = passInput.value;
        const code = codeInput.value.trim();
        const payload = {};
        if (password) payload.password = password;
        if (code) payload.code = code;
        submitBtn.disabled = true;
        try {
          await api("admin/step-up", "POST", payload);
          finish(true);
        } catch (err) {
          errBox.textContent =
            err?.message || "Verification failed. Please check your credentials.";
          errBox.hidden = false;
          submitBtn.disabled = false;
        }
      };

      dialog.showModal();
      passInput.focus();
    });
  }

  async function adminApi(path, method = "GET", body = null, retryOnStepUp = true) {
    try {
      return await api(path, method, body);
    } catch (err) {
      if (retryOnStepUp && err?.status === 403 && err?.code === "step_up_required") {
        const verified = await promptStepUp();
        if (!verified) throw Error("Verification cancelled.");
        return adminApi(path, method, body, false);
      }
      throw err;
    }
  }

  function renderBreadcrumbs(section) {
    const navEl = document.createElement("nav");
    navEl.className = "admin-breadcrumbs";
    navEl.setAttribute("aria-label", "Breadcrumb");

    const homeBtn = document.createElement("button");
    homeBtn.type = "button";
    homeBtn.className = "plain admin-crumb-link";
    homeBtn.textContent = "Admin Panel";
    homeBtn.onclick = () => run(() => open("Dashboard"));

    const sep = document.createElement("span");
    sep.className = "admin-crumb-sep";
    sep.setAttribute("aria-hidden", "true");
    sep.textContent = "/";

    const current = document.createElement("span");
    current.className = "admin-crumb-current";
    current.setAttribute("aria-current", "page");
    current.textContent = section;

    navEl.append(homeBtn, sep, current);
    return navEl;
  }

  function stopPolling() {
    if (notifPollTimer) {
      clearInterval(notifPollTimer);
      notifPollTimer = null;
    }
  }

  function startPolling() {
    stopPolling();
    if (!adminMode || me?.role !== "admin") return;
    run(loadAdminNotifications);
    notifPollTimer = setInterval(() => {
      if (!adminMode || !tokens || me?.role !== "admin") {
        stopPolling();
        return;
      }
      loadAdminNotifications();
    }, ADMIN_NOTIF_POLL_MS);
  }

  async function loadAdminNotifications() {
    if (!tokens || me?.role !== "admin" || !adminMode) return;
    try {
      const res = await api("admin/notifications");
      const items = Array.isArray(res) ? res : res.items || [];
      cachedNotifications = items;
      unreadNotifCount =
        typeof res.unread_count === "number"
          ? res.unread_count
          : items.filter((n) => !n.is_read && !n.read_at).length;
      renderNotifications();
    } catch {
      renderNotifications();
    }
  }

  async function adminSearch(query) {
    const q = String(query || "").trim();
    if (!q || me?.role !== "admin") return [];
    const res = await api("admin/search?q=" + encodeURIComponent(q));
    const groups = [];
    const users = (res?.users || []).map((u) => ({
      label: u.name || u.email || u.id,
      meta: [u.plan, u.email].filter(Boolean).join(" · ") || "User",
      action: async () => {
        await open("Users");
        if ($("userQuery")) {
          $("userQuery").value = u.email || u.name || "";
          await listUsers(0, $("userQuery").value.trim(), sessionStorage.getItem("dm_admin_mask") === "1");
        }
      },
    }));
    if (users.length) groups.push({ title: "Users", items: users });

    const tickets = (res?.tickets || []).map((t) => ({
      label: t.subject || t.id,
      meta: [t.status, t.priority, t.user_email].filter(Boolean).join(" · ") || "Ticket",
      action: () => open("Support Tickets"),
    }));
    if (tickets.length) groups.push({ title: "Support tickets", items: tickets });

    const inquiries = (res?.inquiries || []).map((i) => ({
      label: i.organization || i.name || i.email || i.id,
      meta: [i.status, i.email].filter(Boolean).join(" · ") || "Inquiry",
      action: () => open("Team Plan Inquiries"),
    }));
    if (inquiries.length) groups.push({ title: "Team inquiries", items: inquiries });

    return groups;
  }

  const USER_FILTER_PRESETS_KEY = "dm_admin_user_filter_presets";
  const BUILTIN_USER_FILTERS = [
    { id: "all", label: "All", filters: {} },
    { id: "free", label: "Free", filters: { plan: "Free" } },
    { id: "pro", label: "Pro", filters: { plan: "Pro" } },
    { id: "business", label: "Business", filters: { plan: "Business" } },
    { id: "suspended", label: "Suspended", filters: { status: "suspended" } },
    { id: "unverified", label: "Unverified", filters: { verified: "false" } },
  ];
  const selectedUserIds = new Set();
  let lastUsersPageItems = [];
  let activeDrawerCleanup = null;

  function svgEl(tag, attrs = {}) {
    const el = document.createElementNS("http://www.w3.org/2000/svg", tag);
    for (const [k, v] of Object.entries(attrs)) {
      el.setAttribute(k, String(v));
    }
    return el;
  }

  function extractKpi(raw, fallback = 0) {
    if (raw && typeof raw === "object" && !Array.isArray(raw)) {
      const value =
        raw.value ?? raw.current ?? raw.count ?? raw.total ?? fallback;
      let delta =
        raw.change_pct ?? raw.pct_change ?? raw.delta_pct ?? raw.change ?? null;
      if (delta === null && raw.previous !== undefined && raw.previous !== null) {
        const prev = Number(raw.previous);
        const cur = Number(value);
        if (Number.isFinite(prev) && Number.isFinite(cur)) {
          delta =
            prev === 0
              ? cur === 0
                ? 0
                : null
              : ((cur - prev) / Math.abs(prev)) * 100;
        }
      }
      return { value, delta: delta === null ? null : Number(delta) };
    }
    return { value: raw ?? fallback, delta: null };
  }

  function formatDeltaBadge(delta, suffix = "vs prev") {
    const badge = document.createElement("span");
    if (delta === null || delta === undefined || !Number.isFinite(Number(delta))) {
      badge.className = "admin-kpi-delta is-na";
      badge.textContent = "— " + suffix;
      return badge;
    }
    const n = Number(delta);
    const abs = Math.abs(n);
    const formatted = (abs >= 100 ? Math.round(n) : Math.round(n * 10) / 10) + "%";
    if (n > 0) {
      badge.className = "admin-kpi-delta is-up";
      badge.textContent = "↑ +" + formatted + " " + suffix;
    } else if (n < 0) {
      badge.className = "admin-kpi-delta is-down";
      badge.textContent = "↓ " + formatted + " " + suffix;
    } else {
      badge.className = "admin-kpi-delta is-flat";
      badge.textContent = "0% " + suffix;
    }
    return badge;
  }

  function formatDurationLabel(minutesOrHours, unit = "h") {
    if (minutesOrHours === null || minutesOrHours === undefined || !Number.isFinite(Number(minutesOrHours))) {
      return "—";
    }
    const v = Number(minutesOrHours);
    if (unit === "m") {
      if (v < 60) return `${Math.round(v)}m`;
      if (v < 1440) return `${Math.round((v / 60) * 10) / 10}h`;
      return `${Math.round((v / 1440) * 10) / 10}d`;
    }
    if (v < 1) return `${Math.round(v * 60)}m`;
    if (v < 48) return `${Math.round(v * 10) / 10}h`;
    return `${Math.round((v / 24) * 10) / 10}d`;
  }

  function renderKpiSkeletons(box) {
    box.replaceChildren();
    const status = document.createElement("div");
    status.setAttribute("role", "status");
    status.setAttribute("aria-label", "Loading dashboard KPIs…");
    const kpiGrid = document.createElement("div");
    kpiGrid.className = "admin-kpi-grid";
    for (let i = 0; i < 10; i++) {
      const card = document.createElement("div");
      card.className = "admin-kpi-card admin-skeleton-card";
      const l1 = document.createElement("div");
      l1.className = "admin-skeleton admin-skeleton-sm";
      const l2 = document.createElement("div");
      l2.className = "admin-skeleton admin-skeleton-lg";
      const l3 = document.createElement("div");
      l3.className = "admin-skeleton admin-skeleton-xs";
      card.append(l1, l2, l3);
      kpiGrid.append(card);
    }
    const chartGrid = document.createElement("div");
    chartGrid.className = "business-grid";
    for (let i = 0; i < 2; i++) {
      const panel = document.createElement("div");
      panel.className = "panel admin-skeleton-card";
      const h = document.createElement("div");
      h.className = "admin-skeleton admin-skeleton-sm";
      const body = document.createElement("div");
      body.className = "admin-skeleton admin-skeleton-chart";
      panel.append(h, body);
      chartGrid.append(panel);
    }
    status.append(kpiGrid, chartGrid);
    box.append(status);
  }

  function createKpiCard(title, valueText, delta, subText = "", extraEl = null) {
    const card = document.createElement("div");
    card.className = "admin-kpi-card";
    const labelEl = document.createElement("div");
    labelEl.className = "admin-kpi-label";
    labelEl.textContent = title;
    const valEl = document.createElement("div");
    valEl.className = "admin-kpi-value";
    valEl.textContent = String(valueText);
    card.append(labelEl, valEl);
    if (delta !== undefined) {
      card.append(formatDeltaBadge(delta));
    }
    if (subText) {
      const sub = document.createElement("div");
      sub.className = "admin-kpi-sub";
      sub.textContent = subText;
      card.append(sub);
    }
    if (extraEl) card.append(extraEl);
    return card;
  }

  function buildChartTable(headers, rows) {
    const wrap = document.createElement("div");
    wrap.className = "admin-chart-table-wrap admin-table-wrap";
    wrap.hidden = true;
    const table = document.createElement("table");
    table.className = "admin-table";
    const thead = document.createElement("thead");
    const trHead = document.createElement("tr");
    for (const h of headers) {
      const th = document.createElement("th");
      th.scope = "col";
      th.textContent = h;
      trHead.append(th);
    }
    thead.append(trHead);
    const tbody = document.createElement("tbody");
    for (const r of rows) {
      const tr = document.createElement("tr");
      for (const cell of r) {
        const td = document.createElement("td");
        td.textContent = String(cell ?? "—");
        tr.append(td);
      }
      tbody.append(tr);
    }
    table.append(thead, tbody);
    wrap.append(table);
    return wrap;
  }

  function buildLineChartCard({ title, labels, series, tableHeaders, tableRows, csvFilename }) {
    const card = document.createElement("section");
    card.className = "panel admin-chart-card";

    const head = document.createElement("div");
    head.className = "row admin-chart-head";
    const h2 = document.createElement("h2");
    h2.textContent = title;
    const controls = document.createElement("div");
    controls.className = "actions";
    const toggleBtn = document.createElement("button");
    toggleBtn.type = "button";
    toggleBtn.className = "plain admin-chart-toggle";
    toggleBtn.setAttribute("aria-pressed", "false");
    toggleBtn.textContent = "View as table";
    const csvBtn = document.createElement("button");
    csvBtn.type = "button";
    csvBtn.className = "plain";
    csvBtn.textContent = "Export CSV ↓";
    csvBtn.onclick = () => downloadCsv(csvFilename, tableHeaders, tableRows);
    controls.append(toggleBtn, csvBtn);
    head.append(h2, controls);

    const legend = document.createElement("div");
    legend.className = "admin-chart-legend";
    for (const s of series) {
      const item = document.createElement("span");
      item.className = "admin-legend-item";
      const dot = document.createElement("span");
      dot.className = "admin-legend-dot " + s.className;
      dot.setAttribute("aria-hidden", "true");
      const txt = document.createElement("span");
      txt.textContent = s.label;
      item.append(dot, txt);
      legend.append(item);
    }

    const svgWrap = document.createElement("div");
    svgWrap.className = "admin-chart-svg-wrap";

    if (!labels.length) {
      const empty = document.createElement("p");
      empty.className = "sub";
      empty.textContent = "No time-series data for this period.";
      svgWrap.append(empty);
    } else {
      const W = 640;
      const H = 220;
      const pad = { top: 16, right: 20, bottom: 32, left: 42 };
      const plotW = W - pad.left - pad.right;
      const plotH = H - pad.top - pad.bottom;
      const allVals = series.flatMap((s) => s.values.map((v) => Number(v) || 0));
      const maxVal = Math.max(1, ...allVals);
      const ticks = 4;

      const svg = svgEl("svg", {
        viewBox: `0 0 ${W} ${H}`,
        class: "admin-chart-svg",
        role: "img",
        "aria-label": `${title} line chart`,
      });

      for (let i = 0; i <= ticks; i++) {
        const y = pad.top + (plotH * (ticks - i)) / ticks;
        const val = Math.round((maxVal * i) / ticks);
        svg.append(
          svgEl("line", {
            x1: pad.left,
            y1: y,
            x2: W - pad.right,
            y2: y,
            class: "admin-chart-gridline",
          }),
        );
        const lbl = svgEl("text", {
          x: pad.left - 8,
          y: y + 4,
          "text-anchor": "end",
          class: "admin-chart-axis-text",
        });
        lbl.textContent = String(val);
        svg.append(lbl);
      }

      const xFor = (idx) =>
        labels.length === 1
          ? pad.left + plotW / 2
          : pad.left + (plotW * idx) / (labels.length - 1);
      const yFor = (val) => pad.top + plotH - ((Number(val) || 0) / maxVal) * plotH;

      const step = Math.max(1, Math.ceil(labels.length / 6));
      for (let i = 0; i < labels.length; i += step) {
        const xLbl = svgEl("text", {
          x: xFor(i),
          y: H - 8,
          "text-anchor": "middle",
          class: "admin-chart-axis-text",
        });
        xLbl.textContent = String(labels[i]).slice(5) || String(labels[i]);
        svg.append(xLbl);
      }
      if (labels.length > 1 && (labels.length - 1) % step !== 0) {
        const last = labels.length - 1;
        const xLbl = svgEl("text", {
          x: xFor(last),
          y: H - 8,
          "text-anchor": "middle",
          class: "admin-chart-axis-text",
        });
        xLbl.textContent = String(labels[last]).slice(5) || String(labels[last]);
        svg.append(xLbl);
      }

      for (const s of series) {
        const pts = s.values.map((v, i) => `${xFor(i).toFixed(1)},${yFor(v).toFixed(1)}`);
        const d = pts.map((p, i) => (i === 0 ? "M" : "L") + p).join(" ");
        svg.append(
          svgEl("path", {
            d,
            class: "admin-chart-line " + s.className,
            fill: "none",
          }),
        );
        if (labels.length <= 45) {
          for (let i = 0; i < labels.length; i++) {
            const dot = svgEl("circle", {
              cx: xFor(i).toFixed(1),
              cy: yFor(s.values[i]).toFixed(1),
              r: 3,
              class: "admin-chart-dot " + s.className,
            });
            const tip = svgEl("title");
            tip.textContent = `${labels[i]} · ${s.label}: ${Number(s.values[i] || 0)}`;
            dot.append(tip);
            svg.append(dot);
          }
        }
      }

      svgWrap.append(svg);
    }

    const tableWrap = buildChartTable(tableHeaders, tableRows);
    toggleBtn.onclick = () => {
      const showTable = tableWrap.hidden;
      tableWrap.hidden = !showTable;
      svgWrap.hidden = showTable;
      toggleBtn.setAttribute("aria-pressed", String(showTable));
      toggleBtn.textContent = showTable ? "View as chart" : "View as table";
    };

    card.append(head, legend, svgWrap, tableWrap);
    return card;
  }

  function buildStackedBarChartCard({ title, labels, series, tableHeaders, tableRows, csvFilename }) {
    const card = document.createElement("section");
    card.className = "panel admin-chart-card";

    const head = document.createElement("div");
    head.className = "row admin-chart-head";
    const h2 = document.createElement("h2");
    h2.textContent = title;
    const controls = document.createElement("div");
    controls.className = "actions";
    const toggleBtn = document.createElement("button");
    toggleBtn.type = "button";
    toggleBtn.className = "plain admin-chart-toggle";
    toggleBtn.setAttribute("aria-pressed", "false");
    toggleBtn.textContent = "View as table";
    const csvBtn = document.createElement("button");
    csvBtn.type = "button";
    csvBtn.className = "plain";
    csvBtn.textContent = "Export CSV ↓";
    csvBtn.onclick = () => downloadCsv(csvFilename, tableHeaders, tableRows);
    controls.append(toggleBtn, csvBtn);
    head.append(h2, controls);

    const legend = document.createElement("div");
    legend.className = "admin-chart-legend";
    for (const s of series) {
      const item = document.createElement("span");
      item.className = "admin-legend-item";
      const dot = document.createElement("span");
      dot.className = "admin-legend-dot " + s.className;
      dot.setAttribute("aria-hidden", "true");
      const txt = document.createElement("span");
      txt.textContent = s.label;
      item.append(dot, txt);
      legend.append(item);
    }

    const svgWrap = document.createElement("div");
    svgWrap.className = "admin-chart-svg-wrap";

    if (!labels.length) {
      const empty = document.createElement("p");
      empty.className = "sub";
      empty.textContent = "No plan distribution history for this period.";
      svgWrap.append(empty);
    } else {
      const W = 640;
      const H = 220;
      const pad = { top: 16, right: 20, bottom: 32, left: 42 };
      const plotW = W - pad.left - pad.right;
      const plotH = H - pad.top - pad.bottom;
      const totals = labels.map((_, idx) =>
        series.reduce((sum, s) => sum + (Number(s.values[idx]) || 0), 0),
      );
      const maxTotal = Math.max(1, ...totals);
      const ticks = 4;

      const svg = svgEl("svg", {
        viewBox: `0 0 ${W} ${H}`,
        class: "admin-chart-svg",
        role: "img",
        "aria-label": `${title} stacked bar chart`,
      });

      for (let i = 0; i <= ticks; i++) {
        const y = pad.top + (plotH * (ticks - i)) / ticks;
        const val = Math.round((maxTotal * i) / ticks);
        svg.append(
          svgEl("line", {
            x1: pad.left,
            y1: y,
            x2: W - pad.right,
            y2: y,
            class: "admin-chart-gridline",
          }),
        );
        const lbl = svgEl("text", {
          x: pad.left - 8,
          y: y + 4,
          "text-anchor": "end",
          class: "admin-chart-axis-text",
        });
        lbl.textContent = String(val);
        svg.append(lbl);
      }

      const slotW = plotW / labels.length;
      const barW = Math.max(4, Math.min(44, slotW * 0.72));
      const labelStep = Math.max(1, Math.ceil(labels.length / 6));

      for (let i = 0; i < labels.length; i++) {
        const x = pad.left + slotW * i + (slotW - barW) / 2;
        let runningY = pad.top + plotH;
        for (const s of series) {
          const val = Math.max(0, Number(s.values[i]) || 0);
          if (val === 0) continue;
          const h = (val / maxTotal) * plotH;
          runningY -= h;
          const rect = svgEl("rect", {
            x: x.toFixed(1),
            y: runningY.toFixed(1),
            width: barW.toFixed(1),
            height: Math.max(1, h).toFixed(1),
            class: "admin-chart-bar " + s.className,
            rx: 2,
          });
          const tip = svgEl("title");
          tip.textContent = `${labels[i]} · ${s.label}: ${val}`;
          rect.append(tip);
          svg.append(rect);
        }
        if (i % labelStep === 0 || i === labels.length - 1) {
          const xLbl = svgEl("text", {
            x: (x + barW / 2).toFixed(1),
            y: H - 8,
            "text-anchor": "middle",
            class: "admin-chart-axis-text",
          });
          xLbl.textContent = String(labels[i]).slice(5) || String(labels[i]);
          svg.append(xLbl);
        }
      }

      svgWrap.append(svg);
    }

    const tableWrap = buildChartTable(tableHeaders, tableRows);
    toggleBtn.onclick = () => {
      const showTable = tableWrap.hidden;
      tableWrap.hidden = !showTable;
      svgWrap.hidden = showTable;
      toggleBtn.setAttribute("aria-pressed", String(showTable));
      toggleBtn.textContent = showTable ? "View as chart" : "View as table";
    };

    card.append(head, legend, svgWrap, tableWrap);
    return card;
  }

  function formatShortDateTime(value) {
    if (!value) return "—";
    const dt = new Date(value);
    if (!Number.isFinite(dt.getTime())) return String(value);
    return dt.toLocaleString(undefined, {
      year: "numeric",
      month: "short",
      day: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    });
  }

  function normalizeAttentionBucket(raw) {
    if (Array.isArray(raw)) return { count: raw.length, items: raw.slice(0, 5) };
    if (raw && typeof raw === "object") {
      const items = Array.isArray(raw.items) ? raw.items.slice(0, 5) : [];
      const count = Number(raw.count ?? raw.total ?? items.length) || 0;
      return { count, items };
    }
    const count = Number(raw) || 0;
    return { count, items: [] };
  }

  function renderNeedsAttention(container, raw) {
    const panel = document.createElement("section");
    panel.className = "panel admin-attention-panel";
    panel.setAttribute("aria-label", "Needs attention");

    const head = document.createElement("div");
    head.className = "row admin-attention-head";
    const titleWrap = document.createElement("div");
    const h2 = document.createElement("h2");
    h2.textContent = "Needs attention";
    const sub = document.createElement("p");
    sub.className = "sub";
    sub.textContent = "Operational items awaiting follow-up.";
    titleWrap.append(h2, sub);
    head.append(titleWrap);

    const data = raw && typeof raw === "object" ? raw : {};
    const tickets = normalizeAttentionBucket(
      data.tickets_waiting_24h ?? data.tickets_waiting_over_24h ?? data.overdue_tickets,
    );
    const grants = normalizeAttentionBucket(
      data.expiring_grants_7d ??
        data.complimentary_grants_expiring_7d ??
        data.grants_expiring_7d,
    );
    const suspended = normalizeAttentionBucket(
      data.suspended_accounts ?? data.suspended_users,
    );
    const inquiries = normalizeAttentionBucket(
      data.unassigned_inquiries ?? data.unassigned_team_inquiries,
    );

    const totalAttention =
      tickets.count + grants.count + suspended.count + inquiries.count;

    const summaryPill = document.createElement("span");
    summaryPill.className =
      "badge " + (totalAttention > 0 ? "admin-warning-pill" : "ready");
    summaryPill.textContent =
      totalAttention > 0 ? `${totalAttention} pending` : "All clear";
    head.append(summaryPill);
    panel.append(head);

    if (
      !raw ||
      (totalAttention === 0 &&
        !tickets.items.length &&
        !grants.items.length &&
        !inquiries.items.length)
    ) {
      const empty = document.createElement("p");
      empty.className = "admin-attention-empty";
      empty.textContent =
        "All clear — nothing requires immediate attention right now.";
      panel.append(empty);
      container.append(panel);
      return;
    }

    const allowed =
      typeof visibleAdminSections === "function"
        ? visibleAdminSections()
        : adminSections;

    function buildCard({ title, count, targetSection, items, describeItem, actionLabel }) {
      const card = document.createElement("div");
      card.className =
        "admin-attention-card" + (count > 0 ? " is-active" : "");

      const cardHead = document.createElement("div");
      cardHead.className = "admin-attention-card-head";
      const h3 = document.createElement("h3");
      h3.textContent = title;
      const pill = document.createElement("span");
      pill.className = "badge admin-attention-count " + (count > 0 ? "admin-warning-pill" : "");
      pill.textContent = Number(count || 0).toLocaleString();
      cardHead.append(h3, pill);
      card.append(cardHead);

      if (items && items.length) {
        const ul = document.createElement("ul");
        ul.className = "admin-attention-list";
        for (const item of items.slice(0, 5)) {
          const li = document.createElement("li");
          li.className = "admin-attention-item";
          const primary = document.createElement("span");
          const meta = document.createElement("small");
          const described = describeItem(item);
          primary.textContent = described.primary;
          meta.textContent = described.meta || "";
          li.append(primary);
          if (described.meta) li.append(meta);
          ul.append(li);
        }
        card.append(ul);
      }

      if (allowed.includes(targetSection)) {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "plain admin-attention-link";
        btn.textContent = actionLabel;
        btn.onclick = () => open(targetSection);
        card.append(btn);
      }

      return card;
    }

    const grid = document.createElement("div");
    grid.className = "admin-attention-grid";
    grid.append(
      buildCard({
        title: "Tickets waiting >24h",
        count: tickets.count,
        targetSection: "Support Tickets",
        items: tickets.items,
        actionLabel: "Open Support Tickets →",
        describeItem: (it) => ({
          primary: it.subject || it.title || it.id || "Support ticket",
          meta:
            it.age ||
            (it.created_at ? formatSlaAge(it.created_at) : "") ||
            it.user_email ||
            "",
        }),
      }),
      buildCard({
        title: "Complimentary grants expiring in 7 days",
        count: grants.count,
        targetSection: "Plans & Subscriptions",
        items: grants.items,
        actionLabel: "Open Plans & Subscriptions →",
        describeItem: (it) => ({
          primary: it.name || it.email || it.user_email || it.id || "Grant",
          meta: [
            it.plan,
            it.expires_at
              ? `Expires ${new Date(it.expires_at).toISOString().slice(0, 10)}`
              : "",
          ]
            .filter(Boolean)
            .join(" · "),
        }),
      }),
      buildCard({
        title: "Suspended accounts",
        count: suspended.count,
        targetSection: "Users",
        items: [],
        actionLabel: "Open Users →",
        describeItem: () => ({ primary: "" }),
      }),
      buildCard({
        title: "Unassigned team inquiries",
        count: inquiries.count,
        targetSection: "Team Plan Inquiries",
        items: inquiries.items,
        actionLabel: "Open Team Plan Inquiries →",
        describeItem: (it) => ({
          primary:
            it.organization || it.company || it.name || it.email || it.id || "Inquiry",
          meta:
            it.created_at
              ? new Date(it.created_at).toISOString().slice(0, 10)
              : it.status || "",
        }),
      }),
    );

    panel.append(grid);
    container.append(panel);
  }

  function renderBusinessOverview() {
    const box = $("businessMetrics");
    const accounts = $("newAccounts");
    const activity = $("recentActions");
    const range = $("rangeDays");
    const start = $("rangeStart"),
      end = $("rangeEnd");

    function drawKpis(data, isFallback = false) {
      if (!box.isConnected) return;
      box.replaceChildren();

      if (isFallback) {
        const notice = document.createElement("p");
        notice.className = "admin-state";
        notice.textContent = "Showing summary metrics (extended KPI endpoint unavailable).";
        box.append(notice);
      }

      const k = data.kpis || data;
      const registered = extractKpi(k.registered_users ?? k.users, 0);
      const newReg = extractKpi(k.new_registrations ?? k.new_users, 0);
      const dau = extractKpi(k.dau ?? k.active_users?.dau ?? k.active, 0);
      const wau = extractKpi(k.wau ?? k.active_users?.wau, null);
      const mau = extractKpi(k.mau ?? k.active_users?.mau, null);
      const activation = extractKpi(k.activation_rate, null);
      const docs = extractKpi(k.documents_uploaded ?? k.docs_uploaded ?? k.documents, 0);
      const questions = extractKpi(k.questions_asked ?? k.questions, 0);
      const openTickets = extractKpi(k.open_tickets, 0);
      const oldestAgeRaw =
        k.oldest_open_ticket_age_hours ??
        k.oldest_ticket_age_hours ??
        k.oldest_open_ticket_hours ??
        k.oldest_open_ticket_age ??
        null;
      const firstRespRaw =
        k.ticket_first_response_minutes ??
        k.avg_first_response_minutes ??
        k.first_response_time_minutes ??
        k.ticket_first_response_hours ??
        k.first_response_hours ??
        null;
      const firstRespUnit =
        k.ticket_first_response_minutes !== undefined ||
        k.avg_first_response_minutes !== undefined ||
        k.first_response_time_minutes !== undefined
          ? "m"
          : "h";

      const billingEnabled =
        data.billing_enabled !== false &&
        k.billing_enabled !== false &&
        k.free_to_paid_conversions?.billing_enabled !== false &&
        k.conversions?.billing_enabled !== false;

      const convRaw =
        k.free_to_paid_conversions ??
        k.conversions ??
        null;
      const convMetric = convRaw ? extractKpi(convRaw.paid ?? convRaw, 0) : null;

      const grid = document.createElement("div");
      grid.className = "admin-kpi-grid";

      grid.append(
        createKpiCard("Registered users", Number(registered.value || 0).toLocaleString(), registered.delta),
        createKpiCard("New registrations", Number(newReg.value || 0).toLocaleString(), newReg.delta),
        createKpiCard(
          "DAU / WAU / MAU",
          `${Number(dau.value || 0).toLocaleString()} / ${wau.value === null ? "—" : Number(wau.value).toLocaleString()} / ${mau.value === null ? "—" : Number(mau.value).toLocaleString()}`,
          dau.delta,
          "Daily / Weekly / Monthly active",
        ),
        createKpiCard(
          "Activation rate",
          activation.value === null ? "—" : `${Math.round(Number(activation.value) * 10) / 10}%`,
          activation.delta,
        ),
        createKpiCard("Docs uploaded", Number(docs.value || 0).toLocaleString(), docs.delta),
        createKpiCard("Questions asked", Number(questions.value || 0).toLocaleString(), questions.delta),
      );

      if (!billingEnabled || (convRaw === null && !isFallback)) {
        const notice = document.createElement("span");
        notice.className = "badge admin-proposal-badge";
        notice.textContent = "Billing not enabled";
        grid.append(
          createKpiCard("Free-to-paid", "—", null, "", notice),
        );
      } else {
        grid.append(
          createKpiCard(
            "Free-to-paid conversions",
            convMetric ? Number(convMetric.value || 0).toLocaleString() : "—",
            convMetric ? convMetric.delta : null,
          ),
        );
      }

      const oldestText =
        typeof oldestAgeRaw === "string"
          ? oldestAgeRaw
          : formatDurationLabel(oldestAgeRaw, "h");
      grid.append(
        createKpiCard(
          "Open tickets",
          Number(openTickets.value || 0).toLocaleString(),
          openTickets.delta,
          `Oldest age: ${oldestText}`,
        ),
      );

      const inqMap = k.inquiries_by_status || data.inquiries_by_status || {};
      const inqEntries = Object.entries(inqMap);
      const inqTotal = inqEntries.length
        ? inqEntries.reduce((s, [, v]) => s + (Number(v) || 0), 0)
        : Number(k.open_inquiries ?? data.open_inquiries ?? 0);
      const pillRow = document.createElement("div");
      pillRow.className = "admin-kpi-pills";
      if (inqEntries.length) {
        for (const [st, count] of inqEntries.slice(0, 4)) {
          const pill = document.createElement("span");
          pill.className = "badge";
          pill.textContent = `${st}: ${Number(count || 0)}`;
          pillRow.append(pill);
        }
      } else {
        const pill = document.createElement("span");
        pill.className = "badge";
        pill.textContent = `Open: ${inqTotal}`;
        pillRow.append(pill);
      }
      grid.append(createKpiCard("Inquiries by status", inqTotal.toLocaleString(), undefined, "", pillRow));

      grid.append(
        createKpiCard(
          "Ticket first-response",
          typeof firstRespRaw === "string"
            ? firstRespRaw
            : formatDurationLabel(firstRespRaw, firstRespUnit),
          k.ticket_first_response_change_pct ?? k.first_response_delta_pct ?? null,
          "Median / avg first reply",
        ),
      );

      box.append(grid);

      renderNeedsAttention(box, k.needs_attention ?? data.needs_attention);

      // Chart 1: Registrations & Active Users (Line chart)
      const regSeries =
        data.series?.registrations_and_active ||
        data.charts?.registrations_and_active ||
        data.growth ||
        [];
      const lineLabels = regSeries.map((r) => r.date || r.label || "");
      const lineRegs = regSeries.map((r) => Number(r.registrations ?? r.count ?? r.new_users ?? 0));
      const lineActive = regSeries.map((r) => Number(r.active_users ?? r.active ?? r.dau ?? 0));

      // Chart 2: Plan Distribution over time (Stacked bar chart)
      const planSeries =
        data.series?.plan_distribution ||
        data.charts?.plan_distribution ||
        (data.free !== undefined || data.pro !== undefined || data.business !== undefined
          ? [
              {
                date: "Current",
                free: Number(data.free || 0),
                pro: Number(data.pro || 0),
                business: Number(data.business || 0),
              },
            ]
          : []);
      const barLabels = planSeries.map((r) => r.date || r.label || "");
      const barFree = planSeries.map((r) => Number(r.free ?? r.Free ?? 0));
      const barPro = planSeries.map((r) => Number(r.pro ?? r.Pro ?? 0));
      const barBiz = planSeries.map((r) => Number(r.business ?? r.Business ?? 0));

      const chartsGrid = document.createElement("div");
      chartsGrid.className = "business-grid admin-charts-grid";
      chartsGrid.append(
        buildLineChartCard({
          title: "Registrations & Active Users",
          labels: lineLabels,
          series: [
            { label: "Registrations", values: lineRegs, className: "is-series-a" },
            { label: "Active users", values: lineActive, className: "is-series-b" },
          ],
          tableHeaders: ["Date", "Registrations", "Active users"],
          tableRows: lineLabels.map((d, i) => [d, lineRegs[i], lineActive[i]]),
          csvFilename: "documind-registrations-active.csv",
        }),
        buildStackedBarChartCard({
          title: "Plan Distribution over time",
          labels: barLabels,
          series: [
            { label: "Free", values: barFree, className: "is-plan-free" },
            { label: "Pro", values: barPro, className: "is-plan-pro" },
            { label: "Business", values: barBiz, className: "is-plan-business" },
          ],
          tableHeaders: ["Date", "Free", "Pro", "Business", "Total"],
          tableRows: barLabels.map((d, i) => [
            d,
            barFree[i],
            barPro[i],
            barBiz[i],
            barFree[i] + barPro[i] + barBiz[i],
          ]),
          csvFilename: "documind-plan-distribution.csv",
        }),
      );
      box.append(chartsGrid);

      accounts.replaceChildren();
      for (const item of data.recent || []) {
        const p = document.createElement("p");
        p.textContent =
          (item.name || "Member") +
          " · " +
          new Date(item.created_at).toISOString().slice(0, 10);
        accounts.append(p);
      }
      if (!accounts.childElementCount) {
        accounts.textContent = "No new accounts in this period.";
      }
    }

    async function loadRange(params) {
      renderKpiSkeletons(box);
      const qs = new URLSearchParams(params);
      try {
        const kpiData = await adminApi("admin/dashboard/kpis?" + qs);
        if (!box.isConnected) return;
        drawKpis(kpiData, false);
      } catch (err) {
        if (!box.isConnected) return;
        if (err?.status === 404) {
          try {
            const ovData = await adminApi("admin/overview?" + qs);
            if (!box.isConnected) return;
            drawKpis(ovData, true);
          } catch (ovErr) {
            setError(box, ovErr?.message || "Could not load dashboard metrics.", () =>
              loadRange(params),
            );
          }
          return;
        }
        setError(box, err?.message || "Could not load dashboard KPIs.", () =>
          loadRange(params),
        );
      }
    }

    range.onchange = () => {
      for (const input of [start, end]) {
        input.disabled = input.parentElement.hidden = range.value !== "custom";
      }
    };
    form("businessRange", async () => {
      if (range.value === "custom") {
        if (!start.value || !end.value) {
          return notify("Choose both a start date and an end date.");
        }
        if (end.value < start.value) {
          return notify("Choose an end date on or after the start.");
        }
        const daySpan =
          Math.floor((Date.parse(end.value) - Date.parse(start.value)) / 86400000) + 1;
        if (daySpan > 366) {
          return notify("Custom date range cannot exceed 366 days.");
        }
      }
      const params =
        range.value === "custom"
          ? { start: start.value, end: end.value }
          : { days: range.value };
      await loadRange(params);
    });

    run(() => loadRange({ days: range.value || "30" }));
    run(async () => {
      try {
        const { items } = await adminApi("admin/audit?offset=0");
        if (!activity.isConnected) return;
        activity.replaceChildren();
        for (const entry of items.slice(0, 4)) {
          const p = document.createElement("p");
          p.textContent =
            entry.action.replaceAll(".", " ") +
            " · " +
            new Date(entry.created_at).toISOString().slice(0, 10);
          activity.append(p);
        }
        if (!items.length) activity.textContent = "No activity yet.";
      } catch {
        activity.textContent = "Could not load recent activity.";
      }
    });
  }

  async function open(section = "Dashboard") {
    const allowed = typeof visibleAdminSections === "function"
      ? visibleAdminSections()
      : adminSections;
    if (me?.role !== "admin" || !allowed.includes(section)) return;
    if (activeDrawerCleanup) {
      activeDrawerCleanup();
      activeDrawerCleanup = null;
    }
    const view = ++viewVersion;
    const data = {};
    if (view !== viewVersion || me?.role !== "admin") return;
    if (!adminMode) renderNavigation(true);
    startPolling();

    const openCount = Number(data.open_inquiries || 0);
    let maskEmails = sessionStorage.getItem("dm_admin_mask") === "1";
    let latestAudit = [];
    let latestAnalytics = null;
    const onAuditRows = (rows) => {
      latestAudit = rows;
    };

    const hideMaskToggle = [
      "Dashboard",
      "Announcements",
      "Plans & Subscriptions",
      "Admin security",
    ].includes(section);

    show(
      section,
      `<div class="admin-shell">
        <div id="adminBreadcrumbs"></div>
        <div class="row admin-header-row">
          <div><span class="eyebrow">Admin Panel</span><h1>${esc(section)}</h1></div>
          <label ${hideMaskToggle ? "hidden" : ""}><input type="checkbox" id="maskEmailsToggle" class="w-auto" ${maskEmails ? "checked" : ""}> Mask email fields</label>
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
          <div id="userFilterChips" class="admin-filter-chips" role="group" aria-label="Saved user filter presets"></div>
          <div id="userBulkBar" class="admin-bulk-bar" hidden role="region" aria-label="Bulk user actions"></div>
          <div id="users" class="admin-table-wrap" aria-live="polite"></div></section>
        <section id="adminInquiries"><h2>Team Plan Inquiries <span class="badge" id="openInquiryCount">${openCount} open</span></h2>
          <form id="inquirySearch" class="actions">
            <label>Search inquiries<input type="search" id="inquiryQuery" maxlength="320"></label>
            <label for="inquiryFilter">Show</label>
            <select id="inquiryFilter">
              <option value="open" selected>Open</option>
              <option value="handled">Handled</option>
              <option value="all">All</option>
              ${Object.entries(inquiryWorkflowLabels).map(([v, l]) => `<option value="${v}">${l}</option>`).join("")}
            </select>
            <button type="submit">Search</button>
          </form>
          <div id="inquiries" aria-live="polite"></div></section>
        <section id="adminAudit"><div class="row"><h2>Admin audit log</h2>${canExportAudit() ? '<button id="exportAuditCsv">Export Audit CSV ↓</button>' : ""}</div><form class="actions" id="auditSearch">
          <label>Search activity<input id="auditQ" type="search" maxlength="200" placeholder="Action, email or ID"></label>
          <label>From (UTC)<input type="date" id="auditFrom"></label>
          <label>Through (UTC)<input type="date" id="auditTo"></label>
          <button type="submit">Filter activity</button>
          </form><div id="auditLog" aria-live="polite"></div></section>
        <section id="adminAnalytics">
          <div class="row"><h2>Membership trends</h2>${canManagePlans() ? '<button id="exportAnalyticsCsv">Export Analytics CSV ↓</button>' : ""}</div>
          <div id="analyticsBody" aria-live="polite"></div>
        </section>
        <section id="adminTickets">
          <h2>Support Tickets</h2>
          <form id="ticketSearch" class="actions panel">
            <label>Search tickets<input name="q" type="search" placeholder="Subject, email or ticket ID" maxlength="200"></label>
            <label>Status<select name="status" id="ticketStatusFilter"><option value="all">All statuses</option>${supportOptions(supportStatuses)}</select></label>
            <label>Priority<select name="priority" id="ticketPriorityFilter"><option value="all">All priorities</option>${supportOptions(supportPriorities)}</select></label>
            <button type="submit">Search tickets</button>
          </form>
          <div id="cannedResponsesBar" class="admin-canned-bar" ${canManageTickets() ? "" : "hidden"}></div>
          <div id="ticketsList" aria-live="polite"></div>
        </section>
        <section id="adminPlatform">
          <form class="panel" id="newsEditor" ${canManageAnnouncements() ? "" : "hidden"}></form>
          <h2>Announcement history</h2>
          <div id="newsList" aria-live="polite"></div>
          <details class="panel" id="platformSettingsPanel" ${canManageAnnouncements() ? "" : "hidden"}>
            <summary>Site-wide banner</summary>
            <div id="platformSettingsBody" aria-live="polite"></div>
          </details>
        </section>
        <section id="adminPlans">
          <div class="panel" id="adminMatrixCard">
            <div class="row">
              <h2 id="adminPlansHeading">Published Plans</h2>
              <span class="badge admin-published-badge" id="adminPlansBadge">Enforced</span>
            </div>
            <div id="subscriptionMatrixBody" aria-live="polite"></div>
          </div>
          <div class="panel" id="adminSubscriptionsOverviewCard" hidden>
            <div class="row">
              <h2>Subscriptions Overview</h2>
            </div>
            <div id="subscriptionsOverviewBody" aria-live="polite"></div>
          </div>
        </section>
        <section id="adminTeam">
          <p class="sub">Manage administrator roles for your team. Only owners can assign or change roles.</p>
          <div id="adminTeamList" class="admin-table-wrap" aria-live="polite"></div>
          <div class="panel admin-sessions-panel" id="adminTeamSessionsCard" hidden>
            <div class="row">
              <div>
                <h2>Active admin sessions</h2>
                <p class="sub">Review active administrator sign-ins and revoke access when needed.</p>
              </div>
              <button type="button" id="refreshAdminSessions">Refresh</button>
            </div>
            <div id="adminTeamSessionsList" class="admin-table-wrap" aria-live="polite"></div>
          </div>
        </section>
        <section id="adminSecurity">
          <div id="adminMfaBody" aria-live="polite"></div>
        </section>
      </div>`,
    );

    const crumbHost = $("adminBreadcrumbs");
    if (crumbHost) crumbHost.append(renderBreadcrumbs(section));

    for (const [id, title] of Object.entries({
      adminOverview: "Dashboard",
      adminUsers: "Users",
      adminAudit: "Activity History",
      adminInquiries: "Team Plan Inquiries",
      adminAnalytics: "Plans & Subscriptions",
      adminPlans: "Plans & Subscriptions",
      adminTickets: "Support Tickets",
      adminPlatform: "Announcements",
      adminTeam: "Team & roles",
      adminSecurity: "Admin security",
    })) {
      $(id).hidden = title !== section;
    }

    click("manageUsers", () => open("Users"));
    click("manageRequests", () => open("Team Plan Inquiries"));
    click("manageTickets", () => open("Support Tickets"));
    click("reviewHistory", () => open("Activity History"));
    if ($("refreshAdminSessions")) {
      click("refreshAdminSessions", () => loadTeamSessions(maskEmails));
    }

    if (section === "Dashboard") renderBusinessOverview();

    if (section === "Users") {
      selectedUserIds.clear();
      renderUserFilterChips(() =>
        listUsers(0, $("userQuery").value.trim(), maskEmails, onAuditRows),
      );
      renderUserBulkBar(maskEmails, () =>
        listUsers(0, $("userQuery").value.trim(), maskEmails, onAuditRows),
      );
    }

    const refresh = () => {
      if (section === "Users")
        return listUsers(0, $("userQuery").value.trim(), maskEmails, onAuditRows);
      if (section === "Team Plan Inquiries")
        return listInquiries(0, $("inquiryFilter").value, maskEmails);
      if (section === "Activity History")
        return listAudit(0, maskEmails, onAuditRows);
      if (section === "Plans & Subscriptions")
        return Promise.all([
          loadAdminAnalytics((res) => {
            latestAnalytics = res;
          }),
          loadSubscriptionMatrix(maskEmails),
        ]);
      if (section === "Support Tickets")
        return loadAdminTickets(maskEmails, 0);
      if (section === "Announcements") {
        if (canManageAnnouncements()) editNews();
        return Promise.all([
          listNews(),
          canManageAnnouncements() ? loadPlatformSettings() : Promise.resolve(),
        ]);
      }
      if (section === "Team & roles") {
        return Promise.all([
          loadTeam(maskEmails),
          isOwner() ? loadTeamSessions(maskEmails) : Promise.resolve(),
        ]);
      }
      if (section === "Admin security") return loadMfaSettings();
    };

    form("auditSearch", async () => {
      if (
        $("auditFrom").value &&
        $("auditTo").value &&
        $("auditFrom").value > $("auditTo").value
      ) {
        return notify("Choose an end date on or after the start date.");
      }
      await listAudit(0, maskEmails, onAuditRows);
    });

    if ($("exportAuditCsv")) {
      click("exportAuditCsv", () =>
        downloadCsv(
          "documind-admin-audit.csv",
          ["Date", "Action", "Administrator", "Target", "Result"],
          latestAudit.map((e) => [
            e.created_at,
            e.action,
            maskEmail(e.actor_email, maskEmails),
            e.details?.target_email
              ? maskEmail(e.details.target_email, maskEmails)
              : e.target || "—",
            e.result || "Completed",
          ]),
        ),
      );
    }

    if ($("exportAnalyticsCsv")) {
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
    }

    $("maskEmailsToggle").onchange = (e) => {
      maskEmails = e.target.checked;
      sessionStorage.setItem("dm_admin_mask", maskEmails ? "1" : "0");
      run(refresh);
    };
    form("userSearch", refresh);
    form("inquirySearch", refresh);
    $("inquiryFilter").onchange = () => run(refresh);
    form("ticketSearch", refresh);
    $("ticketPriorityFilter").onchange = $("ticketStatusFilter").onchange = () =>
      run(refresh);
    await refresh();
  }

  function loadSavedUserPresets() {
    try {
      const raw = localStorage.getItem(USER_FILTER_PRESETS_KEY);
      const parsed = raw ? JSON.parse(raw) : [];
      return Array.isArray(parsed)
        ? parsed.filter((p) => p && typeof p.id === "string" && typeof p.label === "string" && p.filters && typeof p.filters === "object")
        : [];
    } catch {
      return [];
    }
  }

  function saveUserPresets(presets) {
    try {
      localStorage.setItem(USER_FILTER_PRESETS_KEY, JSON.stringify(presets.slice(0, 20)));
    } catch {
      // Ignore storage quota errors
    }
  }

  function readUserSearchFilters() {
    const f = $("userSearch");
    if (!f) return {};
    const out = {};
    const q = $("userQuery")?.value?.trim() || "";
    if (q) out.q = q;
    for (const [k, v] of new FormData(f)) {
      if (v) out[k] = String(v);
    }
    return out;
  }

  function applyUserSearchFilters(filters = {}) {
    const f = $("userSearch");
    if (!f) return;
    if ($("userQuery")) $("userQuery").value = filters.q || "";
    for (const name of ["plan", "status", "verified", "sort", "registered_from", "registered_to"]) {
      if (f.elements[name]) {
        f.elements[name].value = filters[name] || (name === "sort" ? "newest" : "");
      }
    }
  }

  function filtersMatch(a, b) {
    const norm = (obj) => {
      const out = {};
      for (const [k, v] of Object.entries(obj || {})) {
        if (!v) continue;
        if (k === "sort" && v === "newest") continue;
        out[k] = String(v);
      }
      return out;
    };
    const na = norm(a);
    const nb = norm(b);
    const keysA = Object.keys(na);
    const keysB = Object.keys(nb);
    if (keysA.length !== keysB.length) return false;
    return keysA.every((k) => na[k] === nb[k]);
  }

  function renderUserFilterChips(onApply) {
    const host = $("userFilterChips");
    if (!host) return;
    host.replaceChildren();
    const current = readUserSearchFilters();

    const addChip = (preset, isCustom = false) => {
      const wrap = document.createElement("span");
      wrap.className = "admin-chip-wrap";
      const btn = document.createElement("button");
      btn.type = "button";
      const active = filtersMatch(current, preset.filters);
      btn.className = "admin-filter-chip" + (active ? " is-active" : "");
      btn.setAttribute("aria-pressed", String(active));
      btn.textContent = preset.label;
      btn.onclick = () => {
        applyUserSearchFilters(preset.filters);
        renderUserFilterChips(onApply);
        run(onApply);
      };
      wrap.append(btn);
      if (isCustom) {
        const rm = document.createElement("button");
        rm.type = "button";
        rm.className = "admin-chip-remove";
        rm.setAttribute("aria-label", `Remove saved filter ${preset.label}`);
        rm.textContent = "×";
        rm.onclick = () => {
          const next = loadSavedUserPresets().filter((p) => p.id !== preset.id);
          saveUserPresets(next);
          renderUserFilterChips(onApply);
        };
        wrap.append(rm);
      }
      host.append(wrap);
    };

    for (const p of BUILTIN_USER_FILTERS) addChip(p, false);
    for (const p of loadSavedUserPresets()) addChip(p, true);

    const saveBtn = document.createElement("button");
    saveBtn.type = "button";
    saveBtn.className = "plain admin-chip-save";
    saveBtn.textContent = "+ Save filter";
    saveBtn.onclick = () => {
      const cur = readUserSearchFilters();
      const label = prompt("Name for this filter preset:", "");
      if (!label || !label.trim()) return;
      const presets = loadSavedUserPresets();
      presets.push({
        id: "preset-" + Date.now().toString(36),
        label: label.trim().slice(0, 32),
        filters: cur,
      });
      saveUserPresets(presets);
      renderUserFilterChips(onApply);
      notify("Filter preset saved.");
    };
    host.append(saveBtn);
  }

  function renderUserBulkBar(mask, onDone) {
    const bar = $("userBulkBar");
    if (!bar) return;
    const count = selectedUserIds.size;
    bar.hidden = count === 0;
    bar.replaceChildren();
    if (count === 0) return;

    const label = document.createElement("span");
    label.className = "admin-bulk-count";
    label.textContent = `${count} selected`;

    const selPageBtn = document.createElement("button");
    selPageBtn.type = "button";
    selPageBtn.className = "plain";
    selPageBtn.textContent = "Select page";
    selPageBtn.onclick = () => {
      for (const u of lastUsersPageItems) {
        if (u && u.id) selectedUserIds.add(u.id);
      }
      document.querySelectorAll(".admin-user-check").forEach((cb) => {
        if (selectedUserIds.has(cb.dataset.uid)) cb.checked = true;
      });
      renderUserBulkBar(mask, onDone);
    };

    const clearBtn = document.createElement("button");
    clearBtn.type = "button";
    clearBtn.className = "plain";
    clearBtn.textContent = "Clear";
    clearBtn.onclick = () => {
      selectedUserIds.clear();
      document.querySelectorAll(".admin-user-check").forEach((cb) => {
        cb.checked = false;
      });
      renderUserBulkBar(mask, onDone);
    };

    const exportBtn = document.createElement("button");
    exportBtn.type = "button";
    exportBtn.textContent = "Export CSV (safe)";
    exportBtn.onclick = () =>
      run(async () => {
        const ids = Array.from(selectedUserIds);
        const res = await adminApi("admin/users/bulk/export", "POST", {
          user_ids: ids,
          mask_emails: Boolean(mask),
        });
        if (typeof res === "string") {
          const a = document.createElement("a");
          a.href = URL.createObjectURL(
            new Blob(["\ufeff" + res], { type: "text/csv;charset=utf-8" }),
          );
          a.download = "documind-users-selected.csv";
          a.click();
          setTimeout(() => URL.revokeObjectURL(a.href), 1000);
          notify(`Exported ${ids.length} user(s).`);
          return;
        }
        if (res && typeof res.csv === "string") {
          const a = document.createElement("a");
          a.href = URL.createObjectURL(
            new Blob(["\ufeff" + res.csv], { type: "text/csv;charset=utf-8" }),
          );
          a.download = "documind-users-selected.csv";
          a.click();
          setTimeout(() => URL.revokeObjectURL(a.href), 1000);
          notify(`Exported ${ids.length} user(s).`);
          return;
        }
        const rows = res?.items || res?.users || res?.rows || [];
        if (Array.isArray(rows) && rows.length) {
          downloadCsv(
            "documind-users-selected.csv",
            ["ID", "Name", "Email", "Plan", "Status", "Verified", "Created At", "Last Active"],
            rows.map((u) => [
              u.id || "",
              u.name || "",
              maskEmail(u.email, mask),
              u.plan || "",
              u.status || (u.suspended ? "suspended" : "active"),
              u.verified ? "Yes" : "No",
              u.created_at || "",
              u.last_active_at || "",
            ]),
          );
          notify(`Exported ${rows.length} user(s).`);
        } else {
          notify("No rows returned for CSV export.");
        }
      }, exportBtn);

    const actions = document.createElement("div");
    actions.className = "actions";
    actions.append(selPageBtn, clearBtn, exportBtn);

    if (canEditUsers()) {
      const bulkTempBtn = document.createElement("button");
      bulkTempBtn.type = "button";
      bulkTempBtn.className = "primary";
      bulkTempBtn.textContent = "Bulk Temp Pro";
      bulkTempBtn.onclick = () =>
        run(async () => {
          const ids = Array.from(selectedUserIds);
          const daysInput = prompt(
            `Grant temporary Pro duration in days (1–365) to ${ids.length} selected user(s):`,
            "7",
          );
          if (daysInput === null) return;
          const days = Number(daysInput.trim());
          if (!Number.isInteger(days) || days < 1 || days > 365) {
            notify("Enter a whole number of days between 1 and 365.");
            return;
          }
          const reason = prompt("Reason (required, saved to audit log):", "Pilot trial extension");
          if (reason === null) return;
          const cleanReason = reason.trim().slice(0, 240);
          if (!cleanReason) {
            notify("A reason is required for bulk temporary Pro grants.");
            return;
          }
          if (!confirm(`Grant ${days} day(s) of temporary Pro to ${ids.length} selected user(s)?`)) {
            return;
          }
          const payload = { user_ids: ids, days, reason: cleanReason };
          const res = await adminApi("admin/users/bulk/temp-pro", "POST", payload);
          const updated = res?.updated ?? res?.count ?? ids.length;
          const skipped = res?.skipped ? ` (${res.skipped} skipped)` : "";
          notify(`Granted ${days} day(s) of Temp Pro to ${updated} user(s)${skipped}.`);
          selectedUserIds.clear();
          renderUserBulkBar(mask, onDone);
          if (onDone) await onDone();
        }, bulkTempBtn);
      actions.append(bulkTempBtn);
    }

    bar.append(label, actions);
  }

  function closeUserDetailDrawer() {
    if (activeDrawerCleanup) {
      activeDrawerCleanup();
      activeDrawerCleanup = null;
    }
  }

  function getFocusableElements(container) {
    return Array.from(
      container.querySelectorAll(
        'a[href], button:not([disabled]), textarea:not([disabled]), input:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex="-1"])',
      ),
    ).filter((el) => !el.hidden && el.offsetParent !== null);
  }

  async function openUserDetailDrawer(userSummary, mask, onMutated, triggerEl = null) {
    closeUserDetailDrawer();
    const uid = userSummary.id;
    const prevFocus = triggerEl || document.activeElement;

    const backdrop = document.createElement("div");
    backdrop.className = "admin-drawer-backdrop";

    const drawer = document.createElement("aside");
    drawer.className = "admin-drawer";
    drawer.setAttribute("role", "dialog");
    drawer.setAttribute("aria-modal", "true");
    drawer.setAttribute("aria-labelledby", "userDrawerTitle");

    const header = document.createElement("div");
    header.className = "admin-drawer-header";
    const titleWrap = document.createElement("div");
    const eyebrow = document.createElement("span");
    eyebrow.className = "eyebrow";
    eyebrow.textContent = "User details";
    const title = document.createElement("h2");
    title.id = "userDrawerTitle";
    title.textContent = userSummary.name || maskEmail(userSummary.email, mask);
    titleWrap.append(eyebrow, title);

    const closeBtn = document.createElement("button");
    closeBtn.type = "button";
    closeBtn.className = "plain admin-drawer-close";
    closeBtn.setAttribute("aria-label", "Close user details drawer");
    closeBtn.textContent = "Close ×";
    header.append(titleWrap, closeBtn);

    const body = document.createElement("div");
    body.className = "admin-drawer-body";
    setLoading(body, "Loading user details…");

    drawer.append(header, body);
    document.body.append(backdrop, drawer);

    const onKeyDown = (e) => {
      if (e.key === "Escape") {
        e.preventDefault();
        closeUserDetailDrawer();
        return;
      }
      if (e.key === "Tab") {
        const focusables = getFocusableElements(drawer);
        if (!focusables.length) return;
        const first = focusables[0];
        const last = focusables[focusables.length - 1];
        if (e.shiftKey && document.activeElement === first) {
          e.preventDefault();
          last.focus();
        } else if (!e.shiftKey && document.activeElement === last) {
          e.preventDefault();
          first.focus();
        }
      }
    };

    const cleanup = () => {
      document.removeEventListener("keydown", onKeyDown);
      backdrop.remove();
      drawer.remove();
      if (prevFocus && typeof prevFocus.focus === "function" && prevFocus.isConnected) {
        prevFocus.focus();
      }
    };
    activeDrawerCleanup = cleanup;
    backdrop.onclick = closeUserDetailDrawer;
    closeBtn.onclick = closeUserDetailDrawer;
    document.addEventListener("keydown", onKeyDown);
    closeBtn.focus();

    const fmtDate = (v) => (v ? new Date(v).toLocaleString() : "—");
    const fmtDay = (v) => (v ? new Date(v).toLocaleDateString() : "—");

    function addSection(headingText) {
      const sec = document.createElement("section");
      sec.className = "admin-drawer-section";
      const h = document.createElement("h3");
      h.textContent = headingText;
      sec.append(h);
      body.append(sec);
      return sec;
    }

    function addKvRow(parent, k, v) {
      const row = document.createElement("div");
      row.className = "admin-drawer-kv";
      const dt = document.createElement("span");
      dt.className = "admin-drawer-k";
      dt.textContent = k;
      const dd = document.createElement("span");
      dd.className = "admin-drawer-v";
      dd.textContent = String(v ?? "—");
      row.append(dt, dd);
      parent.append(row);
      return dd;
    }

    async function loadDetail() {
      if (!drawer.isConnected) return;
      setLoading(body, "Loading user details…");
      try {
        const d = await adminApi("admin/users/" + encodeURIComponent(uid) + "/detail");
        if (!drawer.isConnected) return;
        const p = d.profile || d.user || d;
        const isSuspended = Boolean(p.suspended || p.status === "suspended");
        let shownEmail = maskEmail(p.email || userSummary.email, mask);
        body.replaceChildren();
        title.textContent = p.name || shownEmail;

        // Profile section
        const profSec = addSection("Profile");
        const emailRow = document.createElement("div");
        emailRow.className = "admin-drawer-kv";
        const emailK = document.createElement("span");
        emailK.className = "admin-drawer-k";
        emailK.textContent = "Email";
        const emailVWrap = document.createElement("span");
        emailVWrap.className = "admin-drawer-v admin-drawer-email-wrap";
        const emailVal = document.createElement("span");
        emailVal.textContent = shownEmail;
        const revealBtn = document.createElement("button");
        revealBtn.type = "button";
        revealBtn.className = "plain admin-reveal-btn";
        revealBtn.textContent = "Reveal email";
        revealBtn.onclick = () =>
          run(async () => {
            const res = await adminApi(
              "admin/users/" + encodeURIComponent(uid) + "/reveal-email",
              "POST",
            );
            const revealed = res?.email || p.email || userSummary.email || "";
            if (revealed) {
              emailVal.textContent = revealed;
              revealBtn.disabled = true;
              revealBtn.textContent = "Revealed";
              notify("Email revealed (logged to audit trail).");
            }
          }, revealBtn);
        emailVWrap.append(emailVal, revealBtn);
        emailRow.append(emailK, emailVWrap);
        profSec.append(emailRow);

        const idRow = document.createElement("div");
        idRow.className = "admin-drawer-kv";
        const idK = document.createElement("span");
        idK.className = "admin-drawer-k";
        idK.textContent = "User ID";
        const idV = document.createElement("span");
        idV.className = "admin-drawer-v admin-drawer-email-wrap";
        const idCode = document.createElement("code");
        idCode.textContent = uid;
        idV.append(idCode, makeCopyButton(uid, "user ID"));
        idRow.append(idK, idV);
        profSec.append(idRow);

        addKvRow(profSec, "Role", p.role || "user");
        addKvRow(profSec, "Status", isSuspended ? "Suspended" : "Active");
        addKvRow(profSec, "Email verified", p.verified ? "Yes" : "No");
        addKvRow(profSec, "Registered", fmtDate(p.created_at));
        addKvRow(profSec, "Last active", fmtDate(d.last_active_at ?? p.last_active_at));

        // Plan & grant history
        const planSec = addSection("Plan & grant history");
        addKvRow(planSec, "Current plan", p.plan || userSummary.plan || "Free");
        addKvRow(planSec, "Complimentary", p.complimentary ? "Yes" : "No");
        if (p.temp_pro_until) addKvRow(planSec, "Temp Pro until", fmtDay(p.temp_pro_until));
        addKvRow(
          planSec,
          "Access period end",
          !p.period_end
            ? "No expiry recorded"
            : String(p.period_end).startsWith("9999")
              ? "Until revoked"
              : fmtDay(p.period_end),
        );
        const grants = d.grant_history || d.plan_history || [];
        if (grants.length) {
          const gList = document.createElement("ul");
          gList.className = "admin-drawer-list";
          for (const g of grants) {
            const li = document.createElement("li");
            li.textContent =
              `${fmtDay(g.created_at || g.granted_at)} · ${g.plan || g.action || "Grant"}` +
              (g.expires_at ? ` (until ${fmtDay(g.expires_at)})` : "") +
              (g.reason ? ` — ${g.reason}` : "");
            gList.append(li);
          }
          planSec.append(gList);
        } else {
          const empty = document.createElement("p");
          empty.className = "sub";
          empty.textContent = "No grant history recorded.";
          planSec.append(empty);
        }

        // Usage & metadata
        const usage = d.usage || {};
        const usageSec = addSection("Usage & account metadata");
        addKvRow(usageSec, "Documents uploaded", Number(usage.documents ?? p.documents ?? 0));
        addKvRow(usageSec, "Questions asked", Number(usage.questions ?? p.questions ?? 0));
        addKvRow(
          usageSec,
          "Storage used",
          formatBytes(Number(usage.storage_bytes ?? p.storage_bytes ?? 0)),
        );
        addKvRow(
          usageSec,
          "Active sessions",
          Number(d.active_sessions_count ?? d.sessions_count ?? 0),
        );
        addKvRow(
          usageSec,
          "Workspaces",
          Number(d.workspaces_count ?? d.workspace_count ?? 0),
        );

        // Tickets / inquiries metadata (no content viewing)
        const supportSec = addSection("Tickets & inquiries (metadata)");
        const tickets = d.tickets || [];
        const inquiries = d.inquiries || [];
        addKvRow(supportSec, "Support tickets", d.tickets_count ?? tickets.length);
        addKvRow(supportSec, "Plan inquiries", d.inquiries_count ?? inquiries.length);
        if (tickets.length || inquiries.length) {
          const sList = document.createElement("ul");
          sList.className = "admin-drawer-list";
          for (const t of tickets.slice(0, 5)) {
            const li = document.createElement("li");
            li.textContent = `Ticket · ${t.status || "open"} · ${t.subject || t.id || "Untitled"} · ${fmtDay(t.created_at)}`;
            sList.append(li);
          }
          for (const inq of inquiries.slice(0, 5)) {
            const li = document.createElement("li");
            li.textContent = `Inquiry · ${inq.status || "open"} · ${inq.company || inq.team_size || inq.id || "Request"} · ${fmtDay(inq.created_at)}`;
            sList.append(li);
          }
          supportSec.append(sList);
        }

        // Confirmed role-gated actions (NO impersonation, NO content viewing)
        const editable =
          canEditUsers() &&
          p.role !== "admin" &&
          uid !== me.id &&
          (p.email || userSummary.email) !== me.email;
        if (editable) {
          const actSec = addSection("Account actions");
          const actRow = document.createElement("div");
          actRow.className = "actions";

          const suspBtn = document.createElement("button");
          suspBtn.type = "button";
          suspBtn.className = isSuspended ? "" : "danger";
          suspBtn.textContent = isSuspended ? "Reactivate" : "Suspend";
          suspBtn.onclick = () =>
            run(async () => {
              const verb = isSuspended ? "Reactivate" : "Suspend";
              if (!confirm(`${verb} account ${shownEmail}?`)) return;
              const reason = prompt("Optional reason (saved to audit log):", "");
              if (reason === null) return;
              const payload = { suspended: !isSuspended };
              if (reason.trim()) payload.reason = reason.trim().slice(0, 240);
              await adminApi(
                "admin/users/" + encodeURIComponent(uid) + "/status",
                "PATCH",
                payload,
              );
              notify(`Account ${isSuspended ? "reactivated" : "suspended"}.`);
              await loadDetail();
              if (onMutated) await onMutated();
            }, suspBtn);
          actRow.append(suspBtn);

          if (!isSuspended) {
            const tempBtn = document.createElement("button");
            tempBtn.type = "button";
            tempBtn.textContent = "Temp Pro (days)";
            tempBtn.onclick = () =>
              run(async () => {
                const daysInput = prompt(
                  `Temporary Pro duration in days (1–365) for ${shownEmail}:`,
                  "7",
                );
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
                await adminApi(
                  "admin/users/" + encodeURIComponent(uid) + "/pro-temp",
                  "PATCH",
                  payload,
                );
                notify(`Granted ${days} day(s) of temporary Pro.`);
                await loadDetail();
                if (onMutated) await onMutated();
              }, tempBtn);
            actRow.append(tempBtn);
          }

          for (const [action, label, question, success] of [
            [
              "revoke-sessions",
              "Revoke sessions",
              `Sign ${shownEmail} out on all devices?`,
              "Sessions revoked.",
            ],
            [
              "password-reset",
              "Send password reset",
              `Request a password reset email for ${shownEmail}?`,
              "Password reset requested.",
            ],
          ]) {
            const btn = document.createElement("button");
            btn.type = "button";
            btn.textContent = label;
            btn.onclick = () =>
              run(async () => {
                if (!confirm(question)) return;
                await adminApi(
                  "admin/users/" + encodeURIComponent(uid) + "/" + action,
                  "POST",
                );
                notify(success);
                await loadDetail();
              }, btn);
            actRow.append(btn);
          }
          actSec.append(actRow);
        }

        // Internal admin notes
        const notesSec = addSection("Internal admin notes");
        const notesList = document.createElement("ul");
        notesList.className = "admin-drawer-list";
        const notes = d.notes || d.admin_notes || [];
        const renderNotes = (list) => {
          notesList.replaceChildren();
          if (!list.length) {
            const empty = document.createElement("li");
            empty.className = "sub";
            empty.textContent = "No internal notes yet.";
            notesList.append(empty);
            return;
          }
          for (const n of list) {
            const li = document.createElement("li");
            const meta = document.createElement("div");
            meta.className = "admin-note-meta";
            meta.textContent = `${n.author_email || n.author || "Admin"} · ${fmtDate(n.created_at)}`;
            const txt = document.createElement("div");
            txt.textContent = n.note || n.body || n.text || "";
            li.append(meta, txt);
            notesList.append(li);
          }
        };
        renderNotes(notes);
        notesSec.append(notesList);

        const noteForm = document.createElement("form");
        noteForm.className = "admin-note-form";
        const noteLabel = document.createElement("label");
        noteLabel.textContent = "Add internal note";
        const noteInput = document.createElement("textarea");
        noteInput.rows = 3;
        noteInput.maxLength = 1000;
        noteInput.required = true;
        noteInput.placeholder = "Context for support/admin team (not visible to user)…";
        noteLabel.append(noteInput);
        const noteSubmit = document.createElement("button");
        noteSubmit.type = "submit";
        noteSubmit.className = "primary";
        noteSubmit.textContent = "Save note";
        noteForm.append(noteLabel, noteSubmit);
        noteForm.onsubmit = (e) => {
          e.preventDefault();
          const text = noteInput.value.trim();
          if (!text) return;
          run(async () => {
            const saved = await adminApi(
              "admin/users/" + encodeURIComponent(uid) + "/notes",
              "POST",
              { body: text },
            );
            noteInput.value = "";
            if (Array.isArray(saved?.notes)) {
              renderNotes(saved.notes);
            } else {
              notes.unshift(
                saved?.id
                  ? saved
                  : {
                      author_email: me?.email || "Admin",
                      note: text,
                      created_at: new Date().toISOString(),
                    },
              );
              renderNotes(notes);
            }
            notify("Internal note saved.");
          }, noteSubmit);
        };
        notesSec.append(noteForm);

        // Audit trail
        const auditSec = addSection("Audit trail");
        const auditEntries = d.audit_trail || d.audit || [];
        if (auditEntries.length) {
          const aList = document.createElement("ul");
          aList.className = "admin-drawer-list";
          for (const a of auditEntries.slice(0, 20)) {
            const li = document.createElement("li");
            li.textContent =
              `${fmtDate(a.created_at)} · ${a.action}` +
              (a.actor_email ? ` by ${maskEmail(a.actor_email, mask)}` : "");
            aList.append(li);
          }
          auditSec.append(aList);
        } else {
          const empty = document.createElement("p");
          empty.className = "sub";
          empty.textContent = "No audit events recorded for this user.";
          auditSec.append(empty);
        }
      } catch (err) {
        if (!drawer.isConnected) return;
        setError(body, err?.message || "Could not load user details.", loadDetail);
      }
    }

    await loadDetail();
  }

  async function listUsers(offset, query, mask = false, onAuditRows = null) {
    const node = $("users");
    setLoading(node, "Loading users…");
    $("userSearch").inert = true;
    renderUserFilterChips(() =>
      listUsers(0, $("userQuery").value.trim(), mask, onAuditRows),
    );
    try {
      const params = new URLSearchParams({ offset, q: query, details: true });
      for (const [key, value] of new FormData($("userSearch"))) {
        if (value) params.set(key, value);
      }
      const { items, more } = await adminApi("admin/users?" + params);
      if (!node.isConnected) return;
      if (offset && !items.length) {
        return await listUsers(0, query, mask, onAuditRows);
      }
      lastUsersPageItems = items;
      if (!items.length) {
        setEmpty(node, "No matching users.");
        renderUserBulkBar(mask, () => listUsers(offset, query, mask, onAuditRows));
        return;
      }
      node.replaceChildren();
      renderUserBulkBar(mask, () => listUsers(offset, query, mask, onAuditRows));
      const allowEdit = canEditUsers();
      for (const user of items) {
        const shownEmail = maskEmail(user.email, mask);
        const isSuspended = Boolean(user.suspended || user.status === "suspended");
        const card = document.createElement("div");
        card.className = "item row admin-user-card";

        const checkWrap = document.createElement("label");
        checkWrap.className = "admin-user-check-wrap";
        const cb = document.createElement("input");
        cb.type = "checkbox";
        cb.className = "admin-user-check w-auto";
        cb.dataset.uid = user.id;
        cb.checked = selectedUserIds.has(user.id);
        cb.setAttribute("aria-label", "Select " + shownEmail);
        cb.onchange = () => {
          if (cb.checked) selectedUserIds.add(user.id);
          else selectedUserIds.delete(user.id);
          renderUserBulkBar(mask, () => listUsers(offset, query, mask, onAuditRows));
        };
        checkWrap.append(cb);

        const info = document.createElement("div");
        info.className = "admin-user-info";
        const nameBtn = document.createElement("button");
        nameBtn.type = "button";
        nameBtn.className = "plain admin-user-name-btn";
        nameBtn.textContent = user.name || shownEmail;
        nameBtn.onclick = () =>
          openUserDetailDrawer(
            user,
            mask,
            () => listUsers(offset, query, mask, onAuditRows),
            nameBtn,
          );
        const emailDiv = document.createElement("div");
        emailDiv.textContent = shownEmail;
        const meta = document.createElement("small");
        meta.textContent =
          `${user.plan}${user.complimentary ? " · Complimentary" : ""}` +
          `${user.temp_pro_until ? " · Temp Pro until " + new Date(user.temp_pro_until).toLocaleDateString() : ""}` +
          ` · ${user.verified ? "Verified" : "Email unverified"}`;
        info.append(nameBtn, emailDiv, meta);
        const detail = document.createElement("details");
        const date = (v) => (v ? new Date(v).toLocaleDateString() : "—");
        detail.innerHTML = `<summary>Account details</summary>
          <p>Registered ${esc(date(user.created_at))} · Last active ${esc(date(user.last_active_at))}</p>
          <p>This month · ${Number(user.documents || 0)} uploads · ${Number(user.questions || 0)} questions</p>
          <p>Storage · ${esc(formatBytes(user.storage_bytes || 0))}</p>`;
        const history = document.createElement("div");
        detail.insertAdjacentHTML(
          "beforeend",
          `<p>Access · ${!user.period_end ? "No expiry recorded" : user.period_end.startsWith("9999") ? "Until revoked" : "Expires " + esc(date(user.period_end))}</p>
          <button>Account activity</button>`,
        );
        detail.append(history);
        const activity = detail.querySelector("button");
        activity.onclick = () =>
          run(async () => {
            const { items } = await adminApi(
              "admin/audit?" + new URLSearchParams({ q: user.id, offset: 0 }),
            );
            history.textContent = items.length
              ? "Recent administrative activity"
              : "No recorded account changes.";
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
        const detailBtn = document.createElement("button");
        detailBtn.type = "button";
        detailBtn.className = "plain";
        detailBtn.textContent = "View details";
        detailBtn.setAttribute("aria-label", "View details for " + shownEmail);
        detailBtn.onclick = () =>
          openUserDetailDrawer(
            user,
            mask,
            () => listUsers(offset, query, mask, onAuditRows),
            detailBtn,
          );
        btnWrap.append(detailBtn);
        const editable =
          allowEdit &&
          user.role !== "admin" &&
          user.id !== me.id &&
          user.email !== me.email;
        if (editable && user.plan !== "Business" && (user.complimentary || user.can_grant)) {
          const button = document.createElement("button");
          const action = user.complimentary ? "Revoke" : "Grant";
          button.textContent = action + " Pro";
          button.setAttribute("aria-label", button.textContent + " for " + shownEmail);
          button.onclick = () =>
            run(async () => {
              if (!confirm(`${action} complimentary Pro access for ${shownEmail}?`))
                return;
              const reason = prompt("Optional reason (saved to audit log):", "");
              if (reason === null) return;
              node.inert = true;
              $("userSearch").inert = true;
              try {
                const payload = { enabled: !user.complimentary };
                if (reason.trim()) payload.reason = reason.trim().slice(0, 240);
                await adminApi(
                  "admin/users/" + encodeURIComponent(user.id) + "/pro",
                  "PATCH",
                  payload,
                );
                if (card.isConnected) {
                  await listUsers(offset, query, mask, onAuditRows);
                  if (card.isConnected && !$("adminAudit").hidden) {
                    await listAudit(0, mask, onAuditRows);
                  }
                }
              } finally {
                node.inert = false;
                if (node.isConnected) $("userSearch").inert = false;
              }
            }, button);
          btnWrap.append(button);
        }
        if (editable && user.can_grant && !isSuspended) {
          const tempBtn = document.createElement("button");
          tempBtn.type = "button";
          tempBtn.textContent = "Temp Pro (days)";
          tempBtn.setAttribute(
            "aria-label",
            "Grant temporary Pro days for " + shownEmail,
          );
          tempBtn.onclick = () =>
            run(async () => {
              const daysInput = prompt(
                `Temporary Pro duration in days (1–365) for ${shownEmail}:`,
                "7",
              );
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
              await adminApi(
                "admin/users/" + encodeURIComponent(user.id) + "/pro-temp",
                "PATCH",
                payload,
              );
              notify(`Granted ${days} day(s) of temporary Pro.`);
              if (card.isConnected) await listUsers(offset, query, mask, onAuditRows);
            }, tempBtn);
          btnWrap.append(tempBtn);
        }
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
          editor.elements.tier.onchange = () =>
            (editor.elements.expires.disabled = editor.elements.tier.value === "Free");
          editor.onsubmit = (event) => {
            event.preventDefault();
            const plan = editor.elements.tier.value;
            const expires = plan === "Free" ? "" : editor.elements.expires.value;
            const change =
              plan === "Free"
                ? "Revoke premium access"
                : `Grant ${plan} ${expires ? "through " + expires : "until revoked"}`;
            if (
              !confirm(
                `${change} for ${shownEmail}? This replaces current complimentary access.`,
              )
            )
              return;
            run(async () => {
              await adminApi(
                "admin/users/" + encodeURIComponent(user.id) + "/access",
                "PATCH",
                { plan, expected: user.plan, expires: expires || null },
              );
              notify("Access updated.");
              if (card.isConnected) await listUsers(offset, query, mask, onAuditRows);
            }, editor.querySelector("button"));
          };
          btnWrap.append(controls);
        }
        if (editable && user.role) {
          const suspBtn = document.createElement("button");
          suspBtn.type = "button";
          suspBtn.className = isSuspended ? "" : "danger";
          suspBtn.textContent = isSuspended ? "Reactivate" : "Suspend";
          suspBtn.setAttribute("aria-label", suspBtn.textContent + " " + shownEmail);
          suspBtn.onclick = () =>
            run(async () => {
              const verb = isSuspended ? "Reactivate" : "Suspend";
              if (!confirm(`${verb} account ${shownEmail}?`)) return;
              const reason = prompt("Optional reason (saved to audit log):", "");
              if (reason === null) return;
              const payload = { suspended: !isSuspended };
              if (reason.trim()) payload.reason = reason.trim().slice(0, 240);
              await adminApi(
                "admin/users/" + encodeURIComponent(user.id) + "/status",
                "PATCH",
                payload,
              );
              notify(`Account ${isSuspended ? "reactivated" : "suspended"}.`);
              if (card.isConnected) await listUsers(offset, query, mask, onAuditRows);
            }, suspBtn);
          btnWrap.append(suspBtn);
          for (const [action, label, question, success] of [
            [
              "revoke-sessions",
              "Revoke sessions",
              "Sign " + shownEmail + " out on all devices?",
              "Sessions revoked.",
            ],
            [
              "password-reset",
              "Send password reset",
              "Request a password reset email for " + shownEmail + "?",
              "Password reset requested.",
            ],
          ]) {
            const btn = document.createElement("button");
            btn.type = "button";
            btn.textContent = label;
            btn.setAttribute("aria-label", label + " for " + shownEmail);
            btn.onclick = () =>
              run(async () => {
                if (!confirm(question)) return;
                await adminApi(
                  "admin/users/" + encodeURIComponent(user.id) + "/" + action,
                  "POST",
                );
                notify(success);
              }, btn);
            btnWrap.append(btn);
          }
        }
        card.append(checkWrap, info, btnWrap);
        node.append(card);
      }
      pager(node, offset, 20, more, (next) => listUsers(next, query, mask, onAuditRows));
    } catch (err) {
      setError(node, err?.message || "Could not load users.", () =>
        listUsers(offset, query, mask, onAuditRows),
      );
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
    setLoading(body, "Loading analytics…");
    try {
      const data = await adminApi("admin/analytics");
      if (!body.isConnected) return;
      if (onLoaded) onLoaded(data);
      body.replaceChildren();
      const conv = data.conversions || data.conversion_breakdown || {};
      const topGrid = document.createElement("div");
      topGrid.className = "stats admin-analytics-grid";
      topGrid.append(
        adminMetricTile(
          "DAU (Daily Active Users)",
          Number(data.active_users?.dau ?? data.dau ?? 0),
        ),
        adminMetricTile(
          "MAU (Monthly Active Users)",
          Number(data.active_users?.mau ?? data.mau ?? 0),
        ),
      );
      const convPanel = document.createElement("div");
      convPanel.className = "panel";
      const convHeading = document.createElement("h3");
      convHeading.textContent = "Conversion Breakdown";
      const convNote = document.createElement("p");
      convNote.className = "sub";
      convNote.textContent =
        "Privacy-safe aggregate counts separating Test Mode simulated, admin-granted complimentary, and real paid upgrades.";
      const convGrid = document.createElement("div");
      convGrid.className = "stats";
      convGrid.append(
        adminMetricTile(
          "Simulated (Test Mode)",
          Number(conv.simulated ?? data.simulated_conversions ?? 0),
        ),
        adminMetricTile(
          "Complimentary (Admin)",
          Number(conv.complimentary ?? data.complimentary_conversions ?? 0),
        ),
        adminMetricTile(
          "Paid (Live)",
          Number(conv.paid ?? data.paid_conversions ?? 0),
        ),
      );
      convPanel.append(convHeading, convNote, convGrid);
      body.append(topGrid, convPanel);
      if (data.retention) {
        const retained = document.createElement("p");
        retained.textContent =
          data.retention.returning +
          " of " +
          data.retention.eligible +
          " accounts older than 30 days were active in the last 30 days.";
        body.append(retained);
      }
      if (data.features) {
        const usage = document.createElement("section");
        usage.className = "panel";
        usage.innerHTML = "<h3>Feature use</h3>";
        const entries = Object.entries(data.features).sort((a, b) => b[1] - a[1]);
        for (const [name, count] of entries) {
          const label = document.createElement("label");
          label.textContent = name.replaceAll("_", " ") + " · " + count;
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
      setError(body, err?.message || "Could not load analytics.", () =>
        loadAdminAnalytics(onLoaded),
      );
    }
  }

  function renderCannedResponsesBar(onChanged) {
    const bar = $("cannedResponsesBar");
    if (!bar || !canManageTickets()) return;
    bar.replaceChildren();
    const details = document.createElement("details");
    details.className = "panel admin-canned-manager";
    const summary = document.createElement("summary");
    const list = Array.isArray(cannedResponsesCache) ? cannedResponsesCache : [];
    summary.textContent = `Canned responses (${list.length})`;
    details.append(summary);

    const formEl = document.createElement("form");
    formEl.className = "admin-canned-form";
    const titleLabel = document.createElement("label");
    titleLabel.textContent = "Title";
    const titleInput = document.createElement("input");
    titleInput.name = "title";
    titleInput.maxLength = 120;
    titleInput.required = true;
    titleInput.placeholder = "e.g. Reset instructions";
    titleLabel.append(titleInput);

    const bodyLabel = document.createElement("label");
    bodyLabel.textContent = "Response text";
    const bodyInput = document.createElement("textarea");
    bodyInput.name = "body";
    bodyInput.rows = 2;
    bodyInput.maxLength = 4000;
    bodyInput.required = true;
    bodyLabel.append(bodyInput);

    const formActions = document.createElement("div");
    formActions.className = "actions";
    const saveBtn = document.createElement("button");
    saveBtn.type = "submit";
    saveBtn.className = "primary";
    saveBtn.textContent = "Add canned response";
    const cancelEditBtn = document.createElement("button");
    cancelEditBtn.type = "button";
    cancelEditBtn.textContent = "Cancel edit";
    cancelEditBtn.hidden = true;
    formActions.append(saveBtn, cancelEditBtn);
    formEl.append(titleLabel, bodyLabel, formActions);

    let editingId = null;
    const resetForm = () => {
      editingId = null;
      titleInput.value = "";
      bodyInput.value = "";
      saveBtn.textContent = "Add canned response";
      cancelEditBtn.hidden = true;
    };
    cancelEditBtn.onclick = resetForm;

    formEl.onsubmit = (e) => {
      e.preventDefault();
      const title = titleInput.value.trim();
      const body = bodyInput.value.trim();
      if (!title || !body) return notify("Enter both title and response text.");
      run(async () => {
        if (editingId) {
          await adminApi(
            "admin/canned-responses/" + encodeURIComponent(editingId),
            "PATCH",
            { title, body },
          );
          notify("Canned response updated.");
        } else {
          await adminApi("admin/canned-responses", "POST", { title, body });
          notify("Canned response created.");
        }
        resetForm();
        await ensureCannedResponses(true);
        if (bar.isConnected) {
          renderCannedResponsesBar(onChanged);
          if (typeof onChanged === "function") onChanged();
        }
      }, saveBtn);
    };

    const itemsWrap = document.createElement("div");
    itemsWrap.className = "admin-canned-list";
    if (!list.length) {
      const empty = document.createElement("p");
      empty.className = "sub";
      empty.textContent = "No canned responses saved yet.";
      itemsWrap.append(empty);
    } else {
      for (const cr of list) {
        const row = document.createElement("div");
        row.className = "admin-canned-item";
        const info = document.createElement("div");
        const st = document.createElement("strong");
        st.textContent = cr.title || "Untitled";
        const preview = document.createElement("p");
        preview.className = "sub whitespace-pre-wrap";
        preview.textContent = cr.body || cr.content || cr.text || "";
        info.append(st, preview);
        const btns = document.createElement("div");
        btns.className = "actions";
        const editBtn = document.createElement("button");
        editBtn.type = "button";
        editBtn.textContent = "Edit";
        editBtn.onclick = () => {
          editingId = cr.id;
          titleInput.value = cr.title || "";
          bodyInput.value = cr.body || cr.content || cr.text || "";
          saveBtn.textContent = "Save changes";
          cancelEditBtn.hidden = false;
          details.open = true;
          titleInput.focus();
        };
        const delBtn = document.createElement("button");
        delBtn.type = "button";
        delBtn.className = "danger";
        delBtn.textContent = "Delete";
        delBtn.onclick = () => {
          if (!confirm(`Delete canned response "${cr.title || "Untitled"}"?`)) return;
          run(async () => {
            await adminApi(
              "admin/canned-responses/" + encodeURIComponent(cr.id),
              "DELETE",
            );
            notify("Canned response deleted.");
            await ensureCannedResponses(true);
            if (bar.isConnected) {
              renderCannedResponsesBar(onChanged);
              if (typeof onChanged === "function") onChanged();
            }
          }, delBtn);
        };
        btns.append(editBtn, delBtn);
        row.append(info, btns);
        itemsWrap.append(row);
      }
    }

    details.append(itemsWrap, formEl);
    bar.append(details);
  }

  async function loadAdminTickets(mask = false, offset = 0) {
    const node = $("ticketsList");
    const params = new URLSearchParams(new FormData($("ticketSearch")));
    params.set("offset", offset);
    const draw = (n) => loadAdminTickets(mask, n);
    setLoading(node, "Loading tickets…");
    try {
      const [{ items, more }, canned, assignees] = await Promise.all([
        adminApi("admin/tickets?" + params),
        canManageTickets() ? ensureCannedResponses() : Promise.resolve([]),
        canManageTickets() ? ensureTeamAssignees() : Promise.resolve([]),
      ]);
      if (!node.isConnected) return;
      if (canManageTickets()) {
        createAssigneeDatalist("adminTicketAssignees", assignees);
        renderCannedResponsesBar(() => draw(offset));
      }
      if (!items.length) {
        setEmpty(node, "No support tickets match these filters.");
        return;
      }
      node.replaceChildren();
      const allowReply = canManageTickets();
      for (const t of items) {
        const path = "tickets/" + encodeURIComponent(t.id);
        const card = document.createElement("article");
        card.className = "panel admin-ticket-card break-words";

        const headerRow = document.createElement("div");
        headerRow.className = "row";
        const titleEl = document.createElement("strong");
        titleEl.textContent = t.subject || "Untitled ticket";
        const badgeWrap = document.createElement("div");
        badgeWrap.className = "actions";
        const statusBadge = document.createElement("span");
        statusBadge.className = "badge admin-ticket-badge is-" + (t.status || "open");
        statusBadge.textContent = supportStatuses[t.status] || t.status || "Open";
        const isClosed = t.status === "resolved" || t.status === "closed";
        badgeWrap.append(statusBadge, buildSlaBadge(t, t.created_at, isClosed));
        headerRow.append(titleEl, badgeWrap);
        card.append(headerRow);

        const meta = document.createElement("small");
        const metaParts = [
          maskEmail(t.user_email, mask),
          t.category,
          (supportPriorities[t.priority] || t.priority || "Normal") + " priority",
          t.assignee ? "Assigned: " + t.assignee : "",
          new Date(t.created_at).toLocaleString(),
        ].filter(Boolean);
        meta.textContent = metaParts.join(" · ");
        card.append(meta);

        const msgP = document.createElement("p");
        msgP.className = "whitespace-pre-wrap";
        msgP.textContent = t.message || "";
        card.append(msgP);

        if (t.admin_note) {
          const replyP = document.createElement("p");
          replyP.className = "whitespace-pre-wrap";
          const replyStrong = document.createElement("strong");
          replyStrong.textContent = "Latest support reply";
          replyP.append(replyStrong, document.createElement("br"), document.createTextNode(t.admin_note));
          card.append(replyP);
        }

        const existingInternal = t.internal_note || t.internal_notes || "";
        if (existingInternal) {
          card.append(
            createInternalNoteBox(
              "Internal only — never shown to user",
              typeof existingInternal === "string"
                ? existingInternal
                : JSON.stringify(existingInternal),
            ),
          );
        }

        const details = document.createElement("details");
        const summary = document.createElement("summary");
        summary.textContent = "Conversation history";
        const history = document.createElement("div");
        history.setAttribute("aria-live", "polite");
        details.append(summary, history);
        card.append(details);

        async function thread(before) {
          const { items: rItems, more: rMore } = await adminApi(
            path + "/replies" + (before ? "?before=" + before : ""),
          );
          history.querySelector("button")?.remove();
          if (!before) {
            history.textContent = rItems.length ? "" : "No further replies.";
          }
          for (const reply of rItems.reverse()) {
            const isInternal = Boolean(reply.is_internal || reply.internal);
            if (isInternal) {
              const box = createInternalNoteBox(
                "Internal only — never shown to user · " +
                  new Date(reply.created_at).toLocaleString(),
                reply.message || "",
              );
              history.prepend(box);
            } else {
              const p = document.createElement("p");
              p.className = "whitespace-pre-wrap";
              p.textContent =
                (reply.from_admin ? "Support" : "User") +
                " · " +
                new Date(reply.created_at).toLocaleString() +
                "\n" +
                (reply.message || "");
              history.prepend(p);
            }
          }
          if (rMore) {
            const older = document.createElement("button");
            older.type = "button";
            older.textContent = "Earlier replies";
            older.onclick = () => run(() => thread(rItems.at(-1).id), older);
            history.prepend(older);
          }
        }
        details.ontoggle = () => {
          if (details.open) {
            history.textContent = "Loading…";
            run(() =>
              thread().catch((err) => {
                history.textContent = err.message;
              }),
            );
          }
        };

        if (allowReply) {
          if (isClosed) {
            const reopenRow = document.createElement("div");
            reopenRow.className = "actions";
            const reopenBtn = document.createElement("button");
            reopenBtn.type = "button";
            reopenBtn.textContent = "Reopen ticket";
            reopenBtn.onclick = () =>
              run(async () => {
                if (!confirm("Reopen this support ticket?")) return;
                try {
                  await adminApi("admin/" + path + "/workflow", "PATCH", {
                    status: "open",
                  });
                } catch (err) {
                  if (err?.status === 404) {
                    await adminApi("admin/" + path, "PATCH", {
                      status: "open",
                      priority: t.priority,
                      admin_note: null,
                    });
                  } else {
                    throw err;
                  }
                }
                notify("Ticket reopened.");
                if (card.isConnected) await draw(offset);
              }, reopenBtn);
            reopenRow.append(reopenBtn);
            card.append(reopenRow);
          }

          const editor = document.createElement("form");
          const fieldsRow = document.createElement("div");
          fieldsRow.className = "actions";

          const statusLabel = document.createElement("label");
          statusLabel.textContent = "Status";
          const statusSelect = document.createElement("select");
          statusSelect.name = "status";
          const allowed = ticketAllowedTransitions[t.status] || Object.keys(supportStatuses);
          for (const [val, label] of Object.entries(supportStatuses)) {
            const opt = document.createElement("option");
            opt.value = val;
            opt.textContent = label;
            if (val === t.status) opt.selected = true;
            if (!allowed.includes(val)) opt.disabled = true;
            statusSelect.append(opt);
          }
          statusLabel.append(statusSelect);

          const priorityLabel = document.createElement("label");
          priorityLabel.textContent = "Priority";
          const prioritySelect = document.createElement("select");
          prioritySelect.name = "priority";
          for (const [val, label] of Object.entries(supportPriorities)) {
            const opt = document.createElement("option");
            opt.value = val;
            opt.textContent = label;
            if (val === t.priority) opt.selected = true;
            prioritySelect.append(opt);
          }
          priorityLabel.append(prioritySelect);

          const assigneeLabel = document.createElement("label");
          assigneeLabel.textContent = "Assignee";
          const assigneeInput = document.createElement("input");
          assigneeInput.type = "text";
          assigneeInput.name = "assignee";
          assigneeInput.setAttribute("list", "adminTicketAssignees");
          assigneeInput.maxLength = 200;
          assigneeInput.placeholder = "Unassigned";
          assigneeInput.value = t.assignee || "";
          assigneeLabel.append(assigneeInput);

          fieldsRow.append(statusLabel, priorityLabel, assigneeLabel);
          editor.append(fieldsRow);

          const replyLabel = document.createElement("label");
          replyLabel.textContent = "Reply to user (optional)";
          const replyArea = document.createElement("textarea");
          replyArea.name = "message";
          replyArea.maxLength = 4000;
          replyArea.rows = 2;
          replyLabel.append(replyArea);

          if (canned.length) {
            const cannedRow = document.createElement("div");
            cannedRow.className = "actions admin-canned-picker";
            const cannedSelect = document.createElement("select");
            cannedSelect.setAttribute("aria-label", "Insert canned response");
            const placeholderOpt = document.createElement("option");
            placeholderOpt.value = "";
            placeholderOpt.textContent = "Select canned response…";
            cannedSelect.append(placeholderOpt);
            for (const cr of canned) {
              const opt = document.createElement("option");
              opt.value = cr.body || cr.content || cr.text || "";
              opt.textContent = cr.title || "Untitled";
              cannedSelect.append(opt);
            }
            const insertBtn = document.createElement("button");
            insertBtn.type = "button";
            insertBtn.textContent = "Insert";
            insertBtn.onclick = () => {
              if (!cannedSelect.value) return;
              replyArea.value = replyArea.value
                ? replyArea.value + "\n\n" + cannedSelect.value
                : cannedSelect.value;
              replyArea.focus();
            };
            cannedRow.append(cannedSelect, insertBtn);
            editor.append(cannedRow);
          }

          editor.append(replyLabel);

          const internalWrap = createInternalNoteBox("Internal only — never shown to user");
          const internalArea = document.createElement("textarea");
          internalArea.name = "internal_note";
          internalArea.maxLength = 4000;
          internalArea.rows = 2;
          internalArea.placeholder = "Add internal note for admins/support only…";
          internalWrap.append(internalArea);
          editor.append(internalWrap);

          const submitRow = document.createElement("div");
          submitRow.className = "actions";
          const submitBtn = document.createElement("button");
          submitBtn.type = "submit";
          submitBtn.className = "primary";
          submitBtn.textContent = "Update ticket";
          submitRow.append(submitBtn);
          editor.append(submitRow);

          editor.onsubmit = (e) => {
            e.preventDefault();
            const status = statusSelect.value;
            const priority = prioritySelect.value;
            const assignee = assigneeInput.value.trim() || null;
            const message = replyArea.value.trim();
            const internalNote = internalArea.value.trim() || null;
            if (!allowed.includes(status)) {
              return notify("That status transition is not allowed.");
            }
            run(async () => {
              if (
                !confirm(
                  message
                    ? "Send this reply and update the ticket?"
                    : "Update this ticket?",
                )
              )
                return;
              const workflowPayload = {
                status,
                priority,
                assigned_to: assignee,
                reply: message || null,
                internal_note: internalNote,
              };
              try {
                await adminApi("admin/" + path + "/workflow", "PATCH", workflowPayload);
              } catch (err) {
                if (err?.status === 404) {
                  await adminApi("admin/" + path, "PATCH", {
                    status,
                    priority,
                    admin_note: message || null,
                  });
                } else {
                  throw err;
                }
              }
              notify("Ticket updated.");
              if (card.isConnected) await draw(offset);
            }, submitBtn);
          };
          card.append(editor);
        }

        node.append(card);
      }
      pager(node, offset, 50, more, draw);
    } catch (error) {
      setError(node, error?.message || "Could not load tickets.", () =>
        draw(offset),
      );
    }
  }

  function openAnnouncementPreviewModal(draft) {
    const existing = document.getElementById("adminAnnPreviewDialog");
    if (existing) existing.remove();

    const dialog = document.createElement("dialog");
    dialog.id = "adminAnnPreviewDialog";
    dialog.className = "admin-modal-dialog";
    dialog.setAttribute("aria-labelledby", "annPreviewHeading");

    const heading = document.createElement("h2");
    heading.id = "annPreviewHeading";
    heading.textContent = "Preview as user";

    const sev = announcementSeverities[draft.severity] ? draft.severity : "info";
    const card = document.createElement("article");
    card.className = "admin-ann-preview-card is-" + sev;

    const topRow = document.createElement("div");
    topRow.className = "row";
    const sevBadge = document.createElement("span");
    sevBadge.className = "badge admin-ann-severity is-" + sev;
    sevBadge.textContent = announcementSeverities[sev] || "Info";
    const metaBadges = document.createElement("div");
    metaBadges.className = "actions";
    metaBadges.append(sevBadge);
    if (draft.pinned) {
      const pinBadge = document.createElement("span");
      pinBadge.className = "badge admin-ann-pin-badge";
      pinBadge.textContent = "Pinned";
      metaBadges.append(pinBadge);
    }
    const delivBadge = document.createElement("span");
    delivBadge.className = "badge";
    delivBadge.textContent = announcementDeliveries[draft.delivery] || "Notification";
    metaBadges.append(delivBadge);
    topRow.append(metaBadges);

    const aud = document.createElement("small");
    aud.textContent =
      "Audience: " + (announcementAudiences[draft.audience] || draft.audience || "All users");
    topRow.append(aud);

    const title = document.createElement("h3");
    title.textContent = draft.title || "(Untitled announcement)";
    const body = document.createElement("p");
    body.className = "whitespace-pre-wrap";
    body.textContent = draft.body || "";

    card.append(topRow, title, body);
    if (draft.starts_at || draft.ends_at) {
      const sched = document.createElement("small");
      const parts = [];
      if (draft.starts_at) parts.push("Starts " + new Date(draft.starts_at).toLocaleString());
      if (draft.ends_at) parts.push("Ends " + new Date(draft.ends_at).toLocaleString());
      sched.textContent = parts.join(" · ");
      card.append(sched);
    }

    const actions = document.createElement("div");
    actions.className = "actions";
    const closeBtn = document.createElement("button");
    closeBtn.type = "button";
    closeBtn.className = "primary";
    closeBtn.textContent = "Close preview";
    closeBtn.onclick = () => {
      dialog.close();
      dialog.remove();
    };
    actions.append(closeBtn);

    dialog.append(heading, card, actions);
    dialog.addEventListener("cancel", (e) => {
      e.preventDefault();
      dialog.close();
      dialog.remove();
    });
    document.body.append(dialog);
    dialog.showModal();
  }

  function editNews(item = {}) {
    const editor = $("newsEditor");
    if (!editor || !canManageAnnouncements()) return;
    editor.replaceChildren();

    const normAud = String(item.audience || "all").toLowerCase();
    const initialAud = announcementAudiences[normAud] ? normAud : "all";
    const initialSev = announcementSeverities[item.severity] ? item.severity : "info";
    const initialDeliv = announcementDeliveries[item.delivery] ? item.delivery : "both";
    const initialAction =
      item.status === "Scheduled" || item.status === "scheduled"
        ? "schedule"
        : item.status === "Published" || item.status === "published"
          ? "publish"
          : "draft";

    const h2 = document.createElement("h2");
    h2.textContent = item.id ? "Edit announcement" : "New announcement";
    editor.append(h2);

    const row1 = document.createElement("div");
    row1.className = "actions";
    const makeSelectField = (labelText, name, optionsMap, currentVal) => {
      const lbl = document.createElement("label");
      lbl.textContent = labelText;
      const sel = document.createElement("select");
      sel.name = name;
      for (const [v, t] of Object.entries(optionsMap)) {
        const opt = document.createElement("option");
        opt.value = v;
        opt.textContent = t;
        if (v === currentVal) opt.selected = true;
        sel.append(opt);
      }
      lbl.append(sel);
      return lbl;
    };
    row1.append(
      makeSelectField("Type", "kind", newsKinds, item.kind || "general"),
      makeSelectField("Audience", "audience", announcementAudiences, initialAud),
      makeSelectField("Severity", "severity", announcementSeverities, initialSev),
      makeSelectField("Delivery", "delivery", announcementDeliveries, initialDeliv),
    );
    editor.append(row1);

    const titleLbl = document.createElement("label");
    titleLbl.textContent = "Title";
    const titleInput = document.createElement("input");
    titleInput.name = "title";
    titleInput.maxLength = 140;
    titleInput.required = true;
    titleInput.value = item.title || "";
    titleLbl.append(titleInput);
    editor.append(titleLbl);

    const bodyLbl = document.createElement("label");
    bodyLbl.textContent = "Message";
    const bodyInput = document.createElement("textarea");
    bodyInput.name = "body";
    bodyInput.rows = 4;
    bodyInput.maxLength = 4000;
    bodyInput.required = true;
    bodyInput.value = item.body || "";
    bodyLbl.append(bodyInput);
    editor.append(bodyLbl);

    const row2 = document.createElement("div");
    row2.className = "actions";
    const actionLbl = makeSelectField(
      "Publication",
      "action",
      { draft: "Save draft", publish: "Publish now", schedule: "Schedule" },
      initialAction,
    );
    const startsLbl = document.createElement("label");
    startsLbl.textContent = "Starts at";
    const startsInput = document.createElement("input");
    startsInput.name = "starts_at";
    startsInput.type = "datetime-local";
    startsInput.value = toLocalInputValue(item.starts_at || item.publish_at);
    startsLbl.append(startsInput);

    const endsLbl = document.createElement("label");
    endsLbl.textContent = "Ends at (optional)";
    const endsInput = document.createElement("input");
    endsInput.name = "ends_at";
    endsInput.type = "datetime-local";
    endsInput.value = toLocalInputValue(item.ends_at || item.expires_at);
    endsLbl.append(endsInput);

    const pinLbl = document.createElement("label");
    pinLbl.className = "admin-draft-checkbox";
    const pinInput = document.createElement("input");
    pinInput.type = "checkbox";
    pinInput.name = "pinned";
    pinInput.checked = Boolean(item.pinned || item.is_pinned);
    pinLbl.append(pinInput, document.createTextNode(" Pin announcement"));

    row2.append(actionLbl, startsLbl, endsLbl, pinLbl);
    editor.append(row2);

    const hint = document.createElement("p");
    hint.className = "sub";
    hint.textContent =
      "Times use your local time zone. Saving a draft removes it from active banners and notification centers.";
    editor.append(hint);

    const previewBox = document.createElement("article");
    previewBox.className = "item break-words admin-ann-preview-card is-" + initialSev;
    const previewLabel = document.createElement("small");
    previewLabel.textContent = "Live preview";
    const previewText = document.createElement("p");
    previewText.className = "whitespace-pre-wrap";
    previewBox.append(previewLabel, previewText);
    editor.append(previewBox);

    const actions = document.createElement("div");
    actions.className = "actions";
    const submitBtn = document.createElement("button");
    submitBtn.type = "submit";
    submitBtn.className = "primary";
    const previewBtn = document.createElement("button");
    previewBtn.type = "button";
    previewBtn.textContent = "Preview as user";
    actions.append(submitBtn, previewBtn);
    if (item.id) {
      const cancelBtn = document.createElement("button");
      cancelBtn.type = "button";
      cancelBtn.textContent = "Cancel edit";
      cancelBtn.onclick = () => editNews();
      actions.append(cancelBtn);
    }
    editor.append(actions);

    const fields = editor.elements;
    const currentDraft = () => ({
      kind: fields.kind.value,
      audience: fields.audience.value,
      severity: fields.severity.value,
      delivery: fields.delivery.value,
      title: fields.title.value.trim(),
      body: fields.body.value.trim(),
      pinned: Boolean(pinInput.checked),
      starts_at: fields.starts_at.value ? new Date(fields.starts_at.value).toISOString() : null,
      ends_at: fields.ends_at.value ? new Date(fields.ends_at.value).toISOString() : null,
    });

    previewBtn.onclick = () => openAnnouncementPreviewModal(currentDraft());

    editor.oninput = () => {
      const scheduled = fields.action.value === "schedule";
      startsLbl.hidden = !scheduled;
      startsInput.required = scheduled;
      const sev = announcementSeverities[fields.severity.value] ? fields.severity.value : "info";
      previewBox.className = "item break-words admin-ann-preview-card is-" + sev;
      previewText.textContent = (fields.title.value || "") + "\n" + (fields.body.value || "");
      submitBtn.textContent = fields.action.selectedOptions[0].textContent;
    };
    editor.oninput();

    form("newsEditor", async () => {
      const draft = currentDraft();
      const action = fields.action.value;
      const startsIso = action === "schedule" ? draft.starts_at : null;
      const endsIso = draft.ends_at;
      const v2Payload = {
        title: draft.title,
        body: draft.body,
        severity: draft.severity,
        delivery: draft.delivery,
        audience: draft.audience,
        pinned: draft.pinned,
        starts_at: startsIso,
        ends_at: endsIso,
      };
      if (
        !confirm(
          fields.action.selectedOptions[0].textContent +
            " · " +
            fields.audience.selectedOptions[0].textContent +
            "?",
        )
      )
        return;
      const suffix = item.id ? "/" + encodeURIComponent(item.id) : "";
      const method = item.id ? "PATCH" : "POST";
      try {
        await adminApi("admin/announcements/v2" + suffix, method, v2Payload);
      } catch (err) {
        if (err?.status === 404) {
          const legacyAudienceMap = {
            all: "All",
            free: "Free",
            pro: "Pro",
            business: "Business",
            new_users: "All",
          };
          await adminApi("admin/announcements" + suffix, method, {
            kind: draft.kind,
            audience: legacyAudienceMap[draft.audience] || "All",
            title: draft.title,
            body: draft.body,
            action,
            publish_at: startsIso,
            expires_at: endsIso,
          });
        } else {
          throw err;
        }
      }
      if (!editor.isConnected) return;
      notify("Announcement saved.");
      editNews();
      await Promise.all([listNews(), loadAdminNotifications()]);
    });
  }

  async function listNews(offset = 0) {
    const list = $("newsList");
    setLoading(list, "Loading announcements…");
    try {
      let res;
      let usingV2 = true;
      try {
        res = await adminApi("admin/announcements/v2?offset=" + offset);
      } catch (err) {
        if (err?.status === 404) {
          usingV2 = false;
          res = await adminApi("admin/announcements?offset=" + offset);
        } else {
          throw err;
        }
      }
      const { items = [], more = false } = res || {};
      if (!list.isConnected) return;
      if (!items.length) {
        setEmpty(list, "No announcements yet.");
        return;
      }
      list.replaceChildren();
      const allowEdit = canManageAnnouncements();
      for (const n of items) {
        const sev = announcementSeverities[n.severity] ? n.severity : "info";
        const article = document.createElement("article");
        article.className = "panel break-words";

        const headerRow = document.createElement("div");
        headerRow.className = "row";
        const titleEl = document.createElement("strong");
        titleEl.textContent = n.title || "(Untitled)";
        const badges = document.createElement("div");
        badges.className = "actions";
        if (n.pinned || n.is_pinned) {
          const pin = document.createElement("span");
          pin.className = "badge admin-ann-pin-badge";
          pin.textContent = "Pinned";
          badges.append(pin);
        }
        const sevBadge = document.createElement("span");
        sevBadge.className = "badge admin-ann-severity is-" + sev;
        sevBadge.textContent = announcementSeverities[sev] || "Info";
        const statusBadge = document.createElement("span");
        statusBadge.className = "badge";
        statusBadge.textContent = n.status || (n.archived ? "Archived" : "Draft");
        badges.append(sevBadge, statusBadge);
        headerRow.append(titleEl, badges);
        article.append(headerRow);

        const meta = document.createElement("small");
        const startVal = n.starts_at || n.publish_at;
        const endVal = n.ends_at || n.expires_at;
        const audKey = String(n.audience || "all").toLowerCase();
        const metaParts = [
          newsKinds[n.kind] || n.kind || "Announcement",
          announcementAudiences[audKey] || n.audience || "All",
          announcementDeliveries[n.delivery] || "",
          startVal ? "Starts " + new Date(startVal).toLocaleString() : "",
          endVal ? "Ends " + new Date(endVal).toLocaleString() : "",
        ].filter(Boolean);
        meta.textContent = metaParts.join(" · ");
        article.append(meta);

        const bodyP = document.createElement("p");
        bodyP.className = "whitespace-pre-wrap";
        bodyP.textContent = n.body || "";
        article.append(bodyP);

        const actions = document.createElement("div");
        actions.className = "actions";
        const prevBtn = document.createElement("button");
        prevBtn.type = "button";
        prevBtn.textContent = "Preview as user";
        prevBtn.onclick = () =>
          openAnnouncementPreviewModal({
            title: n.title,
            body: n.body,
            severity: sev,
            audience: audKey,
            delivery: n.delivery || "both",
            pinned: Boolean(n.pinned || n.is_pinned),
            starts_at: startVal,
            ends_at: endVal,
          });
        actions.append(prevBtn);

        if (!n.archived && allowEdit) {
          const editBtn = document.createElement("button");
          editBtn.type = "button";
          editBtn.textContent = "Edit";
          editBtn.onclick = () => {
            editNews(n);
            $("newsEditor").elements.title.focus();
          };
          const archiveBtn = document.createElement("button");
          archiveBtn.type = "button";
          archiveBtn.textContent = "Archive";
          archiveBtn.onclick = () =>
            run(async () => {
              if (
                !confirm(
                  "Archive this announcement and remove it from notification centers?",
                )
              )
                return;
              const pathV2 = "admin/announcements/v2/" + encodeURIComponent(n.id) + "/archive";
              const pathLegacy = "admin/announcements/" + encodeURIComponent(n.id) + "/archive";
              if (usingV2) {
                try {
                  await adminApi(pathV2, "POST");
                } catch (err) {
                  if (err?.status === 404) {
                    await adminApi(pathLegacy, "POST");
                  } else {
                    throw err;
                  }
                }
              } else {
                await adminApi(pathLegacy, "POST");
              }
              if (list.isConnected) {
                editNews();
                await Promise.all([listNews(offset), loadAdminNotifications()]);
              }
            }, archiveBtn);
          actions.append(editBtn, archiveBtn);
        }
        article.append(actions);
        list.append(article);
      }
      pager(list, offset, 20, more, listNews);
    } catch (error) {
      setError(list, error?.message || "Could not load announcements.", () =>
        listNews(offset),
      );
    }
  }

  async function loadPlatformSettings() {
    const body = $("platformSettingsBody");
    if (!body) return;
    setLoading(body, "Loading banner settings…");
    try {
      const s = await adminApi("admin/platform/settings");
      if (!body.isConnected) return;
      body.replaceChildren();
      const frm = document.createElement("form");
      frm.id = "platformSettingsForm";
      frm.innerHTML = `<label>Message<textarea maxlength="500" id="pmAnnouncement" rows="4"></textarea></label>
        <p class="sub">Leave the message empty to remove the current announcement.</p>
        <button type="submit" class="primary">Save announcement</button>
        <p role="status" id="pmStatus"></p>`;
      frm.querySelector("textarea").value = s.announcement || "";
      frm.onsubmit = (event) => {
        event.preventDefault();
        const announcement = frm.querySelector("textarea").value.trim();
        if (
          !confirm(
            announcement
              ? "Publish this announcement to all users?"
              : "Remove the announcement?",
          )
        )
          return;
        run(async () => {
          await adminApi("admin/platform/settings", "PATCH", { announcement });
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
      setError(body, err?.message || "Could not load banner settings.", () =>
        loadPlatformSettings(),
      );
    }
  }

  function formatPlanExpiry(value) {
    if (!value) return "No expiry recorded";
    if (String(value).startsWith("9999")) return "Until revoked";
    const d = new Date(value);
    return Number.isNaN(d.getTime()) ? String(value) : d.toLocaleDateString();
  }

  function extractPlanFields(p) {
    const limits = p?.limits || {};
    const name = p?.plan || p?.name || p?.tier || "Plan";
    const rawPages =
      p?.pages !== undefined
        ? p.pages
        : p?.pages_per_pdf !== undefined
          ? p.pages_per_pdf
          : limits.pages_per_pdf !== undefined
            ? limits.pages_per_pdf
            : limits.pages;
    return {
      name: String(name),
      version: p?.version ?? p?.published_version ?? null,
      price: Number(p?.price ?? p?.price_inr_monthly ?? p?.price_inr ?? 0),
      documents: Number(
        p?.documents ??
          p?.documents_per_month ??
          limits.documents_per_month ??
          limits.documents ??
          0,
      ),
      pages: rawPages == null ? null : Number(rawPages),
      maxSizeMb: Number(
        p?.max_size_mb ??
          p?.max_file_mb ??
          p?.max_pdf_mb ??
          limits.max_size_mb ??
          limits.max_file_mb ??
          25,
      ),
      questions: Number(
        p?.questions ??
          p?.questions_per_month ??
          limits.questions_per_month ??
          limits.questions ??
          0,
      ),
      storageMb: Number(p?.storage_mb ?? limits.storage_mb ?? 0),
      publishedAt: p?.published_at || p?.updated_at || null,
      draft: p?.draft || p?.pending_draft || null,
    };
  }

  function promptPlanPublish(planName, summaryText) {
    const expected = "PUBLISH " + String(planName).toUpperCase();
    return new Promise((resolve) => {
      const existing = document.getElementById("adminPublishPlanDialog");
      if (existing) existing.remove();

      const dialog = document.createElement("dialog");
      dialog.id = "adminPublishPlanDialog";
      dialog.className = "admin-stepup-dialog";
      dialog.setAttribute("aria-labelledby", "publishPlanHeading");

      const formEl = document.createElement("form");
      formEl.className = "admin-stepup-form";

      const heading = document.createElement("h2");
      heading.id = "publishPlanHeading";
      heading.textContent = "Publish " + planName + " plan";

      const desc = document.createElement("p");
      desc.className = "sub";
      desc.textContent =
        "Publishing makes this draft live and enforced immediately for users on " +
        planName +
        ".";

      const summary = document.createElement("p");
      summary.className = "admin-plan-publish-summary";
      summary.textContent = summaryText;

      const label = document.createElement("label");
      label.textContent = "Type " + expected + " to confirm";
      const input = document.createElement("input");
      input.type = "text";
      input.autocomplete = "off";
      input.spellcheck = false;
      input.placeholder = expected;
      input.required = true;
      label.append(input);

      const errBox = document.createElement("p");
      errBox.className = "admin-stepup-error";
      errBox.setAttribute("role", "alert");
      errBox.hidden = true;

      const actions = document.createElement("div");
      actions.className = "actions admin-stepup-actions";
      const cancelBtn = document.createElement("button");
      cancelBtn.type = "button";
      cancelBtn.textContent = "Cancel";
      const submitBtn = document.createElement("button");
      submitBtn.type = "submit";
      submitBtn.className = "primary";
      submitBtn.textContent = "Publish plan";
      submitBtn.disabled = true;
      actions.append(cancelBtn, submitBtn);

      input.addEventListener("input", () => {
        submitBtn.disabled = input.value.trim() !== expected;
        errBox.hidden = true;
      });

      formEl.append(heading, desc, summary, label, errBox, actions);
      dialog.append(formEl);
      document.body.append(dialog);

      let settled = false;
      const finish = (ok) => {
        if (settled) return;
        settled = true;
        if (dialog.open) dialog.close();
        dialog.remove();
        resolve(ok);
      };

      cancelBtn.onclick = () => finish(false);
      dialog.addEventListener("cancel", (e) => {
        e.preventDefault();
        finish(false);
      });

      formEl.onsubmit = (e) => {
        e.preventDefault();
        if (input.value.trim() !== expected) {
          errBox.textContent = "Please type " + expected + " exactly.";
          errBox.hidden = false;
          return;
        }
        finish(true);
      };

      dialog.showModal();
      input.focus();
    });
  }

  function openPlanHistoryDrawer(planName, mask, onRolledBack) {
    const existing = document.getElementById("adminPlanHistoryBackdrop");
    if (existing) existing.remove();

    const backdrop = document.createElement("div");
    backdrop.id = "adminPlanHistoryBackdrop";
    backdrop.className = "admin-drawer-backdrop";

    const drawer = document.createElement("aside");
    drawer.className = "admin-drawer";
    drawer.setAttribute("role", "dialog");
    drawer.setAttribute("aria-modal", "true");
    drawer.setAttribute("aria-labelledby", "planHistoryDrawerHeading");

    const header = document.createElement("div");
    header.className = "admin-drawer-header";
    const h2 = document.createElement("h2");
    h2.id = "planHistoryDrawerHeading";
    h2.textContent = planName + " Version History";
    const closeBtn = document.createElement("button");
    closeBtn.type = "button";
    closeBtn.className = "plain admin-drawer-close";
    closeBtn.setAttribute("aria-label", "Close version history");
    closeBtn.textContent = "Close";
    header.append(h2, closeBtn);

    const body = document.createElement("div");
    body.className = "admin-drawer-body";
    setLoading(body, "Loading version history…");

    drawer.append(header, body);
    backdrop.append(drawer);
    document.body.append(backdrop);

    const onKey = (e) => {
      if (e.key === "Escape") close();
    };
    const close = () => {
      document.removeEventListener("keydown", onKey);
      backdrop.remove();
    };
    closeBtn.onclick = close;
    backdrop.addEventListener("click", (e) => {
      if (e.target === backdrop) close();
    });
    document.addEventListener("keydown", onKey);

    const load = async () => {
      try {
        const res = await adminApi(
          "admin/plans/" + encodeURIComponent(planName) + "/history",
        );
        if (!body.isConnected) return;
        const versions = Array.isArray(res)
          ? res
          : res?.items || res?.versions || res?.history || [];
        if (!versions.length) {
          setEmpty(body, "No published versions recorded yet.");
          return;
        }
        body.replaceChildren();
        const list = document.createElement("ul");
        list.className = "admin-drawer-list";
        const owner = isOwner();
        for (const entry of versions) {
          const item = document.createElement("li");
          const ver = entry.version ?? entry.id;
          const info = extractPlanFields(entry.config || entry.snapshot || entry);

          const top = document.createElement("div");
          top.className = "row";
          const title = document.createElement("strong");
          title.textContent = "Version " + (ver ?? "—");
          top.append(title);
          if (entry.is_current || entry.active || entry.current) {
            const cur = document.createElement("span");
            cur.className = "badge admin-published-badge";
            cur.textContent = "Current";
            top.append(cur);
          }

          const meta = document.createElement("small");
          meta.className = "admin-note-meta";
          const when = entry.published_at || entry.created_at;
          const who = entry.published_by || entry.actor_email || entry.author;
          meta.textContent = [
            when ? new Date(when).toLocaleString() : "Date unknown",
            who ? maskEmail(who, mask) : null,
          ]
            .filter(Boolean)
            .join(" · ");

          const detail = document.createElement("p");
          detail.className = "sub";
          detail.textContent =
            "₹" +
            info.price.toLocaleString("en-IN") +
            "/mo · " +
            info.documents +
            " PDFs/mo · " +
            (info.pages == null ? "Unlimited" : info.pages) +
            " pages/PDF · " +
            info.maxSizeMb +
            " MB max · " +
            info.questions +
            " Qs/mo · " +
            info.storageMb +
            " MB storage";

          item.append(top, meta, detail);

          if (owner && ver != null && !(entry.is_current || entry.active || entry.current)) {
            const rbBtn = document.createElement("button");
            rbBtn.type = "button";
            rbBtn.textContent = "Rollback to v" + ver;
            rbBtn.onclick = () => {
              if (
                !confirm(
                  "Roll back " + planName + " to version " + ver + "?",
                )
              )
                return;
              run(async () => {
                await adminApi(
                  "admin/plans/" +
                    encodeURIComponent(planName) +
                    "/rollback/" +
                    encodeURIComponent(ver),
                  "POST",
                );
                notify("Rolled back " + planName + " to version " + ver + ".");
                close();
                if (typeof onRolledBack === "function") await onRolledBack();
              }, rbBtn);
            };
            item.append(rbBtn);
          }

          list.append(item);
        }
        body.append(list);
      } catch (err) {
        if (!body.isConnected) return;
        setError(body, err?.message || "Could not load version history.", load);
      }
    };
    load();
  }

  function buildDraftPayload(formEl, planName) {
    const fd = new FormData(formEl);
    const unlimited =
      planName === "Business" &&
      Boolean(formEl.elements.pages_unlimited?.checked);
    const price = Number(fd.get("price"));
    const documents = Number(fd.get("documents"));
    const pages = unlimited ? null : Number(fd.get("pages"));
    const maxSizeMb = Number(fd.get("max_size_mb"));
    const questions = Number(fd.get("questions"));
    const storageMb = Number(fd.get("storage_mb"));
    return {
      price,
      documents,
      documents_per_month: documents,
      pages,
      pages_per_pdf: pages,
      max_size_mb: maxSizeMb,
      max_file_mb: maxSizeMb,
      questions,
      questions_per_month: questions,
      storage_mb: storageMb,
    };
  }

  function renderImpactPreview(node, planName, res) {
    node.replaceChildren();
    node.hidden = false;
    node.className = "admin-impact-card";

    const heading = document.createElement("h4");
    heading.textContent = "Impact preview · " + planName;

    const usersCount = Number(
      res?.users_on_plan ?? res?.total_users ?? res?.user_count ?? 0,
    );
    const totalLine = document.createElement("p");
    totalLine.className = "sub";
    totalLine.textContent =
      "Users currently on " + planName + ": " + usersCount.toLocaleString("en-IN");

    const exceeded = Number(
      res?.users_exceeding ??
        res?.affected_users ??
        res?.exceeding_count ??
        0,
    );
    const impactLine = document.createElement("p");
    impactLine.textContent =
      exceeded > 0
        ? exceeded.toLocaleString("en-IN") +
          " user(s) would exceed one or more lowered limits."
        : "No current users exceed the proposed limits.";
    if (exceeded > 0) impactLine.className = "admin-impact-warn";

    node.append(heading, totalLine, impactLine);

    const breakdown = res?.exceeded_by_limit || res?.limits_exceeded || res?.breakdown;
    if (breakdown && typeof breakdown === "object") {
      const list = document.createElement("ul");
      list.className = "admin-impact-list";
      const entries = Array.isArray(breakdown)
        ? breakdown.map((x) => [x.limit || x.name, x.count ?? x.users])
        : Object.entries(breakdown);
      for (const [k, v] of entries) {
        const li = document.createElement("li");
        li.textContent = String(k).replaceAll("_", " ") + ": " + Number(v || 0) + " user(s)";
        list.append(li);
      }
      if (list.childNodes.length) node.append(list);
    }
  }

  function renderPublishedPlanCard(raw, mask, onChanged) {
    const live = extractPlanFields(raw);
    const draft = live.draft ? extractPlanFields(live.draft) : null;
    const initial = draft || live;

    const card = document.createElement("article");
    card.className = "admin-plan-card";

    const header = document.createElement("div");
    header.className = "row";
    const titleWrap = document.createElement("div");
    titleWrap.className = "admin-plan-title-wrap";
    const h3 = document.createElement("h3");
    h3.textContent = live.name;
    const enforcedBadge = document.createElement("span");
    enforcedBadge.className = "badge admin-published-badge";
    enforcedBadge.textContent = "Enforced";
    titleWrap.append(h3, enforcedBadge);
    if (live.version != null) {
      const verBadge = document.createElement("span");
      verBadge.className = "badge";
      verBadge.textContent = "v" + live.version;
      titleWrap.append(verBadge);
    }
    if (draft) {
      const draftBadge = document.createElement("span");
      draftBadge.className = "badge admin-proposal-badge";
      draftBadge.textContent = "Unpublished draft";
      titleWrap.append(draftBadge);
    }
    const priceTag = document.createElement("strong");
    priceTag.className = "admin-plan-price";
    priceTag.textContent =
      "₹" + live.price.toLocaleString("en-IN") + "/month";
    header.append(titleWrap, priceTag);

    const grid = document.createElement("dl");
    grid.className = "admin-plan-metrics";
    const stats = [
      ["PDFs / month", live.documents.toLocaleString("en-IN")],
      ["Pages / PDF", live.pages == null ? "Unlimited" : live.pages.toLocaleString("en-IN")],
      ["Max size", live.maxSizeMb.toLocaleString("en-IN") + " MB"],
      ["Questions / month", live.questions.toLocaleString("en-IN")],
      ["Storage", live.storageMb.toLocaleString("en-IN") + " MB"],
    ];
    for (const [label, value] of stats) {
      const wrap = document.createElement("div");
      const dt = document.createElement("dt");
      dt.textContent = label;
      const dd = document.createElement("dd");
      dd.textContent = value;
      wrap.append(dt, dd);
      grid.append(wrap);
    }

    card.append(header, grid);

    if (live.publishedAt) {
      const pubMeta = document.createElement("small");
      pubMeta.className = "admin-note-meta";
      pubMeta.textContent =
        "Published " + new Date(live.publishedAt).toLocaleString();
      card.append(pubMeta);
    }

    const allowEdit = canManagePlans();
    const owner = isOwner();

    const controlsRow = document.createElement("div");
    controlsRow.className = "actions admin-plan-actions";
    const historyBtn = document.createElement("button");
    historyBtn.type = "button";
    historyBtn.textContent = "Version History";
    historyBtn.onclick = () =>
      openPlanHistoryDrawer(live.name, mask, onChanged);
    controlsRow.append(historyBtn);
    card.append(controlsRow);

    if (allowEdit) {
      const details = document.createElement("details");
      details.className = "admin-plan-draft-details";
      const summary = document.createElement("summary");
      summary.textContent = draft ? "Edit unpublished draft" : "Edit draft";
      details.append(summary);

      const formEl = document.createElement("form");
      formEl.className = "admin-draft-form";

      const fieldsGrid = document.createElement("div");
      fieldsGrid.className = "admin-draft-grid";

      const mkNum = (labelText, name, value, min, max, readOnly = false) => {
        const lbl = document.createElement("label");
        lbl.textContent = labelText;
        const inp = document.createElement("input");
        inp.type = "number";
        inp.name = name;
        inp.min = String(min);
        inp.max = String(max);
        inp.value = String(value);
        inp.required = true;
        if (readOnly) inp.readOnly = true;
        lbl.append(inp);
        return { lbl, inp };
      };

      const priceField = mkNum(
        "Monthly price (₹)",
        "price",
        initial.price,
        live.name === "Free" ? 0 : 1,
        1000000,
        live.name === "Free",
      );
      const docsField = mkNum("PDFs / month", "documents", initial.documents, 1, 10000);
      const pagesField = mkNum(
        "Pages / PDF",
        "pages",
        initial.pages == null ? 300 : initial.pages,
        1,
        10000,
        false,
      );
      const sizeField = mkNum("Max size (MB)", "max_size_mb", initial.maxSizeMb, 1, 1000);
      const qField = mkNum("Questions / month", "questions", initial.questions, 0, 1000000);
      const storageField = mkNum("Storage (MB)", "storage_mb", initial.storageMb, 1, 1000000);

      fieldsGrid.append(
        priceField.lbl,
        docsField.lbl,
        pagesField.lbl,
        sizeField.lbl,
        qField.lbl,
        storageField.lbl,
      );

      if (live.name === "Business") {
        const unlLabel = document.createElement("label");
        unlLabel.className = "admin-draft-checkbox";
        const unlChk = document.createElement("input");
        unlChk.type = "checkbox";
        unlChk.name = "pages_unlimited";
        unlChk.checked = initial.pages == null;
        pagesField.inp.disabled = unlChk.checked;
        pagesField.inp.required = !unlChk.checked;
        unlChk.addEventListener("change", () => {
          pagesField.inp.disabled = unlChk.checked;
          pagesField.inp.required = !unlChk.checked;
        });
        unlLabel.append(unlChk, document.createTextNode(" Unlimited pages per PDF"));
        fieldsGrid.append(unlLabel);
      }

      const impactBox = document.createElement("div");
      impactBox.hidden = true;

      const btnRow = document.createElement("div");
      btnRow.className = "actions admin-draft-actions";

      const saveBtn = document.createElement("button");
      saveBtn.type = "submit";
      saveBtn.textContent = "Save Draft";

      const previewBtn = document.createElement("button");
      previewBtn.type = "button";
      previewBtn.textContent = "Preview Impact";
      previewBtn.onclick = () => {
        const payload = buildDraftPayload(formEl, live.name);
        run(async () => {
          const res = await adminApi(
            "admin/plans/" + encodeURIComponent(live.name) + "/preview",
            "POST",
            { config: payload },
          );
          if (impactBox.isConnected) renderImpactPreview(impactBox, live.name, res);
        }, previewBtn);
      };

      btnRow.append(saveBtn, previewBtn);

      if (owner) {
        const publishBtn = document.createElement("button");
        publishBtn.type = "button";
        publishBtn.className = "primary";
        publishBtn.textContent = "Publish";
        publishBtn.onclick = () => {
          const payload = buildDraftPayload(formEl, live.name);
          const summaryText =
            "₹" +
            payload.price.toLocaleString("en-IN") +
            "/mo · " +
            payload.documents +
            " PDFs/mo · " +
            (payload.pages == null ? "Unlimited" : payload.pages) +
            " pages/PDF · " +
            payload.max_size_mb +
            " MB · " +
            payload.questions +
            " Qs/mo · " +
            payload.storage_mb +
            " MB storage";
          run(async () => {
            const confirmed = await promptPlanPublish(live.name, summaryText);
            if (!confirmed) return;
            await adminApi(
              "admin/plans/" + encodeURIComponent(live.name) + "/publish",
              "POST",
              {
                confirm: "PUBLISH " + String(live.name).toUpperCase(),
                config: payload,
              },
            );
            notify(live.name + " plan published.");
            if (typeof onChanged === "function") await onChanged();
          }, publishBtn);
        };
        btnRow.append(publishBtn);
      }

      formEl.onsubmit = (e) => {
        e.preventDefault();
        const payload = buildDraftPayload(formEl, live.name);
        run(async () => {
          await adminApi(
            "admin/plans/" + encodeURIComponent(live.name) + "/draft",
            "PUT",
            { config: payload },
          );
          notify(live.name + " draft saved.");
          if (typeof onChanged === "function") await onChanged();
        }, saveBtn);
      };

      formEl.append(fieldsGrid, btnRow, impactBox);
      details.append(formEl);
      card.append(details);
    }

    return card;
  }

  async function loadSubscriptionsOverview(mask = false) {
    const card = $("adminSubscriptionsOverviewCard");
    const body = $("subscriptionsOverviewBody");
    if (!card || !body) return;
    card.hidden = false;
    setLoading(body, "Loading subscriptions overview…");

    try {
      const ov = await adminApi("admin/subscriptions/overview");
      if (!body.isConnected) return;
      body.replaceChildren();

      const billingBanner = document.createElement("div");
      billingBanner.className = "admin-billing-banner";
      billingBanner.setAttribute("role", "status");
      const bTitle = document.createElement("strong");
      bTitle.textContent = "Billing not enabled";
      const bDesc = document.createElement("p");
      bDesc.textContent =
        "Payment processing and automated billing are not active. No revenue or MRR figures are collected or displayed.";
      billingBanner.append(bTitle, bDesc);
      body.append(billingBanner);

      const counts = ov?.counts_by_plan || ov?.plan_counts || ov?.counts || {};
      const countEntries = Object.entries(counts);
      if (countEntries.length) {
        const kpiHeading = document.createElement("h3");
        kpiHeading.textContent = "Accounts by plan";
        const kpiGrid = document.createElement("div");
        kpiGrid.className = "business-grid admin-analytics-grid";
        for (const [planName, count] of countEntries) {
          const tile = document.createElement("div");
          tile.className = "admin-kpi-card";
          const lbl = document.createElement("span");
          lbl.className = "admin-kpi-label";
          lbl.textContent = planName;
          const val = document.createElement("strong");
          val.className = "admin-kpi-value";
          val.textContent = Number(count || 0).toLocaleString("en-IN");
          tile.append(lbl, val);
          kpiGrid.append(tile);
        }
        body.append(kpiHeading, kpiGrid);
      }

      const expiring = Array.isArray(ov?.expiring_in_14_days)
        ? ov.expiring_in_14_days
        : Array.isArray(ov?.expiring_soon)
          ? ov.expiring_soon
          : [];
      const expHeading = document.createElement("h3");
      expHeading.textContent = "Expiring in 14 days";
      body.append(expHeading);

      if (!expiring.length) {
        const empty = document.createElement("p");
        empty.className = "admin-state admin-state-empty";
        empty.textContent = "No complimentary or manual grants expire in the next 14 days.";
        body.append(empty);
      } else {
        const wrap = document.createElement("div");
        wrap.className = "admin-table-wrap";
        const table = document.createElement("table");
        table.className = "admin-table";
        const thead = document.createElement("thead");
        const hr = document.createElement("tr");
        for (const h of ["User", "Plan", "Expires", "Actions"]) {
          const th = document.createElement("th");
          th.textContent = h;
          hr.append(th);
        }
        thead.append(hr);
        const tbody = document.createElement("tbody");
        const allowManage = canEditUsers() || canManagePlans();

        for (const g of expiring) {
          const tr = document.createElement("tr");
          const tdUser = document.createElement("td");
          tdUser.textContent = maskEmail(g.email || g.user_email, mask);

          const tdPlan = document.createElement("td");
          tdPlan.textContent = g.plan || "—";

          const tdExp = document.createElement("td");
          const expBadge = document.createElement("span");
          expBadge.className = "badge admin-expiring-badge";
          expBadge.textContent = formatPlanExpiry(g.expires_at || g.expires);
          tdExp.append(expBadge);

          const tdAct = document.createElement("td");
          const grantId = g.id || g.grant_id || g.subscription_id || g.user_id;
          if (allowManage && grantId != null) {
            const actWrap = document.createElement("div");
            actWrap.className = "actions";
            const extBtn = document.createElement("button");
            extBtn.type = "button";
            extBtn.textContent = "Extend";
            extBtn.onclick = () => {
              const rawDays = prompt(
                "Extend access for " +
                  maskEmail(g.email || g.user_email, mask) +
                  " by how many days?",
                "30",
              );
              if (rawDays == null) return;
              const days = Number(rawDays);
              if (!Number.isInteger(days) || days < 1 || days > 365) {
                return notify("Enter a whole number of days between 1 and 365.");
              }
              run(async () => {
                await adminApi(
                  "admin/subscriptions/" +
                    encodeURIComponent(grantId) +
                    "/extend",
                  "POST",
                  { days, expected: g.plan },
                );
                notify("Access extended by " + days + " day(s).");
                if (body.isConnected) await loadSubscriptionsOverview(mask);
              }, extBtn);
            };
            const revBtn = document.createElement("button");
            revBtn.type = "button";
            revBtn.textContent = "Revoke";
            revBtn.onclick = () => {
              if (
                !confirm(
                  "Revoke access for " +
                    maskEmail(g.email || g.user_email, mask) +
                    "?",
                )
              )
                return;
              run(async () => {
                await adminApi(
                  "admin/subscriptions/" +
                    encodeURIComponent(grantId) +
                    "/revoke",
                  "POST",
                  { expected: g.plan },
                );
                notify("Access revoked.");
                if (body.isConnected) await loadSubscriptionsOverview(mask);
              }, revBtn);
            };
            actWrap.append(extBtn, revBtn);
            tdAct.append(actWrap);
          } else {
            tdAct.textContent = "—";
          }

          tr.append(tdUser, tdPlan, tdExp, tdAct);
          tbody.append(tr);
        }
        table.append(thead, tbody);
        wrap.append(table);
        body.append(wrap);
      }

      const grants = Array.isArray(ov?.manual_grants)
        ? ov.manual_grants
        : Array.isArray(ov?.complimentary_grants)
          ? ov.complimentary_grants
          : [];
      const gHeading = document.createElement("h3");
      gHeading.textContent = "Manual & complimentary grants";
      body.append(gHeading);

      if (!grants.length) {
        const emptyG = document.createElement("p");
        emptyG.className = "admin-state admin-state-empty";
        emptyG.textContent = "No active complimentary grants.";
        body.append(emptyG);
      } else {
        const gWrap = document.createElement("div");
        gWrap.className = "admin-table-wrap";
        const gTable = document.createElement("table");
        gTable.className = "admin-table";
        const gtHead = document.createElement("thead");
        const ghRow = document.createElement("tr");
        for (const h of ["User", "Plan", "Status", "Expiry"]) {
          const th = document.createElement("th");
          th.textContent = h;
          ghRow.append(th);
        }
        gtHead.append(ghRow);
        const gtBody = document.createElement("tbody");
        for (const g of grants) {
          const tr = document.createElement("tr");
          for (const val of [
            maskEmail(g.email || g.user_email, mask),
            g.plan || "—",
            g.status || "active",
            formatPlanExpiry(g.expires_at || g.expires),
          ]) {
            const td = document.createElement("td");
            td.textContent = String(val);
            tr.append(td);
          }
          gtBody.append(tr);
        }
        gTable.append(gtHead, gtBody);
        gWrap.append(gTable);
        body.append(gWrap);
      }

      const historyItems = Array.isArray(ov?.plan_change_history)
        ? ov.plan_change_history
        : Array.isArray(ov?.history)
          ? ov.history
          : [];
      const hHeading = document.createElement("h3");
      hHeading.textContent = "Plan change history";
      body.append(hHeading);

      if (!historyItems.length) {
        const emptyH = document.createElement("p");
        emptyH.className = "admin-state admin-state-empty";
        emptyH.textContent = "No plan changes recorded yet.";
        body.append(emptyH);
      } else {
        const hList = document.createElement("div");
        for (const entry of historyItems) {
          const row = document.createElement("div");
          row.className = "item";
          const when = entry.changed_at || entry.created_at || entry.started;
          row.textContent = [
            maskEmail(entry.email || entry.user_email, mask),
            entry.from_plan && entry.to_plan
              ? entry.from_plan + " → " + entry.to_plan
              : entry.plan || "—",
            entry.reason || entry.source || null,
            when ? new Date(when).toLocaleString() : null,
          ]
            .filter(Boolean)
            .join(" · ");
          hList.append(row);
        }
        body.append(hList);
      }
    } catch (err) {
      if (!body.isConnected) return;
      if (err?.status === 404) {
        card.hidden = true;
        return;
      }
      setError(
        body,
        err?.message || "Could not load subscriptions overview.",
        () => loadSubscriptionsOverview(mask),
      );
    }
  }

  async function renderLegacySubscriptionMatrix(body, mask) {
    const heading = $("adminPlansHeading");
    const badge = $("adminPlansBadge");
    if (heading) heading.textContent = "Proposed Plan Matrix";
    if (badge) {
      badge.textContent = "Proposal Only · Not Enforced";
      badge.className = "badge admin-proposal-badge";
    }
    const ovCard = $("adminSubscriptionsOverviewCard");
    if (ovCard) ovCard.hidden = true;

    let data;
    try {
      data = await adminApi("admin/subscription-matrix");
    } catch (err) {
      if (err?.status !== 404) throw err;
      data = await adminApi("admin/plans");
    }
    if (!body.isConnected) return;
    const items = Array.isArray(data)
      ? data
      : data?.items || data?.tiers || [];

    body.replaceChildren();
    const intro = document.createElement("p");
    intro.textContent =
      "Review proposed prices, allowances and features. Saving a draft leaves customer access and billing unchanged.";
    body.append(intro);

    const allowEdit = canManagePlans();
    const features = [
      "multi_format_import",
      "priority_indexing",
      "branding",
      "audit_exports",
    ];
    for (const p of items) {
      const planName = p.plan || p.label || p.name;
      const price = Number(p.price ?? p.price_inr_monthly ?? 0);
      const docs = Number(p.documents ?? p.proposed_limits?.documents ?? 0);
      const pages =
        p.pages !== undefined ? p.pages : (p.proposed_limits?.pages_per_pdf ?? null);
      const trialDays = Number(p.trial_days ?? 7);
      const activeFeatures = Array.isArray(p.features)
        ? p.features
        : Object.entries(p.proposed_limits || {})
            .filter(([, v]) => v === true)
            .map(([k]) => k);

      const row = document.createElement("details");
      const summary = document.createElement("summary");
      summary.textContent =
        planName +
        " · ₹" +
        price.toLocaleString("en-IN") +
        "/month · " +
        docs +
        " PDFs · " +
        (pages == null ? "Unlimited" : pages) +
        " pages per PDF";
      row.append(summary);

      const editor = document.createElement("form");
      const grid = document.createElement("div");
      grid.className = "business-grid";

      const addInput = (labelText, name, value, min, max, ro) => {
        const lbl = document.createElement("label");
        lbl.textContent = labelText;
        const inp = document.createElement("input");
        inp.required = true;
        inp.name = name;
        inp.type = "number";
        inp.min = String(min);
        inp.max = String(max);
        inp.value = String(value);
        if (ro) inp.readOnly = true;
        lbl.append(inp);
        grid.append(lbl);
      };

      addInput(
        "Monthly price (₹)",
        "price",
        price,
        planName === "Free" ? 0 : 1,
        1000000,
        planName === "Free" || !allowEdit,
      );
      addInput("PDFs per month", "documents", docs, 1, 1000, !allowEdit);
      if (pages == null) {
        const note = document.createElement("small");
        note.textContent =
          "Business retains its page policy and processing safeguards.";
        grid.append(note);
      } else {
        addInput("Pages per PDF", "pages", pages, 1, 300, !allowEdit);
      }
      addInput("Trial days", "trial_days", trialDays, 1, 365, !allowEdit);

      for (const k of features) {
        const lbl = document.createElement("label");
        const chk = document.createElement("input");
        chk.type = "checkbox";
        chk.name = "features";
        chk.value = k;
        chk.checked = activeFeatures.includes(k);
        if (!allowEdit) chk.disabled = true;
        lbl.append(chk, document.createTextNode(" " + k.replaceAll("_", " ")));
        grid.append(lbl);
      }

      editor.append(grid);
      if (allowEdit) {
        const saveBtn = document.createElement("button");
        saveBtn.type = "submit";
        saveBtn.textContent = "Save " + planName + " draft";
        editor.append(saveBtn);
        editor.onsubmit = (event) => {
          event.preventDefault();
          if (!confirm("Save the " + planName + " proposal for review?")) return;
          const fd = new FormData(editor);
          run(async () => {
            await adminApi("admin/plans/" + encodeURIComponent(planName), "PATCH", {
              price: Number(fd.get("price")),
              documents: Number(fd.get("documents")),
              pages: fd.has("pages") ? Number(fd.get("pages")) : null,
              trial_days: Number(fd.get("trial_days")),
              features: fd.getAll("features"),
            });
            notify("Draft saved. Live plans are unchanged.");
            if (body.isConnected) await loadSubscriptionMatrix(mask);
          }, saveBtn);
        };
      }
      row.append(editor);
      body.append(row);
    }

    const histHeading = document.createElement("h3");
    histHeading.textContent = "Subscription history";
    const manageBtn = document.createElement("button");
    manageBtn.type = "button";
    manageBtn.id = "adminManageCompBtn";
    manageBtn.textContent = "Manage complimentary access";
    manageBtn.onclick = () => run(() => open("Users"));
    const history = document.createElement("div");
    history.id = "subscriptionHistory";
    body.append(histHeading, manageBtn, history);

    async function page(offset) {
      const { items: histItems, more } = await adminApi(
        "admin/subscriptions?offset=" + offset,
      );
      if (!histItems.length) {
        setEmpty(history, "No subscription history yet.");
        return;
      }
      history.replaceChildren();
      for (const entry of histItems) {
        const line = document.createElement("div");
        line.className = "item";
        line.textContent = [
          maskEmail(entry.email, mask),
          entry.plan,
          entry.complimentary ? "Complimentary" : "Standard",
          entry.status,
          new Date(entry.started).toLocaleString() +
            " – " +
            formatPlanExpiry(entry.expires),
        ].join(" · ");
        history.append(line);
      }
      pager(history, offset, 20, more, page);
    }
    await page(0);
  }

  async function loadSubscriptionMatrix(mask = false) {
    const body = $("subscriptionMatrixBody");
    if (!body) return;
    setLoading(body, "Loading published plans…");
    try {
      let publishedRes;
      try {
        publishedRes = await adminApi("admin/plans/published");
      } catch (err) {
        if (err?.status === 404) {
          await renderLegacySubscriptionMatrix(body, mask);
          return;
        }
        throw err;
      }
      if (!body.isConnected) return;

      const heading = $("adminPlansHeading");
      const badge = $("adminPlansBadge");
      if (heading) heading.textContent = "Published Plans";
      if (badge) {
        badge.textContent = "Enforced";
        badge.className = "badge admin-published-badge";
      }

      const items = Array.isArray(publishedRes)
        ? publishedRes
        : publishedRes?.items || publishedRes?.plans || [];

      body.replaceChildren();
      const intro = document.createElement("p");
      intro.className = "sub";
      intro.textContent =
        "Live plan limits enforced across the platform. Save a draft, preview its impact on current users, and publish when ready (owner + step-up verification).";
      body.append(intro);

      if (!items.length) {
        setEmpty(body, "No published plans found.");
      } else {
        const cardsWrap = document.createElement("div");
        cardsWrap.className = "admin-plan-cards";
        for (const p of items) {
          cardsWrap.append(
            renderPublishedPlanCard(p, mask, () => loadSubscriptionMatrix(mask)),
          );
        }
        body.append(cardsWrap);
      }

      await loadSubscriptionsOverview(mask);
    } catch (err) {
      if (body.isConnected) {
        setError(body, err?.message || "Unable to load plan details.", () =>
          loadSubscriptionMatrix(mask),
        );
      }
    }
  }

  function openApproveGrantModal(item, mask, onDone) {
    const existing = document.getElementById("adminApproveGrantDialog");
    if (existing) existing.remove();

    const dialog = document.createElement("dialog");
    dialog.id = "adminApproveGrantDialog";
    dialog.className = "admin-modal-dialog";
    dialog.setAttribute("aria-labelledby", "approveGrantHeading");

    const formEl = document.createElement("form");
    const heading = document.createElement("h2");
    heading.id = "approveGrantHeading";
    heading.textContent = "Approve & grant Business";

    const desc = document.createElement("p");
    desc.className = "sub";
    desc.textContent = `Approve inquiry ${item.id} and grant complimentary Business access to ${maskEmail(item.email, mask)}.`;

    const seatsLabel = document.createElement("label");
    seatsLabel.textContent = "Seats";
    const seatsInput = document.createElement("input");
    seatsInput.type = "number";
    seatsInput.name = "seats";
    seatsInput.min = "1";
    seatsInput.max = "5000";
    seatsInput.required = true;
    const parsedSize = Number.parseInt(item.team_size, 10);
    seatsInput.value = Number.isFinite(parsedSize) && parsedSize > 0 ? String(parsedSize) : "5";
    seatsLabel.append(seatsInput);

    const daysLabel = document.createElement("label");
    daysLabel.textContent = "Expiry (days, optional)";
    const daysInput = document.createElement("input");
    daysInput.type = "number";
    daysInput.name = "expiry_days";
    daysInput.min = "1";
    daysInput.max = "3650";
    daysInput.placeholder = "365 (leave blank for no expiry)";
    daysInput.value = "365";
    daysLabel.append(daysInput);

    const errBox = document.createElement("p");
    errBox.className = "admin-stepup-error";
    errBox.setAttribute("role", "alert");
    errBox.hidden = true;

    const actions = document.createElement("div");
    actions.className = "actions";
    const cancelBtn = document.createElement("button");
    cancelBtn.type = "button";
    cancelBtn.textContent = "Cancel";
    const submitBtn = document.createElement("button");
    submitBtn.type = "submit";
    submitBtn.className = "primary";
    submitBtn.textContent = "Approve & grant Business";
    actions.append(cancelBtn, submitBtn);

    formEl.append(heading, desc, seatsLabel, daysLabel, errBox, actions);
    dialog.append(formEl);

    const close = () => {
      if (dialog.open) dialog.close();
      dialog.remove();
    };
    cancelBtn.onclick = close;
    dialog.addEventListener("cancel", (e) => {
      e.preventDefault();
      close();
    });

    formEl.onsubmit = (e) => {
      e.preventDefault();
      errBox.hidden = true;
      const seats = Number.parseInt(seatsInput.value, 10);
      const rawDays = daysInput.value.trim();
      const days = rawDays ? Number.parseInt(rawDays, 10) : 30;
      if (!Number.isFinite(seats) || seats < 1) {
        errBox.textContent = "Enter a valid number of seats (at least 1).";
        errBox.hidden = false;
        return;
      }
      if (!Number.isFinite(days) || days < 1 || days > 365) {
        errBox.textContent = "Enter a valid duration in days (1–365).";
        errBox.hidden = false;
        return;
      }
      submitBtn.disabled = true;
      const payload = { seats, days };
      adminApi(
        "admin/inquiries/" + encodeURIComponent(item.id) + "/approve-grant",
        "POST",
        payload,
      )
        .then(() => {
          close();
          notify("Inquiry approved and Business access granted.");
          if (typeof onDone === "function") onDone();
        })
        .catch((err) => {
          errBox.textContent = err?.message || "Could not approve and grant Business.";
          errBox.hidden = false;
          submitBtn.disabled = false;
        });
    };

    document.body.append(dialog);
    dialog.showModal();
    seatsInput.focus();
  }

  async function listInquiries(offset, status = "open", mask = false) {
    const node = $("inquiries");
    setLoading(node, "Loading inquiries…");
    node.inert = true;
    node.setAttribute("aria-busy", "true");
    try {
      const params = new URLSearchParams({
        offset,
        status,
        details: true,
        q: $("inquiryQuery").value.trim(),
      });
      const [{ items, more, open_count }, templates, assignees] = await Promise.all([
        adminApi("admin/inquiries?" + params),
        canManageInquiries() ? ensureInquiryTemplates() : Promise.resolve([]),
        canManageInquiries() ? ensureTeamAssignees() : Promise.resolve([]),
      ]);
      if (!node.isConnected) return;
      if ($("openInquiryCount") && typeof open_count === "number") {
        $("openInquiryCount").textContent = open_count + " open";
      }
      if (canManageInquiries()) {
        createAssigneeDatalist("adminInquiryAssignees", assignees);
      }
      if (offset && !items.length) {
        return await listInquiries(0, status, mask);
      }
      if (!items.length) {
        setEmpty(
          node,
          status === "all" ? "No Team inquiries yet." : `No ${status} inquiries.`,
        );
        return;
      }
      node.replaceChildren();
      const allowManage = canManageInquiries();
      const allowGrant = canEditUsers();
      for (const item of items) {
        const currentStatus = normalizeInquiryStatus(item.status);
        const isClosed = ["approved", "rejected", "converted"].includes(currentStatus);

        const card = document.createElement("article");
        card.className = "panel break-words";

        const topRow = document.createElement("div");
        topRow.className = "row";
        const emailEl = document.createElement("strong");
        emailEl.textContent = maskEmail(item.email, mask);
        const badgeGroup = document.createElement("div");
        badgeGroup.className = "actions";
        const statusBadge = document.createElement("span");
        statusBadge.className = "badge";
        statusBadge.textContent = inquiryWorkflowLabels[currentStatus] || item.status || "New";
        badgeGroup.append(statusBadge, buildSlaBadge(item, item.created_at, isClosed));
        topRow.append(emailEl, badgeGroup);
        card.append(topRow);

        const meta = document.createElement("small");
        const metaParts = [
          item.organization || "",
          "Team size " + (item.team_size ?? "—"),
          item.assignee ? "Assigned: " + item.assignee : "",
          new Date(item.created_at).toLocaleString(),
        ].filter(Boolean);
        meta.textContent = metaParts.join(" · ");
        card.append(meta);

        const applicantDiv = document.createElement("div");
        applicantDiv.textContent = `${item.name || "Applicant"} · Request ${item.id}`;
        card.append(applicantDiv);

        const msgP = document.createElement("p");
        msgP.className = "whitespace-pre-wrap";
        msgP.textContent = item.message || "";
        card.append(msgP);

        const existingInternal = item.internal_note || item.internal_notes || "";
        if (existingInternal) {
          card.append(
            createInternalNoteBox(
              "Internal only — never shown to user",
              typeof existingInternal === "string"
                ? existingInternal
                : JSON.stringify(existingInternal),
            ),
          );
        }

        if (allowManage) {
          const details = document.createElement("details");
          const summary = document.createElement("summary");
          summary.textContent = "Review inquiry";
          details.append(summary);

          if (item.response) {
            const lastResp = document.createElement("div");
            lastResp.className = "sub whitespace-pre-wrap";
            lastResp.textContent = "Last response · " + item.response;
            details.append(lastResp);
          }

          const editor = document.createElement("form");
          const row = document.createElement("div");
          row.className = "actions";

          const statusLabel = document.createElement("label");
          statusLabel.textContent = "Status";
          const statusSelect = document.createElement("select");
          statusSelect.name = "status";
          for (const [val, label] of Object.entries(inquiryWorkflowLabels)) {
            const opt = document.createElement("option");
            opt.value = val;
            opt.textContent = label;
            if (val === currentStatus) opt.selected = true;
            statusSelect.append(opt);
          }
          statusLabel.append(statusSelect);

          const assigneeLabel = document.createElement("label");
          assigneeLabel.textContent = "Assignee";
          const assigneeInput = document.createElement("input");
          assigneeInput.type = "text";
          assigneeInput.name = "assignee";
          assigneeInput.setAttribute("list", "adminInquiryAssignees");
          assigneeInput.maxLength = 200;
          assigneeInput.placeholder = "Unassigned";
          assigneeInput.value = item.assignee || "";
          assigneeLabel.append(assigneeInput);

          row.append(statusLabel, assigneeLabel);
          editor.append(row);

          const replyLabel = document.createElement("label");
          replyLabel.textContent = "In-app reply";
          const replyArea = document.createElement("textarea");
          replyArea.name = "response";
          replyArea.maxLength = 1500;
          replyArea.rows = 3;
          replyLabel.append(replyArea);

          if (templates.length) {
            const tplRow = document.createElement("div");
            tplRow.className = "actions admin-canned-picker";
            const tplSelect = document.createElement("select");
            tplSelect.setAttribute("aria-label", "Reply template");
            const defaultOpt = document.createElement("option");
            defaultOpt.value = "";
            defaultOpt.textContent = "Insert reply template…";
            tplSelect.append(defaultOpt);
            for (const tpl of templates) {
              const opt = document.createElement("option");
              opt.value = tpl.body || tpl.content || tpl.text || "";
              opt.textContent = tpl.title || tpl.name || "Template";
              tplSelect.append(opt);
            }
            const tplBtn = document.createElement("button");
            tplBtn.type = "button";
            tplBtn.textContent = "Insert template";
            tplBtn.onclick = () => {
              if (!tplSelect.value) return;
              const filled = tplSelect.value
                .replaceAll("{{name}}", item.name || "there")
                .replaceAll("{{organization}}", item.organization || "your team")
                .replaceAll("{{team_size}}", String(item.team_size ?? ""));
              replyArea.value = replyArea.value
                ? replyArea.value + "\n\n" + filled
                : filled;
              replyArea.focus();
            };
            tplRow.append(tplSelect, tplBtn);
            editor.append(tplRow);
          }

          editor.append(replyLabel);

          const hint = document.createElement("small");
          hint.textContent =
            "Choose Need info to request more details. Approval leaves access unchanged unless you use Approve & grant Business.";
          editor.append(hint);

          const internalBox = createInternalNoteBox("Internal only — never shown to user");
          const internalArea = document.createElement("textarea");
          internalArea.name = "internal_note";
          internalArea.rows = 2;
          internalArea.maxLength = 4000;
          internalArea.placeholder = "Add internal note for admins/sales only…";
          internalBox.append(internalArea);
          editor.append(internalBox);

          const btnRow = document.createElement("div");
          btnRow.className = "actions";
          const submitBtn = document.createElement("button");
          submitBtn.type = "submit";
          submitBtn.className = "primary";
          submitBtn.textContent = "Save & notify";
          btnRow.append(submitBtn);
          if (allowGrant && !["converted", "rejected"].includes(currentStatus)) {
            const grantBtn = document.createElement("button");
            grantBtn.type = "button";
            grantBtn.textContent = "Approve & grant Business";
            grantBtn.onclick = () =>
              openApproveGrantModal(item, mask, () => {
                if (card.isConnected) run(() => listInquiries(offset, status, mask));
              });
            btnRow.append(grantBtn);
          }
          editor.append(btnRow);

          editor.onsubmit = (event) => {
            event.preventDefault();
            const response = replyArea.value.trim();
            const next = statusSelect.value;
            const assignee = assigneeInput.value.trim() || null;
            const internalNote = internalArea.value.trim() || null;
            if (next === "need_info" && !response) {
              return notify("Include a question for the applicant.");
            }
            if (
              next === currentStatus &&
              !response &&
              !internalNote &&
              assignee === (item.assignee || null)
            ) {
              return notify("Change status, assignee, reply, or add an internal note.");
            }
            if (
              !confirm(
                `Save ${inquiryWorkflowLabels[next] || next} update for ${maskEmail(item.email, mask)}?`,
              )
            )
              return;
            run(async () => {
              await adminApi(
                "admin/inquiries/" + encodeURIComponent(item.id) + "/workflow",
                "PATCH",
                {
                  workflow_status: next,
                  response: response || null,
                  assigned_to: assignee,
                  internal_note: internalNote,
                },
              );
              if (card.isConnected) await listInquiries(offset, status, mask);
            }, submitBtn);
          };

          details.append(editor);
          card.append(details);
        }

        node.append(card);
      }
      pager(node, offset, 20, more, (next) => listInquiries(next, status, mask));
    } catch (err) {
      setError(node, err?.message || "Could not load Team inquiries.", () =>
        listInquiries(offset, status, mask),
      );
    } finally {
      node.inert = false;
      node.removeAttribute("aria-busy");
    }
  }

  async function listAudit(offset, mask = false, onRows = null) {
    const node = $("auditLog");
    if (!node) return;
    setLoading(node, "Loading activity history…");
    try {
      const params = new URLSearchParams({ offset });
      for (const [key, id] of [
        ["q", "auditQ"],
        ["start", "auditFrom"],
        ["end", "auditTo"],
      ]) {
        if ($(id)?.value) params.set(key, $(id).value.trim());
      }
      const revision = (node.dataset.revision = String(
        Number(node.dataset.revision || 0) + 1,
      ));
      if (onRows) onRows([]);
      const { items, more } = await adminApi("admin/audit?" + params);
      if (node.dataset.revision !== revision) return;
      if (!node.isConnected) return;
      if (onRows) onRows(items);
      if (offset && !items.length) {
        return await listAudit(0, mask, onRows);
      }
      if (!items.length) {
        setEmpty(node, "No admin actions recorded yet.");
        return;
      }
      node.replaceChildren();
      for (const entry of items) {
        const details = entry.details || {};
        const label =
          entry.action === "pro.grant"
            ? "Granted Pro"
            : entry.action === "pro.revoke"
              ? "Revoked Pro"
              : entry.action;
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
    } catch (err) {
      setError(node, err?.message || "Could not load audit log.", () =>
        listAudit(offset, mask, onRows),
      );
    }
  }

  async function loadTeam(mask = false) {
    const node = $("adminTeamList");
    if (!node) return;
    if (!isOwner()) {
      setEmpty(node, "Only team owners can view and manage admin roles.");
      return;
    }
    setLoading(node, "Loading admin team…");
    try {
      const res = await adminApi("admin/team");
      if (!node.isConnected) return;
      const items = Array.isArray(res) ? res : res?.items || [];
      if (!items.length) {
        setEmpty(node, "No administrators found.");
        return;
      }
      node.replaceChildren();
      const table = document.createElement("table");
      table.className = "admin-table";
      table.innerHTML =
        "<thead><tr><th>Member</th><th>Role</th><th>MFA</th><th>Actions</th></tr></thead>";
      const tbody = document.createElement("tbody");
      const roleChoices = Array.isArray(res?.available_roles) && res.available_roles.length
        ? res.available_roles
        : ["owner", "admin", "support", "finance", "auditor", "viewer"];

      for (const member of items) {
        const tr = document.createElement("tr");
        const uid = member.id || member.uid || member.user_id;
        const shownEmail = maskEmail(member.email, mask);
        const memberRole = member.admin_role || member.role || "viewer";

        const tdMember = document.createElement("td");
        const strong = document.createElement("strong");
        strong.textContent = member.name || shownEmail;
        const small = document.createElement("small");
        small.className = "admin-cell-sub";
        small.textContent = shownEmail;
        tdMember.append(strong, small);

        const tdRole = document.createElement("td");
        const badge = document.createElement("span");
        badge.className = "badge";
        badge.textContent = adminRoleLabels[memberRole] || memberRole;
        tdRole.append(badge);

        const tdMfa = document.createElement("td");
        const mfaBadge = document.createElement("span");
        const mfaOn = Boolean(member.mfa_enabled);
        mfaBadge.className = "badge " + (mfaOn ? "ready" : "pending");
        mfaBadge.textContent = mfaOn ? "Enabled" : "Off";
        tdMfa.append(mfaBadge);

        const tdActions = document.createElement("td");
        const isSelf = uid === me?.id || member.email === me?.email;
        if (isSelf) {
          const selfNote = document.createElement("small");
          selfNote.textContent = "Current account";
          tdActions.append(selfNote);
        } else {
          const wrap = document.createElement("div");
          wrap.className = "actions";
          const select = document.createElement("select");
          select.setAttribute("aria-label", "Admin role for " + shownEmail);
          for (const rc of roleChoices) {
            const opt = document.createElement("option");
            opt.value = rc;
            opt.textContent = adminRoleLabels[rc] || rc;
            opt.selected = rc === memberRole;
            select.append(opt);
          }
          const saveBtn = document.createElement("button");
          saveBtn.type = "button";
          saveBtn.textContent = "Update role";
          saveBtn.onclick = () =>
            run(async () => {
              const nextRole = select.value;
              if (nextRole === memberRole) {
                notify("Choose a different role to update.");
                return;
              }
              if (
                !confirm(
                  `Change ${shownEmail} from ${adminRoleLabels[memberRole] || memberRole} to ${adminRoleLabels[nextRole] || nextRole}?`,
                )
              )
                return;
              await adminApi(
                "admin/team/" + encodeURIComponent(uid) + "/role",
                "PATCH",
                { admin_role: nextRole },
              );
              notify("Admin role updated.");
              if (node.isConnected) await loadTeam(mask);
            }, saveBtn);
          wrap.append(select, saveBtn);
          tdActions.append(wrap);
        }

        tr.append(tdMember, tdRole, tdMfa, tdActions);
        tbody.append(tr);
      }
      table.append(tbody);
      node.append(table);
    } catch (err) {
      setError(node, err?.message || "Could not load admin team.", () =>
        loadTeam(mask),
      );
    }
  }

  async function loadTeamSessions(mask = false) {
    const card = $("adminTeamSessionsCard");
    const node = $("adminTeamSessionsList");
    if (!card || !node) return;
    if (!isOwner()) {
      card.hidden = true;
      node.replaceChildren();
      return;
    }
    card.hidden = false;
    setLoading(node, "Loading active admin sessions…");
    try {
      const res = await adminApi("admin/team/sessions");
      if (!node.isConnected) return;
      const items = Array.isArray(res) ? res : res?.items || res?.sessions || [];
      if (!items.length) {
        setEmpty(node, "No active admin sessions found.");
        return;
      }
      node.replaceChildren();
      const table = document.createElement("table");
      table.className = "admin-table admin-sessions-table";
      const thead = document.createElement("thead");
      const headRow = document.createElement("tr");
      for (const col of [
        "Admin",
        "Role",
        "Device / Label",
        "IP hint",
        "Last active",
        "Actions",
      ]) {
        const th = document.createElement("th");
        th.textContent = col;
        headRow.append(th);
      }
      thead.append(headRow);
      const tbody = document.createElement("tbody");

      for (const sess of items) {
        const tr = document.createElement("tr");
        const sid = sess.sid || sess.id || sess.session_id || "";
        const shownEmail = maskEmail(sess.email || sess.admin_email || "", mask);
        const roleKey = sess.admin_role || sess.role || "viewer";
        const isCurrent = Boolean(sess.is_current || sess.current);

        const tdAdmin = document.createElement("td");
        const strong = document.createElement("strong");
        strong.textContent = sess.name || sess.admin_name || shownEmail || "Admin";
        tdAdmin.append(strong);
        if (shownEmail) {
          const small = document.createElement("small");
          small.className = "admin-cell-sub";
          small.textContent = shownEmail;
          tdAdmin.append(small);
        }

        const tdRole = document.createElement("td");
        const roleBadge = document.createElement("span");
        roleBadge.className = "badge";
        roleBadge.textContent = adminRoleLabels[roleKey] || roleKey;
        tdRole.append(roleBadge);

        const tdDevice = document.createElement("td");
        tdDevice.textContent =
          sess.device ||
          sess.label ||
          sess.device_label ||
          sess.user_agent_label ||
          sess.user_agent ||
          "—";

        const tdIp = document.createElement("td");
        tdIp.textContent = sess.ip_hint || sess.ip || "—";

        const tdActive = document.createElement("td");
        tdActive.textContent = formatShortDateTime(
          sess.last_active_at || sess.last_active || sess.updated_at || sess.created_at,
        );

        const tdActions = document.createElement("td");
        const actionsWrap = document.createElement("div");
        actionsWrap.className = "actions";
        if (isCurrent) {
          const curBadge = document.createElement("span");
          curBadge.className = "badge admin-current-badge";
          curBadge.textContent = "Current";
          actionsWrap.append(curBadge);
        }
        if (sid && !isCurrent) {
          const revokeBtn = document.createElement("button");
          revokeBtn.type = "button";
          revokeBtn.className = "danger";
          revokeBtn.textContent = "Revoke";
          revokeBtn.onclick = () =>
            run(async () => {
              const targetLabel = shownEmail || sess.name || "this administrator";
              if (
                !confirm(
                  `Revoke active session for ${targetLabel}? They will be signed out immediately.`,
                )
              ) {
                return;
              }
              await adminApi(
                "admin/team/sessions/" + encodeURIComponent(sid),
                "DELETE",
              );
              notify("Admin session revoked.");
              if (node.isConnected) await loadTeamSessions(mask);
            }, revokeBtn);
          actionsWrap.append(revokeBtn);
        }
        tdActions.append(actionsWrap);

        tr.append(tdAdmin, tdRole, tdDevice, tdIp, tdActive, tdActions);
        tbody.append(tr);
      }

      table.append(thead, tbody);
      node.append(table);
    } catch (err) {
      setError(
        node,
        err?.message || "Could not load active admin sessions.",
        () => loadTeamSessions(mask),
      );
    }
  }

  function makeCopyButton(value, label) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.textContent = label || "Copy";
    btn.onclick = async () => {
      try {
        await navigator.clipboard.writeText(value);
        notify("Copied to clipboard.");
      } catch {
        notify("Copy failed. Select and copy manually.");
      }
    };
    return btn;
  }

  async function loadMfaSettings(enrollment = null) {
    const body = $("adminMfaBody");
    if (!body) return;
    setLoading(body, "Loading security settings…");
    try {
      const status = await adminApi("admin/mfa/status");
      if (!body.isConnected) return;
      const enabled = Boolean(status?.enabled || status?.mfa_enabled);
      mfaEnabledCache = enabled;
      body.replaceChildren();

      const card = document.createElement("section");
      card.className = "panel admin-mfa-card";

      const head = document.createElement("div");
      head.className = "row";
      const h2 = document.createElement("h2");
      h2.textContent = "Two-factor authentication (MFA)";
      const badge = document.createElement("span");
      badge.className = "badge " + (enabled ? "ready" : "pending");
      badge.textContent = enabled ? "Enabled" : "Not enabled";
      head.append(h2, badge);
      card.append(head);

      const copy = document.createElement("p");
      copy.className = "sub";
      copy.textContent = enabled
        ? "Your admin account is protected with an authenticator app."
        : "Protect your admin account by enrolling an authenticator app (TOTP).";
      card.append(copy);

      if (typeof status?.recovery_codes_remaining === "number" && enabled) {
        const rem = document.createElement("p");
        rem.textContent =
          "Recovery codes remaining: " + status.recovery_codes_remaining;
        card.append(rem);
      }

      if (enrollment) {
        const setupBox = document.createElement("div");
        setupBox.className = "admin-mfa-setup";

        const warning = document.createElement("p");
        warning.className = "admin-mfa-warning";
        warning.textContent =
          "Save this setup key and recovery codes now. They are shown only once.";
        setupBox.append(warning);

        const secretVal = enrollment.secret || enrollment.manual_key || "";
        if (secretVal) {
          const secretRow = document.createElement("div");
          secretRow.className = "admin-mfa-secret-row";
          const codeEl = document.createElement("code");
          codeEl.className = "admin-mfa-secret";
          codeEl.textContent = secretVal;
          secretRow.append(codeEl, makeCopyButton(secretVal, "Copy key"));
          setupBox.append(secretRow);
        }

        const codes = Array.isArray(enrollment.recovery_codes)
          ? enrollment.recovery_codes
          : [];
        if (codes.length) {
          const codesHeading = document.createElement("h3");
          codesHeading.textContent = "Recovery codes";
          const grid = document.createElement("ul");
          grid.className = "admin-recovery-grid";
          for (const rc of codes) {
            const li = document.createElement("li");
            const rcCode = document.createElement("code");
            rcCode.textContent = rc;
            li.append(rcCode);
            grid.append(li);
          }
          setupBox.append(
            codesHeading,
            grid,
            makeCopyButton(codes.join("\n"), "Copy all recovery codes"),
          );
        }

        const verifyForm = document.createElement("form");
        verifyForm.className = "actions admin-mfa-verify-form";
        const label = document.createElement("label");
        label.textContent = "Verification code";
        const input = document.createElement("input");
        input.type = "text";
        input.name = "code";
        input.inputMode = "numeric";
        input.autocomplete = "one-time-code";
        input.required = true;
        input.maxLength = 12;
        input.placeholder = "6-digit code";
        label.append(input);
        const submit = document.createElement("button");
        submit.type = "submit";
        submit.className = "primary";
        submit.textContent = "Verify and enable MFA";
        verifyForm.append(label, submit);
        verifyForm.onsubmit = (e) => {
          e.preventDefault();
          run(async () => {
            await adminApi("admin/mfa/verify", "POST", {
              code: input.value.trim(),
            });
            notify("MFA enabled for your admin account.");
            mfaEnabledCache = true;
            await loadMfaSettings(null);
          }, submit);
        };
        setupBox.append(verifyForm);
        card.append(setupBox);
      }

      const actions = document.createElement("div");
      actions.className = "actions";
      if (!enabled && !enrollment) {
        const enrollBtn = document.createElement("button");
        enrollBtn.type = "button";
        enrollBtn.className = "primary";
        enrollBtn.textContent = "Enroll MFA";
        enrollBtn.onclick = () =>
          run(async () => {
            const data = await adminApi("admin/mfa/enroll", "POST");
            await loadMfaSettings(data);
          }, enrollBtn);
        actions.append(enrollBtn);
      } else if (enabled) {
        const verifyForm = document.createElement("form");
        verifyForm.className = "actions admin-mfa-verify-form";
        const label = document.createElement("label");
        label.textContent = "Test code";
        const input = document.createElement("input");
        input.type = "text";
        input.name = "code";
        input.inputMode = "numeric";
        input.autocomplete = "one-time-code";
        input.required = true;
        input.maxLength = 12;
        input.placeholder = "6-digit code";
        label.append(input);
        const verifyBtn = document.createElement("button");
        verifyBtn.type = "submit";
        verifyBtn.textContent = "Verify code";
        verifyForm.append(label, verifyBtn);
        verifyForm.onsubmit = (e) => {
          e.preventDefault();
          run(async () => {
            await adminApi("admin/mfa/verify", "POST", {
              code: input.value.trim(),
            });
            notify("Authenticator code verified.");
            input.value = "";
          }, verifyBtn);
        };
        card.append(verifyForm);

        const disableBtn = document.createElement("button");
        disableBtn.type = "button";
        disableBtn.className = "danger";
        disableBtn.textContent = "Disable MFA";
        disableBtn.onclick = () =>
          run(async () => {
            if (
              !confirm(
                "Disable two-factor authentication for your admin account?",
              )
            )
              return;
            await adminApi("admin/mfa/disable", "POST");
            notify("MFA disabled.");
            mfaEnabledCache = false;
            await loadMfaSettings(null);
          }, disableBtn);
        actions.append(disableBtn);
      }

      if (actions.childElementCount) card.append(actions);
      body.append(card);
    } catch (err) {
      if (!body.isConnected) return;
      setError(body, err?.message || "Could not load MFA status.", () =>
        loadMfaSettings(null),
      );
    }
  }

  window.DocuMindAdmin = {
    open,
    search: adminSearch,
    loadNotifications: loadAdminNotifications,
    startPolling,
    stopPolling,
  };
})();
