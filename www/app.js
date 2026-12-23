"use strict";
// MUCstreamer web settings. Plain DOM, no framework; talks to /api/* (see mucstream_web.py).

const $main = document.getElementById("main");
let current = "";
let timer = null;

// ------------------------------------------------------------------ helpers
async function api(path, body) {
  const opts = body === undefined ? {} : {
    method: "POST", headers: {"Content-Type": "application/json", "X-MUC": "1"}, body: JSON.stringify(body),
  };
  const r = await fetch(path, opts);
  const j = await r.json().catch(() => ({}));
  if (r.status === 401) { location.href = "/signin"; throw new Error("not signed in"); }
  if (!r.ok) throw new Error(j.error || `Failed (${r.status})`);
  return j;
}

function el(tag, attrs, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === undefined || v === null || v === false) continue;
    if (k === "class") e.className = v;
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (k === "value") e.value = v;
    else if (k === "checked") e.checked = !!v;
    else e.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat()) {
    if (kid === null || kid === undefined || kid === false) continue;
    e.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  }
  return e;
}
const row = (k, ...v) => el("div", {class: "row"}, el("span", {class: "k"}, k), el("span", {class: "v"}, ...v));
const card = (...rows) => el("div", {class: "card"}, ...rows);
const h2 = (t) => el("h2", {}, t);
const err = () => el("div", {class: "error"});

function page(title, ...kids) {
  $main.replaceChildren($pins, ...[title && el("h1", {}, title), ...kids].filter((k) => k !== null && k !== undefined && k !== false && k !== ""));
}

function fail(box, e) { box.textContent = e.message || String(e); }

/** A button that asks for a second click within 4 s before doing something drastic. */
function confirmButton(label, action, cls = "danger") {
  const b = el("button", {class: cls}, label);
  let armed = null;
  b.addEventListener("click", async () => {
    if (!armed) {
      b.textContent = "Confirm " + label.toLowerCase();
      b.classList.add("confirm");
      armed = setTimeout(() => { armed = null; b.textContent = label; b.classList.remove("confirm"); }, 4000);
      return;
    }
    clearTimeout(armed); armed = null;
    b.disabled = true;
    try { await action(b); } finally { b.disabled = false; b.textContent = label; b.classList.remove("confirm"); }
  });
  return b;
}

function busy(btn, fn) {
  return async (...a) => {
    btn.disabled = true;
    try { await fn(...a); } finally { btn.disabled = false; }
  };
}

const fmtDate = (t) => t ? new Date(t * 1000).toLocaleDateString(undefined, {year: "numeric", month: "short", day: "numeric"}) : "–";
function fmtUptime(s) {
  const d = Math.floor(s / 86400), h = Math.floor(s % 86400 / 3600), m = Math.floor(s % 3600 / 60);
  return d ? `${d} d ${h} h` : h ? `${h} h ${m} min` : `${m} min`;
}
function fmtOutput(o) {
  if (!o || !o.rate) return "Idle";
  const k = o.rate % 1000 ? (o.rate / 1000).toFixed(1) : o.rate / 1000;
  return `${k} kHz · ${o.bits || "?"} bit` + (o.owner ? ` · ${o.owner}` : "");
}

function toggle(checked, onchange) {
  const input = el("input", {type: "checkbox", checked});
  input.addEventListener("change", () => onchange(input.checked, input));
  return el("label", {class: "switch"}, input, el("span"));
}

async function setSetting(changes, box) {
  box.textContent = "";
  try { return (await api("/api/settings", {changes})).settings; } catch (e) { fail(box, e); throw e; }
}

function rebootBanner(needed) {
  if (!needed) return null;
  return el("div", {class: "banner"}, el("span", {class: "dot"}), "Restart needed",
    el("span", {class: "end"}, confirmButton("Restart", () => api("/api/power", {action: "restart"}), "primary")));
}

// -------------------------------------------------------------------- pages
const pages = {};

