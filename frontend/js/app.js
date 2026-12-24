/* NEXUS AI Main Control Centre Controller (Full Hackathon Edition) */
function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;").replaceAll("'", "&#039;");
}

function formatCoords(lat, lon) {
  return `${Math.abs(lat).toFixed(2)}°${lat >= 0 ? "N" : "S"}, ${Math.abs(lon).toFixed(2)}°${lon >= 0 ? "E" : "W"}`;
}

function formatSunTime(iso) {
  if (!iso) return "—";
  const idx = iso.indexOf("T");
  return idx !== -1 ? iso.slice(idx + 1, idx + 6) : iso;
}

function toast(msg, kind = "info") {
  const c = document.getElementById("toastContainer");
  if (!c) return;
  const el = document.createElement("div");
  el.className = `toast ${kind}`;
  el.textContent = msg;
  c.appendChild(el);
  setTimeout(() => el.remove(), 3800);
}

const VIEW_META = {
  dashboard: { title: "Global Weather Dashboard", subtitle: "Predict the Weather. Understand the Climate. Prepare for Tomorrow." },
  forecast: { title: "AI Prediction Centre", subtitle: "Chronological 70/15/15 ML forecasting benchmarked against NWP reference." },
  assistant: { title: "NEXUS AI Voice & Chat Assistant", subtitle: "Context-aware weather intelligence with English & Tamil speech support." },
  analytics: { title: "Climate Analytics", subtitle: "Historical ERA5 trends, custom date ranges, climatology, and NASA POWER solar reference." },
  anomalies: { title: "Climate Anomaly Detection", subtitle: "Statistical Z-score and Isolation Forest outlier detection." },
  risk: { title: "Extreme Weather Risk Analysis", subtitle: "Documented analytical risk indicators alongside official meteorological alerts." },
  compare: { title: "Multi-City Weather Comparison", subtitle: "Live conditions and historical rainfall/temperature side by side." },
  insights: { title: "Explainable AI Insights", subtitle: "Feature importance, grounded explanations, and evaluation history." },
  whatif: { title: "What-if Sensitivity Simulator", subtitle: "Test how the trained ML model reacts to hypothetical input shifts." },
  profile: { title: "Profile & History", subtitle: "Saved locations, recent searches, preferences, and prediction records." },
  admin: { title: "Administrator Console", subtitle: "Protected system monitor: users, datasets, models, API health & logs." },
};

const state = {
  user: null,
  activeView: "dashboard",
  curatedCities: [],
  globalCities: [],
  activeCity: { name: "Karur", country: "India", admin1: "Tamil Nadu", latitude: 10.9601, longitude: 78.0766 },
  compareCities: [
    { name: "Karur", country: "India", latitude: 10.9601, longitude: 78.0766 },
    { name: "Chennai", country: "India", latitude: 13.0827, longitude: 80.2707 },
    { name: "Coimbatore", country: "India", latitude: 11.0168, longitude: 76.9558 },
  ],
  lastForecast: null,
  loadedForCity: {},
};

function cityKey(c = state.activeCity) {
  return `${c.latitude.toFixed(2)},${c.longitude.toFixed(2)}`;
}

/* ----- Landing Page Animated Atmosphere Canvas ----- */
function initAtmosphereCanvas() {
  const canvas = document.getElementById("atmosCanvas");
  if (!canvas) return;
  const ctx = canvas.getContext("2d");
  const w = canvas.width, h = canvas.height;
  const particles = Array.from({ length: 42 }, (_, i) => ({
    angle: (i / 42) * Math.PI * 2,
    radius: 135 + (i % 4) * 28,
    speed: 0.002 + (i % 5) * 0.0007,
    size: 1.5 + (i % 3) * 0.9,
  }));

  function frame() {
    ctx.clearRect(0, 0, w, h);
    particles.forEach((p) => {
      p.angle += p.speed;
      const x = w / 2 + Math.cos(p.angle) * p.radius;
      const y = h / 2 + Math.sin(p.angle) * p.radius;
      ctx.beginPath();
      ctx.arc(x, y, p.size, 0, Math.PI * 2);
      ctx.fillStyle = "rgba(34, 211, 238, 0.55)";
      ctx.fill();
    });
    if (!document.getElementById("landingPage").classList.contains("hidden")) {
      requestAnimationFrame(frame);
    }
  }
  requestAnimationFrame(frame);
}

/* ----- Landing <-> App Shell ----- */
function enterApp(initialView = "dashboard") {
  document.getElementById("landingPage").classList.add("hidden");
  document.getElementById("appShell").classList.remove("hidden");
  NexusMap.init((city) => selectCity(city, false));
  NexusMap.invalidate();
  switchView(initialView);
}

function showLanding() {
  document.getElementById("appShell").classList.add("hidden");
  document.getElementById("landingPage").classList.remove("hidden");
  initAtmosphereCanvas();
}

/* ----- Auth Modal & User Session ----- */
function openAuthModal(tab = "login") {
  document.getElementById("authModal").classList.remove("hidden");
  setAuthTab(tab);
}
function closeAuthModal() {
  document.getElementById("authModal").classList.add("hidden");
  document.getElementById("authError").classList.add("hidden");
}
function setAuthTab(tab) {
  document.getElementById("tabLogin").classList.toggle("active", tab === "login");
  document.getElementById("tabRegister").classList.toggle("active", tab === "register");
  document.getElementById("loginForm").classList.toggle("hidden", tab !== "login");
  document.getElementById("registerForm").classList.toggle("hidden", tab !== "register");
  document.getElementById("authModalTitle").textContent = tab === "login" ? "Sign in to NEXUS AI" : "Create your NEXUS AI Account";
  document.getElementById("authError").classList.add("hidden");
}

