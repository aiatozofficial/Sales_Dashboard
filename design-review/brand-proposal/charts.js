// Figures and charts for the preview. Everything is counted from data.js; nothing is made up or smoothed.

// --- Dates (plain YYYY-MM-DD text, so time zones cannot shift a day) -------
const TODAY = D.now.slice(0, 10);
const FIRST = Object.keys(D.daily.all).sort()[0]; // first recorded activity
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const utc = (day) => new Date(day + "T00:00Z");
const add = (day, n) => new Date(utc(day).getTime() + n * 864e5).toISOString().slice(0, 10);
const short = (day) => `${+day.slice(8)} ${MONTHS[+day.slice(5, 7) - 1]}`;
const monthEnd = (day) => add(add(day.slice(0, 7) + "-28", 4).slice(0, 7) + "-01", -1);

/** Days, weeks (Monday to Sunday) or months between two dates. The first and last are cut to the chosen period. */
function buckets(unit, from, to) {
  const list = [];
  for (let start = from; start <= to; ) {
    const natural = unit === "day" ? start : unit === "week" ? add(start, 6 - ((utc(start).getUTCDay() + 6) % 7)) : monthEnd(start);
    const end = natural < to ? natural : to;
    const range = start === end ? short(start) : start.slice(5, 7) === end.slice(5, 7) ? `${+start.slice(8)}–${short(end)}` : `${short(start)}–${short(end)}`;
    const whole = start.endsWith("-01") && end === monthEnd(start);
    list.push({
      from: start, to: end,
      label: unit === "month" ? `${MONTHS[+start.slice(5, 7) - 1]}${start.slice(0, 4) === TODAY.slice(0, 4) ? "" : " " + start.slice(0, 4)}` : unit === "week" ? short(start) : range,
      title: (unit === "month" && whole ? `${MONTHS[+start.slice(5, 7) - 1]} ${start.slice(0, 4)}` : range) + (end === TODAY ? " (so far)" : ""),
    });
    start = add(end, 1);
  }
  // Today joins the daily charts once something has been recorded
  if (unit === "day" && list.length > 1 && to === TODAY && !D.daily.all[TODAY]) list.pop();
  return list;
}

// --- Figures ----------------------------------------------------------------
const KEYS = ["calls", "connections", "qualified", "converted"];
function totals(who, from, to) {
  const sum = { calls: 0, connections: 0, qualified: 0, converted: 0 };
  for (const [day, row] of Object.entries(D.daily[who] || {})) if (day >= from && day <= to) KEYS.forEach((k, i) => { sum[k] += row[i]; });
  return sum;
}
/** One value per bucket. Today stays empty until something is recorded, because the day is not over. */
const series = (who, list, key) => list.map((b) => { const n = totals(who, b.from, b.to)[key]; return b.from === TODAY && !n ? null : n; });
/** Calls that connected, in percent. Empty where there were no calls: that is unknown, not 0%. */
const rates = (who, list) => list.map((b) => { const t = totals(who, b.from, b.to); return t.calls ? Math.round((t.connections / t.calls) * 1000) / 10 : null; });

/** What became of each follow-up: on time, late, overdue (missed) or pending (not due yet). */
const outcome = (f) => (f.done ? (f.done <= f.due.slice(0, 10) ? "ontime" : "late") : f.due < D.now ? "overdue" : "pending");
function followUps(who, from, to) {
  const c = { ontime: 0, late: 0, overdue: 0, pending: 0 };
  for (const f of D.follow) {
    if (who !== "all" && f.e !== +who) continue;
    const o = outcome(f), day = f.due.slice(0, 10);
    if (o === "pending" || (day >= from && day <= to)) c[o]++; // everything not due yet, plus what fell due in the period
  }
  c.completed = c.ontime + c.late;
  c.due = c.completed + c.overdue;
  c.rate = c.due ? Math.round((c.completed / c.due) * 1000) / 10 : null;
  return c;
}

// Ten statuses in five stages, for short summaries. The ten stay available in Performance analytics.
const STAGES = [
  ["New", ["NEW"], "--stage-new"],
  ["In progress", ["CALL_ATTEMPTED", "CONNECTED", "INTERESTED", "FOLLOW_UP"], "--stage-progress"],
  ["Qualified", ["QUALIFIED"], "--stage-qualified"],
  ["Converted", ["CONVERTED"], "--converted"],
  ["Closed", ["NOT_INTERESTED", "INVALID", "LOST"], "--stage-closed"],
];
const owned = (who) => (who === "all" ? D.leads : D.leads.filter((l) => l.e === +who));
const stageCount = (leads, codes) => leads.filter((l) => codes.includes(l.s)).length;

// --- Charts -----------------------------------------------------------------
const css = (n) => getComputedStyle(document.documentElement).getPropertyValue(n).trim();
const MOTION = matchMedia("(prefers-reduced-motion: reduce)").matches ? false : { duration: 220, easing: "easeOutQuad" };
let drawn = [];
const clearCharts = () => { drawn.forEach((c) => c.destroy()); drawn = []; };
const make = (canvas, config) => drawn.push(new Chart(canvas, config));

const INK = css("--ink"), INK2 = css("--ink-2"), GRID = css("--line");
Object.assign(Chart.defaults.font, { family: "Inter, system-ui, sans-serif", size: 12, weight: 400 });
Chart.defaults.color = INK2;
const tooltip = { backgroundColor: css("--navy"), padding: 10, cornerRadius: 8, boxPadding: 5, boxWidth: 9, boxHeight: 9, titleFont: { weight: 600, size: 13 }, bodyFont: { size: 13 }, titleMarginBottom: 6, bodySpacing: 4, caretSize: 5 };
const valueAxis = (unit) => ({ beginAtZero: true, max: unit === "%" ? 100 : undefined, grid: { color: GRID, drawTicks: false }, border: { display: false }, ticks: { precision: 0, maxTicksLimit: 5, padding: 8, callback: (v) => v + (unit || "") } });

