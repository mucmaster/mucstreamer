"use strict";
// The web player: Now playing with the queue (#player), and the libraries (#music).
// The streamer does the UPnP work (mucstream_player.py); covers come through /api/art (mucstream_art.py).
// Uses app.js's helpers: api, el, card, row, h2, page, err, fail, busy, confirmButton, pages, leave.

const SVG = "http://www.w3.org/2000/svg";
const ICONS = {
  play: "M8 5v14l11-7z",
  pause: "M6 5h4v14H6zM14 5h4v14h-4z",
  previous: "M6 6h2v12H6zM9.5 12 18 18V6z",
  next: "M16 6h2v12h-2zM6 18l8.5-6L6 6z",
  more: "M5 10.5a1.5 1.5 0 1 0 0 3 1.5 1.5 0 0 0 0-3zm7 0a1.5 1.5 0 1 0 0 3 1.5 1.5 0 0 0 0-3zm7 0a1.5 1.5 0 1 0 0 3 1.5 1.5 0 0 0 0-3z",
  close: "M6.4 5 12 10.6 17.6 5 19 6.4 13.4 12l5.6 5.6-1.4 1.4-5.6-5.6L6.4 19 5 17.6l5.6-5.6L5 6.4z",
  heart: "M12 20.3 10.7 19.1C6 14.9 3 12.2 3 8.8 3 6.1 5.1 4 7.8 4c1.6 0 3.1.7 4.2 1.9C13.1 4.7 14.6 4 16.2 4 18.9 4 21 6.1 21 8.8c0 3.4-3 6.1-7.7 10.3z",
  drag: "M4 8h16v1.6H4zM4 14.4h16V16H4z",
  back: "M15.4 5 8.4 12l7 7 1.4-1.4L11.2 12l5.6-5.6z",
};
function icon(name) {
  const s = document.createElementNS(SVG, "svg");
  s.setAttribute("viewBox", "0 0 24 24");
  s.setAttribute("aria-hidden", "true");
  const p = document.createElementNS(SVG, "path");
  p.setAttribute("d", ICONS[name]);
  s.append(p);
  return s;
}
function iconButton(name, label, onclick, cls = "icon") {
  return el("button", {class: cls, "aria-label": label, title: label, onclick}, icon(name));
}

// ------------------------------------------------------------------ helpers
function seconds(d) {
  if (typeof d === "number") return d;
  const m = /^(\d+):(\d+):(\d+(?:\.\d+)?)$/.exec(d || "");
  return m ? +m[1] * 3600 + +m[2] * 60 + Math.floor(+m[3]) : null;
}
function clock(s) {
  s = Math.max(0, Math.floor(s || 0));
  const two = (n) => String(n).padStart(2, "0");
  return s >= 3600 ? `${Math.floor(s / 3600)}:${two(Math.floor(s / 60) % 60)}:${two(s % 60)}` : `${Math.floor(s / 60)}:${two(s % 60)}`;
}
const khz = (rate) => { const k = rate / 1000; return Number.isInteger(k) ? String(k) : k.toFixed(1); };
const LOSSY = new Set(["MP3", "AAC", "OGG", "OPUS"]);

/** "FLAC 96/24" from the track, or with [out] what the sound card is actually being sent (as the app shows). */
function quality(t, out) {
  if (!t || !t.mime) return "";
  const m = t.mime.toLowerCase();
  const codec = m.includes("flac") ? "FLAC" : m.includes("mpeg") || m.includes("mp3") ? "MP3"
    : m.includes("wav") ? "WAV" : m.includes("aiff") ? "AIFF" : m.includes("l16") || m.includes("l24") ? "PCM"
    : /dsd|dsf|dff/.test(m) ? "DSD" : m.includes("alac") ? "ALAC" : /mp4|m4a|aac/.test(m) ? "AAC"
    : m.includes("ogg") || m.includes("vorbis") ? "OGG" : m.includes("opus") ? "OPUS" : m.split("/").pop().toUpperCase();
  const qobuz = t.qobuz || (t.uri || "").includes("/qobuz/");
  const detail = out && out.rate && !LOSSY.has(codec) ? `${khz(out.rate)}/${out.bits}`
    : qobuz || LOSSY.has(codec) ? ""
    : t.sampleRate ? (t.bitsPerSample ? `${khz(t.sampleRate)}/${t.bitsPerSample}` : khz(t.sampleRate)) : "";
  return [codec, detail].filter(Boolean).join(" ");
}