function updateAuthUI() {
  const userMenu = document.getElementById("userMenu");
  const adminNav = document.getElementById("nav-admin");
  if (state.user) {
    userMenu.innerHTML = `<button class="btn btn-secondary btn-sm" id="topbarProfileBtn">${escapeHtml(state.user.full_name.split(" ")[0])} (${escapeHtml(state.user.role)})</button>`;
    document.getElementById("topbarProfileBtn").onclick = () => switchView("profile");
    adminNav.classList.toggle("hidden", state.user.role !== "admin");
    const langSel = document.getElementById("assistantLang");
    if (langSel && state.user.preferred_lang) langSel.value = state.user.preferred_lang;
  } else {
    userMenu.innerHTML = `<button class="btn btn-outline-cyan btn-sm" id="topbarAuthBtn">Sign In</button>`;
    document.getElementById("topbarAuthBtn").onclick = () => openAuthModal("login");
    adminNav.classList.add("hidden");
  }
}

async function restoreSession() {
  try {
    const res = await NexusAPI.me();
    state.user = res.user;
  } catch (_) {
    state.user = null;
  }
  updateAuthUI();
}

/* ----- View Navigation ----- */
function switchView(viewName) {
  if (!VIEW_META[viewName]) return;
  if (viewName === "admin" && state.user?.role !== "admin") {
    toast("Administrator access required.", "error");
    return;
  }
  state.activeView = viewName;
  document.querySelectorAll(".nav-item").forEach((btn) => btn.classList.toggle("active", btn.dataset.view === viewName));
  document.querySelectorAll(".view").forEach((sec) => sec.classList.toggle("active", sec.id === `view-${viewName}`));
  document.getElementById("pageTitle").textContent = VIEW_META[viewName].title;
  document.getElementById("pageSubtitle").textContent = VIEW_META[viewName].subtitle;
  document.getElementById("sidebar").classList.remove("open");

  if (viewName === "dashboard") NexusMap.invalidate();
  if (viewName === "assistant") NexusAssistant.renderAll();
  loadViewData(viewName);
}

function updateActiveCityUI() {
  const c = state.activeCity;
  document.getElementById("sidebarCityName").textContent = `${c.name}${c.country ? ", " + c.country : ""}`;
  document.getElementById("sidebarCityCoords").textContent = formatCoords(c.latitude, c.longitude);
  document.getElementById("kpiActiveLabel").textContent = `Active: ${c.name}`;
  document.getElementById("liveCardTitle").textContent = `${c.name}${c.country ? ", " + c.country : ""}`;
  document.getElementById("wiLocationDesc").textContent = `Uses persisted joblib model for ${c.name}.`;
  document.querySelectorAll(".city-pill").forEach((p) => p.classList.toggle("active", p.dataset.name === c.name));
}

async function selectCity(city, flyMap = true) {
  state.activeCity = {
    name: city.name, country: city.country || "", admin1: city.admin1 || "",
    latitude: Number(city.latitude), longitude: Number(city.longitude),
  };
  state.loadedForCity = {};
  updateActiveCityUI();
  if (state.globalCities.length) NexusMap.renderStations(state.globalCities, state.activeCity);
  if (flyMap && state.activeView === "dashboard") NexusMap.focusCity(state.activeCity);
  await loadViewData(state.activeView, true);
}

async function loadViewData(viewName, force = false) {
  const key = `${viewName}:${cityKey()}`;
  if (!force && !["compare", "profile", "admin", "assistant", "whatif"].includes(viewName) && state.loadedForCity[key]) return;

  const sec = document.getElementById(`view-${viewName}`);
  sec?.querySelector(".view-error-banner")?.remove();

  try {
    if (viewName === "dashboard") await loadDashboard(force);
    else if (viewName === "forecast") await loadForecast();
    else if (viewName === "analytics") await loadAnalytics();
    else if (viewName === "anomalies") await loadAnomalies();
    else if (viewName === "risk") await loadRisk();
    else if (viewName === "compare") await loadCompare();
    else if (viewName === "insights") await loadInsights();
    else if (viewName === "whatif") await loadWhatIf();
    else if (viewName === "profile") await loadProfile();
    else if (viewName === "admin") await loadAdmin();
    state.loadedForCity[key] = true;
  } catch (err) {
    toast(`Error loading ${viewName}: ${err.message}`, "error");
    if (sec) {
      const banner = document.createElement("div");
      banner.className = "view-error-banner";
      banner.innerHTML = `<span><strong>Data unavailable:</strong> ${escapeHtml(err.message)}</span><button type="button" class="btn btn-secondary btn-sm">Retry</button>`;
      banner.querySelector("button").onclick = () => { banner.remove(); loadViewData(viewName, true); };
      sec.prepend(banner);
    }
  }
}

