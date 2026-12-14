// Validation page: Chart.js charts from metrics.json, and a Leaflet map of the spatial CV blocks.
(() => {
  const NAMES = LULC.classNames;
  const BLUE = "#257de0", ORANGE = "#f47230", AQUA = "#00b894", GREY = "#b8bcc2";
  const INK = "#1d2329", MUTED = "#5d6873", GRID = "#e8ebee";
  const dataEl = document.getElementById("metrics-data");
  const metrics = dataEl ? JSON.parse(dataEl.textContent) : null;

  if (window.Chart) {
    Chart.defaults.font.family = "system-ui, -apple-system, Segoe UI, Roboto, sans-serif";
    Chart.defaults.color = MUTED;
    Chart.defaults.borderColor = GRID;
  }
  const f3 = (v) => (v == null ? "n/a" : v.toFixed(3));

  // ---------------------------------------------------------------- 1. validation schemes
  if (metrics && metrics.validation_schemes && window.Chart) {
    const rows = metrics.validation_schemes;
    const spatial = (s) => /block|spatial|locked/i.test(s);
    const rand = rows.find((r) => /random k-fold/i.test(r.scheme));
    const block = rows.find((r) => /spatial block/i.test(r.scheme));
    if (rand && block) {
      const gap = Math.round((rand.macro_f1_mean - block.macro_f1_mean) * 100);
      document.getElementById("scheme-title").textContent = `Random splits overstate macro-F1 by ${gap} points`;
    }
    new Chart(document.getElementById("scheme-chart"), {
      type: "bar",
      data: {
        labels: rows.map((r) => r.scheme),
        datasets: [{
          data: rows.map((r) => r.macro_f1_mean),
          backgroundColor: rows.map((r) => (spatial(r.scheme) ? BLUE : GREY)),
          borderRadius: 4, borderSkipped: "start", barPercentage: 0.7,
        }],
      },
      options: {
        indexAxis: "y", maintainAspectRatio: false,
        plugins: {
          legend: { display: false },
          tooltip: { callbacks: { label: (c) => { const r = rows[c.dataIndex]; return `macro-F1 ${f3(r.macro_f1_mean)} ± ${f3(r.macro_f1_std)}`; } } },
        },
        scales: {
          x: { min: 0, max: 1, title: { display: true, text: "Macro-F1" }, grid: { color: GRID } },
          y: { grid: { display: false }, ticks: { color: INK } },
        },
      },
    });
    document.getElementById("scheme-table").innerHTML =
      "<tr><th>Scheme</th><th class='num'>Macro-F1</th><th class='num'>± std</th></tr>" +
      rows.map((r) => `<tr><td>${LULC.escape(r.scheme)}</td><td class="num">${f3(r.macro_f1_mean)}</td><td class="num">${f3(r.macro_f1_std)}</td></tr>`).join("");
  }

  // ---------------------------------------------------------------- 2. confusion matrix (an HTML table: it is a table)
  if (metrics && metrics.confusion_matrix) {
    const cls = metrics.classes || ["built", "crop", "veg", "bare", "water"];
    const m = metrics.confusion_matrix;
    let html = "<tr><th>Reference ↓ / Map →</th>" + cls.map((c) => `<th class="num">${NAMES[c] || c}</th>`).join("") + "<th class='num'>Recall</th></tr>";
    m.forEach((row, i) => {
      const total = row.reduce((a, b) => a + b, 0) || 1;
      html += `<tr><th>${NAMES[cls[i]] || cls[i]}</th>` + row.map((v, j) => {
        const share = v / total;
        const dark = share > 0.55;
        return `<td class="num${i === j ? " diag" : ""}" style="background:rgba(37,125,224,${share.toFixed(3)});color:${dark ? "#fff" : INK}" title="${(share * 100).toFixed(1)}% of reference ${NAMES[cls[i]] || cls[i]}">${v.toLocaleString()}</td>`;
      }).join("") + `<td class="num">${(row[i] / total * 100).toFixed(1)}%</td></tr>`;
    });
    const colTotals = cls.map((_, j) => m.reduce((s, row) => s + row[j], 0) || 1);
    html += "<tr><th>Precision</th>" + cls.map((_, j) => `<td class="num">${(m[j][j] / colTotals[j] * 100).toFixed(1)}%</td>`).join("") + "<td></td></tr>";
    document.getElementById("confusion").innerHTML = html;
  }

  // ---------------------------------------------------------------- 3. per-class accuracy
  if (metrics && metrics.per_class && window.Chart) {
    const pc = metrics.per_class;
    new Chart(document.getElementById("class-chart"), {
      type: "bar",
      data: {
        labels: pc.map((r) => NAMES[r.class] || r.class),
        datasets: [
          { label: "Precision (user's)", data: pc.map((r) => r.precision), backgroundColor: BLUE, borderRadius: 4, borderSkipped: "start" },
          { label: "Recall (producer's)", data: pc.map((r) => r.recall), backgroundColor: ORANGE, borderRadius: 4, borderSkipped: "start" },
          { label: "F1", data: pc.map((r) => r.f1), backgroundColor: AQUA, borderRadius: 4, borderSkipped: "start" },
        ],
      },
      options: {
        maintainAspectRatio: false,
        datasets: { bar: { categoryPercentage: 0.75, barPercentage: 0.9 } },
        plugins: { legend: { position: "top", align: "start", labels: { boxWidth: 12, color: INK } } },
        scales: { y: { min: 0, max: 1, grid: { color: GRID } }, x: { grid: { display: false }, ticks: { color: INK } } },
      },
    });
  }

  // ---------------------------------------------------------------- 4. models compared
  if (metrics && metrics.models && window.Chart && document.getElementById("model-chart")) {
    const ms = metrics.models;
    new Chart(document.getElementById("model-chart"), {
      type: "bar",
      data: {
        labels: ms.map((m) => m.name),
        datasets: [
          { label: "Spatial CV (mean)", data: ms.map((m) => m.cv_macro_f1_mean), backgroundColor: BLUE, borderRadius: 4, borderSkipped: "start" },
          { label: "Locked test blocks", data: ms.map((m) => m.test_macro_f1), backgroundColor: ORANGE, borderRadius: 4, borderSkipped: "start" },
        ],
      },
      options: {
        maintainAspectRatio: false,
        plugins: {
          legend: { position: "top", align: "start", labels: { boxWidth: 12, color: INK } },
          tooltip: { callbacks: { afterLabel: (c) => (c.datasetIndex === 0 ? `± ${f3(ms[c.dataIndex].cv_macro_f1_std)} across folds` : "") } },
        },
        scales: { y: { min: 0, max: 1, title: { display: true, text: "Macro-F1" }, grid: { color: GRID } }, x: { grid: { display: false }, ticks: { color: INK } } },
      },
    });
  }

  // ---------------------------------------------------------------- 4b. ROC and PR curves, one line per class
  const classOrder = (obj) => [...Object.keys(NAMES).filter((c) => obj[c]), ...Object.keys(obj).filter((c) => !NAMES[c])];
  const curveChart = (key, canvasId, tableId, xKey, yKey, scoreKey, scoreName, xTitle, yTitle, diagonal) => {
    const data = metrics && metrics[key];
    const canvas = document.getElementById(canvasId);
    if (!canvas) return;
    if (!data || typeof data !== "object" || !window.Chart) { canvas.closest(".card").hidden = true; return; }
    const classes = classOrder(data).filter((c) => Array.isArray(data[c][xKey]) && Array.isArray(data[c][yKey]));
    if (!classes.length) { canvas.closest(".card").hidden = true; return; }
    const sets = classes.map((c) => ({
      label: `${NAMES[c] || c} (${scoreName} ${f3(data[c][scoreKey])})`, borderColor: LULC.classColors[c] || BLUE, backgroundColor: LULC.classColors[c] || BLUE,
      borderWidth: 2, pointRadius: 0, data: data[c][xKey].map((x, i) => ({ x, y: data[c][yKey][i] })),
    }));
    if (diagonal) sets.push({ label: "Guessing", borderColor: GREY, borderDash: [5, 4], borderWidth: 1.5, pointRadius: 0, data: [{ x: 0, y: 0 }, { x: 1, y: 1 }] });
    new Chart(canvas, {
      type: "line", data: { datasets: sets },
      options: {
        maintainAspectRatio: false, parsing: false,
        plugins: { legend: { position: "top", align: "start", labels: { boxWidth: 12, color: INK } } },
        scales: { x: { type: "linear", min: 0, max: 1, title: { display: true, text: xTitle } }, y: { type: "linear", min: 0, max: 1, title: { display: true, text: yTitle } } },
      },
    });
    // The table keeps the summary only: 100s of curve points are not readable in a table.
    LULC.fillTable(tableId, ["Class", scoreName, "Curve points"], classes.map((c) => [NAMES[c] || c, data[c][scoreKey], data[c][xKey].length]));
  };
  curveChart("roc", "roc-chart", "roc-table", "fpr", "tpr", "auc", "AUC", "False positive rate", "True positive rate", true);
  curveChart("pr", "pr-chart", "pr-table", "recall", "precision", "ap", "AP", "Recall", "Precision", false);

  // ---------------------------------------------------------------- 5. block map
  const app = document.getElementById("blocks-app");
  const map = L.map("block-map", { zoomSnap: 0.25 }).setView(LULC.STUDY_CENTER, LULC.STUDY_ZOOM);
  const bases = LULC.baseLayers();
  const positron = LULC.lightBase().addTo(map);
  L.control.layers({ "Light grey (Esri)": positron, ...bases }).addTo(map);

  // Error rate = 1 - accuracy: one hue, light (few errors) -> dark (many).
  const ERR_BREAKS = [0.05, 0.1, 0.15, 0.2];
  const ERR_COLOURS = ["#fde4d3", "#f9b98f", "#f47230", "#c4541c", "#7f3311"];
  const errColour = (acc) => (acc == null ? "#d9dcdf" : ERR_COLOURS[ERR_BREAKS.filter((b) => 1 - acc >= b).length]);
  let mode = "accuracy", fold = 1, blocks = null;

  const style = (f) => {
    const p = f.properties;
    if (mode === "accuracy") return { color: "#ffffff", weight: 0.6, fillColor: errColour(p.accuracy), fillOpacity: 0.8 };
    const fill = p.fold === 0 ? ORANGE : p.fold === fold ? BLUE : "#e3e6e9";
    return { color: "#ffffff", weight: 0.6, fillColor: fill, fillOpacity: p.fold === 0 || p.fold === fold ? 0.75 : 0.5 };
  };

  const info = L.control({ position: "topright" });
  info.onAdd = function () { this._div = L.DomUtil.create("div", "map-panel"); L.DomEvent.disableClickPropagation(this._div); this.update(); return this._div; };
  info.update = function (p) {
    this._div.innerHTML = p
      ? `<b>Block ${LULC.escape(p.block_id)}</b><br>${p.fold === 0 ? "Locked test block" : "CV fold " + p.fold}<br>
         Accuracy <b>${p.accuracy == null ? "n/a" : (p.accuracy * 100).toFixed(1) + "%"}</b> · macro-F1 ${f3(p.macro_f1)}<br>${p.n_test.toLocaleString()} test pixels`
      : '<span class="muted">Hover over a block</span>';
  };
  info.addTo(map);

  const legend = L.control({ position: "bottomright" });
  legend.onAdd = function () { this._div = L.DomUtil.create("div", "map-panel legend"); return this._div; };
  legend.update = function () {
    if (mode === "accuracy") {
      const labels = ["under 5% wrong", "5 to 10%", "10 to 15%", "15 to 20%", "over 20% wrong"];
      this._div.innerHTML = "<b>Share of test pixels wrong</b><br>" + ERR_COLOURS.map((c, i) => `<span class="swatch" style="background:${c}"></span>${labels[i]}`).join("<br>");
    } else {
      this._div.innerHTML = `<b>Cross-validation</b><br><span class="swatch" style="background:${BLUE}"></span>Fold ${fold}: held out in this round<br>` +
        `<span class="swatch" style="background:#e3e6e9"></span>Other folds: used for training<br><span class="swatch" style="background:${ORANGE}"></span>Locked test blocks: never trained on`;
    }
  };
  legend.addTo(map);

  function redraw() { if (blocks) blocks.setStyle(style); legend.update(); }

  document.querySelectorAll('input[name="block-mode"]').forEach((r) => r.addEventListener("change", (e) => {
    mode = e.target.value;
    document.getElementById("fold-pick").hidden = mode !== "fold";
    redraw();
  }));
  document.getElementById("fold-select").addEventListener("change", (e) => { fold = Number(e.target.value); redraw(); });

  LULC.getJSON(app.dataset.blocks).then((fc) => {
    const status = document.getElementById("block-status");
    if (!fc.features.length) { status.textContent = "No validation blocks loaded yet (validation_blocks.geojson from the pipeline)."; legend.update(); return; }
    blocks = L.geoJSON(fc, {
      style,
      onEachFeature: (f, l) => l.on({
        mouseover: (e) => { e.target.setStyle({ weight: 2.5, color: INK }); e.target.bringToFront(); info.update(f.properties); },
        mouseout: (e) => { blocks.resetStyle(e.target); info.update(); },
      }),
    }).addTo(map);
    map.fitBounds(blocks.getBounds());
    legend.update();
    const scored = fc.features.filter((f) => f.properties.accuracy != null);
    const mean = scored.reduce((s, f) => s + f.properties.accuracy, 0) / (scored.length || 1);
    status.textContent = `${fc.features.length} blocks of 2 km; mean block accuracy ${(mean * 100).toFixed(1)}%.`;
    const weakest = [...scored].sort((a, b) => a.properties.accuracy - b.properties.accuracy).slice(0, 8);
    const body = document.querySelector("#weak-blocks tbody");
    for (const f of weakest) {
      const p = f.properties, tr = document.createElement("tr");
      tr.tabIndex = 0;
      tr.innerHTML = `<td class="mono">${LULC.escape(p.block_id)}</td><td>${p.fold === 0 ? "test" : p.fold}</td><td class="num">${(p.accuracy * 100).toFixed(1)}%</td><td class="num">${p.n_test.toLocaleString()}</td>`;
      const zoom = () => map.fitBounds(L.geoJSON(f).getBounds(), { maxZoom: 14 });
      tr.addEventListener("click", zoom);
      tr.addEventListener("keydown", (e) => { if (e.key === "Enter") zoom(); });
      body.appendChild(tr);
    }
  }).catch((e) => { document.getElementById("block-status").textContent = e.message; });
  // ---------------------------------------------------------------- 6. reference points
  const refApp = document.getElementById("ref-app");
  if (refApp) {
    const GREEN = "#1a9850", RED = "#d73027", NONE = "#9aa1a8";
    const rmap = L.map("ref-map", { zoomSnap: 0.25 }).setView(LULC.STUDY_CENTER, LULC.STUDY_ZOOM);
    const rbases = LULC.baseLayers();
    const rlight = LULC.lightBase().addTo(rmap);
    L.control.layers({ "Light grey (Esri)": rlight, ...rbases }).addTo(rmap);
    let year = "2024", pts = null;
    const verdict = (p) => {
      const ref = p[`final_class_${year}`], mapc = p[`map_class_${year}`];
      if (!p.resolved || !ref || !mapc) return "none";
      return ref === mapc ? "right" : "wrong";
    };
    const colour = { right: GREEN, wrong: RED, none: NONE };
    const draw = () => {
      if (!pts) return;
      const count = { right: 0, wrong: 0, none: 0 };
      pts.eachLayer((l) => { const v = verdict(l.feature.properties); count[v]++; l.setStyle({ color: "#fff", weight: 1, fillColor: colour[v], fillOpacity: 0.9 }); });
      const judged = count.right + count.wrong;
      document.getElementById("ref-status").textContent =
        `${count.right + count.wrong + count.none} points: ${count.right} agree, ${count.wrong} wrong, ${count.none} not yet labelled` +
        (judged ? `. Map agrees with the final class at ${(count.right / judged * 100).toFixed(1)}% of the labelled points.` : ".");
    };
    document.querySelectorAll('input[name="ref-year"]').forEach((r) => r.addEventListener("change", (e) => { year = e.target.value; draw(); }));
    LULC.getJSON(refApp.dataset.points).then((fc) => {
      if (!fc.features.length) { document.getElementById("ref-status").textContent = "No reference points loaded yet."; return; }
      pts = L.geoJSON(fc, {
        pointToLayer: (f, ll) => L.circleMarker(ll, { radius: 6 }),
        onEachFeature: (f, l) => {
          const p = f.properties;
          l.bindTooltip(() => `${LULC.escape(p.sample_id)}: map ${LULC.escape(NAMES[p[`map_class_${year}`]] || "unknown")}, final ${LULC.escape(NAMES[p[`final_class_${year}`]] || "not yet labelled")}`);
        },
      }).addTo(rmap);
      rmap.fitBounds(pts.getBounds().pad(0.1));
      draw();
    }).catch((e) => { document.getElementById("ref-status").textContent = e.message; });
  }
})();