pages.status = async () => {
  const s = await api("/api/status");
  showModel(s);
  const services = card(...Object.entries(s.services).map(([name, state]) => {
    const e = err();
    const b = el("button", {}, "Restart");
    b.addEventListener("click", busy(b, async () => {
      e.textContent = "";
      try { await api("/api/service/restart", {name}); } catch (x) { fail(e, x); }
    }));
    return el("div", {class: "row"}, el("span", {class: "dot" + (state === "active" ? " up" : "")}),
      el("span", {class: "v"}, name, el("span", {class: "muted"}, state === "active" ? "" : `  ${state}`), e),
      el("span", {class: "end"}, b));
  }));
  const p = s.power || {};
  page("Status", rebootBanner(s.rebootNeeded),
    card(
      row("Output", el("span", {class: "mono"}, fmtOutput(s.output))),
      row("Software", el("span", {class: "mono"}, s.version || "–",
        s.build && s.build.commit ? el("span", {class: "muted"}, `  ${s.build.commit.slice(0, 7)}`) : "")),
      row("Up", fmtUptime(s.uptime)),
      row("Temperature", s.temperature == null ? "–" : `${s.temperature} °C`),
      row("Power", p.undervoltage_now ? el("span", {}, el("span", {class: "dot"}), " Undervoltage now")
        : p.undervoltage_since_boot ? "Undervoltage since start" : "OK"),
      row("Storage", s.disk ? `${(s.disk.free_mb / 1024).toFixed(1)} GB free of ${(s.disk.total_mb / 1024).toFixed(1)} GB` : "–"),
    ),
    h2("Services"), services);
  return 5000;
};

const QOBUZ_UNOFFICIAL = "Unofficial: uses open-source upmpdcli. Not certified by or affiliated with Qobuz.";

pages.qobuz = async () => {
  const q = await api("/api/qobuz");
  const e = err();
  const out = el("button", {}, "Sign out");
  out.addEventListener("click", busy(out, async () => {
    try { await api("/api/qobuz/signout", {}); render(); } catch (x) { fail(e, x); }
  }));
  page("Qobuz", card(
    el("div", {class: "row"}, el("span", {class: "dot" + (q.signedIn ? " up" : "")}),
      el("span", {class: "v"}, q.signedIn ? "Signed in" : "Signed out"),
      el("span", {class: "end"},
        q.link ? el("a", {class: "btn" + (q.signedIn ? "" : " primary"), href: q.link, target: "_blank", rel: "noopener"},
          q.signedIn ? "Sign in again" : "Sign in") : q.unavailable ? el("span", {class: "muted"}, q.unavailable) : null,
        q.signedIn ? out : null)),
    el("div", {class: "row"}, el("span", {class: "muted"}, QOBUZ_UNOFFICIAL))), e);
  return 8000;
};

pages.library = async () => {
  const listBox = card(row("", el("span", {class: "muted"}, "Searching…")));
  const e = err();
  const host = el("input", {placeholder: "192.168.1.20 or nas.local"});
  const add = el("button", {class: "primary", type: "submit"}, "Add");
  const form = el("form", {class: "row"}, el("span", {class: "inline"}, host, add));
  form.addEventListener("submit", (ev) => { ev.preventDefault(); });
  add.addEventListener("click", busy(add, async () => {
    e.textContent = "";
    try { await api("/api/libraries/add", {host: host.value.trim()}); host.value = ""; await fill(true); }
    catch (x) { fail(e, x); }
  }));
  page("Library", listBox, h2("Add"), card(form), e);
  async function fill(fresh) {
    const {libraries} = await api("/api/libraries" + (fresh ? "?fresh=1" : ""));
    if (!libraries.length) return listBox.replaceChildren(row("", el("span", {class: "muted"}, "None found")));
    listBox.replaceChildren(...libraries.map((l) => {
      let end = null;
      if (l.added) {
        end = el("button", {class: "danger"}, "Remove");
        end.addEventListener("click", busy(end, async () => {
          try { await api("/api/libraries/remove", {location: l.location}); await fill(true); } catch (x) { fail(e, x); }
        }));
      }
      return el("div", {class: "row"}, el("span", {class: "dot" + (l.offline ? "" : " up")}),
        el("span", {class: "v"}, l.name || "Offline", el("div", {class: "mono muted"}, l.location)),
        el("span", {class: "end"}, l.added ? el("span", {class: "tag"}, "added") : el("span", {class: "tag"}, "found"), end));
    }));
  }
  await fill(true);
};