/* ----- Module Loaders ----- */
async function loadDashboard(force = false) {
  const [globalData, liveData] = await Promise.all([
    state.globalCities.length && !force ? Promise.resolve(null) : NexusAPI.globalSnapshot(),
    NexusAPI.liveWeather(state.activeCity, force),
  ]);

  if (globalData) {
    state.globalCities = globalData.cities;
    document.getElementById("kpiGlobalAvg").textContent = globalData.avg_temperature != null ? `${globalData.avg_temperature.toFixed(1)}°C` : "—";
    document.getElementById("kpiGlobalAvgMeta").textContent = `${globalData.city_count} monitored global cities`;
    if (globalData.hottest) {
      document.getElementById("kpiHottest").textContent = `${globalData.hottest.temperature.toFixed(1)}°C`;
      document.getElementById("kpiHottestMeta").textContent = `${globalData.hottest.name}, ${globalData.hottest.country}`;
    }
    if (globalData.wettest) {
      document.getElementById("kpiWettest").textContent = `${(globalData.wettest.precipitation_today || 0).toFixed(1)} mm`;
      document.getElementById("kpiWettestMeta").textContent = `${globalData.wettest.name}, ${globalData.wettest.country}`;
    }
    NexusMap.renderStations(state.globalCities, state.activeCity);

    const pulseWrap = document.getElementById("globalCityCards");
    if (pulseWrap) {
      pulseWrap.innerHTML = state.globalCities.slice(0, 8).map((c, idx) => {
        const isActive = c.name === state.activeCity.name;
        return `
          <button type="button" class="pulse-city-card ${isActive ? "active" : ""}" data-pulse-idx="${idx}">
            <div class="pulse-city-top">
              <span class="pulse-city-name">${escapeHtml(c.name)}</span>
              <span class="pulse-city-temp">${c.temperature != null ? `${c.temperature.toFixed(1)}°` : "—"}</span>
            </div>
            <div class="pulse-city-meta">${escapeHtml(c.condition || "")} · RH ${c.humidity ?? "—"}%</div>
            <div class="pulse-city-meta mono">Wind ${c.wind_speed ?? "—"} km/h · ${(c.precipitation_today || 0).toFixed(1)} mm</div>
          </button>`;
      }).join("");
      pulseWrap.querySelectorAll("[data-pulse-idx]").forEach((btn) => {
        btn.onclick = () => selectCity(state.globalCities[Number(btn.dataset.pulseIdx)], true);
      });
    }
  }

  const cur = liveData.current;
  document.getElementById("kpiActiveTemp").textContent = cur.temperature != null ? `${cur.temperature.toFixed(1)}°C` : "—";
  document.getElementById("kpiActiveMeta").textContent = `${cur.condition} • RH ${cur.humidity ?? "—"}%`;
  document.getElementById("liveCardSource").textContent = liveData.cached ? "Open-Meteo Live (SQLite cached)" : "Open-Meteo Live Observation";
  document.getElementById("liveCardTime").textContent = cur.time ? cur.time.replace("T", " ").slice(5, 16) : "Live";
  document.getElementById("liveHeroTemp").textContent = cur.temperature != null ? `${cur.temperature.toFixed(1)}°C` : "—";
  document.getElementById("liveHeroCond").textContent = cur.condition || "—";
  document.getElementById("liveHeroFeels").textContent = cur.apparent_temperature != null ? `Feels like ${cur.apparent_temperature.toFixed(1)}°C` : "";
  document.getElementById("liveHeroRange").textContent = `H: ${cur.temp_max ?? "—"}° / L: ${cur.temp_min ?? "—"}°`;
  document.getElementById("lmHumidity").textContent = cur.humidity != null ? `${cur.humidity}%` : "—";
  document.getElementById("lmWind").textContent = cur.wind_speed != null ? `${cur.wind_speed} km/h · ${cur.wind_direction ?? "—"}°` : "—";
  document.getElementById("lmPrecip").textContent = cur.precipitation != null ? `${cur.precipitation} mm` : "—";
  document.getElementById("lmPressure").textContent = cur.pressure != null ? `${cur.pressure} hPa` : "—";
  document.getElementById("lmCloud").textContent = cur.cloud_cover != null ? `${cur.cloud_cover}%` : "—";
  document.getElementById("lmSun").textContent = `${formatSunTime(cur.sunrise)} / ${formatSunTime(cur.sunset)}`;

  if (liveData.hourly_24h && liveData.hourly_24h.length) {
    NexusCharts.renderHourly24(liveData.hourly_24h);
  }

  document.getElementById("apiForecastStrip").innerHTML = liveData.api_forecast_7d.map((d) => {
    const dayLabel = new Date(d.date + "T00:00:00").toLocaleDateString("en-US", { weekday: "short", month: "short", day: "numeric" });
    return `
      <div class="f-day-card">
        <div class="f-day-name">${escapeHtml(dayLabel)}</div>
        <div class="f-day-cond">${escapeHtml(d.condition)}</div>
        <div class="f-day-temps mono">${d.temp_max != null ? Math.round(d.temp_max) : "—"}° <span>/ ${d.temp_min != null ? Math.round(d.temp_min) : "—"}°</span></div>
        <div class="f-day-rain mono">${(d.precipitation_sum || 0).toFixed(1)} mm</div>
      </div>`;
  }).join("");
}

