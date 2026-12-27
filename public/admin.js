(function () {
  "use strict";

  const inquiryStates = [
    "New",
    "Under review",
    "Awaiting response",
    "Approved",
    "Rejected",
    "Resolved",
  ];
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

  function renderBusinessOverview(initial) {
    const box = $("businessMetrics");
    const accounts = $("newAccounts");
    const activity = $("recentActions");
    const range = $("rangeDays");
    const start = $("rangeStart"),
      end = $("rangeEnd");
    const bar = (label, value, total) => `<div class="business-bar">
      <span>${esc(label)}</span>
      <progress aria-label="${esc(label)}" value="${Number(value)}" max="${Math.max(1, total)}"></progress>
      <b>${Number(value)}</b></div>`;
    function draw(data) {
      if (!box.isConnected) return;
      const growth = data.growth || [];
      const peak = Math.max(1, ...growth.map((row) => Number(row.count)));
      box.innerHTML =
        stats([
          ["Registered users", data.users],
          ["Last active in period", data.active],
          ["New registrations", data.new_users],
          ["Open inquiries", data.open_inquiries],
          ["Open tickets", data.open_tickets],
        ]) +
        `<div class="business-grid">
          <section class="panel"><h2>Registrations</h2>
            <div class="business-trend">${growth.map((row) => bar(row.date, row.count, peak)).join("") || "No registrations in this period."}</div>
          </section>
          <section class="panel"><h2>Current plans</h2>
            ${bar("Free", data.free, data.users)}${bar("Pro", data.pro, data.users)}${bar("Business", data.business, data.users)}
          </section>
        </div>`;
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
    draw(initial);
    range.onchange = () => {
      for (const input of [start, end]) {
        input.disabled = input.parentElement.hidden = range.value !== "custom";
      }
    };
    form("businessRange", async () => {
      if (range.value === "custom" && end.value < start.value) {
        return notify("Choose an end date on or after the start.");
      }
      const params =
        range.value === "custom"
          ? { start: start.value, end: end.value }
          : { days: range.value };
      draw(await adminApi("admin/overview?" + new URLSearchParams(params)));
    });
    run(async () => {
      try {
        const { items } = await adminApi("admin/audit?offset=0");
        if (!activity.isConnected) return;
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
    const view = ++viewVersion;
    const data =
      section === "Dashboard"
        ? await adminApi("admin/overview?days=30")
        : {};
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
          <div id="users" class="admin-table-wrap" aria-live="polite"></div></section>
        <section id="adminInquiries"><h2>Team Plan Inquiries <span class="badge" id="openInquiryCount">${openCount} open</span></h2>
          <form id="inquirySearch" class="actions">
            <label>Search inquiries<input type="search" id="inquiryQuery" maxlength="320"></label>
            <label for="inquiryFilter">Show</label>
            <select id="inquiryFilter">
              <option value="open" selected>Open</option>
              <option value="handled">Handled</option>
              <option value="all">All</option>
              ${inquiryStates.map((s) => `<option>${s}</option>`).join("")}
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
              <h2>Proposed Plan Matrix</h2>
              <span class="badge admin-proposal-badge">Proposal Only · Not Enforced</span>
            </div>
            <div id="subscriptionMatrixBody" aria-live="polite"></div>
          </div>
        </section>
        <section id="adminTeam">
          <p class="sub">Manage administrator roles for your team. Only owners can assign or change roles.</p>
          <div id="adminTeamList" class="admin-table-wrap" aria-live="polite"></div>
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

    if (section === "Dashboard") renderBusinessOverview(data);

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
      if (section === "Team & roles") return loadTeam(maskEmails);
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

  async function listUsers(offset, query, mask = false, onAuditRows = null) {
    const node = $("users");
    setLoading(node, "Loading users…");
    $("userSearch").inert = true;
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
      if (!items.length) {
        setEmpty(node, "No matching users.");
        return;
      }
      node.replaceChildren();
      const allowEdit = canEditUsers();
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
        card.append(info, btnWrap);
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

  async function loadAdminTickets(mask = false, offset = 0) {
    const node = $("ticketsList");
    const params = new URLSearchParams(new FormData($("ticketSearch")));
    params.set("offset", offset);
    const draw = (n) => loadAdminTickets(mask, n);
    setLoading(node, "Loading tickets…");
    try {
      const { items, more } = await adminApi("admin/tickets?" + params);
      if (!node.isConnected) return;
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
        card.innerHTML = `<div class="row"><strong>${esc(t.subject)}</strong>
            <span class="badge admin-ticket-badge is-${esc(t.status)}">${esc(supportStatuses[t.status])}</span></div>
          <small>${esc(maskEmail(t.user_email, mask))} · ${esc(t.category)} · ${esc(supportPriorities[t.priority])} priority · ${new Date(t.created_at).toLocaleString()}</small>
          <p class="whitespace-pre-wrap">${esc(t.message)}</p>
          ${t.admin_note ? `<p class="whitespace-pre-wrap"><strong>Latest support reply</strong><br>${esc(t.admin_note)}</p>` : ""}
          <details><summary>Conversation history</summary><div aria-live="polite"></div></details>
          ${allowReply ? `<form>
            <div class="actions">
              <label>Status<select name="status">${supportOptions(supportStatuses, t.status)}</select></label>
              <label>Priority<select name="priority">${supportOptions(supportPriorities, t.priority)}</select></label></div>
            <label>Reply to user (optional)<textarea name="message" maxlength="4000" rows="2"></textarea></label>
            <div class="actions"><button class="primary" type="submit">Update ticket</button></div></form>` : ""}`;
        node.append(card);
        const details = card.querySelector("details");
        const history = details.querySelector("div");
        async function thread(before) {
          const { items, more } = await adminApi(
            path + "/replies" + (before ? "?before=" + before : ""),
          );
          history.querySelector("button")?.remove();
          if (!before) {
            history.textContent = items.length ? "" : "No further replies.";
          }
          for (const reply of items.reverse()) {
            const p = document.createElement("p");
            p.className = "whitespace-pre-wrap";
            p.textContent =
              (reply.from_admin ? "Support" : "User") +
              " · " +
              new Date(reply.created_at).toLocaleString() +
              "\n" +
              reply.message;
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
            run(() =>
              thread().catch((err) => {
                history.textContent = err.message;
              }),
            );
          }
        };
        const editor = card.querySelector("form");
        if (!editor) continue;
        editor.onsubmit = (e) => {
          e.preventDefault();
          const { message, status, priority } = Object.fromEntries(
            new FormData(editor),
          );
          run(async () => {
            if (
              !confirm(
                message.trim()
                  ? "Send this reply and update the ticket?"
                  : "Update this ticket?",
              )
            )
              return;
            await adminApi("admin/" + path, "PATCH", {
              status,
              priority,
              admin_note: message.trim() || null,
            });
            notify("Ticket updated.");
            if (card.isConnected) await draw(0);
          }, editor.querySelector("button[type=submit]"));
        };
      }
      pager(node, offset, 50, more, draw);
    } catch (error) {
      setError(node, error?.message || "Could not load tickets.", () =>
        draw(offset),
      );
    }
  }

  function editNews(item = {}) {
    const editor = $("newsEditor");
    if (!editor || !canManageAnnouncements()) return;
    const local = (value) => {
      if (!value) return "";
      const date = new Date(value);
      return new Date(date.getTime() - date.getTimezoneOffset() * 60000)
        .toISOString()
        .slice(0, 16);
    };
    editor.innerHTML = `<h2>${item.id ? "Edit announcement" : "New announcement"}</h2>
      <div class="actions"><label>Type<select name="kind">${supportOptions(newsKinds, item.kind)}</select></label>
        <label>Audience<select name="audience">${supportOptions({ All: "All users", Free: "Free", Pro: "Pro", Business: "Business" }, item.audience)}</select></label></div>
      <label>Title<input name="title" maxlength="140" required value="${esc(item.title)}"></label>
      <label>Message<textarea name="body" rows="4" maxlength="4000" required>${esc(item.body)}</textarea></label>
      <div class="actions"><label>Publication<select name="action">${supportOptions({ draft: "Save draft", publish: "Publish now", schedule: "Schedule" }, item.status === "Scheduled" ? "schedule" : item.status === "Published" ? "publish" : "draft")}</select></label>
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
      editor.querySelector("article p").textContent =
        fields.title.value + "\n" + fields.body.value;
      editor.querySelector("button").textContent =
        fields.action.selectedOptions[0].textContent;
    };
    editor.oninput();
    if (item.id) editor.querySelector("button[type=button]").onclick = () => editNews();
    form("newsEditor", async () => {
      const data = Object.fromEntries(new FormData(editor));
      data.publish_at =
        data.action === "schedule" ? new Date(data.publish_at).toISOString() : null;
      data.expires_at = data.expires_at
        ? new Date(data.expires_at).toISOString()
        : null;
      if (
        !confirm(
          fields.action.selectedOptions[0].textContent +
            " · " +
            fields.audience.selectedOptions[0].textContent +
            "?",
        )
      )
        return;
      await adminApi(
        "admin/announcements" + (item.id ? "/" + encodeURIComponent(item.id) : ""),
        item.id ? "PATCH" : "POST",
        data,
      );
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
      const { items, more } = await adminApi("admin/announcements?offset=" + offset);
      if (!list.isConnected) return;
      if (!items.length) {
        setEmpty(list, "No announcements yet.");
        return;
      }
      list.replaceChildren();
      const allowEdit = canManageAnnouncements();
      for (const n of items) {
        const article = document.createElement("article");
        article.className = "panel break-words";
        article.innerHTML = `<div class="row"><strong>${esc(n.title)}</strong><span class="badge">${esc(n.status)}</span></div>
          <small>${esc(newsKinds[n.kind])} · ${esc(n.audience)}${n.publish_at ? " · " + new Date(n.publish_at).toLocaleString() : ""}
          ${n.expires_at ? " · Expires " + new Date(n.expires_at).toLocaleString() : ""}</small>
          <p class="whitespace-pre-wrap">${esc(n.body)}</p>`;
        if (!n.archived && allowEdit) {
          const actions = document.createElement("div");
          actions.className = "actions";
          actions.innerHTML = "<button>Edit</button><button>Archive</button>";
          actions.firstChild.onclick = () => {
            editNews(n);
            $("newsEditor").elements.title.focus();
          };
          actions.lastChild.onclick = () =>
            run(async () => {
              if (
                !confirm(
                  "Archive this announcement and remove it from notification centers?",
                )
              )
                return;
              await adminApi(
                "admin/announcements/" + encodeURIComponent(n.id) + "/archive",
                "POST",
              );
              if (list.isConnected) {
                editNews();
                await Promise.all([listNews(offset), loadAdminNotifications()]);
              }
            }, actions.lastChild);
          article.append(actions);
        }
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

  async function loadSubscriptionMatrix(mask = false) {
    const body = $("subscriptionMatrixBody");
    setLoading(body, "Loading plan matrix…");
    try {
      const { items } = await adminApi("admin/plans");
      if (!body.isConnected) return;
      body.innerHTML =
        "<p>Review proposed prices, allowances and features. Saving a draft leaves customer access and billing unchanged.</p>";
      const allowEdit = canManagePlans();
      for (const p of items) {
        const row = document.createElement("details");
        const features = [
          "multi_format_import",
          "priority_indexing",
          "branding",
          "audit_exports",
        ];
        row.innerHTML = `<summary>${esc(p.plan)} · ₹${Number(p.price).toLocaleString("en-IN")}/month · ${Number(p.documents)} PDFs · ${p.pages == null ? "Unlimited" : Number(p.pages)} pages per PDF</summary>
          <form><div class="business-grid">
            <label>Monthly price (₹)<input required name="price" type="number" min="${p.plan === "Free" ? 0 : 1}" max="1000000" value="${Number(p.price)}" ${p.plan === "Free" || !allowEdit ? "readonly" : ""}></label>
            <label>PDFs per month<input required name="documents" type="number" min="1" max="1000" value="${Number(p.documents)}" ${!allowEdit ? "readonly" : ""}></label>
            ${p.pages == null ? "<small>Business retains its page policy and processing safeguards.</small>" : `<label>Pages per PDF<input required name="pages" type="number" min="1" max="300" value="${Number(p.pages)}" ${!allowEdit ? "readonly" : ""}></label>`}
            <label>Trial days<input required name="trial_days" type="number" min="1" max="365" value="${Number(p.trial_days)}" ${!allowEdit ? "readonly" : ""}></label>
            ${features.map((k) => `<label><input type="checkbox" name="features" value="${k}" ${p.features.includes(k) ? "checked" : ""} ${!allowEdit ? "disabled" : ""}> ${k.replaceAll("_", " ")}</label>`).join("")}
          </div>${allowEdit ? `<button type="submit">Save ${esc(p.plan)} draft</button>` : ""}</form>`;
        body.append(row);
        if (!allowEdit) continue;
        const editor = row.querySelector("form");
        editor.onsubmit = (event) => {
          event.preventDefault();
          if (!confirm("Save the " + p.plan + " proposal for review?")) return;
          const data = new FormData(editor);
          run(async () => {
            await adminApi("admin/plans/" + encodeURIComponent(p.plan), "PATCH", {
              price: Number(data.get("price")),
              documents: Number(data.get("documents")),
              pages: data.has("pages") ? Number(data.get("pages")) : null,
              trial_days: Number(data.get("trial_days")),
              features: data.getAll("features"),
            });
            notify("Draft saved. Live plans are unchanged.");
            if (body.isConnected) await loadSubscriptionMatrix(mask);
          }, editor.querySelector("button"));
        };
      }
      body.insertAdjacentHTML(
        "beforeend",
        '<h3>Subscription history</h3><button id="adminManageCompBtn">Manage complimentary access</button><div id="subscriptionHistory"></div>',
      );
      if ($("adminManageCompBtn")) {
        $("adminManageCompBtn").onclick = () => run(() => open("Users"));
      }
      const history = body.querySelector("#subscriptionHistory");
      async function page(offset) {
        const { items, more } = await adminApi(
          "admin/subscriptions?offset=" + offset,
        );
        if (!items.length) {
          setEmpty(history, "No subscription history yet.");
          return;
        }
        history.replaceChildren();
        for (const entry of items) {
          const line = document.createElement("div");
          line.className = "item";
          const expiry = entry.expires?.startsWith("9999")
            ? "until revoked"
            : entry.expires
              ? new Date(entry.expires).toLocaleString()
              : "no expiry recorded";
          line.textContent = [
            maskEmail(entry.email, mask),
            entry.plan,
            entry.complimentary ? "Complimentary" : "Standard",
            entry.status,
            new Date(entry.started).toLocaleString() + " – " + expiry,
          ].join(" · ");
          history.append(line);
        }
        pager(history, offset, 20, more, page);
      }
      await page(0);
    } catch (err) {
      if (body.isConnected) {
        setError(body, err?.message || "Unable to load plan details.", () =>
          loadSubscriptionMatrix(mask),
        );
      }
    }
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
      const { items, more, open_count } = await adminApi(
        "admin/inquiries?" + params,
      );
      if (!node.isConnected) return;
      if ($("openInquiryCount") && typeof open_count === "number") {
        $("openInquiryCount").textContent = open_count + " open";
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
        const card = document.createElement("article");
        card.innerHTML = `<div class="row">
          <strong>${esc(maskEmail(item.email, mask))}</strong>
          <small>${esc(new Date(item.created_at).toLocaleString())}</small>
        </div>
        <small>${item.organization ? esc(item.organization) + " · " : ""}Team size ${esc(item.team_size)}</small>
        <div>${esc(item.name || "Applicant")} · Request ${esc(item.id)}</div>
        <p>${esc(item.message)}</p>
        <span class="badge">${esc(item.status)}</span>
        ${allowManage ? `<details><summary>Review inquiry</summary>
          ${item.response ? `<div>Last response · ${esc(item.response)}</div>` : ""}
          <form>
            <label>Status<select name="status">${inquiryStates.map((s) => `<option ${s === item.status ? "selected" : ""}>${s}</option>`).join("")}</select></label>
            <label>In-app reply<textarea name="response" maxlength="1500"></textarea></label>
            <small>Choose Awaiting response to request more information. Approval leaves access unchanged.</small>
            <button type="submit">Notify applicant</button>
          </form>
          ${allowGrant ? '<button type="button">Grant Business separately</button>' : ""}
        </details>` : ""}`;
        const editor = card.querySelector("form");
        if (editor) {
          editor.onsubmit = (event) => {
            event.preventDefault();
            const response = editor.elements.response.value.trim();
            const next = editor.elements.status.value;
            if (next === "Awaiting response" && !response) {
              return notify("Include a question for the applicant.");
            }
            if (next === item.status && !response) {
              return notify("Change status or enter a reply.");
            }
            if (
              !confirm(`Send the ${next} update to ${maskEmail(item.email, mask)}?`)
            )
              return;
            run(async () => {
              await adminApi(
                "admin/inquiries/" + encodeURIComponent(item.id),
                "PATCH",
                { status: next, response },
              );
              if (card.isConnected) await listInquiries(offset, status, mask);
            }, editor.querySelector("button"));
          };
        }
        const grant = card.querySelector('button[type="button"]');
        if (grant) {
          grant.onclick = () =>
            run(async () => {
              if (
                !confirm(
                  `Grant complimentary Business until revoked for ${maskEmail(item.email, mask)}? Only Free accounts qualify here.`,
                )
              )
                return;
              await adminApi(
                "admin/users/" + encodeURIComponent(item.user_id) + "/access",
                "PATCH",
                { plan: "Business", expected: "Free" },
              );
              notify("Business granted. Inquiry status is unchanged.");
            }, grant);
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
