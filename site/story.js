// SPDX-License-Identifier: Apache-2.0
// The story above the player. Everything on the stage is a function of the scroll position: the same position always gives the same picture.
// The cells, the flashes, the signals and the running instruction come from the files in data/. Only the camera, the colours and the way a cell travels are made up.
"use strict";
(() => {
const stage = $("stage"), root = document.documentElement.style;
const clamp = (v, a = 0, b = 1) => Math.max(a, Math.min(b, v)), mix = (a, b, t) => a + (b - a) * t, ease = t => t * t * (3 - 2 * t);
const rgb = c => [1, 3, 5].map(i => parseInt(c.slice(i, i + 2), 16) / 255), css = c => `rgb(${c.map(v => Math.round(v * 255)).join(" ")})`;
const SUN = rgb("#ffcb1f"), PLUM = rgb("#2a0a35"), PINK = rgb("#ff5f8f"), PAPER = rgb("#fff6fb");
const scene = id => $("s-" + id);
let W = 0, H = 0, small = false, D = 1, low = 208;             // low: height of the signals at the bottom

// ---- what the scroll position means. Between two keys every number is blended
const at = b => [M.blocks[b].at[0] * M.size[0], M.blocks[b].at[1] * M.size[1]];
const PATH = [[413, -70], at("pins"), at("guards"), [862, 672], at("sm0"), at("queues")];       // the stops, in um
function whole(x0, y0, x1, y1) {                             // the whole chip inside a part of the screen
  const k = Math.min((x1 - x0) / M.size[0], (y1 - y0) / M.size[1]);
  return { x: M.size[0] / 2, y: M.size[1] / 2, k, sx: (x0 + x1) / 2, sy: (y0 + y1) / 2 };
}
const near = ([x, y], um, up = .24) => small ? { x, y, k: W / um / .72, sx: W / 2, sy: H * up } : { x, y, k: W * .62 / um, sx: W * .695, sy: (52 + H - low) / 2 };
// scene, place in it, values that change there
const KEYS = [
  ["name", 0, { bg: SUN, ink: PLUM, form: 0, cam: () => small ? whole(8, H * .2, W - 8, H * .6) : whole(W * .04, H * .4, W * .96, H * .97), focus: "", hue: 0, hud: 0, route: 0, clock: 384, span: 44, flash: 0, rec: 0, bars: 0, side: 0 }],
  ["name", .25, {}],
  ["chip", .3, { form: 1, cam: () => small ? whole(8, H * .42, W - 8, H * .95) : whole(W * .04, H * .4, W * .96, H * .97) }],
  ["chip", .8, { flash: 0 }],
  ["pins", 0, { bg: PLUM, ink: PAPER, cam: () => near(PATH[1], 560), focus: "pins", hue: 1, hud: 1, route: 1, clock: 385, flash: 1, side: 1 }],
  ["pins", 1, { clock: 397 }],
  ["guards", 0, { cam: () => near(PATH[2], 560), focus: "guards", route: 2, clock: 399 }],
  ["guards", 1, { clock: 412 }],
  ["memory", 0, { cam: () => near(PATH[3], 760, .17), focus: "memory", route: 3, clock: 414 }],
  ["memory", 1, { clock: 427 }],
  ["machine", 0, { cam: () => near(PATH[4], 620), focus: "sm0", route: 4, clock: 429 }],
  ["machine", 1, { clock: 474 }],
  ["queue", 0, { cam: () => near(PATH[5], 600), focus: "queues", route: 5, clock: 484 }],
  ["queue", 1, { clock: 494 }],
  ["fast", 0, { cam: () => small ? whole(8, H * .3, W - 8, H * .55) : whole(W * .04, H * (H < 750 ? .47 : .43), W * .96, H - low - 14), focus: "", clock: 500, span: 110, hue: .8, side: 0 }],
  ["fast", .8, { clock: 780 }],
  ["fast", 1, { clock: 990 }],
  ["board", 0, { bg: PINK, ink: PLUM, cam: () => small ? { ...near([330, 260], 760) } : { x: 250, y: 300, k: W / 1150, sx: W * .62, sy: (52 + H - low) / 2 }, focus: "packet", hue: 0, route: 5, clock: 150, span: 150, rec: 1, side: 1 }],
  ["board", 1, { clock: 3640 }],
  ["sort", .12, { bg: PLUM, ink: PAPER, form: 2, cam: () => whole(W * .04, H * .3, W * .96, H * .97), focus: "", hue: 1, hud: 0, flash: 0, bars: 0, rec: 1, side: 0 }],
  ["sort", .3, { bars: 1 }],
  ["sort", 1, {}],
];
{ let s = {}; for (const k of KEYS) k[2] = s = { ...s, ...k[2] }; }
let places = [];
function measure() {
  W = innerWidth; H = innerHeight; small = W < 864; D = Math.min(devicePixelRatio || 1, 2); low = $("hud").offsetHeight;
  places = KEYS.map(([id, p]) => { const e = scene(id), r = e.getBoundingClientRect(); return r.top + scrollY + p * Math.max(1, r.height - H); });
}

function state(y) {
  let i = 0;
  while (i < KEYS.length - 2 && places[i + 1] <= y) i++;
  const a = KEYS[i][2], b = KEYS[i + 1][2], raw = clamp((y - places[i]) / Math.max(1, places[i + 1] - places[i])), t = calm ? +(raw > .5) : ease(raw);
  const A = a.cam(), B = b.cam(), far = Math.hypot((A.x - B.x) * A.k, (A.y - B.y) * A.k) / W, half = raw > .5 ? b : a;
  const k = Math.exp(mix(Math.log(A.k), Math.log(B.k), t)) * (1 - Math.min(.3, far * .35) * Math.sin(Math.PI * t) * (a.form === 1 && b.form === 1));
  const cam = { k }; for (const n of ["x", "y", "sx", "sy"]) cam[n] = mix(A[n], B[n], t);
  const s = { cam, t, from: a.form, to: b.form, focusA: a.focus, focusB: b.focus, rec: half.rec, end: y > places.at(-1) + H };
  for (const n of ["hue", "route", "span", "bars", "side"]) s[n] = mix(a[n], b[n], t);
  s.hud = a.rec === b.rec ? mix(a.hud, b.hud, b.hud < a.hud ? clamp(raw * 5) : clamp(raw * 3 - 2)) : 1;
  s.flash = a.form === b.form && a.form === 1 ? mix(a.flash, b.flash, t) : 0;
  s.clock = a.rec === b.rec ? mix(a.clock, b.clock, raw) : half.clock;
  if (b.rec !== a.rec) s.flash *= Math.abs(2 * t - 1);
  // the ground changes in the middle of the way, quickly, so that text never stands on a mixed colour for long
  const g = a.bg === b.bg ? 0 : calm ? t : clamp((raw - .42) / .16);
  s.bg = a.bg.map((v, j) => mix(v, b.bg[j], g)); s.ink = g < .5 ? a.ink : b.ink; s.dark = (g < .5 ? a : b).bg === PLUM;
  return s;
}

// ---- the cells
const all = [];
for (const b of names) for (const c of cells[b]) all.push([...c, b]);
all.sort((p, q) => (p[0] / 30 | 0) - (q[0] / 30 | 0));
const nCells = all.length;
for (const r of M.ram) all.push([...r, "memory"]);
const mine = Object.fromEntries(names.map(b => [b, []]));
all.forEach((c, i) => mine[c[4]].push(i));
const total = all.length, random = i => { const x = Math.sin(i * 12.9898) * 43758.5453; return x - Math.floor(x); };

function spell(text) {                                       // rows of a big word, filled with the cells from left to right
  const out = new Float32Array(total * 4), c = document.createElement("canvas"), g = c.getContext("2d", { willReadFrequently: true });
  const lines = small ? ["Edge", "wise"] : [text], size = small ? W * .385 : Math.min(W * .1925, H * .46), step = size * .63, lead = size * .98;
  const top = small ? H * .1 : Math.max(60, H * .36 - size * .62), left = small ? W * .025 : W * .5 - step * text.length / 2;
  c.width = Math.ceil(W); c.height = Math.ceil(lead * lines.length + size * .3);
  g.font = `600 ${size}px Martian, Consolas, monospace`; g.textBaseline = "alphabetic";
  lines.forEach((l, j) => [...l].forEach((ch, i) => g.fillText(ch, left + i * step, size * .92 + j * lead)));
  const px = g.getImageData(0, 0, c.width, c.height).data, runs = [], row = Math.max(3, Math.round(size / 52 * D) / D), base = Math.round(top);
  for (let y = row / 2, n = 0; y < c.height; y += row, n++) {
    for (let x = 0, a = -1; x <= c.width; x++) {
      const on = x < c.width && px[((y | 0) * c.width + x) * 4 + 3] > 127;
      if (on && a < 0) a = x;
      if (!on && a >= 0) { for (let p = a; p < x; p += 24) runs.push([p, y - row / 2, Math.min(24, x - p)]); a = -1; }
    }
  }
  runs.sort((p, q) => p[0] - q[0]);
  let need = 0, have = 0;
  for (const r of runs) have += r[2];
  for (let i = 0; i < nCells; i++) need += all[i][2];
  const q = have / need;
  for (let i = 0, r = 0, used = 0; i < total; i++) {
    const o = i * 4;
    if (i >= nCells) { out.set([W / 2, top + size * .6, 0, 0], o); continue; }
    while (r < runs.length - 1 && used >= runs[r][2] - .01) { used -= runs[r][2]; r++; }
    const w = all[i][2] * q;
    out.set([runs[r][0] + used, runs[r][1] + base, Math.min(w, Math.max(.3, runs[r][2] - used)), row - Math.max(1, Math.round(row * .22))], o);
    used += w;
  }
  return out;
}

const order = [...names].sort((a, b) => M.blocks[b].area - M.blocks[a].area), areaAll = names.reduce((n, b) => n + M.blocks[b].area, 0);
function chart() {                                           // one bar for each block. Every cell keeps its area
  const out = new Float32Array(total * 4), x0 = small ? W * .36 : W * .04 + 190, x1 = W * (small ? .8 : .9), y0 = H * (small ? .36 : .32), y1 = H * .97;
  const pitch = (y1 - y0) / order.length, h = pitch * .72, rows = 4, s = (x1 - x0) / M.blocks[order[0]].area, fill = {};
  order.forEach((b, i) => { fill[b] = { y: y0 + i * pitch + (pitch - h) / 2, x: new Array(rows).fill(x0) }; });
  for (let n = 0; n < total; n++) {
    const i = (n + nCells) % total, c = all[i], f = fill[c[4]], a = c[2] * c[3] * s;            // the four SRAMs first
    if (i >= nCells) { out.set([f.x[0], f.y, a - 2, h], i * 4); f.x.fill(f.x[0] + a); continue; }
    let r = 0; for (let j = 1; j < rows; j++) if (f.x[j] < f.x[r]) r = j;
    out.set([f.x[r], f.y + r * h / rows, a * rows, h / rows * .86], i * 4); f.x[r] += a * rows;
  }
  $("bars").replaceChildren(...order.map(b => {
    const l = document.createElement("li"), n = document.createElement("span"), v = document.createElement("b"), f = fill[b];
    l.style.top = f.y + h / 2 + "px"; n.textContent = M.blocks[b].text.replace(": four SRAMs", ""); n.style.right = W - x0 + 12 + "px";
    v.textContent = (M.blocks[b].area / areaAll * 100).toFixed(1) + " %"; v.style.left = Math.max(...f.x) + 10 + "px"; l.append(n, v);
    return l;
  }));
  return out;
}

function veil(s) {                                           // where text stands, the chip fades into the ground: left of x, below y, and how much
  const y = small ? mix(H - low, H * .43, s.side) : H - low;
  const more = H <= 744 ? .12 * W : 0;                        // low screens show the program in two columns
  return [W * .33 + more, W * .47 + more, y - 26, y + 6, small ? 0 : s.side * .93, Math.max(s.hud, small ? s.side : 0)];
}

// ---- WebGL: one rectangle for each cell, and a light for each register
const gl = $("chip").getContext("webgl2", { antialias: false, alpha: true, premultipliedAlpha: true });
let paint = () => {}, shape = () => {};
if (!gl) {                                                   // without WebGL: the same pictures, but the cells jump to their new place instead of travelling
  let sets = [];
  shape = () => { sets = [spell("Edgewise"), null, chart()]; };
  paint = s => {
    const [g] = fit($("chip")), c = s.cam, last = s.t > .5, form = last ? s.to : s.from, focus = last ? s.focusB : s.focusA, v = veil(s), set = sets[form];
    for (const b of names) {
      const full = s.ink.map((i, j) => mix(i, rgb(M.blocks[b].color)[j], s.hue)), a = form !== 1 ? 1 : !focus ? .6 : focus === b ? .9 : .25;
      g.fillStyle = css(s.bg.map((w, j) => mix(w, full[j], a)));
      for (const i of mine[b]) {
        const r = all[i];
        if (set) g.fillRect(set[i * 4], set[i * 4 + 1], Math.max(.5, set[i * 4 + 2]), set[i * 4 + 3]);
        else { const x = (r[0] - c.x) * c.k + c.sx, y = (r[1] - c.y) * c.k + c.sy; if (x < W && y < H && y > 0 && x + r[2] * c.k > 0) g.fillRect(x, y, Math.max(.5, r[2] * c.k), r[3] * c.k * .9); }
      }
    }
    if (s.heat && form === 1) {
      g.fillStyle = css(s.dark ? SUN : PAPER);
      for (let i = 0; i < M.n; i++) if (s.heat[i] > .05) { const r = regs[i]; g.globalAlpha = s.heat[i]; g.fillRect((r[0] - c.x) * c.k + c.sx - 1, (r[1] - c.y) * c.k + c.sy - 1, r[2] * c.k + 2, r[3] * c.k + 2); }
      g.globalAlpha = 1;
    }
    cover(g, v);
  };
} else {
  const make = (vs, fs) => {
    const p = gl.createProgram();
    for (const [type, text] of [[gl.VERTEX_SHADER, vs], [gl.FRAGMENT_SHADER, fs]]) {
      const s = gl.createShader(type); gl.shaderSource(s, "#version 300 es\nprecision highp float;\n" + text); gl.compileShader(s);
      if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw Error(gl.getShaderInfoLog(s));
      gl.attachShader(p, s);
    }
    gl.linkProgram(p);
    const u = {}; for (let i = 0; i < gl.getProgramParameter(p, gl.ACTIVE_UNIFORMS); i++) { const n = gl.getActiveUniform(p, i).name; u[n] = gl.getUniformLocation(p, n); }
    return { p, u };
  };
  const corner = "vec2(gl_VertexID & 1, gl_VertexID >> 1)";
  const body = make(`layout(location=0) in vec4 home; layout(location=1) in vec4 word; layout(location=2) in vec4 sorted; layout(location=3) in vec3 color; layout(location=4) in vec2 info;
    uniform vec2 res; uniform vec3 cam; uniform vec2 mid; uniform ivec2 form; uniform float t, hue, tone; uniform vec3 bg, ink; uniform vec2 focus; uniform float ft; uniform vec4 veil; uniform vec2 thick;
    flat out vec3 c; out vec2 uv; flat out vec2 px; flat out float ram;
    vec4 place(int f) { return f == 0 ? word : f == 2 ? sorted : vec4((home.xy - cam.xy) * cam.z + mid, home.zw * cam.z * vec2(1., cam.z > 1.1 ? .88 : 1.)); }
    float soft(float v) { v = clamp(v, 0., 1.); return v * v * (3. - 2. * v); }
    void main() {
      vec4 a = place(form.x), b = place(form.y);
      float own = clamp(t * 1.7 - info.x * .7, 0., 1.), one = soft(own * 2.), two = soft(own * 2. - 1.);   // like a wire on two metal layers: first along x, then along y, or the other way
      if (form.x == form.y) one = two = t;
      vec2 way = fract(info.x * 7.) < .5 ? vec2(one, two) : vec2(two, one);
      vec2 size = mix(a.zw, b.zw, soft(own)), at = mix(a.xy, b.xy, way);
      bool macro = info.y > 99.;
      float block = macro ? info.y - 100. : info.y;
      size = max(size, size.x > 0. ? vec2(.55) : vec2(0.));
      vec2 p = at + size * ${corner};
      uv = ${corner}; px = size; ram = macro ? 1. : 0.;
      float chosen = mix(focus.x < 0. ? .5 : float(block == focus.x), focus.y < 0. ? .5 : float(block == focus.y), ft);
      float home1 = form.x == 1 && form.y == 1 ? 1. : form.x == 1 ? 1. - t : form.y == 1 ? t : 0.;
      float shade = mix(1., (.5 + .5 * fract(info.x * 31.)) * mix(.3, 1.25, chosen), home1 * tone);
      c = mix(bg, mix(ink, color, hue), min(shade, 1.));
      c = mix(c, bg, max((1. - smoothstep(veil.x, veil.y, at.x + size.x * .5)) * thick.x, smoothstep(veil.z, veil.w, at.y + size.y * .5) * thick.y));
      gl_Position = vec4(p / res * vec2(2., -2.) + vec2(-1., 1.), 0., 1.);
    }`, `flat in vec3 c; in vec2 uv; flat in vec2 px; flat in float ram; out vec4 o;
    void main() {
      float a = 1.;
      if (ram > .5) { vec2 g = uv * vec2(32., 16.); vec2 w = fract(g); vec2 k = 32. / vec2(max(px.x, 1.), max(px.y * 2., 1.)); a = (w.x < min(.5, k.x) || w.y < min(.5, k.y)) && px.y > 40. ? .45 : .85; }
      o = vec4(c * a, a);
    }`);
  const light = make(`layout(location=0) in vec4 home; layout(location=1) in float heat; layout(location=2) in float ram;
    uniform vec2 res; uniform vec3 cam; uniform vec2 mid; uniform float r; out vec2 d; flat out vec2 half_; flat out float h; flat out float m; uniform vec4 veil; uniform vec2 thick;
    void main() {
      vec2 size = max(home.zw * cam.z * vec2(1., .9), vec2(ram > .5 ? 0. : 3.)), c = (home.xy + home.zw * .5 - cam.xy) * cam.z + mid;
      float far = ram > .5 ? 0. : r;
      half_ = size * .5; h = heat * (1. - max((1. - smoothstep(veil.x, veil.y, c.x)) * thick.x, smoothstep(veil.z, veil.w, c.y) * thick.y)); m = ram; d = (${corner} * 2. - 1.) * (half_ + far);
      vec2 p = heat < .02 ? vec2(-9999.) : c + d;
      gl_Position = vec4(p / res * vec2(2., -2.) + vec2(-1., 1.), 0., 1.);
    }`, `in vec2 d; flat in vec2 half_; flat in float h; flat in float m; uniform vec3 color; uniform float amount, r; out vec4 o;
    void main() {
      vec2 q = max(abs(d) - half_, 0.); float e = length(q) / r;
      float a = m > .5 ? h * .16 : e <= 0. ? h : h * .42 * pow(max(0., 1. - e), 2.);
      a = min(1., a) * amount; o = vec4(color * a, a);
    }`);
  const attr = (loc, n, data, mode = gl.STATIC_DRAW) => {
    const b = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, b); gl.bufferData(gl.ARRAY_BUFFER, data, mode);
    gl.enableVertexAttribArray(loc); gl.vertexAttribPointer(loc, n, gl.FLOAT, false, 0, 0); gl.vertexAttribDivisor(loc, 1); return b;
  };
  const one = gl.createVertexArray(); gl.bindVertexArray(one);
  attr(0, 4, new Float32Array(all.flatMap(c => c.slice(0, 4))));
  const word = attr(1, 4, new Float32Array(total * 4)), sorted = attr(2, 4, new Float32Array(total * 4));
  attr(3, 3, new Float32Array(all.flatMap(c => rgb(M.blocks[c[4]].color))));
  attr(4, 2, new Float32Array(all.flatMap((c, i) => [random(i), names.indexOf(c[4]) + (i >= nCells ? 100 : 0)])));
  const two = gl.createVertexArray(); gl.bindVertexArray(two);
  attr(0, 4, new Float32Array(regs.flatMap(r => r.slice(0, 4))));
  const warm = attr(1, 1, new Float32Array(regs.length), gl.DYNAMIC_DRAW);
  attr(2, 1, new Float32Array(regs.map((r, i) => +(i >= M.n))));
  gl.enable(gl.BLEND); gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);

  shape = () => {
    for (const [b, data] of [[word, spell("Edgewise")], [sorted, chart()]]) { gl.bindBuffer(gl.ARRAY_BUFFER, b); gl.bufferData(gl.ARRAY_BUFFER, data, gl.STATIC_DRAW); }
    $("chip").width = Math.round(W * D); $("chip").height = Math.round(H * D);
  };
  paint = s => {
    gl.viewport(0, 0, $("chip").width, $("chip").height);
    gl.clearColor(0, 0, 0, 0); gl.clear(gl.COLOR_BUFFER_BIT);
    const c = s.cam, v = veil(s), block = b => b ? names.indexOf(b) : -1, common = u => { gl.uniform2f(u.res, W, H); gl.uniform3f(u.cam, c.x, c.y, c.k); gl.uniform2f(u.mid, c.sx, c.sy); gl.uniform4f(u.veil, ...v.slice(0, 4)); gl.uniform2f(u.thick, v[4], v[5]); };
    gl.useProgram(body.p); gl.bindVertexArray(one); common(body.u);
    gl.uniform2i(body.u.form, s.from, s.to); gl.uniform1f(body.u.t, s.t); gl.uniform1f(body.u.hue, s.hue); gl.uniform1f(body.u.tone, 1);
    gl.uniform3fv(body.u.bg, s.bg); gl.uniform3fv(body.u.ink, s.ink); gl.uniform2f(body.u.focus, block(s.focusA), block(s.focusB)); gl.uniform1f(body.u.ft, s.t);
    gl.drawArraysInstanced(gl.TRIANGLE_STRIP, 0, 4, total);
    if (s.flash < .02 || !s.heat) return;
    gl.useProgram(light.p); gl.bindVertexArray(two); common(light.u);
    gl.bindBuffer(gl.ARRAY_BUFFER, warm); gl.bufferSubData(gl.ARRAY_BUFFER, 0, s.heat);
    gl.uniform1f(light.u.r, clamp(c.k * 9, 7, 26)); gl.uniform1f(light.u.amount, s.flash); gl.uniform3fv(light.u.color, s.dark ? SUN : PAPER);
    gl.drawArraysInstanced(gl.TRIANGLE_STRIP, 0, 4, regs.length);
  };
}