async function loadForecast() {
  const btn = document.getElementById("runMlBtn");
  btn.disabled = true; btn.textContent = "Training…";
  try {
    const data = await NexusAPI.runForecast(
      state.activeCity,
      document.getElementById("mlTarget").value,
      Number(document.getElementById("mlHorizon").value),
      Number(document.getElementById("mlYears").value)
    );
    state.lastForecast = data;
    const best = data.metrics.find((m) => m.model === data.best_model) || data.metrics[0];
    document.getElementById("mlBestModel").textContent = data.best_model;
    document.getElementById("mlSplitInfo").textContent = `${data.train_rows} / ${data.val_rows} / ${data.test_rows} split`;
    document.getElementById("mlBestMae").textContent = `${best.mae.toFixed(2)} ${data.unit}`;
    document.getElementById("mlBestRmse").textContent = `${best.rmse.toFixed(2)} ${data.unit}`;
    document.getElementById("mlBestR2").textContent = best.r2.toFixed(3);
    document.getElementById("mlArtifactMeta").textContent = data.model_artifact ? `Saved: ${data.model_artifact}` : "Unseen test split";
    document.getElementById("mlForecastBadge").textContent = `${data.location_name} · ${data.horizon_days}d`;

    NexusCharts.renderMlVsApi(data);
    NexusCharts.renderActualVsPred(data);

    document.querySelector("#mlMetricsTable tbody").innerHTML = data.metrics.map((m) => {
      const isBest = m.model === data.best_model;
      const badge = isBest
        ? `<span class="badge badge-emerald">Best</span>`
        : m.is_ensemble
          ? `<span class="badge badge-cyan">Ensemble</span>`
          : m.is_baseline
            ? `<span class="badge badge-neutral">Baseline</span>`
            : `<span class="badge badge-blue">Tested</span>`;
      return `<tr class="${isBest ? "row-best" : ""}"><td><strong>${escapeHtml(m.model)}</strong></td><td class="num">${m.val_rmse?.toFixed(3) ?? "—"}</td><td class="num">${m.mae.toFixed(3)} ${data.unit}</td><td class="num">${m.rmse.toFixed(3)} ${data.unit}</td><td class="num">${m.r2.toFixed(3)}</td><td>${badge}</td></tr>`;
    }).join("");

    document.querySelector("#mlForecastTable tbody").innerHTML = data.forecast.map((r) =>
      `<tr><td class="mono">${escapeHtml(r.date)}</td><td class="num"><strong>${r.ml_prediction.toFixed(1)} ${data.unit}</strong></td><td class="num">${r.lower_bound.toFixed(1)}–${r.upper_bound.toFixed(1)}</td><td class="num">${r.api_reference != null ? `${r.api_reference.toFixed(1)} ${data.unit}` : "—"}</td></tr>`
    ).join("");
    toast(`ML models trained & saved for ${data.location_name}`, "success");
  } finally {
    btn.disabled = false; btn.textContent = "Train & Predict";
  }
}

async function loadAnalytics() {
  const years = Number(document.getElementById("caYears").value || 4);
  const start = document.getElementById("caStartDate").value;
  const end = document.getElementById("caEndDate").value;
  const data = await NexusAPI.climateAnalytics(state.activeCity, years, start, end);
  const s = data.summary;
  document.getElementById("caAvgTemp").textContent = `${s.avg_temp.toFixed(1)}°C`;
  document.getElementById("caPeriodMeta").textContent = `${data.period.start} → ${data.period.end}`;
  document.getElementById("caAnnualRain").textContent = `${s.avg_annual_rainfall.toFixed(0)} mm`;
  document.getElementById("caObsCount").textContent = `${data.observation_count} daily rows`;
  document.getElementById("caSlope").textContent = `${s.temp_trend_per_year >= 0 ? "+" : ""}${s.temp_trend_per_year.toFixed(3)} °C/yr`;
  document.getElementById("caExtremes").textContent = `${s.hottest_day.value}° / ${s.coldest_day.value}°C`;
  document.getElementById("caExtremesMeta").textContent = `Wettest: ${s.wettest_day.value} mm (${s.wettest_day.date})`;

  if (data.anomaly_heatmap) NexusCharts.renderAnomalyHeatmap(data.anomaly_heatmap);
  if (data.annual_rain_deviation) NexusCharts.renderRainDev(data.annual_rain_deviation);
  NexusCharts.renderTempTrend(data);
  NexusCharts.renderMonthlyClimatology(data);
  NexusCharts.renderTempDeviation(data);

  document.getElementById("seasonalGrid").innerHTML = data.seasonal_stats.map((se) =>
    `<div class="season-card"><h3>${escapeHtml(se.season)}</h3><div class="s-val mono">${se.temp_mean.toFixed(1)}°C</div><div class="s-meta">Rain: <strong class="mono">${se.avg_rainfall.toFixed(0)} mm</strong> · RH ${se.avg_humidity ?? "—"}%</div></div>`
  ).join("");
  document.querySelector("#yearlyTable tbody").innerHTML = data.yearly_summary.map((y) =>
    `<tr><td class="mono"><strong>${y.year}</strong></td><td class="num">${y.temp_mean.toFixed(1)}°C</td><td class="num">${y.temp_max ?? "—"}° / ${y.temp_min ?? "—"}°</td><td class="num">${y.total_rainfall.toFixed(0)} mm</td><td class="num">${y.rainy_days}</td></tr>`
  ).join("");

  // Optional NASA POWER solar irradiance chart (non-blocking if external API slow)
  try {
    const nasa = await NexusAPI.nasaPower(state.activeCity, 14);
    if (nasa.series && nasa.series.length) NexusCharts.renderNasaSolar(nasa);
  } catch (_) {
    document.getElementById("chartNasaSolar").innerHTML = `<p class="muted center" style="padding-top:90px;">NASA POWER reference temporarily unavailable.</p>`;
  }
}

async function loadAnomalies() {
  const data = await NexusAPI.anomalies(state.activeCity, 4);
  document.getElementById("anTotalDays").textContent = data.total_days_scanned.toLocaleString();
  document.getElementById("anCount").textContent = data.total_anomalies.toLocaleString();
  document.getElementById("anRate").textContent = `${data.anomaly_rate_pct.toFixed(1)}%`;
  document.getElementById("anRecent").textContent = data.recent_180d_anomalies.toLocaleString();
  NexusCharts.renderAnomalies(data);
  document.getElementById("anomalyReportsList").innerHTML = data.reports.length
    ? data.reports.map((r) => `
      <article class="anomaly-card sev-${escapeHtml(r.severity)}">
        <div class="anomaly-head"><span class="anomaly-date">${escapeHtml(r.date)}</span><span class="badge ${r.severity === "High" ? "badge-coral" : "badge-amber"}">${escapeHtml(r.severity)}</span></div>
        <div class="anomaly-cat">${escapeHtml(r.category)}</div>
        <p class="anomaly-text">${escapeHtml(r.analysis)}</p>
        <div class="anomaly-ref">Ref: ${escapeHtml(r.reference_range)} · ${escapeHtml(r.method)}</div>
      </article>`).join("")
    : `<p class="muted">No unusual anomalies detected.</p>`;
}

