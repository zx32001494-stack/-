function resize(canvas) {
  const dpr = window.devicePixelRatio || 1;
  const w = canvas.clientWidth || 300;
  const h = canvas.clientHeight || 160;
  if (canvas.width !== Math.floor(w * dpr) || canvas.height !== Math.floor(h * dpr)) {
    canvas.width = Math.floor(w * dpr);
    canvas.height = Math.floor(h * dpr);
  }
  const ctx = canvas.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  return { ctx, w, h };
}

export function equityChart(canvas, points, opts = {}) {
  if (!canvas) return;
  const { ctx, w, h } = resize(canvas);
  ctx.clearRect(0, 0, w, h);
  const compact = !!opts.compact;
  const pad = compact ? { l: 4, r: 6, t: 8, b: 16 } : { l: 8, r: 58, t: 16, b: 22 };
  if (!points || points.length < 2) {
    ctx.fillStyle = "#8ea3bb";
    ctx.font = "12px sans-serif";
    ctx.fillText("净值采样不足", 16, 28);
    return;
  }
  const ys = points.map((p) => p.eq);
  const cmp = opts.compare || [];
  const all = ys.concat(cmp.map((p) => p.eq), opts.baseline ? [opts.baseline] : []);
  let min = Math.min(...all);
  let max = Math.max(...all);
  if (min === max) { min -= 1; max += 1; }
  const span = max - min;
  min -= span * 0.08;
  max += span * 0.12;
  const xOf = (i, n) => pad.l + (n <= 1 ? 0 : (i / (n - 1)) * (w - pad.l - pad.r));
  const yOf = (v) => pad.t + (1 - (v - min) / (max - min)) * (h - pad.t - pad.b);

  if (!compact && opts.band && points.length > 4) {
    const cut = Math.max(0, points.length - Math.ceil(points.length * 0.18));
    ctx.fillStyle = "rgba(62,242,160,0.10)";
    ctx.fillRect(xOf(cut, points.length), pad.t, xOf(points.length - 1, points.length) - xOf(cut, points.length), h - pad.t - pad.b);
  }

  if (opts.baseline && !compact) {
    const y = yOf(opts.baseline);
    ctx.save();
    ctx.setLineDash([4, 4]);
    ctx.strokeStyle = "rgba(180,200,220,0.45)";
    ctx.beginPath();
    ctx.moveTo(pad.l, y);
    ctx.lineTo(w - pad.r, y);
    ctx.stroke();
    ctx.restore();
    roundTag(ctx, pad.l + 6, y - 16, "基准 " + Math.round(opts.baseline).toLocaleString("en-US") + " U", "#243044", "#d5e2f2");
  }

  if (cmp.length > 1) {
    ctx.beginPath();
    cmp.forEach((p, i) => {
      const x = xOf(i, cmp.length);
      const y = yOf(p.eq);
      i ? ctx.lineTo(x, y) : ctx.moveTo(x, y);
    });
    ctx.setLineDash([5, 4]);
    ctx.strokeStyle = "#7eb6ff";
    ctx.lineWidth = 1.2;
    ctx.stroke();
    ctx.setLineDash([]);
  }

  ctx.beginPath();
  points.forEach((p, i) => {
    const x = xOf(i, points.length);
    const y = yOf(p.eq);
    i ? ctx.lineTo(x, y) : ctx.moveTo(x, y);
  });
  ctx.strokeStyle = "#3ef2a0";
  ctx.lineWidth = 2;
  ctx.shadowColor = "rgba(62,242,160,0.65)";
  ctx.shadowBlur = 8;
  ctx.stroke();
  ctx.shadowBlur = 0;

  const last = points[points.length - 1];
  const lx = xOf(points.length - 1, points.length);
  const ly = yOf(last.eq);
  ctx.fillStyle = "#3ef2a0";
  ctx.beginPath();
  ctx.arc(lx, ly, 3.2, 0, Math.PI * 2);
  ctx.fill();
  if (!compact) roundTag(ctx, Math.min(lx - 8, w - pad.r - 4), ly - 22, Math.round(last.eq).toLocaleString("en-US"), "#123528", "#b9ffdf");

  let peakI = 0;
  points.forEach((p, i) => { if (p.eq >= points[peakI].eq) peakI = i; });
  const px = xOf(peakI, points.length);
  const py = yOf(points[peakI].eq);
  ctx.fillStyle = "#ffc14d";
  ctx.beginPath();
  ctx.arc(px, py, 3, 0, Math.PI * 2);
  ctx.fill();
  if (!compact) roundTag(ctx, px, py - 22, "峰值 " + Math.round(points[peakI].eq).toLocaleString("en-US") + " U", "#3a2d12", "#ffd78a");

  if (!compact && opts.band) {
    roundTag(ctx, w * 0.62, 6, `${opts.band.label} (${opts.band.pct >= 0 ? "+" : ""}${(opts.band.pct * 100).toFixed(2)}%)`, "#123528", "#b9ffdf");
  }

  ctx.fillStyle = "#8ea3bb";
  ctx.font = "11px ui-monospace, monospace";
  ctx.textAlign = "right";
  ctx.fillText(Math.round(max).toLocaleString("en-US"), w - 6, pad.t + 10);
  ctx.fillText(Math.round(min).toLocaleString("en-US"), w - 6, h - pad.b);
  ctx.textAlign = "left";
  ctx.fillText(points[0].t || "", pad.l, h - 6);
  ctx.textAlign = "right";
  ctx.fillText(points[points.length - 1].t || "", w - pad.r, h - 6);

  canvas.onmousemove = (ev) => {
    const rect = canvas.getBoundingClientRect();
    const mx = ev.clientX - rect.left;
    let best = 0;
    let bd = 1e9;
    points.forEach((p, i) => {
      const d = Math.abs(xOf(i, points.length) - mx);
      if (d < bd) { bd = d; best = i; }
    });
    const x = xOf(best, points.length);
    const y = yOf(points[best].eq);
    paintDot();
    function paintDot() {
      equityChart(canvas, points, opts);
      const { ctx: c2 } = resize(canvas);
      // redraw then white dot — calling equityChart recursively would loop.
    }
    canvas._hover = { best, x, y };
    drawHover(canvas, points, opts, best);
  };
  canvas.onmouseleave = () => {
    canvas._hover = null;
    equityChart.draw && null;
    drawBase();
  };

  function drawBase() {
    /* already drawn */
  }

  function drawHover(cv, pts, opt, idx) {
    const view = resize(cv);
    const c = view.ctx;
    // The recursive call problem: we already drew the chart. Just add the dot.
    const x = xOf(idx, pts.length);
    const y = yOf(pts[idx].eq);
    c.fillStyle = "#fff";
    c.beginPath();
    c.arc(x, y, 4.5, 0, Math.PI * 2);
    c.fill();
  }
}