// ---- the recordings
const RUNS = ["ethernet_receive", "ethernet"], warmth = new Float32Array(regs.length);
function need(name) {
  if (need[name]) return;
  need[name] = 1;
  const done = () => { prepare(window.REC[name]); wake(); };
  if (window.REC && window.REC[name]) return done();
  const s = document.createElement("script"); s.src = `data/${name}.js`; s.onload = done; document.head.append(s);
}
function glow(r, clock) {                                    // a register stays visible for some clocks, and fades with the clock, not with the time
  warmth.fill(0);
  for (let k = Math.max(0, clock - 9); k <= clock; k++) { const v = .68 ** (clock - k); for (let i = r.at[k]; i < r.at[k + 1]; i++) warmth[r.list[i]] = v; }
  return warmth;
}

// ---- the order of the stops, drawn over the chip
const wires = PATH.slice(1).map((p, i) => { const q = PATH[i]; return i % 2 ? [q, [q[0], p[1]], p] : [q, [p[0], q[1]], p]; });
function route(g, s) {
  if (s.route <= 0 || s.from !== 1 || s.to !== 1 || s.rec) return;
  const c = s.cam, P = p => [(p[0] - c.x) * c.k + c.sx, (p[1] - c.y) * c.k + c.sy];
  wires[0][0][1] = wires[0][1][1] = mix(-16, -300, s.side);
  let tip = null;
  g.lineWidth = small ? 3 : 4; g.lineJoin = "round"; g.strokeStyle = g.fillStyle = css(PAPER); g.beginPath();
  wires.forEach((w, i) => {
    let part = clamp(s.route - i); if (!part) return;
    const q = w.map(P), long = [0, 1].map(j => Math.hypot(q[j + 1][0] - q[j][0], q[j + 1][1] - q[j][1]));
    let left = part * (long[0] + long[1]);
    g.moveTo(...q[0]); tip = q[0];
    for (let j = 0; j < 2 && left > 0; j++) { const f = long[j] ? Math.min(1, left / long[j]) : 1; tip = [mix(q[j][0], q[j + 1][0], f), mix(q[j][1], q[j + 1][1], f)]; g.lineTo(...tip); left -= long[j]; }
  });
  g.stroke();
  for (let i = 1; i <= Math.floor(s.route + .001); i++) { const [x, y] = P(PATH[i]); g.beginPath(); g.arc(x, y, small ? 6 : 8, 0, 7); g.fill(); }
  if (tip) { g.beginPath(); g.arc(...tip, small ? 5 : 7, 0, 7); g.fill(); }
  cover(g, veil(s));
}
function cover(g, v) {                                       // the same veil for a flat drawing
  g.globalCompositeOperation = "destination-out";
  if (v[4]) { const f = g.createLinearGradient(v[0], 0, v[1], 0); f.addColorStop(0, `rgb(0 0 0 / ${v[4]})`); f.addColorStop(1, "rgb(0 0 0 / 0)"); g.fillStyle = f; g.fillRect(0, 0, v[1], H); }
  g.fillStyle = `rgb(0 0 0 / ${v[5]})`; g.fillRect(0, v[3] - 10, W, H);
  g.globalCompositeOperation = "source-over";
}

