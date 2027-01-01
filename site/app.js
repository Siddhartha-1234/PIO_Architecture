// SPDX-License-Identifier: Apache-2.0
// The player. All times are clocks of the chip. Nothing here is animated by hand: every flash, level and program line comes from the files in data/.
"use strict";
const $ = id => document.getElementById(id), GIT = "https://github.com/Siddhartha-1234/PIO_Architecture/blob/main/";
const calm = matchMedia("(prefers-reduced-motion: reduce)").matches;
const M = window.MAP, names = Object.keys(M.blocks);
const INK = "#fff6fb", BACK = [42, 10, 53], LIT = "#ffcb1f", REAL = "#ff7aa2";   // the colours of the page, as in style.css
for (const [b, c] of Object.entries({ sm0: "#5f9dff", sm1: "#2fd0c8", line: "#a98bff", queues: "#e0c84f", memory: "#9fb0cc", guards: "#ff4f93", packet: "#ff7a3d", timers: "#45c46b", shifters: "#a5e283",
  tables: "#35cdf0", events: "#ff9cc0", route: "#cfa577", counters: "#ffb347", compare: "#dd5f8f", stream: "#d49bff", pins: "#efe4f5", host: "#9a8cb5" })) M.blocks[b].color = c;

function numbers(text) {                                     // base64 of numbers in groups of 7 bits
  const s = atob(text), out = [];
  for (let i = 0, n = 0, k = 0; i < s.length; i++) {
    const c = s.charCodeAt(i);
    n += (c & 127) * 2 ** k;
    if (c > 127) k += 7; else { out.push(n); n = 0; k = 0; }
  }
  return out;
}

// ---- the layout
const cells = {}, regs = [];
for (const b of names) {
  const v = M.cells[b] ? numbers(M.cells[b]) : [], out = [];
  for (let i = 0, r = 0, x = 0; i < v.length; i += 3) {
    if (v[i]) { r += v[i]; x = 0; }
    x += v[i + 1];
    out.push([x * M.site, M.rows[r] * M.row, v[i + 2] * M.site, M.row]);
  }
  cells[b] = out;
}
{ const v = numbers(M.regs);
  for (let i = 0; i < v.length; i += 4) regs.push([v[i] * M.site, M.rows[v[i + 1]] * M.row, v[i + 2] * M.site, M.row, names[v[i + 3]]]); }
for (const r of M.ram) regs.push([...r, "memory"]);

const tint = (c, a) => "#" + [1, 3, 5].map(i => Math.round(BACK[(i - 1) / 2] + (parseInt(c.slice(i, i + 2), 16) - BACK[(i - 1) / 2]) * a).toString(16).padStart(2, "0")).join("");
let view = [0, 0, ...M.size], goal = view, chosen = null;    // the visible part of the chip, in um

function fit(canvas) {
  const d = Math.min(devicePixelRatio || 1, 2), w = canvas.clientWidth, h = canvas.clientHeight, c = canvas.getContext("2d");
  if (canvas.width !== Math.round(w * d) || canvas.height !== Math.round(h * d)) { canvas.width = Math.round(w * d); canvas.height = Math.round(h * d); }
  c.setTransform(d, 0, 0, d, 0, 0);
  c.clearRect(0, 0, w, h);
  return [c, w, h];
}

function drawCells() {
  const [c, w] = fit($("cells")), k = w / view[2];
  for (const b of names) {
    c.fillStyle = tint(M.blocks[b].color, chosen === b ? .62 : chosen ? .18 : .5);
    for (const [x, y, dx, dy] of cells[b]) {
      const px = (x - view[0]) * k, py = (y - view[1]) * k;
      if (px < w && py < w && px + dx * k > 0 && py + dy * k > 0) c.fillRect(px, py, Math.max(dx * k, .6), dy * k * .92);
    }
  }
  c.fillStyle = tint(M.blocks.memory.color, chosen === "memory" ? .62 : chosen ? .18 : .5);
  for (const [x, y, dx, dy] of M.ram) c.fillRect((x - view[0]) * k, (y - view[1]) * k, dx * k, dy * k);
  for (const l of $("labels").children) {
    const at = M.blocks[l.dataset.b].at;
    const half = l.offsetWidth / 2;
    l.style.left = Math.max(half, Math.min(w - half, (at[0] * M.size[0] - view[0]) * k)) + "px";
    l.style.top = (at[1] * M.size[1] - view[1]) * k + "px";
  }
}

