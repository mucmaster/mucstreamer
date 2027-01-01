"use strict";
// The record that stands in for a cover on the Player page: the HDMI screen's 45 (mucstream_display.py:
// record_disc, record_art, label_wave), drawn the same way on a canvas. Its label is printed with the
// streamer's live figures (/api/player/label, already laid out in lines and coloured), and the logo's line
// moves on it. Figures are asked for only while the record shows.
// The numbers below are the HDMI screen's own; tests/test_web_player.py checks they stay the same.

const REC = {
  RADIUS: 0.6, WORDMARK_Y: -74, WAVE_Y: -47, WAVE_W: 124,   // label units: its radius is 100
  VINYL: "rgb(14,14,15)",
  LABEL: {PAPER: "rgb(122,72,52)", RING: "rgb(110,64,46)", INK: "rgb(238,228,212)", FAINT: "rgb(214,190,168)", MARK: "rgb(238,228,212)"},
  // Nothing to play: purple, MUCstreamer in the logo's red, the rest gold.
  IDLE: {PAPER: "rgb(50,16,80)", RING: "rgb(64,28,98)", INK: "rgb(214,174,96)", FAINT: "rgb(178,144,84)", MARK: "rgb(192,24,42)"},
  MID: 470.5, BITS: [10, 286], BIT_W: 27.6, BIT_AMP: 41, STROKE: 8, END: 1268, JOIN: 30, SWING: 0.06,
  BIT_RATE: 2, CARRIER_HZ: 1.2,
  ENV: [6, 25, 32, 38, 47, 61, 71, 90, 122, 128, 129, 129, 78, 77, 45, 30, 25, 19, 26, 48, 51, 91, 100,
    121, 121, 113, 96, 65, 56, 48, 40, 35, 25, 20, 14, 10, 6, 5, 3, 2, 2, 1, 1, 1, 1, 1, 1, 1, 1, 1],
  HALVES: [306, 326, 345, 366, 388, 412, 436, 463, 490, 520, 552, 586, 622, 658, 693, 726, 757, 786, 816,
    844, 871, 896, 920],
};
const LABEL_EVERY = 2000;   // ms between looks at the label's figures

/** 8 bits a character, most significant first. */
function phraseBits(phrase) {
  const out = [];
  for (const ch of phrase) {
    const c = ch.codePointAt(0) < 256 ? ch.codePointAt(0) : 63;
    for (let i = 7; i >= 0; i--) out.push((c >> i) & 1);
  }
  return out.length ? out : [0, 1];
}

function logoPhase(x) {
  const h = REC.HALVES, n = h.length - 1;
  if (x <= h[0]) return Math.PI * (x - h[0]) / (h[1] - h[0]);
  for (let i = 0; i < n; i++) if (x <= h[i + 1]) return Math.PI * (i + (x - h[i]) / (h[i + 1] - h[i]));
  return Math.PI * (n + (x - h[n]) / (h[n] - h[n - 1]));
}

/** The logo's line at [t] seconds, in the logo's own pixels: the phrase's bits streaming right into the analogue part. */
function logoLine(bits, t) {
  const [b0, b1] = REC.BITS, n = bits.length, sent = t * REC.BIT_RATE, j0 = Math.floor(sent);
  const level = (j) => (bits[((j % n) + n) % n] ? -REC.BIT_AMP : REC.BIT_AMP);
  const pts = [];
  for (let j = j0; ; j++) {
    const xr = b1 - (j - sent) * REC.BIT_W;
    if (xr <= b0) break;
    pts.push([Math.min(xr, b1), REC.MID + level(j)], [Math.max(b0, xr - REC.BIT_W), REC.MID + level(j)]);
  }
  pts.reverse();
  const u = Math.min(1, (sent - j0) / REC.BIT_RATE / REC.SWING);
  const start = level(j0 - 1) + (level(j0) - level(j0 - 1)) * u * u * (3 - 2 * u);
  const ph = 2 * Math.PI * REC.CARRIER_HZ * t;
  pts.push([b1, REC.MID + start]);
  for (let x = b1 + 2; x <= REC.END; x += 3) {
    const k = (x - b1) / 20, i = Math.min(Math.floor(k), REC.ENV.length - 2);
    const env = REC.ENV[i] + (REC.ENV[i + 1] - REC.ENV[i]) * Math.min(1, k - i);
    const join = Math.max(0, 1 - (x - b1) / REC.JOIN) ** 2;
    pts.push([x, REC.MID + start * join - env * Math.sin(logoPhase(x) - ph)]);
  }
  return pts;
}

