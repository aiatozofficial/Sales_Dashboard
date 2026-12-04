// Screens and controls of the preview. Changes made here last until the page is reloaded and never reach the application.
{
  const $ = (s, r = document) => r.querySelector(s);
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
  const ic = (n) => `<i class="bi bi-${n}" aria-hidden="true"></i>`;
  const ini = (n) => n.split(" ").map((x) => x[0]).join("").slice(0, 2);
  const nameOf = (id) => D.employees.find((e) => e.id === id)?.name || "Unassigned";
  const label = Object.fromEntries(D.statuses);
  const OPEN = STAGES.slice(0, 3).flatMap((s) => s[1]);
  const pct = (n) => (n === null ? "–" : `${n}%`);
  const seg = (key, title, list, value) => `<div class="seg" role="group" aria-label="${title}">${list.map(([v, t, i]) => `<button type="button" data-set="${key}" data-v="${v}" aria-pressed="${v === value}">${i ? ic(i) : ""}${t}</button>`).join("")}</div>`;
  const select = (key, title, list, value) => `<label class="field">${title}<select data-pick="${key}" id="pick-${key}">${list.map(([v, t]) => `<option value="${esc(v)}" ${String(v) === String(value) ? "selected" : ""}>${esc(t)}</option>`).join("")}</select></label>`;
  const key = (color, text, value, line) => `<span class="key${line ? " ln" : ""}" style="--c:var(${color})">${text}${value === undefined ? "" : ` <b>${value}</b>`}</span>`;
  const UNITS = [["day", "Daily"], ["week", "Weekly"], ["month", "Monthly"]];

  // What the person has chosen. Views are remembered per analytics section.
  const S = { what: "calls", unit: "day", period: "30", group: "week", emp: "all", metric: "calls", sort: "calls", list: {}, page: 0,
    view: { team: "line", employees: "bars", calls: "combo", conversions: "grouped", statuses: "bars", followups: "ring" } };
  let role, page, query;

  // --- Frame -----------------------------------------------------------------
  const NAV = {
    admin: [["", [["overview", "Overview", "grid-1x2"]]],
      ["Leads", [["leads", "Lead management", "person-lines-fill"], ["import", "Lead import", "upload"], ["distribution", "Lead distribution", "diagram-3"]]],
      ["Daily work", [["followups", "Follow-ups", "calendar-check"], ["activity", "Activity monitoring", "telephone"]]],
      ["Team and results", [["employees", "Employees", "people"], ["analytics", "Performance analytics", "graph-up"], ["reports", "Reports & downloads", "download"]]],
      ["System", [["settings", "Settings", "gear"]]]],
    employee: [["", [["overview", "My overview", "grid-1x2"]]],
      ["My work", [["leads", "My leads", "person-lines-fill"], ["followups", "My follow-ups", "calendar-check"], ["activity", "Activity history", "clock-history"]]],
      ["My results", [["analytics", "My performance", "graph-up"], ["downloads", "Downloads", "download"]]]],
  };
  const who = () => (role === "admin" ? "all" : D.me);
  const mine = () => D.follow.filter((f) => !f.done && (role === "admin" || f.e === D.me));
  const late = () => mine().filter((f) => f.due < D.now);
  const go = (p, q = {}) => `#/${role}/${p}${Object.keys(q).length ? "?" + new URLSearchParams(q) : ""}`;

  function frame(body) {
    const me = role === "admin" ? ["Demo Owner", "Super Admin"] : [nameOf(D.me), "Sales Executive"], over = late().length;
    const links = NAV[role].map(([h, l]) => (h ? `<h3>${h}</h3>` : "") + l.map(([p, t, i]) => `<a href="${go(p)}" ${p === page ? 'aria-current="page"' : ""}>${ic(i)}${t}${p === "followups" && over ? `<span class="count">${over}<span class="sr"> overdue</span></span>` : ""}</a>`).join("")).join("");
    const other = role === "admin" ? ["employee", "employee"] : ["admin", "admin"];
    return `<aside class="side" id="side"><div class="logo"><img src="logo.png" width="572" height="371" alt="AI A to Z, Basics to Brilliance"></div><nav aria-label="Main">${links}</nav>
<div class="switch">Design preview. <a href="#/${other[0]}/overview">View as ${other[1]}</a></div></aside><div class="shade" data-do="menu"></div>
<div class="frame"><div class="top"><button class="btn line menu" data-do="menu" aria-expanded="false" aria-controls="side">${ic("list")} Menu</button><img class="logo-m" src="logo.png" alt="AI A to Z"><span class="today muted">${utc(TODAY).toLocaleDateString("en-GB", { weekday: "long", day: "numeric", month: "long", year: "numeric", timeZone: "UTC" })}</span>
<div class="end"><span class="sample">Sample<span> data</span></span><a class="bell" href="${go("followups")}" aria-label="${over} overdue follow-ups">${ic("bell")}${over ? `<b>${over}</b>` : ""}</a>
<div class="account"><button type="button" data-do="account" aria-expanded="false" aria-label="Account of ${me[0]}"><span class="avatar">${ini(me[0])}</span><span><strong>${me[0]}</strong><span class="muted">${me[1]}</span></span>${ic("chevron-down")}</button><div class="drop"><a href="${go("password")}">${ic("key")} Change password</a><a href="#/signin">${ic("box-arrow-right")} Sign out</a></div></div></div></div>
<main class="main" tabindex="-1"><div class="inner">${body}</div></main></div>`;
  }
  const sum = (tone, icon, name, value, href) => `<a class="sum ${tone}" href="${href}"><span>${name}</span><b>${value}</b>${ic(icon)}</a>`;

  // --- Overview --------------------------------------------------------------
  const RANGE = { day: ["Last 14 days", () => add(TODAY, -14)], week: ["Last 8 weeks", () => add(TODAY, -49 - ((utc(TODAY).getUTCDay() + 6) % 7))], month: ["Since August", () => FIRST] };
  const latest = (a, b) => (a > b ? a : b);
  const SETS = { calls: [["Calls attempted", "calls", "--attempted"], ["Successful connections", "connections", "--connected"]], conversions: [["Qualified leads", "qualified", "--qualified"], ["Converted leads", "converted", "--converted"]] };
  const sets = (what, w, list) => SETS[what].map(([name, k, color]) => ({ name, color, values: series(w, list, k) }));
  const legend = (what, w, from, view) => { const t = totals(w, from, TODAY); return `<div class="legend">${SETS[what].map(([n, k, c], i) => key(c, n, t[k], view === "line" || (view === "combo" && i))).join("")}</div>`; };

  const PARTS = [["ontime", "Completed on time", "--ontime"], ["late", "Completed late", "--late"], ["overdue", "Overdue", "--overdue"]];
  function completion(c, big) {
    if (!c.due && !c.pending) return `<p class="none">No follow-ups in this period.</p>`;
    return `<div class="done ${big ? "big" : ""}"><div class="ring"><canvas id="ring" role="img" aria-label="${pct(c.rate)} of the follow-ups that were due are completed"></canvas><p><b>${c.rate === null ? "–" : Math.round(c.rate) + "%"}</b>completed</p></div>
<div><p class="of">${c.completed} of ${c.due} due follow-ups</p><ul class="list">${PARTS.map(([k, t, col]) => `<li>${key(col, t)}<b>${c[k]}</b></li>`).join("")}<li class="apart">${key("--pending", "Pending, not due yet")}<b>${c.pending}</b></li></ul></div></div>`;
  }
  const drawRing = (c) => $("#ring") && ringChart($("#ring"), PARTS.map(([k, name, color]) => ({ name, color, value: c[k] })));
  const followCard = (c) => `<section class="card w4 keep4"><header><h2>Follow-up completion</h2><span class="muted">Last 30 days</span></header>${completion(c)}</section>`;

  function adminOverview() {
    const open = stageCount(D.leads, OPEN), won = stageCount(D.leads, ["CONVERTED"]), from = latest(RANGE[S.unit][1](), FIRST), c = followUps("all", add(TODAY, -29), TODAY);
    const title = S.what === "calls" ? "Call activity" : "Sales conversions";
    const best = D.employees.map((e) => ({ ...e, ...totals(e.id, add(TODAY, -29), TODAY) })).sort((a, b) => b.converted - a.converted || b.qualified - a.qualified || b.calls - a.calls).slice(0, 4);
    return [`<div class="head"><h1>Overview</h1><div class="end"><a class="btn line" href="${go("import")}">${ic("upload")} Import leads</a><button class="btn primary" data-do="add">${ic("plus-lg")} Add lead</button></div></div>
<div class="sums">${sum("", "people", "Employees", D.employees.length, go("employees"))}${sum("", "person-lines-fill", "Total leads", D.leads.length, go("leads"))}${sum("", "activity", "Active leads", open, go("leads", { tab: "open" }))}${sum("lime", "trophy", "Converted leads", won, go("leads", { tab: "converted" }))}${sum("yellow", "calendar-check", "Pending follow-ups", mine().length, go("followups", { tab: "all" }))}${sum("red", "exclamation-triangle", "Overdue follow-ups", late().length, go("followups", { tab: "overdue" }))}</div>
<div class="grid"><section class="card w8 keep8"><header><h2>${title}</h2><span class="muted">${RANGE[S.unit][0]}</span><div class="end">${seg("what", "Chart", [["calls", "Calls"], ["conversions", "Conversions"]], S.what)}${seg("unit", "Group by", UNITS, S.unit)}</div></header>${legend(S.what, "all", from, S.what === "calls" ? "combo" : "grouped")}<div class="box"><canvas id="chart" role="img" aria-label="${title}, ${RANGE[S.unit][0].toLowerCase()}. The figures are in Performance analytics."></canvas></div></section>
${followCard(c)}
<section class="card w6"><header><h2>Lead stages</h2><a class="end" href="${go("analytics", { tab: "statuses" })}">All statuses</a></header><div class="stack-bar">${STAGES.map(([t, codes, col]) => [t, stageCount(D.leads, codes), col]).filter((s) => s[1]).map(([t, n, col]) => `<a href="${go("leads", { stage: t })}" style="--c:var(${col});flex:${n}" aria-label="${t}: ${n} leads" title="${t}: ${n}"></a>`).join("")}</div>
<ul class="list">${STAGES.map(([t, codes, col]) => `<li><a class="key" style="--c:var(${col})" href="${go("leads", { stage: t })}">${t}</a><b>${stageCount(D.leads, codes)}</b></li>`).join("")}</ul></section>
<section class="card w6"><header><h2>Top employees</h2><span class="muted">Last 30 days</span><a class="end" href="${go("analytics", { tab: "employees" })}">Compare all</a></header><table><thead><tr><th>Employee</th><th class="num">Calls</th><th class="num">Qualified</th><th class="num">Converted</th></tr></thead><tbody>${best.map((e) => `<tr><td>${esc(e.name)}</td><td class="num">${e.calls}</td><td class="num">${e.qualified}</td><td class="num">${e.converted}</td></tr>`).join("")}</tbody></table></section></div>`,
    () => { const list = buckets(S.unit, from, TODAY); timeChart($("#chart"), { view: S.what === "calls" ? "combo" : "grouped", list, sets: sets(S.what, "all", list) }); drawRing(c); }];
  }

  const when = (iso) => { const h = +iso.slice(11, 13); return `${short(iso.slice(0, 10))}, ${h % 12 || 12}:${iso.slice(14, 16)} ${h < 12 ? "AM" : "PM"}`; };
  const due = (f) => (f.due < D.now ? `<span class="pill p-red">${ic("exclamation-triangle")} Overdue</span>` : f.due.slice(0, 10) === TODAY ? `<span class="pill p-yellow">${ic("clock")} Today</span>` : `<span class="pill p-yellow">${ic("calendar")} Upcoming</span>`);
  const acts = (f) => `<div class="acts"><button class="btn primary s" data-do="complete" data-i="${D.follow.indexOf(f)}">${ic("check2")} Complete</button><button class="btn line s" data-do="move" data-i="${D.follow.indexOf(f)}">Reschedule</button></div>`;

  function employeeOverview() {
    const my = owned(D.me), t = totals(D.me, add(TODAY, -29), TODAY), today = mine().filter((f) => f.due >= D.now && f.due.slice(0, 10) === TODAY), fresh = my.filter((l) => l.s === "NEW"), todo = [...late(), ...today].sort((a, b) => (a.due < b.due ? -1 : 1));
    return [`<div class="head"><h1>Hello, ${nameOf(D.me).split(" ")[0]}</h1></div>
<div class="sums">${sum("", "person-lines-fill", "My leads", my.length, go("leads"))}${sum("yellow", "calendar-check", "Today's follow-ups", today.length, go("followups", { tab: "today" }))}${sum("red", "exclamation-triangle", "Overdue follow-ups", late().length, go("followups", { tab: "overdue" }))}${sum("", "telephone", "Calls in 30 days", t.calls, go("analytics", { tab: "calls" }))}${sum("", "hand-thumbs-up", "Interested leads", stageCount(my, ["INTERESTED"]), go("leads", { status: "INTERESTED" }))}${sum("lime", "trophy", "Converted leads", stageCount(my, ["CONVERTED"]), go("leads", { tab: "converted" }))}</div>
<div class="grid"><section class="card w8"><header><h2>Follow-ups to do</h2>${todo.length > 6 ? `<a class="end" href="${go("followups", { tab: "all" })}">View all</a>` : ""}</header>${todo.slice(0, 6).map((f) => { const l = D.leads[f.lead]; return `<div class="task"><div><strong>${esc(l.name)}</strong> <a href="tel:${esc(l.phone)}">${esc(l.phone)}</a><div class="muted">${esc(f.note)}</div></div><div>${due(f)}<div class="muted">${when(f.due)}</div></div>${acts(f)}</div>`; }).join("") || `<p class="none">All done. Nothing else is due today.</p>`}</section>
<section class="card w4"><header><h2>New leads to call</h2><a class="end" href="${go("leads", { tab: "new" })}">View all ${fresh.length}</a></header>${fresh.slice(0, 6).map((l) => `<div class="row"><div><strong>${esc(l.name)}</strong><div class="muted">${esc(l.product)}</div></div><button class="btn line s" data-do="log" data-i="${D.leads.indexOf(l)}">Log call</button></div>`).join("") || `<p class="none">No new leads waiting.</p>`}</section></div>`, null];
  }

  // --- Performance analytics -------------------------------------------------
  const TABS = { team: "Team", employees: "Employees", calls: "Call activity", conversions: "Conversions", statuses: "Lead statuses", followups: "Follow-ups" };
  const VIEWS = {
    team: [["line", "Line", "graph-up"], ["columns", "Columns", "bar-chart"], ["table", "Table", "table"]],
    employees: [["bars", "Bars", "bar-chart-steps"], ["table", "Table", "table"]],
    calls: [["combo", "Combined", "bar-chart-line"], ["grouped", "Grouped", "bar-chart"], ["line", "Line", "graph-up"], ["table", "Table", "table"]],
    conversions: [["grouped", "Grouped", "bar-chart"], ["line", "Line", "graph-up"], ["total", "Running total", "graph-up-arrow"], ["table", "Table", "table"]],
    statuses: [["bars", "Bars", "bar-chart-steps"], ["ring", "Stages", "pie-chart"], ["people", "By employee", "people"], ["table", "Table", "table"]],
    followups: [["ring", "Summary", "pie-chart"], ["stacked", "Over time", "bar-chart"], ["people", "By employee", "people"], ["table", "Table", "table"]],
  };
  const METRICS = { calls: ["Calls attempted", "--attempted"], connections: ["Successful connections", "--connected"], qualified: ["Qualified leads", "--qualified"], converted: ["Converted leads", "--converted"], active: ["Active leads now", "--qualified"], overdue: ["Overdue follow-ups now", "--overdue"] };
  const table = (head, rows, foot) => `<div class="scroll" tabindex="0" role="region" aria-label="Table"><table><thead><tr>${head.map((h, i) => `<th class="${i ? "num" : ""}">${h}</th>`).join("")}</tr></thead><tbody>${rows.map((r) => `<tr>${r.map((c, i) => `<td class="${i ? "num" : ""}">${c}</td>`).join("")}</tr>`).join("")}</tbody>${foot ? `<tfoot><tr>${foot.map((c, i) => `<td class="${i ? "num" : ""}">${c}</td>`).join("")}</tr></tfoot>` : ""}</table></div>`;
  const canvas = (text) => `<div class="box"><canvas id="chart" role="img" aria-label="${text}. Choose Table for the exact figures."></canvas></div>`;
  const dash = (v) => (v === null ? "–" : v);

  function analytics() {
    const admin = role === "admin", tabs = admin ? Object.keys(TABS) : ["calls", "conversions", "statuses", "followups"];
    const tab = tabs.includes(query.tab) ? query.tab : tabs[0], w = admin ? S.emp : String(D.me);
    const views = VIEWS[tab].filter(([v]) => v !== "people" || (admin && w === "all")), view = views.some(([v]) => v === S.view[tab]) ? S.view[tab] : views[0][0];
    const from = latest(S.period === "all" ? FIRST : add(TODAY, 1 - S.period), FIRST), list = buckets(S.group, from, TODAY);
    const timed = tab === "team" || tab === "calls" || tab === "conversions" || (tab === "followups" && (view === "stacked" || view === "table"));
    const people = D.employees.map((e) => ({ ...e, ...totals(e.id, from, TODAY), active: stageCount(owned(e.id), OPEN), overdue: D.follow.filter((f) => f.e === e.id && outcome(f) === "overdue").length }));
    const range = `${short(from)} to ${short(TODAY)}`;
    let title = "", side = `<span class="muted">${range}</span>`, body, draw, top = "";

    if (tab === "team") {
      const t = totals("all", from, TODAY), f = followUps("all", from, TODAY);
      top = `<div class="kpis">${[["Calls attempted", t.calls], ["Calls connected", pct(t.calls ? Math.round(t.connections / t.calls * 1000) / 10 : null)], ["Qualified leads", t.qualified], ["Converted leads", t.converted], ["Follow-ups completed", pct(f.rate)]].map(([n, v]) => `<div><b>${v}</b><span class="muted">${n}</span></div>`).join("")}</div>`;
      title = "Share of calls that connected";
      const values = rates("all", list);
      if (view === "table") { title = "Team results"; body = table(["Period", "Calls", "Connected", "Share", "Qualified", "Converted"], list.map((b, i) => { const x = totals("all", b.from, b.to); return [b.title, x.calls, x.connections, pct(values[i]), x.qualified, x.converted]; }), ["Total", t.calls, t.connections, pct(t.calls ? Math.round(t.connections / t.calls * 1000) / 10 : null), t.qualified, t.converted]); }
      else { body = canvas(title); draw = () => timeChart($("#chart"), { view: view === "line" ? "line" : "grouped", list, unit: "%", sets: [{ name: "Connected", color: "--connected", values }] }); }
    } else if (tab === "employees") {
      const [name, color] = METRICS[S.metric];
      if (view === "table") {
        title = "Employee comparison";
        const cols = Object.entries({ calls: "Calls", connections: "Connected", qualified: "Qualified", converted: "Converted", active: "Active leads", overdue: "Overdue" });
        people.sort((a, b) => b[S.sort] - a[S.sort] || (a.name < b.name ? -1 : 1));
        body = `<div class="scroll" tabindex="0" role="region" aria-label="Employee comparison"><table><thead><tr><th>Employee</th>${cols.map(([k, t]) => `<th class="num" ${k === S.sort ? 'aria-sort="descending"' : ""}><button type="button" data-set="sort" data-v="${k}">${t}${k === S.sort ? " " + ic("arrow-down") : ""}</button></th>`).join("")}</tr></thead><tbody>${people.map((p) => `<tr><td>${esc(p.name)}${p.active || p.calls || D.employees.find((e) => e.id === p.id).active ? "" : " (inactive)"}</td>${cols.map(([k]) => `<td class="num ${k === "overdue" && p[k] ? "red-n" : ""}">${p[k]}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`;
      } else {
        title = name;
        people.sort((a, b) => b[S.metric] - a[S.metric] || (a.name < b.name ? -1 : 1));
        if (S.metric === "active" || S.metric === "overdue") side = `<span class="muted">Right now</span>`;
        body = canvas(title + " by employee");
        draw = () => rowChart($("#chart"), { names: people.map((p) => p.name), sets: [{ name, color, values: people.map((p) => p[S.metric]) }], open: S.metric === "active" ? (i) => { location.hash = go("leads", { tab: "open", e: people[i].id }); } : null });
      }
    } else if (tab === "calls" || tab === "conversions") {
      title = tab === "calls" ? "Call activity" : view === "total" ? "Conversions, running total" : "Sales conversions";
      const data = sets(tab, w, list), t = totals(w, from, TODAY);
      if (view === "table") body = table(["Period", ...data.map((s) => s.name), tab === "calls" ? "Share connected" : "Share converted"].slice(0, tab === "calls" ? 4 : 3), list.map((b, i) => [b.title, ...data.map((s) => dash(s.values[i])), ...(tab === "calls" ? [pct(rates(w, [b])[0])] : [])]), ["Total", ...SETS[tab].map(([, k]) => t[k]), ...(tab === "calls" ? [pct(t.calls ? Math.round(t.connections / t.calls * 1000) / 10 : null)] : [])]);
      else { body = legend(tab, w, from, view) + canvas(title); draw = () => timeChart($("#chart"), { view, list, sets: data }); }
    } else if (tab === "statuses") {
      const leads = owned(w), counts = D.statuses.map(([s, t]) => [s, t, stageCount(leads, [s])]);
      title = view === "people" ? "Lead stages by employee" : view === "ring" ? "Leads by stage" : "Leads by status";
      side = `<span class="muted">Right now</span>`;
      const q = w === "all" || !admin ? {} : { e: w };
      if (view === "bars") { const colors = counts.map(([s]) => STAGES.find((g) => g[1].includes(s))[2]); body = canvas(title); draw = () => rowChart($("#chart"), { names: counts.map((c) => c[1]), sets: [{ name: "Leads", colors, values: counts.map((c) => c[2]) }], open: (i) => { location.hash = go("leads", { status: counts[i][0], ...q }); } }); }
      else if (view === "ring") {
        body = `<div class="done big"><div class="ring"><canvas id="ring" role="img" aria-label="Leads by stage"></canvas><p><b>${leads.length}</b>leads</p></div><ul class="list">${STAGES.map(([t, codes, col]) => { const n = stageCount(leads, codes); return `<li><a class="key" style="--c:var(${col})" href="${go("leads", { stage: t, ...q })}">${t}</a><b>${n}</b><span class="muted num" style="width:40px">${Math.round(n / (leads.length || 1) * 100)}%</span></li>`; }).join("")}</ul></div>`;
        draw = () => ringChart($("#ring"), STAGES.map(([name, codes, color]) => ({ name, color, value: stageCount(leads, codes) })));
      } else if (view === "people") {
        body = `<div class="legend">${STAGES.map(([t, , c]) => key(c, t)).join("")}</div>` + canvas(title);
        draw = () => rowChart($("#chart"), { names: D.employees.map((e) => e.name), sets: STAGES.map(([name, codes, color]) => ({ name, color, values: D.employees.map((e) => stageCount(owned(e.id), codes)) })) });
      } else body = table(["Status", "Leads", "Share"], counts.map(([s, t, n]) => [`<a href="${go("leads", { status: s, ...q })}">${t}</a>`, n, `${Math.round(n / (leads.length || 1) * 1000) / 10}%`]), ["Total", leads.length, ""]);
    } else {
      title = "Follow-up completion";
      const c = followUps(w, from, TODAY), bars = [...PARTS];
      const per = list.map((b) => followUps(w, b.from, b.to));
      if (view === "ring") { body = completion(c, true); draw = () => drawRing(c); }
      else if (view === "stacked") { title = "Follow-ups by the date they were due"; body = `<div class="legend">${bars.map(([k, t, col]) => key(col, t, c[k])).join("")}</div>` + canvas(title); draw = () => timeChart($("#chart"), { view: "stacked", list, sets: bars.map(([k, name, color]) => ({ name, color, values: per.map((p) => p[k]) })) }); }
      else if (view === "people") { title = "Follow-ups by employee"; body = `<div class="legend">${bars.map(([k, t, col]) => key(col, t, c[k])).join("")}</div>` + canvas(title); const each = D.employees.map((e) => followUps(e.id, from, TODAY)); draw = () => rowChart($("#chart"), { names: D.employees.map((e) => e.name), sets: bars.map(([k, name, color]) => ({ name, color, values: each.map((p) => p[k]) })) }); }
      else body = table(["Due", "On time", "Late", "Overdue", "Completed"], list.map((b, i) => [b.title, per[i].ontime, per[i].late, per[i].overdue, pct(per[i].rate)]), ["Total", c.ontime, c.late, c.overdue, pct(c.rate)]);
    }

    const controls = [];
    if (tab !== "statuses") controls.push(select("period", "Period", [["30", "Last 30 days"], ["60", "Last 60 days"], ["90", "Last 90 days"], ["all", "All time"]], S.period));
    if (admin && tab !== "team" && tab !== "employees") controls.push(select("emp", "Employee", [["all", "All employees"], ...D.employees.map((e) => [e.id, e.name])], S.emp));
    if (tab === "employees" && view === "bars") controls.push(select("metric", "Compare", Object.entries(METRICS).map(([k, v]) => [k, v[0]]), S.metric));
    if (timed) controls.push(seg("group", "Group by", UNITS, S.group));
    return [`<div class="head"><h1>${admin ? "Performance analytics" : "My performance"}</h1></div><nav class="tabs" aria-label="Sections">${tabs.map((t) => `<a href="${go("analytics", { tab: t })}" ${t === tab ? 'aria-current="page"' : ""}>${TABS[t]}</a>`).join("")}</nav>
<div class="controls">${controls.join("")}</div>${top}<section class="card tall"><header><h2>${title}</h2>${side}<div class="end">${seg("view." + tab, "Show as", views, view)}</div></header>${body}</section>`, draw];
  }

  // --- Leads and follow-ups ----------------------------------------------------
  const ICON = { NEW: ["blue", "stars"], CALL_ATTEMPTED: ["grey", "telephone-x"], CONNECTED: ["blue", "telephone"], INTERESTED: ["blue", "hand-thumbs-up"], FOLLOW_UP: ["yellow", "calendar"], QUALIFIED: ["blue", "patch-check"], CONVERTED: ["lime", "trophy"], NOT_INTERESTED: ["grey", "hand-thumbs-down"], INVALID: ["grey", "slash-circle"], LOST: ["grey", "x-circle"] };
  const pill = (s) => `<span class="pill p-${ICON[s][0]}">${ic(ICON[s][1])} ${label[s]}</span>`;
  const LEAD_TABS = { all: ["All", () => true], unassigned: ["Unassigned", (l) => !l.e && OPEN.includes(l.s)], open: ["Active", (l) => OPEN.includes(l.s)], new: ["New", (l) => l.s === "NEW"], converted: ["Converted", (l) => l.s === "CONVERTED"] };
  function found() {
    const q = (query.q || "").trim().toLowerCase(), stage = STAGES.find((g) => g[0] === query.stage);
    return owned(who()).filter((l) => (!q || [l.name, l.phone, l.company, l.code].join(" ").toLowerCase().includes(q)) && (!query.e || l.e === +query.e) && (!query.status || l.s === query.status) && (!stage || stage[1].includes(l.s)));
  }
  function leadRows() {
    const all = found(), tab = LEAD_TABS[query.tab] ? query.tab : "all", rows = all.filter(LEAD_TABS[tab][1]), size = 12, pages = Math.max(1, Math.ceil(rows.length / size)), p = Math.min(S.page, pages - 1), admin = role === "admin";
    const filtered = ["q", "e", "status", "stage"].some((k) => query[k]);
    return `<nav class="tabs" aria-label="Quick views">${Object.entries(LEAD_TABS).filter(([k]) => admin || k !== "unassigned").map(([k, [t, f]]) => `<a href="${go("leads", { ...query, tab: k })}" ${k === tab ? 'aria-current="page"' : ""}>${t} <span>${all.filter(f).length}</span></a>`).join("")}</nav>
${rows.length ? `<table class="cards"><thead><tr><th>Lead</th><th>Contact</th><th>Status</th>${admin ? "<th>Owner</th>" : "<th>Interest</th>"}<th><span class="sr">Actions</span></th></tr></thead><tbody>${rows.slice(p * size, p * size + size).map((l) => `<tr><td><strong>${esc(l.name)}</strong><div class="muted">${esc(l.code)}${l.company ? ", " + esc(l.company) : ""}</div></td><td data-l="Contact"><a href="tel:${esc(l.phone)}">${esc(l.phone)}</a></td><td data-l="Status">${pill(l.s)}</td><td data-l="${admin ? "Owner" : "Interest"}">${esc(admin ? nameOf(l.e) : l.product || "–")}</td><td><div class="acts"><button class="btn line s" data-do="log" data-i="${D.leads.indexOf(l)}">Log call</button></div></td></tr>`).join("")}</tbody></table>
<div class="pager"><span class="muted">${p * size + 1}–${Math.min(rows.length, p * size + size)} of ${rows.length}</span><div class="acts"><button class="btn line s" data-do="page" data-i="${p - 1}" ${p ? "" : "disabled hidden"}>Previous</button><button class="btn line s" data-do="page" data-i="${p + 1}" ${p < pages - 1 ? "" : "disabled hidden"}>Next</button></div></div>` : `<p class="none">No leads match.${filtered ? ` <a href="${go("leads")}">Clear filters</a>` : ""}</p>`}`;
  }
  function leads() {
    const admin = role === "admin";
    return [`<div class="head"><h1>${admin ? "Lead management" : "My leads"}</h1>${admin ? `<div class="end"><a class="btn line" href="${go("import")}">${ic("upload")} Import leads</a><button class="btn primary" data-do="add">${ic("plus-lg")} Add lead</button></div>` : ""}</div>
<div class="filters"><label class="field grow">Search leads<span class="input find">${ic("search")}<input type="search" id="find" value="${esc(query.q)}" placeholder="Name, phone, company or lead ID"></span></label>${select("q.status", "Status", [["", "All statuses"], ...D.statuses], query.status || "")}${admin ? select("q.e", "Employee", [["", "All employees"], ...D.employees.map((e) => [e.id, e.name])], query.e || "") : ""}${query.stage ? `<a class="btn line" href="${go("leads", { ...query, stage: "" })}">Stage: ${esc(query.stage)} ${ic("x-lg")}<span class="sr">Remove</span></a>` : ""}</div>
<section class="card flush" id="results">${leadRows()}</section>`, null];
  }
  const DUE_TABS = { overdue: ["Overdue", (f) => f.due < D.now], today: ["Today", (f) => f.due >= D.now && f.due.slice(0, 10) === TODAY], upcoming: ["Upcoming", (f) => f.due.slice(0, 10) > TODAY], all: ["All pending", () => true] };
  function followList() {
    const tab = DUE_TABS[query.tab] ? query.tab : "overdue", rows = mine().filter(DUE_TABS[tab][1]).sort((a, b) => (a.due < b.due ? -1 : 1)), admin = role === "admin", size = 12, p = Math.min(S.page, Math.max(0, Math.ceil(rows.length / size) - 1));
    return [`<div class="head"><h1>${admin ? "Follow-ups" : "My follow-ups"}</h1></div><section class="card flush"><nav class="tabs" aria-label="Follow-ups">${Object.entries(DUE_TABS).map(([k, [t, f]]) => `<a href="${go("followups", { tab: k })}" ${k === tab ? 'aria-current="page"' : ""}>${t} <span>${mine().filter(f).length}</span></a>`).join("")}</nav>
${rows.length ? `<table class="cards"><thead><tr><th>Customer</th><th>Due</th>${admin ? "<th>Employee</th>" : ""}<th><span class="sr">Actions</span></th></tr></thead><tbody>${rows.slice(p * size, p * size + size).map((f) => `<tr><td><strong>${esc(D.leads[f.lead].name)}</strong> <a href="tel:${esc(D.leads[f.lead].phone)}">${esc(D.leads[f.lead].phone)}</a><div class="muted">${esc(f.note)}</div></td><td data-l="Due"><div>${due(f)}<div class="muted">${when(f.due)}</div></div></td>${admin ? `<td data-l="Employee">${esc(nameOf(f.e))}</td>` : ""}<td>${acts(f)}</td></tr>`).join("")}</tbody></table>
<div class="pager"><span class="muted">${p * size + 1}–${Math.min(rows.length, p * size + size)} of ${rows.length}</span><div class="acts"><button class="btn line s" data-do="page" data-i="${p - 1}" ${p ? "" : "disabled hidden"}>Previous</button><button class="btn line s" data-do="page" data-i="${p + 1}" ${(p + 1) * size < rows.length ? "" : "disabled hidden"}>Next</button></div></div>` : `<p class="none">Nothing here. You are up to date.</p>`}</section>`, null];
  }
  function notShown() {
    const name = NAV[role].flatMap((g) => g[1]).find((x) => x[0] === page)?.[1] || "Change password";
    return [`<div class="head"><h1>${name}</h1></div><section class="card notice"><p>${ic("info-circle")}</p><h2>Not part of this preview</h2><p>This page keeps everything it does today and gets the same design once you approve it.</p><p style="margin-top:14px"><a class="btn line" href="${go("overview")}">Back to overview</a></p></section>`, null];
  }
  const signin = () => `<div class="signin"><main class="form"><form data-form="signin" novalidate><img src="logo.png" alt="AI A to Z, Basics to Brilliance"><div><h1>Sign in</h1><span class="muted">Design preview: leave both fields empty</span></div><label class="field">Email or employee ID<input class="input" id="u" autocomplete="off"></label><label class="field">Password<input class="input" id="pw" type="password" autocomplete="off"></label><button class="btn primary">Sign in</button><span class="muted">Forgot your password? Ask an administrator to reset it.</span></form></main>
<div class="art"><svg viewBox="0 0 700 900" preserveAspectRatio="xMidYMid slice" aria-hidden="true"><g stroke-linecap="round" stroke-width="84"><path stroke="#0a9dd5" d="M152 990V690"/><path stroke="#ffd728" d="M284 990V580"/><path stroke="#f31e1f" d="M416 990V460"/><path stroke="#aee048" d="M548 990V320"/></g></svg></div></div>`;

  // --- Drawing -----------------------------------------------------------------
  const SCREENS = { overview: () => (role === "admin" ? adminOverview() : employeeOverview()), analytics, leads, followups: followList };
  /** keep: stay at the same place on the page and on the same control, after a change on the same screen. */
  function show(keep) {
    const [path, search] = location.hash.slice(2).split("?"), parts = path.split("/"), scroller = $(".main"), y = keep && scroller ? [scroller.scrollTop, window.scrollY] : [0, 0];
    const a = document.activeElement, at = keep && a ? (a.id ? `#${CSS.escape(a.id)}` : a.dataset.set ? `[data-set="${a.dataset.set}"][data-v="${a.dataset.v}"]` : "") : "";
    clearCharts();
    document.body.classList.remove("open");
    if (parts[0] === "signin") { $("#app").innerHTML = signin(); return; }
    role = parts[0] === "employee" ? "employee" : "admin";
    page = parts[1] || "overview";
    query = Object.fromEntries([...new URLSearchParams(search || "")].filter(([, v]) => v));
    const menu = $(".side nav")?.scrollTop || 0, [html, draw] = (SCREENS[page] || notShown)();
    $("#app").innerHTML = frame(html);
    if (keep) $(".inner").style.animation = "none";
    draw?.();
    document.querySelectorAll(".tabs").forEach((t) => { const on = $("[aria-current]", t); if (on) t.scrollLeft = on.offsetLeft - t.offsetLeft - 60; }); // the chosen tab is always in view
    $(".side nav").scrollTop = menu;
    $(".main").scrollTop = y[0];
    window.scrollTo(0, y[1]);
    if (at) $(at)?.focus({ preventScroll: true });
    else if (show.once) $(".main").focus({ preventScroll: true });
    show.once = true;
  }
  let last = "";
  addEventListener("hashchange", () => { const now = location.hash.split("?")[0], same = now === last; last = now; S.page = 0; show(same); });

  function say(text) {
    $(".toast")?.remove();
    const n = document.createElement("div");
    n.className = "toast";
    n.innerHTML = ic("check-circle-fill");
    n.append(text);
    document.body.append(n);
    $("#status").textContent = text;
    setTimeout(() => n.remove(), 3500);
  }

  // --- Side panel ----------------------------------------------------------------
  const dialog = $("dialog");
  let save;
  function panel(title, html, button, onSave) {
    $("#panel-title").textContent = title;
    $("form", dialog).innerHTML = html + `<button class="btn primary">${button}</button>`;
    save = onSave;
    dialog.showModal();
    $("form input, form select, form textarea", dialog).focus();
  }
  function close() {
    if (MOTION === false) { dialog.close(); return; }
    dialog.classList.add("out");
    setTimeout(() => { dialog.classList.remove("out"); dialog.close(); }, 150);
  }
  dialog.addEventListener("click", (e) => { if (e.target === dialog) close(); });
  dialog.addEventListener("cancel", (e) => { e.preventDefault(); close(); });
  const need = (id, text) => { const f = $("#" + id), bad = !f.value.trim(); f.toggleAttribute("aria-invalid", bad); f.parentNode.querySelector(".error")?.remove(); if (bad) { f.setAttribute("aria-invalid", "true"); f.insertAdjacentHTML("afterend", `<span class="error" id="${id}-e">${text}</span>`); f.setAttribute("aria-describedby", id + "-e"); f.focus(); } return !bad; };
  const count = (employee, values) => ["all", String(employee)].forEach((w) => { if (w !== "all" && !employee) return; const row = ((D.daily[w] ??= {})[TODAY] ??= [0, 0, 0, 0]); values.forEach((v, i) => { row[i] += v; }); });

  const DO = {
    menu() { const on = document.body.classList.toggle("open"); $(".menu").setAttribute("aria-expanded", on); if (on) $(".side a[aria-current], .side nav a").focus(); else $(".menu").focus(); },
    account(b) { const on = $(".drop").classList.toggle("on"); b.setAttribute("aria-expanded", on); },
    close,
    page(b) { S.page = +b.dataset.i; show(true); $(".main").scrollTop = 0; window.scrollTo(0, 0); },
    complete(b) { const f = D.follow[b.dataset.i]; f.done = TODAY; show(true); $(".main").focus({ preventScroll: true }); say(`Follow-up with ${D.leads[f.lead].name} completed`); },
    move(b) {
      const f = D.follow[b.dataset.i];
      panel("Reschedule follow-up", `<p>${esc(D.leads[f.lead].name)}<br><span class="muted">Currently ${when(f.due)}</span></p><label class="field">Follow up on<input class="input" id="m-due" type="datetime-local" min="${D.now}"></label>`, "Reschedule", () => {
        if (!need("m-due", "Choose a date and time.")) return false;
        f.due = $("#m-due").value;
        return `Moved to ${when(f.due)}`;
      });
    },
    log(b) {
      const l = D.leads[b.dataset.i];
      panel("Log call", `<p>${esc(l.name)}<br><a href="tel:${esc(l.phone)}">${esc(l.phone)}</a></p><label class="field">Outcome<select id="l-out"><option>Connected</option><option>No answer</option></select></label><label class="field">Conversation remarks<textarea class="input" id="l-note"></textarea></label><label class="field">Lead status<select id="l-s">${D.statuses.map(([s, t]) => `<option value="${s}" ${s === (l.s === "NEW" ? "CONNECTED" : l.s) ? "selected" : ""}>${t}</option>`).join("")}</select></label>`, "Save call", () => {
        if (!need("l-note", "Write what was said or what happened.")) return false;
        const s = $("#l-s").value;
        count(l.e, [1, +($("#l-out").value === "Connected"), +(s === "QUALIFIED" && l.s !== s), +(s === "CONVERTED" && l.s !== s)]);
        l.s = s;
        return `Call with ${l.name} saved`;
      });
    },
    add() {
      panel("Add lead", `<label class="field">Customer name<input class="input" id="a-n" autocomplete="off"></label><label class="field">Phone number<input class="input" id="a-p" type="tel" autocomplete="off"></label><label class="field">Assign to<select id="a-e"><option value="">Leave unassigned</option>${D.employees.filter((e) => e.active).map((e) => `<option value="${e.id}">${esc(e.name)}</option>`).join("")}</select></label>`, "Add lead", () => {
        if (!need("a-n", "Enter the customer's name.") || !need("a-p", "Enter a phone number.")) return false;
        D.leads.push({ name: $("#a-n").value.trim(), phone: $("#a-p").value.trim(), code: `LD-${String(D.leads.length + 1).padStart(6, "0")}`, company: "", product: "", s: "NEW", p: "Medium", e: +$("#a-e").value || null });
        return "Lead added to the preview";
      });
    },
  };
  document.addEventListener("submit", (e) => {
    e.preventDefault();
    if (e.target.dataset.form === "signin") { location.hash = "#/admin/overview"; return; }
    const text = save();
    if (text === false) return;
    close();
    show(true);
    say(text);
  });
  document.addEventListener("click", (e) => {
    const b = e.target.closest("[data-do],[data-set]");
    if (!e.target.closest(".account") && $(".drop.on")) { $(".drop").classList.remove("on"); $(".account button").setAttribute("aria-expanded", "false"); }
    if (!b) return;
    if (b.dataset.do) DO[b.dataset.do](b);
    else { const k = b.dataset.set; if (k.startsWith("view.")) S.view[k.slice(5)] = b.dataset.v; else S[k] = b.dataset.v; show(true); }
  });
  document.addEventListener("change", (e) => {
    const k = e.target.dataset.pick;
    if (!k) return;
    if (k.startsWith("q.")) location.hash = go("leads", Object.fromEntries(Object.entries({ ...query, [k.slice(2)]: e.target.value }).filter(([, v]) => v)));
    else { S[k] = e.target.value; show(true); }
  });
  document.addEventListener("input", (e) => { if (e.target.id === "find") { query.q = e.target.value; S.page = 0; $("#results").innerHTML = leadRows(); } });
  document.addEventListener("keydown", (e) => { if (e.key !== "Escape") return; if (document.body.classList.contains("open")) DO.menu(); else if ($(".drop.on")) { DO.account($(".account button")); $(".account button").focus(); } });

  document.fonts.load("400 12px Inter").finally(() => { last = location.hash.split("?")[0]; show(); });
}