async function loadRisk() {
  const data = await NexusAPI.risk(state.activeCity);
  document.getElementById("riskOverallTitle").textContent = `${data.location_name}: ${data.overall_level} Analytical Risk`;
  document.getElementById("riskOverallDesc").textContent = `${data.high_risk_count} high and ${data.moderate_risk_count} moderate threshold indicators over the next 7 days.`;
  const badge = document.getElementById("riskOverallBadge");
  badge.textContent = data.overall_level.toUpperCase();
  badge.className = `risk-hero-badge level-${data.overall_level}`;
  const cls = { Low: "badge-emerald", Moderate: "badge-amber", High: "badge-coral" };
  document.getElementById("riskCardsGrid").innerHTML = data.indicators.map((i) => `
    <article class="risk-card">
      <div class="risk-card-top"><h3>${escapeHtml(i.title)}</h3><span class="badge ${cls[i.level] || "badge-neutral"}">${escapeHtml(i.level)}</span></div>
      <div class="risk-metric">${escapeHtml(i.observed_metric)}</div>
      <div class="risk-thresh">${escapeHtml(i.threshold)}</div>
      <p class="anomaly-text">${escapeHtml(i.context)}</p>
    </article>`).join("");
  document.getElementById("riskDisclaimer").textContent = data.disclaimer;
  document.getElementById("officialLinks").innerHTML = data.official_sources.map((s) =>
    `<a href="${escapeHtml(s.url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(s.name)} ↗</a>`
  ).join("");
}

function renderCompareChips() {
  const wrap = document.getElementById("compareChips");
  wrap.innerHTML = state.compareCities.map((c, i) =>
    `<span class="cmp-chip">${escapeHtml(c.name)}${state.compareCities.length > 2 ? ` <button type="button" data-remove="${i}">&times;</button>` : ""}</span>`
  ).join("");
  wrap.querySelectorAll("[data-remove]").forEach((b) => b.onclick = () => {
    state.compareCities.splice(Number(b.dataset.remove), 1); renderCompareChips();
  });
}

async function loadCompare() {
  renderCompareChips();
  const data = await NexusAPI.compare(state.compareCities);
  document.querySelector("#compareTable thead tr").innerHTML = `<th>Parameter</th>` + data.cities.map((c) => `<th class="num">${escapeHtml(c.name)}</th>`).join("");
  const rows = [
    ["Live Temperature", (c) => c.current.temperature != null ? `${c.current.temperature.toFixed(1)} °C` : "—"],
    ["Condition", (c) => escapeHtml(c.current.condition || "—")],
    ["Humidity", (c) => c.current.humidity != null ? `${c.current.humidity}%` : "—"],
    ["Wind Speed", (c) => c.current.wind_speed != null ? `${c.current.wind_speed} km/h` : "—"],
    ["3-Yr Mean Temp", (c) => `${c.summary.avg_temp.toFixed(1)} °C`],
    ["Annual Rainfall", (c) => `${c.summary.avg_annual_rainfall.toFixed(0)} mm`],
    ["Record High", (c) => `${c.summary.hottest_day.value.toFixed(1)} °C`],
  ];
  document.querySelector("#compareTable tbody").innerHTML = rows.map(([l, fn]) =>
    `<tr><td><strong>${l}</strong></td>${data.cities.map((c) => `<td class="num">${fn(c)}</td>`).join("")}</tr>`
  ).join("");
  NexusCharts.renderCompare(data);
}

async function loadInsights() {
  const runsResp = await NexusAPI.modelRuns(12);
  document.querySelector("#runsHistoryTable tbody").innerHTML = runsResp.runs.length
    ? runsResp.runs.map((r) => {
      const best = r.metrics.find((m) => m.model === r.best_model) || r.metrics[0];
      const unit = r.target === "precipitation" ? "mm" : "°C";
      return `<tr><td><strong>${escapeHtml(r.location_name)}</strong></td><td>${escapeHtml(r.target)}</td><td>${escapeHtml(r.best_model.replace(" Regressor", ""))}</td><td class="num">${best ? best.rmse.toFixed(2) : "—"} ${unit}</td><td class="num">${best ? best.r2.toFixed(3) : "—"}</td></tr>`;
    }).join("")
    : `<tr><td colspan="5" class="muted center">No model runs recorded yet.</td></tr>`;

  if (state.lastForecast) {
    const f = state.lastForecast, ex = f.explanation;
    document.getElementById("xaiModelBadge").textContent = f.best_model;
    document.getElementById("xaiSubtitle").textContent = `${f.location_name} · ${f.target} (${f.horizon_days}d)`;
    document.getElementById("xaiNarrativeBox").innerHTML = `
      <h3 class="xai-headline">${escapeHtml(ex.headline)}</h3>
      <p class="xai-narrative">${escapeHtml(ex.narrative)}</p>
      <div class="xai-note"><strong>Uncertainty:</strong> ${escapeHtml(ex.uncertainty_note)}</div>
      <div class="xai-note"><strong>Scientific Boundary:</strong> ${escapeHtml(ex.scientific_boundary)}</div>`;
    NexusCharts.renderFeatureImportance(f.feature_importance);
    if (f.local_contributions) {
      NexusCharts.renderLocalContributions(f.local_contributions, f.unit);
    }
  }
}