pages.device = async () => {
  const [{settings: s}, choices, vol] = await Promise.all([api("/api/settings"), api("/api/choices"), api("/api/volume")]);
  const e = err();
  const name = el("input", {value: s.name, maxlength: 63, autocapitalize: "off", spellcheck: "false"});
  const saveName = el("button", {class: "primary"}, "Save");
  saveName.addEventListener("click", busy(saveName, async () => {
    try { await setSetting({name: name.value.trim()}, e); render(); } catch {}
  }));
  const country = el("select", {}, el("option", {value: ""}, "–"),
    ...choices.countries.map((c) => el("option", {value: c.code}, `${c.name} (${c.code})`)));
  country.value = s.country || "";
  country.addEventListener("change", async () => { try { await setSetting({country: country.value}, e); } catch {} });
  const tz = el("select", {}, ...choices.timezones.map((t) => el("option", {value: t}, t.replace(/_/g, " "))));
  tz.value = s.timezone;
  tz.addEventListener("change", async () => { try { await setSetting({timezone: tz.value}, e); } catch {} });
  const phrases = el("textarea", {rows: 4, spellcheck: "false", maxlength: 2100});
  phrases.value = (s.phrases || []).join("\n");
  const savePhrases = el("button", {class: "primary"}, "Save");
  savePhrases.addEventListener("click", busy(savePhrases, async () => {
    try { await setSetting({phrases: phrases.value.split("\n")}, e); render(); } catch {}
  }));
  // Off: mpd has no volume stage at all. Switching restarts mpd (mucstream_volume.py).
  const volume = toggle(vol.enabled, async (on, input) => {
    e.textContent = "";
    input.disabled = true;
    try { input.checked = (await api("/api/volume", {enabled: on})).enabled; } catch (x) { input.checked = !on; fail(e, x); }
    input.disabled = false;
  });
  volume.querySelector("input").setAttribute("aria-label", "Volume control");
  page("Device", card(
    row("Name", el("span", {class: "inline"}, name, saveName)),
    row("Address", el("span", {class: "mono"}, `${s.name}.local`)),
    row("Wi-Fi country", country),
    row("Time zone", tz),
    el("div", {class: "row"}, el("span", {class: "k"}, "Volume control"), el("span", {class: "end"}, volume)),
    row("Digitized Karma Phrases", el("span", {class: "inline phrases"}, phrases, savePhrases)),
  ), e);
};