const heat = new Float32Array(regs.length);
function drawFlash() {
  const [c, w] = fit($("flash")), k = w / view[2];
  for (const b of names) {
    c.fillStyle = M.blocks[b].color;
    for (let i = 0; i < regs.length; i++) {
      const r = regs[i];
      if (heat[i] < .03 || r[4] !== b) continue;
      c.globalAlpha = i >= M.n ? heat[i] * .3 : Math.min(1, heat[i]);
      const grow = i >= M.n ? 0 : 1.3;
      c.fillRect((r[0] - view[0]) * k - grow, (r[1] - view[1]) * k - grow, r[2] * k + 2 * grow, r[3] * k + 2 * grow);
    }
  }
  c.globalAlpha = 1;
}

function area(b) {                                           // where most of a block is
  const v = b === "memory" ? M.ram : cells[b], mid = i => v.map(r => r[i]).sort((p, q) => p - q);
  const xs = mid(0), ys = mid(1), q = (a, f) => a[Math.floor((a.length - 1) * f)];
  const e = b === "memory" ? 0 : .06;
  let x0 = q(xs, e) - 40, x1 = q(xs, 1 - e) + (b === "memory" ? 280 : 50), y0 = q(ys, e) - 30, y1 = q(ys, 1 - e) + 70;
  const ratio = M.size[0] / M.size[1], w = Math.min(M.size[0], Math.max(x1 - x0, (y1 - y0) * ratio, 420)), h = w / ratio;
  const clip = (v, most) => Math.max(0, Math.min(most, v));
  return [clip((x0 + x1 - w) / 2, M.size[0] - w), clip((y0 + y1 - h) / 2, M.size[1] - h), w, h];
}

let zooming = 0;
function zoom() {
  cancelAnimationFrame(zooming);
  const from = view, start = performance.now();
  (function go(t) {
    const p = calm ? 1 : Math.min(1, (t - start) / 420), e = 1 - (1 - p) ** 3;
    view = goal.map((g, i) => from[i] + (g - from[i]) * e);
    drawCells(); drawFlash();
    if (p < 1) zooming = requestAnimationFrame(go);
  })(start);
}

function choose(b, quiet) {
  chosen = b;
  goal = b ? area(b) : [0, 0, ...M.size];
  $("whole").hidden = !b;
  $("labels").classList.toggle("near", !!b);
  for (const l of $("labels").children) l.setAttribute("aria-pressed", l.dataset.b === b);
  zoom(); side();
  if (!quiet) history.replaceState(null, "", b ? "#part=" + b : R ? "#play=" + R.name : "#");
}

// ---- a recording
let R = null, at = 0, playing = false, last = 0, part = 0, seen = false, resume = !calm;   // seen: the player is on the screen

function prepare(r) {
  if (r.ready) return;
  const v = numbers(r.flash);
  r.at = new Uint32Array(r.clocks + 1);
  r.list = [];
  r.work = Object.fromEntries(names.map(n => [n, 0]));
  for (let i = 0, k = 0; k < r.clocks; k++) {
    r.at[k] = r.list.length;
    let n = v[i++], id = 0;
    while (n--) { id += v[i++]; r.list.push(id); r.work[regs[id][4]]++; }
    r.at[k + 1] = r.list.length;
  }
  r.ready = true;
}

function value(list, t) {                                    // [[clock, value], ...]: the value at clock t, and since when
  let a = 0, b = list.length - 1;
  while (a < b) { const m = a + b + 1 >> 1; if (list[m][0] <= t) a = m; else b = m - 1; }
  return list[a];
}

