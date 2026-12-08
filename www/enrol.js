"use strict";
const form = document.getElementById("form"), err = document.getElementById("err");
const nameBox = document.getElementById("name");
const ua = navigator.userAgent;
nameBox.value = (/Firefox\//.test(ua) ? "Firefox" : /Edg\//.test(ua) ? "Edge" : /Chrome\//.test(ua) ? "Chrome" :
  /Safari\//.test(ua) ? "Safari" : "Browser") + (/Android/.test(ua) ? " Android" : /iPhone|iPad/.test(ua) ? " iOS" :
  /Mac OS/.test(ua) ? " Mac" : /Windows/.test(ua) ? " Windows" : /Linux/.test(ua) ? " Linux" : "");
form.addEventListener("submit", async (e) => {
  e.preventDefault();
  err.textContent = "";
  const code = document.getElementById("code").value.replace(/\s/g, "");
  const go = document.getElementById("go");
  go.disabled = true;
  try {
    const r = await fetch("/api/enrol", {method: "POST", headers: {"Content-Type": "application/json", "X-MUC": "1"},
      body: JSON.stringify({code, name: nameBox.value.trim()})});
    if (!r.ok) {
      const j = await r.json().catch(() => ({}));
      err.textContent = j.error || "Refused";
      return;
    }
    const blob = await r.blob();
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = (r.headers.get("Content-Disposition") || "").match(/filename="([^"]+)"/)?.[1] || "browser.p12";
    document.body.appendChild(a); a.click(); a.remove();
    err.textContent = "";
    go.textContent = "Downloaded";
  } catch (x) {
    err.textContent = "No connection";
  } finally {
    go.disabled = go.textContent === "Downloaded";
  }
});