pages.access = async () => {
  const a = await api("/api/access");
  const e = err();
  const codeBox = el("div", {class: "row"});
  const getCode = el("button", {class: "primary"}, "Add phone");
  codeBox.append(el("span", {class: "v"}), el("span", {class: "end"}, getCode));
  getCode.addEventListener("click", busy(getCode, async () => {
    try {
      const c = await api("/api/access/code", {});
      const until = new Date(c.expires * 1000).toLocaleTimeString(undefined, {hour: "2-digit", minute: "2-digit"});
      codeBox.replaceChildren(el("span", {class: "code"}, c.code),
        el("span", {class: "end muted"}, `until ${until}`));
    } catch (x) { fail(e, x); }
  }));
  const devices = card(...a.devices.map((d) => {
    const rm = confirmButton("Remove", async () => {
      try { await api("/api/access/remove", {id: d.id}); render(); } catch (x) { fail(e, x); }
    });
    return el("div", {class: "row"},
      el("span", {class: "v"}, d.name || d.id.slice(0, 12),
        el("span", {class: "tag"}, d.kind), d.you ? el("span", {class: "tag you"}, "this browser") : null,
        el("div", {class: "muted"}, `Added ${fmtDate(d.added)} · used ${fmtDate(d.seen)}`)),
      el("span", {class: "end"}, rm));
  }), codeBox);
  const c = a.certs, root = c.root;
  const certRows = [
    row("Root", root.name, el("div", {class: "fp"}, root.fingerprint)),
    row("Expires", root.expires),
    row("Page", el("span", {class: "mono"}, c.server.names.join(" · ")), el("div", {class: "muted"}, `until ${c.server.expires}`)),
    el("div", {class: "row"}, el("span", {class: "end"}, el("a", {class: "btn", href: "/root.crt"}, "Download root"))),
  ];
  const renewRows = [];
  if (c.next) {
    renewRows.push(row("New root", c.next.name, el("div", {class: "fp"}, c.next.fingerprint)),
      el("div", {class: "row"}, el("span", {class: "end"},
        el("a", {class: "btn", href: "/root-next.crt"}, "Download new root"),
        confirmButton("Switch", async () => {
          try { await api("/api/certs/switch", {}); setTimeout(() => location.reload(), 1500); } catch (x) { fail(e, x); }
        }, "primary"))));
  } else {
    renewRows.push(el("div", {class: "row"},
      el("span", {class: "v"}, root.renewDue ? el("span", {}, el("span", {class: "dot"}), " Expires within a year") : ""),
      el("span", {class: "end"}, confirmButton("Renew", async () => {
        try { await api("/api/certs/renew", {}); render(); } catch (x) { fail(e, x); }
      }, root.renewDue ? "primary" : ""))));
  }
  page("Access", devices, e, h2("SSH"), await sshCard(), h2("Certificates"), card(...certRows), h2("Renewal"), card(...renewRows));
};

const hostName = () => { const h = document.getElementById("host").textContent; return h ? h + ".local" : location.hostname; };

// SSH keys for the streamer's login (mucstream_sshkeys.py). A factory reset removes them all; this brings SSH back.
async function sshCard() {
  const e = err();
  const box = el("div", {class: "card"});
  const key = el("textarea", {rows: 3, spellcheck: "false", placeholder: "ssh-ed25519 AAAA… you@computer"});
  const add = el("button", {class: "primary"}, "Add key");
  async function fill(s) {
    box.replaceChildren(
      row("Log in", el("span", {class: "mono"}, s.login ? `ssh ${s.login}@${hostName()}` : "–"),
        s.running ? null : el("div", {class: "muted"}, "SSH is off")),
      ...s.keys.map((k) => el("div", {class: "row"},
        el("span", {class: "v"}, k.comment || k.type, el("div", {class: "fp"}, k.fingerprint)),
        el("span", {class: "end"}, confirmButton("Remove", async () => {
          try { fill(await api("/api/ssh/remove", {fingerprint: k.fingerprint})); } catch (x) { fail(e, x); }
        })))),
      el("div", {class: "row"}, el("span", {class: "inline phrases"}, key, add)), e);
  }
  add.addEventListener("click", busy(add, async () => {
    e.textContent = "";
    try { fill(await api("/api/ssh/add", {key: key.value})); key.value = ""; } catch (x) { fail(e, x); }
  }));
  fill(await api("/api/ssh"));
  return box;
}

pages.network = async () => {
  const n = await api("/api/network");
  const w = n.wifi;
  page("Network", card(
    row("Wi-Fi", w ? w.ssid : "–"),
    row("Signal", w ? `${w.signal} %` : "–"),
    row("Band", w ? `${w.freq} · ${w.rate}` : "–"),
    ...Object.entries(n.addresses).map(([dev, ip]) => row(dev, el("span", {class: "mono"}, ip))),
  ));
  return 10000;
};

// Software updates (mucstream_update.py). The dot blinks brass while updating and is red after a failed run;
// otherwise its colour is how much is waiting: green none, grey routine, brass security, red security waiting
// over 30 days.
const UPDATE_DOT = {none: " up", routine: " routine", security: " security", overdue: " overdue"};
const updateDot = (u) => u.running ? " updating" : (u.result || "").includes("failed") ? "" : (UPDATE_DOT[u.level] || "");
const fmtWhen = (t) => t ? new Date(t * 1000).toLocaleString(undefined, {month: "short", day: "numeric", hour: "2-digit", minute: "2-digit"}) : "–";
function updateSummary(u) {
  if (u.running) return "Updating";
  if (u.result && u.result.includes("failed")) return u.result;
  if (u.waiting === "playing" && u.pending) return `${u.pending} waiting · after playback`;
  if (u.pending) return `${u.pending} waiting` + (u.securityPending ? ` · ${u.securityPending} security` : "");
  return u.lastCheck ? "Up to date" : "Not checked yet";
}