/** The record without its printing, [side] pixels across: vinyl, grooves, sheen, the label's paper, the hole. */
function recordDisc(side, look) {
  const c = document.createElement("canvas");
  c.width = c.height = side;
  const g = c.getContext("2d");
  const n = side * 2, r0 = side;   // laid out at twice the size, as the screen's
  g.scale(0.5, 0.5);
  const disc = (r, fill) => { g.fillStyle = fill; g.beginPath(); g.arc(r0, r0, r, 0, 7); g.fill(); };
  const ring = (r, colour, w) => { g.strokeStyle = colour; g.lineWidth = w; g.beginPath(); g.arc(r0, r0, r, 0, 7); g.stroke(); };
  let seed = 4;
  const rnd = () => (seed = (seed * 48271) % 2147483647) / 2147483647;
  disc(r0, REC.VINYL);
  const step = Math.max(2, Math.floor(n / 360));
  for (let r = r0 * 0.98; r > r0 * (REC.RADIUS + 0.02); r -= step * (rnd() < 1 / 3 ? 1.5 : 1)) {   // the grooves, a little uneven
    const v = 24 - 5 + Math.floor(rnd() * 12);
    ring(r, `rgb(${v},${v},${v + 1})`, 1);
  }
  for (const f of [0.99, 0.9, REC.RADIUS + 0.015]) ring(r0 * f, "rgb(34,34,36)", Math.max(1, Math.floor(n / 400)));
  for (const [centre, peak] of [[217, 30], [37, 20]]) {   // light catching the grooves on two sides
    for (let a = -40; a <= 40; a += 2) {
      const a0 = (centre + a) * Math.PI / 180;
      g.fillStyle = `rgba(255,255,255,${peak * Math.exp(-((a / 16) ** 2)) / 255})`;
      g.beginPath();
      g.moveTo(r0, r0);
      g.arc(r0, r0, r0, a0, a0 + Math.PI / 90);
      g.fill();
    }
  }
  const lr = r0 * REC.RADIUS;
  disc(lr, look.PAPER);
  ring(lr * 0.64, look.RING, Math.max(1, Math.floor(n / 500)));   // the pressing ring
  disc(lr * 0.075, "#000");
  return c;
}

/** Prints the label's [lines] on the record [g], [side] pixels across, in the colours of [look]. */
function printLabel(g, side, lines, look) {
  const c = side / 2, u = c * REC.RADIUS / 100;
  const font = (weight, size, family = "Inter") => { g.font = `${weight} ${size * u}px "${family}"`; };
  const middle = () => { const m = g.measureText("x"); return (m.fontBoundingBoxAscent - m.fontBoundingBoxDescent) / 2; };
  g.textBaseline = "alphabetic";
  function put(segs, x, y, colour = look.INK) {   // pieces centred on (x, y) label units; a dot goes before its piece
    const gap = 7 * u, base = c + y * u + middle();
    const widths = segs.map(([text]) => g.measureText(text).width);
    let px = c + x * u - segs.reduce((w, s, i) => w + widths[i] + (s[2] ? gap : 0), 0) / 2;
    segs.forEach(([text, col, dot], i) => {
      if (dot) {
        g.fillStyle = dot;
        g.beginPath();
        g.arc(px + 2.6 * u, c + y * u, 2.6 * u, 0, 7);
        g.fill();
        px += gap;
      }
      g.fillStyle = col || colour;
      g.fillText(text, px, base);
      px += widths[i];
    });
  }
  font(400, 11, "Archivo Black");
  put([["MUCstreamer", look.MARK]], 0, REC.WORDMARK_Y);
  if (!lines) return;
  font(500, 8);
  for (const [col, x] of [[lines.left, -60], [lines.right, 60]]) col.forEach((s, i) => put(s, x, 24 - (col.length - 1 - i) * 10.5));
  font(600, 12);
  put([[lines.title]], 0, 34);
  font(400, 7.4);
  put([[lines.sub]], 0, 46, look.FAINT);
  font(600, 8.6);
  put(lines.net, 0, 57);
  font(400, 6.6);
  put(lines.link, 0, 67, look.FAINT);
  // the small print round the bottom of the rim, reading left to right
  font(400, 5.2);
  const rr = 93.5 * u, m = middle();
  const glyphs = lines.rim.flatMap(([text, col]) => [...text].map((ch) => [ch, col || look.FAINT, g.measureText(ch).width]));
  let a = Math.PI / 2 + glyphs.reduce((w, x) => w + x[2], 0) / rr / 2;
  for (const [ch, col, w] of glyphs) {
    const mid = a - w / 2 / rr;
    g.save();
    g.translate(c + rr * Math.cos(mid), c + rr * Math.sin(mid));
    g.rotate(mid - Math.PI / 2);
    g.fillStyle = col;
    g.fillText(ch, -w / 2, m);
    g.restore();
    a -= w / rr;
  }
}

