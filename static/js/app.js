(() => {
  // Ask before anything that is hard to undo.
  document.addEventListener("submit", (event) => {
    const message = event.submitter?.dataset.confirm || event.target.dataset.confirm;
    if (message && !confirm(message)) {
      event.preventDefault();
      return;
    }
    // Block double submission of slow or repeated posts.
    if (event.target.method === "post") {
      if (event.target.dataset.sent) event.preventDefault();
      event.target.dataset.sent = "1";
      document.getElementById("loading")?.classList.add("htmx-request");
    }
  });
  window.addEventListener("pageshow", () => {
    document.querySelectorAll("form[data-sent]").forEach((form) => delete form.dataset.sent);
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
    if (form.matches("[data-auto-submit]") && !(event.target.name === "period" && event.target.value === "custom")) {
      if (event.target.name === "period" || (form.elements.start?.value && form.elements.end?.value)) form.requestSubmit();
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

  // The employee menu has two entries for the follow-ups page. Keep the highlight right when its tabs change.
  function syncFollowUpMenu() {
    const items = document.querySelectorAll(".sidebar [data-show].item");
    if (![...items].some((item) => item.pathname === location.pathname)) return;
    const tab = new URLSearchParams(location.search).get("show");
    items.forEach((item) => {
      const active = item.dataset.show === (tab === "overdue" ? "today" : tab);
      item.classList.toggle("active", active);
      if (active) item.setAttribute("aria-current", "page");
      else item.removeAttribute("aria-current");
    });
  }
  document.addEventListener("htmx:pushedIntoHistory", syncFollowUpMenu);
  document.addEventListener("htmx:historyRestore", syncFollowUpMenu);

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
})();