/** A cover through the streamer, or a plain square when there is none. [uri]: the track, for its embedded cover. */
function cover(art, uri, cls) {
  const box = el("div", {class: cls + " art"});
  if (art || uri) {
    const q = new URLSearchParams();
    if (art) q.set("u", art);
    if (uri) q.set("t", uri);
    const img = el("img", {alt: "", loading: "lazy", decoding: "async", src: "/api/art?" + q});
    img.addEventListener("error", () => img.remove());
    box.append(img);
  }
  return box;
}

/** Briefly marks a button as done. */
function flash(b) { b.classList.add("done"); setTimeout(() => b.classList.remove("done"), 900); }

/** A heart: filled once the album or track is in the streamer's favorites. [fav]: its id there, or null;
 *  [add]: what to send to /api/favorites/add; [changed](fav) after a click has worked. */
function heart(fav, add, e, changed) {
  const b = iconButton("heart", "", null, "icon heart");
  const show = (f) => {
    fav = f || null;
    b.classList.toggle("on", !!fav);
    b.setAttribute("aria-pressed", String(!!fav));
    const label = fav ? "Remove from favorites" : "Add to favorites";
    b.setAttribute("aria-label", label);
    b.title = label;
  };
  b.show = show;
  b.addEventListener("click", busy(b, async () => {
    e.textContent = "";
    try {
      const r = fav ? await api("/api/favorites/remove", {fav}) : await api("/api/favorites/add", add());
      show(fav ? null : r.added);
      if (changed) changed(fav);
    } catch (x) { fail(e, x); }
  }));
  show(fav);
  return b;
}

async function playItem(udn, id, mode, start, btn, box) {
  if (box) box.textContent = "";
  try {
    await api("/api/player/play", {udn, id, mode, start});
    if (btn) flash(btn);
  } catch (x) { if (box) fail(box, x); else throw x; }
}

