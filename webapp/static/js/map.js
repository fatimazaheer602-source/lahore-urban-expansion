// Map page. One main layer at a time (Show), a few overlays, hover tooltips and a click popup.
// Everything coloured by the model is called "predicted"; WorldCover is the one reference layer.
(() => {
  const el = document.getElementById("map-app");
  const cfg = el.dataset;
  const ws = cfg.workspace;
  const esc = LULC.escape;
  const NAMES = LULC.classNames;
  const PATCH_MIN_ZOOM = 13;
  const HOVER_DELAY_MS = 300;
  const WORLDCOVER = {
    10: "Tree cover", 20: "Shrubland", 30: "Grassland", 40: "Cropland", 50: "Built-up", 60: "Bare / sparse vegetation",
    70: "Snow and ice", 80: "Permanent water", 90: "Herbaceous wetland", 95: "Mangroves", 100: "Moss and lichen",
  };

  const map = L.map("map", { zoomControl: true }).setView(LULC.STUDY_CENTER, LULC.STUDY_ZOOM);
  const bases = LULC.baseLayers();
  bases.OpenStreetMap.addTo(map);
  L.control.layers({ "Street map": bases.OpenStreetMap, Satellite: bases["Esri World Imagery"] }, null, { position: "topright" }).addTo(map);
  L.control.scale({ imperial: false }).addTo(map);

  // ---------------------------------------------------------------- messages (no alert())
  const message = document.getElementById("map-message");
  const showMessage = (text) => { message.textContent = text; message.hidden = !text; };

  // ---------------------------------------------------------------- on-map note (dismissible)
  const note = L.control({ position: "bottomleft" });
  note.onAdd = function () {
    const div = L.DomUtil.create("div", "map-panel map-note");
    const acc = cfg.accuracy ? ` Map accuracy against checked points: ${esc(cfg.accuracy)}%.` : "";
    div.innerHTML = `<button type="button" class="note-close" aria-label="Hide this note">×</button>` +
      `<b>Colours are model predictions</b> from Sentinel-2 images, not checked pixel by pixel.${acc}`;
    L.DomEvent.disableClickPropagation(div);
    div.querySelector("button").addEventListener("click", () => div.remove());
    return div;
  };
  note.addTo(map);

  // ---------------------------------------------------------------- main layers (exactly one at a time)
  // WMS layers come through this site's /ogc/wms gateway (same origin, same sign-in).
  const wms = (layer) =>
    L.tileLayer.wms(cfg.wms, { layers: `${ws}:${layer}`, format: "image/png", transparent: true, version: "1.1.1", opacity: 0.75 });

  const MAIN = {
    change: { layer: wms("change_2020_2024") },
    class2020: { layer: wms("class_2020") },
    class2024: { layer: wms("class_2024") },
    entropy: { layer: wms("entropy_2024") },
    worldcover: { layer: wms("worldcover_2021") },
  };
  const radios = [...document.querySelectorAll("input[name=show]")];
  const slider = document.getElementById("opacity");
  const swipeToggle = document.getElementById("swipe-toggle");
  let current = "change";
  let swiping = false;

  const mainLayers = () => (swiping ? [MAIN.class2020.layer, MAIN.class2024.layer] : [MAIN[current].layer]);
  function applyMain() {
    Object.values(MAIN).forEach((m) => { if (map.hasLayer(m.layer)) map.removeLayer(m.layer); });
    mainLayers().forEach((l) => { l.setOpacity(Number(slider.value)); l.addTo(map); });
    if (overlays.patches.on) overlays.patches.layer.bringToFront?.();
    renderLegend();
  }
  radios.forEach((r) => r.addEventListener("change", () => { if (r.checked) { current = r.value; hideTip(); applyMain(); } }));
  slider.addEventListener("input", () => mainLayers().forEach((l) => l.setOpacity(Number(slider.value))));

  // ---------------------------------------------------------------- overlays
  const patchColor = (p) => (p.from_class === "crop" && p.to_class === "built" ? "#e31a1c" : p.to_class === "built" ? "#fd8d3c" : "#6b7280");
  const hotColor = (s) => (s > 0.10 ? "#de2d26" : s > 0.02 ? "#fc9272" : "#fee5d9");
  const pctText = (share) => { const p = share * 100; return p < 1 ? p.toFixed(1) : String(Math.round(p)); };
  const confText = (c) => (c == null ? "" : ` · model ${Math.round(c * 100)}% sure`);

  const overlays = {
    area: {
      on: false, legend: '<span class="line-sample"></span> Study area (Lahore district + 2 km)',
      layer: L.geoJSON(null, { interactive: false, style: { color: "#1d2329", weight: 1.5, fill: false, opacity: 0.8 } }),
    },
    patches: {
      on: false, legend: '<span class="swatch ring" style="border-color:#e31a1c"></span> Predicted change patches',
      layer: L.geoJSON(null, {
        bubblingMouseEvents: false,
        style: (f) => ({ color: patchColor(f.properties), weight: 1.5, fillColor: patchColor(f.properties), fillOpacity: 0.12 }),
        onEachFeature: (f, l) => {
          const p = f.properties;
          const text = `Predicted change: ${NAMES[p.from_class]} → ${NAMES[p.to_class]} · ${p.area_ha} ha${confText(p.mean_confidence)}`;
          l.bindTooltip(esc(text), { sticky: true, className: "hover-tip" });
          l.bindPopup(`<b>${esc(text)}</b><br><span class="muted">Model prediction (patch ${esc(f.id ?? p.id ?? "")}). Not checked on the ground.</span>`);
          l.on("mouseover", () => { hideTip(); l.setStyle({ weight: 3, fillOpacity: 0.3 }); });
          l.on("mouseout", () => overlays.patches.layer.resetStyle(l));
        },
      }),
    },
    hotspots: {
      on: false, url: cfg.hotspots,
      legend: '<span class="swatch" style="background:#fee5d9"></span><span class="swatch" style="background:#fc9272"></span><span class="swatch" style="background:#de2d26"></span> Predicted new built-up per 1 km cell (low to high)',
      layer: L.geoJSON(null, {
        bubblingMouseEvents: false,
        style: (f) => ({ color: "#9ca3af", weight: 0.4, fillColor: hotColor(f.properties.share), fillOpacity: f.properties.share < 0.005 ? 0.02 : 0.45 }),
        onEachFeature: (f, l) => {
          const p = f.properties;
          const ha = p.converted_ha != null ? ` (about ${Math.round(p.converted_ha)} ha)` : "";
          l.on("mouseover", () => hideTip());
          l.bindTooltip(esc(`Predicted new built-up: ${pctText(p.share)}% of this 1 km cell${ha}`), { sticky: true, className: "hover-tip" });
        },
      }),
    },
  };
  if (cfg.zones) {
    overlays.zones = {
      on: false, url: cfg.zones, legend: '<span class="line-sample dashed"></span> Work zones (interpreters and reviewers)',
      layer: L.geoJSON(null, { interactive: false, style: { color: "#1f6feb", weight: 2, fill: false, dashArray: "6 4" } }),
    };
  }
  const boxes = { area: "ov-area", patches: "ov-patches", hotspots: "ov-hotspots", zones: "ov-zones" };

  const loadedUrls = new Set();
  async function loadOverlayData(key) {
    const o = overlays[key];
    if (!o.url || loadedUrls.has(key)) return;
    loadedUrls.add(key);
    try {
      o.layer.addData(await LULC.getJSON(o.url));
    } catch (e) {
      loadedUrls.delete(key);
      showMessage(`Could not load that layer: ${e.message}`);
      document.getElementById(boxes[key]).checked = false;
      setOverlay(key, false);
    }
  }
  overlays.area.url = cfg.studyArea;

  // Change patches: only for the current view, only when zoomed in, cancelling stale requests.
  const patchStatus = document.getElementById("patch-status");
  let patchReq = null;
  async function loadPatchesInView() {
    const o = overlays.patches;
    if (patchReq) patchReq.abort();
    if (!o.on) { patchStatus.hidden = true; return; }
    patchStatus.hidden = false;
    if (map.getZoom() < PATCH_MIN_ZOOM) {
      o.layer.clearLayers();
      patchStatus.textContent = "Zoom in to see patches.";
      return;
    }
    patchReq = new AbortController();
    const b = map.getBounds();
    const bbox = [b.getWest(), b.getSouth(), b.getEast(), b.getNorth()].map((n) => n.toFixed(4)).join(",");
    try {
      const r = await fetch(`${cfg.patches}&in_bbox=${bbox}`, { signal: patchReq.signal, credentials: "same-origin", headers: { Accept: "application/geo+json" } });
      if (!r.ok) throw new Error(r.statusText || `error ${r.status}`);
      const fc = await r.json();
      o.layer.clearLayers();
      o.layer.addData(fc);
      patchStatus.textContent = fc.numberReturned < fc.numberMatched
        ? `Showing ${fc.numberReturned} of ${fc.numberMatched} patches. Zoom in to see the rest.`
        : `${fc.numberMatched} predicted patches in view.`;
    } catch (err) {
      if (err.name !== "AbortError") patchStatus.textContent = `Could not load patches: ${err.message}`;
    }
  }
  map.on("moveend", loadPatchesInView);

  function setOverlay(key, on) {
    const o = overlays[key];
    o.on = on;
    if (on) { o.layer.addTo(map); loadOverlayData(key); } else { map.removeLayer(o.layer); }
    if (key === "patches") loadPatchesInView();
    renderLegend();
  }
  Object.keys(overlays).forEach((key) => {
    const box = document.getElementById(boxes[key]);
    if (!box) return;
    box.addEventListener("change", () => setOverlay(key, box.checked));
  });

  // ---------------------------------------------------------------- one legend, for the selected layer
  const swatch = (c, label) => `<div><span class="swatch" style="background:${c}"></span>${label}</div>`;
  const classLegend = () => Object.keys(NAMES).map((k) => swatch(LULC.classColors[k], NAMES[k])).join("");
  const PRED_TITLE = "Model prediction (XGBoost, 10 m pixels)";
  const LEGENDS = {
    change: () => [PRED_TITLE + ": change 2020→2024",
      swatch("#e31a1c", "Cropland → built-up") + swatch("#fd8d3c", "Other → built-up") + swatch("#969696", "Any other change") +
      '<div><span class="swatch" style="background:#d9d9d9;opacity:.5"></span>Uncertain change</div>'],
    class2020: () => [PRED_TITLE + ": land cover 2020", classLegend()],
    class2024: () => [PRED_TITLE + ": land cover 2024", classLegend()],
    entropy: () => [PRED_TITLE + ": uncertainty 2024",
      '<div class="ramp"></div><div class="ramp-labels"><span>Certain</span><span>Uncertain</span></div>'],
    worldcover: () => ["Reference data (ESA WorldCover 2021), not a prediction",
      '<div class="two-col">' + [[10, "#006400"], [20, "#ffbb22"], [30, "#ffff4c"], [40, "#f096ff"], [50, "#fa0000"], [60, "#b4b4b4"], [80, "#0064c8"], [90, "#0096a0"]]
        .map(([c, col]) => swatch(col, WORLDCOVER[c])).join("") + swatch("#fae6a0", "Other") + "</div>"],
  };
  function renderLegend() {
    const [title, body] = swiping
      ? [PRED_TITLE + ": land cover, 2020 left and 2024 right", classLegend()]
      : LEGENDS[current]();
    const lines = Object.entries(overlays).filter(([, o]) => o.on).map(([, o]) => `<div class="ov-line">${o.legend}</div>`).join("");
    document.getElementById("legend").innerHTML = `<h3 class="legend-title">${title}</h3><div class="legend">${body}</div>${lines ? `<div class="legend ov-legend">${lines}</div>` : ""}`;
  }

  // ---------------------------------------------------------------- hover tooltips (predicted wording)
  const tip = L.tooltip({ direction: "right", offset: [16, 0], className: "hover-tip", opacity: 0.96 });
  let hoverTimer = null, hoverReq = null, tipOrigin = null, lastEvent = null;
  const hideTip = () => { clearTimeout(hoverTimer); hoverReq?.abort(); if (map.hasLayer(tip)) map.closeTooltip(tip); tipOrigin = null; };

  const classAndProb = (r, year) => { const c = r[year].class; return [NAMES[c], r[year].probabilities[c]]; };
  function describe(layerId, r) {
    if (layerId === "change") {
      if (!r.changed) return "No predicted change";
      const [a, pa] = classAndProb(r, "2020"), [b, pb] = classAndProb(r, "2024");
      return `Predicted change: ${a} → ${b} (2020: ${pa}% sure, 2024: ${pb}% sure)`;
    }
    if (layerId === "entropy") {
      return r.uncertainty_2024 == null ? null : `Model uncertainty 2024: ${r.uncertainty_2024} of 100 (higher means the model is less sure)`;
    }
    const year = layerId === "class2020" ? "2020" : "2024";
    const [name, p] = classAndProb(r, year);
    return `Model prediction ${year}: ${name} (${p}% sure)`;
  }

  async function worldcoverAt(ll, signal) {
    const d = 0.0005, n = 101;
    const q = new URLSearchParams({
      service: "WMS", version: "1.1.1", request: "GetFeatureInfo", layers: `${ws}:worldcover_2021`, query_layers: `${ws}:worldcover_2021`,
      styles: "", srs: "EPSG:4326", bbox: [ll.lng - d, ll.lat - d, ll.lng + d, ll.lat + d].join(","), width: n, height: n, x: 50, y: 50,
      info_format: "application/json", feature_count: 1,
    });
    const r = await fetch(`${cfg.wms}?${q}`, { signal, credentials: "same-origin" });
    if (!r.ok) throw new Error(r.statusText);
    const f = (await r.json()).features?.[0];
    const v = f && Number(Object.values(f.properties || {})[0]);
    return WORLDCOVER[v] ? `WorldCover 2021: ${WORLDCOVER[v]} (reference data, not a prediction)` : null;
  }

  const pixelUrl = (ll) => `${cfg.pixel}?lat=${ll.lat.toFixed(6)}&lon=${ll.lng.toFixed(6)}`;
  async function readHover() {
    if (!lastEvent) return;
    const { latlng, containerPoint } = lastEvent;
    let layerId = current;
    if (swiping) layerId = containerPoint.x < map.getSize().x * swipeRatio ? "class2020" : "class2024";
    hoverReq = new AbortController();
    try {
      let text;
      if (layerId === "worldcover") text = await worldcoverAt(latlng, hoverReq.signal);
      else {
        const r = await fetch(pixelUrl(latlng), { signal: hoverReq.signal, credentials: "same-origin", headers: { Accept: "application/json" } });
        if (!r.ok) return;  // quiet: hover must never nag
        const body = await r.json();
        text = body.inside ? describe(layerId, body) : null;
      }
      if (!text || map._popup?.isOpen?.()) { if (map.hasLayer(tip)) map.closeTooltip(tip); return; }
      tipOrigin = containerPoint;
      tip.setLatLng(latlng).setContent(esc(text));
      if (!map.hasLayer(tip)) map.openTooltip(tip);
    } catch (err) {
      if (err.name !== "AbortError" && map.hasLayer(tip)) map.closeTooltip(tip);
    }
  }
  map.on("mousemove", (e) => {
    const t = e.originalEvent?.target;
    if (t?.closest?.(".leaflet-control, .swipe, .leaflet-interactive, .leaflet-popup") || e.originalEvent.buttons) { hideTip(); return; }
    lastEvent = e;
    if (tipOrigin && map.hasLayer(tip)) {
      if (e.containerPoint.distanceTo(tipOrigin) > 24) { map.closeTooltip(tip); tipOrigin = null; } else tip.setLatLng(e.latlng);
    }
    clearTimeout(hoverTimer);
    hoverReq?.abort();
    hoverTimer = setTimeout(readHover, HOVER_DELAY_MS);
  });
  map.on("mouseout dragstart zoomstart", hideTip);

  // ---------------------------------------------------------------- click: full readout in a popup
  let clickReq = null;
  map.on("click", async (e) => {
    hideTip();
    if (e.originalEvent?.target?.closest?.(".leaflet-interactive")) return;  // a patch or cell: its own popup wins
    clickReq?.abort();
    clickReq = new AbortController();
    const popup = L.popup({ minWidth: 250, maxWidth: 300 }).setLatLng(e.latlng).setContent("Reading the model prediction…").openOn(map);
    try {
      const r = await fetch(pixelUrl(e.latlng), { signal: clickReq.signal, credentials: "same-origin", headers: { Accept: "application/json" } });
      if (r.status === 503) { popup.setContent("The prediction rasters are not loaded yet."); return; }
      if (!r.ok) throw new Error(r.statusText);
      const px = await r.json();
      if (!px.inside) { popup.setContent("Outside the study area."); return; }
      const bars = Object.entries(px["2024"].probabilities)
        .map(([k, v]) => `<tr><td>${esc(NAMES[k])}</td><td class="bar-cell"><div class="bar" style="width:${Number(v)}%;background:${LULC.classColors[k]}"></div></td><td class="num">${Number(v)}%</td></tr>`)
        .join("");
      popup.setContent(
        `<div class="px-pop"><b>Model prediction at this pixel</b>` +
        `<p>2020: <b>${esc(NAMES[px["2020"].class])}</b><br>2024: <b>${esc(NAMES[px["2024"].class])}</b><br>` +
        `${px.changed ? "Predicted to have changed" : "No predicted change"}` +
        `<br>Uncertainty 2024: ${px.uncertainty_2024 ?? "n/a"} of 100</p>` +
        `<div class="muted">Model's 2024 probabilities</div><table class="compact">${bars}</table></div>`
      );
    } catch (err) {
      if (err.name !== "AbortError") popup.setContent(`Could not read this pixel: ${esc(err.message)}`);
    }
  });

  // ---------------------------------------------------------------- swipe: predicted 2020 left, 2024 right
  let handle = null, swipeRatio = 0.5;
  const clip = () => {
    if (!handle) return;
    const size = map.getSize();
    const nw = map.containerPointToLayerPoint([0, 0]);
    const se = map.containerPointToLayerPoint(size);
    const x = map.containerPointToLayerPoint([size.x * swipeRatio, 0]).x;
    handle.style.left = `${size.x * swipeRatio}px`;
    const a = MAIN.class2020.layer.getContainer(), b = MAIN.class2024.layer.getContainer();
    if (a) a.style.clip = `rect(${nw.y}px, ${x}px, ${se.y}px, ${nw.x}px)`;
    if (b) b.style.clip = `rect(${nw.y}px, ${se.x}px, ${se.y}px, ${x}px)`;
  };
  swipeToggle.addEventListener("change", () => {
    swiping = swipeToggle.checked;
    hideTip();
    radios.forEach((r) => { r.disabled = swiping; });
    document.getElementById("show-set").classList.toggle("is-disabled", swiping);
    if (swiping) {
      applyMain();
      handle = L.DomUtil.create("div", "swipe", map.getContainer());
      handle.innerHTML = '<span class="swipe-label left">2020 (predicted)</span><span class="swipe-label right">2024 (predicted)</span>';
      L.DomEvent.disableClickPropagation(handle);
      let dragging = false;
      handle.addEventListener("pointerdown", (e) => { dragging = true; handle.setPointerCapture(e.pointerId); map.dragging.disable(); });
      handle.addEventListener("pointermove", (e) => {
        if (!dragging) return;
        const rect = map.getContainer().getBoundingClientRect();
        swipeRatio = Math.min(0.98, Math.max(0.02, (e.clientX - rect.left) / rect.width));
        clip();
      });
      handle.addEventListener("pointerup", () => { dragging = false; map.dragging.enable(); });
      map.on("move zoom resize", clip);
      clip();
    } else {
      map.off("move zoom resize", clip);
      [MAIN.class2020.layer, MAIN.class2024.layer].forEach((l) => { if (l.getContainer()) l.getContainer().style.clip = ""; });
      handle?.remove(); handle = null;
      applyMain();
    }
  });

  // ---------------------------------------------------------------- server-side process (the WPS idea)
  document.getElementById("run-process").addEventListener("click", async () => {
    const out = document.getElementById("process-result");
    const b = map.getBounds();
    const ring = [[b.getWest(), b.getSouth()], [b.getEast(), b.getSouth()], [b.getEast(), b.getNorth()], [b.getWest(), b.getNorth()], [b.getWest(), b.getSouth()]];
    out.textContent = "Computing…";
    try {
      const res = await LULC.postJSON(cfg.process, { geometry: { type: "Polygon", coordinates: [ring] } });
      const rows = res.outputs.transitions
        .map((t) => `<tr><td>${NAMES[t.from_class]} → ${NAMES[t.to_class]}</td><td>${t.km2.toFixed(3)}</td><td>${t.patches}</td></tr>`)
        .join("");
      out.innerHTML = `<p class="muted">View: ${res.inputs.area_km2} km². Predicted change: ${res.outputs.total_changed_km2} km².</p>
        <table><tr><th>Predicted change</th><th>km²</th><th>Patches</th></tr>${rows}</table>`;
    } catch (e) {
      out.textContent = e.message;
    }
  });

  Object.keys(overlays).forEach((key) => { if (document.getElementById(boxes[key])?.checked) setOverlay(key, true); });
  applyMain();
})();
