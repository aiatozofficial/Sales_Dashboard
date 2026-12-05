// Draws every [data-chart] card from the JSON next to it (described in reports/charts.py).
// Changing the view or the grouping only redraws the same figures.
(() => {
  const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  const ink = css("--ink"), surface = css("--surface");
  const animation = matchMedia("(prefers-reduced-motion: reduce)").matches ? false : { duration: 220, easing: "easeOutQuad" };
  Object.assign(Chart.defaults.font, { family: getComputedStyle(document.body).fontFamily, size: 12 });
  Chart.defaults.color = css("--ink-2");

  /** node("b", { class: "x" }, child, "text") */
  function node(tag, attributes = {}, ...children) {
    const element = document.createElement(tag);
    for (const [name, value] of Object.entries(attributes)) if (value !== null && value !== undefined && value !== false) element.setAttribute(name, value);
    element.append(...children);
    return element;
  }
  const icon = (name) => node("i", { class: `bi bi-${name}`, "aria-hidden": "true" });
  const number = (value) => (typeof value === "number" ? value.toLocaleString("en-IN") : value);
  const shown = (value, suffix = "") => (value === null || value === undefined ? "–" : number(value) + suffix);

  // --- Drawing ---------------------------------------------------------------
  const tooltip = { backgroundColor: css("--navy"), padding: 10, cornerRadius: 8, boxPadding: 5, boxWidth: 9, boxHeight: 9, titleFont: { weight: 600, size: 13 }, bodyFont: { size: 13 }, titleMarginBottom: 6, bodySpacing: 4, caretSize: 5 };
  const values = (suffix, stacked) => ({ stacked, beginAtZero: true, max: suffix === "%" ? 100 : undefined, grid: { color: css("--line"), drawTicks: false }, border: { display: false }, ticks: { precision: 0, maxTicksLimit: 5, padding: 8, callback: (v) => number(v) + suffix } });
  const color = (name) => css(`--${name}`);
  const swatch = (c) => ({ labelColor: () => ({ backgroundColor: c, borderColor: c, borderRadius: 2 }) });

  /** Over time: combo, columns, line, area or stacked. */
  function timeChart(view, data, frame, suffix, missing = "nothing recorded") {
    const stacked = view === "stacked", count = frame.labels.length;
    // Columns of one group stay side by side, whatever the width of the chart
    const thickness = (width) => Math.max(2, Math.min(28, Math.floor(((width - 50) * 0.72) / (count * data.series.length))));
    const datasets = data.series.map((s, i) => {
      const c = color(s.color);
      if (view === "line" || view === "area" || (view === "combo" && i === 1)) {
        return { type: "line", clip: 8, label: s.name, data: frame.values[s.key], order: 0, borderColor: c, backgroundColor: view === "area" ? `${c}2b` : c, fill: view === "area" ? "origin" : false,
          borderWidth: 2, tension: 0, spanGaps: false, pointRadius: count > 35 ? 0 : 3.5, pointHoverRadius: 5, pointHitRadius: 12, pointBackgroundColor: c, pointBorderColor: surface, pointBorderWidth: 1.5 };
      }
      return { type: "bar", label: s.name, data: frame.values[s.key], order: 1, backgroundColor: c, stack: stacked ? "all" : undefined, grouped: view !== "combo",
        maxBarThickness: 44, borderRadius: stacked ? 0 : 3, borderSkipped: "start", borderColor: surface, borderWidth: stacked ? { top: 2 } : view === "columns" ? { left: 1, right: 1 } : 0, categoryPercentage: 0.72, barPercentage: 1 };
    });
    const size = (width) => { if (view === "columns") datasets.forEach((d) => { d.barThickness = thickness(width); }); };
    return {
      size,
      config: {
        type: "bar", data: { labels: frame.labels, datasets },
        options: {
          maintainAspectRatio: false, animation, interaction: { mode: "index", intersect: false }, onResize: (_, box) => size(box.width),
          scales: { x: { stacked, grid: { display: false }, border: { color: css("--line-strong") }, ticks: { maxRotation: 0, autoSkipPadding: 14, padding: 4 } }, y: values(suffix, stacked) },
          plugins: { legend: { display: false }, tooltip: { ...tooltip, callbacks: {
            title: (items) => frame.titles[items[0].dataIndex],
            label: (x) => ` ${x.dataset.label}: ${x.raw === null ? missing : number(x.raw) + suffix}`,
            labelColor: (x) => swatch(color(data.series[x.datasetIndex].color)).labelColor(),
          } } },
        },
      },
    };
  }

  /** Long names on two lines, so that they are never cut off. */
  function twoLines(name) {
    if (name.length <= 18) return name;
    const spaces = [...name.matchAll(/ /g)].map((m) => m.index).sort((a, b) => Math.abs(a - name.length / 2) - Math.abs(b - name.length / 2));
    return spaces.length ? [name.slice(0, spaces[0]), name.slice(spaces[0] + 1)] : name;
  }

  /** One row per name: bars (one measure), grouped (two side by side) or people (parts of a whole). */
  function rowChart(view, data, frame, suffix) {
    const stacked = view === "people", single = data.series.length === 1;
    const ends = { id: "ends", afterDatasetsDraw(chart) { // the value at the end of each bar
      if (stacked) return;
      const { ctx } = chart;
      ctx.save();
      Object.assign(ctx, { fillStyle: ink, font: `600 12px ${Chart.defaults.font.family}`, textBaseline: "middle" });
      chart.data.datasets.forEach((set, n) => chart.getDatasetMeta(n).data.forEach((bar, i) => ctx.fillText(number(set.data[i]) + suffix + (frame.notes?.[i] ? `  (${frame.notes[i]})` : ""), bar.x + 7, bar.y + 0.5)));
      ctx.restore();
    } };
    const open = (items) => (items.length && frame.links ? frame.links[items[0].index] : null);
    return { height: frame.labels.length * (view === "grouped" ? 50 : 36) + 34, config: {
      type: "bar",
      data: { labels: frame.labels.map(twoLines), datasets: data.series.map((s) => ({ label: s.name, data: frame.values[s.key], backgroundColor: s.colors ? s.colors.map(color) : color(s.color),
        maxBarThickness: 18, categoryPercentage: 0.8, barPercentage: stacked || single ? 0.85 : 0.92, stack: stacked ? "all" : undefined, borderRadius: stacked ? 0 : 3, borderSkipped: "start", borderColor: surface, borderWidth: stacked ? { right: 2 } : 0 })) },
      plugins: [ends],
      options: {
        indexAxis: "y", maintainAspectRatio: false, animation, interaction: { mode: "index", axis: "y", intersect: false }, layout: { padding: { right: stacked ? 4 : frame.notes ? 96 : 44 } },
        onClick: (_, items) => { const link = open(items); if (link) location.href = link; },
        onHover: (event, items) => { event.native.target.style.cursor = open(items) ? "pointer" : "default"; },
        scales: { x: { ...values(suffix, stacked), max: undefined }, y: { stacked, grid: { display: false }, border: { display: false }, ticks: { color: ink, font: { size: 13 }, autoSkip: false } } },
        plugins: { legend: { display: false }, tooltip: { ...tooltip, callbacks: { title: (items) => frame.labels[items[0].dataIndex], label: (x) => ` ${x.dataset.label}: ${number(x.raw)}${suffix}` } } },
      },
    } };
  }

  /** A pie, or a doughnut with the total in the middle. */
  function ringChart(view, data, frame) {
    const [s] = data.series, parts = frame.values[s.key], total = parts.reduce((a, b) => a + b, 0);
    return { config: {
      type: "doughnut",
      data: { labels: frame.labels, datasets: [{ data: parts, backgroundColor: s.colors.map(color), borderColor: surface, borderWidth: total && Math.max(...parts) < total ? 2 : 0, hoverOffset: 3 }] },
      options: { maintainAspectRatio: false, cutout: view === "pie" ? 0 : "74%", layout: { padding: 2 }, animation,
        onClick: (_, items) => { if (items.length && frame.links) location.href = frame.links[items[0].index]; },
        plugins: { legend: { display: false }, tooltip: { ...tooltip, callbacks: { label: (x) => ` ${number(x.raw)} of ${number(total)} (${Math.round((x.raw / total) * 100)}%)` } } } },
    } };
  }

  // --- The parts around the chart ----------------------------------------------
  /** The doughnut with its figures as text beside it. */
  function ringBox(view, data, frame, canvas) {
    const { ring } = data, [s] = data.series, total = frame.values[s.key].reduce((a, b) => a + b, 0);
    const key = (name, c, link) => node(link ? "a" : "span", { class: "key", "data-color": c, href: link }, name);
    const list = node("ul", { class: "parts" }, ...frame.labels.map((name, i) => {
      const value = frame.values[s.key][i];
      return node("li", {}, key(name, s.colors[i], frame.links?.[i]), node("b", {}, number(value)), ...(ring.share ? [node("span", { class: "muted num share" }, total ? `${Math.round((value / total) * 100)}%` : "–")] : []));
    }));
    if (ring.apart) list.append(node("li", { class: "apart" }, key(ring.apart.name, ring.apart.color), node("b", {}, number(ring.apart.value))));
    return node("div", { class: "rings" }, node("div", { class: `ring ${view}` }, canvas, ...(view === "pie" ? [] : [node("p", {}, node("b", {}, ring.value), ring.label)])), node("div", {}, ...(ring.note || view === "pie" ? [node("p", { class: "of" }, ring.note ?? `${ring.value} ${ring.label}`)] : []), list));
  }

  function legend(view, data, frame) {
    if (data.series.length < 2) return [];
    const totals = frame.totals ?? data.totals;
    return [node("div", { class: "legend" }, ...data.series.map((s, i) => node("span", { class: `key${view === "line" || (view === "combo" && i === 1) ? " line" : ""}`, "data-color": s.color }, s.name, ...(totals ? [" ", node("b", {}, shown(totals[s.key]))] : []))))];
  }

  function tableBox(title, t) {
    const cells = (tag, list) => list.map((value, i) => node(tag, { class: i ? "num" : null, scope: tag === "th" ? "col" : null }, shown(value)));
    const rows = t.labels.map((name, row) => {
      const tr = node("tr", {}, ...cells("td", [name, ...t.columns.map((c) => c.values[row])]));
      if (t.links) tr.firstChild.replaceChildren(node("a", { href: t.links[row] }, name));
      return tr;
    });
    const box = node("table", { class: "table" }, node("thead", {}, node("tr", {}, ...cells("th", [t.first, ...t.columns.map((c) => c.name)]))), node("tbody", {}, ...rows));
    if (t.totals) box.append(node("tfoot", {}, node("tr", {}, ...cells("td", ["Total", ...t.totals]))));
    return node("div", { class: "chart-table", tabindex: "0", role: "region", "aria-label": `${title}, table` }, box);
  }

  // --- Cards -------------------------------------------------------------------
  const kept = new Map(); // what was chosen in each card, for when the page reads its figures again
  const charts = new Map(); // card: the chart drawn in it
  function start(root, again) {
    root.dataset.started = "";
    const spec = JSON.parse(root.querySelector("script[type='application/json']").textContent);
    const body = root.querySelector("[data-body]"), controls = root.querySelector("[data-controls]"), own = root.querySelector("[data-own-table]");
    const name = spec.charts.map((c) => c.key).join();
    const chosen = (again && kept.get(name)) || { chart: spec.chosen, view: spec.view, unit: spec.unit };
    kept.set(name, chosen);
    let drawn = null, quiet = again;

    const group = (name, label, options, value) => node("div", { class: "seg", role: "group", "aria-label": label },
      ...options.map((o) => node("button", { type: "button", "data-choose": name, "data-value": o.key, "aria-pressed": String(o.key === value) }, ...(o.icon ? [icon(o.icon)] : []), o.name)));

    function draw() {
      const chart = spec.charts.find((c) => c.key === chosen.chart) ?? spec.charts[0];
      const view = chart.views.find((v) => v.key === chosen.view) ?? chart.views[0];
      const data = chart.data[view.data], frame = data.frames.find((f) => f.key === chosen.unit) ?? data.frames[0];
      Object.assign(chosen, { chart: chart.key, view: view.key, unit: data.frames.length > 1 || frame.key !== "all" ? frame.key : chosen.unit });
      root.querySelector("[data-title]").textContent = chart.title;
      root.querySelector("[data-hint]").textContent = frame.hint ?? chart.hint;

      const parts = [];
      if (spec.choose) {
        const id = `choose-${chart.key}`;
        parts.push(node("label", { class: "choose", for: id }, spec.choose, node("select", { class: "form-select form-select-sm", id, "data-choose": "chart" }, ...spec.charts.map((c) => node("option", { value: c.key, selected: c === chart ? "" : null }, c.title)))));
      } else if (spec.charts.length > 1) parts.push(group("chart", spec.label, spec.charts, chart.key));
      if (data.frames.length > 1 && !chart.empty) parts.push(group("unit", "Group by", data.frames, frame.key));
      if (chart.views.length > 1 && (own || !chart.empty)) {
        const views = group("view", "Chart type", chart.views, view.key);
        // The analytics pages name the choice; the small cards of the overview have no room for it
        parts.push(spec.remember ? node("div", { class: "choose" }, node("span", {}, "Chart type"), views) : views);
      }
      controls.replaceChildren(...parts);

      drawn?.destroy();
      drawn = null;
      if (own) own.hidden = view.key !== "table";
      if (chart.empty && !(own && view.key === "table")) { body.replaceChildren(node("div", { class: "empty" }, icon("bar-chart"), "Nothing recorded for this period yet.")); return; }
      if (view.key === "table") { body.replaceChildren(...(own ? [] : [tableBox(chart.title, frame.table)])); return; }
      const suffix = chart.suffix ?? "", canvas = node("canvas", { role: "img", "aria-label": `${chart.title}, ${view.name.toLowerCase()}.${chart.views.some((v) => v.key === "table") ? " Choose Table for the exact figures." : ""}` });
      const rows = ["bars", "grouped", "people"].includes(view.key), round = ["pie", "ring"].includes(view.key);
      const made = round ? ringChart(view.key, data, frame) : rows ? rowChart(view.key, data, frame, suffix) : timeChart(view.key, data, frame, suffix, chart.missing);
      if (round) body.replaceChildren(ringBox(view.key, data, frame, canvas));
      else {
        const box = node("div", { class: "chart-box" }, canvas);
        if (made.height) box.style.height = `${made.height}px`;
        body.replaceChildren(...legend(view.key, data, frame), box);
        made.size?.(box.clientWidth);
      }
      if (quiet) made.config.options.animation = false;
      drawn = new Chart(canvas, made.config);
      charts.set(root, drawn);
    }

    /** Keep the choice in the address, so that Reload, Back, a new period and the download use it too. */
    function remember() {
      if (!spec.remember) return;
      const address = new URL(location.href), choice = { chart: chosen.view, group: chosen.unit, ...(spec.charts.length > 1 ? { compare: chosen.chart } : {}) };
      for (const [name, value] of Object.entries(choice)) {
        if (!value) continue;
        address.searchParams.set(name, value);
        document.querySelectorAll(`form[data-auto-submit] [name=${name}]`).forEach((field) => { field.value = value; });
      }
      history.replaceState(history.state, "", address);
      document.querySelectorAll("a[data-unit-link]").forEach((link) => { link.href = link.href.replace(/performance-(day|week|month|quarter)/, `performance-${chosen.unit}`); });
      document.querySelectorAll("a[data-group-link]").forEach((link) => { const url = new URL(link.href); url.searchParams.set("group", chosen.unit); link.href = url; });
    }

    function choose(name, value) {
      chosen[name] = value;
      draw();
      remember();
      (root.querySelector(`button[data-choose=${name}][data-value="${value}"]`) ?? root.querySelector(`select[data-choose=${name}]`))?.focus({ preventScroll: true });
      document.getElementById("announce").textContent = `${root.querySelector("[data-title]").textContent}, ${root.querySelector("[data-choose=view][aria-pressed=true]")?.textContent ?? "updated"}`;
    }
    root.addEventListener("click", (event) => { const button = event.target.closest("button[data-choose]"); if (button) choose(button.dataset.choose, button.dataset.value); });
    root.addEventListener("change", (event) => { if (event.target.matches("select[data-choose]")) choose("chart", event.target.value); });
    draw();
    quiet = false;
  }

  // The text on the charts uses the same font as the page, so wait for it
  document.fonts.load("400 12px Inter").finally(() => document.querySelectorAll("[data-chart]").forEach((root) => start(root, false)));

  // New figures arrived: draw them in the same way as before, and let go of the old charts
  document.addEventListener("htmx:afterSwap", () => {
    for (const [root, chart] of charts) if (!root.isConnected) { chart.destroy(); charts.delete(root); }
    document.querySelectorAll("[data-chart]:not([data-started])").forEach((root) => start(root, true));
  });
})();
