"""la_view.py: turns a logic analyzer recording into a waveform web page (no programs to install).

The page draws every channel, decodes SPI and UART bytes, and lets you zoom (mouse wheel)
and pan (drag). It is one self-contained .html file: open it again any time.
Used by la_capture.py.
"""

import html
import json

SPI = {"cs": 0, "sck": 1, "mosi": 2, "miso": 3}
UART_CHANNELS = {4: "UART TX (pin 8, JC pin 1)", 8: "UART RX (pin 15, JXADC pin 1)"}
ALWAYS_SHOWN = [0, 1, 2, 3, 4, 8]


def _bit(sample, ch):
    return (sample >> ch) & 1


def decode_spi(samples):
    """SPI mode 0, MSB first. Returns frames: start index, MOSI bytes, MISO bytes, byte positions."""
    cs, sck, mosi, miso = SPI["cs"], SPI["sck"], SPI["mosi"], SPI["miso"]
    frames, cur = [], None

    def new(i):
        return {"start": i, "mosi": [], "miso": [], "pos": [], "n": 0, "mo": 0, "mi": 0, "first": i}

    if _bit(samples[0], cs) == 0:
        cur = new(0)
    for i in range(1, len(samples)):
        a, b = samples[i - 1], samples[i]
        if _bit(a, cs) == 1 and _bit(b, cs) == 0:
            cur = new(i)
        elif _bit(a, cs) == 0 and _bit(b, cs) == 1 and cur is not None:
            frames.append(cur)
            cur = None
        elif cur is not None and _bit(a, sck) == 0 and _bit(b, sck) == 1:   # SCK rises: both sides sample
            if cur["n"] == 0:
                cur["first"] = i
            cur["mo"] = (cur["mo"] << 1) | _bit(b, mosi)
            cur["mi"] = (cur["mi"] << 1) | _bit(b, miso)
            cur["n"] += 1
            if cur["n"] == 8:
                cur["mosi"].append(cur["mo"])
                cur["miso"].append(cur["mi"])
                cur["pos"].append(cur["first"])
                cur["n"] = cur["mo"] = cur["mi"] = 0
    if cur is not None:
        cur["cut"] = True               # the recording ended inside this frame
        frames.append(cur)
    return frames


def decode_uart(samples, ch, period_ns, baud):
    """8N1, idle high. Returns (sample index of the start bit, byte, stop bit OK)."""
    bit_ns = 1e9 / baud
    n, out, i = len(samples), [], 1

    def at(edge, k):
        idx = edge + int(round((k + 0.5) * bit_ns / period_ns))
        return None if idx >= n else _bit(samples[idx], ch)

    while i < n:
        if _bit(samples[i - 1], ch) == 1 and _bit(samples[i], ch) == 0:
            if at(i, 0) is None:
                break
            if at(i, 0) != 0:           # too short: a glitch, not a start bit
                i += 1
                continue
            bits = [at(i, k) for k in range(1, 10)]
            if None in bits:
                break                   # the recording ended inside this frame
            out.append((i, sum(v << j for j, v in enumerate(bits[:8])), bits[8] == 1))
            i += int(round(9.5 * bit_ns / period_ns))
        else:
            i += 1
    return out


def _char(b):
    return chr(b) if 32 <= b < 127 else "."