// ------------------------------------------------------------------ Now playing + queue
pages.player = async () => {
  const e = err();
  const art = el("div", {class: "np-cover"});
  const title = el("div", {class: "np-title"});
  const sub = el("div", {class: "np-sub muted"});
  const qual = el("div", {class: "np-quality mono"});
  const bar = el("input", {type: "range", min: 0, max: 1, step: 1, value: 0, class: "np-bar", "aria-label": "Position"});
  const at = el("span", {class: "mono muted"}, "0:00");
  const len = el("span", {class: "mono muted"});
  const toggle = el("button", {class: "np-play", "aria-label": "Play"}, icon("play"));
  const control = (action, extra) => async () => {
    e.textContent = "";
    try { show(await api("/api/player", {action, ...extra})); } catch (x) { fail(e, x); }
  };
  const like = heart(null, () => ({playing: true}), e);
  const transport = el("div", {class: "np-transport"},
    iconButton("previous", "Previous", control("previous")), toggle, iconButton("next", "Next", control("next")));
  toggle.addEventListener("click", () => control(state && state.state === "Playing" ? "pause" : "play")());

  const qhead = el("div", {class: "row qhead"});
  const qlist = el("div", {class: "card qlist"});
  const queueBox = el("div", {}, h2("Queue"), qhead, qlist);

  page("", el("div", {class: "np"}, art,
    el("div", {class: "np-side"}, el("div", {class: "np-head"}, title, like), sub, qual,
      el("div", {class: "np-progress"}, bar, el("div", {class: "np-times"}, at, len)), transport, e)), queueBox);

  let state = null, base = 0, baseAt = 0, dragging = false, artKey = null, trackKey = null, queueAt = 0;

  function position() {
    if (!state) return 0;
    const run = state.state === "Playing" ? (Date.now() - baseAt) / 1000 : 0;
    return Math.min(base + run, state.duration || Infinity);
  }
  function tick() {
    if (!state || dragging) return;
    const p = position();
    bar.value = String(Math.floor(p));
    at.textContent = clock(p);
  }
  function show(s) {
    state = s;
    base = s.seconds || 0;
    baseAt = Date.now();
    const t = s.track || {};
    const other = s.source === "other";
    title.textContent = t.title || (other ? "Another app is playing" : s.queue ? "" : "Nothing playing");
    sub.textContent = [t.artist, t.album].filter(Boolean).join(" · ");
    qual.textContent = quality(t, s.state === "Playing" ? s.output : null);
    like.hidden = !t.uri;
    if (!like.disabled) like.show(s.fav);
    const key = (t.art || "") + "|" + (t.uri || "");
    if (key !== artKey) { artKey = key; art.replaceChildren(cover(t.art, t.uri, "np-art")); }
    bar.max = String(Math.max(1, s.duration || 0));
    bar.disabled = !s.duration;
    len.textContent = s.duration ? clock(s.duration) : "";
    const playing = s.state === "Playing" || s.state === "Buffering";
    toggle.replaceChildren(icon(playing ? "pause" : "play"));
    toggle.setAttribute("aria-label", playing ? "Pause" : "Play");
    tick();
    const tk = (t.uri || t.title || "") + "|" + s.queue;
    if (tk !== trackKey) { trackKey = tk; loadQueue(); }
  }

  bar.addEventListener("input", () => { dragging = true; at.textContent = clock(+bar.value); });
  bar.addEventListener("change", async () => {
    const want = +bar.value;
    try { show(await api("/api/player", {action: "seek", seconds: want})); } catch (x) { fail(e, x); }
    dragging = false;
  });

  async function loadQueue() {
    const asked = ++queueAt;
    let q;
    try { q = await api("/api/player/queue"); } catch (x) { return; }
    if (asked !== queueAt) return;
    const edit = (action, id) => async () => {
      try { drawQueue(await api("/api/player/queue", {action, id})); } catch (x) { fail(e, x); }
    };
    function drawQueue(q) {
      queueBox.hidden = !q.tracks.length;
      qhead.replaceChildren(el("span", {class: "mono muted"}, String(q.tracks.length)),
        el("span", {class: "end"}, confirmButton("Clear", edit("clear"))));
      qlist.replaceChildren(...q.tracks.map((t) => {
        const now = t.id === q.current;
        const r = el("div", {class: "row track" + (now ? " now" : ""), role: "button", tabindex: 0},
          cover(t.art, null, "thumb"),
          el("span", {class: "v"}, el("div", {class: "t"}, t.title || ""), t.artist ? el("div", {class: "muted s"}, t.artist) : null),
          el("span", {class: "end"}, now ? el("span", {class: "live"}, el("i"), el("i"), el("i"))
            : el("span", {class: "mono muted"}, seconds(t.duration) ? clock(seconds(t.duration)) : ""),
          iconButton("close", "Remove", (ev) => { ev.stopPropagation(); edit("remove", t.id)(); }, "icon small")));
        r.addEventListener("click", edit("jump", t.id));
        r.addEventListener("keydown", (ev) => { if (ev.key === "Enter") edit("jump", t.id)(); });
        return r;
      }));
      const now = qlist.querySelector(".now");
      // Open at the current track, scrolling only the list (not the page).
      if (now && !qlist.dataset.placed) { qlist.dataset.placed = "1"; qlist.scrollTop = Math.max(0, now.offsetTop - 2 * now.offsetHeight); }
    }
    drawQueue(q);
  }

  async function poll() {
    if (document.hidden) return;
    try { show(await api("/api/player")); e.textContent = ""; } catch (x) { fail(e, x); }
  }
  await poll();
  const polling = setInterval(poll, 2000);
  const ticking = setInterval(tick, 500);
  const wake = () => { if (!document.hidden) poll(); };
  document.addEventListener("visibilitychange", wake);
  leave = () => { clearInterval(polling); clearInterval(ticking); document.removeEventListener("visibilitychange", wake); };
};

// ------------------------------------------------------------------ libraries
let musicSeq = 0;

pages.music = async (params) => {
  const mine = ++musicSeq;
  if (params.get("fav")) return favorites(mine);
  const udn = params.get("u");
  if (!udn) return libraries(mine);
  return folder(mine, udn, params.get("id") || "0");
};

const musicLink = (udn, id) => "#music?" + new URLSearchParams(id ? {u: udn, id} : {u: udn});

