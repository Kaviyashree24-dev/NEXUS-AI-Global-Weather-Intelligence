/* NEXUS AI REST API Client (with Bearer token auth) */
const NexusAPI = {
  getToken() {
    try { return localStorage.getItem("nexus_token") || ""; } catch (_) { return ""; }
  },
  setToken(token) {
    try {
      if (token) localStorage.setItem("nexus_token", token);
      else localStorage.removeItem("nexus_token");
    } catch (_) {}
  },

  async _fetchJson(url, options = {}) {
    const headers = { ...(options.headers || {}) };
    if (options.body) headers["Content-Type"] = "application/json";
    const token = this.getToken();
    if (token) headers["Authorization"] = `Bearer ${token}`;

    const resp = await fetch(url, { credentials: "same-origin", ...options, headers });
    if (!resp.ok) {
      let detail = `HTTP ${resp.status}`;
      try {
        const body = await resp.json();
        detail = body.detail || detail;
      } catch (_) {}
      const err = new Error(detail);
      err.status = resp.status;
      throw err;
    }
    return resp.json();
  },

  // Health & Cities
  health() { return this._fetchJson("/api/health"); },
  curatedCities() { return this._fetchJson("/api/cities/curated"); },
  searchCities(q) { return this._fetchJson(`/api/cities/search?q=${encodeURIComponent(q)}`); },

  // Weather & NASA POWER
  globalSnapshot() { return this._fetchJson("/api/weather/global"); },
  liveWeather(city, refresh = false) {
    const p = new URLSearchParams({ lat: city.latitude, lon: city.longitude, name: city.name, country: city.country || "", refresh: String(refresh) });
    return this._fetchJson(`/api/weather/live?${p}`);
  },
  nasaPower(city, days = 14) {
    const p = new URLSearchParams({ lat: city.latitude, lon: city.longitude, days });
    return this._fetchJson(`/api/weather/nasa-power?${p}`);
  },
  tsunamiFeed(refresh = false) {
    return this._fetchJson(`/api/hazards/tsunami?refresh=${String(refresh)}`);
  },
  earlyWarnings(city, refresh = false) {
    const p = new URLSearchParams({ lat: city.latitude, lon: city.longitude, name: city.name, country: city.country || "", refresh: String(refresh) });
    return this._fetchJson(`/api/alerts/early-warnings?${p}`);
  },

  // ML & What-if
  runForecast(city, target = "temperature", horizonDays = 7, years = 4) {
    return this._fetchJson("/api/ml/forecast", {
      method: "POST",
      body: JSON.stringify({
        name: city.name, latitude: city.latitude, longitude: city.longitude,
        country: city.country || "", target, horizon_days: Number(horizonDays), years: Number(years),
      }),
    });
  },
  runWhatIf(city, target, adjustments) {
    return this._fetchJson("/api/ml/whatif", {
      method: "POST",
      body: JSON.stringify({
        name: city.name, latitude: city.latitude, longitude: city.longitude, target, ...adjustments,
      }),
    });
  },
  modelRuns(limit = 12) { return this._fetchJson(`/api/ml/runs?limit=${limit}`); },

  // Climate, Anomalies, Risk, Compare
  climateAnalytics(city, years = 4, startDate = "", endDate = "") {
    const p = new URLSearchParams({ lat: city.latitude, lon: city.longitude, name: city.name, years });
    if (startDate) p.set("start_date", startDate);
    if (endDate) p.set("end_date", endDate);
    return this._fetchJson(`/api/climate/analytics?${p}`);
  },
  anomalies(city, years = 4) {
    const p = new URLSearchParams({ lat: city.latitude, lon: city.longitude, name: city.name, years });
    return this._fetchJson(`/api/climate/anomalies?${p}`);
  },
  risk(city) {
    const p = new URLSearchParams({ lat: city.latitude, lon: city.longitude, name: city.name, country: city.country || "" });
    return this._fetchJson(`/api/climate/risk?${p}`);
  },
  compare(cities) {
    return this._fetchJson("/api/compare", {
      method: "POST",
      body: JSON.stringify({ cities: cities.map((c) => ({ name: c.name, latitude: c.latitude, longitude: c.longitude, country: c.country || "" })) }),
    });
  },

  // Auth
  register(full_name, email, password) {
    return this._fetchJson("/api/auth/register", { method: "POST", body: JSON.stringify({ full_name, email, password }) });
  },
  login(email, password) {
    return this._fetchJson("/api/auth/login", { method: "POST", body: JSON.stringify({ email, password }) });
  },
  adminLogin(email, password) {
    return this._fetchJson("/api/auth/admin-login", { method: "POST", body: JSON.stringify({ email, password }) });
  },
  logout() { return this._fetchJson("/api/auth/logout", { method: "POST" }); },
  me() { return this._fetchJson("/api/auth/me"); },

  // Profile & History
  profile() { return this._fetchJson("/api/profile"); },
  updateProfile(data) { return this._fetchJson("/api/profile", { method: "PUT", body: JSON.stringify(data) }); },
  saveLocation(city) {
    return this._fetchJson("/api/profile/saved-locations", {
      method: "POST",
      body: JSON.stringify({ name: city.name, country: city.country || "", admin1: city.admin1 || "", latitude: city.latitude, longitude: city.longitude }),
    });
  },
  deleteSavedLocation(id) { return this._fetchJson(`/api/profile/saved-locations/${id}`, { method: "DELETE" }); },

  // Assistant
  assistantChat(payload) { return this._fetchJson("/api/assistant/chat", { method: "POST", body: JSON.stringify(payload) }); },
  assistantHistory(sessionId) { return this._fetchJson(`/api/assistant/history?session_id=${encodeURIComponent(sessionId)}`); },
  clearAssistant(sessionId) { return this._fetchJson(`/api/assistant/history?session_id=${encodeURIComponent(sessionId)}`, { method: "DELETE" }); },

  // Admin
  adminOverview() { return this._fetchJson("/api/admin/overview"); },
  adminUsers() { return this._fetchJson("/api/admin/users"); },
  adminActivity() { return this._fetchJson("/api/admin/activity"); },
  adminGetSettings() { return this._fetchJson("/api/admin/settings"); },
  adminUpdateSettings(settings) {
    return this._fetchJson("/api/admin/settings", { method: "PUT", body: JSON.stringify(settings) });
  },
  adminSetUserStatus(id, is_active) {
    return this._fetchJson(`/api/admin/users/${id}/status`, { method: "PATCH", body: JSON.stringify({ is_active }) });
  },
  adminSetUserTier(id, plan_tier) {
    return this._fetchJson(`/api/admin/users/${id}/tier`, { method: "PATCH", body: JSON.stringify({ plan_tier }) });
  },

  // Tiered SaaS Plans & Enterprise API Developer Hub
  plans() { return this._fetchJson("/api/plans"); },
  upgradePlan(plan_tier) {
    return this._fetchJson("/api/account/upgrade", { method: "POST", body: JSON.stringify({ plan_tier }) });
  },
  devMetrics() { return this._fetchJson("/api/developer/metrics"); },
  devListKeys() { return this._fetchJson("/api/developer/keys"); },
  devCreateKey(name, scopes = "weather:read,forecast:read,analytics:read") {
    return this._fetchJson("/api/developer/keys", { method: "POST", body: JSON.stringify({ name, scopes }) });
  },
  devRevokeKey(id) { return this._fetchJson(`/api/developer/keys/${id}`, { method: "DELETE" }); },
  async devTestWeather(apiKey, lat, lon, name = "API Query Location") {
    const p = new URLSearchParams({ lat, lon, name });
    const t0 = performance.now();
    const resp = await fetch(`/api/developer/v1/weather?${p}`, {
      headers: { "X-API-Key": apiKey },
    });
    const latency_ms = Math.round(performance.now() - t0);
    const body = await resp.json().catch(() => ({ detail: `HTTP ${resp.status}` }));
    return { status: resp.status, ok: resp.ok, latency_ms, body };
  },
};