def write_html(path, samples, period_ns, names, trigger_name, baud=115741):
    n = len(samples)
    pre = n // 8
    changing = [any(_bit(s, ch) != _bit(samples[0], ch) for s in samples) for ch in range(16)]
    rows = sorted(set(ALWAYS_SHOWN) | {ch for ch in range(16) if changing[ch]})

    def t(i):
        ns = (i - pre) * period_ns
        return f"{ns / 1000:+.2f} us"

    ann, dec = [], []

    # SPI
    frames = decode_spi(samples)
    if frames:
        dec.append("<h4>SPI (ESP32 &harr; engine)</h4><table><tr><th>Time</th><th>MOSI (ESP32 sends)</th>"
                   "<th>MISO (engine answers)</th></tr>")
        for f in frames:
            mo = " ".join(f"{b:02X}" for b in f["mosi"]) or "&ndash;"
            mi = " ".join(f"{b:02X}" for b in f["miso"]) or "&ndash;"
            cut = " <i>(recording ended)</i>" if f.get("cut") else ""
            dec.append(f"<tr><td>{t(f['start'])}</td><td>{mo}{cut}</td><td>{mi}</td></tr>")
            for p, a, b in zip(f["pos"], f["mosi"], f["miso"]):
                ann.append({"ch": SPI["mosi"], "i": p, "t": f"{a:02X}"})
                ann.append({"ch": SPI["miso"], "i": p, "t": f"{b:02X}"})
        dec.append("</table>")

    # UART
    bit_ns = 1e9 / baud
    for ch, label in UART_CHANNELS.items():
        found = decode_uart(samples, ch, period_ns, baud)
        if not found:
            continue
        dec.append(f"<h4>{html.escape(label)}, {baud} baud</h4><table><tr><th>Time</th><th>Byte</th>"
                   "<th>Char</th><th>Stop bit</th></tr>")
        for i, b, ok in found:
            dec.append(f"<tr><td>{t(i)}</td><td>0x{b:02X}</td><td>{html.escape(_char(b))}</td>"
                       f"<td>{'OK' if ok else 'BAD'}</td></tr>")
            ann.append({"ch": ch, "i": i, "t": f"{b:02X} '{_char(b)}'"})
        dec.append("</table>")
    if not dec:
        dec.append("<p>No SPI or UART bytes found in this recording.</p>")
    if period_ns > bit_ns / 4:
        dec.append(f"<p><b>Note:</b> {period_ns} ns per sample is too slow to decode UART at {baud} baud. "
                   "Use a smaller --div.</p>")

    info = (f"<p>{n} samples, {period_ns} ns each ({n * period_ns / 1000:.1f} us). "
            f"Trigger: <b>{html.escape(trigger_name)}</b>, at time 0 (red line). "
            f"Green = the signal changed in this recording, grey = it stayed constant.</p>")
    data = {"samples": samples, "period_ns": period_ns, "names": names, "pre": pre,
            "rows": rows, "changing": changing, "ann": ann}
    page = (_PAGE.replace("__DATA__", json.dumps(data))
            .replace("__INFO__", info).replace("__DEC__", "\n".join(dec)))
    with open(path, "w", encoding="utf-8") as f:
        f.write(page)
    return frames