function load(name) {
  const have = window.REC && window.REC[name];
  if (have) return show(have);
  const s = document.createElement("script");
  s.src = `data/${name}.js`;
  s.onload = () => show(window.REC[name]);
  s.onerror = () => { $("about").textContent = `The file data/${name}.js did not load. Reload the page to try again.`; };
  document.head.append(s);
}

function show(r) {
  prepare(r);
  R = r; at = r.start; part = 0; heat.fill(0);
  for (const t of $("tabs").children) t.setAttribute("aria-selected", t.dataset.r === r.name);
  $("seek").max = r.clocks - 1;
  $("next").hidden = !Object.keys(r.sm).length;
  $("speed").value = Math.round(Math.log(r.speed / 2) / Math.log(20000 / 2) * 100);
  $("about").replaceChildren(document.createTextNode(r.text + " "), foot(r));
  chosen ? side() : choose(null, true);
  if (seen) play(!calm); else resume = !calm;
  draw(true);
}

function foot(r) {
  const s = document.createElement("span");
  s.className = "soft";
  s.textContent = `Simulation of the finished layout's netlist, ${r.clocks.toLocaleString("en")} clocks at 60 MHz, about ${Math.round(r.per_clock)} registers change in each. ${r.result ? "Result: " + r.result + "." : ""}`;
  if (r.board) s.textContent += ` The red signals were measured on the FPGA board on ${new Date(r.board.day).toLocaleDateString("en-GB", { day: "numeric", month: "long", year: "numeric" })} and laid on the same time axis.`;
  return s;
}

const rate = () => 2 * (20000 / 2) ** ($("speed").value / 100);

function play(on) {
  playing = on;
  $("play").textContent = on ? "Pause" : "Play";
  last = performance.now();
  if (on) requestAnimationFrame(frame);
}

function light(k, amount) { for (let i = R.at[k]; i < R.at[k + 1]; i++) heat[R.list[i]] = Math.max(heat[R.list[i]], amount); }

function frame(t) {
  if (!playing) return;
  const dt = Math.min(100, t - last);
  last = t;
  const fade = Math.exp(-dt / Math.max(90, 700 / rate()));
  for (let i = 0; i < heat.length; i++) heat[i] *= fade;
  part += dt / 1000 * rate();
  const n = Math.floor(part);
  part -= n;
  const many = n > 40 ? 40 / n : 1;                          // thousands of clocks in one picture would light everything
  for (let i = 0; i < n && at < R.clocks - 1; i++) { at++; if (many === 1 || i % Math.ceil(1 / many) === 0) light(at, 1); }
  if (n) draw(false); else drawFlash();
  if (at >= R.clocks - 1) return play(false);
  requestAnimationFrame(frame);
}

function go(k) {
  resume = false;
  play(false);
  at = Math.max(0, Math.min(R.clocks - 1, k));
  heat.fill(0);
  light(at, 1);
  draw(true);
}

function nextInstruction() {
  let best = R.clocks - 1;
  for (const s of Object.values(R.sm)) { const e = s.pc.find(p => p[0] > at); if (e) best = Math.min(best, e[0]); }
  go(best);
}

function draw() {
  if (!R) return;
  drawFlash(); drawWave(); drawSide();
  $("seek").value = at;
  $("where").textContent = `${(at * R.ns / 1000).toFixed(2)} µs, clock ${at.toLocaleString("en")}`;
  const now = new Set();
  for (let i = 0; i < regs.length; i++) if (heat[i] > .25) now.add(regs[i][4]);
  for (const l of $("labels").children) l.classList.toggle("on", now.has(l.dataset.b));
}