async function loadWhatIf() {
  const data = await NexusAPI.runWhatIf(state.activeCity, document.getElementById("wiTarget").value, {
    temp_delta: Number(document.getElementById("wiTempDelta").value),
    humidity_pct: Number(document.getElementById("wiHumidity").value),
    wind_speed: Number(document.getElementById("wiWind").value),
    pressure_hpa: Number(document.getElementById("wiPressure").value),
    recent_rainfall_mm: Number(document.getElementById("wiRain").value),
  });
  document.getElementById("wiBasePred").textContent = `${data.baseline_prediction} ${data.unit}`;
  document.getElementById("wiSimPred").textContent = `${data.simulated_prediction} ${data.unit}`;
  document.getElementById("wiModelUsed").textContent = data.model_used;
  document.getElementById("wiDeltaMeta").textContent = `Delta: ${data.delta >= 0 ? "+" : ""}${data.delta} ${data.unit}`;
  NexusCharts.renderWhatIf(data);
}

async function loadProfile() {
  const gate = document.getElementById("profileAuthGate");
  const content = document.getElementById("profileContent");
  if (!state.user) {
    gate.classList.remove("hidden"); content.classList.add("hidden"); return;
  }
  gate.classList.add("hidden"); content.classList.remove("hidden");
  const data = await NexusAPI.profile();
  document.getElementById("pfName").value = data.user.full_name;
  document.getElementById("pfEmail").value = data.user.email;
  document.getElementById("pfUnit").value = data.user.preferred_unit || "C";
  document.getElementById("pfLang").value = data.user.preferred_lang || "en-US";
  document.getElementById("pfDefaultCity").value = data.user.default_city || "Karur";

  document.getElementById("savedLocationsList").innerHTML = data.saved_locations.length
    ? data.saved_locations.map((loc) => `
      <div class="saved-item">
        <button class="btn-ghost" data-jump='${escapeHtml(JSON.stringify(loc))}' style="border:0;cursor:pointer;text-align:left;padding:0;color:#fff;">
          <strong>${escapeHtml(loc.name)}</strong> <small class="muted">${escapeHtml(loc.country)}</small>
        </button>
        <button class="chip-btn" data-del-loc="${loc.id}">Remove</button>
      </div>`).join("")
    : `<p class="muted">No saved locations yet. Click "★ Save" on the dashboard.</p>`;

  document.querySelectorAll("[data-jump]").forEach((b) => b.onclick = () => {
    selectCity(JSON.parse(b.dataset.jump), true); switchView("dashboard");
  });
  document.querySelectorAll("[data-del-loc]").forEach((b) => b.onclick = async () => {
    await NexusAPI.deleteSavedLocation(Number(b.dataset.delLoc)); loadProfile(); toast("Location removed.", "info");
  });

  document.getElementById("recentSearchesList").innerHTML = data.recent_searches.length
    ? data.recent_searches.map((r) => `<span class="cmp-chip">${escapeHtml(r.name)}</span>`).join("")
    : `<span class="muted">No recent searches logged yet.</span>`;

  document.querySelector("#profilePredictionsTable tbody").innerHTML = data.predictions.length
    ? data.predictions.map((p) => {
      const best = p.metrics.find((m) => m.model === p.best_model) || p.metrics[0];
      const u = p.target === "precipitation" ? "mm" : "°C";
      return `<tr><td><strong>${escapeHtml(p.location_name)}</strong></td><td>${escapeHtml(p.target)}</td><td>${escapeHtml(p.best_model.replace(" Regressor", ""))}</td><td class="num">${p.horizon_days}d</td><td class="num">${best ? best.rmse.toFixed(2) : "—"} ${u}</td><td class="mono">${escapeHtml(p.created_at.slice(0, 10))}</td></tr>`;
    }).join("")
    : `<tr><td colspan="6" class="muted center">Run a forecast while signed in to build your personal history.</td></tr>`;
}

async function loadAdmin() {
  const [ov, usersRes] = await Promise.all([NexusAPI.adminOverview(), NexusAPI.adminUsers()]);
  document.getElementById("adUsers").textContent = ov.stats.users;
  document.getElementById("adHistRows").textContent = ov.stats.historical_observations.toLocaleString();
  document.getElementById("adModels").textContent = ov.models.length;
  document.getElementById("adErrors").textContent = ov.stats.error_logs;

  document.querySelector("#adminHealthTable tbody").innerHTML = ov.api_health.map((h) =>
    `<tr><td>${escapeHtml(h.source)}</td><td><span class="badge ${h.status === "online" || h.configured ? "badge-emerald" : "badge-amber"}">${escapeHtml(h.status)}</span></td></tr>`
  ).join("");
  document.querySelector("#adminModelsTable tbody").innerHTML = ov.models.length
    ? ov.models.map((m) => `<tr><td><strong>${escapeHtml(m.location_name)}</strong></td><td>${escapeHtml(m.target)}</td><td>${escapeHtml(m.best_model?.replace(" Regressor", "") || "—")}</td><td class="num">${m.size_kb ?? "—"} KB</td></tr>`).join("")
    : `<tr><td colspan="4" class="muted center">No joblib models saved yet.</td></tr>`;
  document.querySelector("#adminDatasetsTable tbody").innerHTML = ov.datasets.map((d) =>
    `<tr><td><strong>${escapeHtml(d.name)}</strong></td><td class="mono">${escapeHtml(d.start_date || "")} → ${escapeHtml(d.end_date || "")}</td><td class="num">${d.row_count}</td></tr>`
  ).join("");
  document.querySelector("#adminErrorsTable tbody").innerHTML = ov.recent_errors.length
    ? ov.recent_errors.map((e) => `<tr><td class="mono">${escapeHtml(e.endpoint)}</td><td>${e.status_code}</td><td>${escapeHtml(e.error_message)}</td></tr>`).join("")
    : `<tr><td colspan="3" class="muted center">Zero errors logged.</td></tr>`;

  document.querySelector("#adminUsersTable tbody").innerHTML = usersRes.users.map((u) => `
    <tr>
      <td><strong>${escapeHtml(u.full_name)}</strong></td><td class="mono">${escapeHtml(u.email)}</td>
      <td><span class="badge ${u.role === "admin" ? "badge-cyan" : "badge-neutral"}">${escapeHtml(u.role)}</span></td>
      <td><span class="badge ${u.is_active ? "badge-emerald" : "badge-coral"}">${u.is_active ? "Active" : "Disabled"}</span></td>
      <td><button class="chip-btn" data-toggle-uid="${u.id}" data-next="${u.is_active ? 0 : 1}">${u.is_active ? "Deactivate" : "Activate"}</button></td>
    </tr>`).join("");
  document.querySelectorAll("[data-toggle-uid]").forEach((b) => b.onclick = async () => {
    try {
      await NexusAPI.adminSetUserStatus(Number(b.dataset.toggleUid), b.dataset.next === "1");
      loadAdmin(); toast("User status updated.", "success");
    } catch (err) { toast(err.message, "error"); }
  });
}