pages.updates = async () => {
  const u = await api("/api/updates");
  const s = u.settings;
  const e = err();
  async function save(changes) {
    e.textContent = "";
    try { await api("/api/updates", {changes}); } catch (x) { fail(e, x); }
    render();
  }
  const now = el("button", {class: "primary"}, "Update now");
  now.disabled = u.running;
  now.addEventListener("click", busy(now, async () => {
    try { await api("/api/updates/run", {}); } catch (x) { fail(e, x); }
    render();
  }));
  const mode = el("select", {}, ...[["auto", "Automatic"], ["check", "Check only"], ["off", "Off"]]
    .map(([v, t]) => el("option", {value: v}, t)));
  mode.value = s.mode;
  mode.addEventListener("change", () => save({mode: mode.value}));
  const [from, to] = s.window.split("-");
  const start = el("input", {type: "time", value: from}), end = el("input", {type: "time", value: to});
  const setWindow = () => { if (start.value && end.value) save({window: `${start.value}-${end.value}`}); };
  start.addEventListener("change", setWindow); end.addEventListener("change", setWindow);
  const every = el("select", {}, el("option", {value: "daily"}, "Daily"), el("option", {value: "weekly"}, "Weekly"));
  every.value = s.every;
  every.addEventListener("change", () => save({every: every.value}));
  page("Updates", rebootBanner(u.restartNeeded),
    card(
      el("div", {class: "row"}, el("span", {class: "dot" + updateDot(u)}),
        el("span", {class: "v"}, updateSummary(u)), el("span", {class: "end"}, now)),
      row("Last check", fmtWhen(u.lastCheck)),
      row("Last update", fmtWhen(u.lastUpdate)),
      u.check && u.check !== "ok" ? row("Health check", u.check) : null,
    ), e,
    card(
      row("Updates", mode),
      s.mode !== "off" ? row("Window", el("span", {class: "inline"}, start, "–", end)) : null,
      s.mode !== "off" ? row("How often", every) : null,
      el("div", {class: "row"}, el("span", {class: "k"}, "Restart automatically"),
        el("span", {class: "end"}, toggle(s.autoRestart, (on) => save({autoRestart: on})))),
    ),
    u.changed.length ? h2("Last updated") : null,
    u.changed.length ? card(...u.changed.slice(0, 50).map((c) =>
      row(c.name, el("span", {class: "mono"}, `${c.from || "new"} → ${c.to}`)))) : null);
  return u.running ? 3000 : 15000;
};

pages.system = async () => {
  const e = err();
  const unit = el("select");
  const pre = el("pre", {class: "log"});
  async function load() {
    try {
      const r = await api("/api/logs?unit=" + encodeURIComponent(unit.value || "mucstream-control"));
      if (!unit.options.length) {
        unit.append(...r.units.map((u) => el("option", {value: u}, u)));
        unit.value = "mucstream-control";
      }
      pre.textContent = r.text || "–";
      pre.scrollTop = pre.scrollHeight;
    } catch (x) { fail(e, x); }
  }
  unit.addEventListener("change", load);
  const refresh = el("button", {}, "Refresh");
  refresh.addEventListener("click", busy(refresh, load));
  page("System", card(el("div", {class: "row"}, el("span", {class: "v"}, "Streamer"), el("span", {class: "end"},
      confirmButton("Restart", async () => { await api("/api/power", {action: "restart"}); }, "primary"),
      confirmButton("Shut down", async () => { await api("/api/power", {action: "shutdown"}); })))),
    e, h2("Logs"), card(el("div", {class: "row"}, el("span", {class: "inline"}, unit, refresh)), pre),
    h2("Factory reset"), resetCard());
  await load();
};