// ---- the signals at the bottom
const SIGNAL = { rise: 8 };
function signals(r, s) {
  const [c, w, h] = fit($("lanes")), ink = css(s.ink), left = small ? 62 : 96, k = (w - left) / s.span, start = s.clock - s.span * .5, X = t => left + (t - start) * k;
  const mono = `600 ${small ? 11 : 13}px Martian, Consolas, monospace`, read = `${small || low < 170 ? 14 : 17}px Reader, sans-serif`;
  c.textBaseline = "middle";
  const line = (wave, y, tall, colour, thick) => {
    c.strokeStyle = colour; c.lineWidth = thick; c.beginPath();
    let i = Math.max(0, wave.indexOf(value(wave, Math.max(0, start)))); const Y = v => y + (v ? SIGNAL.rise : tall - SIGNAL.rise);
    const from = Math.max(left, X(wave[0][0])); c.moveTo(from, Y(wave[i][1]));
    for (i++; i < wave.length && wave[i][0] < start + s.span; i++) { const x = X(wave[i][0]); if (x < left) continue; c.lineTo(x, Y(wave[i - 1][1])); c.lineTo(x, Y(wave[i][1])); }
    c.lineTo(w, Y(wave[i - 1][1])); c.stroke();
  };
  const boxes = (list, y, tall, fill, colour) => {
    c.font = read;
    for (const [a, b, text, striped] of list) {
      if (b < start || a > start + s.span) continue;
      const x0 = Math.max(X(a), left), x1 = Math.min(X(b), w); if (x1 - x0 < 1) continue;
      c.fillStyle = fill; c.fillRect(x0 + 1, y + 4, x1 - x0 - 2, tall - 8);
      if (striped) { c.save(); c.beginPath(); c.rect(x0 + 1, y + 4, x1 - x0 - 2, tall - 8); c.clip(); c.strokeStyle = css(PLUM); c.lineWidth = 4; c.beginPath(); for (let x = x0 - tall; x < x1 + tall; x += 12) { c.moveTo(x, y + tall); c.lineTo(x + tall, y); } c.stroke(); c.restore(); }
      c.fillStyle = colour;
      const fits = striped ? "" : [text, text.split(" ").slice(0, 2).join(" ")].find(v => c.measureText(v).width < x1 - x0 - 10);
      if (fits) c.fillText(fits, x0 + 6, y + tall / 2 + 1);
    }
  };
  const name = (text, y, tall, colour = ink) => { c.fillStyle = colour; c.font = mono; c.fillText(text, 0, y + tall / 2); };
  c.fillStyle = ink; c.globalAlpha = .9; c.fillRect(X(s.clock) - 1, 0, 2, h); c.globalAlpha = 1;
  if (s.rec === 0) {
    const t = h / 3.1, m = r.sm["0"], out = [];
    line(r.lanes[0].wave, 0, t, css(SUN), 3); name("RXD", 0, t);
    boxes(r.marks, t, t, "#563066", css(PAPER)); name("meaning", t, t);
    for (let i = Math.max(0, m.pc.indexOf(value(m.pc, Math.max(0, start)))); i < m.pc.length && m.pc[i][0] < start + s.span; i++) {
      const a = m.pc[i][0], b = i + 1 < m.pc.length ? m.pc[i + 1][0] : r.clocks;
      out.push([a, b, short(r, m, m.pc[i][1]).replace(/ guard.*/, "")]);
    }
    boxes(out, 2 * t, t, "#3f6fc4", css(PAPER));
    for (let i = 0; i < m.wait.length; i++) if (m.wait[i][1] && m.wait[i][0] < start + s.span && m.wait[i][0] > start - 200) boxes([[m.wait[i][0], i + 1 < m.wait.length ? m.wait[i + 1][0] : r.clocks, "", true]], 2 * t, t, css(SUN), ink);
    name("program", 2 * t, t);
  } else {
    // the board starts below the simulation and moves onto it, then both stay together
    const t = h / 2.6, join = calm ? 1 : ease(clamp((s.clock - 150) / 900)), b = r.board.lanes[0].wave;
    line(r.lanes[0].wave, 0, t, css(PLUM), 9); name("TXP", 0, t);
    line(b, mix(t * 1.35, 0, join), t, css(PAPER), 3);
    if (join < .6) name("board", t * 1.35 * (1 - join), t, css(PAPER));
    c.clearRect(0, 2 * t + 2, w, t); boxes(r.marks, h - t * .62, t * .62, css(PLUM), css(PAPER));
  }
}