// ---- the signals
function drawWave() {
  const board = R.board ? R.board.lanes : [], rows = R.lanes.length + board.length + Object.keys(R.sm).length + (R.marks.length ? 1 : 0), tall = 34;
  $("wave").style.height = rows * tall + 6 + "px";
  const [c, w, h] = fit($("wave")), span = R.span || 96, left = 96, k = (w - left) / span, start = at - span * .45, X = t => left + (t - start) * k;
  const mono = "11px Martian, Consolas, monospace", read = "14px Reader, sans-serif", ink = INK;
  c.textBaseline = "middle";
  c.fillStyle = LIT;
  c.globalAlpha = .38;
  c.fillRect(X(at), 0, Math.max(k, 2), h);
  c.globalAlpha = 1;
  let y = 0;
  const label = (text, real) => { c.clearRect(0, y, left - 6, tall); c.fillStyle = real ? REAL : ink; c.font = mono; c.fillText(text, 0, y + tall / 2); };
  const boxes = (list, fill) => {                            // [from, to, text]
    c.font = read;
    for (const [a, b, text, on] of list) {
      if (b < start || a > start + span) continue;
      const x0 = Math.max(X(a), left), x1 = Math.min(X(b), w);
      if (x1 <= x0) continue;
      c.fillStyle = fill(on);
      c.fillRect(x0 + .5, y + 6, Math.max(1, x1 - x0 - 1), tall - 12);
      c.fillStyle = ink;
      const fits = [text, text.split(" ").slice(0, 2).join(" "), text.split(" ")[0]].find(s => c.measureText(s).width < x1 - x0 - 6);
      if (fits) c.fillText(fits, x0 + 4, y + tall / 2 + 1);
    }
  };
  for (const l of [...R.lanes, ...board]) {
    const real = board.includes(l), first = l.wave[0][0], end = l.end || R.clocks;
    c.strokeStyle = real ? REAL : ink; c.lineWidth = 1.6; c.beginPath();
    let i = Math.max(0, l.wave.indexOf(value(l.wave, Math.max(0, start))));
    const Y = v => y + (v ? 8 : tall - 8);
    c.moveTo(Math.max(X(first), left), Y(l.wave[i][1]));
    for (i++; i < l.wave.length && l.wave[i][0] < start + span; i++) { c.lineTo(X(l.wave[i][0]), Y(l.wave[i - 1][1])); c.lineTo(X(l.wave[i][0]), Y(l.wave[i][1])); }
    if (X(end) > left && X(first) < w) { c.lineTo(Math.min(w, X(end)), Y(l.wave[i - 1][1])); c.stroke(); }
    label(real ? l.name + " board" : l.name, real); y += tall;
  }
  if (R.marks.length) { boxes(R.marks, () => "#563066"); label("meaning"); y += tall; }
  for (const [s, m] of Object.entries(R.sm)) {
    const out = [];
    let i = Math.max(0, m.pc.indexOf(value(m.pc, Math.max(0, start))));
    for (; i < m.pc.length && m.pc[i][0] < start + span; i++) {
      const a = m.pc[i][0], b = i + 1 < m.pc.length ? m.pc[i + 1][0] : R.clocks;
      out.push([a, b, short(R, m, m.pc[i][1])]);
    }
    const colour = M.blocks["sm" + s].color;
    boxes(out, () => tint(colour, .45));
    label("SM" + s); y += tall;
  }
}