// Factory reset (mucstream_reset.py): this browser asks, the paired phone's app shows a PIN, it is typed here.
const RESET_CLEARS = ["Paired phones and browsers", "Certificates and keys", "Qobuz sign-in", "Wi-Fi networks",
  "Libraries and catalogue", "Display and update settings", "SSH host keys and SSH access", "Name, back to mucstreamer"];
function resetCard() {
  const e = err();
  const box = el("div", {class: "card"});
  const ask = confirmButton("Factory reset", async () => {
    e.textContent = "";
    try { await api("/api/reset/request", {}); askPin(); } catch (x) { fail(e, x); }
  });
  function start() {
    box.replaceChildren(
      ...RESET_CLEARS.map((t) => row(t, "Clears")),
      row("Software, country and time zone", "Keeps"),
      el("div", {class: "row"}, el("span", {class: "v"}), el("span", {class: "end"}, ask)), e);
  }
  function askPin() {
    const pin = el("input", {inputmode: "numeric", maxlength: 6, autocomplete: "off", class: "mono"});
    const go = el("button", {class: "danger"}, "Reset");
    go.addEventListener("click", busy(go, async () => {
      e.textContent = "";
      try {
        await api("/api/reset/confirm", {pin: pin.value.replace(/\D/g, "")});
        box.replaceChildren(row("Resetting", "The streamer restarts as mucstreamer and waits for setup in the app."));
      } catch (x) { fail(e, x); }
    }));
    box.replaceChildren(row("PIN", el("span", {class: "inline"}, pin, go)), e);
    pin.focus();
  }
  start();
  return box;
}

// PINs to pass on (GET /api/pins): a browser asking to sign in, and on a browser-first streamer a factory
// reset. Shown above every page, as the app shows them on the streamer's page.
const $pins = el("div", {class: "pins"});
async function pins() {
  try {
    const p = await api("/api/pins");
    const rows = [...p.signin.map((w) => row("Browser sign-in", el("span", {class: "mono pinshow"}, w.pin),
                                          el("span", {class: "muted"}, ` ${w.name} · ${w.address}`))),
                  ...p.reset.map((w) => row("Factory reset", el("span", {class: "mono pinshow"}, w.pin),
                                         el("span", {class: "muted"}, ` ${w.name} · ${w.address}`)))];
    $pins.replaceChildren(...(rows.length ? [card(...rows)] : []));
  } catch (x) { /* signed out or restarting: the page itself says so */ }
}
setInterval(() => { if (!document.hidden) pins(); }, 3000);
pins();

// ------------------------------------------------------------------- router
// A page that keeps its own timers (the player) sets leave(), which runs when another page opens.
let leave = null;
async function render() {
  clearTimeout(timer);
  if (leave) { leave(); leave = null; }
  const [name, query] = (location.hash || "#player").slice(1).split("?");
  const fn = pages[name] || pages.player || pages.status;
  current = name;
  for (const a of document.querySelectorAll("nav a")) a.classList.toggle("on", a.getAttribute("href") === "#" + name);
  try {
    const again = await fn(new URLSearchParams(query || ""));
    if (again && current === name) timer = setTimeout(() => { if (current === name && !document.hidden) render(); else timer = setTimeout(render, again); }, again);
  } catch (x) {
    if (current === name) page(name.replace("-", " "), el("div", {class: "error"}, x.message || String(x)));
  }
}
window.addEventListener("hashchange", render);
// The model's mark: C-sharp for S/PDIF out, C-flat for analog, else the plain streamer logo.
const MARKS = {spdif: "/static/logo-c-sharp.png", analog: "/static/logo-c-flat.png"};
function showModel(s) {
  document.getElementById("host").textContent = s.name;
  const logo = document.querySelector("nav .logo");
  if (logo && MARKS[s.kind] && !logo.src.endsWith(MARKS[s.kind])) logo.src = MARKS[s.kind];
}
api("/api/status").then(showModel).catch(() => {});
// After player.js has added its pages: deferred scripts all run before DOMContentLoaded.
document.addEventListener("DOMContentLoaded", render);
