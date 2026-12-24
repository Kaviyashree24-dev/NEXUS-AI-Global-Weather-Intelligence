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
  adminSetUserStatus(id, is_active) {
    return this._fetchJson(`/api/admin/users/${id}/status`, { method: "PATCH", body: JSON.stringify({ is_active }) });
  },
};