/* ----- Global City Search ----- */
function setupSearch() {
  const input = document.getElementById("citySearchInput");
  const dropdown = document.getElementById("searchDropdown");
  let timer = null;
  input.addEventListener("input", () => {
    clearTimeout(timer);
    const q = input.value.trim();
    if (q.length < 2) { dropdown.classList.add("hidden"); return; }
    timer = setTimeout(async () => {
      try {
        const res = await NexusAPI.searchCities(q);
        dropdown.innerHTML = res.results.length
          ? res.results.map((r, i) => `<button type="button" class="search-option" data-idx="${i}"><strong>${escapeHtml(r.name)}</strong><span>${escapeHtml([r.admin1, r.country].filter(Boolean).join(", "))} · ${formatCoords(r.latitude, r.longitude)}</span></button>`).join("")
          : `<div class="search-option"><span class="muted">No matching locations</span></div>`;
        dropdown.querySelectorAll("[data-idx]").forEach((opt) => opt.onclick = () => {
          input.value = ""; dropdown.classList.add("hidden"); selectCity(res.results[Number(opt.dataset.idx)], true);
        });
        dropdown.classList.remove("hidden");
      } catch (_) { dropdown.classList.add("hidden"); }
    }, 280);
  });
  document.addEventListener("click", (e) => {
    if (!document.getElementById("searchWrap").contains(e.target)) dropdown.classList.add("hidden");
  });
}

