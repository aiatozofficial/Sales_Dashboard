// Draws every [data-chart] card from the JSON next to it, and builds its table view.
(() => {
  const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  const ink = css("--ink-2");
  const grid = css("--grid");
  const surface = css("--surface");
  Chart.defaults.font.family = getComputedStyle(document.body).fontFamily;
  Chart.defaults.color = ink;
  if (matchMedia("(prefers-reduced-motion: reduce)").matches) Chart.defaults.animation = false;
  else Chart.defaults.animation.duration = 200;

  // Value at the tip of each bar, for charts with a single series.
  const tipLabels = {
    id: "tipLabels",
    afterDatasetsDraw(chart) {
      if (chart.config.type !== "bar" || chart.data.datasets.length !== 1) return;
      const { ctx } = chart;
      ctx.save();
      ctx.fillStyle = css("--ink");
      ctx.font = `12px ${Chart.defaults.font.family}`;
      ctx.textBaseline = "middle";
      chart.getDatasetMeta(0).data.forEach((bar, i) => {
        ctx.fillText(Number(chart.data.datasets[0].data[i]).toLocaleString(), bar.x + 6, bar.y);
      });
      ctx.restore();
    },
  };

  function table(spec) {
    const node = document.createElement("table");
    node.className = "table table-sm";
    const head = node.createTHead().insertRow();
    ["", ...spec.series.map((s) => s.name)].forEach((text, i) => {
      const th = document.createElement("th");
      th.textContent = text;
      if (i) th.className = "num";
      head.append(th);
    });
    const body = node.createTBody();
    spec.labels.forEach((label, row) => {
      const tr = body.insertRow();
      tr.insertCell().textContent = label;
      spec.series.forEach((s) => {
        const cell = tr.insertCell();
        cell.className = "num";
        cell.textContent = s.values[row].toLocaleString();
      });
    });
    return node;
  }

  function draw(card) {
    const spec = JSON.parse(card.querySelector("script[type='application/json']").textContent);
    const box = card.querySelector(".chart-box");
    const line = spec.kind === "line";
    if (spec.horizontal) box.style.height = `${Math.max(150, spec.labels.length * (spec.series.length > 1 ? 40 : 30) + 60)}px`;

    const datasets = spec.series.map((s) => {
      const color = css(`--series-${s.slot}`);
      return line
        ? { label: s.name, data: s.values, borderColor: color, backgroundColor: color, borderWidth: 2, tension: 0,
            pointRadius: s.values.length > 15 ? 0 : 4, pointHoverRadius: 5, pointBorderColor: surface, pointBorderWidth: 2,
            borderJoinStyle: "round", borderCapStyle: "round" }
        : { label: s.name, data: s.values, backgroundColor: color, maxBarThickness: spec.series.length > 1 ? 13 : 18,
            borderRadius: 4, borderSkipped: "start", categoryPercentage: 0.8, barPercentage: 0.88 };
    });
    const values = { beginAtZero: true, grid: { color: grid }, border: { display: false }, ticks: { precision: 0, maxTicksLimit: 6 },
                     grace: spec.series.length === 1 && !line ? "12%" : 0 };
    const names = { grid: { display: false }, border: { color: css("--line-strong") }, ticks: line ? { maxRotation: 0, autoSkipPadding: 18 } : { autoSkip: false } };

    new Chart(card.querySelector("canvas"), {
      type: spec.kind,
      data: { labels: spec.labels, datasets },
      plugins: [tipLabels],
      options: {
        maintainAspectRatio: false,
        indexAxis: spec.horizontal ? "y" : "x",
        interaction: { mode: "index", intersect: false, axis: spec.horizontal ? "y" : "x" },
        scales: spec.horizontal ? { x: values, y: names } : { x: names, y: values },
        plugins: {
          legend: { display: spec.series.length > 1, align: "start", labels: { boxWidth: 10, boxHeight: 10, useBorderRadius: true, borderRadius: 2 } },
          tooltip: { backgroundColor: css("--ink"), padding: 10, boxWidth: 10, boxHeight: 10, boxPadding: 4 },
        },
      },
    });

    const button = card.querySelector("[data-table-toggle]");
    const tableBox = card.querySelector(".chart-table");
    button.addEventListener("click", () => {
      if (!tableBox.firstChild) tableBox.append(table(spec));
      const showTable = tableBox.hidden;
      tableBox.hidden = !showTable;
      box.hidden = showTable;
      button.textContent = showTable ? "View chart" : "View table";
    });
  }

  document.querySelectorAll("[data-chart]").forEach(draw);
})();
