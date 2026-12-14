// Change explorer: a Sankey of class transitions linked to a Lab 3-style dashboard map.
// Choropleth = a rate (share of each unit that changed). Circles = a count (hectares), sqrt-scaled.
(() => {
  const cfg = document.getElementById("explore-app").dataset;
  const esc = LULC.escape;
  const NAMES = LULC.classNames;
  const CLASS_COLOURS = LULC.classColors;

  // ---------------------------------------------------------------- map, basemaps, panes
  const map = L.map("map", { minZoom: 9, maxZoom: 18 }).setView(LULC.STUDY_CENTER, LULC.STUDY_ZOOM);
  const positron = LULC.lightBase();
  const bases = { "Light grey (Esri)": positron, ...LULC.baseLayers() };
  positron.addTo(map);  // a quiet basemap, so the thematic layer reads first
  const control = L.control.layers(bases, {}, { collapsed: true }).addTo(map);
  L.control.scale({ imperial: false }).addTo(map);
  map.createPane("symbols");
  map.getPane("symbols").style.zIndex = 450;  // circles above every polygon, below tooltips

  // ---------------------------------------------------------------- choropleth by rate
  const RATE_BREAKS = [0.005, 0.01, 0.02, 0.05];                       // 0.5%, 1%, 2%, 5%
  const RATE_COLOURS = ["#cce3fd", "#84b9f3", "#338ced", "#1b64be", "#0e3d7e"];  // one hue, light -> dark
  const rateColour = (r) => RATE_COLOURS[RATE_BREAKS.filter((b) => r >= b).length];
  const pct = (r) => (r * 100).toFixed(r < 0.01 ? 2 : 1) + "%";

  let units = null;
  const unitGroup = L.featureGroup().addTo(map);
  const circleGroup = L.featureGroup().addTo(map);
  control.addOverlay(unitGroup, "Predicted share of area changed");
  control.addOverlay(circleGroup, "Predicted hectares changed");

  const unitStyle = (f) => ({ color: "#ffffff", weight: 1, fillColor: rateColour(f.properties.changed_rate), fillOpacity: 0.75 });

  const info = L.control({ position: "topright" });
  info.onAdd = function () {
    this._div = L.DomUtil.create("div", "map-panel");
    L.DomEvent.disableClickPropagation(this._div);
    L.DomEvent.disableScrollPropagation(this._div);
    this.update();
    return this._div;
  };
  info.update = function (p) {
    this._div.innerHTML = p
      ? `<b>${esc(p.name)}</b>${p.is_demo ? ' <span class="tag warn">demo</span>' : ""}<br>
         ${p.unit_km2.toFixed(1)} km² · ${p.patches} patches<br>
         Predicted change: <b>${p.changed_ha.toLocaleString()} ha</b> (${pct(p.changed_rate)} of the unit)`
      : '<span class="muted">Hover over a unit to see its predicted change</span>';
  };
  info.addTo(map);

  function bindUnit(feature, layer) {
    layer.on({
      mouseover: (e) => { e.target.setStyle({ weight: 3, color: "#1a202c" }); e.target.bringToFront(); info.update(feature.properties); },
      mouseout: (e) => { units.resetStyle(e.target); info.update(); },
      click: (e) => map.fitBounds(e.target.getBounds(), { padding: [20, 20] }),
    });
  }

  // ---------------------------------------------------------------- proportional circles
  const MAX_RADIUS = 24;
  let radiusScale = 1;
  const radiusFor = (ha) => Math.sqrt(Math.max(ha, 0)) * radiusScale;  // circle AREA follows hectares
  const circleFor = (f, latlng) =>
    L.circleMarker(latlng, {
      pane: "symbols", radius: radiusFor(f.properties.changed_ha),
      color: "#8a3510", weight: 1, fillColor: "#f47230", fillOpacity: 0.75, bubblingMouseEvents: false,
    }).bindTooltip(`${esc(f.properties.name)}: ${f.properties.changed_ha.toLocaleString()} ha predicted to have changed`);

  // ---------------------------------------------------------------- legend (drawn with the same scales as the map)
  const legend = L.control({ position: "bottomright" });
  legend.onAdd = function () {
    this._div = L.DomUtil.create("div", "map-panel legend");
    L.DomEvent.disableClickPropagation(this._div);
    return this._div;
  };
  legend.update = function (maxHa) {
    const labels = ["under 0.5%", "0.5 to 1%", "1 to 2%", "2 to 5%", "over 5%"];
    let html = "<b>Predicted share of unit changed</b><br>" + RATE_COLOURS.map((c, i) => `<span class="swatch" style="background:${c}"></span>${labels[i]}`).join("<br>");
    if (maxHa > 0) {
      const nice = (v) => { const p = 10 ** Math.floor(Math.log10(v)); return Math.max(1, Math.round(v / p) * p); };
      const sizes = [nice(maxHa), nice(maxHa / 4), nice(maxHa / 16)].filter((v, i, a) => a.indexOf(v) === i);
      const rMax = radiusFor(sizes[0]), base = 6 + 2 * rMax;
      let svg = `<svg width="${2 * rMax + 80}" height="${base + 14}">`;
      let lastLabelY = -Infinity;
      for (const s of sizes) {
        const r = radiusFor(s), y0 = base - 2 * r;
        const ly = Math.max(y0, lastLabelY + 13);  // keep labels of small circles from overlapping
        lastLabelY = ly;
        svg += `<circle cx="${rMax + 1}" cy="${base - r}" r="${r}" fill="#f47230" fill-opacity=".25" stroke="#8a3510"/>` +
          `<polyline points="${rMax + 1},${y0} ${2 * rMax + 6},${y0} ${2 * rMax + 12},${ly}" fill="none" stroke="#8a3510" stroke-width=".6"/>` +
          `<text x="${2 * rMax + 15}" y="${ly + 4}" font-size="11" fill="currentColor">${s.toLocaleString()} ha</text>`;
      }
      html += `<div class="legend-circles"><b>Predicted hectares changed</b>${svg}</svg></div>`;
    }
    this._div.innerHTML = html;
  };
  legend.addTo(map);

  // ---------------------------------------------------------------- change patches, loaded by view (Lab 5)
  const patchLayer = L.geoJSON(null, {
    style: () => ({ color: "#1a202c", weight: 0.8, fillColor: "#1a202c", fillOpacity: 0.35 }),
    onEachFeature: (f, l) => l.bindPopup(`<b>Predicted change: ${NAMES[f.properties.from_class]} → ${NAMES[f.properties.to_class]}</b><br>${f.properties.area_ha} ha<br><span class="muted">Model prediction, not checked on the ground.</span>`),
  }).addTo(map);
  control.addOverlay(patchLayer, "Predicted change patches (in view)");

  let selected = null;  // {from, to}
  let pending = null;
  const status = document.getElementById("status");

  async function loadPatchesInView() {
    if (!selected || !map.hasLayer(patchLayer)) return;
    if (pending) pending.abort();  // a newer view replaces an unfinished request
    pending = new AbortController();
    const b = map.getBounds();
    const bbox = [b.getWest(), b.getSouth(), b.getEast(), b.getNorth()].map((n) => n.toFixed(4)).join(",");
    const url = `${cfg.patches}&in_bbox=${bbox}&from_class=${selected.from}&to_class=${selected.to}`;
    try {
      const r = await fetch(url, { signal: pending.signal, credentials: "same-origin" });
      const text = await r.text();
      const fc = JSON.parse(text);
      patchLayer.clearLayers();
      patchLayer.addData(fc);
      const shown = fc.numberReturned < fc.numberMatched ? `${fc.numberReturned} of ${fc.numberMatched}` : fc.numberMatched;
      status.textContent = `${shown} predicted patches in view, ${Math.round(text.length / 1024)} KB`;
    } catch (err) {
      if (err.name !== "AbortError") status.textContent = "Could not load patches: " + err.message;
    }
  }
  map.on("moveend", loadPatchesInView);
  map.on("overlayadd", (e) => { if (e.layer === patchLayer) loadPatchesInView(); });

  async function loadUnits() {
    const q = `&from_class=${selected.from}&to_class=${selected.to}`;
    const [polys, points] = await Promise.all([LULC.getJSON(cfg.units + q), LULC.getJSON(cfg.units + q + "&points=1")]);
    unitGroup.clearLayers();
    circleGroup.clearLayers();
    units = L.geoJSON(polys, { style: unitStyle, onEachFeature: bindUnit });
    unitGroup.addLayer(units);
    const maxHa = Math.max(0, ...points.features.map((f) => f.properties.changed_ha));
    radiusScale = maxHa > 0 ? MAX_RADIUS / Math.sqrt(maxHa) : 1;
    circleGroup.addLayer(L.geoJSON(points, { filter: (f) => f.properties.changed_ha > 0, pointToLayer: circleFor }));
    legend.update(maxHa);
    if (!loadUnits.fitted && polys.features.length) { map.fitBounds(units.getBounds()); loadUnits.fitted = true; }
  }

  function select(t) {
    selected = { from: t.from_class, to: t.to_class };
    document.getElementById("selection").innerHTML =
      `<span class="swatch" style="background:${CLASS_COLOURS[t.from_class]}"></span>${NAMES[t.from_class]} → ` +
      `<span class="swatch" style="background:${CLASS_COLOURS[t.to_class]}"></span>${NAMES[t.to_class]}: ` +
      `predicted <b>${t.km2.toFixed(2)} km²</b> in ${t.patches} patches`;
    document.querySelectorAll("[data-link]").forEach((el) => el.classList.toggle("active", el.dataset.link === `${t.from_class}>${t.to_class}`));
    loadUnits();
    loadPatchesInView();
  }

  // ---------------------------------------------------------------- Sankey, drawn as plain SVG
  function drawSankey(rows) {
    const W = 320, H = 260, nodeW = 10, gap = 8, xL = 78, xR = W - 78 - nodeW;
    const total = rows.reduce((s, r) => s + r.km2, 0);
    const froms = [...new Set(rows.map((r) => r.from_class))];
    const tos = [...new Set(rows.map((r) => r.to_class))];
    const k = (H - gap * (Math.max(froms.length, tos.length) - 1)) / total;
    const layout = (keys, side) => {
      let y = 0;
      return Object.fromEntries(keys.map((key) => {
        const v = rows.filter((r) => r[side] === key).reduce((s, r) => s + r.km2, 0);
        const node = { y, h: v * k, v, used: 0 };
        y += v * k + gap;
        return [key, node];
      }));
    };
    const L0 = layout(froms, "from_class"), R0 = layout(tos, "to_class");
    const ns = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(ns, "svg");
    svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
    svg.setAttribute("width", "100%");
    const el = (tag, attrs, text) => {
      const e = document.createElementNS(ns, tag);
      Object.entries(attrs).forEach(([a, v]) => e.setAttribute(a, v));
      if (text) e.textContent = text;
      svg.appendChild(e);
      return e;
    };
    for (const r of rows) {
      const s = L0[r.from_class], t = R0[r.to_class], h = r.km2 * k;
      const y0 = s.y + s.used, y1 = t.y + t.used;
      s.used += h; t.used += h;
      const mx = (xL + nodeW + xR) / 2;
      const d = `M${xL + nodeW},${y0} C${mx},${y0} ${mx},${y1} ${xR},${y1} L${xR},${y1 + h} C${mx},${y1 + h} ${mx},${y0 + h} ${xL + nodeW},${y0 + h} Z`;
      const path = el("path", { d, fill: CLASS_COLOURS[r.from_class], class: "sankey-link", "data-link": `${r.from_class}>${r.to_class}`, tabindex: 0 });
      const title = document.createElementNS(ns, "title");
      title.textContent = `Predicted change: ${NAMES[r.from_class]} → ${NAMES[r.to_class]}: ${r.km2.toFixed(2)} km², ${r.patches} patches`;
      path.appendChild(title);
      path.addEventListener("click", () => select(r));
      path.addEventListener("keydown", (e) => { if (e.key === "Enter") select(r); });
    }
    for (const [key, n] of Object.entries(L0)) {
      el("rect", { x: xL, y: n.y, width: nodeW, height: Math.max(n.h, 1), fill: CLASS_COLOURS[key], rx: 2 });
      el("text", { x: xL - 6, y: n.y + n.h / 2 + 4, "text-anchor": "end", class: "sankey-label" }, NAMES[key]);
    }
    for (const [key, n] of Object.entries(R0)) {
      el("rect", { x: xR, y: n.y, width: nodeW, height: Math.max(n.h, 1), fill: CLASS_COLOURS[key], rx: 2 });
      el("text", { x: xR + nodeW + 6, y: n.y + n.h / 2 + 4, class: "sankey-label" }, NAMES[key]);
    }
    const box = document.getElementById("sankey");
    box.innerHTML = '<div class="sankey-years"><span>2020</span><span>2024</span></div>';
    box.appendChild(svg);
  }

  function fillTable(rows) {
    const body = document.querySelector("#transition-table tbody");
    body.innerHTML = "";
    for (const r of rows) {
      const tr = document.createElement("tr");
      tr.dataset.link = `${r.from_class}>${r.to_class}`;
      tr.tabIndex = 0;
      tr.innerHTML = `<td>${NAMES[r.from_class]} → ${NAMES[r.to_class]}</td><td class="num">${r.km2.toFixed(2)}</td><td class="num">${r.patches}</td>`;
      tr.addEventListener("click", () => select(r));
      tr.addEventListener("keydown", (e) => { if (e.key === "Enter") select(r); });
      body.appendChild(tr);
    }
  }

  LULC.getJSON(cfg.transitions).then((rows) => {
    if (!rows.length) { status.textContent = "No change patches loaded yet."; return; }
    drawSankey(rows);
    fillTable(rows);
    select(rows.find((r) => r.from_class === "crop" && r.to_class === "built") || rows[0]);
  }).catch((e) => { status.textContent = e.message; });
})();