/* ----- Initialization ----- */
async function init() {
  initAtmosphereCanvas();
  await restoreSession();

  // Landing CTAs
  document.getElementById("landingExploreBtn").onclick = () => enterApp("dashboard");
  document.getElementById("heroExploreBtn").onclick = () => enterApp("dashboard");
  document.getElementById("heroVoiceBtn").onclick = () => enterApp("assistant");
  document.getElementById("landingLoginBtn").onclick = () => openAuthModal("login");
  document.getElementById("landingSignupBtn").onclick = () => openAuthModal("register");
  document.getElementById("backToLandingBtn").onclick = () => showLanding();

  // Auth Modal
  document.getElementById("authCloseBtn").onclick = closeAuthModal;
  document.getElementById("authBackdrop").onclick = closeAuthModal;
  document.getElementById("tabLogin").onclick = () => setAuthTab("login");
  document.getElementById("tabRegister").onclick = () => setAuthTab("register");
  document.getElementById("profileLoginCta").onclick = () => openAuthModal("login");

  document.getElementById("fillDemoUser").onclick = () => {
    document.getElementById("loginEmail").value = "demo@nexus-ai.local";
    document.getElementById("loginPassword").value = "NexusDemo@2026";
  };
  document.getElementById("fillDemoAdmin").onclick = () => {
    document.getElementById("loginEmail").value = "admin@nexus-ai.local";
    document.getElementById("loginPassword").value = "NexusAdmin@2026";
  };

  document.getElementById("loginForm").onsubmit = async (e) => {
    e.preventDefault();
    const errBox = document.getElementById("authError");
    errBox.classList.add("hidden");
    try {
      const res = await NexusAPI.login(document.getElementById("loginEmail").value, document.getElementById("loginPassword").value);
      NexusAPI.setToken(res.token); state.user = res.user; updateAuthUI(); closeAuthModal();
      enterApp("dashboard"); toast(`Welcome back, ${res.user.full_name}!`, "success");
    } catch (err) { errBox.textContent = err.message; errBox.classList.remove("hidden"); }
  };

  document.getElementById("registerForm").onsubmit = async (e) => {
    e.preventDefault();
    const errBox = document.getElementById("authError");
    errBox.classList.add("hidden");
    try {
      const res = await NexusAPI.register(document.getElementById("regName").value, document.getElementById("regEmail").value, document.getElementById("regPassword").value);
      NexusAPI.setToken(res.token); state.user = res.user; updateAuthUI(); closeAuthModal();
      enterApp("dashboard"); toast(`Account created! Welcome, ${res.user.full_name}.`, "success");
    } catch (err) { errBox.textContent = err.message; errBox.classList.remove("hidden"); }
  };

  document.getElementById("logoutBtn").onclick = async () => {
    try { await NexusAPI.logout(); } catch (_) {}
    NexusAPI.setToken(""); state.user = null; updateAuthUI(); switchView("dashboard"); toast("Signed out.", "info");
  };

  document.getElementById("profileForm").onsubmit = async (e) => {
    e.preventDefault();
    const res = await NexusAPI.updateProfile({
      full_name: document.getElementById("pfName").value,
      preferred_unit: document.getElementById("pfUnit").value,
      preferred_lang: document.getElementById("pfLang").value,
      default_city: document.getElementById("pfDefaultCity").value,
    });
    state.user = res.user; updateAuthUI(); toast("Preferences saved.", "success");
  };

  // App Nav & Controls
  document.querySelectorAll(".nav-item").forEach((b) => b.onclick = () => switchView(b.dataset.view));
  document.getElementById("menuBtn").onclick = () => document.getElementById("sidebar").classList.add("open");
  document.getElementById("sidebarClose").onclick = () => document.getElementById("sidebar").classList.remove("open");
  document.getElementById("refreshBtn").onclick = () => loadViewData(state.activeView, true);
  document.getElementById("goToForecastBtn").onclick = () => switchView("forecast");
  document.getElementById("openMiniAssistantBtn").onclick = () => document.getElementById("assistantDrawer").classList.remove("hidden");
  document.getElementById("runMlBtn").onclick = () => loadForecast();
  document.getElementById("applyCaFilterBtn").onclick = () => loadAnalytics();
  document.getElementById("runCompareBtn").onclick = () => loadCompare();
  document.getElementById("xaiAutoRunBtn").onclick = async () => { await loadForecast(); await loadInsights(); };

  document.getElementById("saveLocBtn").onclick = async () => {
    if (!state.user) { openAuthModal("login"); return; }
    await NexusAPI.saveLocation(state.activeCity);
    toast(`Saved ${state.activeCity.name} to your profile.`, "success");
  };

  // Map Layer Switcher
  document.querySelectorAll("[data-map-layer]").forEach((btn) => btn.onclick = () => {
    document.querySelectorAll("[data-map-layer]").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    NexusMap.setLayer(btn.dataset.mapLayer);
  });
  document.getElementById("layerHeatFieldBtn")?.addEventListener("click", (e) => {
    const on = NexusMap.toggleHeatField();
    e.currentTarget.classList.toggle("active", on);
  });

  // Live hero stat hydration (strictly real backend counts)
  NexusAPI.health().then((h) => {
    const st = document.getElementById("heroStatStations");
    const ar = document.getElementById("heroStatArchive");
    if (st && h.db_stats?.locations) st.textContent = `${h.db_stats.locations} Stations`;
    if (ar && h.db_stats?.historical_observations) ar.textContent = `${h.db_stats.historical_observations.toLocaleString()} Rows`;
  }).catch(() => {});

  // What-if Sliders
  [["wiTempDelta", "wiTempDeltaVal", (v) => `${Number(v) >= 0 ? "+" : ""}${Number(v).toFixed(1)} °C`],
   ["wiHumidity", "wiHumidityVal", (v) => `${v}%`],
   ["wiWind", "wiWindVal", (v) => `${v} km/h`],
   ["wiPressure", "wiPressureVal", (v) => `${v} hPa`],
   ["wiRain", "wiRainVal", (v) => `${v} mm`]].forEach(([id, lbl, fmt]) => {
    const el = document.getElementById(id);
    if (el) el.oninput = () => document.getElementById(lbl).textContent = fmt(el.value);
  });
  document.getElementById("runWhatIfBtn").onclick = () => loadWhatIf();
  document.getElementById("resetWhatIfBtn").onclick = () => {
    document.getElementById("wiTempDelta").value = 0; document.getElementById("wiTempDeltaVal").textContent = "+0.0 °C";
    document.getElementById("wiHumidity").value = 65; document.getElementById("wiHumidityVal").textContent = "65%";
    document.getElementById("wiWind").value = 15; document.getElementById("wiWindVal").textContent = "15 km/h";
    document.getElementById("wiPressure").value = 1013; document.getElementById("wiPressureVal").textContent = "1013 hPa";
    document.getElementById("wiRain").value = 0; document.getElementById("wiRainVal").textContent = "0 mm";
    loadWhatIf();
  };

  setupSearch();
  NexusAssistant.init();

  try {
    const curated = await NexusAPI.curatedCities();
    state.curatedCities = curated.cities;
    document.getElementById("quickCities").innerHTML = state.curatedCities.slice(0, 10).map((c, i) =>
      `<button type="button" class="city-pill ${c.name === state.activeCity.name ? "active" : ""}" data-name="${escapeHtml(c.name)}" data-idx="${i}">${escapeHtml(c.name)}</button>`
    ).join("");
    document.querySelectorAll(".city-pill").forEach((p) => p.onclick = () => selectCity(state.curatedCities[Number(p.dataset.idx)], true));

    const addSel = document.getElementById("compareAddSelect");
    addSel.innerHTML = `<option value="">+ Add monitored city…</option>` + state.curatedCities.map((c, i) => `<option value="${i}">${escapeHtml(c.name)} (${escapeHtml(c.country)})</option>`).join("");
    addSel.onchange = () => {
      const idx = addSel.value; if (idx === "") return;
      const city = state.curatedCities[Number(idx)]; addSel.value = "";
      if (state.compareCities.length >= 5) { toast("Compare up to 5 cities.", "info"); return; }
      if (!state.compareCities.some((c) => c.name === city.name)) { state.compareCities.push(city); renderCompareChips(); }
    };
  } catch (_) {}

  updateActiveCityUI();
}

window.addEventListener("DOMContentLoaded", init);
