/* NEXUS AI Interactive Global Weather Map
 * - Esri Natural-Color Satellite Earth / Atlas / Terrain basemaps (keyless)
 * - Live RainViewer Global Precipitation Radar (13 past frames + playback)
 * - Station-interpolated Animated Wind Flow Streamlines (live Open-Meteo vectors)
 * - IDW Thermal / Rain / Wind Canvas Heat Field
 * - Atmospheric Floating Weather Station Pins (with pulsing ripple on wet/selected)
 */
const NexusMap = {
  map: null,
  markersLayer: null,
  heatCanvasLayer: null,
  radarLayer: null,
  radarFrames: [],
  radarHost: "",
  radarIndex: -1,
  radarEnabled: true,
  radarOpacity: 0.72,
  radarPlaying: false,
  radarTimer: null,
  windCanvas: null,
  windCtx: null,
  windParticles: [],
  windEnabled: true,
  windRaf: null,
  rainCanvas: null,
  rainCtx: null,
  rainEnabled: true,
  rainRaf: null,
  rainZones: [],
  snowEnabled: true,
  snowZones: [],
  tsunamiLayer: null,
  tsunamiEnabled: true,
  tsunamiData: null,
  heatEnabled: false,
  layerMode: "temp",
  lastCities: [],
  lastActive: null,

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

  weatherGlyph(icon, rain) {
    if (icon === "storm") return "⛈";
    if (icon === "rain-heavy" || (rain || 0) >= 10) return "🌧";
    if (icon === "rain" || icon === "drizzle" || (rain || 0) >= 0.3) return "🌦";
    if (icon === "snow") return "❄";
    if (icon === "fog") return "🌫";
    if (icon === "cloud") return "☁";
    if (icon === "cloud-sun") return "⛅";
    return "☀";
  },

  tempColor(temp) {
    if (temp == null) return "#64748b";
    if (temp < 10) return "#38bdf8";
    if (temp < 22) return "#2dd4bf";
    if (temp < 30) return "#f59e0b";
    return "#ef4444";
  },

  rainColor(rain) {
    if (rain == null || rain < 0.2) return "#64748b";
    if (rain < 5) return "#38bdf8";
    if (rain < 20) return "#0ea5e9";
    return "#a855f7";
  },

  windColor(wind) {
    if (wind == null) return "#64748b";
    if (wind < 10) return "#34d399";
    if (wind < 22) return "#38bdf8";
    if (wind < 35) return "#f59e0b";
    return "#ef4444";
  },

  init(onSelectCity) {
    const container = document.getElementById("globalMap");
    if (!container || this.map) return;

    this.onSelectCity = onSelectCity;
    this.map = L.map("globalMap", { center: [20, 20], zoom: 2, minZoom: 2, maxZoom: 12, worldCopyJump: true });

    this.setBasemap("satellite");
    this.markersLayer = L.layerGroup().addTo(this.map);

    // Mount Wind Streamline Canvas overlay inside map container
    this.windCanvas = document.createElement("canvas");
    this.windCanvas.className = "wind-flow-canvas";
    container.appendChild(this.windCanvas);
    this.windCtx = this.windCanvas.getContext("2d");
    this._resizeWindCanvas();

    // Mount Localized Falling Rain Drops Canvas overlay inside map container
    this.rainCanvas = document.createElement("canvas");
    this.rainCanvas.className = "rain-drops-canvas";
    container.appendChild(this.rainCanvas);
    this.rainCtx = this.rainCanvas.getContext("2d");
    this._resizeRainCanvas();

    this.map.on("moveend zoomend resize", () => {
      if (this.heatEnabled) this._drawHeatOverlay();
      this._resizeWindCanvas();
      this._resetWindParticles();
      this._resizeRainCanvas();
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

    // Load real live RainViewer precipitation radar & USGS tsunami/seismic feeds automatically
    this.tsunamiLayer = L.layerGroup().addTo(this.map);
    this.loadRadar();
    this.loadTsunami();
  },

  async loadTsunami() {
    if (!this.map || typeof NexusAPI === "undefined" || !NexusAPI.tsunamiFeed) return;
    try {
      const data = await NexusAPI.tsunamiFeed(false);
      this.tsunamiData = data;
      if (this.tsunamiEnabled) this.renderTsunami();
      if (typeof window.renderWaveOriginNotice === "function") {
        window.renderWaveOriginNotice(data);
      }
    } catch (_) {}
  },

  focusTsunamiEvent(ev) {
    if (!this.map || !ev) return;
    if (!this.tsunamiEnabled) {
      this.toggleTsunami();
      const btn = document.getElementById("layerTsunamiBtn");
      if (btn) btn.classList.add("active");
    }
    this.map.flyTo([ev.latitude, ev.longitude], 5, { duration: 1.0 });
    const marker = this._tsunamiMarkers && this._tsunamiMarkers[ev.id];
    if (marker) {
      setTimeout(() => { try { marker.openPopup(); } catch (_) {} }, 1050);
    }
  },

  renderTsunami() {
    if (!this.map || !this.tsunamiLayer) return;
    this.tsunamiLayer.clearLayers();
    this._tsunamiMarkers = {};
    if (!this.tsunamiEnabled || !this.tsunamiData) return;

    const flagged = this.tsunamiData.tsunami_events || [];
    const quakes = this.tsunamiData.major_quakes || [];

    // Secondary amber dots for major M5.8+ quakes (non-tsunami flagged)
    quakes.forEach((q) => {
      const icon = L.divIcon({
        className: "nx-tsu-wrap",
        iconSize: [0, 0],
        html: `<div class="nx-quake-pin" title="M${q.magnitude}"></div>`,
      });
      const m = L.marker([q.latitude, q.longitude], { icon, zIndexOffset: 240 });
      m.bindTooltip(`Seismic M${q.magnitude}: ${q.place}`, { direction: "top" });
      m.bindPopup(`
        <div style="font-family:Inter,sans-serif;min-width:190px;color:#0f172a;">
          <div style="font-weight:700;font-size:13px;color:#b45309;">M${q.magnitude} Earthquake (No Tsunami Flag)</div>
          <div style="font-size:11.5px;margin:3px 0;">${escapeHtml(q.place)}</div>
          <div style="font-size:11px;font-family:JetBrains Mono,monospace;">Depth: ${q.depth_km ?? "—"} km · ${(q.time_utc || "").slice(0, 16).replace("T", " ")} UTC</div>
          <a href="${escapeHtml(q.usgs_url)}" target="_blank" rel="noopener noreferrer" style="display:inline-block;margin-top:6px;font-size:11px;color:#0284c7;">USGS Report ↗</a>
        </div>`);
      m.on("click", (e) => L.DomEvent.stopPropagation(e));
      m.addTo(this.tsunamiLayer);
    });

    // Primary pulsing concentric wave rings for official USGS tsunami-flagged events
    flagged.forEach((ev) => {
      const icon = L.divIcon({
        className: "nx-tsu-wrap",
        iconSize: [0, 0],
        html: `<div class="nx-tsu-pin"><span>🌊</span><span>M${ev.magnitude}</span></div>`,
      });
      const near = ev.nearest_coastal_cities || [];
      const nearRows = near.slice(0, 4).map((c) => `
        <div style="display:flex;justify-content:space-between;gap:8px;font-size:10.5px;padding:2px 0;border-bottom:1px solid #e2e8f0;">
          <span><strong>${escapeHtml(c.name)}</strong>, ${escapeHtml(c.country)}</span>
          <span style="font-family:JetBrains Mono,monospace;color:#0369a1;white-space:nowrap;">${Number(c.distance_km).toLocaleString()} km · ${escapeHtml(c.eta_label)}</span>
        </div>`).join("");
      const nearBlock = nearRows
        ? `<div style="margin-top:6px;padding:6px 8px;background:#f1f5f9;border-radius:6px;">
            <div style="font-size:10px;font-weight:700;color:#334155;text-transform:uppercase;margin-bottom:3px;">Nearest Coastal Cities (Deep-Water ETA ~700 km/h)</div>
            ${nearRows}
          </div>`
        : "";
      const m = L.marker([ev.latitude, ev.longitude], { icon, zIndexOffset: 900 });
      m.bindTooltip(`WAVE ORIGIN · M${ev.magnitude}: ${ev.place}`, { direction: "top", offset: [0, -14] });
      m.bindPopup(`
        <div style="font-family:Inter,sans-serif;min-width:260px;max-width:310px;color:#0f172a;">
          <div style="font-weight:700;font-size:13px;color:#be123c;">🌊 Wave-Generation Origin · M${ev.magnitude}</div>
          <div style="font-size:12px;font-weight:600;margin:3px 0;">${escapeHtml(ev.place)}</div>
          <div style="font-size:10.5px;font-family:JetBrains Mono,monospace;color:#334155;">${ev.latitude}°, ${ev.longitude}° · Depth ${ev.depth_km ?? "—"} km · ${(ev.time_utc || "").slice(0, 16).replace("T", " ")} UTC</div>
          ${nearBlock}
          <div style="font-size:10px;color:#475569;margin-top:6px;">Approx. open-ocean travel time only. Follow official coastal warnings:</div>
          <div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:4px;font-size:11px;">
            <a href="${escapeHtml(ev.usgs_url)}" target="_blank" rel="noopener noreferrer" style="color:#0284c7;">USGS ↗</a>
            <a href="https://www.tsunami.gov/" target="_blank" rel="noopener noreferrer" style="color:#0284c7;">NOAA Tsunami.gov ↗</a>
            <a href="https://tsunami.incois.gov.in/" target="_blank" rel="noopener noreferrer" style="color:#0284c7;">INCOIS India ↗</a>
          </div>
        </div>`);
      m.on("click", (e) => L.DomEvent.stopPropagation(e));
      m.addTo(this.tsunamiLayer);
      if (ev.id) this._tsunamiMarkers[ev.id] = m;
    });
  },

  toggleTsunami() {
    this.tsunamiEnabled = !this.tsunamiEnabled;
    if (this.tsunamiEnabled) {
      if (this.tsunamiData) this.renderTsunami();
      else this.loadTsunami();
    } else if (this.tsunamiLayer) {
      this.tsunamiLayer.clearLayers();
    }
    return this.tsunamiEnabled;
  },

  setBasemap(style) {
    if (!this.map) return;
    const cfg = this.BASEMAPS[style] || this.BASEMAPS.satellite;
    this.basemapStyle = style in this.BASEMAPS ? style : "satellite";
    if (this.baseLayer) this.map.removeLayer(this.baseLayer);
    if (this.refLayer) { this.map.removeLayer(this.refLayer); this.refLayer = null; }
    this.baseLayer = L.tileLayer(cfg.base, { attribution: cfg.attribution, maxZoom: 16 }).addTo(this.map);
    if (cfg.ref) {
      this.refLayer = L.tileLayer(cfg.ref, { maxZoom: 16, opacity: 0.88 }).addTo(this.map);
    }
    this.baseLayer.bringToBack?.();
    if (this.radarLayer) this.radarLayer.bringToFront?.();
    if (this.heatCanvasLayer) this.heatCanvasLayer.bringToFront?.();
    if (this.markersLayer) this.markersLayer.bringToFront?.();
  },

  /* ---------------- Live RainViewer Global Precipitation Radar ---------------- */
  async loadRadar() {
    const label = document.getElementById("radarTimeLabel");
    try {
      const resp = await fetch("https://api.rainviewer.com/public/weather-maps.json");
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const data = await resp.json();
      this.radarHost = data.host || "https://tilecache.rainviewer.com";
      this.radarFrames = (data.radar && data.radar.past) || [];
      if (!this.radarFrames.length) throw new Error("No radar frames");

      const slider = document.getElementById("radarFrameSlider");
      if (slider) {
        slider.min = "0";
        slider.max = String(this.radarFrames.length - 1);
        slider.value = String(this.radarFrames.length - 1);
      }
      this.radarIndex = this.radarFrames.length - 1;
      if (this.radarEnabled) this.setRadarFrame(this.radarIndex);
      else if (label) label.textContent = "Radar paused";
    } catch (_) {
      if (label) label.textContent = "Radar unavailable";
    }
  },

  setRadarFrame(index) {
    if (!this.map || !this.radarFrames.length) return;
    const clamped = Math.max(0, Math.min(this.radarFrames.length - 1, index));
    this.radarIndex = clamped;
    const frame = this.radarFrames[clamped];
    const url = `${this.radarHost}${frame.path}/256/{z}/{x}/{y}/4/1_1.png`;
    if (this.radarLayer) this.map.removeLayer(this.radarLayer);
    this.radarLayer = L.tileLayer(url, {
      opacity: this.radarOpacity,
      maxZoom: 12,
      zIndex: 350,
      attribution: "Radar &copy; RainViewer",
    }).addTo(this.map);

    const slider = document.getElementById("radarFrameSlider");
    if (slider) slider.value = String(clamped);
    const label = document.getElementById("radarTimeLabel");
    if (label) {
      const dt = new Date(frame.time * 1000);
      label.textContent = `${dt.toISOString().slice(11, 16)} UTC · Live`;
    }
  },

  toggleRadar() {
    this.radarEnabled = !this.radarEnabled;
    if (this.radarEnabled) {
      if (this.radarFrames.length) this.setRadarFrame(this.radarIndex >= 0 ? this.radarIndex : this.radarFrames.length - 1);
      else this.loadRadar();
    } else {
      this.stopRadarPlay();
      if (this.radarLayer && this.map) {
        this.map.removeLayer(this.radarLayer);
        this.radarLayer = null;
      }
      const label = document.getElementById("radarTimeLabel");
      if (label) label.textContent = "Radar hidden";
    }
    return this.radarEnabled;
  },

  setRadarOpacity(val) {
    this.radarOpacity = Math.max(0.1, Math.min(1, Number(val)));
    if (this.radarLayer) this.radarLayer.setOpacity(this.radarOpacity);
  },

  toggleRadarPlay() {
    if (this.radarPlaying) {
      this.stopRadarPlay();
      return false;
    }
    if (!this.radarEnabled) this.toggleRadar();
    if (!this.radarFrames.length) return false;
    this.radarPlaying = true;
    const btn = document.getElementById("radarPlayBtn");
    if (btn) btn.textContent = "⏸";
    this.radarTimer = setInterval(() => {
      const next = (this.radarIndex + 1) % this.radarFrames.length;
      this.setRadarFrame(next);
    }, 650);
    return true;
  },

  stopRadarPlay() {
    this.radarPlaying = false;
    if (this.radarTimer) {
      clearInterval(this.radarTimer);
      this.radarTimer = null;
    }
    const btn = document.getElementById("radarPlayBtn");
    if (btn) btn.textContent = "▶";
  },

  /* ---------------- Animated Station-Interpolated Wind Streamlines ---------------- */
  _resizeWindCanvas() {
    if (!this.map || !this.windCanvas) return;
    const size = this.map.getSize();
    this.windCanvas.width = Math.max(10, size.x);
    this.windCanvas.height = Math.max(10, size.y);
  },

  _windVectors() {
    if (!this.map || !this.lastCities.length) return [];
    return this.lastCities.map((c) => {
      const pt = this.map.latLngToContainerPoint([c.latitude, c.longitude]);
      const spd = Math.max(3, Number(c.wind_speed ?? 12));
      // Meteorological wind direction = FROM which wind blows -> convert to flow vector TO direction
      const dirRad = (((Number(c.wind_direction ?? 225) + 180) % 360) * Math.PI) / 180;
      return { x: pt.x, y: pt.y, u: Math.sin(dirRad) * spd, v: -Math.cos(dirRad) * spd };
    });
  },

  _sampleWind(x, y, vecs) {
    let su = 0, sv = 0, den = 0;
    for (let i = 0; i < vecs.length; i++) {
      const dx = x - vecs[i].x, dy = y - vecs[i].y;
      const w = 1 / (dx * dx + dy * dy + 2400);
      su += w * vecs[i].u;
      sv += w * vecs[i].v;
      den += w;
    }
    if (!den) return { u: 0.6, v: -0.1, spd: 8 };
    const u = su / den, v = sv / den;
    return { u, v, spd: Math.hypot(u, v) };
  },

  _resetWindParticles() {
    if (!this.windCanvas) return;
    const w = this.windCanvas.width, h = this.windCanvas.height;
    const count = Math.min(180, Math.max(90, Math.floor((w * h) / 2600)));
    this.windParticles = Array.from({ length: count }, () => ({
      x: Math.random() * w,
      y: Math.random() * h,
      age: Math.floor(Math.random() * 65),
      maxAge: 55 + Math.floor(Math.random() * 55),
    }));
    if (this.windCtx) this.windCtx.clearRect(0, 0, w, h);
  },

  startWindFlow() {
    if (!this.windEnabled || this.windRaf || !this.windCanvas) return;
    if (!this.windParticles.length) this._resetWindParticles();
    const step = () => {
      if (!this.windEnabled || !this.map || !this.windCtx) {
        this.windRaf = null;
        return;
      }
      const w = this.windCanvas.width, h = this.windCanvas.height;
      const ctx = this.windCtx;
      // Soft trail fade
      ctx.globalCompositeOperation = "destination-in";
      ctx.fillStyle = "rgba(0, 0, 0, 0.90)";
      ctx.fillRect(0, 0, w, h);
      ctx.globalCompositeOperation = "source-over";

      const vecs = this._windVectors();
      ctx.lineWidth = 1.3;
      for (let i = 0; i < this.windParticles.length; i++) {
        const p = this.windParticles[i];
        const s = this._sampleWind(p.x, p.y, vecs);
        const scale = 0.085;
        const nx = p.x + s.u * scale;
        const ny = p.y + s.v * scale;
        const alpha = Math.sin((p.age / p.maxAge) * Math.PI) * 0.72;
        ctx.strokeStyle = s.spd > 20
          ? `rgba(125, 211, 252, ${alpha.toFixed(2)})`
          : `rgba(56, 217, 232, ${(alpha * 0.85).toFixed(2)})`;
        ctx.beginPath();
        ctx.moveTo(p.x, p.y);
        ctx.lineTo(nx, ny);
        ctx.stroke();

        p.x = nx; p.y = ny; p.age += 1;
        if (p.age >= p.maxAge || p.x < 0 || p.x > w || p.y < 0 || p.y > h) {
          p.x = Math.random() * w;
          p.y = Math.random() * h;
          p.age = 0;
        }
      }
      this.windRaf = requestAnimationFrame(step);
    };
    this.windRaf = requestAnimationFrame(step);
  },

  toggleWindFlow() {
    this.windEnabled = !this.windEnabled;
    if (this.windEnabled) {
      this._resetWindParticles();
      this.startWindFlow();
    } else if (this.windCtx && this.windCanvas) {
      this.windCtx.clearRect(0, 0, this.windCanvas.width, this.windCanvas.height);
    }
    return this.windEnabled;
  },

  /* ---------------- Localized Falling Rain Drops & Drifting Snowflakes ---------------- */
  _isSnowingStation(city) {
    if (!city) return false;
    const snowNow = Number(city.snowfall || 0);
    const snowDay = Number(city.snowfall_today || 0);
    const temp = city.temperature != null ? Number(city.temperature) : 99;
    const livePrecip = Number(city.precipitation || 0);
    const dayRain = Number(city.precipitation_today || 0);
    const snowCode = [56, 57, 66, 67, 71, 73, 75, 77, 85, 86].includes(Number(city.weather_code));
    if (city.icon === "snow" || snowCode || snowNow > 0 || snowDay >= 0.1) return true;
    // Sub-zero / freezing precipitation (e.g., Toronto at -0.9°C with 8.7mm precip)
    return temp <= 0.5 && (livePrecip > 0 || dayRain >= 0.5);
  },

  _isRainingStation(city) {
    if (!city || this._isSnowingStation(city)) return false;
    const livePrecip = Number(city.precipitation || 0);
    const dayRain = Number(city.precipitation_today || 0);
    const wetIcon = ["drizzle", "rain", "rain-heavy", "storm"].includes(city.icon);
    return livePrecip > 0 || wetIcon || dayRain >= 0.5;
  },

  _rainIntensity(city) {
    const livePrecip = Number(city.precipitation || 0);
    const dayRain = Number(city.precipitation_today || 0);
    const heavy = city.icon === "storm" || city.icon === "rain-heavy" || livePrecip >= 3 || dayRain >= 20;
    const moderate = city.icon === "rain" || livePrecip >= 0.5 || dayRain >= 5;
    if (heavy) return { level: "heavy", count: 16, speed: 2.3, len: 13, radius: 42, color: "rgba(125, 211, 252, 0.92)", splash: "rgba(168, 85, 247, 0.62)", halo: "rgba(14, 165, 233, 0.16)" };
    if (moderate) return { level: "moderate", count: 11, speed: 1.85, len: 10, radius: 34, color: "rgba(56, 189, 248, 0.88)", splash: "rgba(56, 217, 232, 0.55)", halo: "rgba(56, 189, 248, 0.12)" };
    return { level: "light", count: 7, speed: 1.35, len: 7.5, radius: 26, color: "rgba(186, 230, 253, 0.8)", splash: "rgba(125, 211, 252, 0.42)", halo: "rgba(125, 211, 252, 0.08)" };
  },

  _snowIntensity(city) {
    const snowDay = Number(city.snowfall_today || 0);
    const snowNow = Number(city.snowfall || 0);
    const dayPrecip = Number(city.precipitation_today || 0);
    const heavy = snowNow >= 1.0 || snowDay >= 5.0 || dayPrecip >= 15;
    if (heavy) return { level: "heavy", count: 18, speed: 0.65, size: 2.6, radius: 44, halo: "rgba(224, 242, 254, 0.24)" };
    return { level: "light", count: 13, speed: 0.45, size: 2.2, radius: 36, halo: "rgba(224, 242, 254, 0.17)" };
  },

  _resizeRainCanvas() {
    if (!this.map || !this.rainCanvas) return;
    const size = this.map.getSize();
    this.rainCanvas.width = Math.max(10, size.x);
    this.rainCanvas.height = Math.max(10, size.y);
  },

  _buildRainZones() {
    this.rainZones = [];
    if (!this.lastCities.length) return;
    this.lastCities.forEach((city) => {
      if (!this._isRainingStation(city)) return;
      const cfg = this._rainIntensity(city);
      const drops = Array.from({ length: cfg.count }, () => ({
        ox: (Math.random() - 0.5) * cfg.radius * 1.9,
        oy: Math.random() * 54 - 36,
        spd: cfg.speed * (0.8 + Math.random() * 0.45),
        len: cfg.len * (0.75 + Math.random() * 0.45),
        alpha: 0.55 + Math.random() * 0.45,
      }));
      const splashes = Array.from({ length: cfg.level === "heavy" ? 3 : 2 }, (_, idx) => ({
        ox: (Math.random() - 0.5) * cfg.radius * 1.1,
        phase: (idx / 3) + Math.random() * 0.25,
      }));
      this.rainZones.push({ city, cfg, drops, splashes });
    });
  },

  _buildSnowZones() {
    this.snowZones = [];
    if (!this.lastCities.length) return;
    this.lastCities.forEach((city) => {
      if (!this._isSnowingStation(city)) return;
      const cfg = this._snowIntensity(city);
      const flakes = Array.from({ length: cfg.count }, () => ({
        ox: (Math.random() - 0.5) * cfg.radius * 1.9,
        oy: Math.random() * 58 - 40,
        spd: cfg.speed * (0.7 + Math.random() * 0.6),
        r: cfg.size * (0.65 + Math.random() * 0.75),
        phase: Math.random() * Math.PI * 2,
        sway: 0.35 + Math.random() * 0.45,
        alpha: 0.68 + Math.random() * 0.32,
        star: Math.random() > 0.55,
      }));
      this.snowZones.push({ city, cfg, flakes });
    });
  },

  _drawSnowflake(ctx, x, y, r, star) {
    if (!star) {
      ctx.beginPath();
      ctx.arc(x, y, r, 0, Math.PI * 2);
      ctx.fill();
      return;
    }
    ctx.lineWidth = 1.0;
    ctx.beginPath();
    for (let k = 0; k < 3; k++) {
      const a = (k * Math.PI) / 3;
      const dx = Math.cos(a) * (r * 1.45);
      const dy = Math.sin(a) * (r * 1.45);
      ctx.moveTo(x - dx, y - dy);
      ctx.lineTo(x + dx, y + dy);
    }
    ctx.stroke();
  },

  startRainDrops() {
    if ((!this.rainEnabled && !this.snowEnabled) || this.rainRaf || !this.rainCanvas) return;
    if (this.rainEnabled && !this.rainZones.length) this._buildRainZones();
    if (this.snowEnabled && !this.snowZones.length) this._buildSnowZones();
    const frame = () => {
      if ((!this.rainEnabled && !this.snowEnabled) || !this.map || !this.rainCtx) {
        this.rainRaf = null;
        return;
      }
      const w = this.rainCanvas.width, h = this.rainCanvas.height;
      const ctx = this.rainCtx;
      ctx.clearRect(0, 0, w, h);

      // 1. Falling rain drops over rainy locations
      if (this.rainEnabled) {
        for (let z = 0; z < this.rainZones.length; z++) {
          const zone = this.rainZones[z];
          const pt = this.map.latLngToContainerPoint([zone.city.latitude, zone.city.longitude]);
          if (pt.x < -80 || pt.x > w + 80 || pt.y < -80 || pt.y > h + 80) continue;

          const { cfg, drops, splashes } = zone;
          const baseY = pt.y + 18;

          const grad = ctx.createRadialGradient(pt.x, pt.y - 26, 2, pt.x, pt.y - 26, cfg.radius * 0.95);
          grad.addColorStop(0, cfg.halo);
          grad.addColorStop(1, "rgba(0,0,0,0)");
          ctx.fillStyle = grad;
          ctx.beginPath();
          ctx.ellipse(pt.x, pt.y - 26, cfg.radius, cfg.radius * 0.42, 0, 0, Math.PI * 2);
          ctx.fill();

          ctx.lineCap = "round";
          for (let i = 0; i < drops.length; i++) {
            const d = drops[i];
            const x = pt.x + d.ox;
            const y = pt.y + d.oy;
            const tilt = -2.2;
            ctx.strokeStyle = cfg.color;
            ctx.globalAlpha = d.alpha;
            ctx.lineWidth = cfg.level === "heavy" ? 1.85 : 1.4;
            ctx.beginPath();
            ctx.moveTo(x, y);
            ctx.lineTo(x + tilt, y + d.len);
            ctx.stroke();

            ctx.fillStyle = "#e0f2fe";
            ctx.beginPath();
            ctx.arc(x + tilt, y + d.len, cfg.level === "heavy" ? 1.25 : 0.95, 0, Math.PI * 2);
            ctx.fill();

            d.oy += d.spd;
            d.ox -= d.spd * 0.22;
            if (pt.y + d.oy > baseY) {
              d.oy = -38 - Math.random() * 12;
              d.ox = (Math.random() - 0.5) * cfg.radius * 1.9;
            }
          }
          ctx.globalAlpha = 1;

          for (let s = 0; s < splashes.length; s++) {
            const sp = splashes[s];
            sp.phase += 0.025;
            if (sp.phase >= 1) {
              sp.phase = 0;
              sp.ox = (Math.random() - 0.5) * cfg.radius * 1.05;
            }
            const rx = 2 + sp.phase * 10;
            const ry = 0.8 + sp.phase * 3.4;
            ctx.strokeStyle = cfg.splash;
            ctx.globalAlpha = (1 - sp.phase) * 0.85;
            ctx.lineWidth = 1.1;
            ctx.beginPath();
            ctx.ellipse(pt.x + sp.ox, baseY, rx, ry, 0, 0, Math.PI * 2);
            ctx.stroke();
          }
          ctx.globalAlpha = 1;
        }
      }

      // 2. Drifting crystalline snowflakes over snowy / freezing-precip locations
      if (this.snowEnabled) {
        for (let z = 0; z < this.snowZones.length; z++) {
          const zone = this.snowZones[z];
          const pt = this.map.latLngToContainerPoint([zone.city.latitude, zone.city.longitude]);
          if (pt.x < -80 || pt.x > w + 80 || pt.y < -80 || pt.y > h + 80) continue;

          const { cfg, flakes } = zone;
          const baseY = pt.y + 20;

          // Cool frosty mist glow above snowy station
          const grad = ctx.createRadialGradient(pt.x, pt.y - 24, 2, pt.x, pt.y - 24, cfg.radius);
          grad.addColorStop(0, cfg.halo);
          grad.addColorStop(1, "rgba(0,0,0,0)");
          ctx.fillStyle = grad;
          ctx.beginPath();
          ctx.ellipse(pt.x, pt.y - 24, cfg.radius, cfg.radius * 0.48, 0, 0, Math.PI * 2);
          ctx.fill();

          ctx.fillStyle = "#f8fafc";
          ctx.strokeStyle = "#e0f2fe";
          for (let i = 0; i < flakes.length; i++) {
            const f = flakes[i];
            f.phase += 0.04;
            f.oy += f.spd;
            f.ox += Math.sin(f.phase) * f.sway;
            if (pt.y + f.oy > baseY) {
              f.oy = -40 - Math.random() * 14;
              f.ox = (Math.random() - 0.5) * cfg.radius * 1.9;
            }
            ctx.globalAlpha = f.alpha;
            this._drawSnowflake(ctx, pt.x + f.ox, pt.y + f.oy, f.r, f.star);
          }
          ctx.globalAlpha = 1;
        }
      }

      this.rainRaf = requestAnimationFrame(frame);
    };
    this.rainRaf = requestAnimationFrame(frame);
  },

  toggleRainDrops() {
    this.rainEnabled = !this.rainEnabled;
    if (this.rainEnabled) {
      this._resizeRainCanvas();
      this._buildRainZones();
      this.startRainDrops();
    } else if (!this.snowEnabled && this.rainCtx && this.rainCanvas) {
      this.rainCtx.clearRect(0, 0, this.rainCanvas.width, this.rainCanvas.height);
    }
    return this.rainEnabled;
  },

  toggleSnow() {
    this.snowEnabled = !this.snowEnabled;
    if (this.snowEnabled) {
      this._resizeRainCanvas();
      this._buildSnowZones();
      this.startRainDrops();
    } else if (!this.rainEnabled && this.rainCtx && this.rainCanvas) {
      this.rainCtx.clearRect(0, 0, this.rainCanvas.width, this.rainCanvas.height);
    }
    return this.snowEnabled;
  },

  /* ---------------- Metric Layer & IDW Heat Field ---------------- */
  setLayer(mode) {
    this.layerMode = mode;
    const legend = document.getElementById("mapLegend");
    if (legend) {
      if (mode === "rain") {
        legend.innerHTML = `<span class="legend-dot" style="background:#64748b"></span><span>Dry</span><span class="legend-dot" style="background:#38bdf8"></span><span>&lt;5 mm</span><span class="legend-dot" style="background:#0ea5e9"></span><span>5–20 mm</span><span class="legend-dot" style="background:#a855f7"></span><span>&gt;20 mm</span>`;
      } else if (mode === "wind") {
        legend.innerHTML = `<span class="legend-dot" style="background:#34d399"></span><span>&lt;10 km/h</span><span class="legend-dot" style="background:#38bdf8"></span><span>10–22</span><span class="legend-dot" style="background:#f59e0b"></span><span>22–35</span><span class="legend-dot" style="background:#ef4444"></span><span>&gt;35 km/h</span>`;
      } else {
        legend.innerHTML = `<span class="legend-dot temp-cold"></span><span>&lt;10°C</span><span class="legend-dot temp-mild"></span><span>10–22°C</span><span class="legend-dot temp-warm"></span><span>22–30°C</span><span class="legend-dot temp-hot"></span><span>&gt;30°C</span>`;
      }
      if (this.heatEnabled) {
        legend.innerHTML += `<span style="margin-left:auto;font-size:10.5px;color:#38d9e8;">IDW field</span>`;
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
    const scale = 3;
    const cw = Math.max(80, Math.floor(size.x / scale));
    const ch = Math.max(60, Math.floor(size.y / scale));
    canvas.width = cw;
    canvas.height = ch;
    const ctx = canvas.getContext("2d");

    const pts = this.lastCities.map((c) => {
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
          r = Math.round(14 + t * 145); g = Math.round(120 + t * 40); b = Math.round(215 + t * 35); a = Math.round(18 + t * 92);
        } else if (this.layerMode === "wind") {
          const t = Math.min(1, val / 40);
          r = Math.round(16 + t * 225); g = Math.round(185 - t * 95); b = Math.round(130 - t * 65); a = Math.round(32 + t * 68);
        } else {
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
          a = 64;
        }
        const idx = (y * cw + x) * 4;
        img.data[idx] = r; img.data[idx + 1] = g; img.data[idx + 2] = b; img.data[idx + 3] = a;
      }
    }
    ctx.putImageData(img, 0, 0);

    this.heatCanvasLayer = L.imageOverlay(canvas.toDataURL(), bounds, { opacity: 0.72, interactive: false }).addTo(this.map);
    this.markersLayer.bringToFront?.();
  },

  /* ---------------- Atmospheric Floating Weather Station Pins ---------------- */
  renderStations(cities, activeCity) {
    if (!this.map) return;
    this.lastCities = cities;
    this.lastActive = activeCity;
    this.markersLayer.clearLayers();

    // Only show city text on selected + key spaced stations at low zoom to prevent clutter
    const MAJOR_LABELS = new Set(["London", "New York", "Tokyo", "Singapore", "Cairo", "Cape Town", "Sydney", "São Paulo", "Dubai"]);

    cities.forEach((city) => {
      const isSelected = activeCity && Math.abs(city.latitude - activeCity.latitude) < 0.05 && Math.abs(city.longitude - activeCity.longitude) < 0.05;
      const isSnowy = this._isSnowingStation(city);
      const isRainy = !isSnowy && this._isRainingStation(city);
      const color = isSnowy ? "#e0f2fe"
        : (this.layerMode === "rain" ? this.rainColor(city.precipitation_today)
          : this.layerMode === "wind" ? this.windColor(city.wind_speed)
          : this.tempColor(city.temperature));

      const tempText = city.temperature != null ? `${city.temperature.toFixed(0)}°` : "—";
      const rainText = isSnowy && (city.snowfall_today || 0) > 0
        ? `${Number(city.snowfall_today).toFixed(1)}cm`
        : `${(city.precipitation_today || 0).toFixed(1)}mm`;
      const windText = `${Math.round(city.wind_speed ?? 0)}km/h`;
      const valueText = this.layerMode === "rain" ? rainText : this.layerMode === "wind" ? windText : tempText;
      const glyph = isSnowy ? "❄" : this.weatherGlyph(city.icon, city.precipitation);
      const showName = isSelected || MAJOR_LABELS.has(city.name);

      const icon = L.divIcon({
        className: "nx-pin-wrap",
        iconSize: [0, 0],
        html: `<div class="nx-pin ${isSelected ? "selected" : ""} ${(isRainy || isSnowy) ? "rain-active" : ""}" style="--pin-color:${color}">
          <span class="nx-pin-ico">${glyph}</span>
          ${showName ? `<span class="nx-pin-name">${escapeHtml(city.name)}</span>` : ""}
          <span>${valueText}</span>
        </div>`,
      });

      const marker = L.marker([city.latitude, city.longitude], { icon, zIndexOffset: isSelected ? 800 : ((isRainy || isSnowy) ? 300 : 100) });

      marker.bindTooltip(`${city.name}: ${city.temperature?.toFixed(1) ?? "—"}°C · ${isSnowy ? "Snow / Freezing precip" : (city.condition || "")} · Precip ${(city.precipitation_today || 0).toFixed(1)} mm`, { direction: "top", offset: [0, -16] });
      const snowLine = isSnowy ? `<span>Snow: <b>${(city.snowfall_today || 0).toFixed(1)} cm</b></span>` : `<span>Rain: <b>${(city.precipitation_today || 0).toFixed(1)} mm</b></span>`;
      marker.bindPopup(`
        <div style="font-family: Inter, sans-serif; min-width: 185px; color: #0f172a;">
          <div style="font-weight: 700; font-size: 13px;">${glyph} ${escapeHtml(city.name)}, ${escapeHtml(city.country || "")}</div>
          <div style="font-size: 11.5px; color: #475569; margin: 2px 0 6px;">${escapeHtml(city.condition || "")}</div>
          <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 3px; font-size: 11px; font-family: JetBrains Mono, monospace;">
            <span>Temp: <b>${city.temperature?.toFixed(1) ?? "—"}°C</b></span><span>RH: <b>${city.humidity ?? "—"}%</b></span>
            <span>Wind: <b>${city.wind_speed ?? "—"} km/h</b></span>${snowLine}
          </div>
        </div>`);
      marker.on("click", (e) => {
        L.DomEvent.stopPropagation(e);
        if (this.onSelectCity) {
          this.onSelectCity({ name: city.name, country: city.country, admin1: city.admin1 || "", also_known_as: city.also_known_as || "", latitude: city.latitude, longitude: city.longitude });
        }
      });
      marker.addTo(this.markersLayer);
    });

    if (this.heatEnabled) this._drawHeatOverlay();
    if (this.windEnabled) {
      this._resizeWindCanvas();
      this._resetWindParticles();
      this.startWindFlow();
    }
    if (this.rainEnabled || this.snowEnabled) {
      this._resizeRainCanvas();
      this._buildRainZones();
      this._buildSnowZones();
      this.startRainDrops();
    }
  },

  focusCity(city) {
    if (this.map) this.map.setView([city.latitude, city.longitude], 4, { animate: true, duration: 0.6 });
  },

  invalidate() {
    if (this.map) setTimeout(() => {
      this.map.invalidateSize();
      this._resizeWindCanvas();
      this._resizeRainCanvas();
      if (this.heatEnabled) this._drawHeatOverlay();
      if (this.windEnabled) this.startWindFlow();
      if (this.rainEnabled || this.snowEnabled) this.startRainDrops();
    }, 120);
  },
};
