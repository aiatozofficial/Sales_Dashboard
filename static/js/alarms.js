// Employee pages: at the time of a follow-up, a sound and a card with the lead's name. The card stays, on every page and
// in every tab, until it is opened or dismissed or the follow-up is done. The sound plays once, in one tab.
(() => {
  const box = document.getElementById("alarms");
  if (!box) return;
  const card = document.getElementById("alarm-card");
  const ASK_EVERY = 30000;
  const read = (key) => { try { return JSON.parse(localStorage.getItem(key)) || []; } catch { return []; } };
  const add = (key, ids) => { try { localStorage.setItem(key, JSON.stringify([...read(key), ...ids].slice(-200))); } catch {} };
  let list = [], asked = 0, busy = false, signedOut = false, audio = null;

  async function ask() {
    asked = Date.now();
    try {
      const response = await fetch(box.dataset.url, { headers: { Accept: "application/json" }, signal: AbortSignal.timeout(10000) });
      if (response.redirected || response.status === 403) { signedOut = true; list = []; return; }
      // Seconds from now, not a time of day: the clock of this computer may be wrong
      if (response.ok) list = (await response.json()).follow_ups.map((item) => ({ ...item, at: Date.now() + item.seconds * 1000 }));
    } catch { /* no connection: go on with what is known */ }
  }

  function show(due) {
    const ids = new Set(due.map((item) => String(item.id)));
    box.querySelectorAll("[data-alarm]").forEach((node) => { if (!ids.has(node.dataset.alarm)) node.remove(); });
    due.forEach((item) => {
      if (box.querySelector(`[data-alarm="${item.id}"]`)) return;
      const node = card.content.firstElementChild.cloneNode(true);
      node.dataset.alarm = item.id;
      node.querySelector("[data-name]").textContent = item.name;
      node.querySelector("[data-time]").textContent = item.time;
      node.querySelector("a").href = item.url;
      box.append(node);
    });
  }

  // Browsers allow sound only after a click or a key press on the site. Until then the alarm waits for one.
  const wake = () => { if (audio && audio.state !== "running") audio.resume().catch(() => {}); };
  ["pointerdown", "keydown"].forEach((name) => document.addEventListener(name, wake, true));

  function chime() {
    for (let round = 0; round < 3; round += 1) {
      [880, 1108.73, 1318.51].forEach((pitch, note) => {
        const start = audio.currentTime + 0.05 + round * 1.1 + note * 0.18;
        const tone = audio.createOscillator(), volume = audio.createGain();
        tone.frequency.value = pitch;
        volume.gain.setValueAtTime(0.0001, start);
        volume.gain.exponentialRampToValueAtTime(0.4, start + 0.02);
        volume.gain.exponentialRampToValueAtTime(0.0001, start + 0.6);
        tone.connect(volume).connect(audio.destination);
        tone.start(start);
        tone.stop(start + 0.65);
      });
    }
  }

  async function ring(due) {
    const waiting = () => { const rung = read("alarmsRung"); return due.map((item) => item.id).filter((id) => !rung.includes(id)); };
    if (!waiting().length || audio?.state !== "running") return;
    const claim = () => {
      const ids = waiting();
      if (!ids.length) return; // another tab was first
      add("alarmsRung", ids);
      chime();
    };
    if (navigator.locks) await navigator.locks.request("alarms", claim); else claim();
  }

  async function tick() {
    if (busy || signedOut) return;
    busy = true;
    try {
      const now = Date.now();
      // Also at the very moment one is due: it may just have been completed or moved
      if (Math.abs(now - asked) >= ASK_EVERY || list.some((item) => item.at <= now && item.at > asked)) await ask();
      if (list.length && !audio && window.AudioContext) { audio = new AudioContext(); wake(); }
      const handled = read("alarmsHandled");
      const due = list.filter((item) => item.at <= Date.now() && !handled.includes(item.id));
      show(due);
      await ring(due);
    } finally { busy = false; }
  }

  box.addEventListener("click", (event) => {
    if (!event.target.closest("a, button")) return;
    const node = event.target.closest("[data-alarm]");
    add("alarmsHandled", [Number(node.dataset.alarm)]);
    if (event.target.closest("button")) node.remove();
  });

  try {
    const clock = new Worker(box.dataset.clock);
    clock.onmessage = tick;
    clock.onerror = () => { clock.terminate(); setInterval(tick, 1000); };
  } catch { setInterval(tick, 1000); }
  tick();
})();