/** Values over time. view: combo, grouped, stacked, line or total (running total as an area). */
function timeChart(canvas, { view, list, sets, unit = "" }) {
  const running = (values) => { let sum = 0; return values.map((v) => (v === null ? null : (sum += v))); };
  // Grouped columns stay side by side, whatever the width of the chart
  const thickness = (width) => Math.max(2, Math.min(28, Math.floor(((width - 50) * 0.72) / (list.length * sets.length))));
  const datasets = sets.map((s, i) => {
    const color = css(s.color);
    const line = view === "line" || view === "total" || (view === "combo" && i === 1);
    const data = view === "total" ? running(s.values) : s.values;
    return line
      ? { type: "line", label: s.name, data, order: 0, borderColor: color, backgroundColor: view === "total" ? color + "1f" : color, fill: view === "total" ? "origin" : false,
          borderWidth: 2, tension: 0, spanGaps: false, pointRadius: list.length > 35 ? 0 : 3.5, pointHoverRadius: 5, pointHitRadius: 12, pointBackgroundColor: color, pointBorderColor: "#fff", pointBorderWidth: 1.5 }
      : { type: "bar", label: s.name, data, order: 1, backgroundColor: color, hoverBackgroundColor: color, stack: view === "stacked" ? "all" : undefined, barThickness: view === "grouped" ? thickness(canvas.parentNode.clientWidth) : undefined, maxBarThickness: 44,
          borderRadius: view === "stacked" ? 0 : 3, borderSkipped: "start", borderColor: "#fff", borderWidth: view === "stacked" ? { top: 2 } : view === "grouped" ? { left: 1, right: 1 } : 0, categoryPercentage: 0.72, barPercentage: 1 };
  });
  make(canvas, {
    type: "bar",
    data: { labels: list.map((b) => b.label), datasets },
    options: {
      maintainAspectRatio: false, animation: MOTION, interaction: { mode: "index", intersect: false },
      onResize: (chart, size) => { if (view === "grouped") chart.data.datasets.forEach((d) => { d.barThickness = thickness(size.width); }); },
      scales: { x: { stacked: view === "stacked", grid: { display: false }, border: { color: "#b9c8d1" }, ticks: { maxRotation: 0, autoSkipPadding: 14, padding: 4 } }, y: { ...valueAxis(unit), stacked: view === "stacked" } },
      plugins: { legend: { display: false }, tooltip: { ...tooltip, callbacks: {
        title: (items) => list[items[0].dataIndex].title,
        label: (x) => ` ${x.dataset.label}: ${x.raw === null ? "nothing recorded yet" : x.raw + unit}`,
        labelColor: (x) => ({ backgroundColor: css(sets[x.datasetIndex].color), borderColor: css(sets[x.datasetIndex].color), borderRadius: 2 }),
      } } },
    },
  });
}

/** Horizontal bars, one row per name. Several sets are stacked. open(i) runs when a row is selected. */
function rowChart(canvas, { names, sets, open }) {
  canvas.parentNode.style.height = `${names.length * 36 + 34}px`;
  const single = sets.length === 1;
  const ends = { id: "ends", afterDatasetsDraw(chart) { // the value at the end of each bar
    if (!single) return;
    const { ctx } = chart;
    ctx.save();
    Object.assign(ctx, { fillStyle: INK, font: "600 12px Inter, sans-serif", textBaseline: "middle" });
    chart.getDatasetMeta(0).data.forEach((bar, i) => ctx.fillText(chart.data.datasets[0].data[i], bar.x + 7, bar.y + 0.5));
    ctx.restore();
  } };
  make(canvas, {
    type: "bar",
    data: { labels: names, datasets: sets.map((s) => ({ label: s.name, data: s.values, backgroundColor: s.colors ? s.colors.map(css) : css(s.color), maxBarThickness: 18, categoryPercentage: 0.8, barPercentage: 0.85, stack: "all", borderRadius: single ? 3 : 0, borderSkipped: "start", borderColor: "#fff", borderWidth: single ? 0 : { right: 2 } })) },
    plugins: [ends],
    options: {
      indexAxis: "y", maintainAspectRatio: false, animation: MOTION, interaction: { mode: "index", axis: "y", intersect: false }, layout: { padding: { right: single ? 34 : 4 } },
      onClick: (_, items) => open && items.length && open(items[0].index),
      onHover: (e, items) => { e.native.target.style.cursor = open && items.length ? "pointer" : "default"; },
      scales: { x: { ...valueAxis(), stacked: true }, y: { stacked: true, grid: { display: false }, border: { display: false }, ticks: { color: INK, font: { size: 13 }, autoSkip: false } } },
      plugins: { legend: { display: false }, tooltip: { ...tooltip, callbacks: { label: (x) => ` ${x.dataset.label}: ${x.raw}` } } },
    },
  });
}

function ringChart(canvas, parts) {
  const total = parts.reduce((a, p) => a + p.value, 0);
  make(canvas, {
    type: "doughnut",
    data: { labels: parts.map((p) => p.name), datasets: [{ data: parts.map((p) => p.value), backgroundColor: parts.map((p) => css(p.color)), borderColor: "#fff", borderWidth: 2, hoverOffset: 3 }] },
    options: { maintainAspectRatio: false, cutout: "74%", layout: { padding: 2 }, animation: MOTION, plugins: { legend: { display: false }, tooltip: { ...tooltip, callbacks: { label: (x) => ` ${x.raw} of ${total} (${Math.round((x.raw / total) * 100)}%)` } } } },
  });
}