function roundTag(ctx, x, y, text, bg, fg) {
  ctx.font = "11px ui-monospace, monospace";
  const w = ctx.measureText(text).width + 12;
  const yy = Math.max(2, y);
  ctx.fillStyle = bg;
  ctx.beginPath();
  ctx.roundRect(x, yy, w, 16, 8);
  ctx.fill();
  ctx.fillStyle = fg;
  ctx.textAlign = "left";
  ctx.fillText(text, x + 6, yy + 12);
}

export function spark(canvas, values) {
  if (!canvas || !values || values.length < 2) return;
  const { ctx, w, h } = resize(canvas);
  ctx.clearRect(0, 0, w, h);
  const min = Math.min(...values);
  const max = Math.max(...values);
  const span = max - min || 1;
  ctx.beginPath();
  values.forEach((v, i) => {
    const x = (i / (values.length - 1)) * (w - 2) + 1;
    const y = h - 2 - ((v - min) / span) * (h - 4);
    i ? ctx.lineTo(x, y) : ctx.moveTo(x, y);
  });
  ctx.strokeStyle = "#3ef2a0";
  ctx.lineWidth = 1.4;
  ctx.stroke();
}

export function radar(canvas, axes) {
  if (!canvas) return;
  const { ctx, w, h } = resize(canvas);
  ctx.clearRect(0, 0, w, h);
  const keys = Object.keys(axes || {});
  if (!keys.length) return;
  const cx = w / 2;
  const cy = h / 2 + 4;
  const r = Math.min(w, h) * 0.34;
  const n = keys.length;
  const pt = (i, k) => {
    const a = -Math.PI / 2 + (i / n) * Math.PI * 2;
    return [cx + Math.cos(a) * r * k, cy + Math.sin(a) * r * k];
  };
  ctx.strokeStyle = "rgba(142,163,187,0.35)";
  for (const k of [0.35, 0.7, 1]) {
    ctx.beginPath();
    for (let i = 0; i < n; i++) {
      const [x, y] = pt(i, k);
      i ? ctx.lineTo(x, y) : ctx.moveTo(x, y);
    }
    ctx.closePath();
    ctx.stroke();
  }
  ctx.beginPath();
  keys.forEach((key, i) => {
    const [x, y] = pt(i, Math.max(0, Math.min(100, axes[key] || 0)) / 100);
    i ? ctx.lineTo(x, y) : ctx.moveTo(x, y);
  });
  ctx.closePath();
  ctx.fillStyle = "rgba(62,242,160,0.25)";
  ctx.strokeStyle = "#3ef2a0";
  ctx.fill();
  ctx.stroke();
  ctx.fillStyle = "#c5d4e6";
  ctx.font = "11px sans-serif";
  ctx.textAlign = "center";
  keys.forEach((key, i) => {
    const [x, y] = pt(i, 1.22);
    ctx.fillText(key, x, y);
  });
}

