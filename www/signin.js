"use strict";
// Sign-in: ask for access, then type the PIN the MUC app shows on this streamer's page.
// On a streamer nobody has claimed, the first browser gets straight in during the 3 minutes after power-on.
const $ = (id) => document.getElementById(id);
const ask = $("ask"), form = $("form"), err = $("err"), pin = $("pin");
const ua = navigator.userAgent;
const name = (/Firefox\//.test(ua) ? "Firefox" : /Edg\//.test(ua) ? "Edge" : /Chrome\//.test(ua) ? "Chrome" :
  /Safari\//.test(ua) ? "Safari" : "Browser") + (/Android/.test(ua) ? " Android" : /iPhone|iPad/.test(ua) ? " iOS" :
  /Mac OS/.test(ua) ? " Mac" : /Windows/.test(ua) ? " Windows" : /Linux/.test(ua) ? " Linux" : "");
let request = null, expiry = null;

async function post(path, body) {
  const r = await fetch(path, {method: "POST", headers: {"Content-Type": "application/json", "X-MUC": "1"},
    body: JSON.stringify(body)});
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.error || "Refused");
  return j;
}

function back(message) {
  request = null;
  clearTimeout(expiry);
  form.hidden = true; ask.hidden = false;
  err.textContent = message || "";
}

$("request").addEventListener("click", async (e) => {
  e.target.disabled = true;
  err.textContent = "";
  try {
    const r = await post("/api/signin/request", {name});
    if (r.signedIn) return location.replace("/");
    request = r.request;
    $("where").textContent = r.unclaimed ? "Restart the streamer, then request access within 3 minutes"
      : `MUC app · ${location.hostname.replace(/\.local$/, "")}`;
    ask.hidden = true; form.hidden = false; pin.value = ""; pin.focus();
    expiry = setTimeout(() => back("PIN expired"), Math.max(1000, r.expires * 1000 - Date.now()));
  } catch (x) {
    err.textContent = x.message === "Failed to fetch" ? "No connection" : x.message;
  } finally {
    e.target.disabled = false;
  }
});

form.addEventListener("submit", async (e) => {
  e.preventDefault();
  const go = $("go");
  go.disabled = true;
  err.textContent = "";
  try {
    await post("/api/signin", {request, pin: pin.value.replace(/\s/g, "")});
    location.replace("/");
  } catch (x) {
    err.textContent = x.message === "Failed to fetch" ? "No connection" : x.message;
    pin.select();
  } finally {
    go.disabled = false;
  }
});
