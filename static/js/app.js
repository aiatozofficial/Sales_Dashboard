(() => {
  // From 992px only the content scrolls, not the page. So the browser needs help with two things: scrolling with the
  // keyboard before anything has the focus, and returning to the same place with Back, Reload or a changed period.
  const content = document.getElementById("main");
  const scrolls = () => content && content.scrollHeight > content.clientHeight + 1 && getComputedStyle(content).overflowY === "auto";
  document.addEventListener("keydown", (event) => {
    if (document.activeElement !== document.body || event.ctrlKey || event.altKey || event.metaKey || !scrolls()) return;
    const page = content.clientHeight * 0.9;
    const step = { PageDown: page, PageUp: -page, " ": event.shiftKey ? -page : page, ArrowDown: 60, ArrowUp: -60, Home: -content.scrollHeight, End: content.scrollHeight }[event.key];
    if (!step) return;
    event.preventDefault();
    content.scrollBy({ top: step });
  });
  const place = { key: "place", path: location.pathname };
  window.addEventListener("pagehide", () => {
    if (content) sessionStorage.setItem(place.key, JSON.stringify({ url: location.href, path: place.path, y: content.scrollTop || window.scrollY, stay: Boolean(place.stay) }));
  });
  if (content) {
    const last = JSON.parse(sessionStorage.getItem(place.key) || "null");
    const places = JSON.parse(sessionStorage.getItem("places") || "{}");
    if (last) places[last.url] = last.y;
    const back = performance.getEntriesByType("navigation")[0]?.type !== "navigate";
    const y = last?.stay && last.path === location.pathname ? last.y : back ? places[location.href] : 0;
    // After the charts and fonts have taken their space
    if (y) requestAnimationFrame(() => { if (scrolls()) content.scrollTop = y; else window.scrollTo(0, y); });
    sessionStorage.setItem("places", JSON.stringify(Object.fromEntries(Object.entries(places).slice(-30))));
  }
  // Nothing of a person's work stays in the browser once they are signed out
  if (document.querySelector(".signin")) { sessionStorage.clear(); localStorage.clear(); }
  // Parts of a whole: as wide as their share
  document.querySelectorAll("[data-grow]").forEach((part) => { part.style.flexGrow = part.dataset.grow; });

  // Ask before anything that is hard to undo. "{n} leads" and {employee} in the question are filled in from the form.
  const dialog = document.getElementById("confirm");
  let approved = null;
  document.addEventListener("submit", (event) => {
    const { target: form, submitter } = event;
    const message = submitter?.dataset.confirm || form.dataset.confirm;
    if (message && approved !== form) {
      event.preventDefault();
      const amount = form.querySelector("[data-selected]")?.textContent ?? "";
      dialog.querySelector("#confirm-text").textContent = message
        .replace("{n} leads", () => `${amount} ${amount === "1" ? "lead" : "leads"}`)
        .replace("{employee}", () => form.elements.employee?.selectedOptions[0]?.text ?? "");
      dialog.querySelector("#confirm-ok").textContent = (submitter?.textContent || "Continue").trim();
      dialog.querySelector("#confirm-ok").className = `btn ${submitter?.classList.contains("btn-outline-danger") ? "btn-danger" : "btn-primary"}`;
      dialog.returnValue = "";
      dialog.onclose = () => {
        if (dialog.returnValue !== "ok") return;
        approved = form;
        form.requestSubmit(submitter);
        approved = null;
      };
      dialog.showModal();
      return;
    }
    // Block double submission of slow or repeated posts.
    if (event.target.method === "post") {
      if (event.target.dataset.sent) event.preventDefault();
      event.target.dataset.sent = "1";
      submitter?.classList.add("busy");
      document.getElementById("loading")?.classList.add("htmx-request");
    }
  });
  window.addEventListener("pageshow", () => {
    document.querySelectorAll("form[data-sent]").forEach((form) => delete form.dataset.sent);
    document.querySelectorAll(".btn.busy").forEach((button) => button.classList.remove("busy"));
    document.getElementById("loading")?.classList.remove("htmx-request");
  });

  // Search boxes already update the list while typing. Their "change" event only comes when they
  // lose focus, for example on ticking a row, and reloading the list then would clear the selection.
  document.addEventListener("change", (event) => {
    if (event.target.matches("input[type=search]")) event.stopPropagation();
  }, true);

  // Period filter: show the date fields only for a custom range.
  function syncPeriod(form) {
    const select = form.querySelector("[name=period]");
    if (!select) return;
    form.querySelectorAll("[data-custom-date]").forEach((box) => {
      box.hidden = select.value !== "custom";
      box.querySelector("input").disabled = box.hidden;
    });
  }
  document.querySelectorAll("form").forEach(syncPeriod);
  document.addEventListener("change", (event) => {
    const form = event.target.form;
    if (!form) return;
    if (event.target.name === "period") syncPeriod(form);
    if (form.matches("[data-auto-submit]") && !event.target.closest("[data-wait]") && !(event.target.name === "period" && event.target.value === "custom")) {
      const isDate = ["start", "end"].includes(event.target.name);
      if (!isDate || (form.elements.start.value && form.elements.end.value)) {
        place.stay = true;
        document.getElementById("loading")?.classList.add("htmx-request");
        form.requestSubmit();
      }
    }
  });

  // Bulk selection in the lead list. Delegated, because HTMX replaces the table.
  function syncBulk(form) {
    const boxes = [...form.querySelectorAll("[name=leads]")];
    const ticked = boxes.filter((box) => box.checked).length;
    const all = form.querySelector("[data-select-all]");
    all.checked = ticked > 0 && ticked === boxes.length;
    all.indeterminate = ticked > 0 && ticked < boxes.length;
    form.querySelector(".bulk").hidden = ticked === 0;
    const matching = form.querySelector("[data-all-matching]");
    if (matching) {
      matching.hidden = !all.checked;
      if (!all.checked) matching.querySelector("input").checked = false;
    }
    const everything = matching?.querySelector("input").checked;
    form.querySelector("[data-selected]").textContent = everything ? matching.dataset.total : ticked;
  }
  document.addEventListener("change", (event) => {
    const form = event.target.closest("[data-bulk]");
    if (!form) return;
    if (event.target.matches("[data-select-all]")) {
      form.querySelectorAll("[name=leads]").forEach((box) => { box.checked = event.target.checked; });
    }
    syncBulk(form);
  });

  // Tick or clear a whole list of checkboxes.
  document.addEventListener("click", (event) => {
    const button = event.target.closest("[data-check]");
    if (!button) return;
    document.querySelectorAll(`${button.dataset.target} input[type=checkbox]`).forEach((box) => { box.checked = button.dataset.check === "all"; });
  });

  // "More filters": open when one of them is in use, and say how many are.
  document.querySelectorAll(".more-filters").forEach((box) => {
    const badge = document.querySelector(`[data-bs-target="#${box.id}"] .count`);
    const used = () => [...box.querySelectorAll("select, input")].filter((field) => field.value).length;
    const sync = () => { badge.textContent = used(); badge.hidden = !used(); };
    box.addEventListener("change", sync);
    sync();
    if (used()) box.classList.add("show");
  });

  // Side panels and dialogs of the lead page. They open from links such as #log, also when arriving from another page.
  const panels = { "#log": "log-panel", "#complete": "log-panel", "#follow-up": "follow-up-panel", "#assign": "assign-panel", "#close": "close-panel" };
  function openPanel(hash, opener) {
    const node = document.getElementById(panels[hash]);
    if (!node) return false;
    if (hash === "#complete") {
      const box = node.querySelector("[name=complete_follow_up]");
      if (box) box.checked = true;
    }
    const kind = node.classList.contains("modal") ? bootstrap.Modal : bootstrap.Offcanvas;
    if (opener) node.addEventListener(kind === bootstrap.Modal ? "hidden.bs.modal" : "hidden.bs.offcanvas", () => opener.focus(), { once: true });
    kind.getOrCreateInstance(node).show();
    return true;
  }
  document.addEventListener("click", (event) => {
    const link = event.target.closest("a[href^='#']");
    if (link && openPanel(link.getAttribute("href"), link)) event.preventDefault();
  });
  const invalid = document.querySelector("[data-has-errors]");
  if (invalid) openPanel(invalid.dataset.hasErrors);
  else if (document.querySelector("form .is-invalid")) document.querySelector("form .is-invalid").focus();
  // Forget the hash, or saving and reloading would open the panel again.
  else if (openPanel(location.hash)) history.replaceState(null, "", location.pathname + location.search);

  // Timeline: show everything, or only conversations, follow-ups or ownership.
  document.addEventListener("click", (event) => {
    const button = event.target.closest("[data-timeline]");
    if (!button) return;
    document.querySelectorAll("[data-timeline]").forEach((item) => {
      item.classList.toggle("active", item === button);
      item.setAttribute("aria-pressed", item === button);
    });
    const events = [...document.querySelectorAll(".timeline > li")];
    events.forEach((item) => { item.hidden = !["all", item.dataset.group].includes(button.dataset.timeline); });
    document.querySelector("[data-timeline-empty]").hidden = events.some((item) => !item.hidden);
  });

  // Report centre: find a report by name, and keep the chosen filters when changing to another report.
  // Copy the text of a field, such as a password setup link
  document.addEventListener("click", async (event) => {
    const button = event.target.closest("[data-copy]");
    if (!button) return;
    const field = document.getElementById(button.dataset.copy), label = button.querySelector("span");
    const name = button.dataset.name ??= label.textContent;
    field.select();
    let copied = true;
    try { await navigator.clipboard.writeText(field.value); } catch { copied = document.execCommand("copy"); } // the clipboard needs HTTPS
    label.textContent = copied ? "Copied" : "Press Ctrl+C";
    document.getElementById("announce").textContent = label.textContent;
    setTimeout(() => { label.textContent = name; }, 2500);
  });

  document.getElementById("find-report")?.addEventListener("input", (event) => {
    const text = event.target.value.trim().toLowerCase();
    document.querySelectorAll(".picker details").forEach((group) => {
      const links = [...group.querySelectorAll("a")];
      links.forEach((link) => { link.hidden = !link.textContent.toLowerCase().includes(text); });
      group.hidden = links.every((link) => link.hidden);
      group.open = !group.hidden && (Boolean(text) || Boolean(group.querySelector(".active")));
    });
  });
  document.addEventListener("click", (event) => {
    const link = event.target.closest("a[data-keep-query]");
    if (link && location.search) link.search = location.search;
  });

  // Tabs scroll sideways on phones: the chosen one is always in view.
  const syncTabs = () => document.querySelectorAll(".tabs").forEach((tabs) => {
    const on = tabs.querySelector(".active");
    if (on) tabs.scrollLeft = on.offsetLeft - tabs.offsetLeft - 60;
  });
  syncTabs();
  document.addEventListener("htmx:afterSettle", syncTabs);

  // Toast helper & auto-dismiss for success/info messages
  function showToast(text, tone = "success") {
    const stack = document.getElementById("live-toasts");
    if (!stack) return;
    const item = document.createElement("div");
    item.className = `alert alert-${tone} alert-dismissible fade show shadow-toast`;
    item.setAttribute("role", "status");
    const span = document.createElement("span");
    span.textContent = text;
    const close = document.createElement("button");
    close.type = "button";
    close.className = "btn-close";
    close.setAttribute("data-bs-dismiss", "alert");
    close.setAttribute("aria-label", "Close");
    item.append(span, close);
    stack.append(item);
    setTimeout(() => { bootstrap.Alert.getOrCreateInstance(item).close(); }, 3500);
  }
  document.querySelectorAll("[data-auto-dismiss]").forEach((el) => {
    const delay = Number(el.dataset.autoDismiss) || 5000;
    setTimeout(() => { bootstrap.Alert.getOrCreateInstance(el).close(); }, delay);
  });

  // 1-click copy for phone numbers & inline snippets
  document.addEventListener("click", async (event) => {
    const button = event.target.closest("[data-copy-text]");
    if (!button) return;
    const value = button.dataset.copyText || "";
    let copied = true;
    try {
      await navigator.clipboard.writeText(value);
    } catch {
      const temp = document.createElement("textarea");
      temp.value = value;
      temp.setAttribute("readonly", "");
      temp.className = "visually-hidden";
      document.body.append(temp);
      temp.select();
      copied = document.execCommand("copy");
      temp.remove();
    }
    const icon = button.querySelector("i");
    if (icon) {
      const original = icon.className;
      icon.className = "bi bi-check2";
      setTimeout(() => { icon.className = original; }, 1600);
    }
    const msg = copied ? `Copied ${value}` : "Press Ctrl+C to copy";
    const announce = document.getElementById("announce");
    if (announce) announce.textContent = msg;
    showToast(msg, copied ? "success" : "info");
  });

  // Password visibility toggle on login
  document.addEventListener("click", (event) => {
    const button = event.target.closest("[data-toggle-password]");
    if (!button) return;
    const input = document.getElementById(button.dataset.togglePassword);
    if (!input) return;
    const showing = input.type === "text";
    input.type = showing ? "password" : "text";
    button.setAttribute("aria-pressed", String(!showing));
    button.setAttribute("aria-label", showing ? "Show password" : "Hide password");
    const icon = button.querySelector("i");
    if (icon) icon.className = showing ? "bi bi-eye" : "bi bi-eye-slash";
  });

  // First password of an account: temporary, or chosen by its owner with a link
  document.querySelectorAll("[data-first-password]").forEach((box) => {
    const fields = [...box.querySelectorAll("input.form-control")];
    const submit = box.closest("form").querySelector("[data-link-text]"), text = submit?.textContent;
    const sync = () => {
      const temporary = box.querySelector("[type=radio]:checked")?.value === "temporary";
      box.querySelector("[data-temporary]").hidden = !temporary;
      if (submit) submit.textContent = temporary ? text : submit.dataset.linkText;
    };
    box.addEventListener("change", sync);
    sync();
    box.querySelector("[data-generate-password]").addEventListener("click", () => {
      // Easy to read aloud: no letters and digits that look alike
      const letters = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789", made = [];
      while (made.length < 12) {
        const [n] = crypto.getRandomValues(new Uint8Array(1));
        if (n < 256 - (256 % letters.length)) made.push(letters[n % letters.length]);
      }
      const password = [0, 4, 8].map((i) => made.slice(i, i + 4).join("")).join("-");
      fields.forEach((field) => {
        field.value = password;
        field.classList.remove("is-invalid");
        const toggle = box.querySelector(`[data-toggle-password="${field.id}"]`);
        if (field.type === "password") toggle.click();
      });
      document.getElementById("announce").textContent = "A password has been filled in.";
    });
  });

  // Global Quick Lead Search in topbar
  const qsRoot = document.querySelector("[data-quick-search]");
  if (qsRoot) {
    const input = qsRoot.querySelector("input[type=search]");
    const dropdown = document.getElementById("quick-search-results");
    const closeQS = () => { if (dropdown) dropdown.hidden = true; };
    document.addEventListener("htmx:afterSwap", (event) => {
      if (event.detail.target === dropdown) dropdown.hidden = !input.value.trim();
    });
    input?.addEventListener("focus", () => {
      if (input.value.trim().length >= 2 && dropdown.innerHTML.trim()) dropdown.hidden = false;
    });
    document.addEventListener("click", (event) => {
      if (!qsRoot.contains(event.target)) closeQS();
    });
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape") { closeQS(); if (document.activeElement === input) input.blur(); }
      const tag = document.activeElement?.tagName;
      const editing = ["INPUT", "TEXTAREA", "SELECT"].includes(tag) || document.activeElement?.isContentEditable;
      if (!editing && ((event.key === "/" && !event.ctrlKey && !event.metaKey) || ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k"))) {
        event.preventDefault();
        input?.focus();
        input?.select();
      }
    });
  }

  // Quick follow-up completion modal
  const qcModalEl = document.getElementById("quick-complete-modal");
  const qcOutcomesSrc = document.getElementById("quick-outcomes-by-type");
  if (qcModalEl && qcOutcomesSrc) {
    const allowed = JSON.parse(qcOutcomesSrc.textContent);
    const qcType = qcModalEl.querySelector("[name=activity_type]");
    const qcOutcome = qcModalEl.querySelector("[name=outcome]");
    const qcOptions = qcOutcome ? [...qcOutcome.options] : [];
    const syncQC = () => {
      if (!qcType || !qcOutcome) return;
      const current = qcOutcome.value;
      qcOutcome.replaceChildren(...qcOptions.filter((opt) => (allowed[qcType.value] || []).includes(opt.value)));
      if ((allowed[qcType.value] || []).includes(current)) qcOutcome.value = current;
      else qcOutcome.selectedIndex = 0;
    };
    qcType?.addEventListener("change", syncQC);
    document.addEventListener("click", (event) => {
      const trigger = event.target.closest("[data-quick-complete]");
      if (!trigger) return;
      qcModalEl.querySelector("[data-qc-id]").value = trigger.dataset.followUpId || "";
      qcModalEl.querySelector("[data-qc-lead]").textContent = trigger.dataset.leadName || "";
      const statusField = qcModalEl.querySelector("[name=new_status]");
      if (statusField && trigger.dataset.leadStatus) statusField.value = trigger.dataset.leadStatus;
      const remarks = qcModalEl.querySelector("[name=remarks]");
      if (remarks) remarks.value = "";
      const nextDue = qcModalEl.querySelector("[name=next_follow_up_at]");
      if (nextDue) nextDue.value = "";
      syncQC();
      bootstrap.Modal.getOrCreateInstance(qcModalEl).show();
    });
  }

  // Drag & drop upload dropzone
  document.querySelectorAll("[data-dropzone]").forEach((zone) => {
    const fileInput = zone.querySelector("input[type=file]");
    const title = zone.querySelector("[data-dropzone-title]");
    const sub = zone.querySelector("[data-dropzone-sub]");
    const showFile = () => {
      const f = fileInput?.files?.[0];
      if (!f) return;
      if (title) title.textContent = f.name;
      if (sub) sub.textContent = `${(f.size / 1024).toFixed(1)} KB — ready to upload`;
    };
    fileInput?.addEventListener("change", showFile);
    ["dragenter", "dragover"].forEach((ev) => zone.addEventListener(ev, (e) => { e.preventDefault(); zone.classList.add("is-dragover"); }));
    ["dragleave", "drop"].forEach((ev) => zone.addEventListener(ev, () => zone.classList.remove("is-dragover")));
    zone.addEventListener("drop", (e) => {
      e.preventDefault();
      if (fileInput && e.dataTransfer?.files?.length) {
        fileInput.files = e.dataTransfer.files;
        showFile();
      }
    });
  });

  // Live filter for long checkbox lists (e.g. distribution employee selection)
  document.addEventListener("input", (event) => {
    const input = event.target.closest("[data-filter-list]");
    if (!input) return;
    const container = document.querySelector(input.dataset.filterList);
    if (!container) return;
    const q = input.value.trim().toLowerCase();
    container.querySelectorAll("[data-filter-item]").forEach((item) => {
      item.classList.toggle("d-none", Boolean(q) && !item.textContent.toLowerCase().includes(q));
    });
  });

  // Admin pages: what the team records appears by itself. Parts marked data-live are read again when something changed.
  const updates = document.querySelector("[data-updates]");
  if (updates) {
    let shown = updates.dataset.position, timer = null, checking = false;
    const setCount = (count) => updates.querySelectorAll("[data-updates-count]").forEach((node) => {
      node.textContent = count;
      if (node.classList.contains("count")) node.hidden = !count;
    });
    // Not while somebody is typing, choosing or ticking something there: then it waits for the next round
    const inUse = (part) => document.querySelector(".modal.show, .offcanvas.show, dialog[open]") || part.matches("[aria-busy=true]")
      || part.querySelector("[name=leads]:checked") || (part.contains(document.activeElement) && document.activeElement.matches("input, select, textarea"));
    async function refresh(part) {
      const before = new Set([...part.querySelectorAll("[data-update]")].map((item) => item.dataset.update));
      const active = part.contains(document.activeElement) ? document.activeElement : null;
      const chart = active?.closest("[data-chart]"), place = chart && [...part.querySelectorAll("[data-chart]")].indexOf(chart);
      const whole = part.dataset.live === "whole", y = content.scrollTop, pageY = window.scrollY;
      await htmx.ajax("GET", location.pathname + location.search, { target: `#${part.id}`, swap: whole ? "outerHTML" : "innerHTML", ...(whole ? { select: `#${part.id}` } : {}) });
      content.scrollTop = y; // the parts were away for a moment, and the browser moved the page
      if (window.scrollY !== pageY) window.scrollTo(0, pageY);
      const now = document.getElementById(part.id);
      now.querySelectorAll("[data-update]").forEach((item) => item.classList.toggle("fresh", !before.has(item.dataset.update)));
      if (active?.dataset.choose) now.querySelectorAll("[data-chart]")[place]?.querySelector(`[data-choose=${active.dataset.choose}][data-value="${active.dataset.value}"]`)?.focus({ preventScroll: true });
    }
    async function check() {
      clearTimeout(timer);
      if (document.hidden || checking) return; // goes on when the page is looked at again
      checking = true;
      try {
        const response = await fetch(updates.dataset.updates, { headers: { Accept: "application/json" } });
        if (response.redirected || response.status === 403) return; // signed out
        if (response.ok) {
          const { position, unseen } = await response.json();
          if (!updates.querySelector(".dropdown-menu.show")) setCount(unseen);
          const parts = [...document.querySelectorAll("[data-live]")];
          if (position !== shown && !parts.some(inUse)) {
            for (const part of parts) await refresh(part);
            shown = position;
          }
        }
      } catch { /* no connection: try again later */ } finally { checking = false; }
      timer = setTimeout(check, 10000);
    }
    timer = setTimeout(check, 10000);
    document.addEventListener("visibilitychange", () => { if (!document.hidden) check(); });
    document.addEventListener("htmx:afterSwap", (event) => { if (event.detail.target.id === "updates-list") setCount(0); });
  }

  // Re-apply proportional stack bars after HTMX swaps
  document.addEventListener("htmx:afterSettle", () => {
    document.querySelectorAll("[data-grow]").forEach((part) => { part.style.flexGrow = part.dataset.grow; });
  });

  // Lists and Overview period switches: show loading feedback, handle errors cleanly, and preserve focus/scroll.
  let periodSwap = null;
  document.addEventListener("htmx:beforeRequest", (event) => {
    const target = event.detail.target;
    if (!target) return;
    if (target.id === "results") target.setAttribute("aria-busy", "true");
    if (target.id === "live" && event.detail.elt?.closest?.("#overview-period-seg, .dash-period-menu")) {
      periodSwap = { y: content?.scrollTop || 0, pageY: window.scrollY };
      target.setAttribute("aria-busy", "true");
    }
  });
  document.addEventListener("htmx:afterRequest", (event) => {
    const target = event.detail.target;
    if (!target) return;
    if (target.id === "live") {
      document.getElementById("live")?.removeAttribute("aria-busy");
      document.getElementById("live-error")?.remove();
      if (!event.detail.successful) {
        periodSwap = null;
        const alert = document.createElement("div");
        alert.id = "live-error";
        alert.className = "alert alert-danger";
        alert.setAttribute("role", "alert");
        alert.textContent = "The overview could not be updated. Check your connection and try again.";
        document.getElementById("live")?.before(alert);
      }
      return;
    }
    if (target.id !== "results") return;
    target.removeAttribute("aria-busy");
    const summary = target.querySelector(".pager > span, .empty");
    if (event.detail.successful && summary) document.getElementById("announce").textContent = `Showing ${summary.textContent.trim()}`;
    document.getElementById("list-error")?.remove();
    if (event.detail.successful) return;
    const alert = document.createElement("div");
    alert.id = "list-error";
    alert.className = "alert alert-danger";
    alert.setAttribute("role", "alert");
    alert.textContent = "The list could not be updated. Check your connection and try again.";
    target.before(alert);
  });
  document.addEventListener("htmx:afterSettle", () => {
    const live = document.getElementById("live");
    if (!periodSwap || !live || live.hasAttribute("aria-busy")) return;
    const { y, pageY } = periodSwap;
    periodSwap = null;
    if (content && content.scrollTop !== y) content.scrollTop = y;
    if (window.scrollY !== pageY) window.scrollTo(0, pageY);
    live.classList.add("period-settled");
    setTimeout(() => live.classList.remove("period-settled"), 260);
    if (document.activeElement === document.body) {
      document.querySelector('#overview-period-seg a[aria-current="true"]')?.focus({ preventScroll: true });
    }
    const note = document.getElementById("overview-period-note")?.textContent?.trim();
    if (note) document.getElementById("announce").textContent = note;
  });

  // "Clear filters" is only offered while a filter is in use.
  function syncClear() {
    const used = [...new URLSearchParams(location.search)].some(([name, value]) => value && !["page", "show"].includes(name));
    document.querySelectorAll("[data-clear-filters]").forEach((link) => { link.hidden = !used; });
  }
  // Wide tables scroll sideways, so the keyboard must reach them.
  function syncTables() {
    document.querySelectorAll(".table-responsive").forEach((box) => {
      box.tabIndex = 0;
      box.setAttribute("role", "region");
      box.setAttribute("aria-label", `${(box.closest("section, .card")?.querySelector("h2") ?? document.querySelector("h1")).textContent}, table`);
    });
  }
  syncClear();
  syncTables();
  document.addEventListener("htmx:pushedIntoHistory", syncClear);
  document.addEventListener("htmx:historyRestore", syncClear);
  document.addEventListener("htmx:afterSettle", syncTables);

  // Activity form: offer only the outcomes that fit the chosen type.
  const source = document.getElementById("outcomes-by-type");
  if (source) {
    const allowed = JSON.parse(source.textContent);
    const type = document.getElementById("id_activity_type");
    const outcome = document.getElementById("id_outcome");
    const options = [...outcome.options];
    const sync = () => {
      const current = outcome.value;
      outcome.replaceChildren(...options.filter((option) => allowed[type.value].includes(option.value)));
      if (allowed[type.value].includes(current)) outcome.value = current;
      else outcome.selectedIndex = 0;
    };
    type.addEventListener("change", sync);
    sync();
  }

  // Dashboard & detail pages: card-button sections stay hidden until selected, supporting multiple groups per page.
  const dashState = new Map();
  function syncDashSections() {
    const groups = [...document.querySelectorAll("[data-dash-group]")];
    const targets = groups.length ? groups : [document];
    let anyOpen = false;
    targets.forEach((group, idx) => {
      const picker = group.querySelector("[data-dash-picker]");
      const mid = group.querySelector("[data-dash-mid]");
      if (!picker || !mid) return;
      const key = group.dataset?.dashGroup || `g${idx}`;
      if (!dashState.has(key)) dashState.set(key, new Set());
      const chosen = dashState.get(key);
      mid.querySelectorAll("[data-dash-section]").forEach((section) => {
        section.hidden = !chosen.has(section.dataset.dashSection);
      });
      mid.hidden = chosen.size === 0;
      picker.querySelectorAll("[data-dash-toggle]").forEach((btn) => {
        const on = chosen.has(btn.dataset.dashToggle);
        btn.setAttribute("aria-pressed", String(on));
        btn.setAttribute("aria-expanded", String(on));
        btn.classList.toggle("is-selected", on);
      });
      const foot = picker.querySelector("[data-dash-foot]");
      if (foot) foot.hidden = chosen.size < 2;
      if (chosen.size > 0) anyOpen = true;
    });
    if (anyOpen) requestAnimationFrame(() => document.dispatchEvent(new CustomEvent("dash:section-shown")));
  }
  document.addEventListener("click", (event) => {
    const toggle = event.target.closest("[data-dash-toggle]");
    if (toggle) {
      const group = toggle.closest("[data-dash-group]");
      const key = group?.dataset.dashGroup || "g0";
      if (!dashState.has(key)) dashState.set(key, new Set());
      const chosen = dashState.get(key);
      const sec = toggle.dataset.dashToggle;
      if (chosen.has(sec)) chosen.delete(sec);
      else chosen.add(sec);
      syncDashSections();
      return;
    }
    const clearBtn = event.target.closest("[data-dash-clear]");
    if (clearBtn) {
      const group = clearBtn.closest("[data-dash-group]");
      const key = group?.dataset.dashGroup || "g0";
      dashState.get(key)?.clear();
      syncDashSections();
    }
  });
  syncDashSections();
  document.addEventListener("htmx:afterSwap", syncDashSections);

  // Report centre: open and close the left report picker on desktop.
  const reportCentre = document.querySelector("[data-report-centre]");
  if (reportCentre) {
    const PICKER_KEY = "reportsPickerClosed";
    const toggleBtn = document.querySelector("[data-picker-toggle]");
    const toggleLabel = toggleBtn?.querySelector("[data-picker-label]");
    const syncPicker = (closed) => {
      reportCentre.classList.toggle("is-picker-closed", closed);
      toggleBtn?.setAttribute("aria-expanded", String(!closed));
      if (toggleLabel) toggleLabel.textContent = closed ? "Open reports" : "Close reports";
    };
    syncPicker(sessionStorage.getItem(PICKER_KEY) === "1");
    const setClosed = (closed) => {
      sessionStorage.setItem(PICKER_KEY, closed ? "1" : "0");
      syncPicker(closed);
    };
    toggleBtn?.addEventListener("click", () => setClosed(!reportCentre.classList.contains("is-picker-closed")));
    reportCentre.querySelector("[data-picker-close]")?.addEventListener("click", () => {
      setClosed(true);
      toggleBtn?.focus({ preventScroll: true });
    });
  }

  // Theme switcher in Additional Settings
  const THEME_LABELS = { light: "Light", dark: "Dark", ocean: "Ocean Blue (Default)", warm: "Warm Sand" };
  function syncThemeUI(theme) {
    const active = THEME_LABELS[theme] ? theme : "ocean";
    document.documentElement.dataset.theme = active;
    document.querySelectorAll("[data-theme-current]").forEach((el) => { el.textContent = THEME_LABELS[active]; });
    document.querySelectorAll("[data-theme-choice]").forEach((btn) => {
      const on = btn.dataset.themeChoice === active;
      btn.classList.toggle("active", on);
      btn.setAttribute("aria-pressed", String(on));
    });
  }
  syncThemeUI(document.documentElement.dataset.theme || localStorage.getItem("appTheme") || "ocean");
  document.addEventListener("click", (event) => {
    const btn = event.target.closest("[data-theme-choice]");
    if (!btn) return;
    const theme = btn.dataset.themeChoice;
    if (!THEME_LABELS[theme]) return;
    try { localStorage.setItem("appTheme", theme); } catch {}
    syncThemeUI(theme);
    const announce = document.getElementById("announce");
    if (announce) announce.textContent = `Theme changed to ${THEME_LABELS[theme]}`;
  });

  // Desktop left sidebar close / open toggle
  const SIDEBAR_KEY = "sidebarClosed";
  function syncSidebar(closed) {
    document.documentElement.classList.toggle("sidebar-closed", closed);
    document.querySelectorAll(".sidebar-open-btn").forEach((btn) => {
      btn.setAttribute("aria-expanded", String(!closed));
      btn.setAttribute("aria-label", closed ? "Open sidebar" : "Close sidebar");
      btn.setAttribute("title", closed ? "Open sidebar" : "Close sidebar");
    });
  }
  syncSidebar(document.documentElement.classList.contains("sidebar-closed"));
  document.addEventListener("click", (event) => {
    const btn = event.target.closest("[data-sidebar-toggle]");
    if (!btn) return;
    const closed = !document.documentElement.classList.contains("sidebar-closed");
    try { localStorage.setItem(SIDEBAR_KEY, closed ? "1" : "0"); } catch {}
    syncSidebar(closed);
    setTimeout(() => window.dispatchEvent(new Event("resize")), 220);
  });
})();