export function areaChart(canvas, points, baseline) {
  equityChart(canvas, points, { baseline, band: points.length ? { label: "含浮盈", pct: 0 } : null });
}

export function klineChart(canvas, bars, opts = {}) {
  if (!canvas) return;
  const { ctx, w, h } = resize(canvas);
  ctx.clearRect(0, 0, w, h);
  if (!bars || bars.length < 2) {
    ctx.fillStyle = "#8ea3bb";
    ctx.font = "13px sans-serif";
    ctx.fillText("没有 K 线", 16, 28);
    return;
  }
  const priceH = h * 0.62;
  const volH = h * 0.14;
  const macdTop = priceH + volH + 8;
  const macdH = h - macdTop - 4;
  const padL = 8;
  const padR = 64;
  const plotW = w - padL - padR;
  const highs = bars.map((b) => b.h);
  const lows = bars.map((b) => b.l);
  let min = Math.min(...lows);
  let max = Math.max(...highs);
  const span = max - min || 1;
  min -= span * 0.06;
  max += span * 0.06;
  const yOf = (v) => 8 + (1 - (v - min) / (max - min)) * (priceH - 16);
  const slot = plotW / bars.length;
  const xOf = (i) => padL + slot * i + slot / 2;

  if (opts.box) {
    const { i, hi, lo } = opts.box;
    ctx.fillStyle = "rgba(126,182,255,0.10)";
    ctx.fillRect(xOf(i) - slot / 2, yOf(hi), (bars.length - i) * slot, yOf(lo) - yOf(hi));
  }

  const ma = (n, color) => {
    ctx.beginPath();
    let started = false;
    for (let i = n; i < bars.length; i++) {
      let s = 0;
      for (let k = 0; k < n; k++) s += bars[i - k].c;
      const y = yOf(s / n);
      const x = xOf(i);
      started ? ctx.lineTo(x, y) : ctx.moveTo(x, y);
      started = true;
    }
    ctx.strokeStyle = color;
    ctx.lineWidth = 1;
    ctx.stroke();
  };
  ma(7, "#f0c36a");
  ma(25, "#7eb6ff");
  ma(99, "#c084fc");

  bars.forEach((b, i) => {
    const up = b.c >= b.o;
    ctx.strokeStyle = up ? "#3ef2a0" : "#ff5d73";
    ctx.fillStyle = ctx.strokeStyle;
    const x = xOf(i);
    ctx.beginPath();
    ctx.moveTo(x, yOf(b.h));
    ctx.lineTo(x, yOf(b.l));
    ctx.stroke();
    const top = yOf(Math.max(b.o, b.c));
    const bot = yOf(Math.min(b.o, b.c));
    ctx.fillRect(x - Math.max(1, slot * 0.32), top, Math.max(2, slot * 0.64), Math.max(1, bot - top));
  });

  for (const line of opts.lines || []) {
    if (line.price == null) continue;
    ctx.setLineDash([4, 3]);
    ctx.strokeStyle = line.color;
    ctx.beginPath();
    ctx.moveTo(padL, yOf(line.price));
    ctx.lineTo(w - padR, yOf(line.price));
    ctx.stroke();
    ctx.setLineDash([]);
  }

  (opts.markers || []).forEach((m) => {
    if (m.i == null || m.i < 0 || m.i >= bars.length) return;
    const x = xOf(m.i);
    const y = m.side === "buy" ? yOf(bars[m.i].l) + 10 : yOf(bars[m.i].h) - 10;
    ctx.fillStyle = m.side === "buy" ? "#3ef2a0" : "#ff5d73";
    ctx.font = "11px sans-serif";
    ctx.textAlign = "center";
    ctx.fillText(m.side === "buy" ? "B" : "S", x, y);
    if (m.label) ctx.fillText("☆", x, y + (m.side === "buy" ? 12 : -12));
  });

  const maxVol = Math.max(...bars.map((b) => b.vol || 0)) || 1;
  bars.forEach((b, i) => {
    const vh = ((b.vol || 0) / maxVol) * (volH - 4);
    ctx.fillStyle = b.c >= b.o ? "rgba(62,242,160,0.7)" : "rgba(255,93,115,0.7)";
    ctx.fillRect(xOf(i) - slot * 0.3, priceH + volH - vh, Math.max(1, slot * 0.6), vh);
  });

  drawMacd(ctx, bars, padL, macdTop, plotW, macdH, slot);

  ctx.fillStyle = "#8ea3bb";
  ctx.font = "11px ui-monospace, monospace";
  ctx.textAlign = "right";
  ctx.fillText(max.toPrecision(6), w - 4, 16);
  ctx.fillText(min.toPrecision(6), w - 4, priceH - 6);

  canvas._bars = bars;
  canvas._geom = { xOf, yOf, min, max, padL, padR, priceH };
  canvas.onmousemove = (ev) => {
    const rect = canvas.getBoundingClientRect();
    const mx = ev.clientX - rect.left;
    let idx = 0;
    let bd = 1e9;
    bars.forEach((_, i) => {
      const d = Math.abs(xOf(i) - mx);
      if (d < bd) { bd = d; idx = i; }
    });
    const b = bars[idx];
    const tip = opts.tip;
    if (tip) {
      const dt = new Date(b.ts);
      const bj = new Intl.DateTimeFormat("zh-CN", { timeZone: "Asia/Shanghai", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hour12: false }).format(dt);
      tip.hidden = false;
      tip.style.left = Math.min(rect.width - 180, Math.max(8, mx + 12)) + "px";
      tip.style.top = "8px";
      tip.innerHTML = `${bj} (UTC+8)<br>开 ${b.o} 高 ${b.h}<br>低 ${b.l} 收 ${b.c}<br>量 ${b.vol}`;
    }
  };
  canvas.onmouseleave = () => { if (opts.tip) opts.tip.hidden = true; };
}

