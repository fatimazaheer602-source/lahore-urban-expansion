// Models page: charts from metrics.json. Every block hides its card when its key is missing.
(() => {
  const dataEl = document.getElementById("metrics-data");
  const metrics = dataEl ? JSON.parse(dataEl.textContent) : null;
  if (!metrics || !LULC.chartDefaults()) return;
  const { blue, orange, aqua, grey, ink, grid } = LULC.palette;
  const f3 = (v) => (v == null ? "n/a" : (+v).toFixed(3));
  const has = (id) => document.getElementById(id);
  const bar = { borderRadius: 4, borderSkipped: "start" };
  const legend = { position: "top", align: "start", labels: { boxWidth: 12, color: ink } };

  // ------------------------------------------------ macro-F1 by model, and score vs training time
  const ms = Array.isArray(metrics.models) ? metrics.models : [];
  if (ms.length && has("f1-chart")) {
    const label = (m) => (m.mapable ? `★ ${m.name}` : m.name);
    new Chart(has("f1-chart"), {
      type: "bar",
      data: {
        labels: ms.map(label),
        datasets: [
          { label: "Spatial CV (mean)", data: ms.map((m) => m.cv_macro_f1_mean), backgroundColor: blue, ...bar },
          { label: "Locked test blocks", data: ms.map((m) => m.test_macro_f1), backgroundColor: orange, ...bar },
        ],
      },
      options: {
        maintainAspectRatio: false,
        plugins: { legend, tooltip: { callbacks: { afterLabel: (c) => (c.datasetIndex === 0 && ms[c.dataIndex].cv_macro_f1_std != null ? `± ${f3(ms[c.dataIndex].cv_macro_f1_std)} across folds` : "") } } },
        scales: { y: { min: 0, max: 1, title: { display: true, text: "Macro-F1" } }, x: { grid: { display: false }, ticks: { color: ink } } },
      },
    });
    LULC.fillTable("f1-table", ["Model", "Spatial CV mean", "CV std", "Test macro-F1", "Maps the city"],
      ms.map((m) => [m.name, m.cv_macro_f1_mean, m.cv_macro_f1_std, m.test_macro_f1, m.mapable ? "yes" : "no"]));
  }
  const timed = ms.filter((m) => m.fit_seconds != null && (m.cv_macro_f1_mean ?? m.test_macro_f1) != null);
  if (has("card-cost")) {
    if (!timed.length) LULC.hideCard("card-cost");
    else {
      new Chart(has("cost-chart"), {
        type: "scatter",
        data: { datasets: [{ label: "Models", data: timed.map((m) => ({ x: Math.max(m.fit_seconds, 0.01), y: m.cv_macro_f1_mean ?? m.test_macro_f1, name: m.name })), backgroundColor: blue, pointRadius: 6, pointHoverRadius: 8 }] },
        options: {
          maintainAspectRatio: false,
          plugins: { legend: { display: false }, tooltip: { callbacks: { label: (c) => `${c.raw.name}: macro-F1 ${f3(c.raw.y)}, ${c.raw.x} s to train` } } },
          scales: { x: { type: "logarithmic", title: { display: true, text: "Training time (seconds, log scale)" } }, y: { title: { display: true, text: "Macro-F1 (spatial CV)" } } },
        },
      });
      LULC.fillTable("cost-table", ["Model", "Training seconds", "Macro-F1"], timed.map((m) => [m.name, m.fit_seconds, m.cv_macro_f1_mean ?? m.test_macro_f1]));
    }
  }

  // ------------------------------------------------ tuning curves
  const tuning = metrics.tuning && typeof metrics.tuning === "object" ? metrics.tuning : null;
  if (has("card-tuning")) {
    const names = { grid: ["Grid search", grey], random: ["Random search", orange], optuna: ["Optuna (Bayesian)", blue] };
    const series = tuning ? Object.keys(names).filter((k) => Array.isArray(tuning[k]) && tuning[k].length) : [];
    if (!series.length) LULC.hideCard("card-tuning");
    else {
      new Chart(has("tuning-chart"), {
        type: "line",
        data: { datasets: series.map((k) => ({ label: names[k][0], borderColor: names[k][1], backgroundColor: names[k][1], borderWidth: 2.5, pointRadius: 0, stepped: true, data: tuning[k].map((r) => ({ x: r.eval, y: r.best_so_far })) })) },
        options: {
          maintainAspectRatio: false, parsing: false,
          plugins: { legend },
          scales: { x: { type: "linear", title: { display: true, text: "Evaluations" } }, y: { title: { display: true, text: "Best macro-F1 so far" } } },
        },
      });
      const rows = [];
      series.forEach((k) => tuning[k].forEach((r) => rows.push([names[k][0], r.eval, r.score, r.best_so_far, r.seconds])));
      LULC.fillTable("tuning-table", ["Method", "Evaluation", "Score", "Best so far", "Seconds"], rows);
    }
  }

  // ------------------------------------------------ feature importance, top 15
  const fi = Array.isArray(metrics.feature_importance) ? metrics.feature_importance : [];
  if (has("card-importance")) {
    if (!fi.length) LULC.hideCard("card-importance");
    else {
      const top = [...fi].sort((a, b) => (b.permutation_mean ?? b.gain ?? 0) - (a.permutation_mean ?? a.gain ?? 0)).slice(0, 15);
      const max = (key) => Math.max(...top.map((r) => r[key] ?? 0)) || 1;
      const gMax = max("gain"), pMax = max("permutation_mean");
      new Chart(has("importance-chart"), {
        type: "bar",
        data: {
          labels: top.map((r) => r.feature),
          datasets: [
            { label: "Gain (scaled)", data: top.map((r) => (r.gain == null ? null : r.gain / gMax)), backgroundColor: blue, ...bar },
            { label: "Permutation (scaled)", data: top.map((r) => (r.permutation_mean == null ? null : r.permutation_mean / pMax)), backgroundColor: orange, ...bar },
          ],
        },
        options: {
          indexAxis: "y", maintainAspectRatio: false,
          plugins: { legend, tooltip: { callbacks: { afterLabel: (c) => { const r = top[c.dataIndex]; return c.datasetIndex === 0 ? `gain ${f3(r.gain)}` : `permutation ${f3(r.permutation_mean)} ± ${f3(r.permutation_std)}`; } } } },
          scales: { x: { min: 0, max: 1, title: { display: true, text: "Importance, largest = 1" } }, y: { grid: { display: false }, ticks: { color: ink } } },
        },
      });
      LULC.fillTable("importance-table", ["Feature", "Gain", "Permutation mean", "Permutation std"], top.map((r) => [r.feature, r.gain, r.permutation_mean, r.permutation_std]));
    }
  }

  // ------------------------------------------------ scaling experiment
  const sc = Array.isArray(metrics.scaling_experiment) ? metrics.scaling_experiment : [];
  if (has("card-scaling")) {
    if (!sc.length) LULC.hideCard("card-scaling");
    else {
      const models = [...new Set(sc.map((r) => r.model))];
      const pick = (m, scaled) => (sc.find((r) => r.model === m && !!r.scaled === scaled) || {}).cv_macro_f1_mean ?? null;
      new Chart(has("scaling-chart"), {
        type: "bar",
        data: { labels: models, datasets: [
          { label: "Raw features", data: models.map((m) => pick(m, false)), backgroundColor: grey, ...bar },
          { label: "Standardised", data: models.map((m) => pick(m, true)), backgroundColor: blue, ...bar },
        ] },
        options: { maintainAspectRatio: false, plugins: { legend }, scales: { y: { min: 0, max: 1, title: { display: true, text: "Macro-F1 (spatial CV)" } }, x: { grid: { display: false }, ticks: { color: ink } } } },
      });
      LULC.fillTable("scaling-table", ["Model", "Raw features", "Standardised"], models.map((m) => [m, pick(m, false), pick(m, true)]));
    }
  }

  // ------------------------------------------------ L1 vs L2 non-zero coefficients
  const l1l2 = metrics.l1_l2 && typeof metrics.l1_l2 === "object" ? metrics.l1_l2 : null;
  if (has("card-l1l2")) {
    const l1 = (l1l2 && l1l2.l1_nonzero) || null, l2 = (l1l2 && l1l2.l2_nonzero) || null;
    if (!l1 || !l2) LULC.hideCard("card-l1l2");
    else {
      const classes = Object.keys(l2);
      new Chart(has("l1l2-chart"), {
        type: "bar",
        data: { labels: classes.map((c) => LULC.classNames[c] || c), datasets: [
          { label: "L1 (lasso)", data: classes.map((c) => l1[c] ?? null), backgroundColor: orange, ...bar },
          { label: "L2 (ridge)", data: classes.map((c) => l2[c] ?? null), backgroundColor: blue, ...bar },
        ] },
        options: { maintainAspectRatio: false, plugins: { legend }, scales: { y: { beginAtZero: true, title: { display: true, text: "Features with a non-zero weight" } }, x: { grid: { display: false }, ticks: { color: ink } } } },
      });
      LULC.fillTable("l1l2-table", ["Class", "L1 non-zero", "L2 non-zero"], classes.map((c) => [LULC.classNames[c] || c, l1[c] ?? null, l2[c] ?? null]));
    }
  }

  // ------------------------------------------------ PCA explained variance
  const pca = metrics.unsupervised && Array.isArray(metrics.unsupervised.pca_explained) ? metrics.unsupervised.pca_explained : null;
  if (pca && pca.length && has("pca-chart")) {
    let run = 0;
    const cumulative = pca.map((v) => (run += v));
    new Chart(has("pca-chart"), {
      type: "bar",
      data: { labels: pca.map((_, i) => `PC${i + 1}`), datasets: [{ label: "Share of variance", data: pca, backgroundColor: blue, ...bar }] },
      options: {
        maintainAspectRatio: false,
        plugins: { legend: { display: false }, tooltip: { callbacks: { afterLabel: (c) => `cumulative ${(cumulative[c.dataIndex] * 100).toFixed(1)}%` } } },
        scales: { y: { beginAtZero: true, title: { display: true, text: "Share of variance" } }, x: { grid: { display: false } } },
      },
    });
    LULC.fillTable("pca-table", ["Component", "Share", "Cumulative"], pca.map((v, i) => [`PC${i + 1}`, v, cumulative[i]]));
  }
})();
