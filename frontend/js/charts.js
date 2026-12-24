/* NEXUS AI Plotly.js Scientific Charts (Dark Navy Control Centre Theme) */
const NexusCharts = {
  baseLayout(extra = {}) {
    return {
      paper_bgcolor: "rgba(0,0,0,0)",
      plot_bgcolor: "rgba(0,0,0,0)",
      font: { family: "Inter, system-ui, sans-serif", size: 12, color: "#cbd5e1" },
      margin: { l: 48, r: 22, t: 18, b: 42 },
      hovermode: "x unified",
      xaxis: { gridcolor: "rgba(148,163,184,0.12)", linecolor: "rgba(148,163,184,0.28)", tickfont: { size: 11, color: "#94a3b8" } },
      yaxis: { gridcolor: "rgba(148,163,184,0.12)", linecolor: "rgba(148,163,184,0.28)", tickfont: { size: 11, color: "#94a3b8" } },
      legend: { orientation: "h", yanchor: "bottom", y: 1.02, xanchor: "right", x: 1, font: { size: 11.5, color: "#cbd5e1" } },
      ...extra,
    };
  },

  config: { responsive: true, displaylogo: false, modeBarButtonsToRemove: ["lasso2d", "select2d", "autoScale2d"] },

  renderMlVsApi(data) {
    const dates = data.forecast.map((d) => d.date);
    Plotly.newPlot("chartMlVsApi", [
      { x: dates, y: data.forecast.map((d) => d.upper_bound), mode: "lines", line: { width: 0 }, showlegend: false, hoverinfo: "skip" },
      { x: dates, y: data.forecast.map((d) => d.lower_bound), mode: "lines", fill: "tonexty", fillcolor: "rgba(34,211,238,0.16)", line: { width: 0 }, name: "80% Uncertainty", hoverinfo: "skip" },
      { x: dates, y: data.forecast.map((d) => d.ml_prediction), mode: "lines+markers", name: `ML (${data.best_model.replace(" Regressor", "")})`, line: { color: "#22d3ee", width: 2.8 }, marker: { size: 7 } },
      { x: dates, y: data.forecast.map((d) => d.api_reference), mode: "lines+markers", name: "Open-Meteo NWP", line: { color: "#f59e0b", width: 2.2, dash: "dash" }, marker: { size: 6, symbol: "diamond" } },
    ], this.baseLayout({ yaxis: { title: `${data.unit}`, gridcolor: "rgba(148,163,184,0.12)" } }), this.config);
  },

  renderActualVsPred(data) {
    const dates = data.test_comparison.map((d) => d.date);
    Plotly.newPlot("chartActualVsPred", [
      { x: dates, y: data.test_comparison.map((d) => d.actual), mode: "lines", name: "Actual Observed", line: { color: "#f1f5f9", width: 2 } },
      { x: dates, y: data.test_comparison.map((d) => d.predicted), mode: "lines", name: "ML Test Prediction", line: { color: "#10b981", width: 2.1, dash: "dot" } },
    ], this.baseLayout({ yaxis: { title: `${data.unit}`, gridcolor: "rgba(148,163,184,0.12)" } }), this.config);
  },

  renderTempTrend(data) {
    const s = data.daily_series;
    Plotly.newPlot("chartTempTrend", [
      { x: s.dates, y: s.temp_mean, mode: "lines", name: "Daily Mean Temp", line: { color: "rgba(56,189,248,0.35)", width: 1.2 } },
      { x: s.dates, y: s.temp_roll_30, mode: "lines", name: "30-Day Rolling Mean", line: { color: "#22d3ee", width: 2.6 } },
    ], this.baseLayout({ yaxis: { title: "Temperature (°C)", gridcolor: "rgba(148,163,184,0.12)" } }), this.config);
  },

  renderMonthlyClimatology(data) {
    const m = data.monthly_climatology;
    const labels = m.map((x) => x.label);
    Plotly.newPlot("chartMonthlyClim", [
      { x: labels, y: m.map((x) => x.avg_monthly_rainfall), type: "bar", name: "Avg Rainfall (mm)", marker: { color: "rgba(34,211,238,0.72)" }, yaxis: "y" },
      { x: labels, y: m.map((x) => x.temp_mean), mode: "lines+markers", name: "Mean Temp (°C)", line: { color: "#f59e0b", width: 2.5 }, yaxis: "y2" },
    ], this.baseLayout({
      margin: { l: 48, r: 48, t: 18, b: 36 },
      yaxis: { title: "Rainfall (mm)", gridcolor: "rgba(148,163,184,0.12)" },
      yaxis2: { title: "Temp (°C)", overlaying: "y", side: "right", showgrid: false, tickfont: { size: 11, color: "#f59e0b" } },
    }), this.config);
  },

  renderTempDeviation(data) {
    const s = data.daily_series;
    const d = s.dates.slice(-180);
    const v = s.temp_deviation.slice(-180);
    Plotly.newPlot("chartTempDeviation", [
      { x: d, y: v, type: "bar", name: "Deviation (°C)", marker: { color: v.map((x) => (x >= 0 ? "#ef4444" : "#38bdf8")), opacity: 0.85 } },
    ], this.baseLayout({ yaxis: { title: "Δ Normal (°C)", gridcolor: "rgba(148,163,184,0.12)", zerolinecolor: "#94a3b8" } }), this.config);
  },

  renderNasaSolar(data) {
    Plotly.newPlot("chartNasaSolar", [
      {
        x: data.series.map((d) => d.date),
        y: data.series.map((d) => d.solar_irradiance_kwh_m2),
        type: "bar",
        name: "Solar Irradiance (kWh/m²/day)",
        marker: { color: "rgba(245,158,11,0.8)" },
      },
    ], this.baseLayout({ yaxis: { title: "kWh / m² / day", gridcolor: "rgba(148,163,184,0.12)" } }), this.config);
  },

  renderAnomalies(data) {
    const t = data.timeline;
    const ax = [], ay = [], at = [];
    t.dates.forEach((d, i) => {
      if (t.is_anomaly[i]) {
        ax.push(d); ay.push(t.temp_mean[i]);
        at.push(`Z-temp: ${t.temp_z[i] >= 0 ? "+" : ""}${t.temp_z[i]} | Rain: ${t.precipitation_sum[i]} mm`);
      }
    });
    Plotly.newPlot("chartAnomalies", [
      { x: t.dates, y: t.temp_baseline, mode: "lines", name: "Monthly Normal", line: { color: "#64748b", width: 1.5, dash: "dash" } },
      { x: t.dates, y: t.temp_mean, mode: "lines", name: "Daily Mean Temp", line: { color: "#38bdf8", width: 1.7 } },
      { x: ax, y: ay, mode: "markers", name: "Statistical Anomaly", text: at, marker: { color: "#ef4444", size: 8, symbol: "circle-open", line: { width: 2.2, color: "#ef4444" } } },
    ], this.baseLayout({ yaxis: { title: "Temperature (°C)", gridcolor: "rgba(148,163,184,0.12)" } }), this.config);
  },

  renderCompare(data) {
    const palette = ["#22d3ee", "#f59e0b", "#10b981", "#ef4444", "#94a3b8"];
    const months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
    Plotly.newPlot("chartCompareRain", data.cities.map((c, i) => ({
      x: months, y: c.monthly_climatology.map((m) => m.avg_monthly_rainfall), type: "bar", name: c.name, marker: { color: palette[i % palette.length] },
    })), this.baseLayout({ barmode: "group", yaxis: { title: "Rainfall (mm)", gridcolor: "rgba(148,163,184,0.12)" } }), this.config);

    Plotly.newPlot("chartCompareTemp", data.cities.map((c, i) => ({
      x: months, y: c.monthly_climatology.map((m) => m.temp_mean), mode: "lines+markers", name: c.name, line: { color: palette[i % palette.length], width: 2.5 },
    })), this.baseLayout({ yaxis: { title: "Mean Temp (°C)", gridcolor: "rgba(148,163,184,0.12)" } }), this.config);

    if (document.getElementById("chartCompareHumidity")) {
      Plotly.newPlot("chartCompareHumidity", [{
        type: "bar",
        x: data.cities.map((c) => c.name),
        y: data.cities.map((c) => c.current.humidity ?? 0),
        marker: { color: data.cities.map((_, i) => palette[i % palette.length]) },
        text: data.cities.map((c) => `${c.current.humidity ?? "—"}%`),
        textposition: "outside",
        cliponaxis: false,
        textfont: { color: "#cbd5e1" },
      }], this.baseLayout({
        margin: { l: 44, r: 16, t: 30, b: 36 },
        hovermode: "closest",
        yaxis: { title: "Humidity (%)", range: [0, 115], gridcolor: "rgba(148,163,184,0.12)" },
      }), this.config);
    }

    if (document.getElementById("chartCompareWind")) {
      Plotly.newPlot("chartCompareWind", [{
        type: "bar",
        x: data.cities.map((c) => c.name),
        y: data.cities.map((c) => c.current.wind_speed ?? 0),
        marker: { color: data.cities.map((_, i) => palette[i % palette.length]) },
        text: data.cities.map((c) => `${c.current.wind_speed ?? "—"} km/h`),
        textposition: "outside",
        cliponaxis: false,
        textfont: { color: "#cbd5e1" },
      }], this.baseLayout({
        margin: { l: 44, r: 16, t: 30, b: 36 },
        hovermode: "closest",
        yaxis: { title: "Wind (km/h)", gridcolor: "rgba(148,163,184,0.12)" },
      }), this.config);
    }
  },

  renderFeatureImportance(items) {
    const top = [...items].slice(0, 12).reverse();
    Plotly.newPlot("chartFeatureImp", [{
      type: "bar", orientation: "h", x: top.map((i) => i.importance_pct), y: top.map((i) => i.label),
      marker: { color: "#22d3ee" },
    }], this.baseLayout({
      margin: { l: 185, r: 22, t: 14, b: 38 }, hovermode: "closest",
      xaxis: { title: "Importance (%)", gridcolor: "rgba(148,163,184,0.12)" },
      yaxis: { gridcolor: "rgba(0,0,0,0)" },
    }), this.config);
  },

  renderWhatIf(data) {
    const maxVal = Math.max(data.baseline_prediction, data.simulated_prediction, 1);
    Plotly.newPlot("chartWhatIf", [{
      type: "bar",
      x: ["Baseline Model Output", "Simulated Input Output"],
      y: [data.baseline_prediction, data.simulated_prediction],
      marker: { color: ["#64748b", "#22d3ee"] },
      text: [`${data.baseline_prediction} ${data.unit}`, `${data.simulated_prediction} ${data.unit}`],
      textposition: "outside",
      cliponaxis: false,
      textfont: { color: "#f1f5f9", size: 12 },
    }], this.baseLayout({
      margin: { l: 48, r: 22, t: 34, b: 38 },
      hovermode: "closest",
      yaxis: { title: `${data.unit}`, range: [0, maxVal * 1.24], gridcolor: "rgba(148,163,184,0.12)" },
    }), this.config);
  },

  renderAssistantMiniChart(containerId, chartPayload) {
    const palette = ["#22d3ee", "#f59e0b"];
    const traces = chartPayload.series.map((s, idx) => ({
      x: chartPayload.labels,
      y: s.values,
      name: s.name,
      type: chartPayload.type === "compare_rain" ? "bar" : "scatter",
      mode: "lines+markers",
      line: { color: palette[idx % palette.length], width: 2 },
      marker: { color: palette[idx % palette.length] },
    }));
    Plotly.newPlot(containerId, traces, this.baseLayout({
      margin: { l: 38, r: 10, t: 26, b: 32 },
      title: { text: chartPayload.title, font: { size: 11.5, color: "#cbd5e1" } },
      barmode: "group",
    }), { responsive: true, displayModeBar: false });
  },
};

