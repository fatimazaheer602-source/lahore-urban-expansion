// Shared helpers. Nothing here is a security control: the server decides every permission.
const LULC = {
  // Study area (Lahore district + 2 km, clipped at the border) as [[south, west], [north, east]]; from data/raw/aoi.geojson.
  STUDY_AREA: [[31.2379, 73.9826], [31.7345, 74.6533]],
  STUDY_CENTER: [31.486, 74.318],
  STUDY_ZOOM: 10, // the whole study area fits a 1000 px wide map
  classColors: { built: "#fa0000", crop: "#f096ff", veg: "#006400", bare: "#b4b4b4", water: "#0064c8" },
  classNames: { built: "Built-up", crop: "Cropland", veg: "Vegetation", bare: "Bare", water: "Water" },

  csrfToken() {
    const m = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
    return m ? decodeURIComponent(m[1]) : "";
  },

  async getJSON(url) {
    // The Accept header must agree with ?format=, or the API answers 406 Not Acceptable.
    const accept = /[?&]format=geojson/.test(url) ? "application/geo+json" : "application/json";
    const r = await fetch(url, { credentials: "same-origin", headers: { Accept: accept } });
    const body = await r.json().catch(() => ({}));
    if (!r.ok) throw Object.assign(new Error(body.detail || r.statusText), { status: r.status });
    return body;
  },

  async postJSON(url, data) {
    const r = await fetch(url, {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json", Accept: "application/json", "X-CSRFToken": LULC.csrfToken() },
      body: JSON.stringify(data),
    });
    const body = await r.json().catch(() => ({}));
    if (!r.ok) throw Object.assign(new Error(body.detail || JSON.stringify(body)), { status: r.status });
    return body;
  },

  // Quiet light-grey basemap under thematic layers. Esri's Light Gray Canvas needs no API key;
  // CARTO's Positron (used before) now watermarks every tile with "API KEY REQUIRED".
  lightBase() {
    return L.tileLayer(
      "https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Light_Gray_Base/MapServer/tile/{z}/{y}/{x}",
      { maxZoom: 19, maxNativeZoom: 16, attribution: "Tiles &copy; Esri, HERE, Garmin, &copy; OpenStreetMap contributors" }
    );
  },

  baseLayers() {
    return {
      OpenStreetMap: L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
        maxZoom: 19, attribution: "&copy; OpenStreetMap contributors",
      }),
      "Esri World Imagery": L.tileLayer(
        "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
        { maxZoom: 19, attribution: "Imagery &copy; Esri, Maxar, Earthstar Geographics" }
      ),
    };
  },

  palette: { blue: "#257de0", orange: "#f47230", aqua: "#00b894", grey: "#b8bcc2", ink: "#1d2329", muted: "#5d6873", grid: "#e8ebee" },

  // Chart.js defaults shared by every chart page.
  chartDefaults() {
    if (!window.Chart) return false;
    Chart.defaults.font.family = "system-ui, -apple-system, Segoe UI, Roboto, sans-serif";
    Chart.defaults.color = LULC.palette.muted;
    Chart.defaults.borderColor = LULC.palette.grid;
    return true;
  },

  // Fills a <table> with a header row and body rows (cells are escaped). This is the "Show as a table" view of a chart.
  fillTable(id, headers, rows) {
    const el = document.getElementById(id);
    if (!el) return;
    const num = (v) => (typeof v === "number" ? ' class="num"' : "");
    el.innerHTML = "<thead><tr>" + headers.map((h, i) => `<th${i ? ' class="num"' : ""}>${LULC.escape(h)}</th>`).join("") + "</tr></thead><tbody>" +
      rows.map((r) => "<tr>" + r.map((v) => `<td${num(v)}>${LULC.escape(v == null ? "n/a" : typeof v === "number" ? +v.toFixed(4) : v)}</td>`).join("") + "</tr>").join("") + "</tbody>";
  },

  // Hides the card around a chart that has no data.
  hideCard(id) {
    const el = document.getElementById(id);
    if (el) el.hidden = true;
  },

  escape(s) {
    return String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
  },
};
