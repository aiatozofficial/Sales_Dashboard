(() => {
  try {
    const theme = localStorage.getItem("appTheme");
    if (theme && ["light", "dark", "ocean", "warm"].includes(theme)) {
      document.documentElement.dataset.theme = theme;
    }
    if (localStorage.getItem("sidebarClosed") === "1") {
      document.documentElement.classList.add("sidebar-closed");
    }
  } catch {}
})();