_PAGE = r"""<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>Basys 3 waveform</title>
<style>
body { font-family: "Segoe UI", Arial, sans-serif; margin: 16px; color: #222; }
#wrap { border: 1px solid #bbb; }
canvas { display: block; cursor: crosshair; }
#status { font-family: Consolas, monospace; font-size: 13px; margin: 6px 0; min-height: 1.3em; }
table { border-collapse: collapse; margin: 6px 0 14px 0; }
td, th { border: 1px solid #ccc; padding: 3px 10px; font-family: Consolas, monospace; font-size: 13px; }
th { background: #f2f2f2; }
.help { color: #666; font-size: 13px; }
</style></head><body>
<h2>Basys 3 logic analyzer</h2>
__INFO__
<p class="help">Mouse wheel: zoom at the cursor. Drag: move left / right. Double-click: show everything.
Blue labels: decoded bytes.</p>
<div id="status">&nbsp;</div>
<div id="wrap"><canvas id="c"></canvas></div>
<h3>Decoded bytes</h3>
__DEC__
<script>
const D = __DATA__;
const N = D.samples.length, P = D.period_ns, pre = D.pre, rows = D.rows;
const ROW = 38, TOP = 28, LEFT = 130, HI = 16;
const cv = document.getElementById('c'), ctx = cv.getContext('2d');
let W = 0, H = TOP + rows.length * ROW + 8, start = 0, spp = 1;

function bit(s, ch) { return (s >> ch) & 1; }
function i2x(i) { return LEFT + (i - start) / spp; }
function x2i(x) { return start + (x - LEFT) * spp; }
function fmt(ns) {
  const a = Math.abs(ns);
  if (a >= 1e6) return (ns / 1e6).toFixed(3) + ' ms';
  if (a >= 1e3) return (ns / 1e3).toFixed(2) + ' us';
  return Math.round(ns) + ' ns';
}
function resize() { W = document.getElementById('wrap').clientWidth; cv.width = W; cv.height = H; }
function fit() { start = 0; spp = N / Math.max(1, W - LEFT - 10); }

function draw() {
  ctx.clearRect(0, 0, W, H);
  ctx.font = '12px Consolas, monospace';
  const visN = (W - LEFT) * spp;

  // Names
  ctx.fillStyle = '#222';
  rows.forEach((ch, r) => ctx.fillText(D.names[ch], 6, TOP + r * ROW + 17));

  ctx.save();
  ctx.beginPath(); ctx.rect(LEFT, 0, W - LEFT, H); ctx.clip();

  // Time grid, about 8 lines
  const target = visN * P / 8;
  let step = 1;
  outer: for (let s = 1; ; s *= 10) for (const m of [1, 2, 5]) if (m * s >= target) { step = m * s; break outer; }
  const t0 = (start - pre) * P, t1 = (start + visN - pre) * P;
  ctx.lineWidth = 1;
  for (let tt = Math.ceil(t0 / step) * step; tt <= t1; tt += step) {
    const x = i2x(tt / P + pre);
    ctx.strokeStyle = '#eee'; ctx.beginPath(); ctx.moveTo(x, TOP - 6); ctx.lineTo(x, H); ctx.stroke();
    ctx.fillStyle = '#888'; ctx.fillText(fmt(tt), x + 2, 12);
  }
  // Trigger
  const xt = i2x(pre);
  ctx.strokeStyle = '#d00'; ctx.beginPath(); ctx.moveTo(xt, TOP - 6); ctx.lineTo(xt, H); ctx.stroke();

  // Waveforms
  ctx.lineWidth = 1.5;
  const i0 = Math.max(0, Math.floor(start)), i1 = Math.min(N - 1, Math.ceil(start + visN));
  rows.forEach((ch, r) => {
    const yH = TOP + r * ROW + 4, yL = yH + HI;
    ctx.strokeStyle = D.changing[ch] ? '#0a7a3e' : '#999';
    ctx.beginPath();
    let v = bit(D.samples[i0], ch);
    ctx.moveTo(i2x(i0), v ? yH : yL);
    for (let i = i0 + 1; i <= i1; i++) {
      const nv = bit(D.samples[i], ch);
      if (nv !== v) { const x = i2x(i); ctx.lineTo(x, v ? yH : yL); ctx.lineTo(x, nv ? yH : yL); v = nv; }
    }
    ctx.lineTo(i2x(i1 + 1), v ? yH : yL);
    ctx.stroke();
  });

  // Decoded bytes
  ctx.fillStyle = '#1446c8';
  const last = {};
  for (const a of D.ann) {
    const r = rows.indexOf(a.ch); if (r < 0) continue;
    const x = i2x(a.i); if (x < LEFT - 60 || x > W) continue;
    const w = ctx.measureText(a.t).width + 6;
    if (last[r] !== undefined && x < last[r]) continue;
    ctx.fillText(a.t, x + 2, TOP + r * ROW + ROW - 3);
    last[r] = x + w;
  }
  ctx.restore();
}

cv.addEventListener('wheel', e => {
  e.preventDefault();
  const x = e.clientX - cv.getBoundingClientRect().left, i = x2i(x);
  const f = e.deltaY < 0 ? 0.8 : 1.25;
  spp = Math.max(0.02, Math.min(N / Math.max(1, W - LEFT - 10) * 1.2, spp * f));
  start = i - (x - LEFT) * spp;
  draw();
}, { passive: false });
let drag = null;
cv.addEventListener('mousedown', e => { drag = { x: e.clientX, s: start }; });
window.addEventListener('mouseup', () => { drag = null; });
cv.addEventListener('mousemove', e => {
  const x = e.clientX - cv.getBoundingClientRect().left;
  if (drag) { start = drag.s - (e.clientX - drag.x) * spp; draw(); }
  const i = Math.floor(x2i(x));
  if (x >= LEFT && i >= 0 && i < N) {
    const s = D.samples[i];
    document.getElementById('status').textContent =
      't = ' + fmt((i - pre) * P) + '    ' + rows.map(ch => D.names[ch] + '=' + bit(s, ch)).join('  ');
  }
});
cv.addEventListener('dblclick', () => { fit(); draw(); });
window.addEventListener('resize', () => { resize(); draw(); });
resize(); fit(); draw();
</script>
</body></html>
"""
