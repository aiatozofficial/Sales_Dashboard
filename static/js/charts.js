// Draws every [data-chart] card from the JSON next to it (described in reports/charts.py).
// Changing the view or the grouping only redraws the same figures.
(() => {
  const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  const ink = css("--ink"), ink2 = css("--ink-2"), surface = css("--surface");
  const reducedMotion = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const animation = reducedMotion ? false : { duration: 220, easing: "easeOutQuad" };
  Object.assign(Chart.defaults.font, { family: getComputedStyle(document.body).fontFamily, size: 12 });
  Chart.defaults.color = ink2;

  const measureCtx = document.createElement("canvas").getContext("2d");
  const textWidth = (text, font = `600 12px ${Chart.defaults.font.family}`) => {
    if (!measureCtx) return String(text).length * 7;
    measureCtx.font = font;
    return measureCtx.measureText(String(text)).width;
  };
  const isMobile = () => window.innerWidth < 576;
  const pct = (part, whole) => (whole > 0 && part !== null && part !== undefined ? `${Math.round((part / whole) * 1000) / 10}%` : null);
  function hexAlpha(colorValue, alpha) {
    if (!colorValue.startsWith("#")) return colorValue;
    const hex = colorValue.slice(1);
    const full = hex.length === 3 ? [...hex].map((c) => c + c).join("") : hex;
    const n = parseInt(full, 16);
    if (Number.isNaN(n)) return colorValue;
    return `rgba(${(n >> 16) & 255}, ${(n >> 8) & 255}, ${n & 255}, ${alpha})`;
  }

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
  function timeChart(view, data, frame, suffix, missing = "nothing recorded", hiddenKeys = new Set()) {
    const stacked = view === "stacked", count = frame.labels.length, mobile = isMobile();
    // Columns of one group stay side by side, whatever the width of the chart
    const thickness = (width) => Math.max(2, Math.min(28, Math.floor(((width - 50) * 0.72) / (count * data.series.length))));
    const datasets = data.series.map((s, i) => {
      const c = color(s.color), hidden = hiddenKeys.has(s.key);
      if (view === "line" || view === "area" || (view === "combo" && i === 1)) {
        return { type: "line", clip: 8, label: s.name, data: frame.values[s.key], hidden, order: 0, borderColor: c, backgroundColor: view === "area" ? hexAlpha(c, 0.17) : c, fill: view === "area" ? "origin" : false,
          borderWidth: 2, tension: 0, spanGaps: false, pointRadius: count > 35 ? 0 : mobile ? 2.5 : 3.5, pointHoverRadius: 5, pointHitRadius: 12, pointBackgroundColor: c, pointBorderColor: surface, pointBorderWidth: 1.5 };
      }
      return { type: "bar", label: s.name, data: frame.values[s.key], hidden, order: 1, backgroundColor: c, stack: stacked ? "all" : undefined, grouped: view !== "combo",
        maxBarThickness: 44, borderRadius: stacked ? 0 : 3, borderSkipped: "start", borderColor: surface, borderWidth: stacked ? { top: 2 } : view === "columns" ? { left: 1, right: 1 } : 0, categoryPercentage: 0.72, barPercentage: 1 };
    });
    const size = (width) => { if (view === "columns") datasets.forEach((d) => { d.barThickness = thickness(width); }); };
    const timeFooter = (items) => {
      if (!items.length) return "";
      const idx = items[0].dataIndex;
      const byKey = Object.fromEntries(data.series.map((s) => [s.key, frame.values[s.key]?.[idx]]));
      if (byKey.calls != null && byKey.connections != null && byKey.calls > 0) return `Connection rate: ${pct(byKey.connections, byKey.calls)}`;
      if (byKey.on_time != null && byKey.late != null && byKey.missed != null) {
        const done = byKey.on_time + byKey.late, due = done + byKey.missed;
        return due ? `Completed: ${number(done)} of ${number(due)} due (${pct(done, due)})` : "";
      }
      return "";
    };
    return {
      size,
      config: {
        type: "bar", data: { labels: frame.labels, datasets },
        options: {
          maintainAspectRatio: false, animation, interaction: { mode: "index", intersect: false }, onResize: (_, box) => size(box.width),
          scales: { x: { stacked, grid: { display: false }, border: { color: css("--line-strong") }, ticks: { maxRotation: 0, autoSkipPadding: mobile ? 8 : 14, padding: 4, font: { size: mobile ? 11 : 12 } } }, y: values(suffix, stacked) },
          plugins: { legend: { display: false }, tooltip: { ...tooltip, callbacks: {
            title: (items) => frame.titles[items[0].dataIndex],
            label: (x) => ` ${x.dataset.label}: ${x.raw === null ? missing : number(x.raw) + suffix}`,
            labelColor: (x) => swatch(color(data.series[x.datasetIndex].color)).labelColor(),
            footer: timeFooter,
          } } },
        },
      },
    };
  }

  /** Long names on two lines, so that they are never cut off. */
  function twoLines(name, limit = isMobile() ? 14 : 18) {
    if (name.length <= limit) return name;
    const spaces = [...name.matchAll(/ /g)].map((m) => m.index).sort((a, b) => Math.abs(a - name.length / 2) - Math.abs(b - name.length / 2));
    return spaces.length ? [name.slice(0, spaces[0]), name.slice(spaces[0] + 1)] : name;
  }

  /** Proportional centered funnel with stage-to-stage connectors and centered white values. */
  function funnelChart(data, frame) {
    const mobile = isMobile();
    const nums = frame.values.n || [], max = Math.max(...nums, 1), mid = max / 2;
    const stageColors = (data.series[0].colors || []).map(color);
    const minReadable = max * 0.24;
    const ranges = nums.map((val) => {
      const w = val ? minReadable + (val / max) * (max - minReadable) : max * 0.12;
      return [mid - w / 2, mid + w / 2];
    });
    const labelFont = `600 ${mobile ? 12 : 13}px ${Chart.defaults.font.family}`;

    const funnelFlow = { id: "funnelFlow", beforeDatasetsDraw(chart) {
      const meta = chart.getDatasetMeta(0), { ctx } = chart;
      if (!meta?.data?.length) return;
      ctx.save();
      for (let i = 0; i < meta.data.length - 1; i++) {
        const a = meta.data[i], b = meta.data[i + 1];
        const aProps = a.getProps(["x", "base", "y", "height"], true);
        const bProps = b.getProps(["x", "base", "y", "height"], true);
        const aLeft = Math.min(aProps.base, aProps.x), aRight = Math.max(aProps.base, aProps.x);
        const bLeft = Math.min(bProps.base, bProps.x), bRight = Math.max(bProps.base, bProps.x);
        ctx.fillStyle = hexAlpha(stageColors[i] || css("--stage-progress"), 0.16);
        ctx.beginPath();
        ctx.moveTo(aLeft, aProps.y + aProps.height / 2);
        ctx.lineTo(aRight, aProps.y + aProps.height / 2);
        ctx.lineTo(bRight, bProps.y - bProps.height / 2);
        ctx.lineTo(bLeft, bProps.y - bProps.height / 2);
        ctx.closePath();
        ctx.fill();
      }
      ctx.restore();
    } };
    const funnelCounts = { id: "funnelCounts", afterDatasetsDraw(chart) {
      const meta = chart.getDatasetMeta(0), { ctx } = chart;
      ctx.save();
      Object.assign(ctx, { font: labelFont, textAlign: "center", textBaseline: "middle" });
      meta.data.forEach((bar, i) => {
        const props = bar.getProps(["x", "base", "y"], true);
        ctx.fillStyle = nums[i] ? "#ffffff" : ink2;
        ctx.fillText(number(nums[i]), (props.base + props.x) / 2, props.y + 0.5);
      });
      ctx.restore();
    } };
    return { height: nums.length * (mobile ? 42 : 44) + 12, config: {
      type: "bar",
      data: {
        labels: frame.labels,
        datasets: [{
          label: "Leads",
          data: ranges,
          backgroundColor: nums.map((v, i) => (v ? stageColors[i] : css("--neutral-soft"))),
          borderColor: surface,
          borderWidth: 1.5,
          borderRadius: 6,
          borderSkipped: false,
          barPercentage: 0.78,
          categoryPercentage: 0.88,
        }],
      },
      plugins: [funnelFlow, funnelCounts],
      options: {
        indexAxis: "y", maintainAspectRatio: false, animation,
        interaction: { mode: "index", axis: "y", intersect: false },
        layout: { padding: { left: 2, right: 2, top: 2, bottom: 2 } },
        scales: { x: { display: false, min: 0, max }, y: { display: false } },
        plugins: { legend: { display: false }, tooltip: { ...tooltip, callbacks: {
          title: (items) => frame.labels[items[0].dataIndex],
          label: (x) => ` Leads: ${number(nums[x.dataIndex])}`,
          labelColor: (x) => swatch(stageColors[x.dataIndex]).labelColor(),
          afterLabel: (x) => {
            const i = x.dataIndex, lines = [];
            if (frame.notes?.[i]) lines.push(` Of received: ${frame.notes[i]}`);
            if (i > 0 && frame.steps?.[i]) {
              const drop = frame.dropoffs?.[i];
              lines.push(` From ${frame.labels[i - 1]}: ${frame.steps[i]}${drop != null ? ` (−${number(drop)} drop-off)` : ""}`);
            }
            return lines;
          },
        } } },
      },
    } };
  }

  function funnelBox(data, frame, canvas) {
    const [s] = data.series, nums = frame.values[s.key] || [];
    const list = node("ul", { class: "parts funnel-parts" }, ...frame.labels.map((name, i) => {
      const share = frame.notes?.[i];
      return node(
        "li",
        {},
        node("span", { class: "key", "data-color": s.colors[i] }, name),
        node("b", {}, number(nums[i]), ...(share ? [" ", node("span", { class: "muted fw-normal" }, `(${share})`)] : []))
      );
    }));
    const box = node("div", { class: "funnel-canvas" }, canvas);
    return { box, layout: node("div", { class: "funnel-box" }, box, list) };
  }

  /** One row per name: bars (one measure), grouped (two side by side) or people (parts of a whole). */
  function rowChart(view, data, frame, suffix, hiddenKeys = new Set()) {
    const stacked = view === "people", single = data.series.length === 1, mobile = isMobile();
    const endFont = `600 ${mobile ? 11 : 12}px ${Chart.defaults.font.family}`;
    const formatEnd = (val, i) => number(val) + suffix + (frame.notes?.[i] ? (mobile ? ` · ${frame.notes[i]}` : `  (${frame.notes[i]})`) : "");
    let maxEndWidth = 0;
    if (!stacked) {
      data.series.forEach((s) => {
        if (hiddenKeys.has(s.key)) return;
        (frame.values[s.key] || []).forEach((v, i) => {
          maxEndWidth = Math.max(maxEndWidth, textWidth(formatEnd(v, i), endFont));
        });
      });
    }
    const rightPad = stacked ? 6 : Math.min(mobile ? 88 : 132, Math.max(38, Math.ceil(maxEndWidth) + 14));
    const ends = { id: "ends", afterDatasetsDraw(chart) { // the value at the end of each bar
      if (stacked) return;
      const { ctx } = chart;
      ctx.save();
      Object.assign(ctx, { fillStyle: ink, font: endFont, textBaseline: "middle" });
      chart.data.datasets.forEach((set, n) => {
        if (!chart.isDatasetVisible(n)) return;
        chart.getDatasetMeta(n).data.forEach((bar, i) => ctx.fillText(formatEnd(set.data[i], i), bar.x + 7, bar.y + 0.5));
      });
      ctx.restore();
    } };
    const open = (items) => (items.length && frame.links ? frame.links[items[0].index] : null);
    const rowFooter = (items) => {
      if (!items.length) return "";
      const idx = items[0].dataIndex;
      const byKey = Object.fromEntries(data.series.map((s) => [s.key, frame.values[s.key]?.[idx]]));
      if (byKey.received != null && byKey.converted != null && byKey.received > 0) return `Conversion rate: ${pct(byKey.converted, byKey.received)}`;
      if (stacked && data.series.length > 1) {
        const sum = data.series.reduce((acc, s) => acc + (frame.values[s.key]?.[idx] || 0), 0);
        return `Total: ${number(sum)}${suffix}`;
      }
      return "";
    };
    return { height: frame.labels.length * (view === "grouped" ? 50 : 36) + 34, config: {
      type: "bar",
      data: { labels: frame.labels.map((l) => twoLines(l)), datasets: data.series.map((s) => ({ label: s.name, data: frame.values[s.key], hidden: hiddenKeys.has(s.key), backgroundColor: s.colors ? s.colors.map(color) : color(s.color),
        maxBarThickness: 18, categoryPercentage: 0.8, barPercentage: stacked || single ? 0.85 : 0.92, stack: stacked ? "all" : undefined, borderRadius: stacked ? 0 : 3, borderSkipped: "start", borderColor: surface, borderWidth: stacked ? { right: 2 } : 0 })) },
      plugins: [ends],
      options: {
        indexAxis: "y", maintainAspectRatio: false, animation, interaction: { mode: "index", axis: "y", intersect: false }, layout: { padding: { right: rightPad } },
        onClick: (_, items) => { const link = open(items); if (link) location.href = link; },
        onHover: (event, items) => { event.native.target.style.cursor = open(items) ? "pointer" : "default"; },
        scales: { x: { ...values(suffix, stacked), max: undefined }, y: { stacked, grid: { display: false }, border: { display: false }, ticks: { color: ink, font: { size: mobile ? 12 : 13 }, autoSkip: false } } },
        plugins: { legend: { display: false }, tooltip: { ...tooltip, callbacks: { title: (items) => frame.labels[items[0].dataIndex], label: (x) => ` ${x.dataset.label}: ${number(x.raw)}${suffix}`, footer: rowFooter } } },
      },
    } };
  }

  /** A pie, or a doughnut with the total in the middle. */
  function ringChart(view, data, frame) {
    const [s] = data.series, parts = frame.values[s.key], total = parts.reduce((a, b) => a + b, 0);
    return { config: {
      type: "doughnut",
      data: { labels: frame.labels, datasets: [{ data: parts, backgroundColor: s.colors.map(color), borderColor: surface, borderWidth: total && Math.max(...parts) < total ? 2 : 0, hoverOffset: 4 }] },
      options: { maintainAspectRatio: false, cutout: view === "pie" ? 0 : "74%", layout: { padding: 3 }, animation,
        onClick: (_, items) => { if (items.length && frame.links) location.href = frame.links[items[0].index]; },
        onHover: (event, items) => { event.native.target.style.cursor = items.length && frame.links ? "pointer" : "default"; },
        plugins: { legend: { display: false }, tooltip: { ...tooltip, callbacks: { label: (x) => total ? ` ${number(x.raw)} of ${number(total)} (${Math.round((x.raw / total) * 100)}%)` : ` ${number(x.raw)}` } } } },
    } };
  }

  // --- The parts around the chart ----------------------------------------------
  /** The doughnut with its figures as text beside it. */
  function ringBox(view, data, frame, canvas, getChart) {
    const { ring } = data, [s] = data.series, total = frame.values[s.key].reduce((a, b) => a + b, 0);
    const key = (name, c, link) => node(link ? "a" : "span", { class: "key", "data-color": c, href: link }, name);
    const highlight = (index, on) => {
      const chart = getChart();
      if (!chart) return;
      const active = on ? [{ datasetIndex: 0, index }] : [];
      chart.setActiveElements(active);
      chart.tooltip?.setActiveElements(active, { x: 0, y: 0 });
      chart.update("none");
    };
    const list = node("ul", { class: "parts" }, ...frame.labels.map((name, i) => {
      const value = frame.values[s.key][i];
      const li = node("li", {}, key(name, s.colors[i], frame.links?.[i]), node("b", {}, number(value)), ...(ring.share ? [node("span", { class: "muted num share" }, total ? `${Math.round((value / total) * 100)}%` : "–")] : []));
      li.addEventListener("mouseenter", () => highlight(i, true));
      li.addEventListener("mouseleave", () => highlight(i, false));
      li.addEventListener("focusin", () => highlight(i, true));
      li.addEventListener("focusout", () => highlight(i, false));
      return li;
    }));
    if (ring.apart) list.append(node("li", { class: "apart" }, key(ring.apart.name, ring.apart.color), node("b", {}, number(ring.apart.value))));
    return node("div", { class: "rings" }, node("div", { class: `ring ${view}` }, canvas, ...(view === "pie" ? [] : [node("p", {}, node("b", {}, ring.value), ring.label)])), node("div", {}, ...(ring.note || view === "pie" ? [node("p", { class: "of" }, ring.note ?? `${ring.value} ${ring.label}`)] : []), list));
  }

  function legend(view, data, frame, getChart, hiddenKeys) {
    if (data.series.length < 2) return [];
    const totals = frame.totals ?? data.totals;
    return [node("div", { class: "legend", role: "group", "aria-label": "Series visibility" }, ...data.series.map((s, i) => {
      const off = hiddenKeys.has(s.key);
      const btn = node("button", {
        type: "button",
        class: `key${view === "line" || (view === "combo" && i === 1) ? " line" : ""}${off ? " is-off" : ""}`,
        "data-color": s.color,
        "aria-pressed": String(!off),
        title: `Toggle ${s.name}`,
      }, s.name, ...(totals ? [" ", node("b", {}, shown(totals[s.key]))] : []));
      btn.addEventListener("click", () => {
        const chart = getChart();
        if (!chart) return;
        const hide = !hiddenKeys.has(s.key);
        if (hide) hiddenKeys.add(s.key);
        else hiddenKeys.delete(s.key);
        chart.setDatasetVisibility(i, !hide);
        chart.update();
        btn.setAttribute("aria-pressed", String(!hide));
        btn.classList.toggle("is-off", hide);
        const announce = document.getElementById("announce");
        if (announce) announce.textContent = `${s.name} ${hide ? "hidden" : "shown"}`;
      });
      return btn;
    }))];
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
    if (!root.isConnected || root.dataset.started !== undefined || root.closest("[hidden]")) return;
    root.dataset.started = "";
    const spec = JSON.parse(root.querySelector("script[type='application/json']").textContent);
    const body = root.querySelector("[data-body]"), controls = root.querySelector("[data-controls]"), own = root.querySelector("[data-own-table]");
    const name = spec.charts.map((c) => c.key).join();
    const chosen = (again && kept.get(name)) || { chart: spec.chosen, view: spec.view, unit: spec.unit, hidden: [] };
    if (!(chosen.hidden instanceof Set)) chosen.hidden = new Set(chosen.hidden || []);
    kept.set(name, chosen);
    let drawn = null, quiet = again;
    const getChart = () => drawn;

    const group = (name, label, options, value) => node("div", { class: "seg", role: "group", "aria-label": label },
      ...options.map((o) => node("button", { type: "button", "data-choose": name, "data-value": o.key, "aria-pressed": String(o.key === value) }, ...(o.icon ? [icon(o.icon)] : []), o.name)));
    const dropdownMenu = (name, label, options, value, { iconOnly = false } = {}) => {
      const current = options.find((o) => o.key === value) ?? options[0];
      return node("div", { class: `dropdown chart-dd${iconOnly ? " chart-more" : ""}` },
        node("button", {
          type: "button",
          class: iconOnly ? "btn btn-sm btn-outline-secondary chart-more-btn" : "btn btn-sm period-btn dropdown-toggle chart-dd-btn",
          "data-bs-toggle": "dropdown",
          "aria-expanded": "false",
          "aria-label": `${label}: ${current?.name ?? ""}`,
          title: `${label}: ${current?.name ?? ""}`,
        }, ...(iconOnly ? [icon("three-dots")] : [current?.name ?? ""])),
        node("ul", { class: "dropdown-menu dropdown-menu-end" }, ...options.map((o) => node("li", {},
          node("button", { type: "button", class: `dropdown-item${o.key === value ? " active" : ""}`, "data-choose": name, "data-value": o.key, "aria-pressed": String(o.key === value) }, ...(o.icon ? [icon(o.icon)] : []), o.name)
        )))
      );
    };

    const fillTitleMenu = (menu, chart, data, frame) => {
      if (!menu) return;
      const [s] = data.series, nums = frame.values[s.key] || [];
      const rows = frame.labels.map((name, i) => node("tr", {},
        node("td", {}, node("span", { class: "key", "data-color": s.colors?.[i] }, name)),
        node("td", { class: "num fw-semibold" }, shown(nums[i])),
        node("td", { class: "num muted" }, frame.notes?.[i] ?? "–"),
        node("td", { class: "num muted" }, frame.steps?.[i] ?? "–")
      ));
      menu.replaceChildren(
        node("div", { class: "title-dd-head small muted" }, frame.hint ?? chart.hint),
        node("table", { class: "table table-sm title-dd-table" },
          node("thead", {}, node("tr", {}, node("th", {}, "Stage"), node("th", { class: "num" }, "Leads"), node("th", { class: "num" }, "Share"), node("th", { class: "num" }, "Step"))),
          node("tbody", {}, ...rows)
        )
      );
    };

    function draw() {
      const chart = spec.charts.find((c) => c.key === chosen.chart) ?? spec.charts[0];
      const view = chart.views.find((v) => v.key === chosen.view) ?? chart.views[0];
      const data = chart.data[view.data], frame = data.frames.find((f) => f.key === chosen.unit) ?? data.frames[0];
      Object.assign(chosen, { chart: chart.key, view: view.key, unit: data.frames.length > 1 || frame.key !== "all" ? frame.key : chosen.unit });
      root.querySelector("[data-title]").textContent = chart.title;
      root.querySelector("[data-hint]").textContent = frame.hint ?? chart.hint;
      fillTitleMenu(root.querySelector("[data-title-menu]"), chart, data, frame);

      const parts = [];
      if (spec.choose) {
        const id = `choose-${chart.key}`;
        parts.push(node("label", { class: "choose", for: id }, spec.choose, node("select", { class: "form-select form-select-sm", id, "data-choose": "chart" }, ...spec.charts.map((c) => node("option", { value: c.key, selected: c === chart ? "" : null }, c.title)))));
      } else if (spec.charts.length > 1) {
        parts.push(spec.remember ? group("chart", spec.label, spec.charts, chart.key) : dropdownMenu("chart", spec.label || "Metric", spec.charts, chart.key));
      }
      if (data.frames.length > 1 && !chart.empty) {
        parts.push(spec.remember ? group("unit", "Group by", data.frames, frame.key) : dropdownMenu("unit", "Group by", data.frames, frame.key));
      }
      if (chart.views.length > 1 && (own || !chart.empty)) {
        if (!spec.remember) {
          parts.push(dropdownMenu("view", "Chart type", chart.views, view.key, { iconOnly: parts.length >= 1 }));
        } else {
          parts.push(node("div", { class: "choose" }, node("span", {}, "Chart type"), group("view", "Chart type", chart.views, view.key)));
        }
      }
      controls.replaceChildren(...parts);

      drawn?.destroy();
      drawn = null;
      if (own) own.hidden = view.key !== "table";
      if (chart.empty && !(own && view.key === "table")) { body.replaceChildren(node("div", { class: "empty" }, icon("bar-chart"), "Nothing recorded for this period yet.")); return; }
      if (view.key === "table") { body.replaceChildren(...(own ? [] : [tableBox(chart.title, frame.table)])); return; }
      const suffix = chart.suffix ?? "", canvas = node("canvas", { role: "img", "aria-label": `${chart.title}, ${view.name.toLowerCase()}.${chart.views.some((v) => v.key === "table") ? " Choose Table for the exact figures." : ""}` });
      const rows = ["bars", "grouped", "people"].includes(view.key), round = ["pie", "ring"].includes(view.key);
      const made = view.key === "funnel" ? funnelChart(data, frame) : round ? ringChart(view.key, data, frame) : rows ? rowChart(view.key, data, frame, suffix, chosen.hidden) : timeChart(view.key, data, frame, suffix, chart.missing, chosen.hidden);
      if (round) body.replaceChildren(ringBox(view.key, data, frame, canvas, getChart));
      else if (view.key === "funnel") {
        const funnel = funnelBox(data, frame, canvas);
        if (made.height) funnel.box.style.height = `${made.height}px`;
        body.replaceChildren(funnel.layout);
      } else {
        const box = node("div", { class: "chart-box" }, canvas);
        if (made.height) box.style.height = `${made.height}px`;
        body.replaceChildren(...legend(view.key, data, frame, getChart, chosen.hidden), box);
        made.size?.(box.clientWidth);
      }
      if (quiet) made.config.options.animation = false;
      if (!root.isConnected) return;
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
      const target = root.querySelector(`.seg button[data-choose=${name}][data-value="${value}"]`)
        ?? root.querySelector(`select[data-choose=${name}]`)
        ?? root.querySelector(`[data-choose=${name}][data-value="${value}"]`)?.closest(".chart-dd")?.querySelector("button[data-bs-toggle=dropdown]");
      target?.focus({ preventScroll: true });
      document.getElementById("announce").textContent = `${root.querySelector("[data-title]").textContent}, ${root.querySelector("[data-choose=view][aria-pressed=true]")?.textContent ?? "updated"}`;
    }
    root.addEventListener("click", (event) => { const button = event.target.closest("button[data-choose]"); if (button) choose(button.dataset.choose, button.dataset.value); });
    root.addEventListener("change", (event) => { if (event.target.matches("select[data-choose]")) choose("chart", event.target.value); });
    draw();
    quiet = false;
  }

  // The text on the charts uses the same font as the page, so wait for it
  document.fonts.load("400 12px Inter").finally(() => document.querySelectorAll("[data-chart]").forEach((root) => start(root, false)));

  // New figures arrived: clean up replaced charts first, then draw fresh cards with saved choices
  document.addEventListener("htmx:beforeCleanupElement", (event) => {
    const target = event.detail?.elt;
    if (!target) return;
    target.querySelectorAll?.("[data-chart]").forEach((root) => {
      const chart = charts.get(root);
      if (chart) { chart.destroy(); charts.delete(root); }
    });
    if (target.matches?.("[data-chart]")) {
      const chart = charts.get(target);
      if (chart) { chart.destroy(); charts.delete(target); }
    }
  });
  document.addEventListener("htmx:afterSwap", () => {
    for (const [root, chart] of charts) if (!root.isConnected) { chart.destroy(); charts.delete(root); }
    document.querySelectorAll("[data-chart]:not([data-started])").forEach((root) => start(root, true));
  });
  document.addEventListener("dash:section-shown", () => {
    document.querySelectorAll("[data-chart]:not([data-started])").forEach((root) => {
      if (!root.closest("[hidden]")) start(root, false);
    });
    for (const [root, chart] of charts) {
      if (root.isConnected && !root.closest("[hidden]")) chart.resize();
    }
  });
})();