/** What a screen reader says for the label. */
function labelText(l) {
  const say = (segs) => segs.map((s) => s[0]).join("");
  return ["MUCstreamer", l.title, ...l.left.map(say), ...l.right.map(say), say(l.net), say(l.link), say(l.rim)].join(", ");
}

/** The record: {node, run(on, idle), nextPhrase()}; [idle]: the purple one. It draws and asks for its figures only while it runs. */
function record() {
  const canvas = el("canvas", {class: "np-record", role: "img", "aria-label": "MUCstreamer"});
  let lines = null, phrases = ["music"], phrase = -1, bits = [0, 1];
  let base = null, printed = null, disc = null, on = false, frame = 0, timer = 0, turn = 0, idle = false;

  /** The disc and its printing, drawn again only when the figures or the size change. */
  function press(side, look) {
    if (!disc || disc.width !== side) { disc = recordDisc(side, look); base = null; }
    if (base && printed === lines) return;
    if (!base) { base = document.createElement("canvas"); base.width = base.height = side; }
    const g = base.getContext("2d");
    g.clearRect(0, 0, side, side);
    g.drawImage(disc, 0, 0);
    printLabel(g, side, lines, look);
    printed = lines;
  }
  function draw(ms) {
    if (!on) return;
    frame = requestAnimationFrame(draw);
    const side = Math.round(canvas.clientWidth * (window.devicePixelRatio || 1));
    if (!side) return;
    if (canvas.width !== side) canvas.width = canvas.height = side;
    const look = idle ? REC.IDLE : REC.LABEL;
    press(side, look);
    const g = canvas.getContext("2d");
    g.clearRect(0, 0, side, side);
    g.drawImage(base, 0, 0);
    const c = side / 2, u = c * REC.RADIUS / 100, f = REC.WAVE_W * u / (REC.END - REC.BITS[0]);
    g.strokeStyle = look.INK;
    g.lineWidth = Math.max(1, REC.STROKE * f);
    g.lineJoin = "round";
    g.beginPath();
    for (const [x, y] of logoLine(bits, ms / 1000)) g.lineTo(c - REC.WAVE_W * u / 2 + (x - REC.BITS[0]) * f, c + REC.WAVE_Y * u + (y - REC.MID) * f);
    g.stroke();
  }
  async function ask(mine) {   // [mine]: this run's turn; an answer to an earlier run doesn't start a second loop
    let wait = LABEL_EVERY;
    if (!document.hidden) {
      try {
        const r = await api("/api/player/label" + (idle ? "?idle=1" : ""));
        if (mine !== turn) return;   // asked in the other label's colours
        if (!lines) wait = 1200;   // the network's figures come a second after the first look
        if (JSON.stringify(r.lines) !== JSON.stringify(lines)) {
          lines = r.lines;
          canvas.setAttribute("aria-label", labelText(lines));
        }
        phrases = r.phrases;
        spell();
      } catch (x) { /* the page's own poll says what is wrong; the label keeps its last figures */ }
    }
    if (on && mine === turn) timer = setTimeout(ask, wait, mine);
  }
  function spell() { bits = phraseBits(phrases[Math.max(0, phrase) % phrases.length]); }

  return {
    node: canvas,
    nextPhrase() { phrase++; spell(); },
    run(want, wantIdle = false) {
      if (want === on && (!want || wantIdle === idle)) return;
      if (wantIdle !== idle) { idle = wantIdle; disc = lines = null; }
      on = want;
      turn++;
      cancelAnimationFrame(frame);
      clearTimeout(timer);
      if (!on) return;
      // A canvas doesn't wait for its fonts: load them, then print again.
      Promise.all(["400 9px 'Archivo Black'", "400 9px Inter", "500 9px Inter", "600 9px Inter"].map((f) => document.fonts.load(f)))
        .then(() => { base = null; }, () => {});
      frame = requestAnimationFrame(draw);
      ask(turn);
    },
  };
}
