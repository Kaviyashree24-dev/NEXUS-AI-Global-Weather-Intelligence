/* NEXUS AI Interactive Global Weather Map (Leaflet.js + Esri Dark Gray Canvas + IDW Heat Field) */
const NexusMap = {
  map: null,
  markersLayer: null,
  heatCanvasLayer: null,
  heatEnabled: false,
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

  windColor(wind) {
    if (wind == null) return "#64748b";
    if (wind < 10) return "#10b981";
    if (wind < 22) return "#38bdf8";
    if (wind < 35) return "#f59e0b";
    return "#ef4444";
  },

  BASEMAPS: {
    satellite: {
      base: "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
      ref: "https://server.arcgisonline.com/ArcGIS/rest/services/Reference/World_Boundaries_and_Places/MapServer/tile/{z}/{y}/{x}",
      attribution: "Imagery &copy; Esri, Maxar, Earthstar Geographics",
    },
    atlas: {
      base: "https://server.arcgisonline.com/ArcGIS/rest/services/NatGeo_World_Map/MapServer/tile/{z}/{y}/{x}",
      ref: null,
      attribution: "Tiles &copy; Esri &mdash; National Geographic",
    },
    topo: {
      base: "https://server.arcgisonline.com/ArcGIS/rest/services/World_Topo_Map/MapServer/tile/{z}/{y}/{x}",
      ref: null,
      attribution: "Tiles &copy; Esri &mdash; USGS, NOAA",
    },
  },
  baseLayer: null,
  refLayer: null,
  basemapStyle: "satellite",

  init(onSelectCity) {
    const container = document.getElementById("globalMap");
    if (!container || this.map) return;

    this.onSelectCity = onSelectCity;
    this.map = L.map("globalMap", { center: [20, 20], zoom: 2, minZoom: 2, maxZoom: 12, worldCopyJump: true });

    this.setBasemap("satellite");

    this.markersLayer = L.layerGroup().addTo(this.map);
    this.map.on("moveend zoomend", () => {
      if (this.heatEnabled) this._drawHeatOverlay();
    });
    this.map.on("click", (e) => {
      const lat = Math.round(e.latlng.lat * 100) / 100;
      const lon = Math.round(e.latlng.lng * 100) / 100;
      if (this.onSelectCity) {
        this.onSelectCity({
          name: `Point (${lat.toFixed(2)}, ${lon.toFixed(2)})`,
          country: "Selected Coordinates",
          admin1: "",
          latitude: lat,
          longitude: lon,
        });
      }
    });
  },

  setBasemap(style) {
    if (!this.map) return;
    const cfg = this.BASEMAPS[style] || this.BASEMAPS.satellite;
    this.basemapStyle = style in this.BASEMAPS ? style : "satellite";
    if (this.baseLayer) this.map.removeLayer(this.baseLayer);
    if (this.refLayer) { this.map.removeLayer(this.refLayer); this.refLayer = null; }
    this.baseLayer = L.tileLayer(cfg.base, { attribution: cfg.attribution, maxZoom: 16 }).addTo(this.map);
    if (cfg.ref) {
      this.refLayer = L.tileLayer(cfg.ref, { maxZoom: 16, opacity: 0.9 }).addTo(this.map);
    }
    this.baseLayer.bringToBack?.();
    if (this.heatCanvasLayer) this.heatCanvasLayer.bringToFront?.();
    if (this.markersLayer) this.markersLayer.bringToFront?.();
  },

  setLayer(mode) {
    this.layerMode = mode;
    const legend = document.getElementById("mapLegend");
    if (legend) {
      if (mode === "rain") {
        legend.innerHTML = `<span class="legend-dot" style="background:#475569"></span><span>Dry</span><span class="legend-dot" style="background:#38bdf8"></span><span>&lt;5 mm</span><span class="legend-dot" style="background:#0284c7"></span><span>5–20 mm</span><span class="legend-dot" style="background:#22d3ee"></span><span>&gt;20 mm</span>`;
      } else if (mode === "wind") {
        legend.innerHTML = `<span class="legend-dot" style="background:#10b981"></span><span>&lt;10 km/h</span><span class="legend-dot" style="background:#38bdf8"></span><span>10–22</span><span class="legend-dot" style="background:#f59e0b"></span><span>22–35</span><span class="legend-dot" style="background:#ef4444"></span><span>&gt;35 km/h</span>`;
      } else {
        legend.innerHTML = `<span class="legend-dot temp-cold"></span><span>&lt;10°C</span><span class="legend-dot temp-mild"></span><span>10–22°C</span><span class="legend-dot temp-warm"></span><span>22–30°C</span><span class="legend-dot temp-hot"></span><span>&gt;30°C</span>`;
      }
      if (this.heatEnabled) {
        legend.innerHTML += `<span style="margin-left:auto;font-size:10.5px;color:#22d3ee;">Station-interpolated field</span>`;
      }
    }
    if (this.lastCities.length) this.renderStations(this.lastCities, this.lastActive);
    if (this.heatEnabled) this._drawHeatOverlay();
  },

  toggleHeatField() {
    this.heatEnabled = !this.heatEnabled;
    if (this.heatEnabled) {
      this._drawHeatOverlay();
    } else if (this.heatCanvasLayer) {
      this.map.removeLayer(this.heatCanvasLayer);
      this.heatCanvasLayer = null;
    }
    this.setLayer(this.layerMode);
    return this.heatEnabled;
  },

  _drawHeatOverlay() {
    if (!this.map || !this.lastCities.length) return;
    if (this.heatCanvasLayer) {
      this.map.removeLayer(this.heatCanvasLayer);
      this.heatCanvasLayer = null;
    }

    const bounds = this.map.getBounds();
    const size = this.map.getSize();
    const canvas = document.createElement("canvas");
    const scale = 3; // lightweight crisp downsampled interpolation canvas
    const cw = Math.max(80, Math.floor(size.x / scale));
    const ch = Math.max(60, Math.floor(size.y / scale));
    canvas.width = cw;
    canvas.height = ch;
    const ctx = canvas.getContext("2d");

    const pts = this.lastCities
      .map((c) => {
        const pt = this.map.latLngToContainerPoint([c.latitude, c.longitude]);
        const val = this.layerMode === "rain" ? (c.precipitation_today || 0) : this.layerMode === "wind" ? (c.wind_speed || 0) : (c.temperature ?? 15);
        return { x: pt.x / scale, y: pt.y / scale, v: val };
      });

    const img = ctx.createImageData(cw, ch);
    for (let y = 0; y < ch; y++) {
      for (let x = 0; x < cw; x++) {
        let num = 0, den = 0;
        for (let i = 0; i < pts.length; i++) {
          const dx = x - pts[i].x, dy = y - pts[i].y;
          const d2 = dx * dx + dy * dy + 140;
          const w = 1 / (d2 * d2);
          num += w * pts[i].v;
          den += w;
        }
        const val = num / den;
        let r = 14, g = 165, b = 233, a = 62;
        if (this.layerMode === "rain") {
          const t = Math.min(1, val / 30);
          r = 12; g = Math.round(110 + t * 120); b = Math.round(180 + t * 75); a = Math.round(18 + t * 95);
        } else if (this.layerMode === "wind") {
          const t = Math.min(1, val / 40);
          r = Math.round(16 + t * 225); g = Math.round(185 - t * 95); b = Math.round(130 - t * 65); a = Math.round(35 + t * 70);
        } else {
          // Temperature: blue (-5) -> teal (15) -> amber (26) -> coral (35+)
          const t = Math.max(0, Math.min(1, (val + 2) / 36));
          if (t < 0.45) {
            const k = t / 0.45;
            r = Math.round(37 * (1 - k) + 20 * k);
            g = Math.round(99 * (1 - k) + 184 * k);
            b = Math.round(235 * (1 - k) + 166 * k);
          } else {
            const k = (t - 0.45) / 0.55;
            r = Math.round(20 * (1 - k) + 239 * k);
            g = Math.round(184 * (1 - k) + 68 * k);
            b = Math.round(166 * (1 - k) + 68 * k);
          }
          a = 68;
        }
        const idx = (y * cw + x) * 4;
        img.data[idx] = r; img.data[idx + 1] = g; img.data[idx + 2] = b; img.data[idx + 3] = a;
      }
    }
    ctx.putImageData(img, 0, 0);

    this.heatCanvasLayer = L.imageOverlay(canvas.toDataURL(), bounds, { opacity: 0.78, interactive: false }).addTo(this.map);
    this.markersLayer.bringToFront?.();
  },

  renderStations(cities, activeCity) {
    if (!this.map) return;
    this.lastCities = cities;
    this.lastActive = activeCity;
    this.markersLayer.clearLayers();

    cities.forEach((city) => {
      const color = this.layerMode === "rain" ? this.rainColor(city.precipitation_today)
        : this.layerMode === "wind" ? this.windColor(city.wind_speed)
        : this.tempColor(city.temperature);
      const isSelected = activeCity && Math.abs(city.latitude - activeCity.latitude) < 0.05 && Math.abs(city.longitude - activeCity.longitude) < 0.05;
      const radius = this.layerMode === "rain"
        ? Math.min(18, Math.max(7, 7 + (city.precipitation_today || 0) * 0.25))
        : (isSelected ? 11 : 8);

      const marker = L.circleMarker([city.latitude, city.longitude], {
        radius, fillColor: color, color: isSelected ? "#22d3ee" : "#ffffff",
        weight: isSelected ? 3 : 1.5, opacity: 1, fillOpacity: 0.92,
      });

      const tempText = city.temperature != null ? `${city.temperature.toFixed(1)}°C` : "—";
      const rainText = `${(city.precipitation_today || 0).toFixed(1)} mm`;
      const windText = `${city.wind_speed ?? "—"} km/h`;
      const label = this.layerMode === "rain" ? rainText : this.layerMode === "wind" ? windText : tempText;

      marker.bindTooltip(`${city.name}: ${label}`, { direction: "top", offset: [0, -8] });
      marker.bindPopup(`
        <div style="font-family: Inter, sans-serif; min-width: 170px; color: #0f172a;">
          <div style="font-weight: 700; font-size: 13px;">${escapeHtml(city.name)}, ${escapeHtml(city.country || "")}</div>
          <div style="font-size: 11.5px; color: #475569; margin: 2px 0 6px;">${escapeHtml(city.condition || "")}</div>
          <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 3px; font-size: 11px; font-family: JetBrains Mono, monospace;">
            <span>Temp: <b>${tempText}</b></span><span>RH: <b>${city.humidity ?? "—"}%</b></span>
            <span>Wind: <b>${windText}</b></span><span>Rain: <b>${rainText}</b></span>
          </div>
        </div>`);
      marker.on("click", () => {
        if (this.onSelectCity) {
          this.onSelectCity({ name: city.name, country: city.country, admin1: city.admin1 || "", latitude: city.latitude, longitude: city.longitude });
        }
      });
      marker.addTo(this.markersLayer);
    });

    if (this.heatEnabled) this._drawHeatOverlay();
  },

  focusCity(city) {
    if (this.map) this.map.setView([city.latitude, city.longitude], 4, { animate: true, duration: 0.6 });
  },

  invalidate() {
    if (this.map) setTimeout(() => { this.map.invalidateSize(); if (this.heatEnabled) this._drawHeatOverlay(); }, 120);
  },
};