function short(r, m, pc) {                                  // the program line of a recording, without its comment
  const line = m.lines[pc];
  return line ? r.source.split("\n")[line - 1].replace(/#.*/, "").trim() : "";
}

// ---- the panel on the right
let panel = {};
function side() {
  const box = $("side");
  panel = {};
  if (chosen) return box.replaceChildren(blockPanel(chosen));
  if (!R) return;
  const h = document.createElement("h3"), a = document.createElement("a"), pre = document.createElement("pre");
  h.textContent = R.name + ".v3";
  a.href = GIT + "examples/" + R.name + ".v3"; a.textContent = "in the repository"; h.append(a);
  pre.className = Object.keys(R.sm).length ? "code" : "code short"; pre.tabIndex = 0;
  const lines = R.source.trimEnd().split("\n").map(text => {
    const s = document.createElement("span"), cut = text.indexOf("#");
    s.append(cut < 0 ? text || " " : text.slice(0, cut));
    if (cut >= 0) { const i = document.createElement("i"); i.textContent = text.slice(cut); s.append(i); }
    pre.append(s);
    return s;
  });
  const grid = document.createElement("div"); grid.className = "regs";
  const cell = {};
  for (const s of Object.keys(R.sm)) {
    const b = document.createElement("b"); b.textContent = "SM" + s; grid.append(b);
    for (const [key, hint] of [["x", "X"], ["y", "Y"], ["isr", "bits in"], ["osr", "bits out"]]) {
      const d = document.createElement("div"), t = document.createElement("small"), v = document.createElement("span");
      t.textContent = hint; d.append(t, v); grid.append(d); cell[s + key] = [d, v];
    }
  }
  const say = document.createElement("p"); say.className = "say";
  if (!Object.keys(R.sm).length) say.textContent = "No program is loaded, so no line lights up. The two state machines are free for something else.";
  box.replaceChildren(h, pre, grid, say);
  panel = { pre, lines, cell, say };
  const first = R.source.split("\n").findIndex(l => /^program|^timer|^packet|^spi/.test(l));
  pre.scrollTop = lines[Math.max(0, first - 1)].offsetTop - 8;
}

function drawSide() {
  if (!panel.pre) return;
  const lit = new Map();
  for (const [s, m] of Object.entries(R.sm)) {
    const line = m.lines[value(m.pc, at)[1]], waits = value(m.wait, at)[1];
    if (line) lit.set(line - 1, waits);
    for (const key of ["x", "y", "isr", "osr"]) {
      const [since, v] = value(m[key], at), [d, t] = panel.cell[s + key];
      t.textContent = v.toString(16).toUpperCase().padStart(4, "0");
      d.classList.toggle("new", since === at && since > 0);
    }
  }
  for (const i of panel.was || []) if (!lit.has(i)) panel.lines[i].className = "";
  for (const [i, waits] of lit) panel.lines[i].className = waits ? "run wait" : "run";
  panel.was = [...lit.keys()];
  if (lit.size) {
    const tops = panel.was.map(i => panel.lines[i].offsetTop), p = panel.pre, a = Math.min(...tops), b = Math.max(...tops) + 24;
    if (b - a < p.clientHeight - 20 && (a < p.scrollTop + 8 || b > p.scrollTop + p.clientHeight - 8)) p.scrollTop = Math.max(0, a - (p.clientHeight - (b - a)) / 3);
    const waiting = [...lit].filter(e => e[1]).length;
    const notes = [...lit].map(([i, w]) => [w ? "Waits" : "Runs", (R.source.split("\n")[i].split("#")[1] || "").trim(), R.source.split("\n")[i].split("#")[0].trim()]);
    const text = notes.map(([w, note, code]) => `${w}: ${code}${note ? ". " + note[0].toUpperCase() + note.slice(1) : ""}`).join("\n");
    if (panel.say.textContent !== text) panel.say.textContent = text;
  }
}

function blockPanel(b) {
  const m = M.blocks[b], t = window.TEXT.blocks[b], d = document.createElement("div"), h = document.createElement("h3");
  d.className = "block"; d.style.setProperty("--c", m.color);
  h.textContent = m.text; d.append(h);
  for (const text of t.text) { const p = document.createElement("p"); p.textContent = text; d.append(p); }
  const dl = document.createElement("dl"), total = names.reduce((n, k) => n + M.blocks[k].area, 0);
  const row = (k, v) => { const x = document.createElement("dt"), y = document.createElement("dd"); x.textContent = k; y.append(v); dl.append(x, y); };
  row("Cells", m.cells.toLocaleString("en"));
  row("Share", (m.area / total * 100).toFixed(1) + " % of the cell area");
  if (R) { const all = names.reduce((n, k) => n + R.work[k], 0); row("In this recording", R.work[b] ? (R.work[b] / all * 100).toFixed(1) + " % of all register changes" : "no register changes. Parts that only combine signals can work without a flash"); }
  const files = document.createElement("span");
  t.files.forEach((f, i) => { const a = document.createElement("a"); a.href = GIT + "src/" + f; a.textContent = f; files.append(i ? ", " : "", a); });
  row("Verilog", files);
  d.append(dl);
  if (t.see) { const a = document.createElement("button"); a.textContent = `Watch it in "${window.TEXT.recordings[t.see]}"`; a.onclick = () => { choose(null); load(t.see); history.replaceState(null, "", "#play=" + t.see); }; d.append(a); }
  return d;
}

// ---- controls
for (const b of names) {
  const l = document.createElement("button");
  l.textContent = M.blocks[b].text.replace(": four SRAMs", ""); l.dataset.b = b; l.style.setProperty("--c", M.blocks[b].color);
  if (M.blocks[b].cells < 800) l.className = "small";
  l.onclick = () => choose(chosen === b ? null : b);
  $("labels").append(l);
}
for (const [r, title] of Object.entries(window.TEXT.recordings)) {
  const t = document.createElement("button");
  t.textContent = title; t.dataset.r = r; t.setAttribute("role", "tab");
  t.onclick = () => { load(r); history.replaceState(null, "", "#play=" + r); };
  $("tabs").append(t);
}
$("map").onclick = e => {
  if (e.target.closest("button")) return;
  const q = $("map").getBoundingClientRect(), x = view[0] + (e.clientX - q.left) / q.width * view[2], y = view[1] + (e.clientY - q.top) / q.height * view[3];
  let best = null, d = 400;                                  // the block of the nearest cell, within 20 um
  for (const b of names) for (const r of b === "memory" ? [...cells[b], ...M.ram] : cells[b]) {
    const dx = Math.max(r[0] - x, 0, x - r[0] - r[2]), dy = Math.max(r[1] - y, 0, y - r[1] - r[3]);
    if (dx * dx + dy * dy < d) { d = dx * dx + dy * dy; best = b; }
  }
  if (best) choose(best);
};
$("whole").onclick = () => choose(null);
$("play").onclick = () => { if (!playing && at >= R.clocks - 1) { at = 0; heat.fill(0); } play(!playing); };
$("back").onclick = () => go(at - 1);
$("step").onclick = () => go(at + 1);
$("next").onclick = nextInstruction;
$("seek").oninput = e => go(+e.target.value);
addEventListener("keydown", e => {
  if (!seen || e.target.matches("input, pre") || e.ctrlKey || e.metaKey || e.altKey) return;
  if (e.key === "ArrowRight") go(at + 1); else if (e.key === "ArrowLeft") go(at - 1); else if (e.key === "Escape" && chosen) choose(null); else return;
  e.preventDefault();
});
new ResizeObserver(() => { drawCells(); draw(); }).observe($("map"));

// ---- the texts below the player
for (const [name, how, file] of window.TEXT.protocols) {
  const s = document.createElement("strong"), t = document.createElement("span"), a = document.createElement("a");
  a.href = GIT + "examples/" + file + ".v3"; s.textContent = name; t.textContent = how; a.append(s, t); $("list").append(a);
}
for (const [n, what, link] of window.TEXT.numbers) {
  const d = document.createElement("div"), k = document.createElement("dt"), v = document.createElement("dd"), a = document.createElement("a");
  k.textContent = n; a.href = GIT + link[1]; a.textContent = link[0]; v.append(what + " ", a); d.append(k, v); $("numbers").append(d);
}
for (const text of window.TEXT.limits) { const l = document.createElement("li"); l.textContent = text; $("limitlist").append(l); }

const ask = new URLSearchParams(location.hash.slice(1)), wanted = ask.get("play");
load(wanted in window.TEXT.recordings ? wanted : Object.keys(window.TEXT.recordings)[0]);
if (ask.get("part") in M.blocks) choose(ask.get("part"), true);
if (ask.has("at")) { resume = false; addEventListener("load", () => setTimeout(() => go(+ask.get("at")), 50)); }
if (ask.has("play") || ask.has("part")) addEventListener("load", () => $("player").scrollIntoView({ behavior: "instant" }));
new IntersectionObserver(([e]) => {
  if (e.isIntersecting === seen) return;
  seen = e.isIntersecting;
  if (seen) { if (resume && R) play(true); } else { resume = playing; play(false); }
}, { rootMargin: "-25% 0px -25% 0px" }).observe($("map"));
document.fonts && document.fonts.ready.then(() => draw());
