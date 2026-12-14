// Overview page: class area 2020 vs 2021 vs 2024 (grouped bar) from metrics.class_area_km2.
(() => {
  const el = document.getElementById("area-data");
  if (!el || !LULC.chartDefaults()) return;
  const areas = JSON.parse(el.textContent);
  const years = Object.keys(areas).sort();
  const classes = ["built", "crop", "veg", "bare", "water"].filter((c) => years.some((y) => areas[y] && areas[y][c] != null));
  if (!years.length || !classes.length) { document.getElementById("area-chart").closest(".card").hidden = true; return; }
  const shades = ["#b8bcc2", "#7fb0ec", "#257de0"];
  const colour = (i) => shades[years.length === 1 ? 2 : Math.round((i / (years.length - 1)) * (shades.length - 1))];
  new Chart(document.getElementById("area-chart"), {
    type: "bar",
    data: {
      labels: classes.map((c) => LULC.classNames[c]),
      datasets: years.map((y, i) => ({ label: y, data: classes.map((c) => areas[y][c] ?? null), backgroundColor: colour(i), borderRadius: 4, borderSkipped: "start" })),
    },
    options: {
      maintainAspectRatio: false,
      datasets: { bar: { categoryPercentage: 0.8, barPercentage: 0.9 } },
      plugins: { legend: { position: "top", align: "start", labels: { boxWidth: 12, color: LULC.palette.ink } }, tooltip: { callbacks: { label: (c) => `${c.dataset.label}: ${(+c.parsed.y).toFixed(1)} km²` } } },
      scales: { y: { beginAtZero: true, title: { display: true, text: "km²" } }, x: { grid: { display: false }, ticks: { color: LULC.palette.ink } } },
    },
  });
  LULC.fillTable("area-table", ["Class", ...years.map((y) => `${y} km²`)], classes.map((c) => [LULC.classNames[c], ...years.map((y) => areas[y][c] ?? null)]));
})();
