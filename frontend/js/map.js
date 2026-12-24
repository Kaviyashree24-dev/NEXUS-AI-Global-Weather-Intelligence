/* NEXUS AI Interactive Global Weather Map (Leaflet.js + Esri Dark Gray Canvas) */
const NexusMap = {
  map: null,
  markersLayer: null,
  layerMode: "temp",
  lastCities: [],
  lastActive: null,

  tempColor(temp) {
    if (temp == null) return "#64748b";
    if (temp < 10) return "#3b82f6";
    if (temp < 22) return "#14b8a6";
    if (temp < 30) return "#f59e0b";
    return "#ef4444";
  },

  rainColor(rain) {
    if (rain == null || rain < 0.2) return "#475569";
    if (rain < 5) return "#38bdf8";
    if (rain < 20) return "#0284c7";
    return "#22d3ee";
  },

  init(onSelectCity) {
    const container = document.getElementById("globalMap");
    if (!container || this.map) return;

    this.onSelectCity = onSelectCity;
    this.map = L.map("globalMap", { center: [20, 30], zoom: 2, minZoom: 2, maxZoom: 12, worldCopyJump: true });

    L.tileLayer(
      "https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Dark_Gray_Base/MapServer/tile/{z}/{y}/{x}",
      { attribution: "Tiles &copy; Esri &mdash; Esri, DeLorme, NAVTEQ", maxZoom: 16 }
    ).addTo(this.map);

    L.tileLayer(
      "https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Dark_Gray_Reference/MapServer/tile/{z}/{y}/{x}",
      { maxZoom: 16, opacity: 0.72 }
    ).addTo(this.map);

    this.markersLayer = L.layerGroup().addTo(this.map);
  },

  setLayer(mode) {
    this.layerMode = mode;
    const legend = document.getElementById("mapLegend");
    if (legend) {
      legend.innerHTML = mode === "rain"
        ? `<span class="legend-dot" style="background:#475569"></span><span>Dry</span><span class="legend-dot" style="background:#38bdf8"></span><span>&lt;5 mm</span><span class="legend-dot" style="background:#0284c7"></span><span>5–20 mm</span><span class="legend-dot" style="background:#22d3ee"></span><span>&gt;20 mm</span>`
        : `<span class="legend-dot temp-cold"></span><span>&lt;10°C</span><span class="legend-dot temp-mild"></span><span>10–22°C</span><span class="legend-dot temp-warm"></span><span>22–30°C</span><span class="legend-dot temp-hot"></span><span>&gt;30°C</span>`;
    }
    if (this.lastCities.length) this.renderStations(this.lastCities, this.lastActive);
  },

  renderStations(cities, activeCity) {
    if (!this.map) return;
    this.lastCities = cities;
    this.lastActive = activeCity;
    this.markersLayer.clearLayers();

    cities.forEach((city) => {
      const color = this.layerMode === "rain" ? this.rainColor(city.precipitation_today) : this.tempColor(city.temperature);
      const isSelected = activeCity && Math.abs(city.latitude - activeCity.latitude) < 0.05 && Math.abs(city.longitude - activeCity.longitude) < 0.05;
      const radius = this.layerMode === "rain"
        ? Math.min(18, Math.max(7, 7 + (city.precipitation_today || 0) * 0.25))
        : (isSelected ? 11 : 8);

      const marker = L.circleMarker([city.latitude, city.longitude], {
        radius, fillColor: color, color: isSelected ? "#22d3ee" : "#ffffff",
        weight: isSelected ? 3 : 1.5, opacity: 1, fillOpacity: 0.9,
      });

      const tempText = city.temperature != null ? `${city.temperature.toFixed(1)}°C` : "—";
      const rainText = `${(city.precipitation_today || 0).toFixed(1)} mm`;
      const popupHtml = `
        <div style="font-family: Inter, sans-serif; min-width: 170px; color: #0f172a;">
          <div style="font-weight: 700; font-size: 13px;">${escapeHtml(city.name)}, ${escapeHtml(city.country || "")}</div>
          <div style="font-size: 11.5px; color: #475569; margin: 2px 0 6px;">${escapeHtml(city.condition || "")}</div>
          <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 3px; font-size: 11px; font-family: JetBrains Mono, monospace;">
            <span>Temp: <b>${tempText}</b></span><span>RH: <b>${city.humidity ?? "—"}%</b></span>
            <span>Wind: <b>${city.wind_speed ?? "—"} km/h</b></span><span>Rain: <b>${rainText}</b></span>
          </div>
        </div>
      `;

      marker.bindTooltip(`${city.name}: ${this.layerMode === "rain" ? rainText : tempText}`, { direction: "top", offset: [0, -8] });
      marker.bindPopup(popupHtml);
      marker.on("click", () => {
        if (this.onSelectCity) {
          this.onSelectCity({ name: city.name, country: city.country, admin1: city.admin1 || "", latitude: city.latitude, longitude: city.longitude });
        }
      });
      marker.addTo(this.markersLayer);
    });
  },

  focusCity(city) {
    if (this.map) this.map.setView([city.latitude, city.longitude], 4, { animate: true, duration: 0.6 });
  },

  invalidate() {
    if (this.map) setTimeout(() => this.map.invalidateSize(), 120);
  },
};
