"use strict";

(function () {
  const byId = (id) => document.getElementById(id);

  const refreshBtn = byId("statusRefresh");
  const dotEl = byId("statusDot");
  const overallEl = byId("statusOverall");
  const badgeEl = byId("statusBadge");
  const messageEl = byId("statusMessage");
  const apiEl = byId("statusApi");
  const dbEl = byId("statusDb");
  const versionEl = byId("statusVersion");
  const timestampEl = byId("statusTimestamp");
  const errorBox = byId("statusError");
  const errorText = byId("statusErrorText");

  function formatStatusLabel(value) {
    const raw = String(value || "").trim();
    if (!raw) return "Unknown";
    return raw.charAt(0).toUpperCase() + raw.slice(1).replaceAll("_", " ");
  }

  function classifyState(value) {
    const norm = String(value || "").trim().toLowerCase();
    if (["ok", "operational", "healthy", "up", "online"].includes(norm)) {
      return "ok";
    }
    if (["degraded", "partial", "warning", "maintenance"].includes(norm)) {
      return "degraded";
    }
    if (["down", "error", "unhealthy", "offline", "outage"].includes(norm)) {
      return "down";
    }
    return "unknown";
  }

  function formatTimestamp(value) {
    if (!value) return new Date().toLocaleString();
    const d = new Date(value);
    if (Number.isNaN(d.getTime())) return String(value);
    return d.toLocaleString();
  }

  function extractComponentState(data, key) {
    const direct = data?.[key];
    if (typeof direct === "string") return direct;
    if (direct && typeof direct === "object") {
      return direct.status || direct.state || (direct.ok === true ? "ok" : direct.ok === false ? "down" : "unknown");
    }
    const nested = data?.components?.[key] || data?.checks?.[key] || data?.services?.[key];
    if (typeof nested === "string") return nested;
    if (nested && typeof nested === "object") {
      return nested.status || nested.state || (nested.ok === true ? "ok" : nested.ok === false ? "down" : "unknown");
    }
    if (key === "api" && data?.status) return data.status;
    return "unknown";
  }

  function setIndicator(state, badgeText) {
    dotEl.className = "status-dot is-" + state;
    badgeEl.className = "badge status-badge is-" + state;
    badgeEl.textContent = badgeText;
  }

  function setLoading() {
    refreshBtn.disabled = true;
    refreshBtn.textContent = "Refreshing…";
    errorBox.hidden = true;
    setIndicator("loading", "Loading");
    overallEl.textContent = "Checking service status…";
    messageEl.textContent = "Fetching current status from the API…";
  }

  function renderSuccess(data) {
    const overallRaw = data?.status || data?.overall || data?.state;
    const overallState = classifyState(overallRaw);
    if (overallState === "unknown") throw new Error("Unrecognized service response.");
    const overallLabel = formatStatusLabel(overallRaw);

    const apiRaw = extractComponentState(data, "api");
    const dbRaw = extractComponentState(data, "database") !== "unknown"
      ? extractComponentState(data, "database")
      : extractComponentState(data, "db");

    const version = data?.version || data?.app_version || "—";
    const ts = data?.timestamp || data?.checked_at || data?.updated_at || new Date().toISOString();

    if (overallState === "ok" && [apiRaw, dbRaw].some(x => classifyState(x) !== "ok")) {
      throw new Error("Incomplete service checks.");
    }
    setIndicator(overallState, overallLabel);
    if (overallState === "ok") {
      overallEl.textContent = "All monitored systems are operational";
      messageEl.textContent = "Core API and database checks completed normally.";
    } else if (overallState === "degraded") {
      overallEl.textContent = "Some systems are experiencing degraded performance";
      messageEl.textContent = data?.message || "One or more components reported a warning state.";
    } else {
      overallEl.textContent = "Service status: " + overallLabel;
      messageEl.textContent = data?.message || "Please check back shortly or retry refreshing.";
    }

    apiEl.textContent = formatStatusLabel(apiRaw);
    dbEl.textContent = formatStatusLabel(dbRaw);
    versionEl.textContent = String(version);
    timestampEl.textContent = formatTimestamp(ts);
    errorBox.hidden = true;
  }

  function renderError(err) {
    setIndicator("down", "Unavailable");
    overallEl.textContent = "Status check failed";
    messageEl.textContent = "Could not retrieve a valid response from the status endpoint.";
    apiEl.textContent = "Unavailable";
    dbEl.textContent = "Unknown";
    versionEl.textContent = "—";
    timestampEl.textContent = new Date().toLocaleString();
    errorBox.hidden = false;
    errorText.textContent = err?.message || "Network error while checking service status.";
  }

  async function loadStatus() {
    setLoading();
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 8000);
    try {
      const res = await fetch("/api/v1/status", {
        signal: controller.signal,
        cache: "no-store",
        headers: { Accept: "application/json" },
      });
      if (!res.ok) {
        throw new Error("Status endpoint returned HTTP " + res.status + ".");
      }
      const data = await res.json();
      renderSuccess(data);
    } catch (err) {
      renderError(new Error(controller.signal.aborted ? "The status check timed out." : "Please retry in a moment."));
    } finally {
      clearTimeout(timeout);
      refreshBtn.disabled = false;
      refreshBtn.textContent = "Refresh";
    }
  }

  if (refreshBtn) {
    refreshBtn.addEventListener("click", loadStatus);
  }
  loadStatus();
})();
