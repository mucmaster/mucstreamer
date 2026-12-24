// The web settings' Qobuz page. Only in the mucstreamer-qobuz package (BUILDING.md, "Qobuz"); app.js loads it
// on a streamer that has Qobuz.
"use strict";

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

RESET_CLEARS.splice(2, 0, "Qobuz sign-in");
document.querySelector('nav a[href="#library"]').before(el("a", {href: "#qobuz"}, "Qobuz"));
if (location.hash === "#qobuz") render();