async function libraries(mine) {
  const e = err();
  const box = el("div", {class: "card"});
  const results = el("div");
  const search = el("input", {type: "search", placeholder: "Search", autocomplete: "off", class: "search", "aria-label": "Search the library"});
  let pending = null, asked = 0;
  search.addEventListener("input", () => {
    clearTimeout(pending);
    pending = setTimeout(async () => {
      const q = search.value.trim();
      const n = ++asked;
      if (!q) { results.replaceChildren(); box.hidden = false; return; }
      try {
        const r = await api("/api/music/search?" + new URLSearchParams({q}));
        if (n === asked && mine === musicSeq) { box.hidden = true; results.replaceChildren(...found(r, e)); }
      } catch (x) { fail(e, x); }
    }, 250);
  });
  page("", search, e, box, results);
  search.focus({preventScroll: true});
  const libs = (await api("/api/libraries")).libraries.filter((l) => !l.offline && l.udn);
  if (mine !== musicSeq) return;
  const favs = el("a", {class: "row link", href: "#music?fav=1"}, el("span", {class: "v"}, "Favorites"), el("span", {class: "end muted"}, "›"));
  box.replaceChildren(favs, ...libs.map((l) => el("a", {class: "row link", href: musicLink(l.udn)},
    el("span", {class: "v"}, l.name), el("span", {class: "end muted"}, "›"))));
  if (!libs.length) box.replaceChildren(favs, row("Libraries", "None found"));
}

function found(r, e) {
  const out = [];
  for (const lib of r.libraries) {
    if (lib.albums.length) out.push(h2("Albums"), el("div", {class: "card"}, ...lib.albums.map((a) => folderRow(lib.udn, a))));
    if (lib.artists.length) out.push(h2("Artists"), el("div", {class: "card"}, ...lib.artists.map((a) => folderRow(lib.udn, a))));
    if (lib.tracks.length) out.push(h2("Tracks"), el("div", {class: "card"}, ...lib.tracks.map((t) => trackRow(lib.udn, t, {e}))));
  }
  return out.length ? out : [el("div", {class: "muted pad"}, "No matches")];
}

function folderRow(udn, f) {
  const album = f.kind === "album";
  return el("a", {class: "row link", href: musicLink(udn, f.id)},
    album || f.art ? cover(f.art, null, "thumb") : null,
    el("span", {class: "v"}, el("div", {class: "t"}, f.title), album && f.artist ? el("div", {class: "muted s"}, f.artist) : null),
    el("span", {class: "end muted"}, "›"));
}

/** A track. [album]: the folder it's in, so a tap plays the folder from this track; else a tap opens its actions. */
function trackRow(udn, t, {album, numbered, e}) {
  const actions = el("div", {class: "actions", hidden: true});
  const tap = el("div", {class: "row track", role: "button", tabindex: 0},
    numbered ? el("span", {class: "num mono muted"}, t.track || "") : cover(t.art, null, "thumb"),
    el("span", {class: "v"}, el("div", {class: "t"}, t.title),
      !numbered && (t.artist || t.album) ? el("div", {class: "muted s"}, [t.artist, t.album].filter(Boolean).join(" · ")) : null),
    el("span", {class: "end"}, el("span", {class: "mono muted"}, seconds(t.duration) ? clock(seconds(t.duration)) : ""),
      iconButton("more", "More", (ev) => { ev.stopPropagation(); actions.hidden = !actions.hidden; }, "icon small")));
  const play = (b) => album ? playItem(udn, album, "replace", t.id, b, e) : playItem(udn, t.id, "replace", null, b, e);
  for (const [label, run] of [["Play", play], ["Play next", (b) => playItem(udn, t.id, "next", null, b, e)],
                              ["Add to queue", (b) => playItem(udn, t.id, "end", null, b, e)]]) {
    const b = el("button", {}, label);
    b.addEventListener("click", busy(b, () => run(b)));
    actions.append(b);
  }
  actions.append(heart(t.fav, () => ({udn, item: t}), e, (fav) => { t.fav = fav; }));
  const go = () => album ? play(tap) : (actions.hidden = !actions.hidden);
  tap.addEventListener("click", go);
  tap.addEventListener("keydown", (ev) => { if (ev.key === "Enter") go(); });
  return el("div", {class: "trackwrap"}, tap, actions);
}