function drawMacd(ctx, bars, x0, y0, plotW, macdH, slot) {
  const closes = bars.map((b) => b.c);
  const ema = (n) => {
    const k = 2 / (n + 1);
    const out = [closes[0]];
    for (let i = 1; i < closes.length; i++) out.push(closes[i] * k + out[i - 1] * (1 - k));
    return out;
  };
  const ef = ema(12);
  const es = ema(26);
  const line = ef.map((v, i) => v - es[i]);
  const sig = (() => {
    const k = 2 / 10;
    const out = [line[0]];
    for (let i = 1; i < line.length; i++) out.push(line[i] * k + out[i - 1] * (1 - k));
    return out;
  })();
  const hist = line.map((v, i) => v - sig[i]);
  const max = Math.max(...hist.map(Math.abs), ...line.map(Math.abs), 1e-9);
  const mid = y0 + macdH / 2;
  const y = (v) => mid - (v / max) * (macdH / 2 - 2);
  hist.forEach((v, i) => {
    ctx.fillStyle = v >= 0 ? "rgba(62,242,160,0.8)" : "rgba(255,93,115,0.8)";
    const x = x0 + slot * i + slot / 2;
    ctx.fillRect(x - 1, Math.min(mid, y(v)), 2, Math.abs(y(v) - mid));
  });
  ctx.beginPath();
  line.forEach((v, i) => {
    const x = x0 + slot * i + slot / 2;
    i ? ctx.lineTo(x, y(v)) : ctx.moveTo(x, y(v));
  });
  ctx.strokeStyle = "#f0c36a";
  ctx.stroke();
}

export function findBox(bars) {
  if (!bars || bars.length < 30) return null;
  const start = Math.max(0, bars.length - 60);
  for (let i = start; i < bars.length - 18; i++) {
    let hi = -Infinity;
    let lo = Infinity;
    for (let j = i; j < bars.length; j++) {
      hi = Math.max(hi, bars[j].h);
      lo = Math.min(lo, bars[j].l);
    }
    const mid = (hi + lo) / 2;
    if (mid && (hi - lo) / mid < 0.04) return { i, hi, lo };
  }
  return null;
}

export function progressBar(pct) {
  const p = Math.max(0, Math.min(1, pct || 0));
  return `<div class="bar"><div style="width:${(p * 100).toFixed(1)}%"></div></div>`;
}