/* ----- Grand Finale Advanced Chart Renderers ----- */
NexusCharts.renderHourly24 = function (hourly) {
  if (!hourly || !hourly.length) return;
  const times = hourly.map((h) => h.time);
  Plotly.newPlot("chartHourly24", [
    {
      x: times,
      y: hourly.map((h) => h.temperature),
      mode: "lines+markers",
      fill: "tozeroy",
      fillcolor: "rgba(34,211,238,0.12)",
      name: "Temp (°C)",
      line: { color: "#22d3ee", width: 2.5 },
      marker: { size: 5 },
      yaxis: "y",
    },
    {
      x: times,
      y: hourly.map((h) => h.pressure),
      mode: "lines",
      name: "Pressure (hPa)",
      line: { color: "#f59e0b", width: 2, dash: "dot" },
      yaxis: "y2",
    },
  ], this.baseLayout({
    margin: { l: 46, r: 52, t: 18, b: 36 },
    yaxis: { title: "Temp (°C)", gridcolor: "rgba(148,163,184,0.12)" },
    yaxis2: { title: "hPa", overlaying: "y", side: "right", showgrid: false, tickfont: { size: 11, color: "#f59e0b" } },
  }), this.config);

  Plotly.newPlot("chartPrecipProb", [
    {
      x: times,
      y: hourly.map((h) => h.precip_probability ?? 0),
      type: "bar",
      name: "Rain Prob (%)",
      marker: { color: "rgba(56,189,248,0.78)" },
    },
  ], this.baseLayout({
    margin: { l: 40, r: 10, t: 14, b: 26 },
    yaxis: { title: "Rain %", range: [0, 100], gridcolor: "rgba(148,163,184,0.1)" },
    showlegend: false,
  }), { responsive: true, displayModeBar: false });

  Plotly.newPlot("chartWind24", [
    {
      x: times,
      y: hourly.map((h) => h.wind_speed ?? 0),
      mode: "lines",
      fill: "tozeroy",
      fillcolor: "rgba(16,185,129,0.14)",
      name: "Wind (km/h)",
      line: { color: "#10b981", width: 2 },
    },
  ], this.baseLayout({
    margin: { l: 40, r: 10, t: 14, b: 26 },
    yaxis: { title: "km/h", gridcolor: "rgba(148,163,184,0.1)" },
    showlegend: false,
  }), { responsive: true, displayModeBar: false });
};