const oneAlbum = (ts) => ts.every((t) => t.album === ts[0].album);

// ------------------------------------------------------------------ favorites
/** This streamer's favorite albums and tracks. Edit shows a handle to drag each by, and × to take it out. */
async function favorites(mine) {
  const e = err();
  const box = el("div");
  const edit = el("button", {}, "Edit");
  let list = [], editing = false;
  page("", el("a", {class: "crumb", href: "#music"}, icon("back"), el("span", {}, "Music")),
    el("div", {class: "favhead"}, el("h1", {}, "Favorites"), edit), e, box);
  const show = (r) => { list = r.favorites; draw(); };
  const change = async (path, body) => {
    e.textContent = "";
    try { show(await api("/api/favorites/" + path, body)); } catch (x) {
      fail(e, x);
      try { show(await api("/api/favorites")); } catch { /* the first error says it */ }
    }
  };
  edit.addEventListener("click", () => { editing = !editing; edit.textContent = editing ? "Done" : "Edit"; draw(); });

  const play = (f, mode, b) => async () => {
    e.textContent = "";
    try { await api("/api/favorites/play", {fav: f.fav, mode}); if (b) flash(b); } catch (x) { fail(e, x); }
  };
  function entry(f) {
    const album = f.kind === "album";
    // Dropbox plays only from a phone signed in to it.
    const usable = f.available && f.source !== "dropbox";
    const sub = [f.artist, album ? null : f.album].filter(Boolean).join(" · ") || (f.source === "dropbox" ? "Dropbox" : "");
    const text = el("span", {class: "v"}, el("div", {class: "t"}, f.title), sub ? el("div", {class: "muted s"}, sub) : null);
    const cls = "row track" + (usable ? "" : " off");
    if (editing) {
      const grip = el("span", {class: "grip", "aria-hidden": "true"}, icon("drag"));
      const r = el("div", {class: cls + " editing"}, grip, cover(f.art, null, "thumb"), text,
        el("span", {class: "end"}, iconButton("close", "Remove", () => change("remove", {fav: f.fav}), "icon small")));
      r.dataset.fav = f.fav;
      grip.addEventListener("pointerdown", (ev) => drag(ev, r, grip));
      return r;
    }
    if (!usable) return el("div", {class: cls}, cover(f.art, null, "thumb"), text);
    if (album) return el("a", {class: "row link", href: musicLink(f.udn, f.id)}, cover(f.art, null, "thumb"), text,
      el("span", {class: "end muted"}, "›"));
    const actions = el("div", {class: "actions", hidden: true});
    for (const [label, mode] of [["Play", "replace"], ["Play next", "next"], ["Add to queue", "end"]]) {
      const b = el("button", {}, label);
      b.addEventListener("click", busy(b, play(f, mode, b)));
      actions.append(b);
    }
    const len = seconds((f.res || {}).duration);
    const tap = el("div", {class: cls, role: "button", tabindex: 0}, cover(f.art, null, "thumb"), text,
      el("span", {class: "end"}, el("span", {class: "mono muted"}, len ? clock(len) : ""),
        iconButton("more", "More", (ev) => { ev.stopPropagation(); actions.hidden = !actions.hidden; }, "icon small")));
    const go = play(f, "replace");
    tap.addEventListener("click", go);
    tap.addEventListener("keydown", (ev) => { if (ev.key === "Enter" && ev.target === tap) go(); });
    return el("div", {class: "trackwrap"}, tap, actions);
  }
  /** Moves a row with the pointer (mouse or finger) within its own list; saved when let go. */
  function drag(ev, r, grip) {
    if (ev.button) return;
    ev.preventDefault();
    const from = r.nextElementSibling;
    grip.setPointerCapture(ev.pointerId);
    r.classList.add("dragging");
    const over = (m) => {
      const prev = r.previousElementSibling, next = r.nextElementSibling;
      if (prev && m.clientY < prev.getBoundingClientRect().top + prev.offsetHeight / 2) r.after(prev);
      else if (next && m.clientY > next.getBoundingClientRect().top + next.offsetHeight / 2) r.before(next);
      if (m.clientY < 60) window.scrollBy(0, -12);
      else if (m.clientY > window.innerHeight - 60) window.scrollBy(0, 12);
    };
    const done = (u) => {
      grip.removeEventListener("pointermove", over);
      grip.removeEventListener("pointerup", done);
      grip.removeEventListener("pointercancel", done);
      r.classList.remove("dragging");
      if (u.type === "pointercancel") return draw();
      const next = r.nextElementSibling;
      if (next !== from) change("move", {fav: r.dataset.fav, before: next ? next.dataset.fav : null});
    };
    grip.addEventListener("pointermove", over);
    grip.addEventListener("pointerup", done);
    grip.addEventListener("pointercancel", done);
  }
  function draw() {
    edit.hidden = !list.length && !editing;
    const part = (title, kind) => {
      const of = list.filter((f) => f.kind === kind);
      return of.length ? [h2(title), el("div", {class: "card"}, ...of.map(entry))] : [];
    };
    box.replaceChildren(...part("Albums", "album"), ...part("Tracks", "track"));
    if (!list.length) box.append(el("div", {class: "muted pad"}, "No favorites"));
  }
  const r = await api("/api/favorites");
  if (mine === musicSeq) show(r);
}

