// Employee pages: at the time of a follow-up, a sound and a card with the lead's name. The card stays, on every page and
// in every tab, until it is opened or dismissed or the follow-up is done. The sound plays once, in one tab.
// Somebody working in another tab or program gets a notification of the computer as well, if they allowed it.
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

  // An alarm clock: four beeps and a pause, again and again until somebody reacts
  let ringing = null, testing = false;
  function stopAlarm() {
    ringing?.stop();
    ringing = null;
  }
  function soundAlarm(rounds = 15) {
    stopAlarm();
    const start = audio.currentTime + 0.05, end = start + rounds * 1.1;
    const tone = audio.createOscillator(), volume = audio.createGain();
    tone.type = "square";
    tone.frequency.value = 1050;
    volume.gain.value = 0;
    for (let round = 0; round < rounds; round += 1) {
      for (let beep = 0; beep < 4; beep += 1) {
        const on = start + round * 1.1 + beep * 0.17;
        volume.gain.setTargetAtTime(0.5, on, 0.003); // not at once, or it clicks
        volume.gain.setTargetAtTime(0, on + 0.1, 0.005);
      }
    }
    tone.connect(volume).connect(audio.destination);
    tone.start(start);
    tone.stop(end);
    tone.onended = () => { if (ringing === tone) ringing = null; };
    ringing = tone;
  }

  // Do something for each follow-up once, in whichever tab comes first
  async function once(key, due, action) {
    const waiting = () => { const done = read(key); return due.filter((item) => !done.includes(item.id)); };
    if (!waiting().length) return;
    const claim = () => {
      const items = waiting();
      if (!items.length) return;
      add(key, items.map((item) => item.id));
      action(items);
    };
    if (navigator.locks) await navigator.locks.request("alarms", claim); else claim();
  }

  // --- Notifications of the computer. Browsers offer them on https:// and localhost only.
  const permission = () => (window.isSecureContext && window.Notification ? Notification.permission : "unsupported");
  const open = new Map();
  const unsaved = () => [...document.querySelectorAll("main textarea")].some((field) => field.value !== field.defaultValue);

  function notify(items) {
    if (!document.hidden && document.hasFocus()) return; // they are looking at the card
    if (audio?.state !== "running") add("alarmsRung", items.map((item) => item.id)); // then only the notification makes a sound
    items.forEach((item) => {
      try {
        const note = new Notification(item.name, {
          body: `Follow-up due at ${item.time}`, icon: box.dataset.icon, tag: `follow-up-${item.id}`,
          requireInteraction: true, silent: false,
        });
        note.onclick = () => {
          window.focus();
          note.close();
          if (unsaved()) return; // the card is still there to open the lead later
          add("alarmsHandled", [item.id]);
          location.assign(item.url);
        };
        note.onclose = stopAlarm;
        open.set(item.id, note);
      } catch { /* phones have no notifications of this kind */ }
    });
  }
  window.addEventListener("pagehide", () => open.forEach((note) => note.close()));

  const offer = document.getElementById("alarm-offer"), setting = document.querySelector("[data-notifications]");
  function showPermission() {
    const state = permission();
    offer.hidden = state !== "default" || read("alarmsOfferClosed").length > 0 || Boolean(setting);
    if (!setting) return;
    setting.querySelector("[data-state]").textContent = {
      granted: "On", default: "Off", unsupported: "Not available in this browser",
      denied: "Blocked. Allow notifications for this site in the browser, next to the address, then reload the page",
    }[state];
    setting.querySelector("[data-notifications-on]").hidden = state !== "default";
  }
  // Settings: hear and see an alert now, to check the volume and the notifications of the computer
  async function test() {
    if (!audio && window.AudioContext) audio = new AudioContext();
    if (audio) { await audio.resume(); testing = true; soundAlarm(3); }
    if (permission() === "granted") new Notification("Test alert", { body: "This is how a follow-up appears", icon: box.dataset.icon, tag: "test", silent: false });
  }
  document.addEventListener("click", async (event) => {
    if (event.target.closest("[data-alert-test]")) { test().catch(() => {}); return; }
    if (event.target.closest("[data-notifications-on]")) await Notification.requestPermission();
    else if (event.target.closest("[data-offer-close]")) add("alarmsOfferClosed", [1]);
    else return;
    showPermission();
  });
  showPermission();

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
      if (ringing && !testing && !due.length) stopAlarm(); // also when it was handled in another tab
      open.forEach((note, id) => { if (!due.some((item) => item.id === id)) { note.close(); open.delete(id); } });
      if (audio?.state === "running") await once("alarmsRung", due, () => { testing = false; soundAlarm(); });
      if (permission() === "granted") await once("alarmsNotified", due, notify);
    } finally { busy = false; }
  }

  box.addEventListener("click", (event) => {
    const node = event.target.closest("[data-alarm]");
    if (!node || !event.target.closest("a, button")) return;
    add("alarmsHandled", [Number(node.dataset.alarm)]);
    stopAlarm();
    if (event.target.closest("button")) node.remove();
  });

  try {
    const clock = new Worker(box.dataset.clock);
    clock.onmessage = tick;
    clock.onerror = () => { clock.terminate(); setInterval(tick, 1000); };
  } catch { setInterval(tick, 1000); }
  tick();
})();