// ---- the texts that follow the clock
const letters = [..."Edgewise"].map(ch => { const e = document.createElement("span"); e.textContent = ch; $("letters").append(e); return e; });
const boxesOf = Array.from({ length: 16 }, () => { const e = document.createElement("span"); $("isr").append(e); return e; });
let rows = null, edges = null;
const put = (e, text) => { if (e.textContent !== text) e.textContent = text; }, cls = (e, c) => { if (e.className !== c) e.className = c; };
function listing(r) {
  const src = r.source.split("\n"), first = src.findIndex(l => l.startsWith("program"));
  rows = new Map();
  src.forEach((l, i) => {
    if (i < first || !l.trim() || l.startsWith(".end")) return;
    const e = document.createElement("span"); e.textContent = l.replace(/\s*#.*/, ""); $("listing").append(e); rows.set(i + 1, e);
  });
}
function words(r, s) {
  const k = Math.floor(s.clock);
  put($("clock"), `clock ${k.toLocaleString("en")}`);
  if (s.rec === 0) {
    const m = r.sm["0"], pc = value(m.pc, k)[1], held = value(m.wait, k)[1];
    put($("code"), short(r, m, pc)); cls($("code"), held ? "wait run" : "run"); put($("state"), held ? small ? "waits" : "waits for the edge" : "runs");
    if (!rows) listing(r);
    for (const [n, e] of rows) cls(e, n === m.lines[pc] ? held ? "run wait" : "run" : "");
    const isr = value(m.isr, k)[1], got = clamp(Math.floor((k - 393) / 6), 0, 16), have = k >= 489 ? Math.floor((k - 489) / 6) : got;     // a bit enters every 6 clocks, the first at clock 399
    boxesOf.forEach((e, i) => { const old = i >= have; cls(e, old ? "old" : isr >> 15 - i & 1 ? "one" : ""); put(e, old ? "0" : String(isr >> 15 - i & 1)); });
    put($("isrtext"), have >= 8 ? `${have} bits are in. The first eight are the letter E.` : `${have} ${have === 1 ? "bit is" : "bits are"} in.`);
    put($("word"), k >= 489 ? "Ed" : "");
    letters.forEach((e, i) => cls(e, k >= 441 + 48 * i ? "in" : ""));
    put($("fasttext"), k >= 984 ? "The checksum is right too. So far, receiving Ethernet has run in simulation only, not on our board." : "Now the rest, faster. So far, receiving Ethernet has run in simulation only, not on our board.");
  } else {
    if (!edges) { const E = w => w.filter((p, i) => i && p[1] !== w[i - 1][1]).map(p => p[0]); edges = [E(r.lanes[0].wave), new Set(E(r.board.lanes[0].wave))]; }
    const passed = edges[0].filter(e => e <= k), same = passed.filter(e => edges[1].has(e)).length;
    put($("match"), `${same.toLocaleString("en")} of ${passed.length.toLocaleString("en")}`);
    put($("matchtext"), passed.length === edges[0].length ? "edges on this wire are in the same clock. That is the whole packet. Your browser just compared them." : "edges so far are in the same clock. Your browser compares them while you scroll.");
    put($("code"), "packet sender"); cls($("code"), ""); put($("state"), "no program runs");
  }
}

// ---- the line in the header: a clock with one edge for each part of the page
const parts = ["name", "chip", "pins", "guards", "memory", "machine", "queue", "fast", "board", "sort"].map(scene).concat(["player", "protocols", "facts", "limits"].map($));
{ let d = "M0 18"; const w = 300 / parts.length; parts.forEach((p, i) => { d += ` V${i % 2 ? 18 : 2} H${((i + 1) * w).toFixed(1)}`; }); for (const p of $("trail").children) p.setAttribute("d", d); }
const pins = [...document.querySelectorAll(".pin")];
function fade() {
  for (const p of pins) {
    const r = p.parentElement.getBoundingClientRect(), on = clamp(1.3 - r.top / H * 2.2) * clamp(1 - (H - r.bottom) / H * 2.6);
    p.style.opacity = on.toFixed(3); p.style.visibility = on ? "" : "hidden";
  }
}
function header(y, s) {
  const tops = parts.map(p => p.getBoundingClientRect().top + y), i = Math.max(0, tops.findLastIndex(t => t <= y + 30));
  const next = i + 1 < tops.length ? tops[i + 1] : document.documentElement.scrollHeight - H, p = (i + clamp((y - tops[i]) / Math.max(1, next - tops[i]))) / parts.length;
  $("trail").lastElementChild.style.strokeDasharray = `${clamp(p)} 2`;
  const box = i >= 10 ? getComputedStyle(parts[i]) : null;
  $("bar").style.background = box ? box.backgroundColor : css(s.bg); $("bar").style.color = box ? box.color : css(s.ink);
}

// ---- draw when something has changed
let shown = -1, asked = 0, before = 0, intro = calm || !gl || scrollY > 40 || location.hash.length > 1 ? 1 : 0;
function wake() { shown = -1; if (!asked) { before = performance.now(); asked = requestAnimationFrame(tick); } }
function tick(t) {
  asked = 0;
  const y = scrollY, dt = clamp(t - before, 0, 60); before = t;
  if (shown < 0 || calm || Math.abs(y - shown) > 3 * H) shown = y; else shown += (y - shown) * (1 - Math.exp(-dt / 85));
  if (Math.abs(y - shown) < .4) shown = y;
  if (intro < 1) intro = Math.min(1, intro + dt / 1900);
  if (shown !== y || intro < 1) asked = requestAnimationFrame(tick);                             // before drawing: a picture that fails must not stop the next one
  render(shown, intro);
}
function render(y, intro = 1) {
  const s = state(y);
  header(y, s); fade();
  stage.style.visibility = s.end ? "hidden" : "";
  if (s.end) return;
  root.setProperty("--bg", css(s.bg)); root.setProperty("--fg", css(s.ink));
  if (intro < 1 && s.from === 0) { s.from = 1; s.to = 0; s.t = intro; }                         // once, at the start: the chip becomes the name
  if (y > H * .2) need(RUNS[0]); if (y > H * 4) need(RUNS[1]);
  const r = window.REC && window.REC[RUNS[s.rec]], ready = r && r.ready, k = Math.floor(s.clock);
  s.heat = ready && s.flash > .02 ? glow(r, k) : null;
  paint(s);
  const [g] = fit($("over")); route(g, s);
  $("hud").style.opacity = ready ? s.hud : 0; $("bars").style.opacity = s.bars;
  if (ready) { words(r, s); if (s.hud > .01) signals(r, s); }
}
let made = [0, 0];                                            // the size for which the big word and the chart were made. A phone that only hides its address bar does not count
function again() { measure(); if (made[0] !== W || Math.abs(made[1] - H) > 120) { made = [W, H]; shape(); } wake(); }
addEventListener("scroll", () => { if (!asked) { before = performance.now(); asked = requestAnimationFrame(tick); } }, { passive: true });
addEventListener("resize", again);
new ResizeObserver(() => { measure(); wake(); }).observe($("player"));
document.fonts.load("600 90px Martian").then(again, again);
window.STORY = { render, measure, state, get shown() { return shown; }, keys: () => KEYS.map((k, i) => [k[0], k[1], places[i]]) };          // for the tests
})();