async function folder(mine, udn, id) {
  const e = err();
  const list = el("div", {class: "card"});
  const head = el("div");
  const back = el("a", {class: "crumb", href: "#music"}, icon("back"), el("span"));
  const sub = el("div");
  page("", back, head, e, sub, list);
  let b = await api("/api/music/browse?" + new URLSearchParams({udn, id}));
  if (mine !== musicSeq) return;
  back.lastChild.textContent = id === "0" ? "Music" : b.library;
  back.href = id === "0" ? "#music" : musicLink(udn, b.parent || "0");
  const tracks = () => b.items.filter((i) => !i.container);
  const draw = () => {
    const ts = tracks();
    const numbered = ts.length > 0 && oneAlbum(ts);
    list.hidden = !b.items.length;
    // A Qobuz artist: upmpdcli lists its Similar Artists link above the albums, where it reads as their heading.
    const similar = b.items.filter((i) => i.container && /\/artist\/[^/]+\/similar$/.test(i.id));
    const rest = b.items.filter((i) => !similar.includes(i));
    const artist = similar.length > 0 && rest.length > 0;
    sub.replaceChildren(...(artist ? [h2("Albums")] : []));
    list.replaceChildren(...(artist ? rest.concat(similar) : b.items).map((i) => i.container ? folderRow(udn, i)
      : trackRow(udn, i, {album: id, numbered, e})));
    if (b.items.length < b.total) {
      const more = el("button", {}, "More");
      more.addEventListener("click", busy(more, async () => {
        try {
          const next = await api("/api/music/browse?" + new URLSearchParams({udn, id, start: b.items.length}));
          b = {...b, items: b.items.concat(next.items), total: next.total};
          draw();
        } catch (x) { fail(e, x); }
      }));
      list.append(el("div", {class: "row"}, el("span", {class: "end"}, more)));
    }
  };
  if (id !== "0" && tracks().length) {
    const ts = tracks();
    const first = ts.find((t) => t.art) || {};
    const pill = (label, mode, cls) => {
      const p = el("button", {class: cls}, label);
      p.addEventListener("click", busy(p, () => playItem(udn, id, mode, null, p, e)));
      return p;
    };
    head.replaceChildren(el("div", {class: "album"}, cover(first.art, null, "album-art"),
      el("div", {class: "album-side"}, el("div", {class: "np-title"}, b.title),
        el("div", {class: "muted"}, ts.find((t) => t.artist)?.artist || ""),
        el("div", {class: "np-quality mono"}, quality(ts[0])),
        el("div", {class: "pills"}, pill("Play", "replace", "primary"), pill("Next", "next"), pill("Queue", "end"),
          oneAlbum(ts) ? heart(b.fav, () => ({udn, item: {kind: "album", id, title: b.title, art: first.art,
            artist: ts.find((t) => t.artist)?.artist}}), e) : null))));
  } else {
    head.replaceChildren(el("h1", {}, b.title));
  }
  draw();
}