NexusCharts.renderAnomalyHeatmap = function (hm) {
  if (!hm || !hm.years || !hm.years.length) return;
  Plotly.newPlot("chartAnomalyHeatmap", [{
    type: "heatmap",
    x: hm.months,
    y: hm.years.map(String),
    z: hm.z,
    colorscale: [
      [0.0, "#1d4ed8"],
      [0.3, "#38bdf8"],
      [0.5, "#0f172a"],
      [0.7, "#f59e0b"],
      [1.0, "#dc2626"],
    ],
    zmid: 0,
    colorbar: { title: "Δ°C", tickfont: { color: "#cbd5e1", size: 11 }, titlefont: { color: "#cbd5e1", size: 11 } },
    hovertemplate: "%{y} %{x}: <b>%{z:+.2f}°C</b><extra></extra>",
  }], this.baseLayout({
    margin: { l: 48, r: 22, t: 12, b: 32 },
    hovermode: "closest",
    yaxis: { autorange: "reversed", gridcolor: "rgba(0,0,0,0)" },
  }), this.config);
};

NexusCharts.renderRainDev = function (arr) {
  if (!arr || !arr.length) return;
  const vals = arr.map((r) => r.deviation_mm);
  const lo = Math.min(0, ...vals);
  const hi = Math.max(0, ...vals);
  const pad = Math.max(40, (hi - lo) * 0.22);
  Plotly.newPlot("chartRainDev", [{
    type: "bar",
    x: arr.map((r) => String(r.year)),
    y: vals,
    marker: { color: vals.map((v) => (v >= 0 ? "#22d3ee" : "#f59e0b")) },
    text: vals.map((v) => `${v >= 0 ? "+" : ""}${v} mm`),
    textposition: "outside",
    cliponaxis: false,
    textfont: { color: "#cbd5e1", size: 11 },
  }], this.baseLayout({
    margin: { l: 52, r: 18, t: 32, b: 36 },
    hovermode: "closest",
    yaxis: { title: "Δ Rainfall (mm)", range: [lo - pad * 0.6, hi + pad], gridcolor: "rgba(148,163,184,0.12)", zerolinecolor: "#94a3b8" },
  }), this.config);
};

NexusCharts.renderLocalContributions = function (items, unit) {
  if (!items || !items.length) return;
  const top = [...items].slice(0, 10).reverse();
  Plotly.newPlot("chartLocalContrib", [{
    type: "bar",
    orientation: "h",
    x: top.map((i) => i.impact),
    y: top.map((i) => i.label),
    marker: { color: top.map((i) => (i.impact >= 0 ? "#f59e0b" : "#38bdf8")) },
    hovertemplate: "%{y}: <b>%{x:+.3f} " + unit + "</b><extra></extra>",
  }], this.baseLayout({
    margin: { l: 185, r: 22, t: 14, b: 38 },
    hovermode: "closest",
    xaxis: { title: `Signed Push (${unit})`, gridcolor: "rgba(148,163,184,0.12)", zerolinecolor: "#cbd5e1" },
    yaxis: { gridcolor: "rgba(0,0,0,0)" },
  }), this.config);
};
